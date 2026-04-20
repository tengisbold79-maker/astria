# backend/core/chunker.py
import re
from typing import List, Dict


def is_heading(line: str) -> bool:
    text = line.strip()
    if re.match(r"^(\d+(\.\d+)*)\s", text):
        return True
    if re.match(r"^[IVX]+[\.\)]\s", text):
        return True
    if re.match(r"^Хавсралт\s+\d+", text, re.IGNORECASE):
        return True
    if re.match(r"^[А-ЯӨҮЁ]{3,}", text) and len(text) < 80:
        return True
    return False


def is_list_item(line: str) -> bool:
    """Р1-Р6, L1-L4, суваг жагсаалт зэрэг мөрүүд"""
    text = line.strip()
    # Р1, Р2... жагсаалт — "Р1 –" эсвэл "- Р1 –" форматтай
    if re.match(r"^[РPP]\d\s*[–—-]", text):
        return True
    if re.match(r"^-\s*[РPP]\d\s*[–—-]", text):
        return True
    # L1, L2... жагсаалт
    if re.match(r"^L\d\s", text):
        return True
    # - эсвэл • жагсаалт
    if re.match(r"^[-•]\s", text):
        return True
    # Дуудлагын төв, Call center гэх мэт суваг жагсаалт
    if re.match(r"^(Дуудлагын|Call center|helpdesk|Outlook|Албан)", text, re.IGNORECASE):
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

    i = 0
    while i < len(paragraphs):
        p = paragraphs[i]

        if is_heading(p):
            # Өмнөх buffer хадгалах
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

            section_title = p
            buffer = []
            buffer_len = 0
            i += 1
            continue

        # ЗАСВАР: Жагсаалт мөр байвал дараагийн бүх жагсаалт мөрүүдийг
        # нэг chunk-д цуглуулна — Р1-Р6, суваг жэх мэт хэрчигдэхгүй болно
        if is_list_item(p):
            list_items = [p]
            j = i + 1
            while j < len(paragraphs) and (
                is_list_item(paragraphs[j]) or
                (not is_heading(paragraphs[j]) and len(paragraphs[j]) < 120)
            ):
                list_items.append(paragraphs[j])
                j += 1

            list_text = "\n".join(list_items)

            # Жагсаалтыг өмнөх buffer-тэй нэгтгэж болно уу?
            if buffer_len + len(list_text) + 1 <= max_chars:
                buffer.extend(list_items)
                buffer_len += len(list_text) + 1
            else:
                # Өмнөх buffer хадгалаад жагсаалтыг шинэ chunk болгоно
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
                buffer = list_items
                buffer_len = len(list_text)

            i = j
            continue

        # Энгийн параграф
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

        i += 1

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