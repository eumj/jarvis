"""PDF text extraction (REQUIREMENTS P3, P4; PLAN.md 8).

Called as PLAN.md 8 "테스트가 부를 함수" describes:
    from jarvis.pdf_text import MAX_PDF_BYTES, MAX_PDF_PAGES, PdfError, extract_pdf_text
    extract_pdf_text(data: bytes) -> (cleaned text, page count)
Cleaning (P3): pages in order, one blank line between pages, trailing spaces of
each line removed, runs of blank lines squeezed to one, leading and trailing
whitespace of the whole text removed. N = all pages of the PDF, M = len(text).
Rejections (P4) raise PdfError (a ValueError) whose str() is a Korean sentence:
empty data, not starting with %PDF-, encrypted, broken, more than MAX_PDF_PAGES
pages, no text (the message mentions "스캔한 PDF").

Test PDFs are built here: a small hand-written PDF with Helvetica ASCII text
(one Tj per line), and pypdf's PdfWriter for blank pages and encryption.
No PDF files are kept in the repository.
"""
import importlib
import io
import re

import pytest
from pypdf import PdfReader, PdfWriter


def _need(name):
    """Import lazily so a missing module fails each test, not collection."""
    try:
        return importlib.import_module(name)
    except ModuleNotFoundError as e:
        return _Missing(name, e)


class _Missing:
    def __init__(self, name, err):
        self._name, self._err = name, err

    def __getattr__(self, attr):
        if attr.startswith("__"):
            raise AttributeError(attr)
        pytest.fail(f"{self._name} 미구현 ({self._err})")


pdf_text = _need("jarvis.pdf_text")

HANGUL = re.compile("[가-힣]")


# --- test PDF builders (also used by test_pdf_web.py) ---

def _pdf_string(s: str) -> bytes:
    return ("(" + s.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)") + ")").encode("latin-1")


def text_pdf(pages: list[list[str]]) -> bytes:
    """A PDF with one page per item; each string is one line of Helvetica text.
    An empty list makes a page with no text."""
    objs = {1: b"<< /Type /Catalog /Pages 2 0 R >>",
            3: b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"}
    kids = []
    for i, lines in enumerate(pages):
        page_id, content_id = 4 + 2 * i, 5 + 2 * i
        kids.append(page_id)
        ops = []
        if lines:
            ops = [b"BT", b"/F1 12 Tf", b"14 TL", b"72 720 Td"]
            for j, line in enumerate(lines):
                if j:
                    ops.append(b"T*")              # next line
                ops.append(_pdf_string(line) + b" Tj")
            ops.append(b"ET")
        stream = b"\n".join(ops)
        objs[content_id] = b"<< /Length %d >>\nstream\n%s\nendstream" % (len(stream), stream)
        objs[page_id] = (b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
                         b"/Resources << /Font << /F1 3 0 R >> >> /Contents %d 0 R >>" % content_id)
    objs[2] = (b"<< /Type /Pages /Kids [" + b" ".join(b"%d 0 R" % k for k in kids)
               + b"] /Count %d >>" % len(pages))
    size = max(objs) + 1
    out = io.BytesIO()
    out.write(b"%PDF-1.4\n")
    offsets = {}
    for k in range(1, size):
        offsets[k] = out.tell()
        out.write(b"%d 0 obj\n%s\nendobj\n" % (k, objs[k]))
    xref = out.tell()
    out.write(b"xref\n0 %d\n0000000000 65535 f \n" % size)
    for k in range(1, size):
        out.write(b"%010d 00000 n \n" % offsets[k])
    out.write(b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (size, xref))
    return out.getvalue()


def blank_pdf(pages: int) -> bytes:
    """A PDF whose pages have no text at all (like a scan without OCR)."""
    w = PdfWriter()
    for _ in range(pages):
        w.add_blank_page(612, 792)
    buf = io.BytesIO()
    w.write(buf)
    return buf.getvalue()


def encrypted_pdf(data: bytes, password: str = "secret") -> bytes:
    w = PdfWriter(clone_from=PdfReader(io.BytesIO(data)))
    w.encrypt(password)
    buf = io.BytesIO()
    w.write(buf)
    return buf.getvalue()


# Three pages: messy first page, a page with no text, a short last page.
MESSY_PAGES = [
    ["   ", "Week 1: lists and dicts.   ", "Week 2: exceptions.", "   ", "   ", "   ",
     "Week 3: file input and output.  "],
    [],
    ["Assignment due every Friday.  ", "   "],
]
MESSY_TEXT = ("Week 1: lists and dicts.\nWeek 2: exceptions.\n\n"
              "Week 3: file input and output.\n\n"
              "Assignment due every Friday.")


def extract(data):
    return pdf_text.extract_pdf_text(data)


# --- the builders themselves (so a failure below is not a broken fixture) ---

def test_builders_make_pdfs_pypdf_can_read():
    r = PdfReader(io.BytesIO(text_pdf(MESSY_PAGES)), strict=True)
    assert len(r.pages) == 3
    assert "Week 2: exceptions." in r.pages[0].extract_text()
    assert text_pdf([["x"]]).endswith(b"%%EOF\n")
    assert len(PdfReader(io.BytesIO(blank_pdf(2))).pages) == 2
    assert PdfReader(io.BytesIO(encrypted_pdf(text_pdf([["x"]])))).is_encrypted


# --- constants and error type ---

def test_limits_are_10mb_and_100_pages():
    assert pdf_text.MAX_PDF_BYTES == 10 * 1024 * 1024
    assert pdf_text.MAX_PDF_PAGES == 100


def test_pdf_error_is_a_value_error():
    assert issubclass(pdf_text.PdfError, ValueError)


# --- P3: cleaning ---

def test_returns_text_and_page_count():
    result = extract(text_pdf([["Hello PDF"]]))
    assert isinstance(result, tuple) and len(result) == 2
    text, pages = result
    assert text == "Hello PDF"
    assert pages == 1


def test_pages_in_order_with_one_blank_line_between():
    data = text_pdf([["Page one"], ["Page two"], ["Page three"]])
    assert extract(data) == ("Page one\n\nPage two\n\nPage three", 3)


def test_lines_inside_a_page_stay_on_their_own_lines():
    text, _ = extract(text_pdf([["Line A", "Line B", "Line C"]]))
    assert text == "Line A\nLine B\nLine C"


def test_trailing_spaces_are_removed_from_every_line():
    text, _ = extract(text_pdf([["alpha   ", "beta  "], ["gamma    "]]))
    assert text == "alpha\nbeta\n\ngamma"
    assert all(line == line.rstrip() for line in text.split("\n"))


@pytest.mark.parametrize("blank_lines", [2, 3, 5])
def test_runs_of_blank_lines_become_one(blank_lines):
    text, _ = extract(text_pdf([["first", *["   "] * blank_lines, "second"]]))
    assert text == "first\n\nsecond"


def test_leading_and_trailing_whitespace_of_the_whole_text_is_removed():
    text, _ = extract(text_pdf([["   ", "   ", "body"], ["end", "   ", "   "]]))
    assert text == "body\n\nend"


def test_messy_document_is_cleaned_as_one_text():
    text, pages = extract(text_pdf(MESSY_PAGES))
    assert text == MESSY_TEXT
    assert pages == 3                         # the page with no text still counts
    assert "\n\n\n" not in text


def test_exactly_max_pages_is_accepted():
    n = 100
    data = text_pdf([[f"p{i}"] for i in range(1, n + 1)])
    text, pages = extract(data)
    assert pages == n
    assert text.split("\n\n") == [f"p{i}" for i in range(1, n + 1)]


# --- P4: rejections ---

def _korean_error(data):
    with pytest.raises(pdf_text.PdfError) as info:
        extract(data)
    message = str(info.value)
    assert HANGUL.search(message), message
    return message


def test_empty_data_is_rejected():
    _korean_error(b"")


@pytest.mark.parametrize("data", [
    b"hello, this is plain text",
    b"\x89PNG\r\n\x1a\n" + b"\x00" * 64,
    b" %PDF-1.4\n",                            # %PDF- must be the first bytes
    "1주차 범위: 리스트".encode("utf-8"),
], ids=["text", "png", "leading-space", "korean-text"])
def test_data_not_starting_with_pdf_header_is_rejected(data):
    _korean_error(data)


def test_encrypted_pdf_is_rejected_with_password_reason():
    message = _korean_error(encrypted_pdf(text_pdf([["Secret scope text"]])))
    assert "암호" in message


@pytest.mark.parametrize("data", [
    b"%PDF-1.4\n" + b"garbage " * 50,
    b"%PDF-",
    text_pdf([["Week 1: lists and dicts."]])[:150],     # cut off in the middle
], ids=["garbage", "header-only", "truncated"])
def test_broken_pdf_is_rejected(data):
    _korean_error(data)


@pytest.mark.parametrize("pages", [1, 3])
def test_pdf_without_text_is_rejected_as_scan(pages):
    message = _korean_error(blank_pdf(pages))
    assert "스캔한 PDF" in message


def test_pdf_with_only_whitespace_text_is_rejected_as_scan():
    message = _korean_error(text_pdf([["   ", "  "], ["     "]]))
    assert "스캔한 PDF" in message


def test_more_than_max_pages_is_rejected():
    n = 101                                    # MAX_PDF_PAGES + 1, every page has text
    message = _korean_error(text_pdf([[f"p{i}"] for i in range(n)]))
    assert "100" in message
    assert "스캔" not in message               # the page limit, not "no text"
