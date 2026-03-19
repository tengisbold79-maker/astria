import os
import re
import time
import logging
from typing import List, Tuple, Dict, Any

from langchain_community.vectorstores import Neo4jVector
from langchain_core.documents import Document
from neo4j import GraphDatabase

from backend.rag.embeddings import get_embeddings, get_llm
from backend.rag.query_router import route_query
from backend.core.config import (
    NEO4J_URI,
    NEO4J_USER,
    NEO4J_PASSWORD,
    VEC_INDEX_NAME,
    VEC_NODE_LABEL,
    VEC_TEXT_PROP,
    VEC_EMB_PROP,
)

logger = logging.getLogger(__name__)

_WORD_RE = re.compile(r"[A-Za-zА-Яа-яӨөҮүЁё]{2,}")


def _tokenize(q: str) -> List[str]:
    return [w.lower() for w in _WORD_RE.findall(q or "")]


def _keyword_score(text: str, terms: List[str]) -> float:
    if not text or not terms:
        return 0.0
    t = text.lower()
    hits = sum(t.count(term) for term in terms if len(term) >= 3)
    return float(hits)


def _normalize_query(q: str) -> str:
    return " ".join((q or "").strip().lower().split())


class AstriaRAGEngine:
    def __init__(self):
        self.embeddings = get_embeddings()
        self.llm = get_llm()

        self.vs = Neo4jVector(
            url=NEO4J_URI,
            username=NEO4J_USER,
            password=NEO4J_PASSWORD,
            index_name=VEC_INDEX_NAME,
            node_label=VEC_NODE_LABEL,
            text_node_property=VEC_TEXT_PROP,
            embedding_node_property=VEC_EMB_PROP,
            embedding=self.embeddings,
        )

        self.driver = GraphDatabase.driver(
            NEO4J_URI,
            auth=(NEO4J_USER, NEO4J_PASSWORD),
        )

        self.top_k = int(os.getenv("RAG_TOP_K", "5"))
        self.final_k = int(os.getenv("RAG_FINAL_K", "3"))
        self.max_context_chars = int(os.getenv("RAG_MAX_CONTEXT_CHARS", "1800"))

        self._retrieve_cache: Dict[str, Tuple[float, List[Dict[str, Any]]]] = {}
        self._answer_cache: Dict[str, Tuple[float, str]] = {}
        self._cache_ttl_s = int(os.getenv("RAG_CACHE_TTL_S", "600"))
        self._cache_max = int(os.getenv("RAG_CACHE_SIZE", "256"))

        logger.info(
            "RAG init | top_k=%s final_k=%s max_context_chars=%s",
            self.top_k,
            self.final_k,
            self.max_context_chars,
        )

    # ---------------- cache ----------------
    def _cache_get(self, cache: Dict[str, Tuple[float, Any]], key: str):
        item = cache.get(key)
        if not item:
            return None
        ts, value = item
        if (time.time() - ts) > self._cache_ttl_s:
            cache.pop(key, None)
            return None
        return value

    def _cache_set(self, cache: Dict[str, Tuple[float, Any]], key: str, value: Any):
        if key not in cache and len(cache) >= self._cache_max:
            oldest_key = min(cache.items(), key=lambda kv: kv[1][0])[0]
            cache.pop(oldest_key, None)
        cache[key] = (time.time(), value)

    # ---------------- source formatting ----------------
    def _display_source(self, row: Dict[str, Any]) -> str:
        title = (row.get("title") or row.get("doc_id") or "Doc").strip()
        section = (row.get("section_title") or "").strip()

        if not section or section.lower() == "body":
            return title

        return f"{title} / {section}"

    def _clean_answer_source_labels(self, answer: str) -> str:
        if not answer:
            return answer

        answer = re.sub(r"title\s*=", "", answer, flags=re.IGNORECASE)
        answer = re.sub(r"section\s*=", "", answer, flags=re.IGNORECASE)
        answer = re.sub(r"\|\s*chunk\s*=?\s*#?\d+", "", answer, flags=re.IGNORECASE)
        answer = re.sub(r"\bchunk\s*=?\s*#?\d+\b", "", answer, flags=re.IGNORECASE)
        answer = re.sub(r"\s+\|\s+\|\s+", " | ", answer)
        answer = re.sub(r"\s+\|\s*$", "", answer, flags=re.MULTILINE)
        answer = re.sub(r"[ \t]+", " ", answer)
        return answer.strip()

    # ---------------- rules ----------------
    def _list_rules(self) -> List[str]:
        cypher = """
        MATCH (d:Doc)
        WHERE toLower(coalesce(d.title, "")) CONTAINS "журам"
           OR toLower(coalesce(d.title, "")) CONTAINS "policy"
           OR toLower(coalesce(d.title, "")) CONTAINS "guideline"
           OR toLower(coalesce(d.title, "")) CONTAINS "дүрэм"
        RETURN DISTINCT d.title AS title
        ORDER BY title
        """
        with self.driver.session() as session:
            rows = session.run(cypher)
            return [row["title"] for row in rows if row.get("title")]

    def _count_rules(self) -> int:
        return len(self._list_rules())

    # ---------------- retrieval ----------------
    def _vector_topk(self, query: str, k: int) -> List[Tuple[Document, float]]:
        return self.vs.similarity_search_with_score(query, k=k)

    def retrieve(self, query: str, needs_rerank: bool = False) -> List[Dict[str, Any]]:
        qkey = f"retrieve::{_normalize_query(query)}::{needs_rerank}"
        cached = self._cache_get(self._retrieve_cache, qkey)
        if cached is not None:
            logger.info("retrieve_cache_hit | key=%s | n=%s", qkey, len(cached))
            return cached

        t0 = time.time()
        terms = _tokenize(query)
        vhits = self._vector_topk(query, k=self.top_k)

        candidates: List[Dict[str, Any]] = []
        seen = set()

        for doc, score in vhits:
            md = doc.metadata or {}
            doc_id = md.get("doc_id")
            order = int(md.get("order", 0) or 0)
            key = (doc_id, order)

            if key in seen: 
                continue
            seen.add(key)

            text = (doc.page_content or "").strip()
            sim = 1.0 / (1.0 + float(score))
            kw = _keyword_score(text, terms)
            final_score = (0.75 * sim) + (0.25 * min(kw / 6.0, 1.0))

            candidates.append(
                {
                    "doc_id": doc_id,
                    "order": order,
                    "title": md.get("title"),
                    "section_title": md.get("section_title"),
                    "text": text,
                    "score": final_score,
                }
            )

        candidates.sort(key=lambda x: x["score"], reverse=True)
        candidates = candidates[: (6 if needs_rerank else self.final_k)]

        logger.info(
            "retrieve_done | q_len=%s | hits=%s | return_n=%s | ms=%s",
            len(query or ""),
            len(vhits),
            len(candidates),
            int((time.time() - t0) * 1000),
        )

        self._cache_set(self._retrieve_cache, qkey, candidates)
        return candidates

    def _build_context(self, ctx_rows: List[Dict[str, Any]]) -> str:
        lines: List[str] = []
        total_len = 0

        for i, row in enumerate(ctx_rows, start=1):
            source_label = self._display_source(row)
            snippet = (row.get("text") or "").strip()

            if len(snippet) > 500:
                snippet = snippet[:500] + "…"

            block = f"[{i}] {source_label}\n{snippet}"
            if total_len + len(block) > self.max_context_chars:
                break

            lines.append(block)
            total_len += len(block)

        return "\n\n".join(lines)

    def _format_sources(self, ctx_rows: List[Dict[str, Any]]) -> str:
        out: List[str] = []
        seen = set()

        for row in ctx_rows:
            line = f"- {self._display_source(row)}"
            if line not in seen:
                seen.add(line)
                out.append(line)

        return "\n".join(out)

    # ---------------- answer ----------------
    def answer(self, question: str) -> str:
        t0 = time.time()
        route = route_query(question)

        logger.info(
            "answer_start | q_len=%s | route=%s | needs_retrieval=%s | needs_rerank=%s",
            len(question or ""),
            route.route,
            route.needs_retrieval,
            route.needs_rerank,
        )

        if route.route == "smalltalk":
            return "Сайн байна уу. Та байгууллагын журам, policy, guideline-тай холбоотой асуултаа бичээрэй."

        if route.route == "list_rules":
            rules = self._list_rules()
            if not rules:
                return "Одоогоор системд бүртгэлтэй журам олдсонгүй."
            return "Системд дараах журам байна:\n" + "\n".join(
                f"{i + 1}. {name}" for i, name in enumerate(rules)
            )

        if route.route == "count_rules":
            count = self._count_rules()
            return f"Системд нийт {count} журам бүртгэлтэй байна."

        answer_key = f"answer::{_normalize_query(question)}::{route.route}"
        cached_answer = self._cache_get(self._answer_cache, answer_key)
        if cached_answer is not None:
            logger.info("answer_cache_hit | key=%s", answer_key)
            return cached_answer

        if not route.needs_retrieval:
            return "Энэ төрлийн асуултад retrieval идэвхжээгүй байна."

        ctx_rows = self.retrieve(question, needs_rerank=route.needs_rerank)
        if not ctx_rows:
            return "Одоогоор танай мэдээллийн сангаас холбогдох хэсэг олдсонгүй."

        context = self._build_context(ctx_rows)
        sources = self._format_sources(ctx_rows)

        system_prompt = """
Чи ASTRIA AI нэртэй байгууллагын дотоод журам, бодлогын туслах.
ЗӨВХӨН өгөгдсөн контекст дээр үндэслэж Монгол хэлээр хариул.
Контекстэд байхгүй мэдээллийг зохиож хэлж болохгүй.
Хэрэв асуултын хариулт контекстэд тодорхой байхгүй бол:
"Энэ асуултын хариулт өгөгдсөн эх сурвалжид тодорхой байхгүй байна."
гэж яг тэр хэлбэрээр хэл.

Эх сурвалжийг харуулахдаа зөвхөн дараах форматыг ашигла:
Файлын нэр / бүлэг
эсвэл
Файлын нэр

"title=", "section=", "chunk=", "chunk#4" гэх мэт техникийн шошго, internal metadata-г бүү харуул.

Хариултын төгсгөлд "Эх сурвалж:" гэсэн гарчигтай жагсаалт оруул.
"""

        user_prompt = f"""
### Асуулт
{question}

### Контекст
{context}

### Хариултын шаардлага
1. Гол хариултыг товч, тодорхой өг.
2. Хэрэв хэрэгтэй бол 2-4 мөр тайлбар нэм.
3. Эцэст нь "Эх сурвалж:" гэж бичээд зөвхөн дээрх контекстээс гарсан эх сурвалжуудыг жагсаа.
"""

        response = self.llm.invoke(
            [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ]
        )

        answer = response.content if hasattr(response, "content") else str(response)
        answer = self._clean_answer_source_labels(answer)

        if "Эх сурвалж" not in answer:
            answer = f"{answer}\n\nЭх сурвалж:\n{sources}"

        answer = self._clean_answer_source_labels(answer)

        self._cache_set(self._answer_cache, answer_key, answer)

        logger.info(
            "answer_done | route=%s | answer_len=%s | ms=%s",
            route.route,
            len(answer or ""),
            int((time.time() - t0) * 1000),
        )
        return answer