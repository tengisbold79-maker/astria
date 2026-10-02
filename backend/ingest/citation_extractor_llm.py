# backend/ingest/citation_extractor_llm.py
"""
citation_extractor_llm.py — Иш татсан холбоосыг LLM-ээр гаргах

ЯАГААД ЭНЭ ХЭРЭГТЭЙ ВЭ:
citation_extractor.py нь regex дээр суурилдаг. Тэр нь хурдан, үнэгүй,
тогтвортой ч ЗӨВХӨН урьдчилан бичсэн хэв маягийг таньдаг. Байгууллага
бүр өөр өөрөөр бичдэг тул клиент бүрд regex гараар тааруулах шаардлага
гарна — 10 клиенттэй бол 10 удаа. Энэ нь бүтээгдэхүүн болгоход саад.

ШИЙДЭЛ — ХОЁР ДАВХАРГА:
  1. regex   → тодорхой, түгээмэл хэв маягийг үнэгүй барина
  2. LLM     → regex олоогүй, гэвч иш татсан СЭЖИГТЭЙ заалтуудыг задална

Зардал хэмнэх: LLM-д бүх заалтыг ЯВУУЛАХГҮЙ. Зөвхөн "заасан", "дагуу",
"журмын", "хуулийн" гэх мэт дохио үг агуулсан, ГЭВЧ regex олоогүй
заалтуудыг багцлаж илгээнэ. Ихэнх заалт LLM хүрэхгүй.

concept_miner.py-тай ижил зарчим: LLM унавал regex-ийн үр дүн хэвээр
үлдэнэ, ingest бүхэлдээ унахгүй.
"""

import os
import re
import json
import logging
from typing import List, Set, Tuple

from backend.ingest.document_parser import ParsedDocument
from backend.ingest.citation_extractor import Citation, extract_citations

logger = logging.getLogger(__name__)

# Иш татсан байж болзошгүй заалтыг илрүүлэх СУЛ шүүлтүүр.
# Зорилго нь нарийвчлал биш — LLM рүү явуулах нэрэдийг багасгах.
_HINT_WORDS = [
    "заас", "дагуу", "журм", "хууль", "хуул", "бодлого", "заалт",
    "хэсэгт", "зүйл", "хавсралт", "стандарт", "дээрх", "энэхүү",
    "тодорхойлсон", "заасны",
]

_NUM_HINT_RE = re.compile(r"\d+\.\d+")


def _needs_llm(text: str, already_found: Set[str]) -> bool:
    """Энэ заалтыг LLM рүү явуулах шаардлагатай юу?"""
    low = text.lower()
    if not any(w in low for w in _HINT_WORDS):
        return False
    # Тоон лавлагаа эсвэл нэрлэсэн баримт дурдсан байх ёстой
    if not (_NUM_HINT_RE.search(text) or "хууль" in low or "стандарт" in low):
        return False
    return True


def _llm_extract_batch(items: List[Tuple[str, str]]) -> List[dict]:
    """
    items: [(clause_number, clause_text), ...]
    Буцаах: [{"from": "3.2", "target": "1.1", "type": "same_doc",
              "doc": null}, ...]
    """
    from openai import OpenAI
    from backend.rag.embeddings import get_openai_client_kwargs, get_chat_model_name

    # Локал провайдер идэвхтэй бол автоматаар локал сервер рүү явна
    client = OpenAI(**get_openai_client_kwargs())
    model = get_chat_model_name()

    numbered = "\n".join(
        f"[{num}] {text[:400]}" for num, text in items
    )

    prompt = f"""Дараах нь байгууллагын дотоод журам/бодлогын заалтууд юм.
Заалт бүр өөр заалт, хавсралт, эсвэл гадаад хууль/стандартыг ИШ ТАТСАН эсэхийг тогтоо.

Заалтууд:
{numbered}

Дараах JSON форматаар хариул — өөр юу ч бичихгүй:
{{"citations": [
  {{"from": "3.2", "target": "1.1", "type": "same_doc", "doc": null}},
  {{"from": "1.2", "target": "1", "type": "appendix", "doc": null}},
  {{"from": "4.1", "target": "12", "type": "external", "doc": "Хөдөлмөрийн тухай хууль"}}
]}}

Дүрэм:
- type нь зөвхөн "same_doc", "appendix", "external" гурвын нэг
- same_doc: ижил баримтын өөр заалтыг иш татсан (target нь заалтын дугаар)
- appendix: хавсралтыг иш татсан (target нь хавсралтын дугаар)
- external: өөр хууль/журам/стандартыг иш татсан (doc нь түүний нэр, target нь зүйлийн дугаар эсвэл null)
- Иш татаагүй заалтыг ОРУУЛАХГҮЙ
- Заалт өөрийгөө иш татсан гэж бүү бич
- Таамаглаж бүү нэм — текстэд БОДИТООР байгаа иш татлагыг л бич"""

    resp = client.chat.completions.create(
        model=model,
        messages=[{"role": "user", "content": prompt}],
        temperature=0,
        max_tokens=900,
    )

    raw = (resp.choices[0].message.content or "").strip()
    # Qwen зэрэг reasoning загварын <think> блокыг арилгана
    raw = re.sub(r"<think>.*?</think>", "", raw, flags=re.DOTALL).strip()
    raw = re.sub(r"```json|```", "", raw).strip()
    data = json.loads(raw)
    return data.get("citations", []) or []


def extract_citations_hybrid(
    parsed: ParsedDocument,
    use_llm: bool = True,
    batch_size: int = 15,
) -> List[Citation]:
    """
    regex + LLM хосолсон иш татлага гаргагч.
    citation_extractor.extract_citations()-ийн ОРЛУУЛАГЧ — ижил төрөл буцаана.
    """
    # 1. regex давхарга (үргэлж ажиллана)
    citations = extract_citations(parsed)

    if not use_llm or not parsed.clauses:
        return citations

    valid_numbers = {c.number for c in parsed.clauses}
    found_from = {c.from_clause for c in citations}
    seen = {
        (c.from_clause, c.to_clause, c.kind, c.external_doc)
        for c in citations
    }

    # 2. LLM рүү явуулах нэрэдийг сонгох
    candidates = [
        (c.number, c.text)
        for c in parsed.clauses
        if c.number not in found_from and _needs_llm(c.text, found_from)
    ]

    if not candidates:
        logger.info("llm_citation_skipped | regex хангалттай | doc=%s", parsed.doc_id)
        return citations

    logger.info(
        "llm_citation_start | doc=%s | нэрэд=%d / нийт заалт=%d",
        parsed.doc_id, len(candidates), len(parsed.clauses)
    )

    # 3. Багцлаж LLM дуудах
    for i in range(0, len(candidates), batch_size):
        batch = candidates[i:i + batch_size]
        try:
            rows = _llm_extract_batch(batch)
        except Exception as e:
            logger.warning(
                "llm_citation_failed | doc=%s | batch=%d | %s",
                parsed.doc_id, i // batch_size, e
            )
            continue

        for r in rows:
            try:
                frm = str(r.get("from") or "").strip()
                target = r.get("target")
                target = str(target).strip() if target is not None else None
                kind = str(r.get("type") or "").strip()
                ext_doc = r.get("doc")
                ext_doc = str(ext_doc).strip() if ext_doc else None

                if not frm or frm not in valid_numbers:
                    continue
                if kind not in ("same_doc", "appendix", "external"):
                    continue
                if frm == target:
                    continue

                # same_doc бол зорилтот заалт БОДИТООР байх ёстой
                if kind == "same_doc":
                    if not target or target not in valid_numbers:
                        continue
                elif kind == "appendix":
                    if not target:
                        continue
                    target = f"Хавсралт {target}"
                elif kind == "external":
                    if not ext_doc:
                        continue

                key = (frm, target, kind, ext_doc)
                if key in seen:
                    continue
                seen.add(key)

                citations.append(Citation(
                    from_clause=frm,
                    to_clause=target,
                    kind=kind,
                    external_doc=ext_doc,
                    raw_excerpt="[LLM]",
                ))
            except Exception:
                continue

    logger.info(
        "llm_citation_done | doc=%s | нийт холбоос=%d", parsed.doc_id, len(citations)
    )
    return citations