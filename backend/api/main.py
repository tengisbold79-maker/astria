import os
import time
import uuid
from typing import Optional, List

from fastapi import FastAPI, Header, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel
from dotenv import load_dotenv
from supabase import create_client, Client

from backend.rag.rag_engine import AstriaRAGEngine
from backend.core.logging_config import setup_logging, get_logger

setup_logging()
logger = get_logger("api")

load_dotenv()

SUPABASE_URL = os.getenv("SUPABASE_URL")
SUPABASE_SERVICE_ROLE_KEY = os.getenv("SUPABASE_SERVICE_ROLE_KEY")

if not SUPABASE_URL or not SUPABASE_SERVICE_ROLE_KEY:
    raise RuntimeError("SUPABASE_URL / SUPABASE_SERVICE_ROLE_KEY тохируулаагүй байна.")

supabase: Client = create_client(SUPABASE_URL, SUPABASE_SERVICE_ROLE_KEY)
engine = AstriaRAGEngine()

app = FastAPI(title="ASTRIA AI Backend")

ALLOWED_ORIGINS = [
    origin.strip()
    for origin in os.getenv("ALLOWED_ORIGINS", "http://localhost:3000").split(",")
    if origin.strip()
]

app.add_middleware(
    CORSMiddleware,
    allow_origins=ALLOWED_ORIGINS,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.middleware("http")
async def _log_requests(request: Request, call_next):
    rid = request.headers.get("x-request-id") or str(uuid.uuid4())
    user_id = request.headers.get("x-user-id")
    start = time.time()

    logger.info(
        "req_start | rid=%s | method=%s | path=%s | user_id=%s",
        rid, request.method, request.url.path, user_id
    )

    try:
        response = await call_next(request)
    except Exception:
        ms = int((time.time() - start) * 1000)
        logger.exception(
            "req_fail | rid=%s | method=%s | path=%s | user_id=%s | ms=%s",
            rid, request.method, request.url.path, user_id, ms
        )
        raise

    ms = int((time.time() - start) * 1000)
    logger.info(
        "req_end | rid=%s | status=%s | ms=%s",
        rid, getattr(response, "status_code", None), ms
    )
    try:
        response.headers["x-request-id"] = rid
    except Exception:
        pass
    return response


class ChatRequest(BaseModel):
    conversation_id: Optional[str] = None
    message: str


class MessageOut(BaseModel):
    id: str
    role: str
    content: str
    created_at: str


class ConversationOut(BaseModel):
    id: str
    title: Optional[str]
    created_at: str


class ConversationUpdate(BaseModel):
    title: str


HAMTDAA_USER_NAMESPACE = uuid.UUID("8f5e1ae4-b1a4-4d0f-bb5b-7cc15f5d8bb4")


def normalize_user_id(raw_user_id: str) -> str:
    try:
        return str(uuid.UUID(raw_user_id))
    except ValueError:
        return str(uuid.uuid5(HAMTDAA_USER_NAMESPACE, raw_user_id))


def get_user_id(x_user_id: Optional[str]) -> str:
    if not x_user_id:
        raise HTTPException(status_code=400, detail="X-User-Id header алга байна.")
    return normalize_user_id(x_user_id)


def create_conversation(user_id: str, first_message: str) -> str:
    title = (first_message or "").strip().split("\n")[0][:60] or "Untitled chat"

    resp = (
        supabase.table("conversations")
        .insert({"user_id": user_id, "title": title})
        .execute()
    )
    if not resp.data:
        raise HTTPException(status_code=500, detail="Conversation үүсгэж чадсангүй.")
    return resp.data[0]["id"]


def insert_message(user_id: str, conversation_id: str, role: str, content: str) -> str:
    resp = (
        supabase.table("messages")
        .insert(
            {
                "user_id": user_id,
                "conversation_id": conversation_id,
                "role": role,
                "content": content,
            }
        )
        .execute()
    )
    if not resp.data:
        raise HTTPException(status_code=500, detail="Мессэж хадгалж чадсангүй.")
    return resp.data[0]["id"]


def ensure_conversation_owner(conversation_id: str, user_id: str) -> None:
    conv_resp = (
        supabase.table("conversations")
        .select("id,user_id")
        .eq("id", conversation_id)
        .single()
        .execute()
    )
    if not conv_resp.data or conv_resp.data["user_id"] != user_id:
        raise HTTPException(status_code=404, detail="Conversation олдсонгүй.")


@app.get("/health")
def health():
    return {"status": "ok"}


@app.get("/conversations", response_model=List[ConversationOut])
def list_conversations(x_user_id: Optional[str] = Header(None, alias="X-User-Id")):
    user_id = get_user_id(x_user_id)

    resp = (
        supabase.table("conversations")
        .select("*")
        .eq("user_id", user_id)
        .order("created_at", desc=True)
        .execute()
    )
    return resp.data or []


@app.get("/conversations/{conversation_id}/messages", response_model=List[MessageOut])
def get_messages(
    conversation_id: str,
    x_user_id: Optional[str] = Header(None, alias="X-User-Id"),
):
    user_id = get_user_id(x_user_id)
    ensure_conversation_owner(conversation_id, user_id)

    msg_resp = (
        supabase.table("messages")
        .select("*")
        .eq("conversation_id", conversation_id)
        .order("created_at")
        .execute()
    )
    return msg_resp.data or []


@app.patch("/conversations/{conv_id}")
def rename_conversation(
    conv_id: str,
    payload: ConversationUpdate,
    x_user_id: str = Header(..., alias="X-User-Id"),
):
    user_id = get_user_id(x_user_id)
    ensure_conversation_owner(conv_id, user_id)

    title = (payload.title or "").strip()
    if not title:
        raise HTTPException(status_code=400, detail="Хоосон гарчиг өгөх боломжгүй.")

    supabase.table("conversations").update(
        {"title": title}
    ).eq("id", conv_id).eq("user_id", user_id).execute()
    return {"ok": True}


@app.delete("/conversations/{conv_id}")
def delete_conversation(
    conv_id: str,
    x_user_id: str = Header(..., alias="X-User-Id"),
):
    user_id = get_user_id(x_user_id)
    ensure_conversation_owner(conv_id, user_id)

    supabase.table("messages").delete().eq("conversation_id", conv_id).eq("user_id", user_id).execute()
    supabase.table("conversations").delete().eq("id", conv_id).eq("user_id", user_id).execute()
    return {"ok": True}


@app.post("/chat")
def chat(
    req: ChatRequest,
    x_user_id: Optional[str] = Header(None, alias="X-User-Id"),
):
    user_id = get_user_id(x_user_id)
    message = (req.message or "").strip()

    logger.info(
        "/chat called | user_id=%s | has_conversation_id=%s",
        user_id,
        bool(req.conversation_id),
    )
    logger.info("user_message_len=%s", len(message))

    if not message:
        raise HTTPException(status_code=400, detail="Хоосон мессеж явуулах боломжгүй.")

    conversation_id = req.conversation_id
    if not conversation_id:
        conversation_id = create_conversation(user_id, message)
        logger.info("conversation_created | conversation_id=%s", conversation_id)
    else:
        ensure_conversation_owner(conversation_id, user_id)

    user_msg_id = insert_message(user_id, conversation_id, "user", message)

    try:
        logger.info("rag_answer_start")
        answer_text = engine.answer(message)
        logger.info("rag_answer_done | answer_len=%s", len(answer_text or ""))
    except Exception as e:
        logger.error("rag_answer_failed", exc_info=True)
        raise HTTPException(status_code=500, detail=f"RAG engine алдаа: {e}")

    assistant_msg_id = insert_message(user_id, conversation_id, "assistant", answer_text)

    now = time.strftime("%Y-%m-%dT%H:%M:%S")

    return {
        "conversation_id": conversation_id,
        "messages": [
            {
                "id": user_msg_id,
                "role": "user",
                "content": message,
                "created_at": now,
            },
            {
                "id": assistant_msg_id,
                "role": "assistant",
                "content": answer_text,
                "created_at": now,
            },
        ],
    }