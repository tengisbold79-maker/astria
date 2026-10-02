import os
import time
import uuid
import hashlib
import hmac
from typing import Optional, List
from contextlib import contextmanager

from fastapi import FastAPI, Header, HTTPException, Request, Depends
from fastapi.middleware.cors import CORSMiddleware
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials
from pydantic import BaseModel
from dotenv import load_dotenv
import psycopg2
from psycopg2.extras import RealDictCursor
import jwt as pyjwt
import bcrypt

from backend.rag.rag_engine import AstriaRAGEngine
from backend.core.logging_config import setup_logging, get_logger

setup_logging()
logger = get_logger("api")

load_dotenv()

# ── PostgreSQL ────────────────────────────────────────────────────
DATABASE_URL = os.getenv("DATABASE_URL", "postgresql://postgres:password@localhost:5432/astria")
JWT_SECRET = os.getenv("JWT_SECRET")
if not JWT_SECRET or len(JWT_SECRET) < 32:
    raise RuntimeError(
        "JWT_SECRET env хувьсагч дор хаяж 32 тэмдэгттэй байх ёстой. Үүсгэх: "
        'python -c "import secrets; print(secrets.token_urlsafe(48))"')

# X-User-Id header-ийг ЗӨВХӨН хөгжүүлэлтийн үед зөвшөөрнө
DEV_MODE = os.getenv("DEV_MODE", "false").lower() == "true"

@contextmanager
def get_db():
    conn = psycopg2.connect(DATABASE_URL)
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()

def db_fetch_one(query: str, params=None):
    with get_db() as conn:
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute(query, params)
            row = cur.fetchone()
            return dict(row) if row else None

def db_fetch_all(query: str, params=None):
    with get_db() as conn:
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute(query, params)
            return [dict(r) for r in cur.fetchall()]

def db_execute(query: str, params=None):
    with get_db() as conn:
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute(query, params)
            try:
                return dict(cur.fetchone())
            except Exception:
                return None

def _row_to_dict(row: dict) -> dict:
    """PostgreSQL datetime → ISO string хөрвүүлнэ."""
    r = dict(row)
    for k, v in r.items():
        if hasattr(v, "isoformat"):
            r[k] = v.isoformat()
        elif not isinstance(v, (str, int, float, bool, type(None))):
            r[k] = str(v)
    return r

engine = AstriaRAGEngine()

PERMISSION_LEVELS = ("basic", "finance", "admin")


def ensure_role_column():
    try:
        db_execute("ALTER TABLE users ADD COLUMN IF NOT EXISTS "
                   "access_level TEXT DEFAULT 'basic' RETURNING id")
    except Exception as e:
        logger.warning("role_column_failed | %s", e)


ensure_role_column()


def get_access_level(user_id: str) -> str:
    try:
        row = db_fetch_one("SELECT access_level FROM users WHERE id = %s", (user_id,))
    except Exception:
        return "basic"
    lvl = (row or {}).get("access_level") or "basic"
    return lvl if lvl in PERMISSION_LEVELS else "basic"
security = HTTPBearer(auto_error=False)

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


# ── Auth models ───────────────────────────────────────────────────
class RegisterRequest(BaseModel):
    email: str
    password: str
    name: Optional[str] = None

class LoginRequest(BaseModel):
    email: str
    password: str


# ── JWT Auth ─────────────────────────────────────────────────────
def create_token(user_id: str) -> str:
    return pyjwt.encode(
        {"user_id": user_id, "exp": time.time() + 86400 * 30},
        JWT_SECRET, algorithm="HS256"
    )

def verify_token(token: str) -> str:
    try:
        data = pyjwt.decode(token, JWT_SECRET, algorithms=["HS256"])
        return data["user_id"]
    except Exception:
        raise HTTPException(status_code=401, detail="Token хүчингүй байна.")

def get_user_id(
    x_user_id: Optional[str] = Header(None, alias="X-User-Id"),
    credentials: Optional[HTTPAuthorizationCredentials] = Depends(security)
) -> str:
    if credentials and credentials.credentials:
        return verify_token(credentials.credentials)
    # X-User-Id-д итгэвэл дурын хүн өөр хэрэглэгчийн UUID тавьж түүний бүх
    # харилцан яриаг унших боломжтой болно. Зөвхөн DEV_MODE=true үед.
    if DEV_MODE and x_user_id:
        try:
            return str(uuid.UUID(x_user_id))
        except ValueError:
            ns = uuid.UUID("8f5e1ae4-b1a4-4d0f-bb5b-7cc15f5d8bb4")
            return str(uuid.uuid5(ns, x_user_id))
    raise HTTPException(status_code=401, detail="Нэвтрэх шаардлагатай.")

def hash_password(p: str) -> str:
    return bcrypt.hashpw(p.encode(), bcrypt.gensalt()).decode()

def _is_bcrypt(h: str) -> bool:
    return isinstance(h, str) and h.startswith(("$2a$", "$2b$", "$2y$"))

def verify_password(p: str, h: str) -> bool:
    """bcrypt-ээр шалгана. Хуучин SHA-256 hash-тай хэрэглэгчийг ч хүлээж
    авна — login дээр автоматаар bcrypt рүү шинэчлэгдэнэ."""
    if _is_bcrypt(h):
        try:
            return bcrypt.checkpw(p.encode(), h.encode())
        except ValueError:
            return False
    return hmac.compare_digest(hashlib.sha256(p.encode()).hexdigest(), h)


def create_conversation(user_id: str, first_message: str) -> str:
    title = (first_message or "").strip().split("\n")[0][:60] or "Untitled chat"
    row = db_execute(
        "INSERT INTO conversations (user_id, title) VALUES (%s, %s) RETURNING id",
        (user_id, title)
    )
    if not row:
        raise HTTPException(status_code=500, detail="Conversation үүсгэж чадсангүй.")
    return str(row["id"])


def insert_message(user_id: str, conversation_id: str, role: str, content: str) -> str:
    row = db_execute(
        "INSERT INTO messages (user_id, conversation_id, role, content) VALUES (%s, %s, %s, %s) RETURNING id",
        (user_id, conversation_id, role, content)
    )
    if not row:
        raise HTTPException(status_code=500, detail="Мессэж хадгалж чадсангүй.")
    return str(row["id"])


def ensure_conversation_owner(conversation_id: str, user_id: str) -> None:
    row = db_fetch_one(
        "SELECT id, user_id FROM conversations WHERE id = %s",
        (conversation_id,)
    )
    if not row or str(row["user_id"]) != str(user_id):
        raise HTTPException(status_code=404, detail="Conversation олдсонгүй.")


@app.get("/health")
def health():
    return {"status": "ok"}


@app.get("/conversations", response_model=List[ConversationOut])
def list_conversations(user_id: str = Depends(get_user_id)):
    rows = db_fetch_all(
        "SELECT * FROM conversations WHERE user_id = %s ORDER BY created_at DESC",
        (user_id,)
    )
    return [_row_to_dict(r) for r in rows]


@app.get("/conversations/{conversation_id}/messages", response_model=List[MessageOut])
def get_messages(
    conversation_id: str,
    user_id: str = Depends(get_user_id),
):
    ensure_conversation_owner(conversation_id, user_id)
    rows = db_fetch_all(
        "SELECT * FROM messages WHERE conversation_id = %s ORDER BY created_at ASC",
        (conversation_id,)
    )
    return [_row_to_dict(r) for r in rows]


@app.patch("/conversations/{conv_id}")
def rename_conversation(
    conv_id: str,
    payload: ConversationUpdate,
    user_id: str = Depends(get_user_id),
):
    ensure_conversation_owner(conv_id, user_id)
    title = (payload.title or "").strip()
    if not title:
        raise HTTPException(status_code=400, detail="Хоосон гарчиг өгөх боломжгүй.")
    db_execute(
        "UPDATE conversations SET title = %s WHERE id = %s AND user_id = %s",
        (title, conv_id, user_id)
    )
    return {"ok": True}


@app.delete("/conversations/{conv_id}")
def delete_conversation(
    conv_id: str,
    user_id: str = Depends(get_user_id),
):
    ensure_conversation_owner(conv_id, user_id)
    db_execute("DELETE FROM messages WHERE conversation_id = %s AND user_id = %s", (conv_id, user_id))
    db_execute("DELETE FROM conversations WHERE id = %s AND user_id = %s", (conv_id, user_id))
    return {"ok": True}


# ── Auth endpoints ────────────────────────────────────────────────
@app.post("/auth/register")
def register(req: RegisterRequest):
    if len(req.password or "") < 8:
        raise HTTPException(status_code=400, detail="Нууц үг дор хаяж 8 тэмдэгт байх ёстой.")
    existing = db_fetch_one("SELECT id FROM users WHERE email = %s", (req.email,))
    if existing:
        raise HTTPException(status_code=400, detail="И-мэйл бүртгэлтэй байна.")
    row = db_execute(
        "INSERT INTO users (email, password_hash, name) VALUES (%s, %s, %s) RETURNING id",
        (req.email, hash_password(req.password), req.name or "")
    )
    return {"token": create_token(str(row["id"])), "user_id": str(row["id"])}

@app.post("/auth/login")
def login(req: LoginRequest):
    user = db_fetch_one("SELECT id, password_hash FROM users WHERE email = %s", (req.email,))
    if not user or not verify_password(req.password, user["password_hash"]):
        raise HTTPException(status_code=401, detail="И-мэйл эсвэл нууц үг буруу байна.")

    # Хуучин SHA-256 hash-ийг чимээгүйхэн bcrypt рүү шилжүүлнэ
    if not _is_bcrypt(user["password_hash"]):
        db_execute("UPDATE users SET password_hash = %s WHERE id = %s RETURNING id",
                   (hash_password(req.password), user["id"]))

    return {"token": create_token(str(user["id"])), "user_id": str(user["id"])}


@app.post("/chat")
def chat(
    req: ChatRequest,
    user_id: str = Depends(get_user_id),
):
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
        answer_text = engine.answer(message, access_level=get_access_level(user_id))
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

import datetime as _dt


def _graph_driver():
    from neo4j import GraphDatabase
    from backend.core.config import NEO4J_URI, NEO4J_USER, NEO4J_PASSWORD
    return GraphDatabase.driver(NEO4J_URI, auth=(NEO4J_USER, NEO4J_PASSWORD))


def _q(cypher: str, **params):
    drv = _graph_driver()
    try:
        with drv.session() as s:
            return s.run(cypher, **params).data()
    except Exception as e:
        logger.warning("graph_query_failed | %s", e)
        return []
    finally:
        try:
            drv.close()
        except Exception:
            pass


@app.get("/dashboard/summary")
def dashboard_summary(user_id: str = Depends(get_user_id)):
    rows = _q("""
        OPTIONAL MATCH (ct:Contract)
        WITH count(ct) AS contracts
        OPTIONAL MATCH (ob:Obligation)
        WITH contracts, count(ob) AS obligations
        OPTIONAL MATCH (c2:Contract) WHERE c2.end_date IS NOT NULL
          AND duration.inDays(date(), date(c2.end_date)).days >= 0
          AND duration.inDays(date(), date(c2.end_date)).days <= 30
        WITH contracts, obligations, count(c2) AS soon
        OPTIONAL MATCH (c3:Contract) WHERE c3.end_date IS NOT NULL
          AND duration.inDays(date(), date(c3.end_date)).days < 0
        RETURN contracts, obligations, soon, count(c3) AS overdue
    """)
    r = rows[0] if rows else {}
    total = (r.get("soon") or 0) + (r.get("overdue") or 0)
    base = r.get("contracts") or 0
    on_time = max(base - (r.get("overdue") or 0), 0)
    pct = round(on_time / base * 100) if base else 0
    return {
        "contracts": r.get("contracts") or 0,
        "obligations": r.get("obligations") or 0,
        "due_soon": r.get("soon") or 0,
        "overdue": r.get("overdue") or 0,
        "on_time_pct": pct,
        "attention": total,
    }


@app.get("/dashboard/deadlines")
def dashboard_deadlines(days: int = 45, user_id: str = Depends(get_user_id)):
    return _q("""
        MATCH (d:Doc)-[:DESCRIBES]->(ct:Contract)
        WHERE ct.end_date IS NOT NULL
        OPTIONAL MATCH (p:Party)-[:SUPPLIES]->(ct)
        OPTIONAL MATCH (ct)-[:HAS_OBLIGATION]->(ob:Obligation)
        WITH d, ct, p, ob,
             duration.inDays(date(), date(ct.end_date)).days AS left
        WHERE left <= $days
        RETURN coalesce(ct.contract_no, ct.subject, d.doc_id) AS contract,
               coalesce(p.name, '—') AS party,
               coalesce(ob.action, ct.subject, 'Гэрээ дуусах') AS task,
               coalesce(ob.clause, '') AS clause,
               ct.end_date AS due, left AS days_left,
               coalesce(ob.actor, '—') AS owner,
               coalesce(d.title, d.doc_id) AS source
        ORDER BY left LIMIT 25
    """, days=days)


@app.get("/contracts")
def contracts_list(user_id: str = Depends(get_user_id)):
    money = get_access_level(user_id) in ("finance", "admin")
    rows = _q("""
        MATCH (d:Doc)-[:DESCRIBES]->(ct:Contract)
        OPTIONAL MATCH (p:Party)-[:SUPPLIES]->(ct)
        OPTIONAL MATCH (ct)-[:HAS_OBLIGATION]->(ob:Obligation)
        WITH d, ct, p, count(ob) AS obligations
        RETURN coalesce(ct.contract_no, d.doc_id) AS code,
               coalesce(ct.subject, d.title) AS title,
               coalesce(p.name, '—') AS party,
               ct.amount AS amount, ct.currency AS currency,
               ct.end_date AS end_date, obligations,
               coalesce(d.title, d.doc_id) AS source,
               CASE WHEN ct.end_date IS NULL THEN 'unknown'
                    WHEN duration.inDays(date(), date(ct.end_date)).days < 0
                        THEN 'expired'
                    WHEN duration.inDays(date(), date(ct.end_date)).days <= 30
                        THEN 'soon' ELSE 'active' END AS status
        ORDER BY coalesce(ct.end_date, '9999') LIMIT 60
    """)
    if not money:
        for r in rows:
            r["amount"] = None
    return rows


@app.get("/contracts/graph")
def contract_graph(code: str = "", user_id: str = Depends(get_user_id)):
    return _q("""
        MATCH (d:Doc)-[:DESCRIBES]->(ct:Contract)
        WHERE $code = '' OR coalesce(ct.contract_no,'') CONTAINS $code
        WITH d, ct LIMIT 1
        OPTIONAL MATCH (p:Party)-[:SUPPLIES]->(ct)
        OPTIONAL MATCH (ct)-[:HAS_OBLIGATION]->(ob:Obligation)
        OPTIONAL MATCH (d)-[:REFERENCES_DOC]->(ref:DocRef)
        RETURN coalesce(ct.contract_no, d.doc_id) AS contract,
               coalesce(ct.subject, d.title) AS subject,
               ct.amount AS amount, ct.currency AS currency,
               ct.start_date AS start_date, ct.end_date AS end_date,
               collect(DISTINCT p.name) AS parties,
               collect(DISTINCT {clause: ob.clause, kind: ob.kind,
                                 action: ob.action})[0..6] AS obligations,
               collect(DISTINCT ref.code)[0..6] AS refs
    """, code=code)


@app.get("/changes")
def changes_list(user_id: str = Depends(get_user_id)):
    return _q("""
        MATCH (a:Doc)-[r:AMENDS]->(b:Doc)
        OPTIONAL MATCH (a)-[:HAS_CLAUSE]->(ac:Clause)-[m:MODIFIES]->(bc:Clause)
        WITH a, b, r,
             collect({clause: bc.number, summary: m.summary,
                      old: m.old_text, new: m.new_text,
                      material: m.material}) AS diffs
        RETURN coalesce(a.title, a.doc_id) AS amendment,
               coalesce(b.title, b.doc_id) AS base,
               a.doc_id AS amendment_id, b.doc_id AS base_id,
               r.changed_clauses AS n, r.material AS material,
               diffs
        ORDER BY r.material DESC, r.changed_clauses DESC LIMIT 25
    """)


@app.get("/changes/impact")
def change_impact(doc_id: str, user_id: str = Depends(get_user_id)):
    return _q("""
        MATCH (d:Doc {doc_id: $id})-[:HAS_CLAUSE]->(c:Clause)-[:HAS_CONCEPT]->(k:Concept)
        MATCH (other:Clause)-[:HAS_CONCEPT]->(k)
        WHERE other.doc_id <> $id
        MATCH (od:Doc)-[:HAS_CLAUSE]->(other)
        WITH od, count(DISTINCT k) AS shared,
             collect(DISTINCT k.name)[0..4] AS concepts
        WHERE shared >= 2
        RETURN coalesce(od.title, od.doc_id) AS title,
               coalesce(od.doc_type, 'other') AS doc_type,
               shared, concepts
        ORDER BY shared DESC LIMIT 12
    """, id=doc_id)


@app.get("/risks")
def risks(user_id: str = Depends(get_user_id)):
    money = get_access_level(user_id) in ("finance", "admin")
    rows = _q("""
        MATCH (ct:Contract)-[:HAS_OBLIGATION]->(ob:Obligation)
        WHERE ob.penalty_pct IS NOT NULL
        MATCH (d:Doc)-[:DESCRIBES]->(ct)
        OPTIONAL MATCH (p:Party)-[:SUPPLIES]->(ct)
        RETURN coalesce(p.name, '—') AS party,
               coalesce(ct.contract_no, d.doc_id) AS contract,
               ob.clause AS clause, ob.penalty_pct AS pct,
               ct.amount AS amount,
               coalesce(d.title, d.doc_id) AS source
        ORDER BY ob.penalty_pct DESC LIMIT 20
    """)
    for r in rows:
        r["per_day"] = (r["amount"] * r["pct"] / 100.0) if (
            money and r.get("amount") and r.get("pct")) else None
        if not money:
            r["amount"] = None
    return rows


@app.get("/obligations")
def obligations_list(user_id: str = Depends(get_user_id)):
    rows = _q("""
        MATCH (d:Doc)-[:HAS_CLAUSE]->(cl:Clause)-[:CREATES]->(ob:Obligation)
        OPTIONAL MATCH (ct:Contract)-[:HAS_OBLIGATION]->(ob)
        OPTIONAL MATCH (p:Party)-[:SUPPLIES]->(ct)
        RETURN coalesce(ct.contract_no, d.doc_id) AS contract,
               coalesce(ob.action, 'Үүрэг') AS task,
               ob.kind AS kind, ob.clause AS clause,
               coalesce(ob.actor, coalesce(p.name, '—')) AS owner,
               ob.due_text AS due_text, ob.due_days AS due_days,
               ob.critical AS critical,
               ct.end_date AS contract_end,
               coalesce(d.title, d.doc_id) AS source
        ORDER BY ob.critical DESC, coalesce(ct.end_date, '9999'), ob.clause
        LIMIT 200
    """)
    today = _dt.date.today()
    for r in rows:
        end = r.get("contract_end")
        left = None
        if end:
            try:
                left = (_dt.date.fromisoformat(end) - today).days
            except ValueError:
                left = None
        r["days_left"] = left
        r["status"] = ("overdue" if left is not None and left < 0
                       else "due_soon" if left is not None and left <= 30
                       else "planned" if left is None
                       else "on_track")
    return rows


@app.get("/compliance")
def compliance(user_id: str = Depends(get_user_id)):
    rows = obligations_list(user_id)
    total = len(rows)
    counts = {"on_track": 0, "due_soon": 0, "overdue": 0, "planned": 0}
    for r in rows:
        counts[r["status"]] = counts.get(r["status"], 0) + 1

    checks = []
    for r in rows[:80]:
        st = r["status"]
        checks.append({
            "title": r["task"][:90],
            "contract": r["contract"],
            "clause": r["clause"],
            "kind": r["kind"],
            "owner": r["owner"],
            "note": (r.get("due_text") or "")[:80],
            "state": ("violated" if st == "overdue"
                      else "incomplete" if st == "due_soon"
                      else "compliant" if st == "on_track" else "unknown"),
        })

    ok = counts["on_track"]
    pct = round(ok / total * 100) if total else 0
    return {
        "total": total, "compliant": ok,
        "incomplete": counts["due_soon"], "violated": counts["overdue"],
        "unknown": counts["planned"], "pct": pct, "checks": checks,
    }


@app.get("/risks/summary")
def risks_summary(user_id: str = Depends(get_user_id)):
    allow_money = get_access_level(user_id) in ("finance", "admin")
    rows = _q("""
        MATCH (ct:Contract)-[:HAS_OBLIGATION]->(ob:Obligation)
        MATCH (d:Doc)-[:DESCRIBES]->(ct)
        OPTIONAL MATCH (p:Party)-[:SUPPLIES]->(ct)
        RETURN coalesce(p.name, '—') AS party,
               coalesce(ct.contract_no, d.doc_id) AS contract,
               ob.clause AS clause, ob.kind AS kind,
               coalesce(ob.action, '') AS action,
               ob.penalty_pct AS pct, ob.critical AS critical,
               ct.amount AS amount, ct.end_date AS end_date,
               coalesce(d.title, d.doc_id) AS source
        LIMIT 300
    """)

    today = _dt.date.today()
    out = []
    for r in rows:
        left = None
        if r.get("end_date"):
            try:
                left = (_dt.date.fromisoformat(r["end_date"]) - today).days
            except ValueError:
                left = None

        kind = r.get("kind") or "other"
        if r.get("pct"):
            rtype, label = "penalty", "Төлбөрийн зөрчил"
        elif kind == "renewal":
            rtype, label = "renewal", "Гэрээний хугацаа"
        elif kind == "delivery":
            rtype, label = "delivery", "Нийлүүлэлт дутуу"
        elif kind in ("compliance", "reporting"):
            rtype, label = "compliance", "Compliance"
        elif left is not None and left < 0:
            rtype, label = "deadline", "Хугацаа хэтрэх"
        else:
            rtype, label = "other", "Бусад"

        sev = "low"
        if r.get("pct") and r["pct"] >= 0.3:
            sev = "high"
        elif left is not None and left < 0:
            sev = "high"
        elif r.get("critical") or (left is not None and left <= 30):
            sev = "mid"

        impact = None
        if allow_money and r.get("pct") and r.get("amount"):
            impact = r["amount"] * r["pct"] / 100.0

        out.append({
            "party": r["party"], "contract": r["contract"], "clause": r["clause"],
            "type": rtype, "label": label, "severity": sev,
            "note": (r.get("action") or "")[:90],
            "pct": r.get("pct"), "days_left": left,
            "impact_per_day": impact, "source": r["source"],
        })

    order = {"high": 0, "mid": 1, "low": 2}
    out.sort(key=lambda x: (order[x["severity"]], x["days_left"] if x["days_left"] is not None else 9999))

    by_type = {}
    for r in out:
        by_type[r["label"]] = by_type.get(r["label"], 0) + 1

    return {
        "total": len(out),
        "high": sum(1 for r in out if r["severity"] == "high"),
        "mid": sum(1 for r in out if r["severity"] == "mid"),
        "low": sum(1 for r in out if r["severity"] == "low"),
        "by_type": [{"label": k, "count": v} for k, v in
                    sorted(by_type.items(), key=lambda kv: -kv[1])],
        "items": out[:60],
    }