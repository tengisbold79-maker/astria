# backend/ingest/citation_extractor.py
"""
citation_extractor.py — Заалт хоорондын иш татсан холбоос олох

document_parser.py-ийн гаргасан ParsedDocument-ийг оролт болгож авна.
Заалт бүрийн текстээс "энэ гэрээний 3.2-т заасны дагуу",
"дээрх 1.1-д заасан", "Хавсралт 1-д заасны дагуу",
"Хөдөлмөрийн тухай хуулийн 91 дүгээр зүйлд заасны дагуу" гэх мэт
хэллэгийг таньж, ямар заалт ямар заалт руу ишлэж байгааг гаргана.

ЧУХАЛ ХЯЗГААРЛАЛТ (шударгаар дурдъя):
Энэ бол regex-д суурилсан систем — Монгол хэлний бүх бичих хэв маягийг
100% барихгүй. Компани бүр өөр өөр стиль хэрэглэдэг тул чиний БОДИТ
баримт дээр туршиж, олдоогүй хэв маягийг нэмж тохируулах шаардлагатай.
Энэ бол эхлэл цэг, эцсийн шийдэл биш.
"""

import re
from dataclasses import dataclass
from typing import List, Optional

from backend.ingest.document_parser import ParsedDocument


@dataclass
class Citation:
    from_clause: str            # иш татаж буй заалт, "3.2"
    to_clause: Optional[str]    # иш татагдаж буй заалт, "1.1" (дотоод бол)
    kind: str                   # "same_doc" | "appendix" | "external"
    external_doc: Optional[str] # "external" үед: "Хөдөлмөрийн тухай хууль"
    raw_excerpt: str            # шалгахад зориулсан эх текстийн хэсэг


# ── Дотоод иш татах хэллэгүүд ("энэ гэрээний N.N-т заасан") ──────
_SAME_DOC_PATTERNS = [
    # "журам" → тийн ялгалд "журмын" болж 2 дахь эгшиг унадаг тул
    # "журм", "дүрэм" → "дүрм" хэлбэрийг ЗЭРЭГ шалгана
    re.compile(
        r"(энэ|энэхүү)\s+(гэрээ|журам|журм|дүрэм|дүрм)\w*\s+"
        r"(?P<num>\d+(?:\.\d+){1,3})[-–]?[тд]?\s+заас"
    ),
    re.compile(
        r"дээрх\s+(?P<num>\d+(?:\.\d+){1,3})[-–]?[тд]?\s+заас"
    ),
    re.compile(
        r"(?P<num>\d+(?:\.\d+){1,3})[-–]?[тд]\s+заасны?\s+дагуу"
    ),
    re.compile(
        r"(?P<num>\d+(?:\.\d+){1,3})\s+дэх\s+хэсэгт\s+заас"
    ),
]

# ── Хавсралтын иш татах ───────────────────────────────────────────
_APPENDIX_RE = re.compile(r"[Хх]авсралт\s*(?P<num>\d+)")

# ── Гадаад хууль/журам иш татах ───────────────────────────────────
# жишээ: "Хөдөлмөрийн тухай хуулийн 91 дүгээр зүйлд заасны дагуу"
_EXTERNAL_RE = re.compile(
    # "хууль" → "хуулийн" болоход ь-> ий болдог тул язгуур "хуул"-аар хайна
    r"(?P<doc>[А-ЯӨҮЁ][А-Яа-яӨөҮүЁё\s]{2,45}?(хуул|дүрм|дүрэм|стандарт))\w*\s+"
    r"(?P<num>\d+)\s*(дугаар|дүгээр)?\s+зүйл"
)


def extract_citations(parsed: ParsedDocument) -> List[Citation]:
    citations: List[Citation] = []
    seen = set()   # давхардлыг хасах: хоёр regex ижил текстэд таарч болно
    valid_numbers = {c.number for c in parsed.clauses}

    def _add(cit: Citation):
        key = (cit.from_clause, cit.to_clause, cit.kind, cit.external_doc)
        if key in seen:
            return
        seen.add(key)
        citations.append(cit)

    for clause in parsed.clauses:
        text = clause.text

        # 1. Дотоод заалт хоорондын иш
        for pattern in _SAME_DOC_PATTERNS:
            for m in pattern.finditer(text):
                target = m.group("num")
                if target == clause.number:
                    continue  # өөрийгөө ишлэхгүй
                _add(Citation(
                    from_clause=clause.number,
                    to_clause=target if target in valid_numbers else None,
                    kind="same_doc" if target in valid_numbers else "unresolved",
                    external_doc=None,
                    raw_excerpt=text[max(0, m.start() - 15):m.end() + 5],
                ))

        # 2. Хавсралт
        for m in _APPENDIX_RE.finditer(text):
            _add(Citation(
                from_clause=clause.number,
                to_clause=f"Хавсралт {m.group('num')}",
                kind="appendix",
                external_doc=None,
                raw_excerpt=text[max(0, m.start() - 15):m.end() + 5],
            ))

        # 3. Гадаад хууль/журам
        for m in _EXTERNAL_RE.finditer(text):
            _add(Citation(
                from_clause=clause.number,
                to_clause=m.group("num"),
                kind="external",
                external_doc=m.group("doc").strip(),
                raw_excerpt=text[max(0, m.start() - 10):m.end() + 5],
            ))

    return citations