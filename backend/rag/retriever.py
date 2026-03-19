import re
from dataclasses import dataclass


@dataclass
class RouteDecision:
    route: str
    needs_retrieval: bool
    needs_rerank: bool


_SECTION_RE = re.compile(r"\b\d+(?:\.\d+){1,3}\b")


def _normalize(text: str) -> str:
    q = (text or "").strip().lower()
    q = q.replace("ё", "е")
    q = " ".join(q.split())
    return q


def _contains_any(q: str, terms: list[str]) -> bool:
    return any(term in q for term in terms)


def route_query(query: str) -> RouteDecision:
    q = _normalize(query)

    if _SECTION_RE.search(q):
        return RouteDecision(
            route="section_lookup",
            needs_retrieval=True,
            needs_rerank=False,
        )

    smalltalk_terms = [
        "сайн уу", "hello", "hi", "thanks", "thank you",
        "баярлалаа", "ok", "okay", "за", "юу байна",
    ]

    rule_words = [
        "журам", "журмууд", "журмаа", "дүрэм", "дүрмүүд",
        "policy", "policies", "guideline", "guidelines",
        "procedure", "procedures",
    ]

    list_verbs = [
        "ямар", "жагсаа", "жагсаалт", "харуул", "үзүүл",
        "байгаа", "бүртгэлтэй", "байна", "list", "show", "display",
    ]

    count_verbs = [
        "хэдэн", "нийт", "тоо", "хэчнээн", "count", "number",
    ]

    complex_terms = [
        "харьцуул", "compare", "difference", "summarize", "summary",
        "дүгнэ", "тайлбарла", "analyze", "шинжил", "нэгтгэ",
    ]

    if _contains_any(q, smalltalk_terms):
        return RouteDecision("smalltalk", False, False)

    has_rule_word = _contains_any(q, rule_words)
    has_list_verb = _contains_any(q, list_verbs)
    has_count_verb = _contains_any(q, count_verbs)

    explicit_list_patterns = [
        "ямар журам", "ямар журам байна", "ямар журамууд байна",
        "ямар дүрэм байна", "ямар policy байна", "ямар guideline байна",
        "журам юу байна", "журмууд", "дүрмүүд", "policy-нууд",
        "guideline-ууд", "байгаа бүх журам", "бүх журмаа харуул",
        "журмын жагсаалт", "журам жагсаа", "policy жагсаа", "guideline жагсаа",
    ]

    explicit_count_patterns = [
        "хэдэн журам", "хэдэн журам байна", "нийт хэдэн журам",
        "нийт хэдэн журам байна", "хэчнээн журам", "журмын тоо",
        "журам хэд байна", "policy хэд байна", "guideline хэд байна",
        "хэдэн дүрэм", "дүрмийн тоо",
    ]

    if _contains_any(q, explicit_count_patterns):
        return RouteDecision("count_rules", False, False)

    if _contains_any(q, explicit_list_patterns):
        return RouteDecision("list_rules", False, False)

    if has_rule_word and has_count_verb:
        return RouteDecision("count_rules", False, False)

    if has_rule_word and has_list_verb:
        return RouteDecision("list_rules", False, False)

    if _contains_any(q, complex_terms):
        return RouteDecision("doc_search", True, True)

    return RouteDecision("doc_search", True, False)