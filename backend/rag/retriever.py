from langchain.retrievers import EnsembleRetriever, BM25Retriever
from langchain_community.vectorstores import Neo4jVector

from backend.rag.embeddings import get_embeddings
from backend.core.config import (
    NEO4J_URI, NEO4J_USER, NEO4J_PASSWORD,
    VEC_INDEX_NAME, VEC_NODE_LABEL, VEC_TEXT_PROP, VEC_EMB_PROP,
)

def get_vector_retriever(k: int = 6):
    """
    Neo4jVector retriever (MMR). This is your baseline vector retriever.
    """
    vs = Neo4jVector(
        url=NEO4J_URI,
        username=NEO4J_USER,
        password=NEO4J_PASSWORD,
        index_name=VEC_INDEX_NAME,
        node_label=VEC_NODE_LABEL,
        text_node_property=VEC_TEXT_PROP,
        embedding_node_property=VEC_EMB_PROP,
        embedding=get_embeddings(),
    )
    return vs.as_retriever(search_type="mmr", search_kwargs={"k": k, "lambda_mult": 0.5})

def get_bm25_retriever(all_docs):
    """
    In-memory BM25 (optional). For large corpora consider Neo4j fulltext index instead.
    """
    return BM25Retriever.from_documents(all_docs)

def get_ensemble_retriever(all_docs, k: int = 6):
    vret = get_vector_retriever(k=k)
    bret = get_bm25_retriever(all_docs)
    return EnsembleRetriever(retrievers=[vret, bret], weights=[0.6, 0.4])
