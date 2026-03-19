import os
from pathlib import Path
from dataclasses import dataclass
from typing import List, Dict, Any, Tuple

from langchain_core.documents import Document
from langchain_community.vectorstores import Neo4jVector
from neo4j import GraphDatabase

from backend.ingest.loaders import load_any
from backend.core.chunker import chunk_by_paragraphs
from backend.ingest.pdf_ocr import extract_pdf_text_with_ocr
from backend.rag.embeddings import get_embeddings
from backend.ingest.structure_classifier import detect_structured
from backend.ingest.concept_miner import extract_concepts
from backend.core.config import (
    NEO4J_URI,
    NEO4J_USER,
    NEO4J_PASSWORD,
    VEC_INDEX_NAME,
    VEC_NODE_LABEL,
    VEC_TEXT_PROP,
    VEC_EMB_PROP,
)

BASE_DIR = Path(__file__).resolve().parents[2]
RAW_DIR = BASE_DIR / "data" / "raw"


@dataclass
class FileMeta:
    doc_id: str
    path: str
    title: str
    doc_type: str


def detect_doc_type(filename: str) -> str:
    name = filename.lower()

    if "policy" in name or "журам" in name:
        return "policy"
    if "guideline" in name:
        return "guideline"
    if "contract" in name or "гэрээ" in name:
        return "contract"

    return "other"


def scan_raw_files() -> List[FileMeta]:
    metas: List[FileMeta] = []

    if not RAW_DIR.is_dir():
        print(f"[WARN] RAW_DIR not found: {RAW_DIR}")
        return metas

    for path in RAW_DIR.iterdir():
        if not path.is_file():
            continue

        fname = path.name

        if fname.startswith("~$"):
            continue

        ext = path.suffix.lower().lstrip(".")
        if ext not in ["pdf", "docx", "pptx", "xlsx", "txt"]:
            continue

        metas.append(
            FileMeta(
                doc_id=fname,
                path=str(path),
                title=fname,
                doc_type=detect_doc_type(fname),
            )
        )

    return metas


def get_vector_store() -> Neo4jVector:
    return Neo4jVector(
        url=NEO4J_URI,
        username=NEO4J_USER,
        password=NEO4J_PASSWORD,
        index_name=VEC_INDEX_NAME,
        node_label=VEC_NODE_LABEL,
        text_node_property=VEC_TEXT_PROP,
        embedding_node_property=VEC_EMB_PROP,
        embedding=get_embeddings(),
    )


def _get_driver():
    return GraphDatabase.driver(NEO4J_URI, auth=(NEO4J_USER, NEO4J_PASSWORD))


def _ensure_doc_graph(driver, doc_id: str, title: str):
    cypher = """
    MERGE (d:Doc {doc_id:$doc_id})
    SET d.title = coalesce(d.title, $title)
    """
    with driver.session() as s:
        s.run(cypher, doc_id=doc_id, title=title)


def _delete_existing_doc_graph(driver, doc_id: str):
    cypher = """
    MATCH (d:Doc {doc_id:$doc_id})
    DETACH DELETE d
    """
    with driver.session() as s:
        s.run(cypher, doc_id=doc_id)


def _delete_existing_chunks(driver, doc_id: str):
    cypher = """
    MATCH (c:Chunk {doc_id:$doc_id})
    DETACH DELETE c
    """
    with driver.session() as s:
        s.run(cypher, doc_id=doc_id)


def _link_sections_and_chunks(driver, rows: List[Dict[str, Any]]):
    cypher = """
    UNWIND $rows AS row

    MERGE (d:Doc {doc_id: row.doc_id})
    SET d.title = coalesce(d.title, row.title)

    MERGE (s:Section {doc_id: row.doc_id, title: row.section_title})
    MERGE (d)-[:HAS_SECTION]->(s)

    WITH row, s
    MATCH (c:Chunk {doc_id: row.doc_id, `order`: row.order})
    MERGE (s)-[:HAS_CHUNK]->(c)
    """
    with driver.session() as s:
        s.run(cypher, rows=rows)


def _link_next_edges(driver, doc_id: str):
    cypher_delete = """
    MATCH (c:Chunk {doc_id:$doc_id})-[r:NEXT]->(n:Chunk {doc_id:$doc_id})
    DELETE r
    """

    cypher_build = """
    MATCH (c:Chunk {doc_id:$doc_id})
    WHERE c.`order` IS NOT NULL
    WITH c ORDER BY toInteger(c.`order`), elementId(c)
    WITH collect(c) AS cs
    UNWIND range(0, size(cs)-2) AS i
    WITH cs[i] AS a, cs[i+1] AS b
    MERGE (a)-[:NEXT]->(b)
    """

    with driver.session() as s:
        s.run(cypher_delete, doc_id=doc_id)
        s.run(cypher_build, doc_id=doc_id)


def _upsert_concepts(driver, doc_id: str, concepts: List[Tuple[str, float]]):
    if not concepts:
        return

    cypher = """
    UNWIND $rows AS row
    MERGE (c:Concept {name: row.name})
    MERGE (d:Doc {doc_id:$doc_id})
    MERGE (d)-[:HAS_CONCEPT]->(c)
    SET c.weight = coalesce(c.weight, row.weight)
    """

    rows = [{"name": name, "weight": float(weight)} for name, weight in concepts]

    with driver.session() as s:
        s.run(cypher, rows=rows, doc_id=doc_id)


def _link_chunk_concepts(driver, doc_id: str, docs: List[Document], concepts: List[Tuple[str, float]]):
    if not concepts:
        return

    concept_names = [name for name, _ in concepts]
    rows = []

    for d in docs:
        text = (d.page_content or "").lower()
        order = int(d.metadata.get("order") or 0)

        matched = []
        for name in concept_names:
            if name.lower() in text:
                matched.append(name)

        if matched:
            rows.append({"doc_id": doc_id, "order": order, "concepts": matched})

    if not rows:
        return

    cypher = """
    UNWIND $rows AS row
    MATCH (c:Chunk {doc_id: row.doc_id, `order`: row.order})
    UNWIND row.concepts AS cname
    MERGE (k:Concept {name: cname})
    MERGE (c)-[:HAS_CONCEPT]->(k)
    """

    with driver.session() as s:
        s.run(cypher, rows=rows)


def build_chunks_by_doc_type(text: str, doc_type: str) -> List[Dict[str, Any]]:
    if doc_type == "contract":
        return chunk_by_paragraphs(text, max_chars=1400, overlap=220)
    if doc_type in ["policy", "guideline"]:
        return chunk_by_paragraphs(text, max_chars=1200, overlap=180)
    return chunk_by_paragraphs(text, max_chars=1000, overlap=150)


def index_all_raw_files() -> int:
    metas = scan_raw_files()
    print(f"[INFO] RAW_DIR = {RAW_DIR}")
    print(f"[INFO] files found = {len(metas)}")

    vs = get_vector_store()
    driver = _get_driver()

    total_chunks = 0

    for meta in metas:
        try:
            print(f"[INFO] processing: {meta.path}")

            text = load_any(meta.path) or ""

            if meta.path.lower().endswith(".pdf") and len(text.strip()) < 200:
                text = extract_pdf_text_with_ocr(meta.path) or ""

            if not text.strip():
                print(f"[WARN] {meta.title}: empty text")
                continue

            chunks = build_chunks_by_doc_type(text, meta.doc_type)
            docs: List[Document] = []

            order = 0
            for ch in chunks:
                chunk_text = (ch.get("text") or "").strip()
                if not chunk_text:
                    continue

                md = {
                    "doc_id": meta.doc_id,
                    "title": meta.title,
                    "doc_type": meta.doc_type,
                    "section_title": ch.get("section_title") or "Body",
                    "heading_level": ch.get("heading_level") or 0,
                    "order": order,
                    "source": meta.title,
                }
                docs.append(Document(page_content=chunk_text, metadata=md))
                order += 1

            if not docs:
                print(f"[WARN] {meta.title}: no chunks")
                continue

            # хуучин graph/chunk-ийг эхэлж устгана
            _delete_existing_doc_graph(driver, meta.doc_id)
            _delete_existing_chunks(driver, meta.doc_id)

            vs.add_documents(docs)
            total_chunks += len(docs)

            _ensure_doc_graph(driver, meta.doc_id, meta.title)

            link_rows = [
                {
                    "doc_id": d.metadata["doc_id"],
                    "title": d.metadata.get("title") or meta.title,
                    "section_title": d.metadata.get("section_title") or "Body",
                    "order": int(d.metadata.get("order") or 0),
                }
                for d in docs
            ]

            _link_sections_and_chunks(driver, link_rows)
            _link_next_edges(driver, meta.doc_id)

            decision = detect_structured(text, filename=meta.title)
            concepts = extract_concepts(text, top_n=20) if decision.is_structured else []

            _upsert_concepts(driver, meta.doc_id, concepts)
            _link_chunk_concepts(driver, meta.doc_id, docs, concepts)

            print(
                f"[OK] {meta.title}: chunks={len(docs)} structured={decision.is_structured} score={decision.score:.2f}"
            )

        except Exception as e:
            print(f"[ERROR] {meta.title}: {e}")
            continue

    driver.close()
    return total_chunks


if __name__ == "__main__":
    n = index_all_raw_files()
    print(f"Нийт {n} chunk индекс хийлээ.")