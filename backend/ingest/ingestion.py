# backend/ingest/ingestion.py

import os
import uuid
from datetime import datetime
from dataclasses import dataclass

RAW_DIR = "data/raw"

os.makedirs(RAW_DIR, exist_ok=True)

@dataclass
class FileMeta:
    doc_id: str
    path: str
    title: str
    doc_type: str
    created_at: str
    version: str

def detect_doc_type(filename: str) -> str:
    name = filename.lower()
    if "policy" in name or "журам" in name:
        return "policy"
    if "guideline" in name:
        return "guideline"
    if "contract" in name or "гэрээ" in name:
        return "contract"
    return "other"

def save_uploaded_file(uploaded_file) -> FileMeta:
    today = datetime.now().strftime("%Y-%m-%d")
    ext = os.path.splitext(uploaded_file.name)[1]
    doc_id = str(uuid.uuid4())[:8]

    filename = f"{today}_{doc_id}{ext}"
    path = os.path.join(RAW_DIR, filename)

    with open(path, "wb") as f:
        f.write(uploaded_file.getbuffer())

    title = uploaded_file.name
    doc_type = detect_doc_type(uploaded_file.name)

    meta = FileMeta(
        doc_id=doc_id,
        path=path,
        title=title,
        doc_type=doc_type,
        created_at=today,
        version="v1",
    )
    return meta
