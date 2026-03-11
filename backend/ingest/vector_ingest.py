import os
from langchain_core.documents import Document
from langchain_community.vectorstores import Neo4jVector

from backend.rag.embeddings import get_embeddings
from backend.core.config import (
    NEO4J_URI, NEO4J_USER, NEO4J_PASSWORD,
    VEC_INDEX_NAME, VEC_NODE_LABEL, VEC_TEXT_PROP, VEC_EMB_PROP,
)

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

def add_documents(docs):
    vs = get_vector_store()
    vs.add_documents(docs)
    
    return len(docs)


