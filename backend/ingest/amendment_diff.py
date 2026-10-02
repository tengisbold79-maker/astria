import os
import re
import logging
from typing import Dict, List, Optional

logger = logging.getLogger(__name__)

MATCH_SIM = float(os.getenv("AMENDMENT_CLAUSE_SIM", "0.80"))

_REF = re.compile(r"(\d{4})\s*-\s*(\d{2,4})|№\s*([\w\-/]+)")
_CLAUSE_REF = re.compile(r"(\d+(?:\.\d+){0,4})\s*-?\s*[рдт]?\s*(?:дэх|дугаар|тоот)?\s*заалт")
_NUM_UNIT = re.compile(
    r"(\d[\d\s,]*(?:[.,]\d+)?)\s*(хоног|өдөр|сар|жил|хувь|хувийн|%|төгрөг|₮|литр)")

_UNIT_NORM = {
    "өдөр": "хоног", "хоног": "хоног", "сар": "сар", "жил": "жил",
    "хувь": "хувь", "хувийн": "хувь", "%": "хувь",
    "төгрөг": "төгрөг", "₮": "төгрөг", "литр": "литр",
}


def _norm_num(s: str) -> Optional[float]:
    s = s.strip()
    m = re.search(r"[.,](\d+)$", s)
    if m and len(m.group(1)) <= 2 and re.search(r"\d[.,]\d", s):
        s = re.sub(r"[\s,](?=\d{3}\b)", "", s)
        s = s.replace(",", ".")
    else:
        s = re.sub(r"[\s,]", "", s)
    try:
        return float(s)
    except ValueError:
        return None


def measures(text: str) -> Dict[str, List[float]]:
    out: Dict[str, List[float]] = {}
    for num, unit in _NUM_UNIT.findall(text or ""):
        u = _UNIT_NORM.get(unit.lower())
        v = _norm_num(num)
        if u and v is not None:
            out.setdefault(u, [])
            if v not in out[u]:
                out[u].append(v)
    return out


def find_base_contract(driver, amendment_doc_id: str, text: str) -> Optional[Dict]:
    codes = set()
    for a, b, c in _REF.findall(text[:2500] or ""):
        if a and b:
            codes.add(f"{a}-{b}")
        if c:
            codes.add(c.strip())
    if not codes:
        return None

    with driver.session() as s:
        rows = s.run("""
            MATCH (d:Doc)-[:DESCRIBES]->(ct:Contract)
            WHERE d.doc_id <> $self
              AND coalesce(d.doc_type,'') = 'contract'
              AND any(c IN $codes WHERE
                    coalesce(ct.contract_no,'') CONTAINS c
                 OR coalesce(d.title,'') CONTAINS c)
            RETURN d.doc_id AS doc_id, coalesce(d.title, d.doc_id) AS title,
                   ct.contract_no AS contract_no, ct.amount AS amount
            LIMIT 1
        """, self=amendment_doc_id, codes=sorted(codes)).data()
    return rows[0] if rows else None


_MATCH_CLAUSE = """
MATCH (a:Clause {doc_id: $amend_id, number: $number})
WHERE a.embedding IS NOT NULL
CALL db.index.vector.queryNodes($idx, 8, a.embedding)
YIELD node AS b, score
WHERE b.doc_id = $base_id AND score >= $sim
RETURN b.number AS number, b.text AS text, score AS score
ORDER BY score DESC LIMIT 1
"""


def diff_amendment(driver, amendment_doc_id: str, base_doc_id: str,
                   parsed) -> List[Dict]:
    clauses = getattr(parsed, "clauses", None) or []
    out = []

    with driver.session() as s:
        for c in clauses:
            new_text = " ".join((c.text or "").split())
            if len(new_text) < 30:
                continue

            target = None
            refs = _CLAUSE_REF.findall(new_text)
            if refs:
                rows = s.run("""
                    MATCH (b:Clause {doc_id: $base_id})
                    WHERE b.number IN $nums
                    RETURN b.number AS number, b.text AS text, 1.0 AS score
                    LIMIT 1
                """, base_id=base_doc_id, nums=list({r for r in refs})).data()
                if rows:
                    target = rows[0]

            if target is None:
                try:
                    rows = s.run(_MATCH_CLAUSE, amend_id=amendment_doc_id,
                                 number=c.number, base_id=base_doc_id,
                                 idx=os.getenv("CLAUSE_VEC_INDEX",
                                               "astria_clause_vec"),
                                 sim=MATCH_SIM).data()
                    target = rows[0] if rows else None
                except Exception as e:
                    logger.warning("amendment_match_failed | %s", e)

            if target is None:
                continue

            old_text = " ".join((target["text"] or "").split())
            mo, mn = measures(old_text), measures(new_text)
            changes = []
            for unit in set(mo) & set(mn):
                if mo[unit] != mn[unit]:
                    changes.append({"unit": unit, "old": mo[unit], "new": mn[unit]})

            if not changes and old_text == new_text:
                continue

            out.append({
                "amend_clause": c.number,
                "base_clause": target["number"],
                "old_text": old_text[:400],
                "new_text": new_text[:400],
                "similarity": round(float(target["score"]), 3),
                "changes": changes,
                "material": bool(changes),
            })
    return out


_CYPHER = """
MATCH (a:Doc {doc_id: $amend_id})
MATCH (b:Doc {doc_id: $base_id})
MERGE (a)-[r:AMENDS]->(b)
  SET r.changed_clauses = $n, r.material = $material
WITH a, b
UNWIND $rows AS row
MATCH (ac:Clause {doc_id: $amend_id, number: row.amend_clause})
MATCH (bc:Clause {doc_id: $base_id,  number: row.base_clause})
MERGE (ac)-[m:MODIFIES]->(bc)
  SET m.old_text = row.old_text,
      m.new_text = row.new_text,
      m.material = row.material,
      m.summary  = row.summary
"""


def ingest_diff(driver, amendment_doc_id: str, base_doc_id: str,
                rows: List[Dict]) -> int:
    if not rows:
        return 0
    payload = []
    for r in rows:
        bits = []
        for ch in r["changes"]:
            o = ", ".join(_fmt(v) for v in ch["old"])
            n = ", ".join(_fmt(v) for v in ch["new"])
            bits.append(f"{ch['unit']}: {o} → {n}")
        payload.append({**r, "summary": "; ".join(bits)})

    with driver.session() as s:
        s.run(_CYPHER, amend_id=amendment_doc_id, base_id=base_doc_id,
              rows=payload, n=len(payload),
              material=any(r["material"] for r in rows))
    return len(payload)


def _fmt(v: float) -> str:
    return str(int(v)) if float(v).is_integer() else str(v)


def impact_of(driver, base_doc_id: str) -> Dict[str, List[Dict]]:
    with driver.session() as s:
        clauses = s.run("""
            MATCH (bc:Clause {doc_id: $id})<-[m:MODIFIES]-(ac:Clause)
            MATCH (ad:Doc {doc_id: ac.doc_id})
            RETURN bc.number AS base_clause, m.summary AS summary,
                   m.material AS material,
                   coalesce(ad.title, ad.doc_id) AS amendment
            ORDER BY bc.number
        """, id=base_doc_id).data()

        linked = s.run("""
            MATCH (d:Doc {doc_id: $id})-[:HAS_CLAUSE]->(c:Clause)-[:HAS_CONCEPT]->(k:Concept)
            MATCH (other:Clause)-[:HAS_CONCEPT]->(k)
            WHERE other.doc_id <> $id
            MATCH (od:Doc)-[:HAS_CLAUSE]->(other)
            WITH od, count(DISTINCT k) AS shared
            WHERE shared >= 2
            RETURN coalesce(od.title, od.doc_id) AS title,
                   coalesce(od.doc_type, 'other') AS doc_type, shared
            ORDER BY shared DESC LIMIT 10
        """, id=base_doc_id).data()

    return {"clauses": clauses, "affected": linked}


def recent_changes(driver, limit: int = 15) -> List[Dict]:
    with driver.session() as s:
        return s.run("""
            MATCH (a:Doc)-[r:AMENDS]->(b:Doc)
            OPTIONAL MATCH (a)-[:HAS_CLAUSE]->(ac:Clause)-[m:MODIFIES]->()
            WITH a, b, r, collect(DISTINCT m.summary)[0..3] AS samples
            RETURN coalesce(a.title, a.doc_id) AS amendment,
                   coalesce(b.title, b.doc_id) AS base,
                   r.changed_clauses AS n, r.material AS material,
                   samples AS samples
            ORDER BY r.material DESC, r.changed_clauses DESC
            LIMIT $limit
        """, limit=limit).data()
