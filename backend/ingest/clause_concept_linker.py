# backend/ingest/clause_concept_linker.py
"""
clause_concept_linker.py — Clause ба Concept-ийг холбоно

ЯАГААД ХЭРЭГТЭЙ ВЭ:
batch_ingest.py нь Concept-ийг ЗӨВХӨН Doc болон Chunk-тай холбодог:
    (Doc)-[:HAS_CONCEPT]->(Concept)
    (Chunk)-[:HAS_CONCEPT]->(Concept)

Clause node-ууд Concept-тэй ХОЛБООГҮЙ байсан тул Concept-д суурилсан
traversal заалт хүртэл хүрч чаддаггүй байв. Энэ модуль тэр гүүрийг барина:
    (Clause)-[:HAS_CONCEPT]->(Concept)

Ингэснээр "нууц үг" гэсэн ойлголт 4 өөр бодлогын ТОДОРХОЙ ЗААЛТУУД руу
хөтөлнө — энэ нь vector хайлт хийж чаддаггүй хөндлөн холболт юм.

Тааруулах арга: Монгол хэлний залгавар тооцсон язгуур тааруулалт.
"нууц үг" гэсэн ойлголт "нууц үгийг", "нууц үгээ" гэсэн хэлбэрийг ч олно.
"""

import re
import logging
from typing import List, Tuple

from backend.ingest.document_parser import ParsedDocument

logger = logging.getLogger(__name__)


def _normalize(s: str) -> str:
    s = (s or "").lower().replace("ё", "е")
    return " ".join(s.split())


def _stem(word: str) -> str:
    """query_router.py-ийн язгуурлагчтай ижил зарчим."""
    suffixes = [
        "уудыг", "үүдийг", "уудад", "үүдэд", "ууд", "үүд",
        "ийнх", "ыныг", "ийныг",
        "аас", "ээс", "оос", "өөс",
        "ийн", "ыны", "ний", "ны", "ий", "ын",
        "ийг", "ыг", "ыг", "иг",
        "тай", "тэй", "той", "тэй",
        "даа", "дээ", "доо", "дөө",
        "аар", "ээр", "оор", "өөр",
        "луу", "лүү", "руу", "рүү",
        "ад", "эд", "од", "өд",
        "д", "т", "г", "ыг",
    ]
    w = word.lower()
    for s in suffixes:
        if w.endswith(s) and len(w) - len(s) >= 3:
            return w[: len(w) - len(s)]
    return w


_VOWELS = "аэиоуөүяеёюы"


def _reduce_vowel(word: str) -> str:
    """Монгол хэлний эгшиг унах зүй тогтол.

    Залгавар авахад сүүлийн үеийн богино эгшиг унадаг:
        хэрэгсэл -> хэрэгсл(ийг),  журам -> журм(ын),
        дүрэм -> дүрм(ийн),        ажил -> ажл(ын)
    Тааруулахад энэ богино хувилбарыг ч шалгана.
    """
    w = word.lower()
    if len(w) < 4 or w[-1] in _VOWELS:
        return w
    # сүүлээс 2 дахь тэмдэгт эгшиг бол түүнийг хасна
    if w[-2] in _VOWELS and w[-3] not in _VOWELS:
        return w[:-2] + w[-1]
    return w


def _concept_stems(concept_name: str) -> List[List[str]]:
    """Ойлголтын нэрийг үг тус бүрээр язгуурлана.

    Үг бүрд НЭГЭЭС ОЛОН хувилбар буцаана (бүтэн язгуур + эгшиг унасан
    хувилбар). Тааруулахдаа аль нэг хувилбар таарвал хангалттай.
    """
    words = re.split(r"[\s\-/]+", _normalize(concept_name))
    variants: List[List[str]] = []
    for w in words:
        if len(w) < 3:
            continue
        base = _stem(w)
        reduced = _reduce_vowel(base)
        opts = [base] if base == reduced else [base, reduced]
        variants.append(opts)
    return variants


def _clause_matches_concept(clause_text_norm: str, stem_variants: List[List[str]]) -> bool:
    """Ойлголтын БҮХ үг (аль нэг хувилбараараа) заалтад байвал тохирсонд тооцно."""
    if not stem_variants:
        return False
    return all(
        any(opt in clause_text_norm for opt in opts)
        for opts in stem_variants
    )


def link_clause_concepts(
    driver,
    doc_id: str,
    parsed: ParsedDocument,
    concepts: List[Tuple[str, float]],
) -> int:
    """
    Заалт бүрийг түүнд агуулагдах ойлголтуудтай холбоно.
    Буцаах: үүсгэсэн холбоосын тоо.
    """
    if not concepts or not parsed.clauses:
        return 0

    # Ойлголт бүрийн язгуурыг урьдчилан бэлдэнэ
    concept_stems = [(name, _concept_stems(name)) for name, _ in concepts]

    # ── ЭЦГИЙН КОНТЕКСТ ӨВЛҮҮЛЭХ ────────────────────────────────
    # Жагсаалтын дэд заалт ихэвчлэн НҮЦГЭН байдаг:
    #   4.1   "Хэрэглэгчийн түвшний нууц үгийг дараах шаардлагад нийцнэ:"
    #   4.1.1 "Хамгийн багадаа 8 тэмдэгтийн урттай байна."
    # 4.1.1-д "нууц үг" гэсэн үг БАЙХГҮЙ тул ойлголт холбогдохгүй,
    # улмаас "нууц үг хэдэн тэмдэгт вэ?" гэсэн асуултад олдохгүй.
    # Тиймээс заалт бүрийг ӨӨРИЙН + ЭЦГИЙН текстээр тааруулна.
    by_number = {c.number: c for c in parsed.clauses}

    def _ancestor_text(number: str) -> str:
        parts = number.split(".")
        out = []
        for i in range(1, len(parts)):
            parent = ".".join(parts[:i])
            p = by_number.get(parent)
            if p is not None:
                out.append(p.text)
        return " ".join(out)

    rows = []
    for clause in parsed.clauses:
        combined = clause.text + " " + _ancestor_text(clause.number)
        text_norm = _normalize(combined)
        matched = [
            name for name, stems in concept_stems
            if _clause_matches_concept(text_norm, stems)
        ]
        if matched:
            rows.append({
                "doc_id": doc_id,
                "number": clause.number,
                "concepts": matched,
            })

    if not rows:
        return 0

    cypher = """
    UNWIND $rows AS row
    MATCH (cl:Clause {doc_id: row.doc_id, number: row.number})
    UNWIND row.concepts AS cname
    MERGE (k:Concept {name: cname})
    MERGE (cl)-[:HAS_CONCEPT]->(k)
    """

    with driver.session() as s:
        s.run(cypher, rows=rows)

    total = sum(len(r["concepts"]) for r in rows)
    logger.info(
        "clause_concepts_linked | doc=%s | заалт=%d | холбоос=%d",
        doc_id, len(rows), total
    )
    return total