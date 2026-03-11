# backend/rag/query_router.py

from dataclasses import dataclass


@dataclass
class RouteDecision:
    route: str
    needs_retrieval: bool
    needs_rerank: bool


def route_query(query: str) -> RouteDecision:
    q = (query or "").strip().lower()

    smalltalk_terms = [
        "сайн уу", "hello", "hi", "thanks", "thank you", "баярлалаа"
    ]
    complex_terms = [
        "харьцуул", "compare", "difference", "summarize", "дүгнэ", "тайлбарла", "analyze"
    ]

    if any(term in q for term in smalltalk_terms):
        return RouteDecision(
            route="smalltalk",
            needs_retrieval=False,
            needs_rerank=False,
        )

    if any(term in q for term in complex_terms):
        return RouteDecision(
            route="doc_search",
            needs_retrieval=True,
            needs_rerank=True,
        )

    return RouteDecision(
        route="doc_search",
        needs_retrieval=True,
        needs_rerank=False,
    )