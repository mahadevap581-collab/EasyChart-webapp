from pathlib import Path
import shutil
import pdfplumber
from PIL import Image, ImageOps
import pytesseract


def _preprocess_image(image: Image.Image) -> Image.Image:
    gray = ImageOps.grayscale(image)
    return ImageOps.autocontrast(gray)


def _has_tesseract() -> bool:
    if shutil.which("tesseract"):
        return True
    try:
        pytesseract.get_tesseract_version()
        return True
    except Exception:
        return False


def _extract_pdf_table_text(page) -> str:
    lines: list[str] = []
    try:
        tables = page.extract_tables() or []
    except Exception:
        return ""
    for table in tables:
        for row in table or []:
            if not row:
                continue
            cells = [str(cell).replace("\n", " ").strip() for cell in row if cell is not None and str(cell).strip()]
            if cells:
                lines.append(" | ".join(cells))
    return "\n".join(lines)


def _clean_text(text: str) -> str:
    # PostgreSQL text columns reject NUL (\x00) bytes
    return (text or "").replace("\x00", "").strip()


def extract_text(file_path: str, file_type: str) -> tuple[str, str]:
    """
    Extracts text from a PDF or image file.
    Returns (text, method) where method is 'pdf_text', 'ocr_pdf', 'ocr_image', or an error/status tag.
    """
    path = Path(file_path)
    ext = file_type.lower().lstrip(".")

    if not path.exists():
        return "", "missing_file"

    if ext == "pdf":
        text_pages: list[str] = []
        table_pages: list[str] = []
        try:
            with pdfplumber.open(str(path)) as pdf:
                for page in pdf.pages:
                    page_text = page.extract_text() or ""
                    if page_text.strip():
                        text_pages.append(page_text)
                    else:
                        tbl_text = _extract_pdf_table_text(page)
                        if tbl_text.strip():
                            table_pages.append(tbl_text)
        except Exception as exc:
            raise ValueError(f"Could not read PDF file: {exc}") from exc

        combined = _clean_text("\n".join(text_pages or table_pages))
        if len(combined) >= 20:
            return combined, "pdf_text"

        if not _has_tesseract():
            if combined:
                return combined, "pdf_text"
            return "", "ocr_unavailable"

        ocr_pages: list[str] = []
        try:
            with pdfplumber.open(str(path)) as pdf:
                for page in pdf.pages:
                    rendered = page.to_image(resolution=250).original
                    processed = _preprocess_image(rendered)
                    ocr_pages.append(pytesseract.image_to_string(processed))
        except Exception as exc:
            if combined:
                return combined, "pdf_text"
            raise ValueError(f"PDF OCR extraction failed: {exc}") from exc

        ocr_combined = _clean_text("\n".join(ocr_pages))
        return (ocr_combined or combined), "ocr_pdf"

    if ext in {"png", "jpg", "jpeg", "bmp", "tiff", "tif", "webp", "image"}:
        if not _has_tesseract():
            return "", "ocr_unavailable"
        try:
            with Image.open(str(path)) as img:
                processed = _preprocess_image(img)
                return _clean_text(pytesseract.image_to_string(processed)), "ocr_image"
        except Exception as exc:
            raise ValueError(f"Image OCR extraction failed: {exc}") from exc

    return "", "unsupported_type"


def extract_text_from_file(file_path: str) -> str:
    ext = Path(file_path).suffix.lower().lstrip(".")
    text, method = extract_text(file_path, ext)
    if method == "ocr_unavailable" and not text:
        raise ValueError(
            "No selectable text was found in this file and Tesseract OCR is not installed on the server. "
            "Please upload a digital/text-based PDF or install Tesseract OCR."
        )
    if method == "unsupported_type":
        raise ValueError(f"Unsupported file type '.{ext}'. Please upload a PDF, PNG, JPG, or JPEG report.")
    return text or ""
