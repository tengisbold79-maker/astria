"""
demo_business_graph.py — Байгууллагын БИЗНЕС ГРАФ үүсгэх (демо)

ЯАГААД ТУСДАА ВЭ:
Одоогийн граф зөвхөн БАРИМТ БИЧГЭЭС үүссэн: Doc -> Section -> Clause -> Concept.
Тэнд Хүн, Гэрээ, Төлбөр, Төсөл гэсэн зангилаа БАЙХГҮЙ. Тиймээс
"хамгийн эрсдэлтэй ханган нийлүүлэгч хэн бэ?" гэсэн асуултад хариулах
боломжгүй — өгөгдөл нь байхгүй, код нь биш.

Энэ скрипт тэр төрлийн граф үүсгэж, traversal-ийн ҮНЭ ЦЭНИЙГ харуулна.

    (Supplier)-[:HAS_CONTRACT]->(Contract)-[:FOR_PROJECT]->(Project)
    (Contract)-[:HAS_PAYMENT]->(Payment)
    (Contract)-[:APPROVED_BY]->(Person)
    (Contract)-[:HAS_ISSUE]->(Issue)
    (Project)-[:OWNED_BY]->(Person)

АНХААР: энэ бол ЗОХИОМОЛ өгөгдөл. Демо дээр үзүүлэхдээ "жишээ өгөгдөл"
гэдгийг ЗААВАЛ хэлнэ үү. Бодит компанийн нэр ашиглаагүй.

АЖИЛЛУУЛАХ:
    python -m backend.demo.demo_business_graph --build     # граф үүсгэнэ
    python -m backend.demo.demo_business_graph --ask       # демо асуултууд
    python -m backend.demo.demo_business_graph --clear     # устгана
"""

import os
import random
import argparse
from datetime import date, timedelta

random.seed(42)   # давтагдах үр дүн — демо бүрд ижил байхын тулд

SUPPLIERS = [
    ("Ундрам Трейд ХХК",      "Барилга угсралт"),
    ("Тэнгэрлэг Систем ХХК",  "МТ тоног төхөөрөмж"),
    ("Ханбогд Сервис ХХК",    "Тээвэр, логистик"),
    ("Numur Solutions ХХК",   "Программ хангамж"),
    ("Алтан Говь ХХК",        "Түлш шатахуун"),
    ("Цэнгэл Хүнс ХХК",       "Хоол хүнс"),
    ("Од Инженеринг ХХК",     "Засвар үйлчилгээ"),
    ("Дэлгэрэх Оффис ХХК",    "Бичиг хэргийн хангамж"),
]

PEOPLE = [
    ("Б. Батбаяр",   "Гүйцэтгэх захирал"),
    ("Д. Сарангэрэл","Санхүүгийн захирал"),
    ("Ц. Мөнхбат",   "МТ хэлтсийн дарга"),
    ("Н. Оюунчимэг", "Худалдан авалтын менежер"),
    ("Г. Энхтуяа",   "Хүний нөөцийн дарга"),
]

PROJECTS = [
    ("Төв оффисын шинэчлэл",      450_000_000),
    ("ERP систем нэвтрүүлэлт",    380_000_000),
    ("Салбар нэгжийн өргөтгөл",   620_000_000),
    ("Дата төвийн шинэчлэл",      290_000_000),
]

ISSUE_TYPES = [
    "Хүргэлт хугацаа хожимдсон",
    "Чанарын шаардлага хангаагүй",
    "Нэмэлт төлбөр нэхэмжилсэн",
    "Гэрээний нөхцөл зөрчсөн",
    "Баримт бүрдэл дутуу",
]


def _get_driver():
    from neo4j import GraphDatabase
    from backend.core.config import NEO4J_URI, NEO4J_USER, NEO4J_PASSWORD
    return GraphDatabase.driver(NEO4J_URI, auth=(NEO4J_USER, NEO4J_PASSWORD))


def generate():
    """Граф өгөгдлийг санамсаргүй ч ЗҮЙ ТОГТОЛТОЙ үүсгэнэ.

    Санаатайгаар нэг ханган нийлүүлэгчийг тод эрсдэлтэй болгоно —
    демо дээр систем түүнийг олж харуулах ёстой.
    """
    today = date(2026, 8, 18)
    contracts, payments, issues = [], [], []
    cid = 0

    for s_i, (supplier, sector) in enumerate(SUPPLIERS):
        # "Ундрам Трейд" — санаатай эрсдэлтэй: олон гэрээ, олон зөрчил,
        # бүгд ойрхон дуусна
        risky = (s_i == 0)
        n_contracts = 4 if risky else random.randint(1, 2)

        for _ in range(n_contracts):
            cid += 1
            project, _budget = random.choice(PROJECTS)
            approver = random.choice(PEOPLE)[0]
            amount = random.randint(40, 260) * 1_000_000
            start = today - timedelta(days=random.randint(120, 500))
            end = today + timedelta(days=random.randint(20, 60) if risky
                                    else random.randint(90, 500))

            contracts.append({
                "id": f"CT-2026-{cid:03d}",
                "supplier": supplier,
                "sector": sector,
                "project": project,
                "approver": approver,
                "amount": amount,
                "start": start.isoformat(),
                "end": end.isoformat(),
            })

            # Төлбөрүүд
            paid = 0
            for k in range(random.randint(2, 4)):
                p = int(amount * random.uniform(0.15, 0.3))
                paid += p
                payments.append({
                    "id": f"PM-{cid:03d}-{k+1}",
                    "contract": f"CT-2026-{cid:03d}",
                    "amount": p,
                    "date": (start + timedelta(days=30 * (k + 1))).isoformat(),
                })

            # Зөрчил
            n_issues = random.randint(1, 3) if risky else random.randint(0, 1)
            for k in range(n_issues):
                issues.append({
                    "id": f"IS-{cid:03d}-{k+1}",
                    "contract": f"CT-2026-{cid:03d}",
                    "type": random.choice(ISSUE_TYPES),
                    "date": (start + timedelta(days=random.randint(40, 200))).isoformat(),
                })

    return contracts, payments, issues


CYPHER_BUILD = """
UNWIND $contracts AS c
MERGE (s:Supplier {name: c.supplier})
  SET s.sector = c.sector
MERGE (pr:Project {name: c.project})
MERGE (per:Person {name: c.approver})
MERGE (ct:Contract {id: c.id})
  SET ct.amount = c.amount,
      ct.start_date = c.start,
      ct.end_date = c.end
MERGE (s)-[:HAS_CONTRACT]->(ct)
MERGE (ct)-[:FOR_PROJECT]->(pr)
MERGE (ct)-[:APPROVED_BY]->(per)
"""

CYPHER_PAYMENTS = """
UNWIND $payments AS p
MATCH (ct:Contract {id: p.contract})
MERGE (pm:Payment {id: p.id})
  SET pm.amount = p.amount, pm.date = p.date
MERGE (ct)-[:HAS_PAYMENT]->(pm)
"""

CYPHER_ISSUES = """
UNWIND $issues AS i
MATCH (ct:Contract {id: i.contract})
MERGE (is:Issue {id: i.id})
  SET is.type = i.type, is.date = i.date
MERGE (ct)-[:HAS_ISSUE]->(is)
"""


# ── Демо асуултууд: traversal-ийн үнэ цэнийг харуулна ────────────
DEMO_QUERIES = [
    (
        "Хамгийн эрсдэлтэй ханган нийлүүлэгч хэн бэ?",
        """
        MATCH (s:Supplier)-[:HAS_CONTRACT]->(ct:Contract)
        OPTIONAL MATCH (ct)-[:HAS_ISSUE]->(i:Issue)
        WITH s,
             count(DISTINCT ct)  AS contracts,
             sum(DISTINCT ct.amount) AS total,
             count(DISTINCT i)   AS issues,
             min(ct.end_date)    AS soonest_end
        RETURN s.name AS supplier, contracts, total, issues, soonest_end
        ORDER BY issues DESC, total DESC LIMIT 3
        """,
        "Ctrl+F үүнийг хийж ЧАДАХГҮЙ: гэрээ, зөрчил, дүн 3 өөр газар байна.",
    ),
    (
        "Энэ төлбөр яагаад гарсан бэ? (PM-001-1)",
        """
        MATCH (pm:Payment {id: $pid})<-[:HAS_PAYMENT]-(ct:Contract)
        MATCH (s:Supplier)-[:HAS_CONTRACT]->(ct)
        MATCH (ct)-[:FOR_PROJECT]->(pr:Project)
        MATCH (ct)-[:APPROVED_BY]->(per:Person)
        RETURN pm.amount AS payment, pm.date AS date, ct.id AS contract,
               s.name AS supplier, pr.name AS project, per.name AS approver
        """,
        "Төлбөр -> гэрээ -> нийлүүлэгч -> төсөл -> зөвшөөрсөн хүн (5 алхам).",
    ),
    (
        "Батбаярын зөвшөөрсөн гэрээнүүдэд ямар зөрчил гарсан бэ?",
        """
        MATCH (per:Person)<-[:APPROVED_BY]-(ct:Contract)-[:HAS_ISSUE]->(i:Issue)
        MATCH (s:Supplier)-[:HAS_CONTRACT]->(ct)
        WHERE per.name CONTAINS $person
        RETURN per.name AS approver, s.name AS supplier,
               ct.id AS contract, i.type AS issue
        LIMIT 10
        """,
        "Хүн -> гэрээ -> зөрчил. Хариуцлагын мөрийг сэргээнэ.",
    ),
    (
        "Ойрын 60 хоногт ямар гэрээ дуусах вэ?",
        """
        MATCH (s:Supplier)-[:HAS_CONTRACT]->(ct:Contract)-[:FOR_PROJECT]->(pr:Project)
        WHERE ct.end_date <= $deadline
        RETURN s.name AS supplier, ct.id AS contract,
               ct.end_date AS ends, ct.amount AS amount, pr.name AS project
        ORDER BY ct.end_date LIMIT 10
        """,
        "Гэрээ дуусахаас өмнө сунгах эсэхийг шийдэх — бодит менежментийн ажил.",
    ),
]


def build():
    contracts, payments, issues = generate()
    driver = _get_driver()
    with driver.session() as s:
        s.run(CYPHER_BUILD, contracts=contracts)
        s.run(CYPHER_PAYMENTS, payments=payments)
        s.run(CYPHER_ISSUES, issues=issues)
    driver.close()
    print(f"[OK] Supplier={len(SUPPLIERS)} Contract={len(contracts)} "
          f"Payment={len(payments)} Issue={len(issues)}")
    print("     Дараа нь: python -m backend.demo.demo_business_graph --ask")


def ask():
    driver = _get_driver()
    params = {
        "pid": "PM-001-1",
        "person": "Батбаяр",
        "deadline": (date(2026, 8, 18) + timedelta(days=60)).isoformat(),
    }
    with driver.session() as s:
        for title, cypher, note in DEMO_QUERIES:
            print("\n" + "=" * 68)
            print(f"АСУУЛТ: {title}")
            print(f"        ({note})")
            print("=" * 68)
            try:
                rows = s.run(cypher, **params).data()
            except Exception as e:
                print(f"  [АЛДАА] {e}")
                continue
            if not rows:
                print("  (үр дүн олдсонгүй)")
            for r in rows:
                parts = []
                for k, v in r.items():
                    if isinstance(v, int) and v > 1_000_000:
                        v = f"{v/1_000_000:.0f} сая₮"
                    parts.append(f"{k}={v}")
                print("  " + " | ".join(parts))
    driver.close()


def clear():
    driver = _get_driver()
    with driver.session() as s:
        s.run("MATCH (n) WHERE n:Supplier OR n:Contract OR n:Payment "
              "OR n:Project OR n:Issue OR n:Person DETACH DELETE n")
    driver.close()
    print("[OK] Демо граф устгагдлаа. Баримтын граф хөндөгдөөгүй.")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--build", action="store_true")
    ap.add_argument("--ask", action="store_true")
    ap.add_argument("--clear", action="store_true")
    a = ap.parse_args()
    if a.clear:
        clear()
    elif a.build:
        build()
    elif a.ask:
        ask()
    else:
        ap.print_help()