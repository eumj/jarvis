"""PDF input in the web flow (REQUIREMENTS P1, P2, P4, P5, P6; PLAN.md 8).

Routes and rules (PLAN.md section 8):
- The input page's one form has a file field (name="pdf", accept=".pdf,application/pdf")
  and a "PDF에서 글자 가져오기" button with formaction="/scope/pdf" and
  formenctype="multipart/form-data"; "주제 뽑기" still posts the form to /scope.
- POST /scope/pdf (multipart: pdf, text, deadline, daily_hours):
  success -> 200, the input page with text = the extracted text, deadline and
  daily hours as sent, and "N쪽에서 M자를 읽었습니다. 확인하고 고친 뒤 '주제 뽑기'를
  누르세요."; no LLM call, no draft or state file, the PDF is not written to disk.
  PdfError -> 400 with its Korean message, every field as sent, nothing saved.
- app.config["MAX_CONTENT_LENGTH"] == MAX_PDF_BYTES + 1MB. A PDF over MAX_PDF_BYTES
  gets 413 with the Korean reason "10MB 이하" on the input page, never a 500.
- The filled text goes through /scope exactly as pasted text does (302 -> /topics).
No network: every test passes a fake `complete`. Test PDFs are built in test_pdf_text.py.
"""
import importlib
import io
import re
from datetime import date
from html import unescape
from html.parser import HTMLParser

import pytest

from jarvis import scope
from test_pdf_text import MESSY_PAGES, MESSY_TEXT, blank_pdf, encrypted_pdf, text_pdf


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


web = _need("jarvis.web.app")
pdf_text = _need("jarvis.pdf_text")

TODAY = date(2026, 12, 1)
HANGUL = re.compile("[가-힣]")
MB = 1024 * 1024

EV = ["Week 1 covers lists and dictionaries.",
      "Week 2 covers exception handling.",
      "Week 3 covers file input and output."]
DOC_PAGES = [["Data Structures exam scope", EV[0], EV[1]],
             [EV[2] + "  ", "   ", "   "]]
DOC_TEXT = "\n".join(["Data Structures exam scope", EV[0], EV[1]]) + "\n\n" + EV[2]
DOC_PDF = text_pdf(DOC_PAGES)

TOPICS_REPLY = (
    '[{"title": "리스트와 딕셔너리", "hours": 2, "difficulty": 1, "evidence": "%s"},'
    ' {"title": "예외 처리", "hours": 2, "difficulty": 2, "evidence": "%s"}]' % (EV[0], EV[1]))

TYPED = "먼저 붙여넣은 범위 글자"
FIELDS = {"text": TYPED, "deadline": "2026-12-08", "daily_hours": "2"}
SCOPE_HEAD = scope.PROMPT.splitlines()[0]


class FakeLLM:
    """Topic JSON for scope prompts; counts every call."""

    def __init__(self):
        self.calls = 0
        self.prompts = []

    def __call__(self, prompt):
        self.calls += 1
        self.prompts.append(prompt)
        if SCOPE_HEAD in prompt:
            return TOPICS_REPLY
        raise AssertionError("unexpected prompt")


def make_app(tmp_path, llm):
    return web.create_app(tmp_path / "state.json", complete=llm, today_fn=lambda: TODAY)


@pytest.fixture
def llm():
    return FakeLLM()


@pytest.fixture
def client(tmp_path, llm):
    return make_app(tmp_path, llm).test_client()


def upload(client, data=None, filename="scope.pdf", **fields):
    form = {**FIELDS, **fields}
    if data is not None:
        form["pdf"] = (io.BytesIO(data), filename, "application/pdf")
    return client.post("/scope/pdf", data=form, content_type="multipart/form-data")


def page(resp):
    return unescape(resp.get_data(as_text=True))


def files_in(tmp_path):
    return sorted(p.name for p in tmp_path.rglob("*"))


# --- reading the input form ---

class _FormReader(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.forms = []          # [{"attrs": {...}, "elements": [{"tag", "attrs", "text"}]}]
        self._form = None
        self._open = None

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "form":
            self._form = {"attrs": a, "elements": []}
            self.forms.append(self._form)
        elif tag in ("input", "textarea", "button", "select") and self._form is not None:
            el = {"tag": tag, "attrs": a, "text": ""}
            self._form["elements"].append(el)
            if tag in ("textarea", "button"):
                self._open = el

    def handle_endtag(self, tag):
        if tag == "form":
            self._form = None
        elif tag in ("textarea", "button"):
            self._open = None

    def handle_data(self, data):
        if self._open is not None:
            self._open["text"] += data


def scope_form(resp):
    """The form that holds the scope text box."""
    reader = _FormReader()
    reader.feed(resp.get_data(as_text=True))
    forms = [f for f in reader.forms
             if any(e["tag"] == "textarea" and e["attrs"].get("name") == "text"
                    for e in f["elements"])]
    assert len(forms) == 1, f"scope form count {len(forms)}"
    return forms[0]


def named(form, name):
    found = [e for e in form["elements"] if e["attrs"].get("name") == name]
    assert len(found) == 1, f"{name}: {len(found)} fields"
    return found[0]


def field_values(resp):
    form = scope_form(resp)
    text = named(form, "text")["text"]
    if text.startswith("\n"):                  # browsers drop one leading newline
        text = text[1:]
    return {"text": text,
            "deadline": named(form, "deadline")["attrs"].get("value", ""),
            "daily_hours": named(form, "daily_hours")["attrs"].get("value", "")}


def error_box(resp):
    found = re.findall(r'class="msg error"[^>]*>(.*?)</div>', resp.get_data(as_text=True), re.S)
    return unescape(" ".join(found))


def pdf_error_message(data):
    with pytest.raises(pdf_text.PdfError) as info:
        pdf_text.extract_pdf_text(data)
    return str(info.value)


# --- P1: the form ---

def assert_pdf_controls(form):
    pdf = named(form, "pdf")
    assert pdf["tag"] == "input" and pdf["attrs"].get("type") == "file"
    accept = [x.strip() for x in (pdf["attrs"].get("accept") or "").split(",")]
    assert sorted(accept) == sorted([".pdf", "application/pdf"])
    assert "required" not in pdf["attrs"]      # "주제 뽑기" must work without a file

    buttons = [e for e in form["elements"] if e["tag"] == "button"
               or (e["tag"] == "input" and e["attrs"].get("type") == "submit")]
    pdf_buttons = [b for b in buttons if b["attrs"].get("formaction") == "/scope/pdf"]
    assert len(pdf_buttons) == 1
    b = pdf_buttons[0]
    assert b["attrs"].get("formenctype") == "multipart/form-data"
    assert b["attrs"].get("formmethod", "post").lower() == "post"
    label = b["text"] if b["tag"] == "button" else b["attrs"].get("value", "")
    assert "PDF에서 글자 가져오기" in label

    scope_buttons = [b for b in buttons if "주제 뽑기" in (b["text"] or b["attrs"].get("value", ""))]
    assert len(scope_buttons) == 1
    assert "formaction" not in scope_buttons[0]["attrs"]


def test_input_page_has_pdf_field_and_button_in_the_scope_form(client):
    resp = client.get("/")
    assert resp.status_code == 200
    form = scope_form(resp)
    assert form["attrs"].get("action") == "/scope"
    assert form["attrs"].get("method", "").lower() == "post"
    for name in ("deadline", "daily_hours"):
        named(form, name)                       # same form keeps the other inputs
    assert_pdf_controls(form)


def test_max_content_length_is_pdf_limit_plus_1mb(tmp_path, llm):
    app = make_app(tmp_path, llm)
    assert app.config["MAX_CONTENT_LENGTH"] == pdf_text.MAX_PDF_BYTES + MB


# --- P2: filling the text box ---

def test_text_pdf_fills_the_text_box_and_keeps_the_other_fields(client, llm, tmp_path):
    resp = upload(client, DOC_PDF)
    assert resp.status_code == 200
    assert field_values(resp) == {"text": DOC_TEXT, "deadline": "2026-12-08", "daily_hours": "2"}
    body = page(resp)
    assert f"2쪽에서 {len(DOC_TEXT)}자를 읽었습니다." in body
    assert "확인하고 고친 뒤 '주제 뽑기'를 누르세요." in body
    assert TYPED not in body                   # the extracted text replaces what was typed
    assert error_box(resp) == ""
    assert_pdf_controls(scope_form(resp))      # the page can take another PDF
    assert llm.calls == 0
    assert files_in(tmp_path) == []            # no state, no draft, no saved PDF


def test_counts_use_all_pages_and_cleaned_length(client, llm, tmp_path):
    resp = upload(client, text_pdf(MESSY_PAGES))
    assert resp.status_code == 200
    assert field_values(resp)["text"] == MESSY_TEXT
    assert f"3쪽에서 {len(MESSY_TEXT)}자를 읽었습니다." in page(resp)
    assert llm.calls == 0
    assert files_in(tmp_path) == []


def test_pdf_can_be_read_before_deadline_and_hours_are_filled(client, llm, tmp_path):
    resp = upload(client, DOC_PDF, text="", deadline="", daily_hours="")
    assert resp.status_code == 200
    assert field_values(resp) == {"text": DOC_TEXT, "deadline": "", "daily_hours": ""}
    assert llm.calls == 0
    assert files_in(tmp_path) == []


def test_pdf_upload_leaves_an_existing_draft_alone(client, llm, tmp_path):
    client.post("/scope", data={"text": DOC_TEXT, "deadline": "2026-12-08", "daily_hours": "2"})
    before = {p.name: p.read_bytes() for p in tmp_path.iterdir()}
    calls = llm.calls
    resp = upload(client, text_pdf([["Another document"]]))
    assert resp.status_code == 200
    assert field_values(resp)["text"] == "Another document"
    assert {p.name: p.read_bytes() for p in tmp_path.iterdir()} == before
    assert llm.calls == calls


# --- P4: rejections ---

PDF_ERROR_CASES = [
    pytest.param(b"hello, this is plain text, not a PDF", "notes.pdf", None, id="not-pdf"),
    pytest.param(encrypted_pdf(DOC_PDF), "locked.pdf", "암호", id="encrypted"),
    pytest.param(b"%PDF-1.4\n" + b"garbage " * 50, "broken.pdf", None, id="broken"),
    pytest.param(blank_pdf(2), "scan.pdf", "스캔한 PDF", id="no-text"),
    pytest.param(text_pdf([[f"p{i}"] for i in range(101)]), "long.pdf", "100", id="too-many-pages"),
]


def assert_rejected_and_kept(resp, llm, tmp_path):
    assert resp.status_code == 400
    message = error_box(resp)
    assert HANGUL.search(message), message
    assert field_values(resp) == FIELDS
    assert llm.calls == 0
    assert files_in(tmp_path) == []
    return message


@pytest.mark.parametrize("data, filename, keyword", PDF_ERROR_CASES)
def test_bad_pdf_is_rejected_with_its_korean_reason(client, llm, tmp_path, data, filename, keyword):
    resp = upload(client, data, filename)
    message = assert_rejected_and_kept(resp, llm, tmp_path)
    assert pdf_error_message(data) in message
    if keyword:
        assert keyword in message


def test_no_file_field_is_rejected(client, llm, tmp_path):
    assert_rejected_and_kept(upload(client), llm, tmp_path)


def test_no_file_chosen_is_rejected(client, llm, tmp_path):
    # what a browser sends when the file field is left empty
    assert_rejected_and_kept(upload(client, b"", filename=""), llm, tmp_path)


def test_empty_file_is_rejected(client, llm, tmp_path):
    assert_rejected_and_kept(upload(client, b"", filename="empty.pdf"), llm, tmp_path)


# --- P5: size limit ---

def assert_too_large(resp, llm, tmp_path):
    assert resp.status_code == 413
    body = page(resp)
    assert "10MB 이하" in body
    scope_form(resp)                           # shown on the input page, not an error page
    assert llm.calls == 0
    assert files_in(tmp_path) == []


def test_upload_over_the_request_limit_is_413_on_the_input_page(client, llm, tmp_path):
    big = b"%PDF-1.4\n" + b"0" * (pdf_text.MAX_PDF_BYTES + MB + 1024)
    assert_too_large(upload(client, big, "big.pdf"), llm, tmp_path)


def test_pdf_just_over_10mb_is_413_and_keeps_the_fields(client, llm, tmp_path):
    big = b"%PDF-1.4\n" + b"0" * (pdf_text.MAX_PDF_BYTES - 8)     # MAX_PDF_BYTES + 1 bytes
    assert len(big) == pdf_text.MAX_PDF_BYTES + 1
    resp = upload(client, big, "big.pdf")
    assert_too_large(resp, llm, tmp_path)
    assert field_values(resp) == FIELDS        # under the request limit, so the form was read


# --- P6: the filled text goes on to /scope as before ---

def test_filled_text_extracts_topics_like_pasted_text(client, llm, tmp_path):
    filled = field_values(upload(client, DOC_PDF))
    assert llm.calls == 0
    resp = client.post("/scope", data=filled)
    assert resp.status_code == 302
    assert resp.headers["Location"].endswith("/topics")
    assert llm.calls == 1
    assert EV[2] in llm.prompts[0]             # the PDF's text reached the scope prompt
    topics = client.get("/topics")
    assert topics.status_code == 200
    body = page(topics)
    assert "리스트와 딕셔너리" in body and "예외 처리" in body
