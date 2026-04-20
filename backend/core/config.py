import os
from dotenv import load_dotenv, find_dotenv

env_path = find_dotenv()
load_dotenv(env_path)

NEO4J_URI = os.getenv("NEO4J_URI")
NEO4J_USER = os.getenv("NEO4J_USER")
NEO4J_PASSWORD = os.getenv("NEO4J_PASSWORD")

OPENAI_API_KEY = os.getenv("OPENAI_API_KEY")


OPENAI_API_KEY     = os.getenv("OPENAI_API_KEY")
OPENAI_CHAT_MODEL  = os.getenv("OPENAI_CHAT_MODEL", "gpt-4o-mini")
OPENAI_EMBED_MODEL = os.getenv("OPENAI_EMBED_MODEL", "text-embedding-3-large")

VEC_INDEX_NAME = os.getenv("VEC_INDEX_NAME", "astria_index")
VEC_NODE_LABEL = os.getenv("VEC_NODE_LABEL", "Chunk")
VEC_TEXT_PROP  = os.getenv("VEC_TEXT_PROP",  "text")
VEC_EMB_PROP   = os.getenv("VEC_EMB_PROP",   "embedding")
