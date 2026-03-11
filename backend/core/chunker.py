# backend/core/chunker.py

import re
from typing import List, Dict

def is_heading(line: str) -> bool:
    text = line.strip()
    if re.match(r"^(\d+(\.\d+)*)\s", text):
        return True
    if re.match(r"^[IVX]+[\.\)]\s", text):
        return True
    return False

def chunk_by_paragraphs(
    full_text: str,
    max_chars: int = 1200,
    overlap: int = 180
) -> List[Dict]:
    paragraphs = [p.strip() for p in full_text.split("\n") if p.strip()]
    chunks = []
    buffer = []
    buffer_len = 0
    section_title = "Body"
    order = 0

    for p in paragraphs:
        if is_heading(p):
            if buffer:
                text = "\n".join(buffer).strip()
                if text:
                    chunks.append({
                        "text": text,
                        "section_title": section_title,
                        "heading_level": 2,
                        "order": order,
                    })
                    order += 1

                    # overlap хадгална
                    tail = text[-overlap:] if overlap > 0 else ""
                    buffer = [tail] if tail else []
                    buffer_len = len(tail)
                else:
                    buffer = []
                    buffer_len = 0

            section_title = p
            continue

        if buffer_len + len(p) + 1 > max_chars and buffer:
            text = "\n".join(buffer).strip()
            chunks.append({
                "text": text,
                "section_title": section_title,
                "heading_level": 2,
                "order": order,
            })
            order += 1

            tail = text[-overlap:] if overlap > 0 else ""
            buffer = [tail, p] if tail else [p]
            buffer_len = sum(len(x) for x in buffer) + max(len(buffer) - 1, 0)
        else:
            buffer.append(p)
            buffer_len += len(p) + 1

    if buffer:
        text = "\n".join(buffer).strip()
        if text:
            chunks.append({
                "text": text,
                "section_title": section_title,
                "heading_level": 2,
                "order": order,
            })

    return chunks