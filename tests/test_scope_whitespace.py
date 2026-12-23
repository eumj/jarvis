"""Evidence check ignores every whitespace character (REQUIREMENTS P8; PLAN.md 8).

PDF text often breaks a line inside a word ("실제 프\\n로젝트에"). The LLM quotes the
sentence joined up ("실제 프로젝트에"). P8: a topic is kept when
re.sub(r"\\s+", "", evidence) is in re.sub(r"\\s+", "", document); a quote with any
other character different is still dropped. Topic.evidence keeps the quote as the
LLM wrote it (the existing outer strip aside).

Each reply also carries a control topic quoted exactly, so a dropped topic shows up
as a missing title rather than "no topic left".
No network: every test passes a fake `complete`.
"""
import io
import json
from datetime import date

import pytest

from jarvis import scope
from jarvis.planner import PlannerError
from jarvis.web.app import create_app
from test_pdf_text import text_pdf

# --- documents as PDF extraction gives them: line breaks inside words ---

DOC_KO = (
    "4주차 강의 안내\n"
    "이번 주에는 배운 내용을 실제 프\n"
    "로젝트에 적용하는 방법을 다룬다.\n"
    "데이터베이스 정규화와 인\n"
    "덱스 설계를 연습한다.\n"
    "과제는 금요일까지 제출한다.\n"
)
CONTROL_KO = "과제는 금요일까지 제출한다."
EV_KO1 = "이번 주에는 배운 내용을 실제 프로젝트에 적용하는 방법을 다룬다."
EV_KO2 = "데이터베이스 정규화와 인덱스 설계를 연습한다."

DOC_EN = (
    "Week 5 lecture notes\n"
    "Students implement a binary search t\n"
    "ree and compare it with a hash table.\n"
    "The quiz covers depth first sea\n"
    "rch on graphs.\n"
    "Lab reports are due on Monday.\n"
)
CONTROL_EN = "Lab reports are due on Monday."
EV_EN1 = "Students implement a binary search tree and compare it with a hash table."
EV_EN2 = "The quiz covers depth first search on graphs."


def item(title, evidence, hours=2, difficulty=2):
    return {"title": title, "hours": hours, "difficulty": difficulty, "evidence": evidence}


def reply(*items):
    return json.dumps(list(items), ensure_ascii=False)


class FakeLLM:
    def __init__(self, text):
        self.text = text
        self.prompts = []

    def __call__(self, prompt):
        self.prompts.append(prompt)
        return self.text


def titles_kept(doc, *items):
    topics = scope.extract_topics(doc, complete=FakeLLM(reply(*items)))
    return [t.title for t in topics]


def test_the_old_one_space_rule_would_not_match_these_documents():
    """Guard for the fixtures: each case really has a break inside a word."""
    for doc, ev in [(DOC_KO, EV_KO1), (DOC_KO, EV_KO2), (DOC_EN, EV_EN1), (DOC_EN, EV_EN2)]:
        one_space = " ".join(doc.split())
        assert " ".join(ev.split()) not in one_space
        assert "".join(ev.split()) in "".join(doc.split())


# --- kept: the quote differs from the document only in whitespace ---

def test_korean_word_split_by_a_line_break_is_kept():
    kept = titles_kept(DOC_KO, item("프로젝트 적용", EV_KO1), item("정규화와 인덱스", EV_KO2),
                       item("과제 제출", CONTROL_KO))
    assert kept == ["프로젝트 적용", "정규화와 인덱스", "과제 제출"]


def test_english_word_split_by_a_line_break_is_kept():
    kept = titles_kept(DOC_EN, item("Binary search tree", EV_EN1), item("DFS", EV_EN2),
                       item("Lab report", CONTROL_EN))
    assert kept == ["Binary search tree", "DFS", "Lab report"]


@pytest.mark.parametrize("doc, evidence, control", [
    (DOC_KO, "이번 주에는 배운 내용을 실제 프 로젝트에  적용하는 방법을\n다룬다.", CONTROL_KO),
    (DOC_KO, "이번주에는배운내용을실제프로젝트에적용하는방법을다룬다.", CONTROL_KO),
    (DOC_KO, "데이터베이스\t정규화와 인\r\n덱스 설계를   연습한다.", CONTROL_KO),
    (DOC_EN, "Students im plement a binary  search tree and compare it with a hash\ntable.",
     CONTROL_EN),
    (DOC_EN, "The quiz covers depthfirst search ongraphs.", CONTROL_EN),
], ids=["ko-extra-spaces", "ko-no-spaces", "ko-tab-crlf", "en-extra-spaces", "en-missing-spaces"])
def test_extra_or_missing_whitespace_in_the_evidence_is_kept(doc, evidence, control):
    assert titles_kept(doc, item("주제", evidence), item("대조", control)) == ["주제", "대조"]


def test_evidence_that_is_part_of_a_broken_line_is_kept():
    # a quote may still be a piece of a sentence, as before
    kept = titles_kept(DOC_KO, item("프로젝트", "실제 프로젝트에 적용하는 방법"),
                       item("대조", CONTROL_KO))
    assert kept == ["프로젝트", "대조"]


# --- dropped: any character other than whitespace differs ---

@pytest.mark.parametrize("doc, evidence, control", [
    (DOC_KO, "이번 주에는 배운 내용을 실제 프로젝트에 적용하는 방법을 배운다.", CONTROL_KO),
    (DOC_KO, "이번 주에는 배운 내용을 실제 프로젝트에 적용하는 방법을 다룬다!", CONTROL_KO),
    (DOC_KO, "데이터베이스 정규화와 인덱스 설계를 연습했다.", CONTROL_KO),
    (DOC_EN, "Students implement a binary search tree and compare it with a hash map.",
     CONTROL_EN),
    (DOC_EN, "Students implement a binary search trees and compare it with a hash table.",
     CONTROL_EN),
    (DOC_EN, "The quiz covers depth-first search on graphs.", CONTROL_EN),
], ids=["ko-changed-word", "ko-changed-punctuation", "ko-changed-ending",
        "en-changed-word", "en-extra-letter", "en-hyphen-added"])
def test_a_changed_character_is_still_dropped(doc, evidence, control):
    assert titles_kept(doc, item("주제", evidence), item("대조", control)) == ["대조"]


def test_hyphen_left_by_pdf_line_break_still_counts_as_a_character():
    doc = "Week 6 covers recur-\nsion and memoization.\nNo class on Friday.\n"
    kept = titles_kept(doc, item("Recursion", "Week 6 covers recursion and memoization."),
                       item("No class", "No class on Friday."))
    assert kept == ["No class"]


def test_no_topic_left_after_the_check_is_still_an_error():
    llm = FakeLLM(reply(item("주제", "이번 주에는 실제 프로젝트를 배포한다.")))
    with pytest.raises(PlannerError):
        scope.extract_topics(DOC_KO, complete=llm)
    assert len(llm.prompts) == 2               # retried once, as before


# --- stored evidence is the LLM's text ---

def test_stored_evidence_is_the_quote_as_the_llm_wrote_it():
    spaced = "이번 주에는 배운 내용을 실제 프 로젝트에  적용하는 방법을\n다룬다."
    topics = scope.extract_topics(
        DOC_KO, complete=FakeLLM(reply(item("프로젝트 적용", EV_KO1), item("띄어쓰기", spaced),
                                       item("인덱스", EV_KO2))))
    assert [t.evidence for t in topics] == [EV_KO1, spaced, EV_KO2]


def test_parse_topics_uses_the_same_rule():
    topics = scope.parse_topics(reply(item("프로젝트 적용", EV_KO1), item("대조", CONTROL_KO)),
                                DOC_KO)
    assert [(t.title, t.evidence) for t in topics] == [("프로젝트 적용", EV_KO1), ("대조", CONTROL_KO)]


# --- web: PDF-style text through /scope ---

TODAY = date(2026, 12, 1)
SCOPE_HEAD = scope.PROMPT.splitlines()[0]


def make_client(tmp_path, text):
    def llm(prompt):
        assert SCOPE_HEAD in prompt
        return text
    return create_app(tmp_path / "state.json", complete=llm, today_fn=lambda: TODAY).test_client()


def draft(tmp_path):
    return json.loads((tmp_path / "state.draft.json").read_text(encoding="utf-8"))


def test_web_scope_keeps_topics_quoted_across_pdf_line_breaks(tmp_path):
    client = make_client(tmp_path, reply(item("프로젝트 적용", EV_KO1),
                                         item("정규화와 인덱스", EV_KO2, hours=3)))
    resp = client.post("/scope", data={"text": DOC_KO, "deadline": "2026-12-08",
                                       "daily_hours": "2"})
    assert resp.status_code == 302 and resp.headers["Location"].endswith("/topics")
    saved = draft(tmp_path)["topics"]
    assert [(t["title"], t["evidence"]) for t in saved] == [("프로젝트 적용", EV_KO1),
                                                           ("정규화와 인덱스", EV_KO2)]
    body = client.get("/topics").get_data(as_text=True)
    assert "프로젝트 적용" in body and "정규화와 인덱스" in body


def test_pdf_upload_then_scope_keeps_a_topic_split_inside_a_word(tmp_path):
    pdf = text_pdf([["Week 5 lecture notes", "Students implement a binary search t",
                     "ree and compare it with a hash table."],
                    ["Lab reports are due on Monday."]])
    client = make_client(tmp_path, reply(item("Binary search tree", EV_EN1),
                                         item("Lab report", CONTROL_EN)))
    fields = {"text": "", "deadline": "2026-12-08", "daily_hours": "2"}
    up = client.post("/scope/pdf", data={**fields, "pdf": (io.BytesIO(pdf), "notes.pdf")},
                     content_type="multipart/form-data")
    assert up.status_code == 200
    extracted = ("Week 5 lecture notes\nStudents implement a binary search t\n"
                 "ree and compare it with a hash table.\n\nLab reports are due on Monday.")
    assert extracted in up.get_data(as_text=True)
    resp = client.post("/scope", data={**fields, "text": extracted})
    assert resp.status_code == 302
    assert [t["title"] for t in draft(tmp_path)["topics"]] == ["Binary search tree", "Lab report"]
