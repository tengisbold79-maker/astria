# backend/rag/graph_retriever.py
"""
graph_retriever.py — Concept-д суурилсан GRAPH TRAVERSAL хайлт (Багц 3)

retriever.py-ээс ЮУГААРАА ЯЛГААТАЙ ВЭ:
  retriever.py       → vector similarity. "Асуулттай төстэй текст" олно.
                       Нэг баримтын дотроос хамгийн ойрхон хэсгүүдийг буцаана.
  graph_retriever.py → графыг ДАГАЖ явна. Асуултын ойлголтоос эхлээд
                       ӨӨР ӨӨР БАРИМТ дахь холбогдох заалтууд руу хөтөлнө.

Жишээ: "нууц үгийн шаардлага юу вэ?"
  vector   → Нууц үгийн бодлогоос хамгийн төстэй 4 хэсэг
  traversal→ "нууц үг" ойлголт -> Нууц үгийн бодлого 2.1, Хандалтын
             хяналтын бодлого 3.4, Төгсгөлийн төхөөрөмжийн бодлого 2.2 ...
             = 3 өөр баримтын ТОДОРХОЙ ЗААЛТУУД, дугаартайгаа

Хоёр давхарга traversal:
  1-р алхам: Асуулт -> Concept -> Clause (үндсэн олдоц)
  2-р алхам: Олдсон Clause-аас өргөжүүлэх:
             - REFERENCES ирмэг дагах (иш татсан заалт)
             - ижил Concept-тэй бусад баримтын заалт (хөндлөн холбоос)

Буцаах утга нь эх сурвалжтай: доc_id, заалтын дугаар, текст.
"""

import re
import logging
from dataclasses import dataclass, field
from typing import List, Dict, Any, Optional

from neo4j import GraphDatabase

from backend.core.config import NEO4J_URI, NEO4J_USER, NEO4J_PASSWORD

logger = logging.getLogger(__name__)


def clean_doc_title(title: str) -> str:
    """Файлын нэрийг хүн уншихад ойлгомжтой болгоно.

    "21. L1-POL-26 Зөөврийн мэдээллийн хэрэгсэл ашиглах бодлого.docx"
        -> "Зөөврийн мэдээллийн хэрэгсэл ашиглах бодлого"
    """
    t = (title or "").strip()
    t = re.sub(r"\.(docx|pdf|pptx|xlsx|txt)$", "", t, flags=re.IGNORECASE)
    t = re.sub(r"\s*\(\d+\)$", "", t)                  # "(1)" хуулбарын тэмдэг
    t = re.sub(r"^\s*\d+\.\s*", "", t)                 # "21. " эхний дугаар
    t = re.sub(r"^\s*L\d+-[A-Z]{2,4}-\d+\s*", "", t)   # "L1-POL-26 " код
    return t.strip() or (title or "").strip()


@dataclass
class ClauseHit:
    doc_id: str
    doc_title: str
    number: str
    text: str
    section_title: str
    score: float
    reason: str          # "concept" | "reference" | "cross_doc"
    via_concepts: List[str] = field(default_factory=list)

    def citation(self) -> str:
        """Хэрэглэгчид харуулах эх сурвалжийн тэмдэглэгээ."""
        return f"{clean_doc_title(self.doc_title or self.doc_id)}, {self.number}"


# ── Монгол язгуурлагч (clause_concept_linker-тэй ижил) ───────────
_VOWELS = "аэиоуөүяеёюы"

# ЧУХАЛ: _normalize() нь "ё" -> "е" болгодог тул энд ч НОРМАЛЧИЛСАН
# хэлбэрээр бичнэ ("ёстой" биш "естой"), эс бөгөөс шүүлтүүр ажиллахгүй.
_STOPWORDS = {
    "юу", "вэ", "бэ", "гэж", "нь", "ын", "ийн", "аас", "ээс", "дээр",
    "байна", "байх", "байдаг", "гэсэн", "бол", "мөн", "энэ", "тэр",
    "ямар", "хэн", "хэрхэн", "яаж", "хаана", "хэзээ", "хэдэн", "хэддүгээр",
    "талаар", "тухай", "юм", "уу", "үү", "аль", "естой", "естэй",
    "тавьдаг", "хийдэг", "болох", "дараах", "доорх", "зэрэг", "бусад",
    "хангах", "мөрдөх", "багагүй", "багадаа", "ихгүй", "заавал",
}


def _normalize(s: str) -> str:
    return " ".join((s or "").lower().replace("ё", "е").split())


def _stem(word: str) -> str:
    suffixes = [
        "уудыг", "үүдийг", "уудад", "үүдэд", "ууд", "үүд",
        "ийнх", "ыныг", "ийныг",
        "аас", "ээс", "оос", "өөс",
        "ийн", "ыны", "ний", "ны", "ий", "ын",
        "ийг", "ыг", "иг",
        "тай", "тэй", "той",
        "аар", "ээр", "оор", "өөр",
        "ад", "эд", "од", "өд",
        "д", "т", "г",
    ]
    w = word.lower()
    for s in suffixes:
        if w.endswith(s) and len(w) - len(s) >= 3:
            return w[: len(w) - len(s)]
    return w


def _reduce_vowel(word: str) -> str:
    w = word.lower()
    if len(w) < 4 or w[-1] in _VOWELS:
        return w
    if w[-2] in _VOWELS and w[-3] not in _VOWELS:
        return w[:-2] + w[-1]
    return w


_SYNONYMS = {
    "админ": ["администратор", "системийн администратор", "системийн түвшин"],
    "администратор": ["системийн түвшин"],
    "вирус": ["хортой программ", "малвэр"],
    "малвэр": ["хортой программ"],
    "вайфай": ["wi-fi", "утасгүй сүлжээ", "сүлжээ"],
    "wifi": ["wi-fi", "утасгүй сүлжээ", "сүлжээ"],
    "wi": ["утасгүй сүлжээ", "сүлжээ"],
    "кафе": ["олон нийтийн", "нийтийн сүлжээ"],
    "usb": ["флаш", "зөөврийн мэдээллийн хэрэгсэл", "зөөврийн"],
    "флаш": ["зөөврийн мэдээллийн хэрэгсэл"],
    "үсэг": ["тэмдэгт"],
    "тэмдэгт": ["урт"],
    "түгж": ["дэлгэц амраах", "цоожлох", "идэвхжих"],
    "амраах": ["дэлгэц"],
    "явахад": ["орхин"],
    "орхи": ["түр орхин"],
    "шинэчлэх": ["солих"],
    "зохиох": ["үүсгэх"],
    "хугацаа": ["минут", "хоног", "сар", "цаг"],
    "гарын үсэг": ["баталсан", "боловсруулсан"],
    "баталсан": ["боловсруулсан", "хянасан"],
    "эшилсэн": ["хамаарах баримт бичиг", "холбогдох баримт"],
    "заасан": ["хамаарах баримт бичиг"],
    "нөөцлөл": ["backup"],
    "амралт": [],
}


def _syn_match(a: str, b: str) -> bool:
    n = min(len(a), len(b), 5)
    return n >= 3 and a[:n] == b[:n]


def _expand_synonyms(terms: List[str]) -> List[str]:
    out = list(terms)
    for t in terms:
        for key, vals in _SYNONYMS.items():
            if _syn_match(t, key):
                for v in vals:
                    for part in v.split():
                        p = _stem(_normalize(part))
                        if len(p) >= 3 and p not in out:
                            out.append(p)
    return out


def extract_query_terms(query: str) -> List[str]:
    """Асуултаас хайлтын язгуурууд гаргана (эгшиг унасан хувилбартай)."""
    words = re.split(r"[\s,\.\?\!\;\:]+", _normalize(query))
    terms: List[str] = []
    for w in words:
        if len(w) < 3 or w in _STOPWORDS:
            continue
        base = _stem(w)
        if base in _STOPWORDS or len(base) < 3:
            continue
        terms.append(base)
        # Эгшиг унасан хувилбар: "хэрэгсэл" -> "хэрэгсл". Гэхдээ 5 үсгээс
        # богино язгуурт хэрэглэвэл "хэдэн"->"хэдн" мэтийн ХОГ үүснэ.
        if len(base) >= 6:
            red = _reduce_vowel(base)
            if red != base:
                terms.append(red)
    terms = _expand_synonyms(terms)
    # давхардал хасах, дараалал хадгалах
    seen = set()
    out = []
    for t in terms:
        if t not in seen:
            seen.add(t)
            out.append(t)
    return out


# ── Cypher асуулгууд ──────────────────────────────────────────────

# 1-р алхам: асуултын язгуураар Concept олж, тэдгээрт холбогдсон Clause авах
# ЗАСВАР: өмнө нь "ORDER BY hits DESC, cl.number" байсан.
# Ойлголтын тоо тэнцвэл ЗААЛТЫН ДУГААРААР эрэмбэлдэг тул "1.1" үргэлж
# түрүүлж, жинхэнэ хариулт агуулсан "4.1.1" хэзээ ч дээшилдэггүй байв.
# Одоо ЗААЛТЫН ТЕКСТЭД асуултын үг хэр таарсныг гол жин болгоно.
_CYPHER_CONCEPT_TO_CLAUSE = """
UNWIND $terms AS term
MATCH (k:Concept)
WHERE toLower(k.name) CONTAINS term
MATCH (cl:Clause)-[:HAS_CONCEPT]->(k)
MATCH (d:Doc)-[:HAS_CLAUSE]->(cl)
WITH cl, d, collect(DISTINCT k.name) AS concepts, count(DISTINCT k) AS hits
// Баримтын ГАРЧИГТ байгаа үг тухайн баримтын дотор ЯЛГАХ ЧАДВАРГҮЙ:
// "Нууц үгийн бодлого"-ын бүх заалтад "нууц үг" байна. Харин "тэмдэгт"
// гэсэн үг цөөн заалтад л байгаа тул жинхэнэ хариултыг заана.
// Тиймээс гарчигт байгаа үгэнд бага, бусдад өндөр жин өгнө.
WITH cl, d, concepts, hits,
     reduce(s = 0, t IN $terms |
        s + CASE WHEN toLower(cl.text) CONTAINS t
                 THEN (CASE WHEN toLower(coalesce(d.title, '')) CONTAINS t
                            THEN 1 ELSE 4 END)
                 ELSE 0 END
     ) AS text_hits,
     // doc_hint УРАМШУУЛАЛ. Үүнгүйгээр дээрх "гарчгийн үгийг сулруулах"
     // дүрэм ЗӨВ БАРИМТЫГ ШИЙТГЭДЭГ: "Нууц үгийн бодлого"-ын заалт "нууц"
     // гэсэн үгэнд 1 оноо авахад, "Цэвэр ширээний бодлого"-ын заалт мөн
     // үгэнд 4 оноо авна (гарчигтаа "нууц" байхгүй тул). Үр дүнд огт
     // хамааралгүй баримт дээшилдэг байв.
     CASE WHEN $hint <> '' AND d.doc_id CONTAINS $hint THEN 6 ELSE 0 END AS hint_bonus,
     CASE WHEN $want_number AND cl.text =~ '.*[0-9].*' THEN 3 ELSE 0 END AS num_bonus,
     CASE WHEN cl.text =~ '(?i).*(хориглоно|хориглох|хориглосон|болохгүй).*'
          THEN 4 ELSE 0 END AS neg_penalty,
     CASE WHEN $scope = '' THEN 0
          WHEN toLower(cl.text) CONTAINS $scope THEN 5
          WHEN $anti <> '' AND toLower(cl.text) CONTAINS $anti THEN -5
          ELSE 0 END AS scope_bonus
RETURN d.doc_id       AS doc_id,
       coalesce(d.title, d.doc_id) AS doc_title,
       cl.number      AS number,
       cl.text        AS text,
       coalesce(cl.section_title, '') AS section_title,
       concepts       AS via_concepts,
       // Concept тооны нөлөөг ХЯЗГААРЛАНА.
       // "нууц үг", "нууц үгийн бодлого", "нууц үгийн урт" гэх мэт
       // ойлголтууд бүгд "нууц" гэсэн үгийг агуулдаг тул олон ойлголттой
       // холбогдсон ЕРӨНХИЙ заалт 4-5 оноо цуглуулж, жинхэнэ хариулт
       // агуулсан заалтыг дардаг байв. Дээд тал нь 2 оноо болгоно.
       ((CASE WHEN hits > 2 THEN 2 ELSE hits END) + text_hits + hint_bonus + num_bonus + scope_bonus
        - (CASE WHEN $want_number THEN neg_penalty ELSE 0 END)) AS hits
ORDER BY hits DESC, size(cl.text) DESC
LIMIT $limit
"""

# 2-р алхам (а): олдсон заалтуудаас REFERENCES дагаж өргөжүүлэх
_CYPHER_EXPAND_REFERENCES = """
UNWIND $seeds AS seed
MATCH (a:Clause {doc_id: seed.doc_id, number: seed.number})-[:REFERENCES]->(b:Clause)
MATCH (d:Doc)-[:HAS_CLAUSE]->(b)
RETURN DISTINCT
       d.doc_id       AS doc_id,
       coalesce(d.title, d.doc_id) AS doc_title,
       b.number       AS number,
       b.text         AS text,
       coalesce(b.section_title, '') AS section_title
LIMIT $limit
"""

# 2-р алхам (б): ижил Concept-тэй ӨӨР баримтын заалт — хөндлөн холбоос
# min_shared=1 байх ёстой: заалт бүрт дунджаар 1.3 ойлголт оногддог тул
# 2 ойлголт ХУВААЛЦАХ тохиолдол бараг гардаггүй. 2 байсан үед энэ алхам
# хэзээ ч ажиллаагүй — бүх эх сурвалж нэг баримтаас гардаг байсан.
_CYPHER_EXPAND_CROSS_DOC = """
UNWIND $seeds AS seed
MATCH (a:Clause {doc_id: seed.doc_id, number: seed.number})-[:HAS_CONCEPT]->(k:Concept)
MATCH (b:Clause)-[:HAS_CONCEPT]->(k)
WHERE b.doc_id <> a.doc_id
MATCH (d:Doc)-[:HAS_CLAUSE]->(b)
WITH b, d, collect(DISTINCT k.name) AS shared, count(DISTINCT k) AS shared_n
WHERE shared_n >= $min_shared
RETURN d.doc_id       AS doc_id,
       coalesce(d.title, d.doc_id) AS doc_title,
       b.number       AS number,
       b.text         AS text,
       coalesce(b.section_title, '') AS section_title,
       shared         AS via_concepts,
       shared_n       AS shared_n
ORDER BY shared_n DESC
LIMIT $limit
"""

# 2-р алхам (в): олдсон заалтын ХҮҮХДҮҮДИЙГ татах
# Жагсаалтын толгой олдоход жинхэнэ хариулт нь дэд заалтуудад байдаг:
#   4.1   "...дараах шаардлагад нийцсэн байна:"   <- олдсон
#   4.1.1 "Хамгийн багадаа 8 тэмдэгт"             <- ХАРИУЛТ ЭНД
_CYPHER_EXPAND_CHILDREN = """
UNWIND $seeds AS seed
MATCH (b:Clause {doc_id: seed.doc_id})
WHERE b.number STARTS WITH (seed.number + '.')
MATCH (d:Doc)-[:HAS_CLAUSE]->(b)
RETURN DISTINCT
       d.doc_id       AS doc_id,
       coalesce(d.title, d.doc_id) AS doc_title,
       b.number       AS number,
       b.text         AS text,
       coalesce(b.section_title, '') AS section_title
ORDER BY b.number
LIMIT $limit
"""

# Fallback: Concept огт олдоогүй бол заалтын текстээс шууд хайх
_CYPHER_TEXT_FALLBACK = """
UNWIND $terms AS term
MATCH (cl:Clause)
WHERE toLower(cl.text) CONTAINS term
MATCH (d:Doc)-[:HAS_CLAUSE]->(cl)
WITH cl, d, count(*) AS hits
RETURN d.doc_id       AS doc_id,
       coalesce(d.title, d.doc_id) AS doc_title,
       cl.number      AS number,
       cl.text        AS text,
       coalesce(cl.section_title, '') AS section_title,
       hits           AS hits
ORDER BY hits DESC, size(cl.text) DESC
LIMIT $limit
"""


class GraphRetriever:
    """Concept traversal хайлт. Driver-ийг дахин ашиглана."""

    def __init__(self, driver=None):
        self._driver = driver
        self._owns_driver = driver is None

    def _get_driver(self):
        if self._driver is None:
            self._driver = GraphDatabase.driver(
                NEO4J_URI, auth=(NEO4J_USER, NEO4J_PASSWORD)
            )
        return self._driver

    def close(self):
        if self._owns_driver and self._driver is not None:
            self._driver.close()
            self._driver = None

    # ── Гол функц ────────────────────────────────────────────────
    def retrieve(
        self,
        query: str,
        doc_hint: str = None,
        seed_limit: int = 14,
        expand_limit: int = 6,
        min_shared_concepts: int = 1,
        max_total: int = 14,
    ) -> List[ClauseHit]:
        terms = extract_query_terms(query)
        if not terms:
            return []

        driver = self._get_driver()
        hits: Dict[tuple, ClauseHit] = {}

        try:
            with driver.session() as s:
                # ── 1-р алхам: Concept -> Clause ──────────────────
                hint = (doc_hint or "").strip()
                ql = _normalize(query)
                admin_words = ("админ", "администратор", "системийн түвшн",
                               "системийн администратор", "эрхтэй хэрэглэгч")
                user_words = ("энгийн ажилтан", "хэрэглэгчийн түвшн", "ажилтан")
                scope = anti = ""
                if any(w in ql for w in admin_words):
                    scope, anti = "системийн түвшн", "хэрэглэгчийн түвшн"
                elif any(w in ql for w in user_words):
                    scope, anti = "хэрэглэгчийн түвшн", "системийн түвшн"
                want_number = any(k in ql for k in (
                    "хэдэн", "хэр олон", "хэр удаан", "хэдий", "хэчнээн",
                    "хугацаа", "давтамж", "хэр удаа"))
                rows = s.run(
                    _CYPHER_CONCEPT_TO_CLAUSE,
                    terms=terms, limit=seed_limit, hint=hint,
                    want_number=want_number, scope=scope, anti=anti
                ).data()

                for r in rows:
                    key = (r["doc_id"], r["number"])
                    hits[key] = ClauseHit(
                        doc_id=r["doc_id"],
                        doc_title=r["doc_title"],
                        number=r["number"],
                        text=r["text"],
                        section_title=r["section_title"],
                        score=float(r["hits"]) * 2.0,
                        reason="concept",
                        via_concepts=r.get("via_concepts") or [],
                    )

                rows = s.run(
                    _CYPHER_TEXT_FALLBACK, terms=terms, limit=seed_limit
                ).data()
                for r in rows:
                    key = (r["doc_id"], r["number"])
                    if key in hits:
                        hits[key].score += float(r["hits"])
                        continue
                    hits[key] = ClauseHit(
                        doc_id=r["doc_id"],
                        doc_title=r["doc_title"],
                        number=r["number"],
                        text=r["text"],
                        section_title=r["section_title"],
                        score=float(r["hits"]) * 2.0,
                        reason="text",
                    )

                if not hits:
                    return []

                seeds = [
                    {"doc_id": d, "number": n} for (d, n) in list(hits.keys())
                ]

                # ── 2а: REFERENCES дагах ──────────────────────────
                try:
                    ref_rows = s.run(
                        _CYPHER_EXPAND_REFERENCES, seeds=seeds, limit=expand_limit
                    ).data()
                    for r in ref_rows:
                        key = (r["doc_id"], r["number"])
                        if key in hits:
                            continue
                        hits[key] = ClauseHit(
                            doc_id=r["doc_id"],
                            doc_title=r["doc_title"],
                            number=r["number"],
                            text=r["text"],
                            section_title=r["section_title"],
                            score=1.5,
                            reason="reference",
                        )
                except Exception as e:
                    logger.warning("graph_expand_references_failed | %s", e)

                # ── 2в: олдсон заалтын хүүхдүүд ───────────────────
                try:
                    child_rows = s.run(
                        _CYPHER_EXPAND_CHILDREN, seeds=seeds, limit=expand_limit * 2
                    ).data()
                    for r in child_rows:
                        key = (r["doc_id"], r["number"])
                        if key in hits:
                            continue
                        hits[key] = ClauseHit(
                            doc_id=r["doc_id"],
                            doc_title=r["doc_title"],
                            number=r["number"],
                            text=r["text"],
                            section_title=r["section_title"],
                            score=2.2,   # эцэгтэйгээ ойролцоо чухал
                            reason="child",
                        )
                except Exception as e:
                    logger.warning("graph_expand_children_failed | %s", e)

                # ── 2б: хөндлөн баримтын холбоос ──────────────────
                try:
                    cross_rows = s.run(
                        _CYPHER_EXPAND_CROSS_DOC,
                        seeds=seeds,
                        limit=expand_limit,
                        min_shared=min_shared_concepts,
                    ).data()
                    for r in cross_rows:
                        key = (r["doc_id"], r["number"])
                        if key in hits:
                            continue
                        hits[key] = ClauseHit(
                            doc_id=r["doc_id"],
                            doc_title=r["doc_title"],
                            number=r["number"],
                            text=r["text"],
                            section_title=r["section_title"],
                            score=float(r["shared_n"]),
                            reason="cross_doc",
                            via_concepts=r.get("via_concepts") or [],
                        )
                except Exception as e:
                    logger.warning("graph_expand_cross_doc_failed | %s", e)

        except Exception as e:
            logger.error("graph_retrieve_failed | %s", e, exc_info=True)
            return []

        ranked = sorted(hits.values(), key=lambda h: h.score, reverse=True)
        return ranked[:max_total]


# ── LLM-д өгөх context болгон хөрвүүлэх ──────────────────────────
def build_context(hits: List[ClauseHit], max_chars: int = 6000) -> str:
    """Заалтуудыг эх сурвалж тэмдэглэгээтэй текст болгоно."""
    parts: List[str] = []
    total = 0
    for h in hits:
        block = f"[{h.citation()}]\n{h.text}"
        if total + len(block) > max_chars:
            break
        parts.append(block)
        total += len(block)
    return "\n\n".join(parts)


def build_sources(hits: List[ClauseHit]) -> List[Dict[str, Any]]:
    """API-аар буцаах эх сурвалжийн жагсаалт."""
    return [
        {
            "doc_id": h.doc_id,
            "doc_title": h.doc_title,
            "clause": h.number,
            "section": h.section_title,
            "citation": h.citation(),
            "reason": h.reason,
            "concepts": h.via_concepts[:5],
            "text": h.text[:400],
        }
        for h in hits
    ]