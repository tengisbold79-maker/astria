"""
diagnose_parser.py — Parser яагаад заалт олохгүй байгааг ОНОШЛОНО

Ажиллуулах:
    python -m backend.ingest.diagnose_parser

Энэ нь data/raw доторх баримт бүрийг уншиж:
  1. Текст зөв гарч ирж байгаа эсэхийг шалгана (OCR/loader асуудал)
  2. Эхний мөрүүдийг ХЭВЛЭНЭ — ямар формат болохыг нүдээр харна
  3. Заалт хэдэн ширхэг олдсоныг, ямар горимоор олдсоныг харуулна
  4. Олдоогүй бол ЯАГААД болохыг таамаглаж хэлнэ

Гаралтыг хуулж явуулбал parser-ийг тухайн форматад тааруулж засна.
"""

import sys
import re
from pathlib import Path

# ── Импортыг уян хатан болгох: package болон standalone хоёуланд ──
try:
    from backend.ingest.document_parser import parse_document, _CLAUSE_LINE_RE
    from backend.ingest.loaders import load_any
    from backend.ingest.pdf_ocr import extract_pdf_text_with_ocr
    _STANDALONE = False
except ImportError:
    from document_parser import parse_document, _CLAUSE_LINE_RE
    _STANDALONE = True
    load_any = None
    extract_pdf_text_with_ocr = None


BASE_DIR = Path(__file__).resolve().parents[2] if not _STANDALONE else Path(".")
RAW_DIR = BASE_DIR / "data" / "raw"

# Заалт БАЙЖ БОЛОХ мөрийг илрүүлэх сул шалгуур (оношлогоонд л зориулав)
_LOOSE_NUM_RE = re.compile(r"^\s*\d+[\.\)]")


def diagnose_text(text: str, name: str):
    print(f"\n{'='*70}")
    print(f"БАРИМТ: {name}")
    print(f"{'='*70}")

    if not text or not text.strip():
        print("  [АСУУДАЛ] Текст ХООСОН байна.")
        print("  Шалтгаан: loader баримтыг уншиж чадаагүй, эсвэл скан PDF (OCR хэрэгтэй).")
        return

    lines = [l for l in text.split("\n") if l.strip()]
    print(f"  Текстийн урт: {len(text):,} тэмдэгт")
    print(f"  Хоосон биш мөрийн тоо: {len(lines):,}")

    if len(lines) <= 3 and len(text) > 2000:
        print("  [СЭРЭМЖЛҮҮЛЭГ] Урт текст ч мөр цөөн — мөр таслал алдагдсан байна.")
        print("                  INLINE горим ажиллах ёстой.")

    # Эхний 15 мөрийг хэвлэх — форматыг нүдээр харах
    print(f"\n  --- Эхний 15 мөр (формат харах) ---")
    for i, l in enumerate(lines[:15], 1):
        shown = l[:95] + ("..." if len(l) > 95 else "")
        # Заалт мэт харагдах мөрийг тэмдэглэнэ
        mark = ""
        if _CLAUSE_LINE_RE.match(l.strip()):
            mark = "  <-- заалт мэт"
        elif _LOOSE_NUM_RE.match(l):
            mark = "  <-- тоогоор эхэлсэн ч таарахгүй"
        print(f"  {i:2}| {shown}{mark}")

    # Parser ажиллуулах
    parsed = parse_document(text, doc_id=name, title=name)
    print(f"\n  --- Parser үр дүн ---")
    print(f"  Горим: {parsed.parse_mode}")
    print(f"  Олдсон гарчиг: {len(parsed.sections)}")
    print(f"  Олдсон заалт: {len(parsed.clauses)}")

    if parsed.clauses:
        nums = [c.number for c in parsed.clauses[:12]]
        print(f"  Заалтын дугаарууд: {nums}")
        first = parsed.clauses[0]
        print(f"  Эхний заалт [{first.number}]: {first.text[:80]}...")
        print(f"\n  [OK] Parser ажиллаж байна.")
    else:
        print(f"\n  [АСУУДАЛ] Заалт олдсонгүй. Боломжит шалтгаан:")
        # Тоогоор эхэлсэн мөр байгаа эсэхийг шалгах
        loose = [l for l in lines if _LOOSE_NUM_RE.match(l)]
        if loose:
            print(f"    - Тоогоор эхэлсэн {len(loose)} мөр байна, гэхдээ формат таарахгүй.")
            print(f"      Жишээ мөрүүд:")
            for l in loose[:5]:
                print(f"        > {l.strip()[:85]}")
            print(f"      => Эдгээр мөрүүдийг надад явуул, regex тааруулна.")
        else:
            print(f"    - Тоон дугаарлалт ОГТ байхгүй байна.")
            print(f"      Энэ баримт заалтын бүтэцгүй (чөлөөт текст) байж болно.")
            print(f"      Эсвэл заалт нь '1)' биш '(1)', 'а.', '§1' зэрэг өөр тэмдэгтэй.")


def main():
    if _STANDALONE or load_any is None:
        print("STANDALONE горим: sample_docs доторх .txt файлуудыг шалгана.\n")
        folder = Path("sample_docs")
        if not folder.is_dir():
            print(f"[ERROR] {folder} олдсонгүй.")
            return
        for p in sorted(folder.glob("*.txt")):
            diagnose_text(p.read_text(encoding="utf-8"), p.name)
        return

    if not RAW_DIR.is_dir():
        print(f"[ERROR] RAW_DIR олдсонгүй: {RAW_DIR}")
        return

    files = [p for p in sorted(RAW_DIR.iterdir())
             if p.is_file()
             and not p.name.startswith("~$")
             and p.suffix.lower().lstrip(".") in ["pdf", "docx", "pptx", "xlsx", "txt"]]

    print(f"RAW_DIR = {RAW_DIR}")
    print(f"Шалгах файл: {len(files)}")

    for p in files:
        try:
            text = load_any(str(p)) or ""
            if p.suffix.lower() == ".pdf" and len(text.strip()) < 200:
                print(f"\n[INFO] {p.name}: текст бага, OCR ажиллуулж байна...")
                text = extract_pdf_text_with_ocr(str(p)) or ""
            diagnose_text(text, p.name)
        except Exception as e:
            print(f"\n[ERROR] {p.name}: {e}")


if __name__ == "__main__":
    main()