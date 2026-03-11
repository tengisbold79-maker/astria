import re
from collections import Counter
from typing import List, Tuple

_WORD_RE = re.compile(r"[A-Za-zА-Яа-яӨөҮүЁё]{3,}")

# very small stopword list for MN/EN (extend later)
_STOP = set("""
the and for with that this from are was were have has had not but you your our their
ийн ын ыг ийг аас ээс ааас ээc дээр дор үед талаар гэсэн бол байна байнаа мөн зэрэг
""".split())

def extract_concepts(text: str, top_n: int = 15) -> List[Tuple[str, float]]:
    """
    Cheap concept extraction: token frequency with simple normalization.
    Returns list of (concept, weight).
    """
    t = (text or "").lower()
    words = [w for w in _WORD_RE.findall(t) if w not in _STOP and len(w) <= 40]
    if not words:
        return []
    counts = Counter(words)
    total = sum(counts.values())
    # weight = normalized frequency
    concepts = [(w, c / total) for w, c in counts.most_common(top_n)]
    return concepts
