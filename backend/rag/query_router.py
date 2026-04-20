import re
from dataclasses import dataclass


@dataclass
class RouteDecision:
    route: str
    needs_retrieval: bool
    needs_rerank: bool


_SECTION_RE = re.compile(r"\b\d+(?:\.\d+){1,3}\b")

_TECHNICAL_KEYWORDS = [
    "камер", "hikvision", "pos", "sms", "monitoring", "токен", "lms",
    "internet explorer", "ie mode", "edge", "browser", "ip хаяг",
    "playback", "бичлэг", "устгал", "excel", "import", "баркод",
    "veritech", "helpdesk", "jira", "outlook", "call center",
    "backup", "restore", "сервер", "архитектур", "тест", "орчин",
    "хавсралт", "л1", "l1", "жижүүр", "хуваарь", "эрх", "матриц",
    "тохиргоо", "өөрчлөлт", "р1", "р2", "р3", "р4", "р5", "р6",
    "хүлээлцэх", "акт", "суваг", "алдаа", "доголдол", "ангилал",
    "түвшин", "шийдвэрлэх", "яаралтай", "хурдан", "эрэмбэ",
    "мэдэгдэх", "жижүүрт", "залгах", "шалгах", "дуудлагын төв",
    "тикет", "мэйл", "ажлын бус", "хүлээж авах", "бичиг баримт",
    "нэвтрүүлэх", "хүлээлгэн", "шөнө", "систем доголд", "имэйл",
    "хэлэх вэ", "мэдэгдэж болох", "залгаж болох", "хүсэлт гаргах",
    "хүлээлцдэг", "хүсэлтгүй", "it хэлтэс", "мт хэлтэс",
]


def _normalize(text: str) -> str:
    q = (text or "").strip().lower()
    q = q.replace("ё", "е")
    return " ".join(q.split())


def _contains_any(q: str, terms: list) -> bool:
    return any(term in q for term in terms)


# ШИНЭ: Энгийн хэрэглэгчийн асуулт → зөв document hint
# Техникийн нэр томьёогүй, байгалийн хэлний асуултуудыг хамрана
_DOC_HINTS = [
    # Жижүүр — шөнө, систем доголдол, залгах гэх мэт
    (["жижүүр", "жижүүрт", "жижүүрийн",
      "шөнө", "шөнийн", "шөнө дунд",
      "ажлын бус цаг", "хэнд хэлэх", "хэнд мэдэгдэх",
      "залгаж болох", "утсаар холбогдох",
      "pos-ын борлуулалт", "борлуулалт хийгдэхгүй"],
     "жижүүр"),

    # Алдаа доголдол журам — суваг, имэйл, яаж мэдэгдэх
    (["имэйлээр мэдэгдэж", "алдааг илгээхэд", "юуг дэлгэрэнгүй",
      "алдааг ямар суваг", "ямар сувгуудаар", "мэдэгдэж болох уу",
      "системийн алдаа биш", "холбоогүй гэвэл",
      "алдааны түвшин", "маш ноцтой", "4 түвшин",
      "шийдвэрлэх хугацаа", "алдааг хэдэн түвшин"],
     "алдаа_доголдол"),

    # Сервер хүлээж авах — IT хэлтэс, backup, шинэ систем
    (["it хэлтэс оролцохгүй", "мт хэлтэс оролцохгүй",
      "backup заавар", "backup өгөх",
      "шинэ систем авахад", "шинэ систем нэвтрүүлэхэд",
      "нэвтрүүлэхээс өмнө", "хавсралт 2",
      "бичиг баримт өгөх", "хүлээлгэн өгөх ёстой",
      "it хэлтэс оролцох"],
     "сервер_хүлээж_авах"),

    # Өөрчлөлт — хүсэлт гаргах, хүлээлцэх, р1-р6
    (["өөрчлөлт хийлгэхийг хүсвэл", "хүсэлт гаргах вэ",
      "хүлээлцдэг вэ", "хүлээлцэж", "юуг тэмдэглэх",
      "хүсэлтгүйгээр", "шууд өөрчлөлт хийж",
      "р1", "р2", "р3", "р4", "р5", "р6",
      "өөрчлөлтийн хүсэлт", "яаралтай засвар",
      "өөрчлөлт хийсний дараа"],
     "өөрчлөлт"),

    # SMS
    (["барааны баркод", "устгал бүртгэх",
      "excel-ээр устгал", "устгалын шалтгаан"],
     "sms"),

    # POS Monitoring
    (["lms токен", "pos monitoring", "сүлжээгүй pos", "pos гацсан"],
     "pos_monitoring"),

    # МАБ бодлогын hint-ууд
    (["антивирус", "вирус шалгалт", "хортой программ", "malware",
      "scan давтамж", "шалгалт хэр", "ngav", "edr", "долоо хоногт"],
     "хортой_программ"),

    (["хандах эрх цуцлах", "эрх цуцлах", "хандах эрхийг хэзээ",
      "60 хоног ашиглаагүй", "ажилтан гарсан", "эрх цуцла",
      "хэлтэст шилжлээ", "шилжсэн", "өөр хэлтэст", "албан тушаал өөрчлөг",
      "системд нэвтрэхгүй", "нэвтрэх боломжгүй", "чөлөөтэй байгаад",
      "гэрээт ажилтанд эрх", "гуравдагч этгээдэд эрх"],
     "хандалтын_эрх"),

    (["нууц үг солих", "нууц үгийн шаардлага", "нууц үгийг хэр",
      "нууц үг хэдэн", "системийн нууц үг", "нууц үгийн урт"],
     "нууц_үг"),

    (["зочин нэвтрэх", "үнэмлэх олгох", "байгууллагад нэвтрэх",
      "хамгаалагдсан бүс", "карт уншигч", "оффист нэвтрэх"],
     "биет_аюулгүй_байдал"),

    (["лог хадгалах", "лог файл хэдэн", "лог бүртгэл хэр",
      "log хадгалах", "лог хугацаа"],
     "лог_бүртгэл"),

    (["usb", "флаш диск", "зөөврийн хэрэгсэл ашиглах",
      "usb порт нээх", "флаш хэрэглэх"],
     "зөөврийн_хэрэгсэл"),

    (["нөөцлөлт", "backup", "нөөц хуулбар", "нөөцлөх"],
     "нөөцлөлт"),

    (["сүлжээний аюулгүй", "галт хана", "vlan", "dmz", "firewall"],
     "сүлжээний_аюулгүй"),
]


def get_doc_hint(query: str) -> str:
    q = _normalize(query)
    for keywords, hint in _DOC_HINTS:
        if _contains_any(q, keywords):
            return hint
    return None


def route_query(query: str) -> RouteDecision:
    q = _normalize(query)

    if _SECTION_RE.search(q):
        return RouteDecision(route="section_lookup", needs_retrieval=True, needs_rerank=False)

    if _contains_any(q, _TECHNICAL_KEYWORDS):
        return RouteDecision("doc_search", True, False)

    # Энгийн асуулт ч гэсэн doc_hint олдвол retrieval хийнэ
    if get_doc_hint(query):
        return RouteDecision("doc_search", True, False)

    smalltalk_phrases = ["сайн уу", "hello", "hi", "thanks", "thank you", "баярлалаа", "юу байна"]
    if len(q.split()) <= 4 and _contains_any(q, smalltalk_phrases):
        return RouteDecision("smalltalk", False, False)

    rule_words = ["журам", "журмууд", "дүрэм", "policy", "guideline", "procedure"]
    list_verbs = ["ямар", "жагсаа", "жагсаалт", "харуул", "байгаа", "бүртгэлтэй", "list", "show"]
    count_verbs = ["хэдэн", "нийт", "тоо", "хэчнээн", "count"]
    complex_terms = ["харьцуул", "compare", "дүгнэ", "тайлбарла", "analyze", "нэгтгэ"]

    has_rule  = _contains_any(q, rule_words)
    has_list  = _contains_any(q, list_verbs)
    has_count = _contains_any(q, count_verbs)

    explicit_count = ["хэдэн журам", "нийт хэдэн журам", "хэчнээн журам", "журмын тоо"]
    explicit_list  = ["ямар журам", "журмын жагсаалт", "бүх журмаа харуул"]

    if _contains_any(q, explicit_count): return RouteDecision("count_rules", False, False)
    if _contains_any(q, explicit_list):  return RouteDecision("list_rules",  False, False)
    if has_rule and has_count:           return RouteDecision("count_rules", False, False)
    if has_rule and has_list:            return RouteDecision("list_rules",  False, False)
    if _contains_any(q, complex_terms):  return RouteDecision("doc_search",  True,  True)

    return RouteDecision("doc_search", True, False)