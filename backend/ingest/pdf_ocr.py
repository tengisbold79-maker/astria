import os
import fitz
import pytesseract
from PIL import Image
from dotenv import load_dotenv

load_dotenv()

pytesseract.pytesseract.tesseract_cmd = os.getenv("TESSERACT_PATH", "tesseract")
OCR_LANG = os.getenv("OCR_LANG", "mon+eng")


def extract_pdf_text_with_ocr(path: str) -> str:
    """PDF-ээс текст авах.
    - Эхлээд normal text гэж үзээд get_text("text") ашиглана
    - Хэрвээ хуудсан дээр бараг текст байхгүй бол → OCR ажиллуулна
    """
    doc = fitz.open(path)
    all_pages = []

    for page in doc:
        txt = page.get_text("text").strip()
        if len(txt) > 50:
            all_pages.append(txt)
            continue

        pix = page.get_pixmap(dpi=200)
        img = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)

        ocr_text = pytesseract.image_to_string(img, lang=OCR_LANG)
        all_pages.append(ocr_text.strip())

    doc.close()
    return "\n\n".join(all_pages)
