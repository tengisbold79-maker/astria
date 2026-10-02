import re
import json
import logging
from typing import List, Tuple
from collections import Counter

logger = logging.getLogger(__name__)

_WORD_RE = re.compile(r"[A-Za-zА-Яа-яӨөҮүЁё]{3,}")

_STOP = set("""
the and for with that this from are was were have has had not but you your our their
ийн ын ыг ийг аас ээс дээр дор үед талаар гэсэн бол байна мөн зэрэг гэх нэг хоёр
гурав дөрөв тав зургаа долоо найм ес арав байх болно байгаа бусад энэ тэр тус
""".split())


def _frequency_concepts(text: str, top_n: int = 15) -> List[Tuple[str, float]]:
    """Fallback: давтамж-based extraction"""
    t = (text or "").lower()
    words = [w for w in _WORD_RE.findall(t) if w not in _STOP and len(w) <= 40]
    if not words:
        return []
    counts = Counter(words)
    total = sum(counts.values())
    return [(w, c / total) for w, c in counts.most_common(top_n)]


def extract_concepts(text: str, top_n: int = 15, use_llm: bool = True) -> List[Tuple[str, float]]:
    """
    LLM-ээр entity extraction хийнэ.
    LLM амжилтгүй бол frequency-based fallback ашиглана.
    """
    if not use_llm or not text or len(text.strip()) < 50:
        return _frequency_concepts(text, top_n)

    try:
        return _llm_concepts(text, top_n)
    except Exception as e:
        logger.warning("llm_concept_failed | fallback to frequency | %s", e)
        return _frequency_concepts(text, top_n)


def _llm_concepts(text: str, top_n: int) -> List[Tuple[str, float]]:
    """
    ЧУХАЛ ЗАСВАР: өмнө нь зөвхөн эхний 1500 тэмдэгтийг уншдаг байсан.
    14,000 тэмдэгттэй бодлогын баримтын 10% нь л уншигдаж, үлдсэн хэсгийн
    ойлголтууд бүрэн алдагддаг байв. Concept-д суурилсан graph traversal
    нь эдгээр ойлголт дээр тулгуурладаг тул энэ нь чанарыг ноцтой бууруулна.

    Одоо баримтыг цонхоор гүйлгэж бүхэлд нь уншина.
    """
    windows = _split_windows(text, window=3500, max_windows=6)
    if len(windows) <= 1:
        return _llm_concepts_single(windows[0] if windows else text, top_n)

    merged: dict = {}
    for w in windows:
        try:
            for name, weight in _llm_concepts_single(w, top_n):
                # Олон цонхонд давтагдсан ойлголт илүү чухал
                merged[name] = max(merged.get(name, 0.0), weight) + (
                    0.1 if name in merged else 0.0
                )
        except Exception as e:
            logger.warning("llm_concept_window_failed | %s", e)
            continue

    if not merged:
        return _frequency_concepts(text, top_n)

    ranked = sorted(merged.items(), key=lambda kv: kv[1], reverse=True)
    return [(n, min(w, 1.0)) for n, w in ranked[:top_n * 2]]


def _split_windows(text: str, window: int = 3500, max_windows: int = 6) -> List[str]:
    """Баримтыг давхцалгүй цонхнуудад хуваана (мөрийн зааг дээр таслана)."""
    t = (text or "").strip()
    if len(t) <= window:
        return [t] if t else []

    windows: List[str] = []
    start = 0
    while start < len(t) and len(windows) < max_windows:
        end = min(start + window, len(t))
        if end < len(t):
            nl = t.rfind("\n", start + window // 2, end)
            if nl > start:
                end = nl
        windows.append(t[start:end])
        start = end
    return windows


def _llm_concepts_single(snippet: str, top_n: int) -> List[Tuple[str, float]]:
    import os
    from openai import OpenAI
    from backend.rag.embeddings import get_openai_client_kwargs, get_chat_model_name

    # Локал провайдер идэвхтэй бол base_url автоматаар локал сервер рүү заана
    client = OpenAI(**get_openai_client_kwargs())

    prompt = f"""Дараах байгууллагын дотоод баримт бичгийн текстээс гол ойлголт, нэр томьёо, тусгай нэрийг гарга.

Текст:
{snippet}

Дараах JSON форматаар хариул — өөр юу ч бичихгүй:
{{"concepts": ["ойлголт1", "ойлголт2", "ойлголт3"]}}

Зөвлөмж:
- Монгол болон англи нэр томьёо хоёуланг ор
- Богино боловч утга бүхий үг/хэллэг (жишээ: "L1 алдаа", "хариуцлагатай жижүүр", "Call center")
- Ерөнхий үг орхи (жишээ: "байна", "хийх")
- Хамгийн ихдээ {top_n} ойлголт"""

    resp = client.chat.completions.create(
        model=get_chat_model_name(),
        messages=[{"role": "user", "content": prompt}],
        temperature=0,
        max_tokens=300,
    )

    raw = resp.choices[0].message.content.strip()

    # JSON parse
    # Qwen зэрэг "reasoning" загварууд <think>...</think> блок гаргадаг —
    # түүнийг арилгахгүй бол JSON парс унана.
    raw = re.sub(r"<think>.*?</think>", "", raw, flags=re.DOTALL).strip()
    raw = re.sub(r"```json|```", "", raw).strip()
    data = json.loads(raw)
    concepts_list = data.get("concepts", [])

    if not concepts_list:
        return _frequency_concepts(raw, top_n)

    # Weight: эхний concept илүү чухал
    total = len(concepts_list)
    return [(str(c).lower().strip(), (total - i) / total)
            for i, c in enumerate(concepts_list) if c]