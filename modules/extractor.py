from pathlib import Path
import pdfplumber
from PIL import Image, ImageOps
import pytesseract


def _preprocess_image(image: Image.Image) -> Image.Image:
    gray = ImageOps.grayscale(image)
    return ImageOps.autocontrast(gray)


def extract_text(file_path: str, file_type: str) -> tuple[str, str]:
    """
    Extracts text from a PDF or image file.
    Returns (text, method) where method is 'pdf_text', 'ocr_pdf', or 'ocr_image'.
    """
    path = Path(file_path)
    ext = file_type.lower().lstrip(".")

    if not path.exists():
        return "", "missing_file"

    if ext == "pdf":
        text_pages = []
        with pdfplumber.open(str(path)) as pdf:
            for page in pdf.pages:
                page_text = page.extract_text() or ""
                if page_text.strip():
                    text_pages.append(page_text)

        combined = "\n".join(text_pages).strip()
        if len(combined) >= 30:
            return combined, "pdf_text"

        ocr_pages = []
        with pdfplumber.open(str(path)) as pdf:
            for page in pdf.pages:
                rendered = page.to_image(resolution=250).original
                processed = _preprocess_image(rendered)
                ocr_pages.append(pytesseract.image_to_string(processed))

        return "\n".join(ocr_pages).strip(), "ocr_pdf"

    if ext in {"png", "jpg", "jpeg"}:
        with Image.open(str(path)) as img:
            processed = _preprocess_image(img)
            return pytesseract.image_to_string(processed).strip(), "ocr_image"

    return "", "unsupported_type"
from pathlib import Path

def extract_text_from_file(file_path: str) -> str:
    ext = Path(file_path).suffix.lower().lstrip(".")
    if ext in {"jpg", "jpeg", "png", "bmp", "tiff", "tif", "webp"}:
        file_type = "image"
    elif ext == "pdf":
        file_type = "pdf"
    else:
        file_type = ext

    result = extract_text(file_path, file_type)
    if isinstance(result, tuple):
        return result[0] or ""
    return result or ""