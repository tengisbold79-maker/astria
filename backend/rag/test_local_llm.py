"""
test_local_llm.py — Локал загварын серверийг шалгах

Ажиллуулах:
    python -m backend.rag.test_local_llm

Astria-г локал горим руу шилжүүлэхээс ӨМНӨ энэ 4 шалгалтыг давах ёстой.
Аль нэг нь унавал шалтгааныг тодорхой хэлнэ.

Шалгах зүйлс:
  1. Сервер ажиллаж байна уу
  2. Chat загвар МОНГОЛ хэл дээр хариулж чадах уу
  3. Chat загвар JSON форматыг ДАГАЖ чадах уу (concept_miner-т чухал)
  4. Embedding загвар ажиллаж, ХЭДЭН хэмжээст вектор гаргаж байна вэ
"""

import os
import sys
import time
import json
import logging

logging.basicConfig(level=logging.WARNING)


def _strip_think(text: str) -> str:
    """Reasoning загварын <think>...</think> блокыг арилгана.

    Qwen3 бодох явцаа <think> дотор бичдэг. Түүнийг арилгахгүй бол
    жинхэнэ хариулт олдохгүй, JSON парс ч унана.
    """
    import re
    t = re.sub(r"<think>.*?</think>", "", text or "", flags=re.DOTALL)
    t = re.sub(r"<think>.*$", "", t, flags=re.DOTALL)
    return t.strip()


def main():
    try:
        from dotenv import load_dotenv
        load_dotenv()
    except Exception:
        pass
    from openai import OpenAI

    base_url = os.getenv("LOCAL_BASE_URL", "http://localhost:11434/v1")
    api_key = os.getenv("LOCAL_API_KEY", "local")
    chat_model = os.getenv("LOCAL_CHAT_MODEL", "qwen3:8b")
    embed_model = os.getenv("LOCAL_EMBED_MODEL", "bge-m3")

    print(f"Сервер : {base_url}")
    print(f"Chat   : {chat_model}")
    print(f"Embed  : {embed_model}")
    print("=" * 62)

    client = OpenAI(api_key=api_key, base_url=base_url)
    passed = 0

    print("\n[1] Сервер ажиллаж байна уу?")
    try:
        models = client.models.list()
        names = [m.id for m in models.data]
        print(f"    OK — {len(names)} загвар олдлоо")
        print(f"    {', '.join(names[:6])}")
        if chat_model not in names:
            print(f"    САНУУЛГА: '{chat_model}' жагсаалтад алга.")
            print(f"    Татах:  ollama pull {chat_model}")
        passed += 1
    except Exception as e:
        print(f"    УНАЛАА: {e}")
        print("    Ollama ажиллаж байгаа эсэхийг шалгана уу: ollama serve")
        return

    # ── 2. Монгол хэл ────────────────────────────────────────────
    print("\n[2] Монгол хэл дээр хариулж чадах уу?")
    try:
        t0 = time.time()
        r = client.chat.completions.create(
            model=chat_model,
            messages=[{
                "role": "user",
                # /no_think — Qwen3-ийн reasoning горимыг унтраана.
                # Үүнгүйгээр загвар бүх токеноо <think> дотор зарцуулж,
                # жинхэнэ хариулт эхлэхээс өмнө таслагдана.
                "content": "/no_think Мэдээллийн аюулгүй байдал гэж юу вэ? Хоёр өгүүлбэрээр монголоор хариул.",
            }],
            temperature=0.2,
            max_tokens=1200,   # 200 байсан — reasoning загварт хэтэрхий бага
        )
        txt = _strip_think(r.choices[0].message.content or "")
        ms = int((time.time() - t0) * 1000)
        print(f"    Хугацаа: {ms} ms")
        print(f"    Хариулт: {txt[:150]}")

        cyrillic = sum(1 for c in txt if "\u0400" <= c <= "\u04FF")
        ratio = cyrillic / max(len(txt), 1)
        if ratio > 0.5:
            print(f"    OK — кирилл {ratio:.0%}")
            passed += 1
        else:
            print(f"    АНХААР: кирилл ердөө {ratio:.0%} — монголоор хариулахгүй байна")

        if ms > 20000:
            print("    АНХААР: 20 секундээс удаан — GPU байхгүй байх магадлалтай")
    except Exception as e:
        print(f"    УНАЛАА: {e}")

    # ── 3. JSON формат ───────────────────────────────────────────
    print("\n[3] JSON форматыг дагаж чадах уу? (concept_miner-т ЗААВАЛ)")
    try:
        r = client.chat.completions.create(
            model=chat_model,
            messages=[{
                "role": "user",
                "content": (
                    "/no_think Дараах текстээс гол ойлголтыг гарга: "
                    "'Нууц үгийг 3 сар тутамд солино. Хандах эрхийг жилд нэг удаа хянана.'\n\n"
                    'Зөвхөн JSON бич, өөр юу ч бичихгүй: {"concepts": ["...", "..."]}'
                ),
            }],
            temperature=0,
            max_tokens=1200,
        )
        raw = _strip_think(r.choices[0].message.content or "")
        import re
        cleaned = re.sub(r"```json|```", "", raw).strip()
        data = json.loads(cleaned)
        concepts = data.get("concepts", [])
        print(f"    OK — {len(concepts)} ойлголт: {concepts[:5]}")
        passed += 1
    except json.JSONDecodeError:
        print(f"    УНАЛАА: JSON биш хариулт ирлээ")
        print(f"    Ирсэн: {raw[:180]}")
        print("    → concept_miner давтамжийн аргаар л ажиллана (чанар буурна)")
    except Exception as e:
        print(f"    УНАЛАА: {e}")

    # ── 4. Embedding ─────────────────────────────────────────────
    print("\n[4] Embedding ажиллаж байна уу? Хэдэн хэмжээст вэ?")
    try:
        t0 = time.time()
        r = client.embeddings.create(
            model=embed_model,
            input="Нууц үгийг гурван сар тутамд солино.",
        )
        vec = r.data[0].embedding
        ms = int((time.time() - t0) * 1000)
        print(f"    OK — {len(vec)} хэмжээст, {ms} ms")
        print(f"\n    .env-д ЗААВАЛ энэ утгыг тавь:")
        print(f"        NEO4J_INDEX_DIMENSIONS={len(vec)}")
        print(f"        VEC_INDEX_NAME=astria_vec_local")
        print(f"    Дараа нь batch_ingest-ийг ДАХИН ажиллуул.")
        passed += 1
    except Exception as e:
        print(f"    УНАЛАА: {e}")
        print(f"    Татах:  ollama pull {embed_model}")

    print("\n" + "=" * 62)
    print(f"ДҮН: {passed}/4 давлаа")
    if passed == 4:
        print("Локал горимд шилжихэд бэлэн. .env-д LLM_PROVIDER=local болго.")
    else:
        print("Дээрх алдааг эхлээд засна уу.")


if __name__ == "__main__":
    main()