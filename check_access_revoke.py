"""
python check_access_revoke.py
"хандах эрхийг цуцлах" chunk Neo4j-д байна уу?
"""
import os, sys
sys.path.insert(0, ".")
from dotenv import load_dotenv
load_dotenv()
from neo4j import GraphDatabase

driver = GraphDatabase.driver(
    os.getenv("NEO4J_URI", "bolt://localhost:7687"),
    auth=(os.getenv("NEO4J_USER","neo4j"), os.getenv("NEO4J_PASSWORD",""))
)

with driver.session() as s:
    print("=== 'цуцлах' байгаа chunk ===")
    for r in s.run("""
        MATCH (c:Chunk)
        WHERE toLower(c.text) CONTAINS 'цуцлах'
          AND toLower(c.doc_id) CONTAINS 'pol-10'
        RETURN c.order, c.section_title, c.text
        ORDER BY c.order
    """):
        print(f"\n[{r['c.order']}] {r['c.section_title']}")
        print(r['c.text'][:400])

    print("\n\n=== 'ашиглаагүй' + '60' байгаа chunk ===")
    for r in s.run("""
        MATCH (c:Chunk)
        WHERE toLower(c.text) CONTAINS 'ашиглаагүй'
          AND toLower(c.text) CONTAINS '60'
        RETURN c.doc_id, c.order, c.section_title, c.text
        ORDER BY c.order
    """):
        print(f"\ndoc: {r['c.doc_id']} [{r['c.order']}] {r['c.section_title']}")
        print(r['c.text'][:400])

driver.close()