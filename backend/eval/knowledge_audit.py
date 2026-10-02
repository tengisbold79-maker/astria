import os
import re
import argparse
from datetime import datetime, timedelta
from collections import defaultdict

DUP_SIM = float(os.getenv("AUDIT_DUP_SIM", "0.93"))
REL_MIN_SHARED = int(os.getenv("AUDIT_REL_SHARED", "3"))
STALE_MONTHS = int(os.getenv("AUDIT_STALE_MONTHS", "12"))
ENTITY_MIN_DOCS = int(os.getenv("AUDIT_ENTITY_DOCS", "3"))

_OBLIGATION = re.compile(
    r"(ёстой|естой|хориглоно|хориглох|үүрэгтэй|хариуцна|хариуцах|"
    r"шаардлагатай|заавал|батална|зөвшөөрөхгүй|хийнэ|мөрдөнө)", re.I)

_DATE = re.compile(r"(20\d{2})[.\-/](\d{1,2})[.\-/](\d{1,2})")


def _driver():
    from neo4j import GraphDatabase
    from backend.core.config import NEO4J_URI, NEO4J_USER, NEO4J_PASSWORD
    return GraphDatabase.driver(NEO4J_URI, auth=(NEO4J_USER, NEO4J_PASSWORD))


def _clean(t: str) -> str:
    t = (t or "").strip()
    t = re.sub(r"\.(docx|pdf|txt|pptx|xlsx)$", "", t, flags=re.I)
    t = re.sub(r"^\d+\s*[\.\-]\s*", "", t)
    t = re.sub(r"^(L\d-[A-Z]{3}-\d+)\s*", "", t)
    return " ".join(t.split()) or t


def collect(session):
    out = {}

    out["docs"] = session.run("""
        MATCH (d:Doc)
        OPTIONAL MATCH (d)-[:HAS_CLAUSE]->(c:Clause)
        RETURN d.doc_id AS doc_id, coalesce(d.title, d.doc_id) AS title,
               count(c) AS clauses
        ORDER BY title
    """).data()

    out["pairs"] = session.run("""
        MATCH (a:Doc)-[:HAS_CONCEPT]->(k:Concept)<-[:HAS_CONCEPT]-(b:Doc)
        WHERE a.doc_id < b.doc_id
        WITH a, b, collect(DISTINCT k.name) AS shared
        WHERE size(shared) >= $min
        RETURN coalesce(a.title, a.doc_id) AS a,
               coalesce(b.title, b.doc_id) AS b,
               shared AS shared, size(shared) AS n
        ORDER BY n DESC
    """, min=REL_MIN_SHARED).data()

    out["entities"] = session.run("""
        MATCH (d:Doc)-[:HAS_CONCEPT]->(k:Concept)
        WITH k.name AS name, count(DISTINCT d) AS docs
        WHERE docs >= $min
        RETURN name, docs ORDER BY docs DESC, name
    """, min=ENTITY_MIN_DOCS).data()

    out["refs"] = session.run("""
        MATCH (d:Doc)-[:REFERENCES_DOC]->(t:DocRef)
        RETURN coalesce(d.title, d.doc_id) AS src, t.code AS code
    """).data()

    out["fields"] = session.run("""
        MATCH (d:Doc)-[:HAS_FIELD]->(f:DocField)
        RETURN coalesce(d.title, d.doc_id) AS title,
               f.label AS label, f.value AS value
    """).data()

    out["obligations"] = session.run("""
        MATCH (d:Doc)-[:HAS_CLAUSE]->(c:Clause)
        RETURN coalesce(d.title, d.doc_id) AS title,
               c.number AS number, c.text AS text
    """).data()

    try:
        out["dupes"] = session.run("""
            MATCH (a:Clause) WHERE a.embedding IS NOT NULL AND size(a.text) > 60
            CALL db.index.vector.queryNodes($idx, 4, a.embedding)
            YIELD node AS b, score
            WHERE b.doc_id <> a.doc_id AND score >= $sim
            MATCH (da:Doc)-[:HAS_CLAUSE]->(a)
            MATCH (db:Doc)-[:HAS_CLAUSE]->(b)
            RETURN DISTINCT coalesce(da.title, da.doc_id) AS a_doc,
                   a.number AS a_num,
                   coalesce(db.title, db.doc_id) AS b_doc,
                   b.number AS b_num,
                   round(score * 100) AS pct,
                   left(a.text, 90) AS sample
            ORDER BY pct DESC LIMIT 40
        """, idx=os.getenv("CLAUSE_VEC_INDEX", "astria_clause_vec"),
             sim=DUP_SIM).data()
    except Exception:
        out["dupes"] = []

    return out


def analyse(raw):
    docs = {d["title"]: d for d in raw["docs"]}
    total = len(docs)

    dup_docs = set()
    dup_pairs = []
    seen = set()
    for r in raw["dupes"]:
        key = tuple(sorted([f"{r['a_doc']}|{r['a_num']}", f"{r['b_doc']}|{r['b_num']}"]))
        if key in seen:
            continue
        seen.add(key)
        dup_docs.add(r["a_doc"])
        dup_docs.add(r["b_doc"])
        dup_pairs.append(r)

    linked = set()
    for p in raw["pairs"]:
        linked.add(p["a"])
        linked.add(p["b"])
    for r in raw["refs"]:
        linked.add(r["src"])

    dates = {}
    for f in raw["fields"]:
        if "огноо" in (f["label"] or "").lower():
            m = _DATE.search(f["value"] or "")
            if m:
                try:
                    dates[f["title"]] = datetime(int(m.group(1)), int(m.group(2)),
                                                 int(m.group(3)))
                except ValueError:
                    pass
    cutoff = datetime.now() - timedelta(days=30 * STALE_MONTHS)
    stale = sorted([t for t, d in dates.items() if d < cutoff])

    ob_count = defaultdict(int)
    for c in raw["obligations"]:
        if _OBLIGATION.search(c["text"] or ""):
            ob_count[c["title"]] += 1
    heavy = sorted(ob_count.items(), key=lambda kv: -kv[1])

    rel_total = sum(p["n"] for p in raw["pairs"]) + len(raw["refs"])

    return {
        "total": total,
        "dup_docs": sorted(dup_docs),
        "dup_pairs": dup_pairs,
        "linked": sorted(linked),
        "stale": stale,
        "dated": len(dates),
        "obligations": heavy,
        "entities": raw["entities"],
        "rel_total": rel_total,
        "pairs": raw["pairs"],
        "refs": raw["refs"],
    }


def render(a, detail=False):
    L = []
    L.append("=" * 62)
    L.append("ТАНАЙ БАЙГУУЛЛАГЫН KNOWLEDGE AUDIT")
    L.append("=" * 62)
    L.append(f"{a['total']} файл шинжлэв")
    L.append("")

    if a["dup_docs"]:
        L.append(f"[!] {len(a['dup_docs'])} файл — давхардсан агуулгатай "
                 f"({len(a['dup_pairs'])} хос заалт)")
    if a["linked"]:
        L.append(f"[~] {len(a['linked'])} файл — хоорондоо холбоотой боловч "
                 f"тусдаа хадгалагдсан")
    if a["stale"]:
        L.append(f"[~] {len(a['stale'])} файл — {STALE_MONTHS} сараас өмнөх "
                 f"хувилбар, хянах хугацаа хэтэрсэн байж болзошгүй")
    if a["obligations"]:
        strong = [t for t, n in a["obligations"] if n >= 10]
        L.append(f"[!] {len(strong)} файл — үүрэг, хориг агуулсан заалт олонтой")
    if a["entities"]:
        L.append(f"[i] {len(a['entities'])} ойлголт — олон баримтад давтагдсан")
    L.append(f"[+] {a['rel_total']} боломжит knowledge relationship илэрлээ")
    L.append("")
    L.append("Эдгээр мэдээллийг одоогийн байдлаар ажилтан гараар хайж,")
    L.append("харьцуулж, холбож байна.")

    if not detail:
        L.append("")
        L.append("(--detail гэвэл заалт бүрчлэн харна)")
        return "\n".join(L)

    if a["dup_pairs"]:
        L.append("")
        L.append("-" * 62)
        L.append("ДАВХАРДСАН ЗААЛТУУД")
        L.append("-" * 62)
        for r in a["dup_pairs"][:12]:
            L.append(f"  {r['pct']}%  {_clean(r['a_doc'])} {r['a_num']}")
            L.append(f"        {_clean(r['b_doc'])} {r['b_num']}")
            L.append(f"        \"{' '.join((r['sample'] or '').split())[:70]}…\"")
            L.append("")

    if a["pairs"]:
        L.append("-" * 62)
        L.append("ХОЛБООТОЙ БАРИМТУУД")
        L.append("-" * 62)
        for p in a["pairs"][:10]:
            L.append(f"  {_clean(p['a'])}")
            L.append(f"  {_clean(p['b'])}")
            L.append(f"      нийтлэг: {', '.join(p['shared'][:6])}")
            L.append("")

    if a["entities"]:
        L.append("-" * 62)
        L.append("ДАВТАГДСАН ОЙЛГОЛТУУД")
        L.append("-" * 62)
        for e in a["entities"][:15]:
            L.append(f"  {e['docs']} баримтад — {e['name']}")
        L.append("")

    if a["obligations"]:
        L.append("-" * 62)
        L.append("ҮҮРЭГ, ХОРИГ АГУУЛСАН ЗААЛТЫН ТОО")
        L.append("-" * 62)
        for t, n in a["obligations"][:12]:
            L.append(f"  {n:4}  {_clean(t)}")
        L.append("")

    if a["stale"]:
        L.append("-" * 62)
        L.append("ХЯНАХ ХУГАЦАА ХЭТЭРСЭН БАЙЖ БОЛЗОШГҮЙ")
        L.append("-" * 62)
        for t in a["stale"]:
            L.append(f"  {_clean(t)}")

    return "\n".join(L)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--detail", action="store_true")
    ap.add_argument("--out", default="")
    args = ap.parse_args()

    import logging
    logging.getLogger("neo4j").setLevel(logging.ERROR)

    drv = _driver()
    with drv.session() as s:
        raw = collect(s)
    drv.close()

    report = render(analyse(raw), detail=args.detail)
    print(report)
    if args.out:
        with open(args.out, "w", encoding="utf-8") as f:
            f.write(report)
        print(f"\nХадгаллаа: {args.out}")


if __name__ == "__main__":
    main()