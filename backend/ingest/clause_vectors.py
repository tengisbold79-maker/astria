import os
import logging
from typing import List, Dict

logger = logging.getLogger(__name__)

CLAUSE_INDEX = os.getenv("CLAUSE_VEC_INDEX", "astria_clause_vec")
DIMS = int(os.getenv("NEO4J_INDEX_DIMENSIONS", "3072"))
BATCH = int(os.getenv("CLAUSE_EMBED_BATCH", "64"))


def ensure_clause_vector_index(driver):
    with driver.session() as s:
        s.run(f"""
            CREATE VECTOR INDEX {CLAUSE_INDEX} IF NOT EXISTS
            FOR (c:Clause) ON (c.embedding)
            OPTIONS {{indexConfig: {{
                `vector.dimensions`: {DIMS},
                `vector.similarity_function`: 'cosine'
            }}}}
        """)


def _context_text(number: str, text: str, doc_title: str,
                  section: str, parents: Dict[str, str]) -> str:
    parts = [doc_title]
    if section:
        parts.append(section)
    segs = number.split(".")
    for i in range(1, len(segs)):
        p = parents.get(".".join(segs[:i]))
        if p:
            parts.append(p)
    parts.append(text)
    return " — ".join(x for x in parts if x)


def embed_document_clauses(driver, doc_id: str, parsed, doc_title: str = ""):
    from backend.rag.embeddings import get_embeddings

    clauses = getattr(parsed, "clauses", None) or []
    if not clauses:
        return 0

    parents = {c.number: " ".join((c.text or "").split()) for c in clauses}
    payload: List[Dict[str, str]] = []
    for c in clauses:
        body = " ".join((c.text or "").split())
        if not body:
            continue
        payload.append({
            "number": c.number,
            "text": _context_text(c.number, body, doc_title,
                                  getattr(c, "section_title", "") or "", parents),
        })

    if not payload:
        return 0

    emb = get_embeddings()
    done = 0
    for i in range(0, len(payload), BATCH):
        chunk = payload[i:i + BATCH]
        try:
            vectors = emb.embed_documents([p["text"] for p in chunk])
        except Exception as e:
            logger.warning("clause_embed_failed | %s | %s", doc_id, e)
            return done
        rows = [{"number": p["number"], "vec": v}
                for p, v in zip(chunk, vectors)]
        with driver.session() as s:
            s.run("""
                UNWIND $rows AS row
                MATCH (c:Clause {doc_id: $doc_id, number: row.number})
                CALL db.create.setNodeVectorProperty(c, 'embedding', row.vec)
            """, doc_id=doc_id, rows=rows)
        done += len(rows)

    return done


def clause_index_ready(driver) -> bool:
    try:
        with driver.session() as s:
            r = s.run("MATCH (c:Clause) WHERE c.embedding IS NOT NULL "
                      "RETURN count(c) AS n").single()
            return bool(r and r["n"] > 0)
    except Exception:
        return False