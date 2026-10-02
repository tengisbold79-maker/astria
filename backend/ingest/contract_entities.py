import os
import re
import json
import logging
from typing import Dict, List, Optional

logger = logging.getLogger(__name__)

MAX_CHARS = int(os.getenv("CONTRACT_EXTRACT_CHARS", "6000"))

_HINT = re.compile(
    r"(гэрээ|contract|нийлүүлэгч|supplier|захиалагч|гүйцэтгэгч|талууд)", re.I)

_PROMPT = """Дараах баримтаас ГЭРЭЭНИЙ мэдээллийг гарга.

Баримт нь гэрээ биш бол {"is_contract": false} гэж хариул.

Гэрээ бол зөвхөн JSON бич, өөр юу ч бичихгүй:
{
  "is_contract": true,
  "contract_no": "гэрээний дугаар эсвэл null",
  "parties": ["тал 1 нэр", "тал 2 нэр"],
  "supplier": "нийлүүлэгч/гүйцэтгэгч талын нэр эсвэл null",
  "customer": "захиалагч талын нэр эсвэл null",
  "subject": "гэрээний зүйл, 10 үгээс богино",
  "start_date": "YYYY-MM-DD эсвэл null",
  "end_date": "YYYY-MM-DD эсвэл null",
  "amount": тоо эсвэл null,
  "currency": "MNT/USD/… эсвэл null"
}

Баримт:
---
%s
---"""


def looks_like_contract(text: str) -> bool:
    head = (text or "")[:3000]
    return len(_HINT.findall(head)) >= 2


def _strip(raw: str) -> str:
    raw = re.sub(r"<think>.*?</think>", "", raw or "", flags=re.DOTALL)
    raw = re.sub(r"```json|```", "", raw)
    return raw.strip()


def extract_contract(text: str) -> Optional[Dict]:
    if not looks_like_contract(text):
        return None

    from openai import OpenAI
    from backend.rag.embeddings import get_openai_client_kwargs, get_chat_model_name

    client = OpenAI(**get_openai_client_kwargs())
    try:
        resp = client.chat.completions.create(
            model=get_chat_model_name(),
            messages=[{"role": "user", "content": _PROMPT % text[:MAX_CHARS]}],
            temperature=0,
            max_tokens=700,
        )
        data = json.loads(_strip(resp.choices[0].message.content))
    except Exception as e:
        logger.warning("contract_extract_failed | %s", e)
        return None

    if not data.get("is_contract"):
        return None

    for k in ("start_date", "end_date"):
        v = data.get(k)
        if v and not re.match(r"^\d{4}-\d{2}-\d{2}$", str(v)):
            data[k] = None
    if data.get("amount") is not None:
        try:
            data["amount"] = float(data["amount"])
        except (TypeError, ValueError):
            data["amount"] = None

    return data


_CYPHER = """
MATCH (d:Doc {doc_id: $doc_id})
MERGE (ct:Contract {doc_id: $doc_id})
  SET ct.contract_no = $contract_no,
      ct.subject     = $subject,
      ct.start_date  = $start_date,
      ct.end_date    = $end_date,
      ct.amount      = $amount,
      ct.currency    = $currency
MERGE (d)-[:DESCRIBES]->(ct)
WITH ct
FOREACH (name IN $suppliers |
  MERGE (s:Party {name: name})
  MERGE (s)-[:SUPPLIES]->(ct))
WITH ct
FOREACH (name IN $customers |
  MERGE (c:Party {name: name})
  MERGE (ct)-[:FOR_CUSTOMER]->(c))
"""


def ingest_contract(driver, doc_id: str, data: Dict):
    suppliers = [data["supplier"]] if data.get("supplier") else []
    customers = [data["customer"]] if data.get("customer") else []
    if not suppliers:
        parties = data.get("parties") or []
        suppliers = parties[1:2] if len(parties) > 1 else []

    with driver.session() as s:
        s.run(_CYPHER,
              doc_id=doc_id,
              contract_no=data.get("contract_no"),
              subject=data.get("subject"),
              start_date=data.get("start_date"),
              end_date=data.get("end_date"),
              amount=data.get("amount"),
              currency=data.get("currency"),
              suppliers=[x for x in suppliers if x],
              customers=[x for x in customers if x])


def find_party(driver, query: str) -> List[Dict]:
    with driver.session() as s:
        return s.run("""
            MATCH (p:Party)
            WHERE toLower(p.name) CONTAINS toLower($q)
            RETURN p.name AS name LIMIT 5
        """, q=query).data()


def contracts_of(driver, party: str) -> List[Dict]:
    with driver.session() as s:
        return s.run("""
            MATCH (p:Party)-[:SUPPLIES]->(ct:Contract)
            WHERE toLower(p.name) CONTAINS toLower($q)
            MATCH (d:Doc)-[:DESCRIBES]->(ct)
            RETURN p.name AS party,
                   coalesce(ct.contract_no, ct.subject, d.doc_id) AS label,
                   ct.subject AS subject,
                   ct.start_date AS start_date,
                   ct.end_date AS end_date,
                   ct.amount AS amount,
                   ct.currency AS currency,
                   coalesce(d.title, d.doc_id) AS source
            ORDER BY coalesce(ct.end_date, '9999')
        """, q=party).data()


def expiring(driver, days: int = 60) -> List[Dict]:
    from datetime import date, timedelta
    limit = (date.today() + timedelta(days=days)).isoformat()
    today = date.today().isoformat()
    with driver.session() as s:
        return s.run("""
            MATCH (ct:Contract) WHERE ct.end_date >= $today AND ct.end_date <= $limit
            OPTIONAL MATCH (p:Party)-[:SUPPLIES]->(ct)
            MATCH (d:Doc)-[:DESCRIBES]->(ct)
            RETURN coalesce(p.name, '—') AS party,
                   coalesce(ct.contract_no, ct.subject) AS label,
                   ct.end_date AS end_date,
                   ct.amount AS amount, ct.currency AS currency,
                   coalesce(d.title, d.doc_id) AS source
            ORDER BY ct.end_date
        """, today=today, limit=limit).data()