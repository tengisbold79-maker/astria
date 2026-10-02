import sys
import time
import openpyxl
import argparse


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--in", dest="inp", default="gold.xlsx")
    ap.add_argument("--out", dest="out", default="gold_results.xlsx")
    ap.add_argument("--paraphrase", action="store_true")
    args = ap.parse_args()

    from backend.rag.rag_engine import AstriaRAGEngine

    wb = openpyxl.load_workbook(args.inp)
    ws = wb["Gold set"]
    header = {c.value: c.column_letter for c in ws[1]}

    q_col = header["question_paraphrase"] if args.paraphrase else header["question"]
    a_col = header["actual_answer"]

    engine = AstriaRAGEngine()

    n = 0
    unanswerable_leaked = 0
    for row in ws.iter_rows(min_row=2):
        qid = row[0].value
        if not qid:
            continue
        q = ws[f"{q_col}{row[0].row}"].value
        if not q:
            continue

        t0 = time.time()
        try:
            ans = engine.answer(q)
        except Exception as e:
            ans = f"[ERROR] {e}"
        ms = int((time.time() - t0) * 1000)

        ws[f"{a_col}{row[0].row}"] = ans
        n += 1

        route = ws[f"{header['route']}{row[0].row}"].value
        etype = ws[f"{header['type']}{row[0].row}"].value
        if etype == "unanswerable" and "Эх сурвалж" in (ans or ""):
            unanswerable_leaked += 1

        print(f"[{n:2}] {qid:4} {ms:5}ms | {q[:50]}")
        print(f"      -> {(ans or '')[:120].replace(chr(10), ' ')}")

    wb.save(args.out)
    print(f"\n{n} мөр бөглөгдлөө -> {args.out}")
    if unanswerable_leaked:
        print(f"АНХААР: unanswerable {unanswerable_leaked} асуултад эх сурвалж хэвээр гарсан")
    print("K (retrieved_doc_ok), L (faithful) баганыг гараар бөглөнө үү.")


if __name__ == "__main__":
    main()