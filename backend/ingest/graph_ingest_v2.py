# backend/ingest/graph_ingest_v2.py
"""
graph_ingest_v2.py — Parser-ийн гаргасан бүтцийг Neo4j-д бичих

ЧУХАЛ: Энэ нь batch_ingest.py-г ОРЛОХГҮЙ, ЗЭРЭГЦЭЭ ажиллана.
  - Chunk node-ууд    → хэвээр, vector хайлтад ашиглагдана (retriever.py)
  - Clause node-ууд    → ШИНЭ, graph traversal-д ашиглагдана (Багц 3)

Ингэж хоёр схемийг зэрэгцүүлснээр одоогийн ажиллаж байгаа vector
хайлтыг эвдэхгүйгээр, дээр нь traversal чадвар нэмнэ.

Схем:
  (:Doc)-[:HAS_CLAUSE]->(:Clause {doc_id, number, text, section_title, order})
  (:Clause)-[:REFERENCES]->(:Clause)              # доторх заалт хоорондын иш
  (:Clause)-[:REFERENCES_APPENDIX]->(:Appendix)     # хавсралт руу иш
  (:Clause)-[:REFERENCES_EXTERNAL]->(:ExternalDoc)  # гадаад хууль/журам руу иш
"""

from typing import List
from neo4j import GraphDatabase

from backend.core.config import NEO4J_URI, NEO4J_USER, NEO4J_PASSWORD
from backend.ingest.document_parser import ParsedDocument
from backend.ingest.citation_extractor import Citation


def _get_driver():
    return GraphDatabase.driver(NEO4J_URI, auth=(NEO4J_USER, NEO4J_PASSWORD))


def ensure_clause_constraints(driver):
    """Нэг л удаа ажиллуулна — давхардал хамгаална, хайлтыг хурдасгана."""
    with driver.session() as s:
        s.run("""
            CREATE CONSTRAINT clause_unique IF NOT EXISTS
            FOR (c:Clause) REQUIRE (c.doc_id, c.number) IS UNIQUE
        """)


def ingest_parsed_document(driver, parsed: ParsedDocument, citations: List[Citation]):
    with driver.session() as s:
        # 1. Doc node
        s.run(
            "MERGE (d:Doc {doc_id: $doc_id}) SET d.title = $title",
            doc_id=parsed.doc_id, title=parsed.title,
        )

        # 2. Clause node-ууд + Doc->HAS_CLAUSE
        clause_rows = [
            {
                "doc_id": parsed.doc_id,
                "number": c.number,
                "text": c.text,
                "section_title": c.section_title,
                "order": c.order,
            }
            for c in parsed.clauses
        ]
        s.run(
            """
            UNWIND $rows AS row
            MATCH (d:Doc {doc_id: row.doc_id})
            MERGE (c:Clause {doc_id: row.doc_id, number: row.number})
            SET c.text = row.text,
                c.section_title = row.section_title,
                c.order = row.order
            MERGE (d)-[:HAS_CLAUSE]->(c)
            """,
            rows=clause_rows,
        )

        # 3. Дотоод REFERENCES (заалт → заалт, ижил баримт дотор)
        same_doc_rows = [
            {"doc_id": parsed.doc_id, "from_num": c.from_clause, "to_num": c.to_clause}
            for c in citations
            if c.kind == "same_doc"
        ]
        if same_doc_rows:
            s.run(
                """
                UNWIND $rows AS row
                MATCH (a:Clause {doc_id: row.doc_id, number: row.from_num})
                MATCH (b:Clause {doc_id: row.doc_id, number: row.to_num})
                MERGE (a)-[:REFERENCES]->(b)
                """,
                rows=same_doc_rows,
            )

        # 4. Хавсралтын иш (placeholder node, дараа нь бодит Хавсралт-тай холбоно)
        appendix_rows = [
            {"doc_id": parsed.doc_id, "from_num": c.from_clause, "appendix": c.to_clause}
            for c in citations
            if c.kind == "appendix"
        ]
        if appendix_rows:
            s.run(
                """
                UNWIND $rows AS row
                MATCH (a:Clause {doc_id: row.doc_id, number: row.from_num})
                MERGE (ap:Appendix {doc_id: row.doc_id, name: row.appendix})
                MERGE (a)-[:REFERENCES_APPENDIX]->(ap)
                """,
                rows=appendix_rows,
            )

        # 5. Гадаад хууль/журмын иш (placeholder node — тухайн хууль бодитоор
        #    ingest хийгдэх хүртэл "энэ заалт X хуулийг иш татсан" гэдгийг
        #    хадгалж, дараа нь бодит Clause-тай холбож болно)
        external_rows = [
            {
                "doc_id": parsed.doc_id,
                "from_num": c.from_clause,
                "ext_doc": c.external_doc,
                "ext_article": c.to_clause,
            }
            for c in citations
            if c.kind == "external"
        ]
        if external_rows:
            s.run(
                """
                UNWIND $rows AS row
                MATCH (a:Clause {doc_id: row.doc_id, number: row.from_num})
                MERGE (ext:ExternalDoc {name: row.ext_doc, article: row.ext_article})
                MERGE (a)-[:REFERENCES_EXTERNAL]->(ext)
                """,
                rows=external_rows,
            )


def ingest_parsed_documents(parsed_docs: List[ParsedDocument], citations_by_doc: dict):
    """Олон баримт зэрэг ачаалах туслах функц (batch_ingest.py-тэй ижил хэв маяг)."""
    driver = _get_driver()
    ensure_clause_constraints(driver)
    for parsed in parsed_docs:
        citations = citations_by_doc.get(parsed.doc_id, [])
        try:
            ingest_parsed_document(driver, parsed, citations)
            print(f"[OK] {parsed.doc_id}: {len(parsed.clauses)} заалт, "
                  f"{len(citations)} холбоос")
        except Exception as e:
            print(f"[ERROR] {parsed.doc_id}: {e}")
    driver.close()
