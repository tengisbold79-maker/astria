import os
from langchain_openai import ChatOpenAI, OpenAIEmbeddings

NEO4J_INDEX_DIMENSIONS = int(os.getenv("NEO4J_INDEX_DIMENSIONS", "3072"))

def get_embeddings():
    """
    Central place for embeddings to avoid circular imports.
    Uses OpenAIEmbeddings. Make sure OPENAI_API_KEY is set.
    """
    model = os.getenv("OPENAI_EMBED_MODEL") or os.getenv("EMBEDDING_MODEL", "text-embedding-3-large")

    # The deployed Neo4j vector index currently stores 3072-dim embeddings.
    # If config points at a smaller model, queries will fail at retrieval time.
    if NEO4J_INDEX_DIMENSIONS == 3072 and model == "text-embedding-3-small":
        model = "text-embedding-3-large"

    return OpenAIEmbeddings(model=model)

def get_llm():
    """
    Central place for chat LLM.
    """
    model = os.getenv("OPENAI_CHAT_MODEL") or os.getenv("LLM_MODEL", "gpt-4o-mini")

    if model.startswith("gpt-4o"):
        return ChatOpenAI(model=model, temperature=0.2)
    temp = float(os.getenv("LLM_TEMPERATURE", "0.2"))

    # GPT-5 chat models only accept the default temperature behavior.
    # LangChain/OpenAI may still inject 0.7 when omitted, so force 1.
    if model.startswith("gpt-5"):
        return ChatOpenAI(model=model, temperature=1)

    return ChatOpenAI(model=model, temperature=temp)
