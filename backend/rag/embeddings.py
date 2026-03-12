import os
from langchain_openai import ChatOpenAI, OpenAIEmbeddings

def get_embeddings():
    """
    Central place for embeddings to avoid circular imports.
    Uses OpenAIEmbeddings. Make sure OPENAI_API_KEY is set.
    """
    model = os.getenv("EMBEDDING_MODEL", "text-embedding-3-large")
    return OpenAIEmbeddings(model=model)

def get_llm():
    """
    Central place for chat LLM.
    """
    model = os.getenv("LLM_MODEL", "gpt-5-nano")
    temp = float(os.getenv("LLM_TEMPERATURE", "0.2"))
    return ChatOpenAI(model=model, temperature=temp)
