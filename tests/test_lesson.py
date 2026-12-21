"""Study materials and quizzes: jarvis.lesson, models.record_quiz, agent add_review
(REQUIREMENTS L1-L8, PLAN.md section 5).

Contracts used by these tests (from PLAN.md section 5):
- jarvis.lesson: PASS_SCORE = 0.6, MAX_SOURCE_CHARS = 20000, Question(q, choices,
  answer, explain), Lesson(topic, objectives, summary, example, quiz, keywords),
  lesson_key, build_lesson_prompt, parse_lesson, generate_lesson, grade.
- LLM lesson reply: {"objectives": [...], "summary": str, "example": str,
  "quiz": [{"q", "choices": 4 strings, "answer": 0..3, "explain"}], "keywords": [...]}.
  keywords may be missing (= []). A ```json block or text around the object is fine.
- grade() returns {"correct", "total", "score", "passed", "results": [{"chosen",
  "answer", "correct", "explain"}]}; a missing answer (None) is wrong.
- Task.quiz_score (None), Task.quiz_attempts (0), State.lessons ({}),
  models.record_quiz(state, task_id, result, today) -> {"passed", "score", "reward"}.
- agent: ACTIONS unchanged, STUDY_ACTIONS = ("add_review",), ALL_ACTIONS,
  REVIEW_PREFIX = "보충 복습: ", observe()["weak"], add_review apply/reject rules.
No network: every LLM is a fake.
"""
import copy
import importlib
import json
from datetime import date

import pytest

from jarvis import models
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


lesson = _need("jarvis.lesson")
agent = _need("jarvis.agent")

TODAY = date(2026, 12, 5)
TOPIC = "예외 처리"
EVIDENCE = "2주차에는 예외 처리 방법을 연습한다."
SOURCE = "파이썬 기초 안내문\n1주차에는 리스트를 익힌다.\n" + EVIDENCE + "\n과제는 금요일까지 낸다."


# --- fakes and builders -------------------------------------------------------

class FakeLLM:
    """Returns the given replies in order (the last one repeats)."""

    def __init__(self, *replies):
        self.replies = list(replies)
        self.prompts = []

    def __call__(self, prompt):
        self.prompts.append(prompt)
        reply = self.replies[min(len(self.prompts), len(self.replies)) - 1]
        if isinstance(reply, Exception):
            raise reply
        return reply


def question(i=0, answer=1):
    return {"q": f"문제 {i}: try 블록에서 예외가 나면 어디로 가나요?",
            "choices": [f"보기{i}-가", f"보기{i}-나", f"보기{i}-다", f"보기{i}-라"],
            "answer": answer, "explain": f"해설 {i}: except 블록으로 넘어간다."}


def lesson_dict(n_obj=3, n_quiz=3, n_kw=2, **over):
    d = {"objectives": [f"목표 {i}" for i in range(n_obj)],
         "summary": "try/except로 오류를 잡아 프로그램이 멈추지 않게 한다.",
         "example": "try:\n    int('a')\nexcept ValueError:\n    print('숫자가 아님')",
         "quiz": [question(i) for i in range(n_quiz)],
         "keywords": [f"파이썬 예외 {i}" for i in range(n_kw)]}
    d.update(over)
    return d


def reply(d):
    return json.dumps(d, ensure_ascii=False)


def make_lesson(answers=(1, 2, 0, 3)):
    """A Lesson built directly from the dataclasses (no LLM, no parsing)."""
    quiz = [lesson.Question(q=f"문제 {i}", choices=["가", "나", "다", "라"],
                            answer=a, explain=f"해설 {i}")
            for i, a in enumerate(answers)]
    return lesson.Lesson(topic=TOPIC, objectives=["목표 1", "목표 2"], summary="설명",
                         example="예제", quiz=quiz, keywords=[])


# =============================================================================
# jarvis.lesson
# =============================================================================

def test_constants():
    assert lesson.PASS_SCORE == 0.6
    assert lesson.MAX_SOURCE_CHARS == 20000


# --- lesson_key (L4) ---

@pytest.mark.parametrize("title, key", [
    ("예외 처리", "예외 처리"),
    ("예외 처리 (2/3)", "예외 처리"),
    ("예외 처리 (1/2)", "예외 처리"),
    ("보충 복습: 예외 처리", "예외 처리"),
    ("큐 (선형 큐, 원형 큐)", "큐 (선형 큐, 원형 큐)"),     # not a "(k/n)" piece
])
def test_lesson_key_maps_pieces_and_reviews_to_the_topic(title, key):
    assert lesson.lesson_key(title) == key


# --- build_lesson_prompt (L3) ---

def test_prompt_contains_topic_evidence_and_source():
    p = lesson.build_lesson_prompt(TOPIC, EVIDENCE, SOURCE)
    assert TOPIC in p and EVIDENCE in p
    assert "1주차에는 리스트를 익힌다." in p and "과제는 금요일까지 낸다." in p


def test_prompt_works_without_source_for_old_plans():
    p = lesson.build_lesson_prompt(TOPIC, EVIDENCE, "")
    assert TOPIC in p and EVIDENCE in p


# --- parse_lesson (L1, L2) ---

def test_parse_lesson_reads_a_valid_reply():
    d = lesson_dict()
    les = lesson.parse_lesson(reply(d), TOPIC)
    assert les.topic == TOPIC
    assert les.objectives == d["objectives"]
    assert les.summary == d["summary"] and les.example == d["example"]
    assert les.keywords == d["keywords"]
    assert len(les.quiz) == 3
    q = les.quiz[0]
    assert isinstance(q, lesson.Question)
    assert (q.q, q.choices, q.answer, q.explain) == (
        d["quiz"][0]["q"], d["quiz"][0]["choices"], 1, d["quiz"][0]["explain"])


def test_parse_lesson_reads_json_inside_a_code_block_with_text_around():
    raw = "다음은 자료입니다.\n```json\n" + reply(lesson_dict()) + "\n```\n이상입니다."
    les = lesson.parse_lesson(raw, TOPIC)
    assert len(les.quiz) == 3 and len(les.objectives) == 3


def test_parse_lesson_keywords_may_be_missing():
    d = lesson_dict()
    del d["keywords"]
    assert lesson.parse_lesson(reply(d), TOPIC).keywords == []


@pytest.mark.parametrize("n_obj, n_quiz, n_kw", [(2, 3, 0), (5, 5, 5)],
                         ids=["minimum", "maximum"])
def test_parse_lesson_accepts_the_count_boundaries(n_obj, n_quiz, n_kw):
    les = lesson.parse_lesson(reply(lesson_dict(n_obj, n_quiz, n_kw)), TOPIC)
    assert (len(les.objectives), len(les.quiz), len(les.keywords)) == (n_obj, n_quiz, n_kw)


def _bad(**over):
    return reply(lesson_dict(**over))


def _bad_question(**qover):
    q = question(0)
    q.update(qover)
    return reply(lesson_dict(quiz=[q, question(1), question(2)]))


@pytest.mark.parametrize("raw", [
    _bad(n_obj=1),
    _bad(n_obj=6),
    _bad(n_quiz=2),
    _bad(n_quiz=6),
    _bad(n_kw=6),
    _bad_question(choices=["가", "나", "다"]),
    _bad_question(choices=["가", "나", "다", "라", "마"]),
    _bad_question(choices=["가", "나", "가", "라"]),
    _bad_question(answer=4),
    _bad_question(answer=-1),
    _bad(summary=""),
    _bad(summary="   "),
    _bad(example=""),
    _bad(objectives=["목표 1", ""]),
    _bad_question(q=""),
    _bad_question(choices=["가", "", "다", "라"]),
    _bad_question(explain=""),
    _bad(keywords=["파이썬", ""]),
    _bad(summary="자세한 내용은 http://example.com 참고"),
    _bad_question(explain="https://docs.python.org 에 있다"),
    _bad(keywords=["https://example.com/except"]),
    "자료를 만들 수 없습니다",
    json.dumps([lesson_dict()], ensure_ascii=False),
], ids=["objectives-1", "objectives-6", "quiz-2", "quiz-6", "keywords-6",
        "choices-3", "choices-5", "duplicate-choices", "answer-4", "answer-negative",
        "empty-summary", "blank-summary", "empty-example", "empty-objective",
        "empty-question", "empty-choice", "empty-explain", "empty-keyword",
        "http-in-summary", "http-in-explain", "http-in-keyword",
        "not-json", "array-not-object"])
def test_parse_lesson_rejects_rule_violations(raw):
    with pytest.raises(PlannerError):
        lesson.parse_lesson(raw, TOPIC)


# --- generate_lesson (L2, L3) ---

def test_generate_lesson_returns_a_lesson_from_one_call():
    llm = FakeLLM(reply(lesson_dict()))
    les = lesson.generate_lesson(TOPIC, EVIDENCE, SOURCE, llm)
    assert les.topic == TOPIC and len(les.quiz) == 3
    assert len(llm.prompts) == 1
    assert TOPIC in llm.prompts[0] and EVIDENCE in llm.prompts[0]
    assert "과제는 금요일까지 낸다." in llm.prompts[0]


def test_generate_lesson_retries_once_after_an_invalid_reply():
    llm = FakeLLM(_bad(n_quiz=1), reply(lesson_dict()))
    les = lesson.generate_lesson(TOPIC, EVIDENCE, SOURCE, llm)
    assert len(les.quiz) == 3
    assert len(llm.prompts) == 2


def test_generate_lesson_fails_after_one_retry():
    llm = FakeLLM("엉뚱한 응답")
    with pytest.raises(PlannerError):
        lesson.generate_lesson(TOPIC, EVIDENCE, SOURCE, llm)
    assert len(llm.prompts) == 2


def test_generate_lesson_passes_on_llm_call_failure_as_planner_error():
    llm = FakeLLM(PlannerError("API 호출 실패 (HTTP 500)."))
    with pytest.raises(PlannerError):
        lesson.generate_lesson(TOPIC, EVIDENCE, SOURCE, llm)


# --- grade (L5) ---

def test_grade_all_correct():
    r = lesson.grade(make_lesson((1, 2, 0)), [1, 2, 0])
    assert (r["correct"], r["total"]) == (3, 3)
    assert r["score"] == pytest.approx(1.0) and r["passed"] is True


def test_grade_reports_each_question():
    les = make_lesson((1, 2, 0))
    r = lesson.grade(les, [1, 3, 0])
    assert (r["correct"], r["total"]) == (2, 3)
    assert r["score"] == pytest.approx(2 / 3) and r["passed"] is True
    assert len(r["results"]) == 3
    assert r["results"][1] == {"chosen": 3, "answer": 2, "correct": False,
                               "explain": "해설 1"}
    assert r["results"][0]["correct"] is True and r["results"][0]["chosen"] == 1


def test_grade_fails_below_threshold():
    r = lesson.grade(make_lesson((1, 2, 0)), [0, 2, 1])
    assert r["correct"] == 1
    assert r["score"] == pytest.approx(1 / 3) and r["passed"] is False


def test_grade_exactly_sixty_percent_passes():
    r = lesson.grade(make_lesson((0, 1, 2, 3, 0)), [0, 1, 2, 0, 1])
    assert r["score"] == pytest.approx(0.6) and r["passed"] is True


def test_grade_counts_missing_answers_as_wrong():
    les = make_lesson((1, 2, 0, 3))
    r = lesson.grade(les, [1, None])            # shorter than the quiz
    assert (r["correct"], r["total"]) == (1, 4)
    assert r["score"] == pytest.approx(0.25) and r["passed"] is False
    assert [x["chosen"] for x in r["results"]] == [1, None, None, None]
    assert [x["correct"] for x in r["results"]] == [True, False, False, False]


def test_grade_with_no_answers_scores_zero():
    r = lesson.grade(make_lesson((1, 2, 0)), [])
    assert r["correct"] == 0 and r["score"] == pytest.approx(0.0) and not r["passed"]


# =============================================================================
# jarvis.models (L6)
# =============================================================================

D1 = date(2026, 12, 1)
PASS = {"correct": 3, "total": 4, "score": 0.75, "passed": True, "results": []}
FAIL = {"correct": 2, "total": 4, "score": 0.5, "passed": False, "results": []}


def test_new_quiz_fields_have_defaults():
    t = models.Task(1, None, "읽기", "2026-12-01")
    assert t.quiz_score is None and t.quiz_attempts == 0
    a, b = models.State(), models.State()
    assert a.lessons == {}
    a.lessons["x"] = {}
    assert b.lessons == {}


def test_old_state_file_without_new_fields_still_loads(tmp_path):
    old = {"goals": [{"id": 1, "title": "범위"}],
           "tasks": [{"id": 2, "goal_id": 1, "title": "예외 처리", "due": "2026-12-01",
                      "difficulty": 2, "kind": "normal", "done": False, "hours": 2,
                      "evidence": EVIDENCE, "completed_on": None}],
           "xp": 0, "points": 0, "streak": 0, "last_done": None, "inventory": [],
           "equipped": {}, "next_id": 3,
           "study": {"deadline": "2026-12-08", "daily_hours": 2, "goal_id": 1},
           "decisions": []}
    p = tmp_path / "state.json"
    p.write_text(json.dumps(old, ensure_ascii=False), encoding="utf-8")
    s = models.load(p)
    assert s.tasks[0].quiz_score is None and s.tasks[0].quiz_attempts == 0
    assert s.lessons == {}


def test_quiz_fields_and_lessons_survive_save_and_load(tmp_path):
    s = models.State()
    t = models.add_task(s, TOPIC, D1, 2)
    t.quiz_score, t.quiz_attempts = 0.5, 2
    s.lessons = {TOPIC: lesson_dict()}
    p = tmp_path / "state.json"
    models.save(s, p)
    loaded = models.load(p)
    assert loaded == s
    assert loaded.tasks[0].quiz_score == 0.5 and loaded.tasks[0].quiz_attempts == 2


def _twin():
    s = models.State()
    models.add_task(s, "끝낸 항목", date(2026, 11, 30), 1)
    t = models.add_task(s, TOPIC, D1, 2)
    models.complete_task(s, 1, date(2026, 11, 30))       # streak continues on D1
    return s, t.id


def test_record_quiz_pass_completes_with_the_same_reward_as_complete_task():
    s, tid = _twin()
    other = copy.deepcopy(s)
    expected = models.complete_task(other, tid, D1)

    r = models.record_quiz(s, tid, PASS, D1)

    t = next(x for x in s.tasks if x.id == tid)
    assert r["passed"] is True and r["score"] == pytest.approx(0.75)
    assert r["reward"] == expected
    assert t.done and t.completed_on == "2026-12-01"
    assert t.quiz_score == pytest.approx(0.75) and t.quiz_attempts == 1
    assert (s.xp, s.points, s.streak, s.last_done) == (
        other.xp, other.points, other.streak, other.last_done)


def test_record_quiz_fail_keeps_task_open_and_stores_score():
    s, tid = _twin()
    money = (s.xp, s.points, s.streak, s.last_done)

    r = models.record_quiz(s, tid, FAIL, D1)

    t = next(x for x in s.tasks if x.id == tid)
    assert r["passed"] is False and r["score"] == pytest.approx(0.5)
    assert r["reward"] is None
    assert not t.done and t.completed_on is None
    assert t.quiz_score == pytest.approx(0.5) and t.quiz_attempts == 1
    assert (s.xp, s.points, s.streak, s.last_done) == money


def test_record_quiz_retry_increments_attempts_and_then_completes():
    s, tid = _twin()
    models.record_quiz(s, tid, FAIL, D1)
    r = models.record_quiz(s, tid, PASS, D1)
    t = next(x for x in s.tasks if x.id == tid)
    assert r["passed"] is True and r["reward"] is not None
    assert t.done and t.quiz_attempts == 2 and t.quiz_score == pytest.approx(0.75)


def test_record_quiz_on_done_task_updates_score_only():
    s, tid = _twin()
    models.complete_task(s, tid, D1)
    money = (s.xp, s.points, s.streak, s.last_done)

    r = models.record_quiz(s, tid, FAIL, D1)

    t = next(x for x in s.tasks if x.id == tid)
    assert r["reward"] is None
    assert t.done and t.completed_on == "2026-12-01"
    assert t.quiz_score == pytest.approx(0.5) and t.quiz_attempts == 1
    assert (s.xp, s.points, s.streak, s.last_done) == money

    r = models.record_quiz(s, tid, PASS, D1)
    assert r["reward"] is None and t.quiz_attempts == 2
    assert (s.xp, s.points, s.streak, s.last_done) == money


def test_record_quiz_rejects_review_task():
    s = models.State()
    rv = models.add_task(s, "전체 복습", D1, 2, kind="review")
    before = copy.deepcopy(s)
    with pytest.raises(ValueError):
        models.record_quiz(s, rv.id, PASS, D1)
    assert s == before


def test_record_quiz_rejects_unknown_task():
    s = models.State()
    with pytest.raises(KeyError):
        models.record_quiz(s, 99, PASS, D1)


# =============================================================================
# jarvis.agent: weak observation and add_review (L7, L8)
# =============================================================================

def _task(s, title, due, hours, kind="normal", difficulty=2, score=None, evidence=""):
    t = models.add_task(s, title, due, difficulty, goal_id=s.study.get("goal_id"), kind=kind)
    t.hours, t.quiz_score, t.evidence = hours, score, evidence
    if score is not None:
        t.quiz_attempts = 1
    return t


def weak_state():
    """Deadline 12/10, 3h a day, today 12/5. Study days 12/5-12/8, review 12/9.

    Ids: goal=1, A=2 (weak 0.25, 3h), B=3 (weak 0.5, 2h), C=4 (0.8), D=5 (no score),
    E=6 (done, 0.3), review=7. Load: 12/5 3h (full), 12/6 2h, 12/7 1h, 12/8 2h.
    """
    s = models.State()
    g = models.add_goal(s, "범위")
    s.study = {"deadline": "2026-12-10", "daily_hours": 3, "goal_id": g.id}
    _task(s, "A 변수", date(2026, 12, 5), 3, difficulty=2, score=0.25, evidence="A 근거 문장")
    _task(s, "B 조건문", date(2026, 12, 6), 2, difficulty=3, score=0.5, evidence="B 근거 문장")
    _task(s, "C 반복문", date(2026, 12, 7), 1, score=0.8)
    _task(s, "D 함수", date(2026, 12, 8), 2)
    e = _task(s, "E 모듈", date(2026, 12, 4), 1, score=0.3)
    _task(s, "전체 복습", date(2026, 12, 9), 3, kind="review")
    models.complete_task(s, e.id, date(2026, 12, 4))
    return s


A, B, C, D, E, REVIEW = 2, 3, 4, 5, 6, 7


def roomy_state(*hours_list):
    """Deadline 12/10, 8h a day, one weak task per given hours on 12/5; lots of room."""
    s = models.State()
    g = models.add_goal(s, "범위")
    s.study = {"deadline": "2026-12-10", "daily_hours": 8, "goal_id": g.id}
    ids = [_task(s, f"주제{i}", date(2026, 12, 5), h, score=0.2).id
           for i, h in enumerate(hours_list)]
    _task(s, "전체 복습", date(2026, 12, 9), 2, kind="review")
    return s, ids


def no_room_state():
    """Deadline 12/8, 2h a day, today 12/5. Study days 12/5-12/6 are full up to the
    24h hard limit (H6, 12/21: going over the 2h recommendation alone is allowed now).
    The review day 12/7 has room, but add_review may not use it."""
    s = models.State()
    g = models.add_goal(s, "범위")
    s.study = {"deadline": "2026-12-08", "daily_hours": 2, "goal_id": g.id}
    x = _task(s, "X 재귀", date(2026, 12, 5), 2, score=0.3)
    _task(s, "W 실습", date(2026, 12, 5), 22)
    _task(s, "Y 정렬", date(2026, 12, 6), 24)
    _task(s, "전체 복습", date(2026, 12, 7), 1, kind="review")
    return s, x.id


def task(s, task_id):
    return next(t for t in s.tasks if t.id == task_id)


def rewards(s):
    return (s.xp, s.points, s.streak, s.last_done,
            copy.deepcopy(s.inventory), dict(s.equipped))


def action_json(action, targets, reason="이유", question=""):
    d = {"action": action, "targets": targets, "reason": reason}
    if question:
        d["question"] = question
    return json.dumps(d, ensure_ascii=False)


def add_review(targets, reason="점수가 낮다"):
    return agent.Action("add_review", list(targets), reason)


# --- constants ---

def test_action_constants():
    assert agent.ACTIONS == ("carry_over", "split", "reprioritize", "ask", "no_action")
    assert agent.STUDY_ACTIONS == ("add_review",)
    assert agent.ALL_ACTIONS == agent.ACTIONS + agent.STUDY_ACTIONS
    assert agent.REVIEW_PREFIX == "보충 복습: "


# --- observe ---

def test_observe_lists_weak_tasks():
    s = weak_state()
    before = copy.deepcopy(s)
    weak = agent.observe(s, TODAY)["weak"]
    assert sorted(weak, key=lambda w: w["id"]) == [
        {"id": A, "title": "A 변수", "score": 0.25},
        {"id": B, "title": "B 조건문", "score": 0.5},
    ]
    assert s == before


def test_weak_excludes_scores_at_the_pass_line_and_review_tasks():
    s, _ = roomy_state()
    _task(s, "경계", date(2026, 12, 6), 1, score=0.6)
    rv = next(t for t in s.tasks if t.kind == "review")
    rv.quiz_score = 0.1
    assert agent.observe(s, TODAY)["weak"] == []


def test_weak_is_empty_without_any_quiz_scores():
    s = models.State()
    s.study = {"deadline": "2026-12-10", "daily_hours": 3}
    _task(s, "A", date(2026, 12, 5), 2)
    _task(s, "전체 복습", date(2026, 12, 9), 2, kind="review")
    assert agent.observe(s, TODAY)["weak"] == []


# --- parse / prompt ---

def test_parse_action_accepts_add_review():
    a = agent.parse_action(action_json("add_review", [A], "A 점수가 25%다"), weak_state())
    assert (a.kind, a.targets, a.reason) == ("add_review", [A], "A 점수가 25%다")


def test_prompt_explains_add_review_and_shows_weak_tasks():
    s = weak_state()
    p = agent.build_prompt(agent.observe(s, TODAY), s)
    assert "add_review" in p
    assert "weak" in p


def test_decide_lists_all_actions_including_add_review():
    s = weak_state()
    llm = FakeLLM(action_json("add_review", [A], "A 점수가 낮다"))
    a = agent.decide(agent.observe(s, TODAY), s, llm)
    assert a.kind == "add_review" and a.targets == [A]
    assert all(kind in llm.prompts[0] for kind in agent.ALL_ACTIONS)


# --- apply add_review ---

def test_add_review_adds_a_half_length_task_on_the_earliest_day_with_room():
    s = weak_state()
    money, old = rewards(s), copy.deepcopy(s.tasks)
    n_before = len(s.tasks)

    changes = agent.apply_action(s, add_review([A]), TODAY)

    assert len(s.tasks) == n_before + 1
    new = s.tasks[-1]
    assert new.title == "보충 복습: A 변수"
    assert new.kind == "normal" and not new.done
    assert new.hours == pytest.approx(1.5)              # 3h / 2
    assert new.due == "2026-12-07"                      # 12/5 full, 12/6 has only 1h
    assert new.difficulty == 2 and new.evidence == "A 근거 문장"
    assert new.goal_id == task(s, A).goal_id
    assert new.quiz_score is None
    assert len(changes) == 1
    c = changes[0]
    assert c["id"] == new.id and c["before"] is None
    assert (c["after"]["title"], c["after"]["due"]) == ("보충 복습: A 변수", "2026-12-07")
    assert c["after"]["hours"] == pytest.approx(1.5)
    assert s.tasks[:n_before] == old                    # originals untouched
    assert rewards(s) == money


def test_add_review_for_two_targets_in_order():
    s = weak_state()
    changes = agent.apply_action(s, add_review([A, B]), TODAY)
    assert [c["before"] for c in changes] == [None, None]
    assert [c["after"]["title"] for c in changes] == ["보충 복습: A 변수", "보충 복습: B 조건문"]
    new_b = task(s, changes[1]["id"])
    assert new_b.hours == pytest.approx(1.0) and new_b.due == "2026-12-06"
    assert new_b.difficulty == 3 and new_b.evidence == "B 근거 문장"


def test_add_review_title_uses_the_topic_of_a_split_piece():
    s, (tid,) = roomy_state(2)
    task(s, tid).title = "주제0 (2/3)"
    changes = agent.apply_action(s, add_review([tid]), TODAY)
    assert changes[0]["after"]["title"] == "보충 복습: 주제0"


@pytest.mark.parametrize("hours, review_hours", [
    (3, 1.5), (2, 1.0), (5, 2.5), (1.5, 0.75), (1, 0.5), (0.5, 0.5), (0.25, 0.25),
])
def test_add_review_hours_rule(hours, review_hours):
    s, (tid,) = roomy_state(hours)
    changes = agent.apply_action(s, add_review([tid]), TODAY)
    new = task(s, changes[0]["id"])
    assert new.hours == pytest.approx(review_hours)
    assert new.due == TODAY.isoformat()                  # today has room


def test_add_review_accepts_three_targets():
    s, ids = roomy_state(2, 2, 2)
    changes = agent.apply_action(s, add_review(ids), TODAY)
    assert len(changes) == 3
    assert all(c["before"] is None for c in changes)


def test_add_review_is_allowed_again_when_the_old_review_is_done():
    s = weak_state()
    old = _task(s, "보충 복습: A 변수", date(2026, 12, 4), 1)
    models.complete_task(s, old.id, date(2026, 12, 4))
    changes = agent.apply_action(s, add_review([A]), TODAY)
    assert len(changes) == 1 and changes[0]["after"]["title"] == "보충 복습: A 변수"


def _with_open_review(s):
    _task(s, "보충 복습: A 변수", date(2026, 12, 8), 1)
    return s


@pytest.mark.parametrize("make, targets", [
    (weak_state, []),                        # no target
    (weak_state, [A, B, C, D]),              # more than 3
    (weak_state, [E]),                       # done
    (weak_state, [REVIEW]),                  # review task
    (weak_state, [C]),                       # score 0.8: not weak
    (weak_state, [D]),                       # no score: not weak
    (weak_state, [99]),                      # no such task
    (weak_state, [A, C]),                    # one bad target refuses all
    (lambda: _with_open_review(weak_state()), [A]),   # open review already exists
], ids=["empty", "four", "done", "review", "passed-score", "no-score", "unknown",
        "mixed", "already-reviewing"])
def test_add_review_rejections(make, targets):
    s = make()
    before = copy.deepcopy(s)
    with pytest.raises(PlannerError):
        agent.apply_action(s, add_review(targets), TODAY)
    assert s == before


def test_add_review_without_a_free_day_is_rolled_back():
    s, tid = no_room_state()
    before = copy.deepcopy(s)
    assert agent.apply_action(s, add_review([tid]), TODAY) == []
    assert s == before


# --- run_agent with add_review (L8) ---

def test_run_agent_records_add_review_with_new_task_change():
    s = weak_state()
    money = rewards(s)
    d = agent.run_agent(s, TODAY, FakeLLM(action_json("add_review", [A], "A 점수가 25%다")))

    assert d["action"] == "add_review" and d["targets"] == [A]
    assert d["reason"] == "A 점수가 25%다"
    assert d["observation"]["weak"]
    assert len(d["changes"]) == 1
    c = d["changes"][0]
    assert c["before"] is None and c["after"]["title"] == "보충 복습: A 변수"
    assert any(t.id == c["id"] for t in s.tasks)
    assert s.decisions == [d]
    assert rewards(s) == money
    json.dumps(d, ensure_ascii=False)        # plain JSON data


def test_run_agent_without_free_day_records_no_action_with_proposal():
    s, tid = no_room_state()
    tasks_before = copy.deepcopy(s.tasks)
    d = agent.run_agent(s, TODAY, FakeLLM(action_json("add_review", [tid], "X 점수가 낮다")))
    assert d["action"] == "no_action" and d["changes"] == []
    assert d["proposed"]["action"] == "add_review"
    assert d["proposed"]["targets"] == [tid]
    assert s.tasks == tasks_before and len(s.decisions) == 1


def test_run_agent_refuses_add_review_on_a_task_that_is_not_weak():
    s = weak_state()
    tasks_before, money = copy.deepcopy(s.tasks), rewards(s)
    d = agent.run_agent(s, TODAY, FakeLLM(action_json("add_review", [C], "C 복습")))
    assert d["action"] == "no_action" and d["changes"] == []
    assert s.tasks == tasks_before and rewards(s) == money
    assert len(s.decisions) == 1
