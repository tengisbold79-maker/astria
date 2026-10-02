"""
debug_query.py — НЭГ асуултын хайлтын замыг мөр мөрөөр хэвлэнэ

Eval дээр зөв заалт олдохгүй байвал ХААНА алдагдаж байгааг олно:
  1. Асуултаас ямар язгуур гарч байна
  2. Тэр язгуураар ямар Concept олдож байна
  3. Хүлээгдэж буй заалт тэдгээр Concept-той холбогдсон эсэх
  4. graph_retriever ямар заалтуудыг ямар оноотой буцааж байна
  5. rag_engine-ийн эцсийн жагсаалтад орсон эсэх

АЖИЛЛУУЛАХ:
    python -m backend.eval.debug_query --q "Нууц үг хэдэн тэмдэгтээс багагүй байх ёстой вэ?" --expect 4.1.1 --doc POL-24
"""

import argparse


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--q", required=True, help="асуулт")
    ap.add_argument("--expect", default="", help="хүлээгдэж буй заалтын дугаар")
    ap.add_argument("--doc", default="", help="баримтын нэрийн хэсэг")
    a = ap.parse_args()

    from backend.rag.graph_retriever import (
        GraphRetriever, extract_query_terms, _CYPHER_CONCEPT_TO_CLAUSE
    )
    from backend.rag.query_router import get_doc_hint
    from neo4j import GraphDatabase
    from backend.core.config import NEO4J_URI, NEO4J_USER, NEO4J_PASSWORD

    driver = GraphDatabase.driver(NEO4J_URI, auth=(NEO4J_USER, NEO4J_PASSWORD))

    print("=" * 70)
    print(f"АСУУЛТ: {a.q}")
    print("=" * 70)

    # ── 1. Язгуурууд ────────────────────────────────────────────
    terms = extract_query_terms(a.q)
    print(f"\n[1] Асуултын язгуурууд ({len(terms)}):")
    print(f"    {terms}")
    if a.expect:
        print(f"    doc_hint = {get_doc_hint(a.q)}")

    with driver.session() as s:
        # ── 2. Эдгээр язгуураар ямар Concept олдож байна ─────────
        rows = s.run("""
            UNWIND $terms AS term
            MATCH (k:Concept) WHERE toLower(k.name) CONTAINS term
            RETURN DISTINCT k.name AS name, term AS term ORDER BY name
        """, terms=terms).data()
        print(f"\n[2] Тохирсон Concept ({len(rows)}):")
        for r in rows[:20]:
            print(f"    '{r['term']}' -> {r['name']}")
        if not rows:
            print("    (!!) Нэг ч Concept олдсонгүй — хайлт ажиллах боломжгүй")

        # ── 3. Хүлээгдэж буй заалтын холбоос ─────────────────────
        if a.expect:
            print(f"\n[3] Хүлээгдэж буй заалт [{a.expect}]:")
            found = s.run("""
                MATCH (cl:Clause {number:$num})
                WHERE $doc = '' OR cl.doc_id CONTAINS $doc
                OPTIONAL MATCH (cl)-[:HAS_CONCEPT]->(k:Concept)
                OPTIONAL MATCH (d:Doc)-[:HAS_CLAUSE]->(cl)
                RETURN cl.doc_id AS doc_id, cl.text AS text,
                       collect(DISTINCT k.name) AS concepts,
                       count(DISTINCT d) AS doc_links
            """, num=a.expect, doc=a.doc).data()
            if not found:
                print("    (!!) ТИЙМ ЗААЛТ ГРАФД БАЙХГҮЙ")
            for f in found:
                print(f"    doc      : {f['doc_id']}")
                print(f"    текст    : {(f['text'] or '')[:60]}")
                print(f"    Concept  : {f['concepts']}")
                print(f"    Doc холбоос: {f['doc_links']}  (0 бол HAS_CLAUSE дутуу!)")
                matched = [c for c in f["concepts"]
                           if any(t in (c or '').lower() for t in terms)]
                print(f"    Асуултын язгуурт тохирсон Concept: {matched}")
                if not matched:
                    print("    (!!) Энэ заалт асуултын ойлголттой ХОЛБОГДООГҮЙ")

        # ── 4. Cypher-ийн бодит гаралт ───────────────────────────
        print("\n[4] graph_retriever-ийн Cypher юу буцааж байна (эхний 12):")
        try:
            rows = s.run(_CYPHER_CONCEPT_TO_CLAUSE, terms=terms, limit=14).data()
            for r in rows[:12]:
                mark = " <== ХҮЛЭЭСЭН" if r["number"] == a.expect else ""
                print(f"    {r['number']:10} оноо={r['hits']:<4} "
                      f"{(r['text'] or '')[:40]}{mark}")
            if a.expect and not any(r["number"] == a.expect for r in rows):
                print(f"    (!!) [{a.expect}] энэ жагсаалтад ОРООГҮЙ")
        except Exception as e:
            print(f"    [АЛДАА] {e}")

    # ── 5. GraphRetriever + rag_engine ──────────────────────────
    print("\n[5] GraphRetriever.retrieve() гаралт:")
    gr = GraphRetriever(driver=driver)
    hits = gr.retrieve(a.q, max_total=10)
    for h in hits:
        mark = " <== ХҮЛЭЭСЭН" if h.number == a.expect else ""
        print(f"    {h.number:10} оноо={h.score:<6.1f} {h.reason:9} "
              f"{(h.text or '')[:34]}{mark}")
    if a.expect and not any(h.number == a.expect for h in hits):
        print(f"    (!!) [{a.expect}] retrieve()-ийн гаралтад ОРООГҮЙ")

    print("\n[6] rag_engine-ийн ЭЦСИЙН context:")
    try:
        from backend.rag.rag_engine import AstriaRAGEngine
        eng = AstriaRAGEngine()
        rows = eng.retrieve(a.q)
        for r in rows:
            cl = r.get("clause") or "-"
            mark = " <== ХҮЛЭЭСЭН" if cl == a.expect else ""
            print(f"    {cl:10} оноо={r['score']:<6.2f} {r.get('source','?'):16}"
                  f"{mark}")
        if a.expect and not any((r.get("clause") or "") == a.expect for r in rows):
            print(f"    (!!) [{a.expect}] ЭЦСИЙН жагсаалтад ОРООГҮЙ")
    except Exception as e:
        print(f"    [АЛДАА] {e}")

    driver.close()


if __name__ == "__main__":
    main()