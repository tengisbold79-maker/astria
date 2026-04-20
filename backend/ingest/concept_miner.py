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
    import os
    from openai import OpenAI

    client = OpenAI(api_key=os.getenv("OPENAI_API_KEY"))

    # Текст хэт урт бол хэрчинэ
    snippet = text[:1500] if len(text) > 1500 else text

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
        model="gpt-4o-mini",
        messages=[{"role": "user", "content": prompt}],
        temperature=0,
        max_tokens=300,
    )

    raw = resp.choices[0].message.content.strip()

    # JSON parse
    raw = re.sub(r"```json|```", "", raw).strip()
    data = json.loads(raw)
    concepts_list = data.get("concepts", [])

    if not concepts_list:
        return _frequency_concepts(raw, top_n)

    # Weight: эхний concept илүү чухал
    total = len(concepts_list)
    return [(str(c).lower().strip(), (total - i) / total)
            for i, c in enumerate(concepts_list) if c]