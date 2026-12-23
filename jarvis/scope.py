"""Scope document -> study topics, extracted by an LLM and checked by code.

The LLM only proposes topics. Code checks the reply's shape and ranges, and
keeps a topic only if its evidence sentence really appears in the document.
Dates are never taken from the reply: scheduling is done in jarvis.scheduler.
"""
import json
import re
from dataclasses import dataclass

from jarvis.planner import PlannerError, openrouter_complete

MAX_TOPICS = 40
MAX_TOPIC_HOURS = 100
MAX_TITLE_LEN = 80

PROMPT = """다음은 공부 범위 또는 과제 안내 문서입니다. 시험이나 과제를 위해 공부해야 할 주제 목록을 만들어 주세요.

규칙:
- JSON 배열만 출력하세요. 설명은 쓰지 마세요.
- 각 원소: {{"title": 짧은 주제 이름, "hours": 예상 공부 시간(시간 단위 숫자) 또는 null, "difficulty": 1~3 정수, "evidence": 근거 문장}}
- evidence는 문서에 있는 문장을 한 글자도 바꾸지 말고 그대로 복사하세요.
- 문서에 실제로 나오는 주제만 쓰세요. 일정, 제출 방법, 시험 시각 같은 안내는 주제가 아닙니다.
- hours는 대학생이 그 주제를 처음 공부해 시험이나 과제를 해낼 수준까지 걸리는 시간을 추정해 숫자로 쓰세요. 문서에 시간이 적혀 있지 않아도 주제의 분량과 난이도로 추정하면 됩니다. 사용자가 화면에서 고칠 수 있습니다.
- hours를 null로 두는 것은 주제가 너무 막연해서 크기를 전혀 가늠할 수 없을 때뿐입니다.
- 날짜나 요일은 정하지 마세요. 일정은 프로그램이 짭니다.

문서:
<<<
{document}
>>>"""


@dataclass
class Topic:
    title: str
    hours: float | None      # None means the user must decide (needs_check)
    difficulty: int          # 1..3
    evidence: str            # a sentence found in the document
    needs_check: bool = False


def _squash(s: str) -> str:
    """Remove all whitespace so line breaks, double spaces and words split across
    lines (common in PDF text, e.g. "프\\n로젝트") do not matter (P8). Every other
    character must still match exactly."""
    return re.sub(r"\s+", "", s)


def _load_array(raw: str) -> list:
    text = re.sub(r"^```(?:json)?\s*|\s*```$", "", (raw or "").strip())
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        start, end = text.find("["), text.rfind("]")
        if start == -1 or end <= start:
            raise PlannerError("응답에서 JSON 배열을 찾지 못했습니다.")
        try:
            data = json.loads(text[start:end + 1])
        except json.JSONDecodeError as e:
            raise PlannerError(f"JSON 형식 오류: {e}") from e
    if not isinstance(data, list):
        raise PlannerError("응답이 JSON 배열이 아닙니다.")
    if not data or len(data) > MAX_TOPICS:
        raise PlannerError(f"주제 수가 비정상입니다 ({len(data)}개).")
    return data


def _is_number(x) -> bool:
    return isinstance(x, (int, float)) and not isinstance(x, bool)


def _check_item(r) -> Topic:
    if not isinstance(r, dict):
        raise PlannerError(f"주제 항목이 객체가 아닙니다: {r!r}")
    title, hours = r.get("title"), r.get("hours")
    difficulty, evidence = r.get("difficulty"), r.get("evidence")
    if not isinstance(title, str) or not title.strip():
        raise PlannerError(f"주제 제목이 없습니다: {r!r}")
    if len(title.strip()) > MAX_TITLE_LEN:
        raise PlannerError(f"주제 제목이 너무 깁니다: {title[:30]}...")
    if hours is not None and (not _is_number(hours) or not 0 < hours <= MAX_TOPIC_HOURS):
        raise PlannerError(f"공부 시간이 범위를 벗어났습니다: {r!r}")
    if not _is_number(difficulty) or difficulty not in (1, 2, 3):
        raise PlannerError(f"난이도는 1~3이어야 합니다: {r!r}")
    if not isinstance(evidence, str) or not evidence.strip():
        raise PlannerError(f"근거 문장이 없습니다: {r!r}")
    return Topic(title=title.strip(), hours=None if hours is None else float(hours),
                 difficulty=int(difficulty), evidence=evidence.strip(),
                 needs_check=hours is None)


def parse_topics(raw: str, source: str) -> list[Topic]:
    """Validate the LLM reply against the source document.

    Raises PlannerError if the reply is malformed or out of range. Topics whose
    evidence is not in `source` (ignoring whitespace) are dropped; if none are
    left that is also an error, so the caller can retry.
    """
    items = [_check_item(r) for r in _load_array(raw)]
    doc = _squash(source)
    kept = [t for t in items if _squash(t.evidence) in doc]
    if not kept:
        raise PlannerError("근거 문장이 문서에 있는 주제가 하나도 없습니다.")
    return kept


def extract_topics(text: str, complete=None, retries: int = 1) -> list[Topic]:
    """Ask the LLM for topics; retry once on an invalid reply, then PlannerError.

    `complete` is a prompt -> text function (OpenRouter by default). Errors
    raised by `complete` itself (network, key) are passed on without retrying.
    """
    if not text or not text.strip():
        raise ValueError("범위 문서를 입력하세요.")
    complete = complete or openrouter_complete
    prompt = PROMPT.format(document=text.strip())
    last_error = None
    for _ in range(retries + 1):
        reply = complete(prompt)
        try:
            return parse_topics(reply, text)
        except PlannerError as e:
            last_error = e
    raise PlannerError(f"주제 추출 실패 (재시도 후에도): {last_error}")
