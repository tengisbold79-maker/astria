import os
import logging
from dataclasses import dataclass
from typing import List, Dict, Optional

logger = logging.getLogger(__name__)

CLAUSE_INDEX = os.getenv("CLAUSE_VEC_INDEX", "astria_clause_vec")
SEED_K = int(os.getenv("CLAUSE_SEED_K", "12"))
MIN_SIM = float(os.getenv("CLAUSE_MIN_SIM", "0.30"))


@dataclass
class ClauseHit:
    doc_id: str
    doc_title: str
    number: str
    text: str
    section_title: str
    score: float
    reason: str


_SEED = f"""
CALL db.index.vector.queryNodes('{CLAUSE_INDEX}', $k, $vec)
YIELD node AS cl, score
MATCH (d:Doc)-[:HAS_CLAUSE]->(cl)
WHERE coalesce(d.status, 'active') = 'active'
  AND ($types IS NULL OR coalesce(d.doc_type, 'other') IN $types)
RETURN d.doc_id AS doc_id,
       coalesce(d.title, d.doc_id) AS doc_title,
       cl.number AS number,
       cl.text AS text,
       coalesce(cl.section_title, '') AS section_title,
       score AS score
"""

_CHILDREN = """
UNWIND $seeds AS seed
MATCH (b:Clause {doc_id: seed.doc_id})
WHERE b.number STARTS WITH (seed.number + '.')
MATCH (d:Doc)-[:HAS_CLAUSE]->(b)
RETURN DISTINCT d.doc_id AS doc_id,
       coalesce(d.title, d.doc_id) AS doc_title,
       b.number AS number, b.text AS text,
       coalesce(b.section_title, '') AS section_title,
       seed.score AS parent_score
ORDER BY b.number
LIMIT $limit
"""

_PARENTS = """
UNWIND $seeds AS seed
MATCH (p:Clause {doc_id: seed.doc_id})
WHERE seed.number STARTS WITH (p.number + '.')
MATCH (d:Doc)-[:HAS_CLAUSE]->(p)
RETURN DISTINCT d.doc_id AS doc_id,
       coalesce(d.title, d.doc_id) AS doc_title,
       p.number AS number, p.text AS text,
       coalesce(p.section_title, '') AS section_title,
       seed.score AS child_score
LIMIT $limit
"""

_SIBLINGS_BY_CONCEPT = """
UNWIND $seeds AS seed
MATCH (cl:Clause {doc_id: seed.doc_id, number: seed.number})-[:HAS_CONCEPT]->(k:Concept)
MATCH (other:Clause)-[:HAS_CONCEPT]->(k)
WHERE other.doc_id <> seed.doc_id
MATCH (d:Doc)-[:HAS_CLAUSE]->(other)
WITH d, other, count(DISTINCT k) AS shared, max(seed.score) AS base
WHERE shared >= $min_shared
RETURN d.doc_id AS doc_id,
       coalesce(d.title, d.doc_id) AS doc_title,
       other.number AS number, other.text AS text,
       coalesce(other.section_title, '') AS section_title,
       shared AS shared, base AS base
ORDER BY shared DESC, base DESC
LIMIT $limit
"""


def clean_doc_title(raw: str) -> str:
    import re
    t = (raw or "").strip()
    t = re.sub(r"\.(docx|pdf|txt|pptx|xlsx)$", "", t, flags=re.I)
    t = re.sub(r"^\d+\s*[\.\-]\s*", "", t)
    t = re.sub(r"^(L\d-[A-Z]{3}-\d+)\s*", "", t)
    t = re.sub(r"\s*\(\d+\)$", "", t)
    return " ".join(t.split()) or raw


class VectorGraphRetriever:
    def __init__(self, driver):
        self.driver = driver
        self._emb = None

    def _vector(self, query: str) -> Optional[List[float]]:
        try:
            if self._emb is None:
                from backend.rag.embeddings import get_embeddings
                self._emb = get_embeddings()
            return self._emb.embed_query(query)
        except Exception as e:
            logger.warning("query_embed_failed | %s", e)
            return None

    def retrieve(self, query: str, doc_hint: str = None,
                 max_total: int = 10,
                 doc_types: Optional[List[str]] = None) -> List[ClauseHit]:
        vec = self._vector(query)
        if vec is None:
            return []

        hits: Dict[tuple, ClauseHit] = {}
        try:
            with self.driver.session() as s:
                rows = s.run(_SEED, k=SEED_K * 2, vec=vec,
                             types=doc_types).data()
                seeds = []
                for r in rows:
                    sim = float(r["score"])
                    if sim < MIN_SIM:
                        continue
                    key = (r["doc_id"], r["number"])
                    hits[key] = ClauseHit(
                        doc_id=r["doc_id"], doc_title=r["doc_title"],
                        number=r["number"], text=r["text"],
                        section_title=r["section_title"],
                        score=sim, reason="vector")
                    seeds.append({"doc_id": r["doc_id"],
                                  "number": r["number"], "score": sim})

                if not seeds:
                    return []

                top_docs = {}
                for sd in seeds:
                    top_docs[sd["doc_id"]] = max(top_docs.get(sd["doc_id"], 0.0),
                                                 sd["score"])

                for r in s.run(_CHILDREN, seeds=seeds, limit=max_total * 2).data():
                    key = (r["doc_id"], r["number"])
                    if key in hits:
                        continue
                    hits[key] = ClauseHit(
                        doc_id=r["doc_id"], doc_title=r["doc_title"],
                        number=r["number"], text=r["text"],
                        section_title=r["section_title"],
                        score=float(r["parent_score"]) * 0.95, reason="child")

                for r in s.run(_PARENTS, seeds=seeds, limit=max_total).data():
                    key = (r["doc_id"], r["number"])
                    if key in hits:
                        continue
                    hits[key] = ClauseHit(
                        doc_id=r["doc_id"], doc_title=r["doc_title"],
                        number=r["number"], text=r["text"],
                        section_title=r["section_title"],
                        score=float(r["child_score"]) * 0.85, reason="parent")

                for r in s.run(_SIBLINGS_BY_CONCEPT, seeds=seeds,
                               min_shared=2, limit=max_total).data():
                    key = (r["doc_id"], r["number"])
                    if key in hits:
                        continue
                    hits[key] = ClauseHit(
                        doc_id=r["doc_id"], doc_title=r["doc_title"],
                        number=r["number"], text=r["text"],
                        section_title=r["section_title"],
                        score=float(r["base"]) * 0.70, reason="cross_doc")
        except Exception as e:
            logger.warning("clause_vector_retrieve_failed | %s", e)
            return []

        if doc_hint:
            for h in hits.values():
                if doc_hint in h.doc_id:
                    h.score *= 1.15

        ranked = sorted(hits.values(), key=lambda h: h.score, reverse=True)
        return ranked[:max_total]