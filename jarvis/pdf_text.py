"""Read the text of a PDF so it can fill the scope text box (REQUIREMENTS P1-P7).

Only text PDFs are supported: a scan (pages that are pictures) has no text to
read, and no OCR is done. The PDF is read from memory and never written to disk.
"""
import io
import re

from pypdf import PdfReader

MAX_PDF_BYTES = 10 * 1024 * 1024
MAX_PDF_PAGES = 100


class PdfError(ValueError):
    """A PDF that cannot be used; str(e) is a Korean sentence for the page."""


def extract_pdf_text(data: bytes) -> tuple[str, int]:
    """Return (cleaned text, page count) or raise PdfError."""
    if not data:
        raise PdfError("PDF 파일이 비어 있습니다. 다른 파일을 골라 주세요.")
    if not data.startswith(b"%PDF-"):
        raise PdfError("PDF 파일이 아닙니다. .pdf 파일을 골라 주세요.")
    try:
        reader = PdfReader(io.BytesIO(data))
        if reader.is_encrypted:
            raise PdfError("암호가 걸린 PDF는 읽을 수 없습니다. 암호를 푼 파일을 올려 주세요.")
        count = len(reader.pages)
        if count == 0:
            raise PdfError("PDF 파일이 깨져서 읽을 수 없습니다.")
        if count > MAX_PDF_PAGES:
            raise PdfError(f"PDF가 {count}쪽입니다. {MAX_PDF_PAGES}쪽 이하만 읽을 수 있습니다.")
        pages = [page.extract_text() or "" for page in reader.pages]
    except PdfError:
        raise
    except Exception:                       # pypdf raises many kinds on a broken file
        raise PdfError("PDF 파일이 깨져서 읽을 수 없습니다.")
    text = _clean("\n\n".join(pages))
    if not text:
        raise PdfError("글자를 읽을 수 없습니다. 스캔한 PDF(그림으로 된 PDF)는 지원하지 않습니다.")
    return text, count


def _clean(text: str) -> str:
    lines = [line.rstrip() for line in text.replace("\r\n", "\n").replace("\r", "\n").split("\n")]
    return re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()
