import re
import sys
import time
import argparse

DEMO = [
    {
        "q": "Хэрэглэгчийн түвшний нууц үг хамгийн багадаа хэдэн тэмдэгтийн урттай байх ёстой вэ?",
        "must": ["8"],
        "clause": ["4.1.1"],
        "doc": "Нууц үг",
        "note": "Энгийн эхлэл. Заалтын дугаартай хариулт.",
    },
    {
        "q": "Системийн түвшний нууц үгийг хэдэн хоног тутамд солих вэ?",
        "must": ["60"],
        "clause": ["3.2"],
        "doc": "Нууц үг",
        "note": "Хэрэглэгч vs админ ялгааг таньдаг.",
    },
    {
        "q": "Компьютерыг хэдэн минут ашиглаагүй тохиолдолд дэлгэц автоматаар түгжигдэх вэ?",
        "must": ["5"],
        "clause": ["2.2.4"],
        "doc": "Цэвэр ширээ",
        "note": "Өөр баримт руу шилжинэ.",
    },
    {
        "q": "Хандах эрхийн хүсэлтийг хэдэн цагт багтаан шийдвэрлэх вэ?",
        "must": ["72"],
        "clause": ["3.5.4"],
        "doc": "Хандалтын хяналт",
        "note": "Гурав дахь баримт.",
    },
    {
        "q": "Компьютер хортой программаар халдварлагдсан тохиолдолд ямар арга хэмжээ авах вэ?",
        "must": ["тусгаарла", "мэдэгд"],
        "clause": [],
        "doc": "Хортой программ",
        "note": "Олон алхамт хариулт.",
    },
    {
        "q": "Олон нийтийн Wi-Fi ашиглахад ямар шаардлага тавьдаг вэ?",
        "must": ["VPN"],
        "clause": [],
        "doc": "Төгсгөлийн төхөөрөмж",
        "note": "Латин нэр томьёо, олон баримт.",
    },
    {
        "q": "Эдгээр бодлого, журмуудыг хэн боловсруулж, хэн баталсан бэ?",
        "must": ["Чулуунчимэг", "Хан Юн Хи"],
        "clause": [],
        "doc": "",
        "note": "Бүх баримтын метадата нэгтгэнэ. Ctrl+F хийж чадахгүй.",
    },
    {
        "q": "L1-POL-04-ыг ямар баримт бичгүүд эшилсэн бэ?",
        "must": ["L1-POL-04"],
        "clause": [],
        "doc": "",
        "note": "Хөндлөн холбоос. Эшлээгүй баримтыг ч заана.",
    },
    {
        "q": "Ажилтны ээлжийн амралт хэдэн өдөр вэ?",
        "must": ["олдсонгүй"],
        "clause": [],
        "doc": "",
        "note": "МЭДЭХГҮЙ гэж хэлдэг. Итгэл төрүүлэх гол мөч.",
        "expect_none": True,
    },
]


def check(ans, item):
    if not ans:
        return False, "хоосон хариулт"
    low = ans.lower()

    if item.get("expect_none"):
        if "олдсонгүй" in low or "мэдэхгүй" in low:
            return True, ""
        return False, "байхгүй мэдээлэлд хариулт зохиосон"

    if "олдсонгүй" in low:
        return False, "хариулт олдоогүй"

    missing = [m for m in item["must"] if m.lower() not in low]
    if missing:
        return False, f"дутуу: {missing}"

    for c in item["clause"]:
        if not re.search(r"(?<![\d.])" + re.escape(c) + r"(?![\d])", ans):
            return False, f"заалт {c} эх сурвалжид алга"

    if item["doc"] and item["doc"].lower() not in low:
        return False, f"баримт '{item['doc']}' эх сурвалжид алга"

    return True, ""


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--show", action="store_true")
    args = ap.parse_args()

    import logging
    import warnings
    logging.getLogger("neo4j").setLevel(logging.ERROR)
    logging.getLogger("neo4j.notifications").setLevel(logging.ERROR)
    warnings.filterwarnings("ignore")

    from backend.rag.rag_engine import AstriaRAGEngine

    engine = AstriaRAGEngine()

    probe = engine._cypher("MATCH (f:DocField) RETURN count(f) AS n")
    n_fields = probe[0]["n"] if probe else 0
    probe2 = engine._cypher("MATCH ()-[r:REFERENCES_DOC]->() RETURN count(r) AS n")
    n_refs = probe2[0]["n"] if probe2 else 0
    print(f"Граф: DocField={n_fields} REFERENCES_DOC={n_refs}")
    if n_fields == 0 or n_refs == 0:
        print("АНХААР: метадата графт алга. batch_ingest ажиллуулна уу.")
    print()

    ok_n = 0
    slow = []
    print("=" * 72)
    for i, item in enumerate(DEMO, 1):
        t0 = time.time()
        try:
            ans = engine.answer(item["q"])
        except Exception as e:
            ans = ""
            err = str(e)
        ms = int((time.time() - t0) * 1000)
        good, why = check(ans, item)
        ok_n += good
        if ms > 8000:
            slow.append((i, ms))

        mark = "OK  " if good else "FAIL"
        print(f"[{mark}] {i}. {item['q'][:58]}  ({ms} ms)")
        if not good:
            print(f"       {why}")
            print(f"       -> {(ans or '')[:180]}")
        elif args.show:
            print(f"       {(ans or '')[:180]}")

    print("=" * 72)
    print(f"ДҮН: {ok_n}/{len(DEMO)}")
    if slow:
        print(f"УДААН: {slow}")
    if ok_n == len(DEMO):
        print("Демо үзүүлэхэд бэлэн.")
    else:
        print("Унасан асуултыг демо-гоос хас, эсвэл засаад дахин ажиллуул.")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())