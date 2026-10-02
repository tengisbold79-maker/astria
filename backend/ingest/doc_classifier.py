import os
import re
import json
import logging
from typing import Dict, List, Optional

logger = logging.getLogger(__name__)

MIN_USABLE_CHARS = int(os.getenv("DOC_MIN_CHARS", "120"))
FRAGMENT_MAX_CHARS = int(os.getenv("DOC_FRAGMENT_CHARS", "1200"))
DUP_SIM = float(os.getenv("DOC_DUP_SIM", "0.95"))

TYPES = [
    "contract", "contract_amendment", "contract_annex",
    "policy", "procedure", "standard",
    "invoice", "act", "official_letter", "order",
    "report", "minutes", "specification", "other",
]

_SIG = {
    "contract": [
        r"\bгэрээ\b", r"талууд", r"гэрээлэгч", r"захиалагч", r"гүйцэтгэгч",
        r"нийлүүлэгч", r"эрх\s+үүрэг", r"хүчин\s+төгөлдөр",
    ],
    "contract_amendment": [
        r"нэмэлт\s+өөрчлөл", r"гэрээнд\s+оруулах", r"нэмэлт\s+гэрээ",
        r"өөрчлөлт\s+оруулах", r"дугаар\s*\d+\s*-?\s*р?\s*нэмэлт",
    ],
    "contract_annex": [r"хавсралт", r"annex", r"appendix"],
    "invoice": [
        r"нэхэмжлэх", r"нэхэмжлэл", r"төлбөрийн\s+нэхэмжлэх",
        r"дүн\s*:", r"нийт\s+дүн", r"нөат", r"НӨАТ",
    ],
    "act": [r"\bакт\b", r"хүлээн\s+авах\s+акт", r"хүлээлцэх", r"тооллогын\s+акт"],
    "official_letter": [
        r"албан\s+бич", r"хүндэтгэсэн", r"илгээв", r"хариу\s+бич",
        r"^\s*№\s*\d+", r"тоот\s+бич",
    ],
    "order": [r"тушаал", r"захирамж", r"шийдвэр\s+гарга"],
    "policy": [r"бодлого", r"policy"],
    "procedure": [r"\bжурам\b", r"заавар", r"procedure", r"\bsop\b"],
    "standard": [r"\biso\b", r"стандарт", r"шаардлага\s+\d"],
    "report": [r"тайлан", r"report", r"дүн\s+шинжилгээ"],
    "minutes": [r"хурлын\s+тэмдэглэл", r"протокол", r"minutes"],
    "specification": [r"техникийн\s+нөхцөл", r"specification", r"үзүүлэлт"],
}

_DRAFT = [r"төсөл", r"draft", r"хэлэлцүүлэг", r"санал\s+авах", r"v\d+\s*draft"]
_SIGNED = [r"гарын\s+үсэг", r"тамга", r"баталсан", r"хүчин\s+төгөлдөр\s+болсон"]

_PROMPT = """Дараах баримт бичгийн ТӨРЛИЙГ тодорхойл.

Боломжит төрөл: %s

Зөвхөн JSON бич, өөр юу ч бичихгүй:
{"doc_type": "...", "confidence": 0.0-1.0, "is_fragment": true/false,
 "is_draft": true/false, "reason": "5 үгээс богино"}

is_fragment: баримт эхлэл эсвэл төгсгөлгүй, дунднаас тасарсан бол true.
is_draft: төсөл, батлагдаагүй хувилбар бол true.

Баримт (эхний хэсэг):
---
%s
---"""


def _score(text: str) -> Dict[str, int]:
    low = (text or "").lower()
    out = {}
    for t, pats in _SIG.items():
        n = sum(1 for p in pats if re.search(p, low, re.I | re.M))
        if n:
            out[t] = n
    return out


def _structural(text: str) -> Dict[str, object]:
    body = (text or "").strip()
    chars = len(body)
    low = body.lower()

    lines = [l for l in body.split("\n") if l.strip()]
    starts_mid = bool(lines) and bool(
        re.match(r"^[а-яөүёa-z\d\)\.,;]", lines[0].strip()))
    has_signature = any(re.search(p, low) for p in _SIGNED)
    is_draft = any(re.search(p, low) for p in _DRAFT)

    fragment = (chars < FRAGMENT_MAX_CHARS and starts_mid and not has_signature)
    junk = chars < MIN_USABLE_CHARS or len(body.split()) < 20

    return {
        "chars": chars,
        "is_fragment": fragment,
        "is_draft": is_draft,
        "has_signature": has_signature,
        "junk": junk,
    }


def _llm(text: str) -> Optional[Dict]:
    from openai import OpenAI
    from backend.rag.embeddings import get_openai_client_kwargs, get_chat_model_name

    try:
        client = OpenAI(**get_openai_client_kwargs())
        resp = client.chat.completions.create(
            model=get_chat_model_name(),
            messages=[{"role": "user",
                       "content": _PROMPT % (", ".join(TYPES), text[:4000])}],
            temperature=0,
            max_tokens=250,
        )
        raw = resp.choices[0].message.content or ""
        raw = re.sub(r"<think>.*?</think>", "", raw, flags=re.DOTALL)
        raw = re.sub(r"```json|```", "", raw).strip()
        return json.loads(raw)
    except Exception as e:
        logger.warning("classify_llm_failed | %s", e)
        return None


_PRIORITY = ["contract_amendment", "contract_annex", "invoice", "act",
             "order", "official_letter", "minutes", "contract",
             "standard", "policy", "procedure", "specification", "report"]


def classify(text: str, filename: str = "", use_llm: bool = True) -> Dict[str, object]:
    st = _structural(text)
    scores = _score((filename or "") + "\n" + (text or "")[:6000])

    if st["junk"] and not scores:
        return {"doc_type": "other", "status": "unusable", "confidence": 0.9,
                "reason": "текст хэт богино", **st}

    guess, conf = ("other", 0.0)
    if scores:
        strong = [t for t in _PRIORITY if scores.get(t, 0) >= 2]
        if not strong:
            strong = [t for t in _PRIORITY if scores.get(t, 0) >= 1]
        if strong:
            guess = strong[0]
            n = scores[guess]
            rank_bonus = 0.1 if _PRIORITY.index(guess) < 7 else 0.0
            conf = min(0.55 + n * 0.08 + rank_bonus, 0.95)

    if use_llm and conf < 0.7:
        llm = _llm(text)
        if llm and llm.get("doc_type") in TYPES:
            guess = llm["doc_type"]
            conf = float(llm.get("confidence") or 0.6)
            st["is_fragment"] = bool(llm.get("is_fragment")) or st["is_fragment"]
            st["is_draft"] = bool(llm.get("is_draft")) or st["is_draft"]

    status = "active"
    if st["junk"] and guess == "other":
        status = "unusable"
    elif st["is_fragment"]:
        status = "fragment"
    elif st["is_draft"]:
        status = "draft"

    return {"doc_type": guess, "status": status, "confidence": round(conf, 2), **st}


_DUP_CYPHER = """
MATCH (a:Doc {doc_id: $doc_id})-[:HAS_CLAUSE]->(ca:Clause)
WHERE ca.embedding IS NOT NULL
WITH ca LIMIT 8
CALL db.index.vector.queryNodes($idx, 3, ca.embedding)
YIELD node AS cb, score
WHERE cb.doc_id <> $doc_id AND score >= $sim
WITH cb.doc_id AS other, count(*) AS hits
WHERE hits >= 4
MATCH (d:Doc {doc_id: other})
RETURN other AS doc_id, coalesce(d.title, other) AS title, hits
ORDER BY hits DESC LIMIT 3
"""


def find_duplicates(driver, doc_id: str) -> List[Dict]:
    try:
        with driver.session() as s:
            return s.run(_DUP_CYPHER, doc_id=doc_id,
                         idx=os.getenv("CLAUSE_VEC_INDEX", "astria_clause_vec"),
                         sim=DUP_SIM).data()
    except Exception:
        return []


def store(driver, doc_id: str, info: Dict, duplicates: List[Dict] = None):
    with driver.session() as s:
        s.run("""
            MATCH (d:Doc {doc_id: $id})
            SET d.doc_type = $doc_type,
                d.status = $status,
                d.classify_confidence = $conf,
                d.char_count = $chars
        """, id=doc_id, doc_type=info["doc_type"], status=info["status"],
             conf=info["confidence"], chars=info["chars"])

        if duplicates:
            s.run("""
                MATCH (d:Doc {doc_id: $id})
                UNWIND $dups AS dup
                MATCH (o:Doc {doc_id: dup.doc_id})
                MERGE (d)-[r:DUPLICATE_OF]->(o)
                  SET r.shared_clauses = dup.hits
            """, id=doc_id, dups=duplicates)