"""
Шинэ МАБ бодлогын файлуудын chunk-уудыг шалгах скрипт.
python check_chunks.py
"""
import os, sys
sys.path.insert(0, ".")
from dotenv import load_dotenv
load_dotenv()
from neo4j import GraphDatabase

uri  = os.getenv("NEO4J_URI", "bolt://localhost:7687")
user = os.getenv("NEO4J_USER", "neo4j")
pwd  = os.getenv("NEO4J_PASSWORD", "")
driver = GraphDatabase.driver(uri, auth=(user, pwd))

def run(cypher, **params):
    with driver.session() as s:
        return list(s.run(cypher, **params))

# ─────────────────────────────────────────────
print("=" * 60)
print("1. Neo4j-д байгаа бүх Doc")
print("=" * 60)
for r in run("MATCH (d:Doc) RETURN d.doc_id AS id, d.title AS title ORDER BY title"):
    chunks = run("MATCH (c:Chunk {doc_id:$id}) RETURN count(c) AS n", id=r["id"])
    n = chunks[0]["n"] if chunks else 0
    print(f"  [{n} chunk] {r['title']}")

# ─────────────────────────────────────────────
print("\n" + "=" * 60)
print("2. Хандалтын эрх 60 хоногт ашиглаагүй бол яах вэ? — chunk шалгах")
print("=" * 60)
for r in run("""
    MATCH (c:Chunk)
    WHERE toLower(c.text) CONTAINS '60 хоног'
    RETURN c.doc_id, c.section_title, left(c.text, 300) AS preview
    LIMIT 3
"""):
    print(f"  doc: {r['c.doc_id']}")
    print(f"  section: {r['c.section_title']}")
    print(f"  text: {r['preview']}")
    print()

# ─────────────────────────────────────────────
print("=" * 60)
print("3. Нууц үгийн шаардлага — chunk шалгах")
print("=" * 60)
for r in run("""
    MATCH (c:Chunk)
    WHERE (toLower(c.text) CONTAINS 'нууц үг' OR toLower(c.text) CONTAINS 'password')
      AND (toLower(c.text) CONTAINS 'урт' OR toLower(c.text) CONTAINS 'тэмдэгт'
           OR toLower(c.text) CONTAINS 'шаардлага')
    RETURN c.doc_id, c.section_title, left(c.text, 300) AS preview
    LIMIT 3
"""):
    print(f"  doc: {r['c.doc_id']}")
    print(f"  section: {r['c.section_title']}")
    print(f"  text: {r['preview']}")
    print()

# ─────────────────────────────────────────────
print("=" * 60)
print("4. Зочин нэвтрүүлэх журам — chunk шалгах")
print("=" * 60)
for r in run("""
    MATCH (c:Chunk)
    WHERE toLower(c.text) CONTAINS 'зочин'
      AND toLower(c.text) CONTAINS 'нэвтрэх'
    RETURN c.doc_id, c.section_title, left(c.text, 300) AS preview
    LIMIT 3
"""):
    print(f"  doc: {r['c.doc_id']}")
    print(f"  section: {r['c.section_title']}")
    print(f"  text: {r['preview']}")
    print()

# ─────────────────────────────────────────────
print("=" * 60)
print("5. Хортой программ — антивирус шалгалт давтамж")
print("=" * 60)
for r in run("""
    MATCH (c:Chunk)
    WHERE toLower(c.text) CONTAINS 'долоо хоног'
      AND (toLower(c.text) CONTAINS 'вирус' OR toLower(c.text) CONTAINS 'scan')
    RETURN c.doc_id, c.section_title, left(c.text, 300) AS preview
    LIMIT 3
"""):
    print(f"  doc: {r['c.doc_id']}")
    print(f"  section: {r['c.section_title']}")
    print(f"  text: {r['preview']}")
    print()

# ─────────────────────────────────────────────
print("=" * 60)
print("6. Лог хадгалах хугацаа — chunk шалгах")
print("=" * 60)
for r in run("""
    MATCH (c:Chunk)
    WHERE toLower(c.text) CONTAINS 'лог'
      AND (toLower(c.text) CONTAINS 'хадгал' OR toLower(c.text) CONTAINS 'хоног')
    RETURN c.doc_id, c.section_title, left(c.text, 300) AS preview
    LIMIT 3
"""):
    print(f"  doc: {r['c.doc_id']}")
    print(f"  section: {r['c.section_title']}")
    print(f"  text: {r['preview']}")
    print()

# ─────────────────────────────────────────────
print("=" * 60)
print("7. USB — зөөврийн хэрэгсэл ашиглах зөвшөөрөл")
print("=" * 60)
for r in run("""
    MATCH (c:Chunk)
    WHERE toLower(c.text) CONTAINS 'usb'
      AND toLower(c.text) CONTAINS 'зөвшөөрөл'
    RETURN c.doc_id, c.section_title, left(c.text, 300) AS preview
    LIMIT 3
"""):
    print(f"  doc: {r['c.doc_id']}")
    print(f"  section: {r['c.section_title']}")
    print(f"  text: {r['preview']}")
    print()

# ─────────────────────────────────────────────
print("=" * 60)
print("8. NEXT edge тоо doc бүрээр")
print("=" * 60)
for r in run("""
    MATCH (a:Chunk)-[:NEXT]->(b:Chunk)
    RETURN a.doc_id AS doc, count(*) AS n
    ORDER BY n DESC
"""):
    print(f"  {r['doc']}: {r['n']} NEXT edges")

driver.close()
print("\n✓ Шалгалт дууслаа")