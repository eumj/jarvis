"""Project 2: scope document -> topics (REQUIREMENTS 1, 3, 4, 6, 10, 11).

LLM reply contract used by these tests: a JSON array (a ```json fence is
allowed), each item {"title": str, "hours": number | null,
"difficulty": 1..3, "evidence": str}. Extra keys such as "date" are ignored.
"""
import importlib
import json

import pytest

from jarvis.planner import PlannerError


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


scope = _need("jarvis.scope")

DOC = (
    "중간고사 범위 안내\n"
    "1장에서는 파이썬 변수와 자료형을 다룬다.\n"
    "2장에서는 조건문과 반복문을 연습한다.\n"
    "3장에서는 함수 정의와 매개변수를 배운다.\n"
    "시험은 12월 15일 오전 10시에 본다.\n"
)
EV1 = "1장에서는 파이썬 변수와 자료형을 다룬다."
EV2 = "2장에서는 조건문과 반복문을 연습한다."
EV3 = "3장에서는 함수 정의와 매개변수를 배운다."


def item(title, hours, difficulty, evidence, **extra):
    return {"title": title, "hours": hours, "difficulty": difficulty,
            "evidence": evidence, **extra}


def reply(*items):
    return json.dumps(list(items), ensure_ascii=False)


GOOD = reply(item("변수와 자료형", 2, 1, EV1),
             item("조건문과 반복문", 3, 2, EV2),
             item("함수", None, 2, EV3))


class FakeLLM:
    """Returns the given replies in order (the last one repeats)."""

    def __init__(self, *replies):
        self.replies = list(replies)
        self.prompts = []

    def __call__(self, prompt):
        self.prompts.append(prompt)
        return self.replies[min(len(self.prompts), len(self.replies)) - 1]


# --- parse_topics (req 3, 4, 6, 10, 11) ---

def test_parse_topics_returns_title_hours_difficulty_evidence():
    topics = scope.parse_topics(GOOD, DOC)
    assert [t.title for t in topics] == ["변수와 자료형", "조건문과 반복문", "함수"]
    assert topics[0].hours == 2 and topics[1].hours == 3
    assert [t.difficulty for t in topics] == [1, 2, 2]
    assert [t.evidence for t in topics] == [EV1, EV2, EV3]


def test_null_hours_marks_topic_needs_check():
    topics = scope.parse_topics(GOOD, DOC)
    assert topics[2].hours is None and topics[2].needs_check is True
    assert topics[0].needs_check is False and topics[1].needs_check is False


def test_topic_with_evidence_not_in_document_is_dropped():
    raw = reply(item("변수와 자료형", 2, 1, EV1),
                item("클래스와 상속", 4, 3, "4장에서는 클래스와 상속을 배운다."))
    topics = scope.parse_topics(raw, DOC)
    assert [t.title for t in topics] == ["변수와 자료형"]


def test_evidence_comparison_ignores_whitespace_differences():
    raw = reply(item("조건문과 반복문", 3, 2, "2장에서는  조건문과\n반복문을   연습한다."))
    topics = scope.parse_topics(raw, DOC)
    assert [t.title for t in topics] == ["조건문과 반복문"]


def test_code_fenced_reply_is_accepted():
    topics = scope.parse_topics("```json\n" + GOOD + "\n```", DOC)
    assert len(topics) == 3


def test_dates_in_llm_reply_are_ignored():
    raw = reply(item("변수와 자료형", 2, 1, EV1, date="2030-01-01", day=40))
    topics = scope.parse_topics(raw, DOC)
    assert len(topics) == 1
    assert not hasattr(topics[0], "date") and not hasattr(topics[0], "day")


@pytest.mark.parametrize("raw", [
    "주제를 찾지 못했습니다.",                                # not JSON
    json.dumps({"title": "변수", "hours": 2}),                 # object, not array
    reply(item("변수와 자료형", 0, 1, EV1)),                   # hours 0
    reply(item("변수와 자료형", -1.5, 1, EV1)),                # hours negative
    reply(item("변수와 자료형", 2, 0, EV1)),                   # difficulty too low
    reply(item("변수와 자료형", 2, 4, EV1)),                   # difficulty too high
    reply(item("", 2, 1, EV1)),                                # empty title
    reply({"hours": 2, "difficulty": 1, "evidence": EV1}),     # no title
    reply({"title": "변수와 자료형", "hours": 2, "difficulty": 1}),  # no evidence
], ids=["not-json", "object", "hours-0", "hours-negative", "difficulty-0",
        "difficulty-4", "empty-title", "no-title", "no-evidence"])
def test_malformed_or_out_of_range_reply_raises_planner_error(raw):
    with pytest.raises(PlannerError):
        scope.parse_topics(raw, DOC)


# --- extract_topics (req 1, 11) ---

@pytest.mark.parametrize("text", ["", "   \n\t  "], ids=["empty", "whitespace"])
def test_empty_document_is_rejected_with_korean_message(text):
    llm = FakeLLM(GOOD)
    with pytest.raises(ValueError, match="범위 문서를 입력하세요"):
        scope.extract_topics(text, llm)
    assert llm.prompts == []


def test_extract_topics_sends_document_to_llm():
    llm = FakeLLM(GOOD)
    topics = scope.extract_topics(DOC, llm)
    assert len(topics) == 3
    assert len(llm.prompts) == 1 and EV2 in llm.prompts[0]


def test_extract_topics_retries_once_after_bad_reply():
    llm = FakeLLM("형식이 틀린 응답", GOOD)
    topics = scope.extract_topics(DOC, llm)
    assert len(topics) == 3 and len(llm.prompts) == 2


def test_extract_topics_fails_after_retry_with_bad_format():
    llm = FakeLLM("형식이 틀린 응답")
    with pytest.raises(PlannerError):
        scope.extract_topics(DOC, llm)
    assert len(llm.prompts) == 2


def test_extract_topics_fails_after_retry_with_out_of_range_values():
    llm = FakeLLM(reply(item("변수와 자료형", 0, 5, EV1)))
    with pytest.raises(PlannerError):
        scope.extract_topics(DOC, llm, retries=1)
    assert len(llm.prompts) == 2


def test_extract_topics_drops_invented_topics():
    llm = FakeLLM(reply(item("함수", 2, 2, EV3),
                        item("데코레이터", 2, 3, "5장에서는 데코레이터를 배운다.")))
    topics = scope.extract_topics(DOC, llm)
    assert [t.title for t in topics] == ["함수"]
