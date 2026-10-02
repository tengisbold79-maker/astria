"""
dump_clauses.py — Систем ямар дугаар ҮҮСГЭЖ байгааг харуулна

ЗОРИЛГО:
Eval-ийн үр дүн "зөв заалт 7%" гэж гарсан нь систем Word дээр
БОДИТООР харагддагаас ӨӨР дугаар үүсгэж байгааг харуулж байна.
Жишээ: Word дээр "4.1.1" гэж харагддаг заалтыг систем "2.1.1.3"
гэж дугаарлаж байна.

Энэ скрипт нэг баримтын бүх заалтыг дугаар + текстийн эхлэлтэй
хамт хэвлэнэ. Та тэр баримтыг Word дээр ЗЭРЭГЦҮҮЛЖ нээгээд,
дугаарууд таарч байгаа эсэхийг НҮДЭЭР шалгана.

АЖИЛЛУУЛАХ:
    python -m backend.ingest.dump_clauses
    python -m backend.ingest.dump_clauses --file "28. L1-POL-24"
    python -m backend.ingest.dump_clauses --limit 40
"""

import argparse
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parents[2]
RAW_DIR = BASE_DIR / "data" / "raw"


def dump(path: Path, limit: int = 30):
    from backend.ingest.loaders import load_any
    from backend.ingest.document_parser import parse_document

    print("\n" + "=" * 74)
    print(f"БАРИМТ: {path.name}")
    print("=" * 74)

    text = load_any(str(path)) or ""
    if not text.strip():
        print("  [АСУУДАЛ] Текст хоосон.")
        return

    parsed = parse_document(text, doc_id=path.name, title=path.name)
    print(f"  Горим: {parsed.parse_mode} | Заалт: {len(parsed.clauses)}")
    print(f"  Гарчиг: {len(parsed.sections)}")
    print()
    print("  СИСТЕМИЙН ҮҮСГЭСЭН ДУГААР | ЗААЛТЫН ТЕКСТ")
    print("  " + "-" * 70)

    for c in parsed.clauses[:limit]:
        preview = " ".join(c.text.split())[:56]
        print(f"  {c.number:<12} | {preview}")

    if len(parsed.clauses) > limit:
        print(f"  ... өөр {len(parsed.clauses) - limit} заалт "
              f"(--limit {len(parsed.clauses)} гэвэл бүгдийг харна)")

    print()
    print("  >>> ЭНЭ БАРИМТЫГ WORD ДЭЭР НЭЭГЭЭД дугаарууд таарч байгаа эсэхийг")
    print("  >>> шалгана уу. Таарахгүй бол ямар дугаартай байгааг хэлнэ үү.")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--file", type=str, default="",
                    help="файлын нэрийн хэсэг (жишээ: '28. L1-POL-24')")
    ap.add_argument("--limit", type=int, default=30, help="хэвлэх заалтын тоо")
    args = ap.parse_args()

    if not RAW_DIR.is_dir():
        print(f"[ERROR] RAW_DIR олдсонгүй: {RAW_DIR}")
        return

    files = [
        p for p in sorted(RAW_DIR.iterdir())
        if p.is_file() and not p.name.startswith("~$")
        and p.suffix.lower().lstrip(".") in ["pdf", "docx", "txt"]
    ]

    if args.file:
        files = [p for p in files if args.file.lower() in p.name.lower()]
        if not files:
            print(f"[ERROR] '{args.file}' тохирох файл олдсонгүй.")
            return
    else:
        # Файл заагаагүй бол зөвхөн эхний 2-ыг харуулна — гаралт хэт урт болохгүй
        files = files[:2]
        print("(Файл заагаагүй тул эхний 2 баримтыг харуулж байна.")
        print(" Тодорхой файл: --file '28. L1-POL-24')")

    for p in files:
        try:
            dump(p, limit=args.limit)
        except Exception as e:
            print(f"\n[ERROR] {p.name}: {e}")


if __name__ == "__main__":
    main()