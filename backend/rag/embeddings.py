import os
from langchain_openai import ChatOpenAI, OpenAIEmbeddings

NEO4J_INDEX_DIMENSIONS = int(os.getenv("NEO4J_INDEX_DIMENSIONS", "3072"))


def get_embeddings():
    model = os.getenv("OPENAI_EMBED_MODEL") or os.getenv("EMBEDDING_MODEL", "text-embedding-3-large")

    if NEO4J_INDEX_DIMENSIONS == 3072 and model == "text-embedding-3-small":
        model = "text-embedding-3-large"

    return OpenAIEmbeddings(model=model)


def get_llm():
    model = os.getenv("OPENAI_CHAT_MODEL", "gpt-5-mini")
    temp = float(os.getenv("LLM_TEMPERATURE", "0.1"))
    timeout_s = float(os.getenv("LLM_TIMEOUT_S", "30"))

    if model.startswith("gpt-5"):
        return ChatOpenAI(
            model=model,
            temperature=1,
            timeout=timeout_s,
        )

    return ChatOpenAI(
        model=model,
        temperature=temp,
        timeout=timeout_s,
    )