import os
import re
import json
import logging
from typing import Dict, List, Optional

logger = logging.getLogger(__name__)

BATCH_CLAUSES = int(os.getenv("OBLIGATION_BATCH", "25"))

KINDS = ["payment", "delivery", "reporting", "renewal", "termination",
         "confidentiality", "warranty", "penalty", "compliance", "other"]

_TRIGGER = re.compile(
    r"(үүрэгтэй|хариуцна|төлнө|хүргэнэ|нийлүүлнэ|мэдэгдэнэ|ирүүлнэ|"
    r"хангана|биелүүлнэ|гүйцэтгэнэ|сунга|цуцал|алданги|торгууль|"
    r"хоног|өдрийн дотор|сарын дотор|хүртэл|ёстой|естой)", re.I)

_PROMPT = """Гэрээний заалтуудаас ҮҮРЭГ (obligation)-ийг гарга.

Заалт бүрд: хэн, юуг, хэзээ хүртэл, зөрчвөл ямар үр дагавар.
Үүрэг агуулаагүй заалтыг алгас.

Зөвхөн JSON массив бич, өөр юу ч бичихгүй:
[{"clause":"3.1","kind":"payment","actor":"Захиалагч",
  "action":"төлбөрийг шилжүүлнэ","due_text":"14 хоногийн дотор",
  "due_days":14,"penalty_pct":0.5,"amount":null,"critical":true}]

kind: %s
due_days: хоногоор тоо, эсвэл null
penalty_pct: алдангийн хувь тоогоор, эсвэл null
critical: мөнгө эсвэл гэрээ цуцлахтай холбоотой бол true

Заалтууд:
%s"""


def _candidates(clauses) -> List[Dict]:
    out = []
    for c in clauses:
        text = " ".join((getattr(c, "text", "") or "").split())
        if len(text) < 25:
            continue
        if not _TRIGGER.search(text):
            continue
        out.append({"number": c.number, "text": text})
    return out


def _call(block: List[Dict]) -> List[Dict]:
    from openai import OpenAI
    from backend.rag.embeddings import get_openai_client_kwargs, get_chat_model_name

    listing = "\n".join(f"[{b['number']}] {b['text'][:400]}" for b in block)
    try:
        client = OpenAI(**get_openai_client_kwargs())
        resp = client.chat.completions.create(
            model=get_chat_model_name(),
            messages=[{"role": "user",
                       "content": _PROMPT % (", ".join(KINDS), listing)}],
            temperature=0,
            max_tokens=2000,
        )
        raw = resp.choices[0].message.content or ""
        raw = re.sub(r"<think>.*?</think>", "", raw, flags=re.DOTALL)
        raw = re.sub(r"```json|```", "", raw).strip()
        data = json.loads(raw)
        return data if isinstance(data, list) else []
    except Exception as e:
        logger.warning("obligation_llm_failed | %s", e)
        return []


def _clean(rows: List[Dict], valid_numbers) -> List[Dict]:
    out = []
    for r in rows:
        num = str(r.get("clause") or "").strip()
        if num not in valid_numbers:
            continue
        kind = r.get("kind") if r.get("kind") in KINDS else "other"
        due = r.get("due_days")
        try:
            due = int(due) if due is not None else None
        except (TypeError, ValueError):
            due = None
        pct = r.get("penalty_pct")
        try:
            pct = float(pct) if pct is not None else None
        except (TypeError, ValueError):
            pct = None
        amt = r.get("amount")
        try:
            amt = float(amt) if amt is not None else None
        except (TypeError, ValueError):
            amt = None
        out.append({
            "clause": num, "kind": kind,
            "actor": (r.get("actor") or "").strip()[:80],
            "action": (r.get("action") or "").strip()[:200],
            "due_text": (r.get("due_text") or "").strip()[:80],
            "due_days": due, "penalty_pct": pct, "amount": amt,
            "critical": bool(r.get("critical")),
        })
    return out


def extract_obligations(parsed) -> List[Dict]:
    clauses = getattr(parsed, "clauses", None) or []
    cands = _candidates(clauses)
    if not cands:
        return []

    valid = {c["number"] for c in cands}
    found = []
    for i in range(0, len(cands), BATCH_CLAUSES):
        found.extend(_call(cands[i:i + BATCH_CLAUSES]))
    return _clean(found, valid)


_CYPHER = """
MATCH (d:Doc {doc_id: $doc_id})
OPTIONAL MATCH (d)-[:DESCRIBES]->(ct:Contract)
WITH d, ct
UNWIND $rows AS row
MATCH (cl:Clause {doc_id: $doc_id, number: row.clause})
MERGE (ob:Obligation {doc_id: $doc_id, clause: row.clause})
  SET ob.kind = row.kind,
      ob.actor = row.actor,
      ob.action = row.action,
      ob.due_text = row.due_text,
      ob.due_days = row.due_days,
      ob.penalty_pct = row.penalty_pct,
      ob.amount = row.amount,
      ob.critical = row.critical
MERGE (cl)-[:CREATES]->(ob)
FOREACH (_ IN CASE WHEN ct IS NULL THEN [] ELSE [1] END |
  MERGE (ct)-[:HAS_OBLIGATION]->(ob))
FOREACH (name IN CASE WHEN row.actor = '' THEN [] ELSE [row.actor] END |
  MERGE (p:Party {name: name})
  MERGE (p)-[:BOUND_BY]->(ob))
"""


def ingest_obligations(driver, doc_id: str, rows: List[Dict]):
    if not rows:
        return 0
    with driver.session() as s:
        s.run("MATCH (o:Obligation {doc_id:$id}) DETACH DELETE o", id=doc_id)
        s.run(_CYPHER, doc_id=doc_id, rows=rows)
    return len(rows)


def deadlines(driver, days: int = 90) -> List[Dict]:
    with driver.session() as s:
        return s.run("""
            MATCH (ct:Contract)-[:HAS_OBLIGATION]->(ob:Obligation)
            WHERE ct.end_date IS NOT NULL
            MATCH (d:Doc)-[:DESCRIBES]->(ct)
            OPTIONAL MATCH (p:Party)-[:SUPPLIES]->(ct)
            WITH ct, ob, d, p,
                 duration.inDays(date(), date(ct.end_date)).days AS left
            WHERE left >= 0 AND left <= $days
            RETURN coalesce(p.name, '—') AS party,
                   coalesce(ct.contract_no, ct.subject) AS contract,
                   ct.end_date AS end_date, left AS days_left,
                   ob.clause AS clause, ob.kind AS kind,
                   ob.action AS action, ob.critical AS critical,
                   coalesce(d.title, d.doc_id) AS source
            ORDER BY left, ob.clause
        """, days=days).data()


def exposure(driver) -> List[Dict]:
    with driver.session() as s:
        return s.run("""
            MATCH (ct:Contract)-[:HAS_OBLIGATION]->(ob:Obligation)
            WHERE ob.penalty_pct IS NOT NULL AND ct.amount IS NOT NULL
            MATCH (d:Doc)-[:DESCRIBES]->(ct)
            OPTIONAL MATCH (p:Party)-[:SUPPLIES]->(ct)
            RETURN coalesce(p.name, '—') AS party,
                   coalesce(ct.contract_no, ct.subject) AS contract,
                   ob.clause AS clause, ob.penalty_pct AS pct,
                   ct.amount AS amount,
                   ct.amount * ob.penalty_pct / 100.0 AS per_day,
                   coalesce(d.title, d.doc_id) AS source
            ORDER BY per_day DESC
        """).data()


def by_kind(driver, kind: str) -> List[Dict]:
    with driver.session() as s:
        return s.run("""
            MATCH (ob:Obligation {kind: $kind})<-[:CREATES]-(cl:Clause)
            MATCH (d:Doc)-[:HAS_CLAUSE]->(cl)
            OPTIONAL MATCH (ct:Contract)<-[:DESCRIBES]-(d)
            OPTIONAL MATCH (p:Party)-[:SUPPLIES]->(ct)
            RETURN coalesce(p.name, '—') AS party,
                   coalesce(d.title, d.doc_id) AS source,
                   ob.clause AS clause, ob.actor AS actor,
                   ob.action AS action, ob.due_text AS due_text,
                   ob.critical AS critical
            ORDER BY source, ob.clause
        """, kind=kind).data()