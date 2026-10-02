# backend/ingest/document_parser.py
"""
document_parser.py — Гэрээ, дотоод журмын бүтэц задлагч (v2)

v1-ээс ялгаа: ХАМААГҮЙ илүү уян хатан.
v1 нь "1.1. текст" гэсэн ЯГ нэг форматыг л таньдаг байсан тул бодит
баримт дээр 0 заалт олсон. v2 нь дараах бүх хувилбарыг таньна:

  "1.1. текст"     "1.1 текст"      "1.1) текст"
  "1.1.- текст"    "  1.1.текст"    "1.1.<tab>текст"

Мөн PDF-ээс гарсан текстэд мөр таслал алдагдаж, бүх заалт нэг урт
мөрөнд наалдсан байвал (энэ маш түгээмэл) INLINE горимд шилжиж,
текстийн дундаас заалтын дугаарыг олж хуваадаг.

Ажиллах дараалал өөрчлөгдөөгүй:
  1. document_parser.py -> Section -> Clause
  2. chunker.py         -> урт Clause-ийг цаашид хэсэглэнэ
"""

import re
from dataclasses import dataclass, field
from typing import List, Optional, Tuple


@dataclass
class Clause:
    number: str
    text: str
    section_title: str
    order: int


@dataclass
class ParsedDocument:
    doc_id: str
    title: str
    sections: List[str] = field(default_factory=list)
    clauses: List[Clause] = field(default_factory=list)
    preamble: str = ""
    parse_mode: str = "line"   # "line" | "inline" | "none" — оношлогоонд хэрэгтэй


# ── Текст цэвэрлэгээ ──────────────────────────────────────────────
def _clean_text(text: str) -> str:
    """PDF/DOCX-ээс гардаг үл үзэгдэх тэмдэгтүүдийг арилгана."""
    if not text:
        return ""
    text = text.replace("\u00a0", " ").replace("\u200b", "").replace("\u00ad", "")
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = text.replace("\t", " ")
    return text


# ── Гарчгийн загварууд (v1-ээс өргөжсөн) ─────────────────────────
_CHAPTER_RE = re.compile(r"^[А-ЯӨҮЁ]{2,15}\s+БҮЛЭГ\b.*$")

_ARTICLE_RE = re.compile(
    r"^(?P<num>\d+)\s*(дугаар|дүгээр|-р|-рт|дэх|дахь)\s+зүйл\.?\s*(?P<title>.*)$",
    re.IGNORECASE,
)

_CONTRACT_SECTION_RE = re.compile(
    r"^(НЭГ|ХОЁР|ГУРАВ|ДӨРӨВ|ТАВ|ЗУРГАА|ДОЛОО|НАЙМ|ЕС|АРАВ|"
    r"АРВАН\s+НЭГ|АРВАН\s+ХОЁР)[\.\:]?\s+"
    r"(?P<title>[А-ЯӨҮЁ][А-ЯӨҮЁ\s,\-\.]{1,80})$"
)

# Бүхэлдээ том үсгээр бичсэн богино мөр — гарчиг байх магадлалтай
_ALLCAPS_RE = re.compile(r"^[А-ЯӨҮЁ][А-ЯӨҮЁ\s,\-\.№0-9]{4,70}$")


def _is_heading(line: str) -> bool:
    if _CHAPTER_RE.match(line) or _ARTICLE_RE.match(line) or _CONTRACT_SECTION_RE.match(line):
        return True
    if _ALLCAPS_RE.match(line) and not re.match(r"^\d", line):
        return True
    return False


# ── Заалтын загвар: НЭЛЭЭД уян хатан ─────────────────────────────
# {1,3} байсан -> {1,5}: 4 хэсгээс урт дугаарыг уншиж чаддаггүй байв.
# "3.1.1.4.1" нь "3.1.1.4" болж таслагдаж, ӨӨР заалтууд ИЖИЛ дугаартай
# болно. Neo4j-д (doc_id, number) UNIQUE тул тэдгээр нэг node болж
# нийлж, агуулга АЛДАГДАЖ байсан.
_CLAUSE_LINE_RE = re.compile(
    r"^\s*(?P<num>\d+(?:\.\d+){1,5})\s*[\.\)]?\s*[-–—]?\s*(?P<text>\S.*)$"
)

# INLINE горим: текстийн дундаас заалтын дугаар олох
_CLAUSE_INLINE_RE = re.compile(
    r"(?:(?<=^)|(?<=[\.\;\:]\s))"
    r"(?P<num>\d+(?:\.\d+){1,5})\s*[\.\)]\s+"
)


def _looks_like_clause_number(num: str) -> bool:
    """'45,000,000' эсвэл '2026.3.15' зэргийг заалт гэж андуурахаас хамгаална."""
    parts = num.split(".")
    if len(parts[0]) > 2:
        return False
    if parts[0].isdigit() and 1900 < int(parts[0]) < 2100:
        return False
    for p in parts:
        if not p.isdigit() or len(p) > 3:
            return False
    return True


# ── LINE горим (үндсэн) ───────────────────────────────────────────
def _parse_by_lines(text: str) -> Tuple[List[str], List[Clause], str]:
    lines = [l.rstrip() for l in text.split("\n")]

    sections: List[str] = []
    clauses: List[Clause] = []
    preamble_lines: List[str] = []

    current_section = "Ерөнхий"
    current_clause: Optional[Clause] = None
    order = 0
    seen_first_clause = False

    def flush():
        nonlocal current_clause
        if current_clause is not None:
            current_clause.text = " ".join(current_clause.text.split()).strip()
            if current_clause.text:
                clauses.append(current_clause)
        current_clause = None

    for raw in lines:
        line = raw.strip()
        if not line:
            continue

        m = _CLAUSE_LINE_RE.match(line)
        if m and _looks_like_clause_number(m.group("num")):
            flush()
            seen_first_clause = True
            current_clause = Clause(
                number=m.group("num").rstrip("."),
                text=m.group("text"),
                section_title=current_section,
                order=order,
            )
            order += 1
            continue

        if _is_heading(line):
            flush()
            current_section = line
            if current_section not in sections:
                sections.append(current_section)
            continue

        if current_clause is not None:
            current_clause.text += " " + line
        elif not seen_first_clause:
            preamble_lines.append(line)

    flush()
    return sections, clauses, "\n".join(preamble_lines).strip()


# ── INLINE горим (fallback: мөр таслал алдагдсан PDF) ────────────
def _parse_inline(text: str) -> Tuple[List[str], List[Clause], str]:
    """Бүх текстийг нэг урсгал гэж үзэж, заалтын дугаараар хуваана."""
    flat = " ".join(text.split())

    matches = [
        m for m in _CLAUSE_INLINE_RE.finditer(flat)
        if _looks_like_clause_number(m.group("num"))
    ]
    if len(matches) < 2:
        return [], [], flat[:500]

    clauses: List[Clause] = []
    preamble = flat[: matches[0].start()].strip()

    for i, m in enumerate(matches):
        start = m.end()
        end = matches[i + 1].start() if i + 1 < len(matches) else len(flat)
        body = flat[start:end].strip()
        if body:
            clauses.append(Clause(
                number=m.group("num").rstrip("."),
                text=body,
                section_title="Ерөнхий",
                order=i,
            ))

    return [], clauses, preamble


# ── Гол функц ─────────────────────────────────────────────────────
def parse_document(text: str, doc_id: str, title: str = "") -> ParsedDocument:
    text = _clean_text(text)

    sections, clauses, preamble = _parse_by_lines(text)
    mode = "line"

    # LINE горим бүтэлгүйтвэл INLINE оролдоно
    if len(clauses) < 2:
        s2, c2, p2 = _parse_inline(text)
        if len(c2) > len(clauses):
            sections, clauses, preamble = s2, c2, p2
            mode = "inline"

    if not clauses:
        mode = "none"

    return ParsedDocument(
        doc_id=doc_id,
        title=title or doc_id,
        sections=sections,
        clauses=clauses,
        preamble=preamble,
        parse_mode=mode,
    )