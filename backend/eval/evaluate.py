

import os
import sys
import json
import time
import argparse
from pathlib import Path
from typing import List, Dict, Any

BASE_DIR = Path(__file__).resolve().parents[2]
QUESTIONS_PATH = BASE_DIR / "backend" / "eval" / "eval_questions.json"
RESULTS_DIR = BASE_DIR / "eval_results"


def load_questions() -> List[Dict[str, Any]]:
    if not QUESTIONS_PATH.exists():
        print(f"[ERROR] Асуултын багц олдсонгүй: {QUESTIONS_PATH}")
        print("        eval_questions.json файлыг үүсгэнэ үү (жишээ загвар өгсөн).")
        sys.exit(1)
    with open(QUESTIONS_PATH, encoding="utf-8") as f:
        return json.load(f)


def _norm_doc(s: str) -> str:
    """Файлын нэрийг харьцуулахад тохируулна."""
    s = (s or "").lower()
    for ext in [".docx", ".pdf", ".txt", ".pptx", ".xlsx"]:
        s = s.replace(ext, "")
    return " ".join(s.split())


def _doc_matches(expected: str, actual: str) -> bool:
    e, a = _norm_doc(expected), _norm_doc(actual)
    return e in a or a in e


def evaluate_one(engine, q: Dict[str, Any]) -> Dict[str, Any]:
    question = q["question"]
    exp_doc = q.get("expected_doc", "")
    exp_clauses = set(q.get("expected_clauses", []))

    t0 = time.time()
    try:
        rows = engine.retrieve(question)
    except Exception as e:
        return {
            "question": question, "error": str(e),
            "doc_hit": False, "clause_hit": False,
            "precision": 0.0, "mrr": 0.0, "ms": 0,
        }
    ms = int((time.time() - t0) * 1000)

    got_docs = [r.get("title") or r.get("doc_id") or "" for r in rows]
    got_clauses = [(r.get("title") or "", r.get("clause") or "") for r in rows]

    # 1. Зөв баримт олдсон уу
    doc_hit = any(_doc_matches(exp_doc, d) for d in got_docs) if exp_doc else False

    # 2. Зөв заалт олдсон уу + хэддүгээрт
    clause_hit = False
    rank = 0
    hit_count = 0
    clause_rows = 0
    for i, (title, clause) in enumerate(got_clauses, start=1):
        if not clause:
            continue
        clause_rows += 1
        if clause in exp_clauses and (not exp_doc or _doc_matches(exp_doc, title)):
            hit_count += 1
            if not clause_hit:
                clause_hit = True
                rank = i

    precision = hit_count / clause_rows if clause_rows else 0.0
    mrr = 1.0 / rank if rank else 0.0

    return {
        "question": question,
        "expected_doc": exp_doc,
        "expected_clauses": sorted(exp_clauses),
        "got_clauses": [f"{c}" for _, c in got_clauses if c][:8],
        "doc_hit": doc_hit,
        "clause_hit": clause_hit,
        "precision": round(precision, 3),
        "mrr": round(mrr, 3),
        "ms": ms,
    }


def run(limit: int = 0) -> Dict[str, Any]:
    from backend.rag.rag_engine import AstriaRAGEngine

    questions = load_questions()
    if limit:
        questions = questions[:limit]

    print(f"Асуулт: {len(questions)}\n" + "=" * 68)
    engine = AstriaRAGEngine()

    results = []
    for i, q in enumerate(questions, 1):
        r = evaluate_one(engine, q)
        results.append(r)

        mark = "OK " if r["clause_hit"] else ("~  " if r["doc_hit"] else "MISS")
        print(f"[{mark}] {i:2}. {r['question'][:52]}")
        if not r["clause_hit"]:
            print(f"        хүлээсэн: {r['expected_clauses']}")
            print(f"        олдсон  : {r['got_clauses'][:6]}")

    n = len(results)
    summary = {
        "n": n,
        "doc_hit_rate": round(sum(r["doc_hit"] for r in results) / n, 3) if n else 0,
        "clause_hit_rate": round(sum(r["clause_hit"] for r in results) / n, 3) if n else 0,
        "avg_precision": round(sum(r["precision"] for r in results) / n, 3) if n else 0,
        "mrr": round(sum(r["mrr"] for r in results) / n, 3) if n else 0,
        "avg_ms": int(sum(r["ms"] for r in results) / n) if n else 0,
    }

    print("\n" + "=" * 68)
    print("ДҮН")
    print("=" * 68)
    print(f"  Зөв баримт олсон  : {summary['doc_hit_rate']:.0%}")
    print(f"  Зөв заалт олсон   : {summary['clause_hit_rate']:.0%}   <- ГОЛ ҮЗҮҮЛЭЛТ")
    print(f"  Нарийвчлал        : {summary['avg_precision']:.0%}")
    print(f"  MRR (эрэмбэ)      : {summary['mrr']:.2f}")
    print(f"  Дундаж хугацаа    : {summary['avg_ms']} ms")

    rate = summary["clause_hit_rate"]
    print()
    if rate >= 0.8:
        print("  Сайн түвшин. Байгууллагад үзүүлж болно.")
    elif rate >= 0.6:
        print("  Дунд түвшин. Ашиглаж болно ч сайжруулах зай бий.")
    else:
        print("  СУЛ. Байгууллагад үзүүлэхээс өмнө шалтгааныг олох хэрэгтэй.")
        print("  Шалгах зүйлс: parser заалт зөв гаргасан уу, Concept холбоос")
        print("  хангалттай юу, doc_hint буруу баримт сонгож байна уу.")

    return {"summary": summary, "results": results}


def save(data: Dict[str, Any], name: str):
    RESULTS_DIR.mkdir(exist_ok=True)
    path = RESULTS_DIR / f"{name}.json"
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    print(f"\nХадгаллаа: {path}")


def compare(data: Dict[str, Any], name: str):
    path = RESULTS_DIR / f"{name}.json"
    if not path.exists():
        print(f"\n[WARN] Харьцуулах файл олдсонгүй: {path}")
        return
    with open(path, encoding="utf-8") as f:
        old = json.load(f)

    o, n = old["summary"], data["summary"]
    print("\n" + "=" * 68)
    print(f"ХАРЬЦУУЛАЛТ ({name} -> одоо)")
    print("=" * 68)
    for key, label in [
        ("clause_hit_rate", "Зөв заалт"),
        ("doc_hit_rate", "Зөв баримт"),
        ("avg_precision", "Нарийвчлал"),
        ("mrr", "MRR"),
    ]:
        diff = n[key] - o[key]
        arrow = "up" if diff > 0.001 else ("DOWN" if diff < -0.001 else "same")
        print(f"  {label:12} {o[key]:.0%} -> {n[key]:.0%}  ({diff:+.1%}) {arrow}")

    # Аль асуулт мууджээ
    old_map = {r["question"]: r for r in old["results"]}
    worse = [
        r["question"] for r in data["results"]
        if old_map.get(r["question"], {}).get("clause_hit") and not r["clause_hit"]
    ]
    if worse:
        print(f"\n  МУУДСАН асуултууд ({len(worse)}):")
        for q in worse[:5]:
            print(f"    - {q[:58]}")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--quick", action="store_true", help="эхний 10 асуулт")
    ap.add_argument("--save", type=str, help="үр дүнг энэ нэрээр хадгална")
    ap.add_argument("--compare", type=str, help="өмнөх үр дүнтэй харьцуулна")
    args = ap.parse_args()

    data = run(limit=10 if args.quick else 0)
    if args.compare:
        compare(data, args.compare)
    if args.save:
        save(data, args.save)