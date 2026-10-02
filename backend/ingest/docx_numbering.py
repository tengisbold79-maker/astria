# backend/ingest/docx_numbering.py
"""
docx_numbering.py — Word-ийн АВТОМАТ дугаарлалтыг сэргээх

АСУУДАЛ:
Word дээр "1.1.", "1.2." гэсэн дугаартай ХАРАГДДАГ заалтуудын дугаар нь
текст БИШ. Word түүнийг numbering.xml дотор тохиргоо хэлбэрээр хадгалж,
дэлгэц дээр автоматаар зурдаг. python-docx-ийн paragraph.text эдгээрийг
ОГТ буцаадаггүй.

Үр дүнд нь loaders.load_docx() дараах текстийг буцаадаг:
    "Энэхүү бодлогын зорилго нь ..."
харин бодит баримт дээр ингэж харагддаг:
    "1.1. Энэхүү бодлогын зорилго нь ..."

Тиймээс document_parser.py заалт олж чаддаггүй байсан.

ШИЙДЭЛ:
Параграф бүрийн numPr (numId, ilvl)-ийг уншиж, тоолуур хөтөлж, дугаарыг
дахин барьж текстийн урд залгана. numPr нь хоёр газар байж болно:
  1. Параграф дээр шууд (гараар list болгосон)
  2. Хэв маягийн (style) тодорхойлолт дотор ("List Number" гэх мэт)
Хоёуланг нь шалгана.

ХЯЗГААРЛАЛТ (шударгаар):
numbering.xml доторх эхлэх дугаар (startAt), формат (decimal, upperRoman,
bullet) зэргийг бүрэн уншдаггүй — 1-ээс эхэлсэн энгийн тоон дугаарлалт
гэж үзнэ. Монголын журам, бодлогын баримтад энэ ихэвчлэн зөв.
Bullet (цэгэн) жагсаалтыг дугаарлахгүй, алгасана.
"""

import re
import logging
from typing import Optional, Tuple, Dict, List

from docx.oxml.ns import qn

logger = logging.getLogger(__name__)


# ── Монгол тооны нэрээр бичсэн бүлгийн гарчиг ────────────────────
# "НЭГ. НИЙТЛЭГ ҮНДЭСЛЭЛ" -> бүлэг 1
_ORDINALS = {
    "НЭГ": 1, "ХОЁР": 2, "ГУРАВ": 3, "ДӨРӨВ": 4, "ТАВ": 5,
    "ЗУРГАА": 6, "ДОЛОО": 7, "НАЙМ": 8, "ЕС": 9, "АРАВ": 10,
    "АРВАН НЭГ": 11, "АРВАН ХОЁР": 12, "АРВАН ГУРАВ": 13,
    "АРВАН ДӨРӨВ": 14, "АРВАН ТАВ": 15,
}

_SECTION_HEADING_RE = re.compile(
    r"^(?P<ord>АРВАН\s+[А-ЯӨҮЁ]+|[А-ЯӨҮЁ]+)[\.\:]\s+[А-ЯӨҮЁ]"
)


# Догол мөр энэ хэмжээнээс их гүнзгийрвэл дэд заалт гэж үзнэ (EMU).
# 0.15 см орчим — Word-ийн ердийн үүрлэлтийн алхмаас бага.
_INDENT_STEP = 54000

def _section_number(line: str) -> Optional[int]:
    """'ХОЁР. ҮҮРЭГ ХАРИУЦЛАГА' -> 2. Бусад тохиолдолд None."""
    m = _SECTION_HEADING_RE.match(line.strip())
    if not m:
        return None
    return _ORDINALS.get(" ".join(m.group("ord").split()))


def _numpr_from_paragraph(paragraph) -> Optional[Tuple[int, int]]:
    """Параграф дээр шууд тавигдсан numPr."""
    try:
        pPr = paragraph._p.pPr
        if pPr is None:
            return None
        numPr = pPr.numPr
        if numPr is None:
            return None
        num_id = numPr.numId.val if numPr.numId is not None else None
        ilvl = numPr.ilvl.val if numPr.ilvl is not None else 0
        if num_id is None:
            return None
        return int(num_id), int(ilvl or 0)
    except Exception:
        return None


def _numpr_from_style(paragraph) -> Optional[Tuple[int, int]]:
    """Хэв маягийн тодорхойлолт доторх numPr ('List Number' гэх мэт)."""
    try:
        style = paragraph.style
        if style is None or style.element.pPr is None:
            return None
        numPr = style.element.pPr.numPr
        if numPr is None:
            return None
        num_id = numPr.numId.val if numPr.numId is not None else None
        ilvl = numPr.ilvl.val if numPr.ilvl is not None else 0
        if num_id is None:
            return None
        return int(num_id), int(ilvl or 0)
    except Exception:
        return None


def _is_bullet_numbering(doc, num_id: int, ilvl: int) -> bool:
    """numbering.xml-ээс энэ дугаарлалт bullet эсэхийг шалгана."""
    try:
        numbering = doc.part.numbering_part.element
        # numId -> abstractNumId
        abstract_id = None
        for num in numbering.findall(
            "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}num"
        ):
            nid = num.get(
                "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}numId"
            )
            if nid is not None and int(nid) == num_id:
                abs_el = num.find(
                    "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}abstractNumId"
                )
                if abs_el is not None:
                    abstract_id = abs_el.get(
                        "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}val"
                    )
                break
        if abstract_id is None:
            return False

        for abs_num in numbering.findall(
            "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}abstractNum"
        ):
            aid = abs_num.get(
                "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}abstractNumId"
            )
            if aid is None or int(aid) != int(abstract_id):
                continue
            for lvl in abs_num.findall(
                "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}lvl"
            ):
                lvl_ilvl = lvl.get(
                    "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}ilvl"
                )
                if lvl_ilvl is None or int(lvl_ilvl) != ilvl:
                    continue
                fmt = lvl.find(
                    "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}numFmt"
                )
                if fmt is not None:
                    val = fmt.get(
                        "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}val"
                    )
                    return val == "bullet"
    except Exception:
        pass
    return False


def _level_from_style_name(paragraph) -> int:
    """'List Number 2' -> түвшин 1, 'List Number 3' -> түвшин 2.

    Word-д үүрлэсэн жагсаалтыг хоёр аргаар хийж болдог:
      (а) нэг numId дотор ilvl=0,1,2  — жинхэнэ олон түвшний жагсаалт
      (б) 'List Number 2' гэх тусдаа хэв маяг — ilvl нь 0 хэвээр үлддэг
    (б) тохиолдолд ilvl-ээс түвшин мэдэгдэхгүй тул хэв маягийн нэрнээс уншина.
    """
    try:
        name = (paragraph.style.name or "").strip()
    except Exception:
        return 0
    m = re.search(r"(\d+)\s*$", name)
    if m and ("List" in name or "Жагсаалт" in name):
        return max(int(m.group(1)) - 1, 0)
    return 0


def _get_indent(paragraph) -> Optional[int]:
    """Догол мөрийн зүүн зайг EMU нэгжээр буцаана.

    Параграф дээр шууд тавигдаагүй бол хэв маягаас хайна.
    """
    try:
        pf = paragraph.paragraph_format
        if pf is not None and pf.left_indent is not None:
            return int(pf.left_indent)
    except Exception:
        pass
    try:
        st = paragraph.style
        while st is not None:
            pf = st.paragraph_format
            if pf is not None and pf.left_indent is not None:
                return int(pf.left_indent)
            st = st.base_style
    except Exception:
        pass
    return None


# Word-ийн numbering.xml дахь догол мөр TWIP нэгжтэй, параграф дээрх нь
# EMU нэгжтэй. 1 twip = 635 EMU. Хольж харьцуулбал бүх зүйл эвдэрнэ.
_TWIP_TO_EMU = 635


def _numbering_indent(doc, num_id: int, ilvl: int) -> Optional[int]:
    """Жагсаалтын тодорхойлолтоос догол мөрийг уншина (EMU болгож буцаана).

    ЯАГААД ЗААВАЛ ХЭРЭГТЭЙ ВЭ:
    Word жагсаалтын догол мөрийг ихэвчлэн параграф дээр биш, numbering.xml
    дотор хадгалдаг. Тэр үед paragraph_format.left_indent нь None байна.
    Дэд заалтыг таних цорын ганц дохио тэнд байгаа тул уншихгүй бол
    "4.2.1, 4.2.2" гэж гарах ёстой заалтууд "4.3, 4.4" болж хавтгайрна.
    """
    cache = getattr(doc, "_astria_num_indent_cache", None)
    if cache is None:
        cache = {}
        setattr(doc, "_astria_num_indent_cache", cache)
    key = (num_id, ilvl)
    if key in cache:
        return cache[key]

    result = None
    try:
        numbering = doc.part.numbering_part.element
        aid = None
        for n in numbering.findall(qn("w:num")):
            if int(n.get(qn("w:numId"))) == num_id:
                a = n.find(qn("w:abstractNumId"))
                if a is not None:
                    aid = int(a.get(qn("w:val")))
                break
        if aid is not None:
            for a in numbering.findall(qn("w:abstractNum")):
                if int(a.get(qn("w:abstractNumId"))) != aid:
                    continue
                for l in a.findall(qn("w:lvl")):
                    if int(l.get(qn("w:ilvl"))) != ilvl:
                        continue
                    pPr = l.find(qn("w:pPr"))
                    if pPr is not None:
                        ind = pPr.find(qn("w:ind"))
                        if ind is not None:
                            left = ind.get(qn("w:left"))
                            if left is not None:
                                result = int(left) * _TWIP_TO_EMU
                    break
                break
    except Exception:
        result = None

    cache[key] = result
    return result


def _indent_levels(doc) -> dict:
    """Догол мөрийн ялгаатай зайг ЭРЭМБЭЛЖ түвшин болгоно.

    ЯАГААД ХЭРЭГТЭЙ ВЭ:
    Word дэд заалтыг ЗАРИМДАА тусдаа жагсаалт (өөр numId) болгож
    үүсгэдэг. Тэр үед доторх ilvl нь 0-оос эхэлдэг тул зөвхөн ilvl
    хараад "энэ бол дээд түвшний заалт" гэж андуурна:
        Word дээр:  4.2, 4.2.1, 4.2.2
        Бид гаргав:  4.2, 4.3,  4.4     <- хавтгайрсан

    Догол мөрийн зай энэ мэдээллийг хадгалдаг: дэд заалт үргэлж илүү
    гүн байна. Тиймээс зайг эрэмбэлж түвшин болгоно.

    Буцаах: {зай(EMU): түвшин(0,1,2...)}
    """
    indents = set()
    for p in doc.paragraphs:
        if not (p.text or "").strip():
            continue
        if (_numpr_from_paragraph(p) or _numpr_from_style(p)) is None:
            continue
        ind = _get_indent(p)
        if ind is not None and ind >= 0:
            indents.add(ind)

    if len(indents) < 2:
        return {}

    # Ойролцоо зайг нэг түвшинд тооцно (0.15 см ~ 54000 EMU)
    ordered = sorted(indents)
    groups = [ordered[0]]
    for v in ordered[1:]:
        if v - groups[-1] > 54000:
            groups.append(v)

    mapping = {}
    for v in ordered:
        lvl = 0
        for i, g in enumerate(groups):
            if v >= g - 27000:
                lvl = i
        mapping[v] = lvl
    return mapping


def _min_levels_per_list(doc) -> dict:
    """Жагсаалт бүрийн ХАМГИЙН БАГА түвшинг олно.

    ЯАГААД: Word дотор зарим жагсаалт ilvl=0-оос биш ilvl=1-ээс эхэлдэг.
    Тэр үед ilvl-ийг шууд авбал НЭМЭЛТ үе үүснэ:
        Word дээр:  2.1, 2.2, 2.2.1
        Бид гаргав:  2.1.1, 2.1.2, 2.1.2.1   <- нэг илүү үе

    Тиймээс жагсаалт бүрийн хамгийн бага түвшинг олж, түүнийг 0 болгож
    хэвийлнэ. Ингэснээр Word дээр харагддагтай ижил дугаар гарна.
    """
    mins = {}
    for p in doc.paragraphs:
        txt = (p.text or "").strip()
        if not txt:
            continue
        # БҮЛГИЙН ГАРЧГИЙГ ТООЦОХГҮЙ.
        # Зарим баримтад "ДӨРӨВ. БАРИМТ БИЧГИЙН ХЯНАЛТ" гэсэн бүлгийн
        # гарчиг өөрөө жагсаалтын ilvl=0 түвшинд байдаг. Бид бүлгийн
        # дугаарыг ӨӨРСДӨӨ угтвар болгон нэмдэг тул түүнийг тооцвол
        # нэг түвшин ДАВХАРДАНА:
        #     Word дээр:  3.1, 3.1.1
        #     Бид гаргав:  3.1.1, 3.1.1.1
        if _section_number(txt) is not None:
            continue
        numpr = _numpr_from_paragraph(p) or _numpr_from_style(p)
        if numpr is None:
            continue
        num_id, ilvl = numpr
        if ilvl == 0:
            style_lvl = _level_from_style_name(p)
            if style_lvl > 0:
                ilvl = style_lvl
        cur = mins.get(num_id)
        mins[num_id] = ilvl if cur is None else min(cur, ilvl)
    return mins


def load_docx_with_numbering(path: str) -> str:
    """
    DOCX-ийг уншиж, автомат дугаарлалтыг сэргээж текстэд залгана.

    loaders.load_docx()-ийн ОРЛУУЛАГЧ. Ижил төрлийн str буцаана.
    """
    import docx

    doc = docx.Document(path)

    # Жагсаалт бүрийн хамгийн бага түвшин — нэмэлт үе үүсгэхээс сэргийлнэ
    min_levels = _min_levels_per_list(doc)
    # Догол мөрийн харьцангуй харьцуулалтад хэрэглэх төлөв
    prev_ind_num = None
    prev_ind_par = None
    prev_ilvl = 0
    prev_level = None
    prev_num_id = None
    num_offset: Dict[int, int] = {}

    # (numId, ilvl) -> одоогийн тоолуур
    counters: Dict[Tuple[int, int], int] = {}
    bullet_cache: Dict[Tuple[int, int], bool] = {}
    lines: List[str] = []

    # Бүлгийн дугаар: "НЭГ." -> 1, "ХОЁР." -> 2 ...
    current_section = 0
    item_in_section = 0

    for paragraph in doc.paragraphs:
        text = (paragraph.text or "").strip()
        if not text:
            continue

        # Бүлгийн гарчиг илэрвэл тоолуурыг шинэчилнэ
        sec = _section_number(text)
        if sec is not None:
            current_section = sec
            item_in_section = 0
            # Шинэ бүлэг эхлэхэд дотоод тоолуурыг тэглэнэ —
            # ингэснээр 2.1, 2.2 гэж шинээр эхэлнэ
            counters.clear()
            prev_ind_num = None
            prev_ind_par = None
            prev_ilvl = 0
            prev_level = None
            prev_num_id = None
            num_offset.clear()
            lines.append(text)
            continue

        numpr = _numpr_from_paragraph(paragraph) or _numpr_from_style(paragraph)

        if numpr is None:
            lines.append(text)
            continue

        # Бүх дугаарлалтыг НЭГ мод дотор тоолно. Word нэг баримт дотор
        # олон numId үүсгэдэг (хэсэг бүрт шинэ), гэвч бидний хувьд
        # "энэ бүлгийн доторх дараалал" л чухал.

        real_num_id, ilvl = numpr
        raw_ilvl = ilvl   # numbering.xml-ээс догол мөр хайхад ЭХНИЙ ilvl хэрэгтэй

        # ilvl=0 боловч хэв маягийн нэр үүрлэлт заасан бол түүнийг ашиглана
        # ("List Number 2" -> түвшин 1)
        if ilvl == 0:
            style_lvl = _level_from_style_name(paragraph)
            if style_lvl > 0:
                ilvl = style_lvl

        # ХЭВИЙЛЭЛТ: жагсаалт ilvl=1-ээс эхэлсэн бол 0 руу шилжүүлнэ.
        # Үүнгүйгээр Word дээрх "2.1" нь "2.1.1" болж, эх баримттай
        # таарахгүй дугаар үүсдэг.
        base = min_levels.get(real_num_id, 0)
        ilvl = max(ilvl - base, 0)

        # ── ДОГОЛ МӨРӨӨР ҮҮРЛЭЛТ ИЛРҮҮЛЭХ (ХАРЬЦАНГУЙ) ──────────
        # Word дэд заалтыг ЗАРИМДАА тусдаа жагсаалт (өөр numId) болгодог.
        # Тэр үед ilvl 0-оос дахин эхэлдэг тул зөвхөн ilvl хараад
        # "дээд түвшний заалт" гэж андуурна:
        #     Word дээр:  4.2, 4.2.1, 4.2.2
        #     Бид гаргав:  4.2, 4.3,   4.4      <- хавтгайрсан
        #
        # АБСОЛЮТ түвшин ашиглаж болохгүй — тэр нь ilvl хэвийлэлтийг
        # буцааж дарж, "1.1" гэж гарах ёстой заалтыг "1.1.1" болгодог.
        # Тиймээс ЗӨВХӨН өмнөх заалттай ХАРЬЦУУЛЖ, догол мөр гүнзгийрсэн
        # атал ilvl нэмэгдээгүй бол л нэг түвшин гүнзгийрүүлнэ.
        # ── ТУСДАА ЖАГСААЛТААР ҮҮСГЭСЭН ДЭД ЗААЛТ ───────────────
        # Word дэд заалтыг заримдаа ШИНЭ жагсаалт (өөр numId) болгодог.
        # Тэр үед ilvl 0-оос эхэлдэг тул хавтгайрна:
        #     Word дээр:  4.2, 4.2.1, 4.2.2
        #     Бид гаргав:  4.2, 4.3,   4.4
        # Дохио нь: numId СОЛИГДСОН + догол мөр ГҮНЗГИЙРСЭН.
        # numId өөрчлөгдөөгүй бол хөндөхгүй — эс бөгөөс ердийн жагсаалт
        # хэт гүн орно.
        # numbering.xml-ийн догол мөрийг ТЭРГҮҮНД авна. Учир нь Word
        # жагсаалтыг ЯГ түүгээр зурдаг. Параграфын хэв маяг ("List
        # Paragraph") нь эцэг, хүүхэд хоёуланд ИЖИЛ утга буцаадаг тул
        # түүнийг эхэлж авбал гүний ялгаа алдагдаж, дэд заалт танигдахгүй.
        # Догол мөрийг ХОЁР эх сурвалжаас уншина:
        #   num.xml — Word жагсаалтыг үүгээр зурдаг (гол эх сурвалж)
        #   параграф/хэв маяг — заримдаа зөвхөн энд байдаг
        # Харьцуулахдаа ИЖИЛ ТӨРЛИЙНХТЭЙ нь тулгана. Хольж харьцуулбал
        # нэг баримтад num.xml, нөгөөд параграфын утга гарч, худал
        # "гүнзгийрсэн/гүехэн" дүгнэлт үүснэ.
        ind_num = _numbering_indent(doc, real_num_id, raw_ilvl)
        ind_par = _get_indent(paragraph)

        deeper = False
        if (ind_num is not None and prev_ind_num is not None
                and ind_num > prev_ind_num + _INDENT_STEP):
            deeper = True
        if (ind_par is not None and prev_ind_par is not None
                and ind_par > prev_ind_par + _INDENT_STEP):
            deeper = True

        if (real_num_id != prev_num_id and deeper
                and prev_level is not None):
            num_offset[real_num_id] = prev_level + 1 - ilvl

        ilvl = max(ilvl + num_offset.get(real_num_id, 0), 0)

        if ind_num is not None:
            prev_ind_num = ind_num
        if ind_par is not None:
            prev_ind_par = ind_par
        prev_num_id = real_num_id
        prev_ilvl = ilvl
        prev_level = ilvl

        # Бүх жагсаалтыг НЭГ мод дотор тоолно (доорх тайлбарыг үз)
        num_id = 0

        # Bullet жагсаалт бол дугаарлахгүй
        cache_key = (real_num_id, ilvl)
        if cache_key not in bullet_cache:
            bullet_cache[cache_key] = _is_bullet_numbering(doc, real_num_id, ilvl)
        if bullet_cache[cache_key]:
            lines.append(text)
            continue

        #
        counters[(num_id, ilvl)] = counters.get((num_id, ilvl), 0) + 1
        for (n, l) in list(counters.keys()):
            if n == num_id and l > ilvl:
                del counters[(n, l)]

        level_parts = [str(counters.get((num_id, lv), 1)) for lv in range(ilvl + 1)]

    
        if current_section > 0:
            number = f"{current_section}." + ".".join(level_parts)
        else:
            # Бүлгийн гарчиг олдоогүй бол 1-р бүлэг гэж үзнэ
            number = "1." + ".".join(level_parts)

        item_in_section += 1
        lines.append(f"{number}. {text}")

    return "\n".join(lines)