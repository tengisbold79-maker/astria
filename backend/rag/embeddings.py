"""
embeddings.py — LLM болон embedding-ийн ТӨВ ЦЭГ

ЗОРИЛГО: OpenAI ба ЛОКАЛ загвар (Qwen гэх мэт) хоёрын хооронд код
засахгүйгээр шилжих. Байгууллагад "дата манай серверээс ГАРАХГҮЙ"
гэсэн баталгаа өгөх боломж бүрдэнэ.

ТОХИРУУЛГА (.env):

  # ── Хувилбар А: OpenAI (одоогийн) ──────────────────────────
  LLM_PROVIDER=openai
  OPENAI_API_KEY=sk-...
  OPENAI_CHAT_MODEL=gpt-4o-mini
  OPENAI_EMBED_MODEL=text-embedding-3-large
  NEO4J_INDEX_DIMENSIONS=3072

  # ── Хувилбар Б: Локал (Ollama / vLLM / LM Studio) ──────────
  LLM_PROVIDER=local
  LOCAL_BASE_URL=http://localhost:11434/v1
  LOCAL_API_KEY=ollama                 # Ollama-д утга нь хамаагүй
  LOCAL_CHAT_MODEL=qwen3:8b
  LOCAL_EMBED_MODEL=bge-m3
  NEO4J_INDEX_DIMENSIONS=1024          # ЗААВАЛ загварынхаа хэмжээстэй тааруул
  VEC_INDEX_NAME=astria_vec_local      # ӨӨР индекс — хуучныг эвдэхгүй

АНХААР: EMBEDDING СОЛИХ = ИНДЕКС ДАХИН БАРИХ

Embedding загварууд өөр өөр хэмжээст вектор гаргадаг:
    text-embedding-3-large ... 3072
    bge-m3 ................... 1024
    Qwen3-Embedding-0.6B ..... 1024
    Qwen3-Embedding-4B ....... 2560

Хуучин индекс дээр өөр хэмжээст вектороор хайвал АЖИЛЛАХГҮЙ. Тиймээс
VEC_INDEX_NAME-ийг ӨӨРЧИЛЖ, batch_ingest-ийг дахин ажиллуулах ёстой.
Хоёр индексийг зэрэг байлгаад харьцуулж болно — аль нь монгол текст
дээр илүү сайн болохыг мэдэх цорын ганц зам бол ХАРЬЦУУЛЖ ҮЗЭХ.
"""

import os
import logging

from langchain_openai import ChatOpenAI, OpenAIEmbeddings

logger = logging.getLogger(__name__)

NEO4J_INDEX_DIMENSIONS = int(os.getenv("NEO4J_INDEX_DIMENSIONS", "3072"))

# Загвар бүрийн мэдэгдэж буй хэмжээс — тохирохгүй бол сануулна
_KNOWN_DIMS = {
    "text-embedding-3-large": 3072,
    "text-embedding-3-small": 1536,
    "text-embedding-ada-002": 1536,
    "bge-m3": 1024,
    "nomic-embed-text": 768,
    "mxbai-embed-large": 1024,
    "qwen3-embedding:0.6b": 1024,
    "qwen3-embedding:4b": 2560,
    "qwen3-embedding:8b": 4096,
}


def get_provider() -> str:
    """'openai' эсвэл 'local'."""
    return os.getenv("LLM_PROVIDER", "openai").strip().lower()


def is_local() -> bool:
    return get_provider() == "local"


def get_openai_client_kwargs() -> dict:
    """
    OpenAI SDK-г ШУУД ашигладаг модулиудад зориулав
    (concept_miner.py, citation_extractor_llm.py).

    Ollama, vLLM, LM Studio бүгд OpenAI-тэй НИЙЦТЭЙ API гаргадаг тул
    зөвхөн base_url солиход ажиллана — тусдаа SDK хэрэггүй.
    """
    if is_local():
        return {
            "api_key": os.getenv("LOCAL_API_KEY", "local"),
            "base_url": os.getenv("LOCAL_BASE_URL", "http://localhost:11434/v1"),
        }
    return {"api_key": os.getenv("OPENAI_API_KEY")}


def get_chat_model_name() -> str:
    if is_local():
        return os.getenv("LOCAL_CHAT_MODEL", "qwen3:8b")
    return os.getenv("OPENAI_CHAT_MODEL") or os.getenv("LLM_MODEL", "gpt-4o-mini")


def _warn_dimension_mismatch(model: str):
    expected = _KNOWN_DIMS.get(model.lower())
    if expected and expected != NEO4J_INDEX_DIMENSIONS:
        logger.warning(
            "ХЭМЖЭЭС ЗӨРЖ БАЙНА | загвар=%s (%d хэмжээст) | "
            "NEO4J_INDEX_DIMENSIONS=%d | Хайлт АЖИЛЛАХГҮЙ байх магадлалтай. "
            ".env-д NEO4J_INDEX_DIMENSIONS=%d болгож, VEC_INDEX_NAME-ийг "
            "өөрчилж, batch_ingest-ийг ДАХИН ажиллуулна уу.",
            model, expected, NEO4J_INDEX_DIMENSIONS, expected,
        )


def get_embeddings():
    """Embedding загвар буцаана. Провайдераас хамаарна."""
    if is_local():
        model = os.getenv("LOCAL_EMBED_MODEL", "bge-m3")
        _warn_dimension_mismatch(model)
        logger.info("embeddings | provider=local | model=%s", model)
        return OpenAIEmbeddings(
            model=model,
            api_key=os.getenv("LOCAL_API_KEY", "local"),
            base_url=os.getenv("LOCAL_BASE_URL", "http://localhost:11434/v1"),
            check_embedding_ctx_length=False,  # локал сервер tiktoken мэдэхгүй
        )

    model = os.getenv("OPENAI_EMBED_MODEL") or os.getenv(
        "EMBEDDING_MODEL", "text-embedding-3-large"
    )
    # Индекс 3072 хэмжээстэй байхад жижиг загвар заасан бол засна
    if NEO4J_INDEX_DIMENSIONS == 3072 and model == "text-embedding-3-small":
        model = "text-embedding-3-large"

    _warn_dimension_mismatch(model)
    logger.info("embeddings | provider=openai | model=%s", model)
    return OpenAIEmbeddings(model=model)


def get_llm():
    """Chat загвар буцаана. Провайдераас хамаарна."""
    model = get_chat_model_name()
    temp = float(os.getenv("LLM_TEMPERATURE", "0.2"))

    if is_local():
        logger.info("llm | provider=local | model=%s", model)
        return ChatOpenAI(
            model=model,
            temperature=temp,
            api_key=os.getenv("LOCAL_API_KEY", "local"),
            base_url=os.getenv("LOCAL_BASE_URL", "http://localhost:11434/v1"),
            timeout=float(os.getenv("LOCAL_TIMEOUT_S", "180")),  # локал удаан
            max_retries=1,
        )

    if model.startswith("gpt-4o"):
        return ChatOpenAI(model=model, temperature=0.2)

    # GPT-5 chat загварууд зөвхөн анхны temperature хүлээж авдаг
    if model.startswith("gpt-5"):
        return ChatOpenAI(model=model, temperature=1)

    return ChatOpenAI(model=model, temperature=temp)