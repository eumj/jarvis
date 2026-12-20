"""Study materials and quizzes for one topic (REQUIREMENTS L1-L5).

The LLM writes the material and the questions. Code checks the reply (counts,
four distinct choices, answer index, no links), and code grades the quiz: the
answers stay on the server and the LLM never grades.
"""
import json
import re
from dataclasses import dataclass

from jarvis.planner import PlannerError, openrouter_complete

PASS_SCORE = 0.6
MAX_SOURCE_CHARS = 20000
REVIEW_PREFIX = "보충 복습: "

OBJECTIVES = (2, 5)
QUESTIONS = (3, 5)
MAX_KEYWORDS = 5
CHOICES = 4

PART_RE = re.compile(r"^(.*) \(\d+/\d+\)$")     # "주제 (2/3)": a piece of a split topic

PROMPT = """대학생의 공부를 돕는 튜터로서 아래 주제 하나에 대한 공부 자료와 확인 문제를 만드세요.

주제: {topic}
범위 문서에서 이 주제의 근거 문장: {evidence}

범위 문서 원문 (이 범위 안의 내용만 다루세요):
---
{source}
---

규칙:
- 학습 목표 {o_min}~{o_max}개: "~할 수 있다" 형태의 짧은 문장.
- summary: 핵심 개념 설명. 처음 배우는 학생이 이해하도록 쉽게, 500~900자.
- 문자열 안의 큰따옴표와 줄바꿈은 JSON 규칙대로 \\"와 \\n으로 쓰세요.
- example: 개념을 보여 주는 구체적인 예제 하나(코드, 계산, 사례 중 주제에 맞는 것).
- quiz: 확인 문제 {q_min}~{q_max}개. 문제마다 보기 정확히 {choices}개, 서로 다른 내용, 정답은 하나.
  answer는 정답 보기의 번호이며 0부터 셉니다. explain에는 왜 그것이 정답인지 한두 문장.
- keywords: 더 찾아볼 검색어 0~{k_max}개. 링크(URL)는 절대 쓰지 마세요. 자료 어디에도 http 주소를 넣지 마세요.
- 범위 문서에 없는 다른 주제로 넘어가지 마세요. 확실하지 않은 사실은 쓰지 마세요.
- 모두 한국어로 쓰고, JSON 객체 하나만 출력하세요. 설명이나 코드블록은 쓰지 마세요.
형식: {{"objectives": ["..."], "summary": "...", "example": "...",
"quiz": [{{"q": "...", "choices": ["...", "...", "...", "..."], "answer": 0, "explain": "..."}}],
"keywords": ["..."]}}"""


@dataclass
class Question:
    q: str
    choices: list[str]       # exactly CHOICES
    answer: int              # 0-based index into choices
    explain: str


@dataclass
class Lesson:
    topic: str
    objectives: list[str]
    summary: str
    example: str
    quiz: list[Question]
    keywords: list[str]


def lesson_key(title: str) -> str:
    """The topic a task belongs to: split pieces and supplementary reviews share it."""
    title = title.strip()
    if title.startswith(REVIEW_PREFIX):
        title = title[len(REVIEW_PREFIX):].strip()
    m = PART_RE.match(title)
    return m.group(1) if m else title


def build_lesson_prompt(topic: str, evidence: str, source: str) -> str:
    source = (source or "").strip()[:MAX_SOURCE_CHARS] or "(원문 없음: 근거 문장과 주제 제목만 참고하세요)"
    return PROMPT.format(topic=topic, evidence=evidence or "(없음)", source=source,
                         o_min=OBJECTIVES[0], o_max=OBJECTIVES[1], q_min=QUESTIONS[0],
                         q_max=QUESTIONS[1], choices=CHOICES, k_max=MAX_KEYWORDS)


# --- parse ---------------------------------------------------------------------

def _json_object(raw: str) -> dict:
    text = re.sub(r"^```(?:json)?\s*|\s*```$", "", (raw or "").strip())
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        start, end = text.find("{"), text.rfind("}")
        if start == -1 or end <= start:
            raise PlannerError("응답에서 JSON 객체를 찾지 못했습니다.")
        try:
            data = json.loads(text[start:end + 1])
        except json.JSONDecodeError as e:
            raise PlannerError(f"JSON 형식 오류: {e}") from e
    if not isinstance(data, dict):
        raise PlannerError("응답이 JSON 객체가 아닙니다.")
    return data


def _text(value, what: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise PlannerError(f"{what}이(가) 비어 있습니다.")
    if "http" in value.lower():
        raise PlannerError(f"{what}에 링크가 들어 있습니다. 링크는 쓰지 않습니다.")
    return value.strip()


def _texts(value, what: str, lo: int, hi: int) -> list[str]:
    if not isinstance(value, list) or not lo <= len(value) <= hi:
        n = len(value) if isinstance(value, list) else "형식 오류"
        raise PlannerError(f"{what}은(는) {lo}~{hi}개여야 합니다 ({n}).")
    return [_text(v, what) for v in value]


def _question(raw, i: int) -> Question:
    if not isinstance(raw, dict):
        raise PlannerError(f"{i + 1}번 문제 형식이 올바르지 않습니다.")
    q = _text(raw.get("q"), f"{i + 1}번 문제")
    choices = _texts(raw.get("choices"), f"{i + 1}번 문제의 보기", CHOICES, CHOICES)
    if len(set(choices)) != CHOICES:
        raise PlannerError(f"{i + 1}번 문제에 같은 보기가 있습니다.")
    answer = raw.get("answer")
    if not isinstance(answer, int) or isinstance(answer, bool) or not 0 <= answer < CHOICES:
        raise PlannerError(f"{i + 1}번 문제의 정답 번호가 0~{CHOICES - 1}이 아닙니다: {answer!r}")
    explain = _text(raw.get("explain"), f"{i + 1}번 문제의 해설")
    return Question(q, choices, answer, explain)


def parse_lesson(raw: str, topic: str) -> Lesson:
    """Validate the LLM reply. Raises PlannerError on any rule violation (L2)."""
    data = _json_object(raw)
    objectives = _texts(data.get("objectives"), "학습 목표", *OBJECTIVES)
    summary = _text(data.get("summary"), "핵심 설명")
    example = _text(data.get("example"), "예제")
    quiz_raw = data.get("quiz")
    if not isinstance(quiz_raw, list) or not QUESTIONS[0] <= len(quiz_raw) <= QUESTIONS[1]:
        raise PlannerError(f"확인 문제는 {QUESTIONS[0]}~{QUESTIONS[1]}개여야 합니다.")
    quiz = [_question(q, i) for i, q in enumerate(quiz_raw)]
    keywords = _texts(data.get("keywords") or [], "검색어", 0, MAX_KEYWORDS)
    return Lesson(topic, objectives, summary, example, quiz, keywords)


def generate_lesson(topic: str, evidence: str, source: str, complete=None,
                    retries: int = 1) -> Lesson:
    """Ask the LLM; retry once on an invalid reply, then raise PlannerError."""
    complete = complete or openrouter_complete
    prompt = build_lesson_prompt(topic, evidence, source)
    last_error = None
    for attempt in range(retries + 1):
        p = prompt if attempt == 0 else (
            f"{prompt}\n\n직전 응답은 거부되었습니다: {last_error}\n규칙을 지켜 다시 답하세요.")
        reply = complete(p)          # a failed call raises PlannerError itself
        try:
            return parse_lesson(reply, topic)
        except PlannerError as e:
            last_error = e
    raise PlannerError(f"공부 자료 생성 실패 (재시도 후에도): {last_error}")


def lesson_from_dict(d: dict) -> Lesson:
    """Rebuild a saved lesson (asdict form) from state.lessons."""
    return Lesson(d["topic"], list(d["objectives"]), d["summary"], d["example"],
                  [Question(**q) for q in d["quiz"]], list(d.get("keywords", [])))


# --- grade ---------------------------------------------------------------------

def grade(lesson: Lesson, answers: list) -> dict:
    """Score the answers (chosen choice index or None per question) in code."""
    results = []
    for i, q in enumerate(lesson.quiz):
        chosen = answers[i] if i < len(answers) else None
        results.append({"chosen": chosen, "answer": q.answer,
                        "correct": chosen is not None and chosen == q.answer,
                        "explain": q.explain})
    total = len(lesson.quiz)
    correct = sum(r["correct"] for r in results)
    score = correct / total if total else 0.0
    return {"correct": correct, "total": total, "score": score,
            "passed": score >= PASS_SCORE - 1e-9, "results": results}
