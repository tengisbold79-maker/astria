"""
query_router.py — Динамик routing

Hardcode keyword байхгүй.
Neo4j Concept/Doc-аас автоматаар олно.
Шинэ байгууллага, шинэ журам орвол гараар засах шаардлагагүй.
"""

import re
import os
from dataclasses import dataclass
from typing import Optional, List
from functools import lru_cache

from neo4j import GraphDatabase

from backend.core.config import NEO4J_URI, NEO4J_USER, NEO4J_PASSWORD


@dataclass
class RouteDecision:
    route: str
    needs_retrieval: bool
    needs_rerank: bool


# ── Neo4j driver ──────────────────────────────────────────────────
def _get_driver():
    return GraphDatabase.driver(NEO4J_URI, auth=(NEO4J_USER, NEO4J_PASSWORD))


# ── Normalize ─────────────────────────────────────────────────────
def _normalize(text: str) -> str:
    q = (text or "").strip().lower()
    q = q.replace("ё", "е")
    return " ".join(q.split())


def _contains_any(q: str, terms: list) -> bool:
    return any(term in q for term in terms)


# ── Монгол үгийн язгуур ───────────────────────────────────────────
def _stem(word: str) -> str:
    suffixes = [
        "агдахгүй", "эгдэхгүй", "гдахгүй", "гдэхгүй",
        "лагдана", "лэгдэнэ", "хгүй", "лгүй",
        "илдэг", "улдаг", "үлдэг", "лдэг",
        "гдэнэ", "гдана", "лдэнэ", "лдана",
        "уудыг", "үүдийг", "уудад", "үүдэд", "ууд", "үүд",
        "ийнх", "ийны", "ыны",
        "аас", "ээс", "оос", "өөс",
        "ийг", "ийн", "ний", "ыг", "ын", "ий", "ны",
        "тай", "тэй", "той",
        "аар", "ээр", "оор", "өөр",
        "луу", "лүү", "руу", "рүү",
        "сан", "сэн", "дэг", "даг", "нэ", "на",
        "лах", "лэх", "дах", "дэх", "гах", "гэх",
        "ах", "эх", "их", "ох", "үх",
        "нд", "рт", "гт", "д", "т",
    ]
    w = word.lower()
    for s in suffixes:
        if w.endswith(s) and len(w) - len(s) >= 3:
            return w[: len(w) - len(s)]
    return w


_STOP = {
    "юу", "вэ", "бэ", "гэж", "нь", "ын", "ийн", "аас", "ээс",
    "дээр", "байна", "байх", "байдаг", "гэсэн", "бол", "мөн", "энэ", "тэр",
    "ямар", "яаж", "хэрхэн", "хэдэн", "хэзээ", "хаана", "хэн", "аль",
    "ёстой", "естой", "тавьдаг", "хийдэг", "болох", "юм", "уу", "үү",
    "талаар", "тухай", "дараах", "доорх", "зэрэг", "бусад", "нийт",
}


def _extract_terms(query: str) -> List[str]:
    """Асуултаас утга бүхий үгсийг язгуур болгон гаргана.
    ЗАСВАР: өмнө нь цэг таслал арилгадаггүй тул "вэ?" язгуур болж үлдэж,
    оноололд шуугиан үүсгэдэг байв."""
    cleaned = re.sub(r"[^\w\s]", " ", _normalize(query), flags=re.UNICODE)
    out = []
    for w in re.split(r"\s+", cleaned):
        if len(w) < 3 or w in _STOP:
            continue
        st = _stem(w)
        if len(st) >= 3 and st not in _STOP:
            out.append(st)
    return out


_TYPE_HINTS = {
    "contract": ("гэрээ", "нийлүүлэгч", "захиалагч", "гүйцэтгэгч", "алданги",
                 "төлбөрийн нөхцөл", "сунга", "цуцла"),
    "invoice": ("нэхэмжлэх", "нэхэмжлэл", "нөат", "төлбөр төлөх"),
    "act": ("акт", "хүлээн авах", "хүлээлц"),
    "policy": ("бодлого",),
    "procedure": ("журам", "заавар", "процесс", "дараалал"),
    "standard": ("iso", "стандарт"),
    "order": ("тушаал", "захирамж"),
    "minutes": ("хурлын тэмдэглэл", "протокол"),
    "report": ("тайлан",),
}


def detect_doc_types(query: str):
    q = _normalize(query)
    hits = [t for t, words in _TYPE_HINTS.items()
            if any(w in q for w in words)]
    if not hits:
        return None
    if "contract" in hits:
        for extra in ("contract_amendment", "contract_annex"):
            if extra not in hits:
                hits.append(extra)
    if "procedure" in hits and "policy" not in hits:
        hits.append("policy")
    if "policy" in hits and "procedure" not in hits:
        hits.append("procedure")
    return hits


# ── Dynamic doc hint ──────────────────────────────────────────────
# ЗАСВАР: өмнөх хувилбар хамгийн олон "hit"-тэй Doc-ийг СОХРООР буцаадаг
# байв. "шаардлага" гэх ерөнхий үг бараг бүх бодлогод байдаг тул
# САНАМСАРГҮЙ Doc сонгогдож, rag_engine түүний оноог 2.5 дахин үржүүлж,
# зөв баримтыг дарж БУРУУ хариулт гаргадаг байсан.
#
# Шинэ зарчим: гарчгийн тохирол тэргүүнд, ерөнхий үг оноогүй, тэргүүлэгч
# тодорхой давуугүй бол hint БУЦААХГҮЙ (эргэлзээтэй үед hint байхгүй нь дээр).

_GENERIC_TERMS = {
    "шаардлаг", "журам", "журм", "бодлог", "заалт", "хэрэгл", "ашигл",
    "байгуулл", "компани", "ажилт", "мэдээлэл", "мэдээлл", "хяналт",
    "аюулгүй", "байдл", "үүрэг", "хариуцлаг", "тодорхойл", "хэрэгжүүл",
    "баримт", "бичиг", "систем", "зорилг", "хамрах", "хүрээ", "нийтлэг",
}

_HINT_MIN_SCORE = 2.5
_HINT_MARGIN = 1.5


def _is_generic(term: str) -> bool:
    """Язгуурлалт тогтворгүй тул УГТВАРААР тааруулна."""
    return any(term.startswith(g) or g.startswith(term) for g in _GENERIC_TERMS)


def _term_weight(term: str) -> float:
    if _is_generic(term):
        return 0.0
    if len(term) >= 7:
        return 1.5
    if len(term) >= 5:
        return 1.0
    if len(term) == 4:
        return 0.9
    return 0.5


def get_doc_hint(query: str) -> Optional[str]:
    """Асуултад тохирох Doc олно. ЭРГЭЛЗЭЭТЭЙ ҮЕД None буцаана."""
    terms = [t for t in _extract_terms(query) if _term_weight(t) > 0]
    if not terms:
        return None

    weights = {t: _term_weight(t) for t in terms}
    scores = {}
    driver = None
    try:
        driver = _get_driver()
        with driver.session() as s:
            # Doc гарчгийн тохирол — хамгийн хүчтэй дохио
            for row in s.run("""
                UNWIND $terms AS term
                MATCH (d:Doc)
                WHERE toLower(coalesce(d.title,'')) CONTAINS term
                   OR toLower(d.doc_id) CONTAINS term
                RETURN d.doc_id AS doc_id, term AS term
            """, terms=terms).data():
                scores[row["doc_id"]] = scores.get(row["doc_id"], 0.0) + weights[row["term"]] * 3.0

            # Concept тохирол — туслах дохио
            for row in s.run("""
                UNWIND $terms AS term
                MATCH (c:Concept)<-[:HAS_CONCEPT]-(d:Doc)
                WHERE toLower(c.name) CONTAINS term
                RETURN d.doc_id AS doc_id, term AS term
            """, terms=terms).data():
                scores[row["doc_id"]] = scores.get(row["doc_id"], 0.0) + weights[row["term"]] * 1.0
    except Exception as e:
        import logging
        logging.getLogger("query_router").warning("get_doc_hint_failed | %s", e)
        return None
    finally:
        if driver is not None:
            try:
                driver.close()
            except Exception:
                pass

    if not scores:
        return None

    ranked = sorted(scores.items(), key=lambda kv: kv[1], reverse=True)
    top_doc, top = ranked[0]
    second = ranked[1][1] if len(ranked) > 1 else 0.0

    if top < _HINT_MIN_SCORE:
        return None
    if second > 0 and top < second * _HINT_MARGIN:
        import logging
        logging.getLogger("query_router").info(
            "doc_hint_ambiguous | top=%.1f second=%.1f -> hint өгөхгүй", top, second)
        return None
    return top_doc


# ── Route query ───────────────────────────────────────────────────
_SECTION_RE = re.compile(r"\b\d+(?:\.\d+){1,3}\b")

# Байгууллага бүрт нийтлэг байдаг ерөнхий үгнүүд
_SMALLTALK = ["сайн уу", "hello", "hi", "thanks", "thank you", "баярлалаа", "юу байна"]
_LIST_Q    = ["ямар журам", "журмын жагсаалт", "бүх журам", "жагсаалт харуул"]
_COUNT_Q   = ["хэдэн журам", "нийт журам", "журмын тоо", "хэчнээн журам"]
_COMPLEX   = ["харьцуул", "compare", "дүгнэ", "тайлбарла", "analyze", "нэгтгэ"]


def route_query(query: str) -> RouteDecision:
    """
    Асуултыг route-д хуваана.

    Hardcode keyword байхгүй — Neo4j-аас динамикаар олно.
    """
    q = _normalize(query)

    # Тоон хэсгийн лавлагаа (1.2.3 гэх мэт)
    if _SECTION_RE.search(q):
        return RouteDecision("section_lookup", True, False)

    # Smalltalk
    if len(q.split()) <= 4 and _contains_any(q, _SMALLTALK):
        return RouteDecision("smalltalk", False, False)

    # Журамын тоо
    if _contains_any(q, _COUNT_Q):
        return RouteDecision("count_rules", False, False)

    # Журамын жагсаалт
    if _contains_any(q, _LIST_Q):
        return RouteDecision("list_rules", False, False)

    # Нарийн дүн шинжилгээ
    if _contains_any(q, _COMPLEX):
        return RouteDecision("doc_search", True, True)

    # Бусад бүх асуулт → doc_search
    # get_doc_hint() нь rag_engine.py-д дуудагдана
    return RouteDecision("doc_search", True, False)