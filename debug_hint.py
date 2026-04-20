"""
python debug_final.py
answer() дуудаж LLM хариулт шалгана
"""
import os, sys
sys.path.insert(0, ".")
from dotenv import load_dotenv
load_dotenv()
from backend.rag.rag_engine import AstriaRAGEngine
from backend.rag.query_router import get_doc_hint

engine = AstriaRAGEngine()

q = "Хандах эрхийг хэзээ цуцлах вэ?"
hint = get_doc_hint(q)
print(f"Query: {q}")
print(f"Hint: {hint}")

# doc_hint-тэй retrieve
print("\n=== retrieve (WITH doc_hint) ===")
engine._retrieve_cache.clear()
rows = engine.retrieve(q, doc_hint=hint)
for i, r in enumerate(rows, 1):
    print(f"[{i}] {r['source']} {r['score']:.2f} | order={r['order']}")
    print(f"     {r['text'][:120]}")

# answer() дуудна — doc_hint автоматаар нэмэгддэг
print("\n=== answer() ===")
engine._retrieve_cache.clear()
engine._answer_cache.clear()
ans = engine.answer(q)
print(ans)


# order:18 бүтэн текст
print("\n=== order:18 бүтэн текст ===")
from neo4j import GraphDatabase
d = GraphDatabase.driver(os.getenv("NEO4J_URI"), auth=(os.getenv("NEO4J_USER"), os.getenv("NEO4J_PASSWORD")))
with d.session() as s:
    r = s.run("MATCH (c:Chunk {doc_id:'5. L1-POL-10 Хандалтын хяналтын бодлого.docx', `order`:18}) RETURN c.text").single()
    if r:
        print(r[0])
d.close()