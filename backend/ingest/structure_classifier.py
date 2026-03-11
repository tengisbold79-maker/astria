import re
from dataclasses import dataclass
from typing import Dict, Any

@dataclass
class StructureDecision:
    is_structured: bool
    score: float
    features: Dict[str, Any]

_HEADING_RE = re.compile(r"(?m)^\s*(\d+(\.\d+){0,5})\s+[^0-9].{2,120}$")
_KEYVAL_RE  = re.compile(r"(?m)^\s*[^:\n]{2,60}:\s+.{1,200}$")
_TABLE_RE   = re.compile(r"(?m)^(?:\S+\s{2,}\S+.*|\|.+\|)$")

def detect_structured(text: str, filename: str = "") -> StructureDecision:
    """
    Heuristic classifier: returns score in [0,1].
    High score => structured (procedures, policies, numbered sections, key-value, tables).
    """
    t = (text or "").strip()
    n_chars = len(t)
    n_lines = t.count("\n") + 1 if t else 0

    headings = len(_HEADING_RE.findall(t))
    keyvals  = len(_KEYVAL_RE.findall(t))
    tables   = len(_TABLE_RE.findall(t))

    # densities
    heading_density = headings / max(n_lines, 1)
    keyval_density  = keyvals / max(n_lines, 1)
    table_density   = tables / max(n_lines, 1)

    # filename signals
    fname = (filename or "").lower()
    fname_score = 0.0
    for kw in ["журам", "policy", "procedure", "process", "гэрээ", "contract", "guideline", "manual", "sla"]:
        if kw in fname:
            fname_score = max(fname_score, 0.15)
    # text length signal (too short => unreliable)
    length_score = 0.0
    if n_chars >= 2000:
        length_score = 0.15
    elif n_chars >= 800:
        length_score = 0.08

    # combine (cap to [0,1])
    score = (
        min(heading_density * 6.0, 0.35) +
        min(keyval_density * 4.0, 0.25) +
        min(table_density  * 4.0, 0.15) +
        fname_score +
        length_score
    )
    score = max(0.0, min(1.0, score))
    is_structured = score >= 0.45

    return StructureDecision(
        is_structured=is_structured,
        score=score,
        features={
            "n_chars": n_chars,
            "n_lines": n_lines,
            "headings": headings,
            "keyvals": keyvals,
            "tables": tables,
            "heading_density": heading_density,
            "keyval_density": keyval_density,
            "table_density": table_density,
            "filename_signal": fname_score,
            "length_signal": length_score,
        },
    )
