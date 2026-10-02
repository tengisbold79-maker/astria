import os
import re
import time
import logging
import warnings

logging.getLogger("neo4j.notifications").setLevel(logging.ERROR)
logging.getLogger("neo4j").setLevel(logging.ERROR)
warnings.filterwarnings("ignore", module="neo4j")
from typing import List, Tuple, Dict, Any, Optional

from langchain_community.vectorstores import Neo4jVector
from langchain_core.documents import Document
from neo4j import GraphDatabase

from backend.rag.embeddings import get_embeddings, get_llm
from backend.rag.query_router import route_query, get_doc_hint

try:
    from backend.rag.query_router import detect_doc_types
except ImportError:
    detect_doc_types = lambda q: None

try:
    from backend.rag.clause_retriever import VectorGraphRetriever, clean_doc_title
except ImportError:
    VectorGraphRetriever = None

try:
    from backend.rag.graph_retriever import GraphRetriever, clean_doc_title
except ImportError as e:
    GraphRetriever = None
    clean_doc_title = lambda s: s
    logging.getLogger(__name__).warning(
        "graph_retriever импортлож чадсангүй, Clause traversal УНТАРСАН | %s", e)
from backend.core.config import (
    NEO4J_URI, NEO4J_USER, NEO4J_PASSWORD,
    VEC_INDEX_NAME, VEC_NODE_LABEL, VEC_TEXT_PROP, VEC_EMB_PROP,
)

try:
    from backend.rag.org_config import ORG_CONFIG
except ImportError:
    ORG_CONFIG = {}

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

        # ── Clause traversal: Chunk хайлтыг ОРЛОХГҮЙ, дээр нь давхарга ──
        self.use_traversal = (
            os.getenv("GRAPH_TRAVERSAL", "true").lower() == "true"
            and GraphRetriever is not None)
        self.traversal_k = int(os.getenv("RAG_TRAVERSAL_K", "8"))
        self._vec_retriever = None
        if self.use_traversal and VectorGraphRetriever is not None:
            try:
                from backend.ingest.clause_vectors import clause_index_ready
                if clause_index_ready(self.driver):
                    self._vec_retriever = VectorGraphRetriever(driver=self.driver)
                    logger.info("clause_retrieval | vector горим")
            except Exception as e:
                logger.warning("clause_vector_init_failed | %s", e)
        self._graph_retriever = (
            GraphRetriever(driver=self.driver) if self.use_traversal else None)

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
        title = clean_doc_title((row.get("title") or row.get("doc_id") or "Doc").strip())
        clause = (row.get("clause") or "").strip()
        if clause:
            return f"{title}, {clause}"
        section = (row.get("section_title") or "").strip()
        if not section or section.lower() == "body":
            return title
        return f"{title} / {section}"

    def _is_refusal(self, answer: str) -> bool:
        if not answer:
            return True
        head = answer[:220].lower()
        for kw in ("олдсонгүй", "байхгүй байна", "агуулаагүй",
                   "хариулах боломжгүй", "мэдээлэл алга",
                   "санд ороогүй", "тусгагдаагүй"):
            if kw in head:
                return True
        return False

    def _answer_aggregation(self, question: str) -> Optional[str]:
        from backend.rag.graph_retriever import extract_query_terms

        terms = [t for t in extract_query_terms(question) if len(t) >= 4]
        if not terms:
            return None

        ch = self._answer_changes(question)
        if ch:
            return ch

        ob = self._answer_obligations(question, getattr(self, "_access", "admin"))
        if ob:
            return ob

        party = self._answer_contracts(question, getattr(self, "_access", "admin"))
        if party:
            return party

        code_m = re.search(
            r"[A-ZА-ЯӨҮ]{1,3}\d?\s*-\s*[A-ZА-ЯӨҮ]{2,4}\s*-\s*\d+", question, re.I)
        if code_m:
            code = re.sub(r"\s*-\s*", "-", " ".join(code_m.group(0).split()).upper())
            rows = self._cypher("""
                MATCH (d:Doc)-[:REFERENCES_DOC]->(t:DocRef {code:$code})
                RETURN coalesce(d.title, d.doc_id) AS title, d.reg_code AS code
                ORDER BY coalesce(d.reg_code, d.doc_id)
            """, code=code)
            if rows:
                missing = self._cypher("""
                    MATCH (d:Doc)
                    WHERE NOT (d)-[:REFERENCES_DOC]->(:DocRef {code:$code})
                      AND coalesce(d.reg_code,'') <> $code
                    RETURN coalesce(d.title, d.doc_id) AS title
                    ORDER BY title
                """, code=code)
                out = [f"{code}-ыг нийт {len(rows)} баримт бичиг эшилсэн байна:", ""]
                for i, r in enumerate(rows, 1):
                    out.append(f"{i}. {clean_doc_title(r['title'])}"
                               + (f" ({r['code']})" if r["code"] else ""))
                if missing:
                    out.append("")
                    out.append(f"Эшлээгүй {len(missing)} баримт:")
                    for r in missing:
                        out.append(f"- {clean_doc_title(r['title'])}")
                out.append("")
                out.append("Эх сурвалж: баримт бүрийн хамаарах баримт бичгийн хүснэгт")
                return "\n".join(out)

        rows = self._cypher("""
            MATCH (d:Doc)-[:HAS_FIELD]->(f:DocField)
            WITH d, f, reduce(s = 0, t IN $terms |
                s + CASE WHEN f.label_lower CONTAINS t THEN 1 ELSE 0 END) AS hit
            WHERE hit > 0
            RETURN coalesce(d.title, d.doc_id) AS title, d.reg_code AS code,
                   f.label AS label, f.value AS value, hit AS hit
            ORDER BY hit DESC, label
        """, terms=terms)
        if not rows:
            return None

        labels = {r["label"] for r in rows}
        docs_covered = {r["title"] for r in rows}
        total = self._cypher("MATCH (d:Doc) RETURN count(d) AS n")
        n_docs = total[0]["n"] if total else 0

        if len(docs_covered) < max(2, n_docs * 0.5):
            return None

        grouped: Dict[str, List[str]] = {}
        for r in rows:
            grouped.setdefault(r["label"], [])
            if r["value"] not in grouped[r["label"]]:
                grouped[r["label"]].append(r["value"])

        out = [f"Системд бүртгэлтэй {len(docs_covered)} баримт бичгээс:", ""]
        for label in sorted(grouped, key=lambda x: -len(grouped[x])):
            vals = grouped[label]
            if len(vals) == 1:
                out.append(f"{label}: {vals[0]}")
            else:
                out.append(f"{label}:")
                for v in vals:
                    holders = sorted({clean_doc_title(r["title"]) for r in rows
                                      if r["label"] == label and r["value"] == v})
                    suffix = "" if len(holders) == len(docs_covered) else \
                        f"  ({', '.join(holders[:3])}{'...' if len(holders) > 3 else ''})"
                    out.append(f"  - {v}{suffix}")

        out.append("")
        out.append("Эх сурвалж:")
        for t in sorted(docs_covered):
            out.append(f"- {clean_doc_title(t)} — {', '.join(sorted(labels))} хүснэгт")
        return "\n".join(out)

    _FIN_LEVELS = ("finance", "admin")

    def _answer_changes(self, question: str) -> Optional[str]:
        q = question.lower().replace("ё", "е")
        if not any(k in q for k in ("өөрчлөл", "нэмэлт", "хувилбар",
                                    "юу өөрчлөгд", "нөлөөл")):
            return None
        try:
            from backend.ingest.amendment_diff import recent_changes
        except ImportError:
            return None

        rows = recent_changes(self.driver)
        if not rows:
            return None

        out = [f"Сүүлийн үеийн {len(rows)} өөрчлөлт илэрлээ.", ""]
        for i, r in enumerate(rows, 1):
            tag = "[материаллаг]" if r.get("material") else "[бага]"
            out.append(f"{i}. {tag} {clean_doc_title(r['amendment'])}")
            out.append(f"   үндсэн гэрээ: {clean_doc_title(r['base'])}"
                       f"  ({r['n']} заалт)")
            for sm in (r.get("samples") or []):
                if sm:
                    out.append(f"   {sm}")
        out.append("")
        out.append("Эх сурвалж:")
        for r in rows:
            out.append(f"- {clean_doc_title(r['amendment'])}")
        return "\n".join(out)

    def _answer_obligations(self, question: str,
                            access_level: str = "admin") -> Optional[str]:
        q = question.lower().replace("ё", "е")
        money_ok = (access_level or "basic").lower() in self._FIN_LEVELS

        want_exposure = any(k in q for k in
                            ("алданги", "торгууль", "эрсдэл", "exposure",
                             "хэдэн төгрөг алдаж", "санхүүгийн эрсдэл"))
        want_deadline = any(k in q for k in
                            ("хугацаа", "deadline", "анхаарах", "хэзээ хүртэл",
                             "ойрын", "удахгүй"))
        want_renewal = any(k in q for k in
                           ("автомат сунгал", "автоматаар сунга", "сунгалт"))

        if not (want_exposure or want_deadline or want_renewal):
            return None

        try:
            from backend.ingest.obligation_extractor import (
                deadlines, exposure, by_kind)
        except ImportError:
            return None

        if want_renewal:
            rows = by_kind(self.driver, "renewal")
            if not rows:
                return None
            out = [f"Автомат сунгалттай {len(rows)} заалт илэрлээ.", ""]
            for i, r in enumerate(rows, 1):
                out.append(f"{i}. {r['party']} — заалт {r['clause']}")
                out.append(f"   {r['action']}"
                           + (f" ({r['due_text']})" if r["due_text"] else ""))
            out.append("")
            out.append("Эх сурвалж:")
            for r in rows:
                out.append(f"- {clean_doc_title(r['source'])} — заалт {r['clause']}")
            return "\n".join(out)

        if want_exposure:
            rows = exposure(self.driver)
            if not rows:
                return None
            out = [f"Алдангийн нөхцөлтэй {len(rows)} гэрээ илэрлээ.", ""]
            for i, r in enumerate(rows, 1):
                line = f"{i}. {r['party']} — заалт {r['clause']}, алданги {r['pct']}%"
                if money_ok:
                    line += f" → хоногт {r['per_day']:,.0f}₮"
                out.append(line)
            if money_ok:
                worst = rows[0]
                out.append("")
                out.append(f"Хамгийн өндөр эрсдэл: {worst['party']} — "
                           f"30 хоног хоцорвол {worst['per_day'] * 30:,.0f}₮")
            else:
                out.append("")
                out.append("Мөнгөн дүнг харах эрх танд байхгүй байна.")
            out.append("")
            out.append("Эх сурвалж:")
            for r in rows:
                out.append(f"- {clean_doc_title(r['source'])} — заалт {r['clause']}")
            return "\n".join(out)

        rows = deadlines(self.driver, days=int(os.getenv("OBLIGATION_DAYS", "90")))
        if not rows:
            return None
        out = [f"Ойрын хугацаанд анхаарах {len(rows)} үүрэг:", ""]
        for i, r in enumerate(rows, 1):
            mark = "[!] " if r.get("critical") else "    "
            out.append(f"{mark}{i}. {r['party']} — {r['contract']} "
                       f"({r['days_left']} хоног үлдсэн)")
            out.append(f"       заалт {r['clause']}: {r['action']}")
        out.append("")
        out.append("Эх сурвалж:")
        for r in rows:
            out.append(f"- {clean_doc_title(r['source'])} — заалт {r['clause']}")
        return "\n".join(out)

    def _answer_contracts(self, question: str,
                          access_level: str = "admin") -> Optional[str]:
        can_see_money = (access_level or "basic").lower() in self._FIN_LEVELS
        q = question.lower().replace("ё", "е")
        wants_list = any(k in q for k in
                         ("бүх гэрээ", "гэрээг харуул", "гэрээнүүд", "ямар гэрээ",
                          "хэдэн гэрээ", "гэрээний жагсаалт"))
        wants_exp = any(k in q for k in
                        ("дуусах", "дуусна", "хугацаа дуус", "сунгах",
                         "хугацаа нь дуус", "ойрын хугацаанд"))
        if not (wants_list or wants_exp):
            return None
        if wants_exp and not wants_list:
            wants_list = False

        try:
            from backend.ingest.contract_entities import (
                contracts_of, expiring, find_party)
        except ImportError:
            return None

        from datetime import date

        def fmt(r):
            bits = [r.get("label") or "Гэрээ"]
            if r.get("amount"):
                if can_see_money:
                    bits.append(f"{r['amount']:,.0f} {r.get('currency') or ''}".strip())
                else:
                    bits.append("дүн: нуугдсан")
            if r.get("end_date"):
                try:
                    left = (date.fromisoformat(r["end_date"]) - date.today()).days
                    bits.append(f"дуусах {r['end_date']}"
                                + (f" ({left} хоног үлдсэн)" if 0 <= left <= 120 else ""))
                except ValueError:
                    bits.append(f"дуусах {r['end_date']}")
            return " — ".join(bits)

        if wants_list and not wants_exp:
            skip = {"бүх", "гэрээ", "гэрээг", "харуул", "ямар", "хэдэн",
                    "гэрээний", "жагсаалт", "гэрээнүүд", "бүхий"}
            cand = None
            for token in re.findall(r"[A-Za-zА-Яа-яӨҮөүЁё][\w\-]{2,}", question):
                if token.lower() in skip:
                    continue
                hits = find_party(self.driver, token)
                if hits:
                    cand = hits[0]["name"]
                    break
            if not cand:
                return None
            rows = contracts_of(self.driver, cand)
            if not rows:
                return None
            out = [f"{cand} — нийт {len(rows)} гэрээ илэрлээ.", ""]
            for i, r in enumerate(rows, 1):
                out.append(f"{i}. {fmt(r)}")
            dated = [r for r in rows if r.get("end_date")]
            if dated:
                nearest = dated[0]
                try:
                    left = (date.fromisoformat(nearest["end_date"]) - date.today()).days
                    if 0 <= left <= 120:
                        out.append("")
                        out.append(f"Анхаар: {nearest.get('label')} "
                                   f"{left} хоногийн дараа дуусна.")
                except ValueError:
                    pass
            out.append("")
            if not can_see_money and any(r.get("amount") for r in rows):
                out.append("Гэрээний мөнгөн дүнг харах эрх танд байхгүй байна. "
                           "Шаардлагатай бол санхүү эсвэл админд хандана уу.")
                out.append("")
            out.append("Эх сурвалж:")
            for r in rows:
                out.append(f"- {clean_doc_title(r['source'])}")
            return "\n".join(out)

        rows = expiring(self.driver, days=int(os.getenv("CONTRACT_EXPIRY_DAYS", "60")))
        if not rows:
            return None
        out = [f"Ойрын хугацаанд дуусах {len(rows)} гэрээ:", ""]
        for i, r in enumerate(rows, 1):
            out.append(f"{i}. {r['party']} — {fmt(r)}")
        out.append("")
        out.append("Эх сурвалж:")
        for r in rows:
            out.append(f"- {clean_doc_title(r['source'])}")
        return "\n".join(out)

    def _cypher(self, query: str, **params) -> List[Dict[str, Any]]:
        try:
            with self.driver.session() as s:
                return s.run(query, **params).data()
        except Exception as e:
            logger.warning("aggregation_cypher_failed | %s", e)
            return []

    def _extract_cited_rows(self, answer: str, ctx_rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        """LLM хариултдаа [1], [3] гэж ишилсэн context мөрүүдийг буцаана."""
        if not answer:
            return []
        nums = set()
        for m in re.finditer(r"\[(\d{1,2})\]", answer):
            nums.add(int(m.group(1)))
        if not nums:
            return []
        return [r for i, r in enumerate(ctx_rows, 1) if i in nums]

    def _strip_citation_markers(self, answer: str) -> str:
        """Хариултаас [1], [2] тэмдэглэгээг арилгана — дотоод дугаар тул
        хэрэглэгчид утгагүй. Эх сурвалж нь доор нэр/заалтаар гарна."""
        if not answer:
            return answer
        out = re.sub(r"\s*\[\d{1,2}\]", "", answer)
        return re.sub(r"[ \t]{2,}", " ", out)

    def _strip_llm_sources(self, answer: str) -> str:
        """LLM-ийн өөрөө бичсэн 'Эх сурвалж:' хэсгийг бүхэлд нь хасна."""
        if not answer:
            return answer
        m = re.search(r"\n\s*\**\s*Эх\s+сурвалж\s*:?", answer, flags=re.IGNORECASE)
        if m:
            answer = answer[: m.start()]
        return answer.rstrip()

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
    def _get_doc_keywords(self, doc_hint: str) -> List[str]:
        """Neo4j-аас doc_hint-д тохирох doc_id, title-г динамикаар татна."""
        if not doc_hint:
            return []
        try:
            cypher = """
            MATCH (d:Doc)
            WHERE d.doc_id = $hint
               OR toLower(d.doc_id) CONTAINS $hint_lower
               OR toLower(d.title)  CONTAINS $hint_lower
            RETURN d.doc_id AS doc_id, d.title AS title
            LIMIT 5
            """
            with self.driver.session() as s:
                rows = s.run(cypher,
                             hint=doc_hint,
                             hint_lower=doc_hint.lower().replace("_", " ")).data()
            kws = []
            for r in rows:
                if r.get("doc_id"):
                    kws.append(r["doc_id"].lower())
                if r.get("title"):
                    kws.append(r["title"].lower())
            return list(set(kws)) if kws else [doc_hint.lower()]
        except Exception as e:
            logger.warning("get_doc_keywords_failed | %s", e)
            return [doc_hint.lower()]

    def _graph_section_search(self, query_terms: List[str], doc_hint: str = None) -> List[Dict[str, Any]]:
        if not doc_hint:
            return []

        kws = self._get_doc_keywords(doc_hint)
        if not kws:
            return []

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
        if not hint:
            return candidates
        keywords = self._get_doc_keywords(hint)
        if not keywords:
            return candidates
        for c in candidates:
            title  = (c.get("title")  or c.get("doc_id") or "").lower()
            doc_id = (c.get("doc_id") or "").lower()
            if any(kw in title or kw in doc_id for kw in keywords):
                # 2.5x байсан — зөв hint үед ч заалтуудыг дарж, буруу hint
                # үед бүхэл хариултыг буруу баримт руу шилжүүлдэг байв.
                c["score"] = c["score"] * float(os.getenv("RAG_HINT_BOOST", "1.8"))
        return candidates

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

    def _clause_traversal_search(self, query: str, doc_hint: str = None) -> List[Dict[str, Any]]:
        """Concept -> Clause -> хөндлөн баримт. Chunk биш ЗААЛТ буцаана."""
        if not self._graph_retriever and not self._vec_retriever:
            return []
        try:
            if self._vec_retriever is not None:
                hits = self._vec_retriever.retrieve(
                    query, doc_hint=doc_hint, max_total=self.traversal_k,
                    doc_types=detect_doc_types(query))
                if hits:
                    return [{
                        "doc_id": h.doc_id, "order": -1, "clause": h.number,
                        "title": h.doc_title, "section_title": h.section_title,
                        "text": h.text or "",
                        "score": 2.0 + float(h.score) * 2.0,
                        "source": "clause_traversal", "reason": h.reason,
                    } for h in hits]
            hits = self._graph_retriever.retrieve(
                query, doc_hint=doc_hint, max_total=self.traversal_k)
        except Exception as e:
            logger.warning("clause_traversal_failed | %s", e)
            return []
        results = []
        for h in hits:
            base = 2.6 if h.reason == "concept" else 2.0
            results.append({
                "doc_id": h.doc_id, "order": -1, "clause": h.number,
                "title": h.doc_title, "section_title": h.section_title,
                "text": h.text or "",
                # min(score*0.2, 1.0) байсан — 1.0-д ШАХАГДАЖ graph_retriever-ийн
                # эрэмбэ БҮРЭН алдагддаг байв: оноо 10-тай "4.1.1" ба оноо
                # 6-тай "1.1" хоёулаа 1.0 болж тэнцэнэ. Одоо ялгаа хадгалагдана.
                "score": base + min(float(h.score) * 0.15, 3.0),
                "source": "clause_traversal", "reason": h.reason,
            })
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

        # ══ 3.5 CLAUSE TRAVERSAL — заалтын түвшний хайлт ════════════
        clause_hits = (self._clause_traversal_search(query, doc_hint)
                       if self.use_traversal else [])
        for g in clause_hits:
            key = (g["doc_id"], f"clause:{g['clause']}")
            if key not in seen:
                seen.add(key)
                candidates.append(g)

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
        limit = 10 if needs_rerank else self.final_k
        final = deduped[:limit]

        # Clause мөрд БАТАЛГААТ БАЙР — graph_title 3.0-3.5 оноотой олон мөр
        # буцаавал заалтууд хязгаараас шахагдаж, traversal ажилласан ч
        # хариултад харагдахгүй болно.
        if self.use_traversal:
            reserved = int(os.getenv("RAG_CLAUSE_RESERVED", "3"))
            in_final = {id(c) for c in final}
            missing = [c for c in deduped
                       if c.get("source") == "clause_traversal" and id(c) not in in_final][:reserved]
            if missing:
                keep = [c for c in final if c.get("source") == "clause_traversal"]
                others = [c for c in final if c.get("source") != "clause_traversal"]
                drop_n = min(len(missing), max(len(others) - 1, 0))
                others = others[: len(others) - drop_n] if drop_n else others
                final = keep + others + missing
                final.sort(key=lambda x: x["score"], reverse=True)
                final = final[:limit]

        candidates = final

        # ══ 6. NEXT edge expand — тасарсан жагсаалт нөхнө ══════════
        # prev + next хоёуланг нэмнэ — жагсаалт, нөхцөлүүд бүрэн орно
        for c in candidates:
            # Clause мөр Chunk биш тул NEXT ирмэг байхгүй — алгасна
            if c.get("source") == "clause_traversal" or c.get("order", 0) < 0:
                continue
            neighbors = self._expand_with_next(c["doc_id"], c["order"])
            if neighbors:
                c["text"] += "\n" + "\n".join(neighbors)

        logger.info(
            "retrieve_done | q=%s | title=%s | concept=%s | section=%s | "
            "clause=%s | vector=%s | final=%s | ms=%s",
            query[:40], len(graph_title), len(graph_concept),
            len(graph_section), len(clause_hits), len(vhits), len(candidates),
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

    @staticmethod
    def _clause_sort_key(num: str):
        """'2.1.12' нь '2.1.7'-оос ХОЙНО эрэмбэлэгдэнэ (текстээр биш тоогоор)."""
        try:
            return tuple(int(p) for p in num.split("."))
        except ValueError:
            return (9999,)

    def _format_sources(self, ctx_rows: List[Dict[str, Any]]) -> str:
        """Эх сурвалжийг БАРИМТААР БҮЛЭГЛЭНЭ — нэг баримт 6-8 мөрөөр
        давтагдвал уншихад төвөгтэй."""
        grouped, order = {}, []
        for row in ctx_rows:
            title = clean_doc_title((row.get("title") or row.get("doc_id") or "Doc").strip())
            if title not in grouped:
                grouped[title] = {"clauses": set(), "sections": set()}
                order.append(title)
            clause = (row.get("clause") or "").strip()
            if clause:
                grouped[title]["clauses"].add(clause)
            else:
                sec = (row.get("section_title") or "").strip()
                if sec and sec.lower() != "body":
                    grouped[title]["sections"].add(sec)

        lines = []
        for title in order:
            info = grouped[title]
            cl = sorted(info["clauses"], key=self._clause_sort_key)
            if cl:
                lines.append(f"- {title} — заалт {', '.join(cl)}")
            elif info["sections"]:
                lines.append(f"- {title} / {'; '.join(sorted(info['sections'])[:2])}")
            else:
                lines.append(f"- {title}")
        return "\n".join(lines)

    # ─────────────────────── answer ───────────────────────
    def answer(self, question: str, access_level: str = "admin") -> str:
        self._access = (access_level or "basic").lower()
        t0    = time.time()
        route = route_query(question)
        doc_hint = get_doc_hint(question)

        logger.info("answer_start | route=%s | doc_hint=%s", route.route, doc_hint)

        if route.route == "smalltalk":
            return (
                "Сайн байна уу! Би ASTRIA AI — байгууллагын дотоод мэдээллийн туслах.\n\n"
                "Асуултаа бичнэ үү."
            )

        if route.route == "list_rules":
            rules = self._list_rules()
            if not rules:
                return "Одоогоор системд бүртгэлтэй журам олдсонгүй."
            return "Системд дараах журам байна:\n" + "\n".join(
                f"{i+1}. {n}" for i, n in enumerate(rules)
            )

        agg = self._answer_aggregation(question)
        if agg:
            return agg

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

        strong_sources = {"graph_title", "graph_concept", "graph_section",
                          "clause_traversal"}
        has_strong = any((r.get("source") or "") in strong_sources for r in ctx_rows)
        max_score = max((r.get("score") or 0.0) for r in ctx_rows)
        min_confident = float(os.getenv("RAG_MIN_CONFIDENT_SCORE", "0.85"))
        if not has_strong and max_score < min_confident:
            return (
                "Таны асуултад тодорхой хариулт мэдээллийн санд байгаа "
                "баримт бичгүүдээс олдсонгүй.\n"
                "Магадгүй энэ мэдээлэл өөр журамд (жишээ нь Хүний нөөцийн "
                "журам) хамаарах эсвэл систем дэх баримт бичигт тусгагдаагүй "
                "байж болно."
            )

        context = self._build_context(ctx_rows)
        sources = self._format_sources(ctx_rows)

        # ── Neo4j-аас байгууллагын онцлог автоматаар илрүүлнэ ──────────
        # Hardcode байхгүй — шинэ байгууллагад тохирно
        ai_name  = ORG_CONFIG.get("ai_name", "AI Туслах")
        language = ORG_CONFIG.get("language", "Монгол")
        support  = ORG_CONFIG.get("support_contact", "Холбогдох хэлтэст хандана уу.")

        try:
            patterns = self._detect_org_patterns() if hasattr(self, "_detect_org_patterns") else {}
        except Exception:
            patterns = {}

        p_codes  = patterns.get("priority_codes", [])
        l_codes  = patterns.get("level_codes", [])
        channels = patterns.get("support_channels", [])
        attachment = patterns.get("attachment", "Хавсралт")

        priority_rule = f"- {'–'.join(p_codes)} ЭРЭМБЭ байвал бүгдийг жагсаа\n" if p_codes else ""
        level_rule    = f"- {' '.join(l_codes)} ТҮВШИН байвал бүгдийг хугацаатай жагсаа\n" if l_codes else ""
        channel_rule  = f"- Суваг байвал ЯГ тэр сувгуудыг бич ({', '.join(channels)})\n" if channels else ""

        system_prompt = f"""Чи {ai_name} — байгууллагын дотоод мэдлэгийн туслах.

## ХАТУУ ДҮРМҮҮД

### Хариулт бичих
- ЗӨВХӨН доорх БАРИМТ БИЧГИЙН АГУУЛГА хэсгээс хариул
- Контекстэд байгаа үг, өгүүлбэр, жагсаалтыг ХУУЛЖ ашигла
- Контекстэд байхгүй мэдээлэл нэмж болохгүй

### Тоо, хугацаа
- Тоо, хугацаа бүх утгыг контекстоос ХУУЛНА
- "Тодорхойгүй", "Хугацаа тодорхойгүй" гэж хэлэх ХОРИОТОЙ

### Жагсаалт
- Жагсаалт байвал БҮГДИЙГ жагсаа, нэг ч орхиж болохгүй

### {attachment}
- "{attachment}" гэж контекстэд байвал ЗААВАЛ тэр дугаарыг бич

### Формат
- {language} хэлээр, товч, тодорхой
### Хориглох заалт (ЧУХАЛ)
- "хориглоно", "болохгүй", "хориглох" гэсэн заалт бол ХОРИГ. Түүнийг
  шаардлага болгож ЭСРЭГЭЭР нь бүү бич
- Жишээ: "8-аас бага байхыг хориглоно" гэдгийг "8-аас бага байх ёстой"
  гэж бичих нь БУРУУ. Зөв нь "хамгийн багадаа 8 байх ёстой"
- Хориг ба шаардлага хоёулаа байвал ШААРДЛАГЫГ гол болгож хариул

### Ишлэл (ЗААВАЛ)
- Хариултын өгүүлбэр бүрийн эцэст ашигласан хэсгийн дугаарыг [n] хэлбэрээр бич
- Хэсгүүдийн өгүүлбэрийг ХООРОНД НЬ БҮҮ хольж нэгтгэ — утга гажуудна
- Асуултад шууд хариулсан хэсэг байвал ТҮҮНИЙГ л ашигла, бусдыг орхи
- Хэрэв өгөгдсөн хэсгүүд асуултад хариулахгүй бол ЗӨВХӨН "Энэ асуултын хариулт баримт бичгийн санд олдсонгүй." гэж бич, өөр юу ч нэмэхгүй, ишлэл тавихгүй
- "Эх сурвалж" гэсэн хэсэг бичихгүй — систем өөрөө нэмнэ"""

        user_prompt = f"""## АСУУЛТ
{question}

## БАРИМТ БИЧГИЙН АГУУЛГА
{context}

## ДААЛГАВАР
Дээрх БАРИМТ БИЧГИЙН АГУУЛГА-д үндэслэн асуултад хариул.

ЧУХАЛ АНХААРУУЛГА:
- Хугацаа байвал ЯАГЧ тэр тоог бич — "тодорхойгүй" гэж болохгүй
- Жагсаалт байвал БҮГДИЙГ дугаарлан бич
{priority_rule}{level_rule}{channel_rule}- Алхам байвал БҮГДИЙГ дугаарлан бич
- "Тийм/Үгүй" асуултад эхлээд шууд хариулаад дараа нь тайлбарла
- Зохиож нэмж болохгүй

"Эх сурвалж" хэсэг бичихгүй — системээс автоматаар нэмэгдэнэ."""

        response = self.llm.invoke([
            {"role": "system", "content": system_prompt},
            {"role": "user",   "content": user_prompt},
        ])

        answer = response.content if hasattr(response, "content") else str(response)
        answer = self._clean_answer_source_labels(answer)
        # LLM заримдаа зааврыг үл ойшоон "Эх сурвалж: [1], [2]" гэж бичдэг —
        # тэр дугаар хэрэглэгчид юу ч хэлэхгүй тул хасаад, бодит нэр/заалттай
        # жагсаалтыг ҮРГЭЛЖ өөрсдөө хавсаргана.
        # ГЭХДЭЭ: бүх 8 context мөрийг жагсаавал хэрэглэгч "аль нь юм бэ"
        # гэж эргэлзэнэ. LLM хариултдаа [n] гэж ишилсэн мөрүүдийг ялгаж,
        # ЗӨВХӨН тэдгээрийг эх сурвалж болгоно. Ишлэлгүй бол бүгдийг үлдээнэ.
        used_rows = self._extract_cited_rows(answer, ctx_rows)
        answer_stripped = self._strip_llm_sources(answer)
        answer_stripped = self._strip_citation_markers(answer_stripped)
        if self._is_refusal(answer_stripped) and not used_rows:
            return self._clean_answer_source_labels(answer_stripped)
        sources = self._format_sources(used_rows if used_rows else ctx_rows)
        answer = f"{answer_stripped}\n\nЭх сурвалж:\n{sources}"
        answer = self._clean_answer_source_labels(answer)

        self._cache_set(self._answer_cache, answer_key, answer)
        logger.info("answer_done | route=%s | ms=%s", route.route, int((time.time()-t0)*1000))
        return answer