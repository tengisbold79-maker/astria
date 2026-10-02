import re
from typing import Dict, List, Optional

import docx

_CODE_RE = re.compile(r"[A-ZА-ЯӨҮ]{1,3}\d?\s*-\s*[A-ZА-ЯӨҮ]{2,4}\s*-\s*\d+", re.I)
_LABEL_MAX = 60
_VALUE_MAX = 400


def _cells(row) -> List[str]:
    out = []
    for c in row.cells:
        t = " ".join((c.text or "").split())
        if not out or out[-1] != t:
            out.append(t)
    return out


def _norm_code(s: str) -> str:
    return re.sub(r"\s*-\s*", "-", " ".join(s.split()).upper())


def _is_label(s: str) -> bool:
    if not s or len(s) > _LABEL_MAX:
        return False
    if s.endswith(":"):
        return True
    return len(s.split()) <= 4 and not _CODE_RE.search(s)


def extract_fields(path: str) -> List[Dict[str, str]]:
    try:
        d = docx.Document(path)
    except Exception:
        return []

    fields: List[Dict[str, str]] = []
    seen = set()

    for table in d.tables:
        rows = [_cells(r) for r in table.rows]
        header = rows[0] if rows else []
        header_is_label = len(header) > 1 and all(_is_label(h) for h in header if h)

        for cells in rows:
            vals = [c for c in cells if c]
            if len(vals) < 2:
                continue

            label, value = vals[0], vals[1]
            if not _is_label(label) or not value:
                continue
            if value.endswith(":"):
                value = next((v for v in vals[2:] if v and not v.endswith(":")), "")
            if not value or len(value) > _VALUE_MAX:
                continue
            if header_is_label and value == label:
                continue

            key = label.rstrip(":").strip()
            if not key:
                continue
            sig = (key.lower(), value.lower())
            if sig in seen:
                continue
            seen.add(sig)
            fields.append({"label": key, "value": value})

    return fields


def extract_codes(path: str) -> Dict[str, object]:
    try:
        d = docx.Document(path)
    except Exception:
        return {"own": None, "related": []}

    own: Optional[str] = None
    found: List[Dict[str, str]] = []
    seen = set()

    for table in d.tables:
        for row in table.rows:
            cells = _cells(row)
            vals = [c for c in cells if c]
            if not vals:
                continue
            line = " | ".join(vals)
            label = vals[0].lower()
            for m in _CODE_RE.finditer(line):
                code = _norm_code(m.group(0))
                if own is None and ("дугаар" in label or "код" in label):
                    own = code
                    continue
                if code in seen:
                    continue
                title = next((c for c in vals if not _CODE_RE.search(c) and len(c) > 4), "")
                if "дугаар" in label or "код" in label:
                    continue
                seen.add(code)
                found.append({"code": code, "title": title})

    for p in d.paragraphs:
        for m in _CODE_RE.finditer(p.text or ""):
            code = _norm_code(m.group(0))
            if code == own or code in seen:
                continue
            seen.add(code)
            found.append({"code": code, "title": ""})

    related = [f for f in found if f["code"] != own]
    return {"own": own, "related": related}