import fitz   
import docx
import pandas as pd
from pptx import Presentation

def load_pdf(path: str) -> str:
    doc = fitz.open(path)
    texts = []
    for page in doc:
        texts.append(page.get_text("text"))
    return "\n".join(texts)

def load_docx(path: str) -> str:
    """DOCX уншина.

    ЧУХАЛ: Word-ийн АВТОМАТ дугаарлалт (1.1, 1.2 гэх мэт) нь paragraph.text
    дотор БАЙДАГГҮЙ — numbering.xml дотор тохиргоо хэлбэрээр хадгалагддаг.
    Тиймээс энгийн уншилт заалтын дугаарыг бүгдийг алдагдуулна.

    docx_numbering.load_docx_with_numbering() дугаарыг сэргээж текстэд
    буцааж залгана. Ямар нэг шалтгаанаар унавал хуучин аргаар уншина.
    """
    try:
        from backend.ingest.docx_numbering import load_docx_with_numbering
        text = load_docx_with_numbering(path)
        if text and text.strip():
            return text
    except Exception as e:
        import logging
        logging.getLogger("loaders").warning(
            "docx_numbering бүтэлгүйтэв, энгийн уншилтад шилжлээ | %s", e
        )

    doc = docx.Document(path)
    texts = [p.text for p in doc.paragraphs if p.text.strip()]
    return "\n".join(texts)

def load_pptx(path: str) -> str:
    prs = Presentation(path)
    texts = []
    for slide in prs.slides:
        for shape in slide.shapes:
            if hasattr(shape, "text"):
                texts.append(shape.text)
    return "\n".join(texts)

def load_txt(path: str) -> str:
    with open(path, encoding="utf-8") as f:
        return f.read()

def load_xlsx(path: str) -> str:
    xls = pd.ExcelFile(path)
    texts = []
    for name in xls.sheet_names:
        df = xls.parse(name)
        texts.append(f"### Sheet: {name}\n")
        texts.append(df.to_string())
    return "\n\n".join(texts)

def load_any(path: str) -> str:
    ext = path.lower().split(".")[-1]
    if ext == "pdf":
        return load_pdf(path)
    if ext == "docx":
        return load_docx(path)
    if ext == "pptx":
        return load_pptx(path)
    if ext == "xlsx":
        return load_xlsx(path)
    if ext == "txt":
        return load_txt(path)
    return load_txt(path)