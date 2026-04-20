import os
import re
import time
import logging
from typing import List, Tuple, Dict, Any

from langchain_community.vectorstores import Neo4jVector
from langchain_core.documents import Document
from neo4j import GraphDatabase

from backend.rag.embeddings import get_embeddings, get_llm
from backend.rag.query_router import route_query, get_doc_hint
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


_HINT_TO_DOC_KEYWORDS = {
    # Өмнөх журмууд
    "жижүүр":             ["жижүүр", "l3-sop-44", "sop-44"],
    "өөрчлөлт":           ["өөрчлөлт", "l2-mas-27", "mas-27"],
    "алдаа_доголдол":     ["алдаа", "доголдол", "l2-mas-54", "mas-54"],
    "сервер_хүлээж_авах": ["сервер", "хүлээж авах", "l2-mas-52", "mas-52"],
    "sms":                ["sms", "гарын авлага"],
    "pos_monitoring":     ["pos", "monitoring"],
    # МАБ бодлогууд
    "хортой_программ":      ["хортой программ", "pol-18", "l1-pol-18"],
    "хандалтын_эрх":        ["хандалтын хяналт", "pol-10", "l1-pol-10"],
    "нууц_үг":              ["нууц үгийн", "pol-24", "l1-pol-24"],
    "биет_аюулгүй_байдал":  ["биет аюулгүй", "sop-50", "l3-sop-50"],
    "лог_бүртгэл":          ["лог бүртгэл", "sop-49", "l3-sop-49"],
    "зөөврийн_хэрэгсэл":    ["зөөврийн мэдээллийн", "pol-26", "l1-pol-26"],
    "нөөцлөлт":             ["нөөцлөлт", "pol-11", "l1-pol-11"],
    "сүлжээний_аюулгүй":    ["сүлжээний аюулгүй", "pol-19", "l1-pol-19"],
    "биет_аюулгүй2":        ["төгсгөлийн төхөөрөмж", "pol-17", "l1-pol-17"],
    "зохистой_хэрэглээ":    ["зохистой хэрэглээ", "pol-27", "l1-pol-27"],
    "цэвэр_ширээ":          ["цэвэр ширээ", "pol-13", "l1-pol-13"],
    "маб_үүрэг":            ["мэдээллийн аюулгүй байдлын үүрэг", "маб үүрэг"],
}


class AstriaRAGEngine:
    def __init__(self):
        self.embeddings = get_embeddings()
        self.llm = get_llm()

        self.vs = Neo4jVector(
            url=NEO4J_URI, username=NEO4J_USER, password=NEO4J_PASSWORD,
            index_name=VEC_INDEX_NAME, node_label=VEC_NODE_LABEL,
            text_node_property=VEC_TEXT_PROP, embedding_node_property=VEC_EMB_PROP,
            embedding=self.embeddings,
        )
        self.driver = GraphDatabase.driver(NEO4J_URI, auth=(NEO4J_USER, NEO4J_PASSWORD))

        self.top_k               = int(os.getenv("RAG_TOP_K", "10"))
        self.final_k             = int(os.getenv("RAG_FINAL_K", "8"))
        self.max_context_chars   = int(os.getenv("RAG_MAX_CONTEXT_CHARS", "8000"))
        self.max_snippet_chars   = int(os.getenv("RAG_MAX_SNIPPET_CHARS", "800"))

        self._retrieve_cache: Dict[str, Tuple[float, List[Dict[str, Any]]]] = {}
        self._answer_cache:   Dict[str, Tuple[float, str]] = {}
        self._cache_ttl_s = int(os.getenv("RAG_CACHE_TTL_S", "600"))
        self._cache_max   = int(os.getenv("RAG_CACHE_SIZE", "256"))

    # ─────────────────────── cache ───────────────────────
    def _cache_get(self, cache, key):
        item = cache.get(key)
        if not item:
            return None
        ts, value = item
        if (time.time() - ts) > self._cache_ttl_s:
            cache.pop(key, None)
            return None
        return value

    def _cache_set(self, cache, key, value):
        if key not in cache and len(cache) >= self._cache_max:
            oldest = min(cache.items(), key=lambda kv: kv[1][0])[0]
            cache.pop(oldest, None)
        cache[key] = (time.time(), value)

    # ─────────────────────── display ───────────────────────
    def _display_source(self, row: Dict[str, Any]) -> str:
        title   = (row.get("title") or row.get("doc_id") or "Doc").strip()
        section = (row.get("section_title") or "").strip()
        if not section or section.lower() == "body":
            return title
        return f"{title} / {section}"

    def _clean_answer_source_labels(self, answer: str) -> str:
        if not answer:
            return answer
        answer = re.sub(r"title\s*=",                "", answer, flags=re.IGNORECASE)
        answer = re.sub(r"section\s*=",              "", answer, flags=re.IGNORECASE)
        answer = re.sub(r"\|\s*chunk\s*=?\s*#?\d+",  "", answer, flags=re.IGNORECASE)
        answer = re.sub(r"\bchunk\s*=?\s*#?\d+\b",   "", answer, flags=re.IGNORECASE)
        answer = re.sub(r"\s+\|\s+\|\s+",    " | ", answer)
        answer = re.sub(r"\s+\|\s*$",        "",    answer, flags=re.MULTILINE)
        answer = re.sub(r"[ \t]+",           " ",   answer)
        return answer.strip()

    # ─────────────────────── rule helpers ───────────────────────
    def _list_rules(self) -> List[str]:
        cypher = """
        MATCH (d:Doc)
        WHERE toLower(coalesce(d.title,"")) CONTAINS "журам"
           OR toLower(coalesce(d.title,"")) CONTAINS "policy"
           OR toLower(coalesce(d.title,"")) CONTAINS "guideline"
           OR toLower(coalesce(d.title,"")) CONTAINS "дүрэм"
        RETURN DISTINCT d.title AS title ORDER BY title
        """
        with self.driver.session() as s:
            return [r["title"] for r in s.run(cypher) if r.get("title")]

    def _count_rules(self) -> int:
        return len(self._list_rules())

    # ═══════════════════════════════════════════════════════
    #  GRAPH-BASED RETRIEVAL — 3 арга
    # ═══════════════════════════════════════════════════════

    # 1. NEXT edge — chunk-ийн өмнөх/дараагийн chunk авна
    #    Хавсралт жагсаалт зэрэг тасарсан агуулгыг нөхнө
    def _expand_with_next(self, doc_id: str, order: int) -> List[str]:
        cypher = """
        MATCH (c:Chunk {doc_id:$doc_id, `order`:$order})
        OPTIONAL MATCH (c)-[:NEXT]->(nxt:Chunk)
        OPTIONAL MATCH (prv:Chunk)-[:NEXT]->(c)
        RETURN prv.text AS prev_text, nxt.text AS next_text
        """
        try:
            with self.driver.session() as s:
                row = s.run(cypher, doc_id=doc_id, order=order).single()
                if not row:
                    return []
                return [t for t in [row["prev_text"], row["next_text"]] if t]
        except Exception as e:
            logger.warning("expand_next_failed | %s", e)
            return []

    # 2. SECTION traversal — Doc → Section → Chunk graph дагана
    #    doc_hint-тэй тохирох document-аас section дагаж chunk авна
    #    Vector search буруу document сонгох асуудлыг шийднэ
    def _graph_section_search(self, query_terms: List[str], doc_hint: str = None) -> List[Dict[str, Any]]:
        # doc_hint байхгүй бол section search хийхгүй — буруу doc орж ирнэ
        if not doc_hint or doc_hint not in _HINT_TO_DOC_KEYWORDS:
            return []

        kws = _HINT_TO_DOC_KEYWORDS[doc_hint]
        doc_conditions = " OR ".join([
            f'toLower(d.doc_id) CONTAINS "{k}" OR toLower(d.title) CONTAINS "{k}"'
            for k in kws
        ])

        top_terms = sorted([t for t in query_terms if len(t) >= 3], key=len, reverse=True)[:5]
        if not top_terms:
            return []

        # Section title эсвэл chunk text-д term хайна — хоёуланг хамарна
        sec_cond  = " OR ".join([f'toLower(sec.title) CONTAINS "{t}"' for t in top_terms])
        text_cond = " OR ".join([f'toLower(c.text) CONTAINS "{t}"' for t in top_terms])

        # term_match_score: query term-тэй тохирох тоо — илүү олон term → дээр гарна
        term_scores = " + ".join([
            f'(CASE WHEN toLower(c.text) CONTAINS "{t}" THEN 1 ELSE 0 END)'
            for t in top_terms
        ])

        cypher = f"""
        MATCH (d:Doc)-[:HAS_SECTION]->(sec:Section)-[:HAS_CHUNK]->(c:Chunk)
        WHERE ({doc_conditions})
          AND (({sec_cond}) OR ({text_cond}))
        WITH c, d, sec,
             CASE WHEN ({sec_cond}) THEN 2.2 ELSE 2.0 END AS base_score,
             ({term_scores}) AS term_match
        RETURN c.text AS text, c.doc_id AS doc_id, d.title AS title,
               sec.title AS section_title, c.order AS order,
               (base_score + term_match * 0.1) AS final_score
        ORDER BY final_score DESC, c.order ASC
        LIMIT 10
        """
        results = []
        try:
            with self.driver.session() as sess:
                for row in sess.run(cypher):
                    results.append({
                        "doc_id":        row["doc_id"],
                        "order":         int(row["order"] or 0),
                        "title":         row["title"],
                        "section_title": row["section_title"],
                        "text":          row["text"] or "",
                        "score":         float(row.get("final_score") or 1.5),
                        "source":        "graph_section",
                    })
        except Exception as e:
            logger.warning("graph_section_search_failed | %s", e)
        return results

    # 3. CONCEPT traversal — Concept node → HAS_CONCEPT → Chunk
    def _graph_concept_search(self, query_terms: List[str], doc_hint: str = None) -> List[Dict[str, Any]]:
        # doc_hint байхгүй ч ажиллана — бүх doc-аас concept хайна

        top_terms = sorted([t for t in query_terms if len(t) >= 3], key=len, reverse=True)[:5]
        if not top_terms:
            return []

        term_conditions = " OR ".join([f'toLower(k.name) CONTAINS "{t}"' for t in top_terms])

        cypher = f"""
        MATCH (k:Concept)<-[:HAS_CONCEPT]-(ch:Chunk)
        WHERE {term_conditions}
        RETURN DISTINCT ch.text AS text, ch.doc_id AS doc_id,
               ch.title AS title, ch.section_title AS section_title,
               ch.order AS order
        ORDER BY ch.order
        LIMIT 6
        """
        results = []
        try:
            with self.driver.session() as sess:
                for row in sess.run(cypher):
                    results.append({
                        "doc_id":        row["doc_id"],
                        "order":         int(row["order"] or 0),
                        "title":         row["title"],
                        "section_title": row["section_title"],
                        "text":          row["text"] or "",
                        "score":         1.5,
                        "source":        "graph_concept",
                    })
        except Exception as e:
            logger.warning("graph_concept_search_failed | %s", e)
        return results

    # ─── doc_hint score boost ───
    def _boost_hint_docs(self, candidates: List[Dict], hint: str) -> List[Dict]:
        if not hint or hint not in _HINT_TO_DOC_KEYWORDS:
            return candidates
        keywords = _HINT_TO_DOC_KEYWORDS[hint]
        for c in candidates:
            title  = (c.get("title")  or c.get("doc_id") or "").lower()
            doc_id = (c.get("doc_id") or "").lower()
            if any(kw in title or kw in doc_id for kw in keywords):
                c["score"] = c["score"] * 2.5
        return candidates

    # ═══════════════════════════════════════════════════════════════
    #  GRAPH-PRIMARY HYBRID RETRIEVE
    #  Graph → primary (doc title / concept / section)
    #  Vector → secondary (fallback, semantic enrichment)
    #
    #  Score hierarchy:
    #    Doc title match  → +3.0  (хамгийн найдвартай)
    #    Concept match    → +2.0  (graph дагасан)
    #    Section match    → +1.5  (graph дагасан)
    #    Vector score     → 0-1.0 (semantic fallback)
    #
    #  Ингэснээр AMI_concept.docx зэрэг холбоогүй doc
    #  vector score өндөр байсан ч graph score байхгүй учир
    #  доороо үлдэнэ.
    # ═══════════════════════════════════════════════════════════════
    def _graph_doc_title_search(self, query_terms: List[str]) -> List[Dict[str, Any]]:
        """
        Doc title-д query term байвал тэр doc-ийн chunk-уудыг авна.
        Section title-д ч query term байвал score нэмнэ — зөв section дээр гарна.
        """
        if not query_terms:
            return []

        top = sorted([t for t in query_terms if len(t) >= 3], key=len, reverse=True)[:6]
        if not top:
            return []

        doc_cond = " OR ".join([f'toLower(d.title) CONTAINS "{t}"' for t in top])
        # Section title-д term байвал score 3.5, байхгүй бол 3.0
        sec_boost = " OR ".join([f'toLower(sec.title) CONTAINS "{t}"' for t in top])

        cypher = f"""
        MATCH (d:Doc)-[:HAS_SECTION]->(sec:Section)-[:HAS_CHUNK]->(c:Chunk)
        WHERE {doc_cond}
        WITH c, d, sec,
             CASE WHEN ({sec_boost}) THEN 3.5 ELSE 3.0 END AS base_score
        RETURN c.text AS text, c.doc_id AS doc_id, d.title AS title,
               sec.title AS section_title, c.order AS order, base_score
        ORDER BY base_score DESC, c.order ASC
        LIMIT 10
        """
        results = []
        try:
            with self.driver.session() as sess:
                for row in sess.run(cypher):
                    results.append({
                        "doc_id":        row["doc_id"],
                        "order":         int(row["order"] or 0),
                        "title":         row["title"],
                        "section_title": row["section_title"],
                        "text":          row["text"] or "",
                        "score":         float(row["base_score"]),
                        "source":        "graph_title",
                    })
        except Exception as e:
            logger.warning("graph_doc_title_search_failed | %s", e)
        return results

    def retrieve(self, query: str, needs_rerank: bool = False, doc_hint: str = None) -> List[Dict[str, Any]]:
        qkey = f"retrieve::{_normalize_query(query)}::{needs_rerank}"
        cached = self._cache_get(self._retrieve_cache, qkey)
        if cached is not None:
            return cached

        t0    = time.time()
        terms = _tokenize(query)
        seen: set = set()
        candidates: List[Dict[str, Any]] = []

        # ══ 1. GRAPH — Doc title match (score 3.0) ══════════════════
        # "жижүүрт залгаж болох уу?" → Doc.title-д "жижүүр" байна
        # → Хариуцлагатай жижүүрийн журам-аас chunk авна
        # AMI_concept.docx title-д "жижүүр" байхгүй → орохгүй
        graph_title = self._graph_doc_title_search(terms)
        for g in graph_title:
            key = (g["doc_id"], g["order"])
            if key not in seen:
                seen.add(key)
                candidates.append(g)

        # ══ 2. GRAPH — Section match (score 1.5-1.8) ════════════════════
        # Section title-д "суваг" байвал → тэр section-ийн chunk авна
        graph_section = self._graph_section_search(terms, doc_hint=doc_hint)
        for g in graph_section:
            key = (g["doc_id"], g["order"])
            if key not in seen:
                seen.add(key)
                candidates.append(g)
            else:
                # Score-ийг MAX-аар шинэчилнэ — section score өндөр бол replace
                for c in candidates:
                    if (c["doc_id"], c["order"]) == key:
                        if g["score"] > c["score"]:
                            c["score"] = g["score"]
                        else:
                            c["score"] += 0.3
                        break

        # ══ 3. GRAPH — Concept match (score 2.0) ════════════════════
        # Concept node-д "жижүүр" байвал → тэр chunk-ийг авна
        graph_concept = self._graph_concept_search(terms, doc_hint=doc_hint)
        for g in graph_concept:
            key = (g["doc_id"], g["order"])
            if key not in seen:
                seen.add(key)
                candidates.append(g)
            else:
                for c in candidates:
                    if (c["doc_id"], c["order"]) == key:
                        c["score"] += 0.5   # давхар match → score нэмнэ
                        break

        # ══ 4. VECTOR — semantic fallback (score 0-1.0) ═════════════
        # Graph-аас хангалттай chunk олдоогүй бол vector search нэмнэ.
        # Graph chunk аль хэдийн байвал vector score нэмэлт болгоно.
        vhits = self.vs.similarity_search_with_score(query, k=self.top_k)
        for doc, vscore in vhits:
            md     = doc.metadata or {}
            doc_id = md.get("doc_id")
            order  = int(md.get("order", 0) or 0)
            key    = (doc_id, order)
            text   = (doc.page_content or "").strip()
            sim    = 1.0 / (1.0 + float(vscore))
            kw     = _keyword_score(text, terms)
            v_score = (0.75 * sim) + (0.25 * min(kw / 6.0, 1.0))

            if key not in seen:
                # Graph-аас олдоогүй chunk → vector score-оор нэмнэ
                seen.add(key)
                candidates.append({
                    "doc_id":        doc_id,
                    "order":         order,
                    "title":         md.get("title"),
                    "section_title": md.get("section_title"),
                    "text":          text,
                    "score":         v_score,
                    "source":        "vector",
                })
            else:
                # Graph-аас олдсон chunk → vector score нэмэлт болгоно
                for c in candidates:
                    if (c["doc_id"], c["order"]) == key:
                        c["score"] += v_score * 0.3
                        break

        # ══ 4. doc_hint score boost — зөв doc-ийг давамгайлуулна ══
        # Graph title match-аас хамаарахгүйгээр hint-тэй doc-ийн score-ийг нэмэгдүүлнэ
        if doc_hint:
            candidates = self._boost_hint_docs(candidates, doc_hint)

        # ══ 5. Sort + section-aware dedup + truncate ═══════════════
        # Нэг doc-оос хэт олон chunk орвол зөв section доор дарагдана
        # Тиймээс: sort → doc бүрээс хамгийн өндөр score-той 3-ыг авна
        candidates.sort(key=lambda x: x["score"], reverse=True)

        # Doc бүрээс chunk авах — score >= 1.6 (graph_section) заавал орно
        doc_counts: Dict[str, int] = {}
        deduped: List[Dict[str, Any]] = []
        for c in candidates:
            did = c.get("doc_id", "")
            # score >= 1.6 (section match) → хязгааргүй орно
            # score < 1.6 (concept, vector) → doc limit 5
            if c.get("score", 0) >= 1.6 or doc_counts.get(did, 0) < 5:
                deduped.append(c)
                if c.get("score", 0) < 1.6:
                    doc_counts[did] = doc_counts.get(did, 0) + 1

        # Score-оор эцсийн эрэмбэлэлт
        deduped.sort(key=lambda x: x["score"], reverse=True)
        candidates = deduped[: (10 if needs_rerank else self.final_k)]

        # ══ 6. NEXT edge expand — тасарсан жагсаалт нөхнө ══════════
        # prev + next хоёуланг нэмнэ — жагсаалт, нөхцөлүүд бүрэн орно
        for c in candidates:
            neighbors = self._expand_with_next(c["doc_id"], c["order"])
            if neighbors:
                c["text"] += "\n" + "\n".join(neighbors)

        logger.info(
            "retrieve_done | q=%s | title=%s | concept=%s | section=%s | vector=%s | final=%s | ms=%s",
            query[:40], len(graph_title), len(graph_concept),
            len(graph_section), len(vhits), len(candidates),
            int((time.time() - t0) * 1000),
        )

        self._cache_set(self._retrieve_cache, qkey, candidates)
        return candidates

    # ─────────────────────── context builder ───────────────────────
    def _build_context(self, ctx_rows: List[Dict[str, Any]]) -> str:
        lines: List[str] = []
        total = 0
        for i, row in enumerate(ctx_rows, 1):
            src     = self._display_source(row)
            snippet = (row.get("text") or "").strip()
            if len(snippet) > self.max_snippet_chars:
                snippet = snippet[:self.max_snippet_chars] + "…"
            block = f"[{i}] {src}\n{snippet}"
            if total + len(block) > self.max_context_chars:
                break
            lines.append(block)
            total += len(block)
        return "\n\n".join(lines)

    def _format_sources(self, ctx_rows: List[Dict[str, Any]]) -> str:
        out, seen = [], set()
        for row in ctx_rows:
            line = f"- {self._display_source(row)}"
            if line not in seen:
                seen.add(line)
                out.append(line)
        return "\n".join(out)

    # ─────────────────────── answer ───────────────────────
    def answer(self, question: str) -> str:
        t0    = time.time()
        route = route_query(question)
        doc_hint = get_doc_hint(question)

        logger.info("answer_start | route=%s | doc_hint=%s", route.route, doc_hint)

        if route.route == "smalltalk":
            return (
                "Сайн байна уу! Би ASTRIA AI — байгууллагын дотоод мэдээллийн туслах.\n\n"
                "Дараах төрлийн асуултад хариулах боломжтой:\n"
                "- Журам, дүрэм, зааврын асуулт\n"
                "- Камер, POS, SMS системийн асуулт\n"
                "- Алдаа доголдол шийдвэрлэх зааврын асуулт\n"
                "- Өөрчлөлтийн болон хүлээж авах журмын асуулт\n\n"
                "Асуултаа бичнэ үү."
            )

        if route.route == "list_rules":
            rules = self._list_rules()
            if not rules:
                return "Одоогоор системд бүртгэлтэй журам олдсонгүй."
            return "Системд дараах журам байна:\n" + "\n".join(
                f"{i+1}. {n}" for i, n in enumerate(rules)
            )

        if route.route == "count_rules":
            return f"Системд нийт {self._count_rules()} журам бүртгэлтэй байна."

        answer_key = f"answer::{_normalize_query(question)}::{route.route}::{doc_hint}"
        cached = self._cache_get(self._answer_cache, answer_key)
        if cached:
            return cached

        if not route.needs_retrieval:
            return "Энэ төрлийн асуултад retrieval идэвхжээгүй байна."

        ctx_rows = self.retrieve(question, needs_rerank=route.needs_rerank, doc_hint=doc_hint)
        if not ctx_rows:
            return (
                "Таны асуултад хамаарах мэдээлэл мэдээллийн санд олдсонгүй.\n"
                "Холбогдох баримт бичиг нэмэгдсэний дараа дахин асуугаарай, "
                "эсвэл МТ хэлтэст хандана уу."
            )

        context = self._build_context(ctx_rows)
        sources = self._format_sources(ctx_rows)

        system_prompt = """Чи ASTRIA AI — байгууллагын дотоод мэдлэгийн туслах.

## ХАТУУ ДҮРМҮҮД

### Хариулт бичих
- ЗӨВХӨН доорх БАРИМТ БИЧГИЙН АГУУЛГА хэсгээс хариул
- Контекстэд байгаа үг, өгүүлбэр, жагсаалтыг ХУУЛЖ ашигла — өөрийн үгээр найруулж болохгүй
- Контекстэд байхгүй мэдээлэл нэмж болохгүй

### Тоо, хугацаа
- Тоо (0-2 цаг, 48 цаг г.м.), хугацаа, Р1-Р6, L1-L4 бүх утгыг контекстоос ХУУЛНА
- "Тодорхойгүй", "Хугацаа тодорхойгүй" гэж хэлэх ХОРИОТОЙ

### Жагсаалт
- Р1–Р6, L1–L4, суваг жагсаалт, бичиг баримт жагсаалт — БҮГДИЙГ жагсаа, нэг ч орхиж болохгүй

### Хавсралт
- "Хавсралт 2", "Хавсралт 3" гэж контекстэд байвал ЗААВАЛ тэр дугаарыг бич

### Формат
- Монгол хэлээр, товч, тодорхой
- Хариултын эцэст "Эх сурвалж:" жагсаа"""

        user_prompt = f"""## АСУУЛТ
{question}

## БАРИМТ БИЧГИЙН АГУУЛГА
{context}

## ДААЛГАВАР
Дээрх БАРИМТ БИЧГИЙН АГУУЛГА-д үндэслэн асуултад хариул.

ЧУХАЛ АНХААРУУЛГА — эдгээрийг ЗААВАЛ дагах:
- Хугацаа (цаг, өдөр, хоног) байвал ЯАГЧ тэр тоог бич — "тодорхойгүй" гэж болохгүй
- Жагсаалт байвал агуулгад байгаа БҮГДИЙГ дугаарлан бич — товчилж болохгүй
- Суваг байвал ЯГ тэр сувгуудыг бич (Call center, helpdesk, Outlook г.м.)
- Хоригдсон зүйлсийн жагсаалт байвал БҮГДИЙГ бич
- Алхам байвал БҮГДИЙГ дугаарлан бич
- Р1-Р6 ЭРЭМБЭ байвал "Р1 – Яаралтай /тайлбар/" хэлбэрээр бүгдийг жагсаа
- L1 L2 L3 L4 ТҮВШИН байвал бүгдийг хугацаатай жагсаа
- "Тийм/Үгүй" асуултад эхлээд шууд хариулаад дараа нь тайлбарла
- Зохиож нэмж болохгүй — зөвхөн агуулгад байгааг бич

Эцэст нь "Эх сурвалж:" гэж бичээд эх сурвалжуудыг жагсаа."""

        response = self.llm.invoke([
            {"role": "system", "content": system_prompt},
            {"role": "user",   "content": user_prompt},
        ])

        answer = response.content if hasattr(response, "content") else str(response)
        answer = self._clean_answer_source_labels(answer)
        if "Эх сурвалж" not in answer:
            answer = f"{answer}\n\nЭх сурвалж:\n{sources}"
        answer = self._clean_answer_source_labels(answer)

        self._cache_set(self._answer_cache, answer_key, answer)
        logger.info("answer_done | route=%s | ms=%s", route.route, int((time.time()-t0)*1000))
        return answer