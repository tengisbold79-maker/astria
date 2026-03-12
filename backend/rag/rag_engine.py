import os
import re
import time
import logging
from typing import List, Tuple, Dict, Any, Optional

from langchain_community.vectorstores import Neo4jVector
from langchain_core.documents import Document

from backend.rag.embeddings import get_embeddings, get_llm
from backend.rag.query_router import route_query
from backend.core.config import (
    NEO4J_URI, NEO4J_USER, NEO4J_PASSWORD,
    VEC_INDEX_NAME, VEC_NODE_LABEL, VEC_TEXT_PROP, VEC_EMB_PROP,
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

        self.top_k = int(os.getenv("RAG_TOP_K", "5"))
        self.final_k = int(os.getenv("RAG_FINAL_K", "4"))
        self.max_context_chars = int(os.getenv("RAG_MAX_CONTEXT_CHARS", "2200"))

        self._retrieve_cache: Dict[str, Tuple[float, List[Dict[str, Any]]]] = {}
        self._answer_cache: Dict[str, Tuple[float, str]] = {}
        self._cache_ttl_s = int(os.getenv("RAG_CACHE_TTL_S", "600"))
        self._cache_max = int(os.getenv("RAG_CACHE_SIZE", "256"))

        logger.info(
            "RAG init | top_k=%s final_k=%s max_context_chars=%s",
            self.top_k, self.final_k, self.max_context_chars
        )

    # ---------------- cache ----------------
    def _cache_get(self, cache: Dict, key: str):
        item = cache.get(key)
        if not item:
            return None
        ts, value = item
        if (time.time() - ts) > self._cache_ttl_s:
            cache.pop(key, None)
            return None
        return value

    def _cache_set(self, cache: Dict, key: str, value):
        if key not in cache and len(cache) >= self._cache_max:
            oldest_key = min(cache.items(), key=lambda kv: kv[1][0])[0]
            cache.pop(oldest_key, None)
        cache[key] = (time.time(), value)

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
            kw = _keyword_score(text, terms)
            sim = 1.0 / (1.0 + float(score))
            final_score = (0.80 * sim) + (0.20 * min(kw / 6.0, 1.0))

            candidates.append({
                "doc_id": doc_id,
                "order": order,
                "title": md.get("title"),
                "section_title": md.get("section_title"),
                "text": text,
                "score": final_score,
            })

        candidates.sort(key=lambda x: x["score"], reverse=True)

        # hard trim
        if needs_rerank:
            candidates = candidates[:6]
        else:
            candidates = candidates[:self.final_k]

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
        current_len = 0

        for i, r in enumerate(ctx_rows, start=1):
            title = r.get("title") or r.get("doc_id") or "Doc"
            sec = r.get("section_title") or "Body"
            order = r.get("order", 0)
            snippet = (r.get("text") or "").strip()

            if len(snippet) > 700:
                snippet = snippet[:700] + "…"

            block = f"[{i}] {title} / {sec} / chunk#{order}\n{snippet}"
            if current_len + len(block) > self.max_context_chars:
                break

            lines.append(block)
            current_len += len(block)

        return "\n\n".join(lines)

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

        # smalltalk fast-path
        if route.route == "smalltalk":
            return "Сайн байна уу. Та байгууллагын журам, policy, guideline-тай холбоотой асуултаа бичээрэй."

        answer_key = f"answer::{_normalize_query(question)}::{route.route}"
        cached_answer = self._cache_get(self._answer_cache, answer_key)
        if cached_answer is not None:
            logger.info("answer_cache_hit | key=%s", answer_key)
            return cached_answer

        if not route.needs_retrieval:
            return "Энэ төрлийн асуултад retrieval идэвхжээгүй байна."

        ctx_rows = self.retrieve(question, needs_rerank=route.needs_rerank)
        if not ctx_rows:
            return "Одоогоор танай мэдээллийн сангаас холбогдох хэсэг олдсонгүй. Та өөрөөр асуугаад үзээрэй."

        context = self._build_context(ctx_rows)

        system = (
            "Чи ASTRIA AI нэртэй байгууллагын дотоод журам, бодлогын туслах. "
            "ЗӨВХӨН өгөгдсөн контекст дээр үндэслэж Монгол хэлээр товч, тодорхой хариул. "
            "Таамаг бүү хий. Контекстэд байхгүй бол шууд хэл."
        )

        user = (
            f"### Асуулт\n{question}\n\n"
            f"### Контекст\n{context}\n\n"
            "### Формат\n"
            "1. Гол хариулт\n"
            "2. Нэмэлт тайлбар (хэрэгтэй бол)\n"
            "3. Эх сурвалж Асуусан утгын зөв файлыг"
        )

        logger.info("llm_invoke_start | context_chars=%s", len(context))
        resp = self.llm.invoke([
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ])
        answer = resp.content if hasattr(resp, "content") else str(resp)

        self._cache_set(self._answer_cache, answer_key, answer)

        logger.info("answer_done | total_ms=%s", int((time.time() - t0) * 1000))
        return answer