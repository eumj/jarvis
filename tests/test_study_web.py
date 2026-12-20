"""Study page web flow with the Flask test client (REQUIREMENTS L2-L6, L9; PLAN.md 5).

Routes and form fields (PLAN.md section 5):
- GET  /study/<id>              study page (generate button until a lesson exists)
- POST /study/<id>/generate     make the lesson; form force=1 makes it again
- POST /study/<id>/quiz         form q0, q1, ... = chosen choice index (0-based)
- /topics/confirm stores the scope text in state.study["source"] (cut at 20,000 chars)
- lessons live in state.lessons[lesson_key(title)]
No network: every test passes a fake `complete`.
"""
import copy
import importlib
import json
import re
from datetime import date

import pytest

from jarvis import agent, models, scope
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


web = _need("jarvis.web.app")

TODAY = date(2026, 12, 1)
MARK = "이 문서는 공부 화면 테스트용 안내문이다."
EV = ["1주차에는 리스트와 딕셔너리를 익힌다.",
      "2주차에는 예외 처리 방법을 연습한다.",
      "3주차에는 파일 입출력을 실습한다."]
DOC = "\n".join([MARK, *EV, "과제는 매주 금요일까지 제출한다."])

TOPICS_REPLY = json.dumps([
    {"title": "리스트와 딕셔너리", "hours": 2, "difficulty": 1, "evidence": EV[0]},
    {"title": "예외 처리", "hours": 2, "difficulty": 2, "evidence": EV[1]},
    {"title": "파일 입출력", "hours": 3, "difficulty": 2, "evidence": EV[2]},
], ensure_ascii=False)
AGENT_REPLY = json.dumps({"action": "no_action", "targets": [], "reason": "계획대로"},
                         ensure_ascii=False)

SCOPE_FORM = {"text": DOC, "deadline": "2026-12-08", "daily_hours": "2"}
# keep topic 0 (2h on 12/1), delete topic 1, topic 2 (3h) is split over 12/2 and 12/3
CONFIRM_FORM = {"title_0": "리스트와 딕셔너리", "hours_0": "2",
                "title_1": "예외 처리", "hours_1": "2", "delete_1": "on",
                "title_2": "파일 입출력", "hours_2": "3"}
TOPIC = "파일 입출력"
PIECE1, PIECE2 = "파일 입출력 (1/2)", "파일 입출력 (2/2)"

ANSWERS = [1, 2, 0, 3]
EXPLAINS = [f"해설표지{i}: open()은 with 문과 함께 쓴다." for i in range(4)]
QUESTIONS = [f"확인문제{i}: 파일을 읽기 모드로 여는 방법은?" for i in range(4)]
LESSON_REPLY = json.dumps({
    "objectives": ["파일을 열고 닫을 수 있다", "with 문을 쓸 수 있다"],
    "summary": "자료설명표지: open()으로 파일을 열고 with 문으로 자동으로 닫는다.",
    "example": "with open('a.txt') as f:\n    print(f.read())",
    "quiz": [{"q": QUESTIONS[i],
              "choices": [f"보기{i}{c}" for c in "가나다라"],
              "answer": ANSWERS[i], "explain": EXPLAINS[i]} for i in range(4)],
    "keywords": ["파이썬 파일 입출력"],
}, ensure_ascii=False)
ALL_RIGHT = {f"q{i}": str(a) for i, a in enumerate(ANSWERS)}          # 4/4
HALF_RIGHT = {"q0": "1", "q1": "2", "q2": "1", "q3": "0"}            # 2/4 = 0.5
SCORE_MARKS = ("2/4", "50%", "50 %", "0.5")     # any of these shows a 2-of-4 score

SCOPE_HEAD = scope.PROMPT.splitlines()[0]
AGENT_HEAD = agent.PROMPT.splitlines()[0]


class FakeLLM:
    """Topics for scope prompts, an action for agent prompts, a lesson otherwise.

    `lesson_reply` may be a string, an exception, or a list (one per call, last repeats).
    """

    def __init__(self, lesson_reply=LESSON_REPLY):
        self.lesson_reply = lesson_reply
        self.lesson_prompts = []
        self.scope_calls = self.agent_calls = 0

    @property
    def lesson_calls(self):
        return len(self.lesson_prompts)

    def __call__(self, prompt):
        if SCOPE_HEAD in prompt:
            self.scope_calls += 1
            return TOPICS_REPLY
        if AGENT_HEAD in prompt:
            self.agent_calls += 1
            return AGENT_REPLY
        self.lesson_prompts.append(prompt)
        reply = self.lesson_reply
        if isinstance(reply, list):
            reply = reply[min(self.lesson_calls, len(reply)) - 1]
        if isinstance(reply, Exception):
            raise reply
        return reply


def make_client(tmp_path, llm):
    app = web.create_app(tmp_path / "state.json", complete=llm, today_fn=lambda: TODAY)
    return app.test_client()


def state(tmp_path):
    return models.load(tmp_path / "state.json")


def raw_state(tmp_path):
    return (tmp_path / "state.json").read_bytes()


def text(resp):
    return resp.get_data(as_text=True)


def by_title(s, title):
    return next(t for t in s.tasks if t.title == title)


def links_to(body, task_id):
    return re.search(rf"/study/{task_id}[\"'?#]", body) is not None


def ready(tmp_path, scope_form=SCOPE_FORM, llm=None):
    """Scope -> confirm. Returns (client, llm)."""
    llm = llm or FakeLLM()
    c = make_client(tmp_path, llm)
    assert c.post("/scope", data=scope_form, follow_redirects=True).status_code == 200
    r = c.post("/topics/confirm", data=CONFIRM_FORM, follow_redirects=True)
    assert r.status_code == 200
    return c, llm


def generated(tmp_path, llm=None):
    """A plan with the lesson for TOPIC already made. Returns (client, llm, task id)."""
    c, llm = ready(tmp_path, llm=llm)
    tid = by_title(state(tmp_path), PIECE1).id
    r = c.post(f"/study/{tid}/generate", follow_redirects=True)
    assert r.status_code == 200
    assert llm.lesson_calls == 1
    return c, llm, tid


# --- source stored on confirm (L3) ---

def test_confirm_stores_the_scope_text_as_source(tmp_path):
    ready(tmp_path)
    s = state(tmp_path)
    assert s.study["source"] == DOC
    assert s.study["deadline"] == "2026-12-08"           # existing keys stay


def test_confirm_cuts_a_long_source_at_20000_chars(tmp_path):
    long_doc = DOC + "\n" + "가" * 25000 + "끝"
    ready(tmp_path, scope_form={**SCOPE_FORM, "text": long_doc})
    source = state(tmp_path).study["source"]
    assert len(source) == 20000
    assert source == long_doc[:20000]


# --- plan page (L9) ---

def test_plan_links_every_task_to_its_study_page(tmp_path):
    c, _ = ready(tmp_path)
    body = text(c.get("/plan"))
    s = state(tmp_path)
    assert s.tasks
    for t in s.tasks:
        assert links_to(body, t.id), t.title


# --- study page before the lesson exists (L4) ---

def test_study_page_before_lesson_offers_a_generate_button(tmp_path):
    c, llm = ready(tmp_path)
    tid = by_title(state(tmp_path), PIECE1).id
    r = c.get(f"/study/{tid}")
    assert r.status_code == 200
    body = text(r)
    assert TOPIC in body
    assert f"/study/{tid}/generate" in body
    assert llm.lesson_calls == 0
    assert state(tmp_path).lessons == {}


# --- generate and reuse (L3, L4) ---

def test_generate_calls_llm_once_and_saves_the_lesson(tmp_path):
    c, llm, tid = generated(tmp_path)
    s = state(tmp_path)
    assert list(s.lessons) == [TOPIC]
    saved = s.lessons[TOPIC]
    assert len(saved["quiz"]) == 4 and len(saved["objectives"]) == 2
    assert saved["quiz"][0]["answer"] == ANSWERS[0]
    p = llm.lesson_prompts[0]
    assert TOPIC in p and EV[2] in p and MARK in p        # topic, evidence, source
    assert s.decisions == []                              # not an agent decision (L8)


def test_reopening_and_other_pieces_reuse_the_saved_lesson(tmp_path):
    c, llm, tid = generated(tmp_path)
    body = text(c.get(f"/study/{tid}"))
    assert QUESTIONS[0] in body and "자료설명표지" in body
    other = by_title(state(tmp_path), PIECE2).id
    r = c.get(f"/study/{other}")
    assert r.status_code == 200 and QUESTIONS[0] in text(r)
    r = c.post(f"/study/{other}/generate", follow_redirects=True)    # no force
    assert r.status_code == 200
    assert llm.lesson_calls == 1


def test_force_regenerates_the_lesson(tmp_path):
    new_reply = LESSON_REPLY.replace("자료설명표지", "새자료표지")
    c, llm, tid = generated(tmp_path, FakeLLM([LESSON_REPLY, new_reply]))
    r = c.post(f"/study/{tid}/generate", data={"force": "1"}, follow_redirects=True)
    assert r.status_code == 200
    assert llm.lesson_calls == 2
    assert "새자료표지" in state(tmp_path).lessons[TOPIC]["summary"]
    assert "새자료표지" in text(c.get(f"/study/{tid}"))


def test_supplementary_review_task_reuses_the_topic_lesson(tmp_path):
    c, llm, tid = generated(tmp_path)
    s = state(tmp_path)
    extra = models.add_task(s, "보충 복습: 파일 입출력", date(2026, 12, 4), 2,
                            goal_id=s.study["goal_id"])
    extra.hours = 0.5
    models.save(s, tmp_path / "state.json")
    r = c.get(f"/study/{extra.id}")
    assert r.status_code == 200 and QUESTIONS[0] in text(r)
    assert llm.lesson_calls == 1


def test_old_plan_without_source_still_generates_from_evidence(tmp_path):
    c, llm = ready(tmp_path)
    s = state(tmp_path)
    s.study.pop("source", None)
    models.save(s, tmp_path / "state.json")
    tid = by_title(s, PIECE1).id
    r = c.post(f"/study/{tid}/generate", follow_redirects=True)
    assert r.status_code == 200
    assert llm.lesson_calls == 1 and EV[2] in llm.lesson_prompts[0]
    assert TOPIC in state(tmp_path).lessons


# --- no answers before submitting (L5) ---

def test_study_page_hides_answers_and_explanations_before_submit(tmp_path):
    c, _, tid = generated(tmp_path)
    body = text(c.get(f"/study/{tid}"))
    assert all(q in body for q in QUESTIONS)
    assert "보기0가" in body and "보기3라" in body
    assert f"/study/{tid}/quiz" in body
    assert not any(e in body for e in EXPLAINS)
    assert "해설표지" not in body


# --- quiz (L5, L6) ---

def test_passing_quiz_shows_results_and_completes_the_task(tmp_path):
    c, _, tid = generated(tmp_path)
    expected = copy.deepcopy(state(tmp_path))
    models.complete_task(expected, tid, TODAY)

    r = c.post(f"/study/{tid}/quiz", data=ALL_RIGHT, follow_redirects=True)

    assert r.status_code == 200
    body = text(r)
    assert all(e in body for e in EXPLAINS)
    s = state(tmp_path)
    t = by_title(s, PIECE1)
    assert t.done and t.completed_on == TODAY.isoformat()
    assert t.quiz_score == pytest.approx(1.0) and t.quiz_attempts == 1
    assert (s.xp, s.points, s.streak) == (expected.xp, expected.points, expected.streak)
    assert s.decisions == []


def test_failing_quiz_shows_results_and_keeps_the_task_open(tmp_path):
    c, _, tid = generated(tmp_path)
    r = c.post(f"/study/{tid}/quiz", data=HALF_RIGHT, follow_redirects=True)
    assert r.status_code == 200
    body = text(r)
    assert all(e in body for e in EXPLAINS)
    assert any(m in body for m in SCORE_MARKS)
    s = state(tmp_path)
    t = by_title(s, PIECE1)
    assert not t.done
    assert t.quiz_score == pytest.approx(0.5) and t.quiz_attempts == 1
    assert s.xp == 0 and s.points == 0

    # retry and pass
    c.post(f"/study/{tid}/quiz", data=ALL_RIGHT, follow_redirects=True)
    t = by_title(state(tmp_path), PIECE1)
    assert t.done and t.quiz_attempts == 2


def test_quiz_without_any_answer_counts_all_wrong(tmp_path):
    c, _, tid = generated(tmp_path)
    r = c.post(f"/study/{tid}/quiz", data={}, follow_redirects=True)
    assert r.status_code < 500
    t = by_title(state(tmp_path), PIECE1)
    assert not t.done and t.quiz_score == pytest.approx(0.0) and t.quiz_attempts == 1


def test_plan_shows_the_quiz_score(tmp_path):
    c, _, tid = generated(tmp_path)
    assert not any(m in text(c.get("/plan")) for m in SCORE_MARKS)
    c.post(f"/study/{tid}/quiz", data=HALF_RIGHT, follow_redirects=True)
    body = text(c.get("/plan"))
    assert any(m in body for m in SCORE_MARKS)
    assert links_to(body, tid)


# --- LLM errors (L2, L9) ---

def test_llm_failure_on_generate_shows_korean_message_and_saves_nothing(tmp_path):
    c, llm = ready(tmp_path, llm=FakeLLM(PlannerError("API 호출 실패 (HTTP 500).")))
    tid = by_title(state(tmp_path), PIECE1).id
    before = raw_state(tmp_path)
    r = c.post(f"/study/{tid}/generate", follow_redirects=True)
    assert r.status_code < 500
    body = text(r)
    assert "실패" in body or "오류" in body
    assert raw_state(tmp_path) == before


def test_malformed_lesson_reply_is_retried_once_then_saves_nothing(tmp_path):
    c, llm = ready(tmp_path, llm=FakeLLM("JSON이 아닌 응답"))
    tid = by_title(state(tmp_path), PIECE1).id
    before = raw_state(tmp_path)
    r = c.post(f"/study/{tid}/generate", follow_redirects=True)
    assert r.status_code < 500
    assert llm.lesson_calls == 2
    assert "실패" in text(r) or "오류" in text(r)
    assert raw_state(tmp_path) == before


# --- review task page (L1, PLAN 5 routes) ---

def test_review_task_page_links_to_the_topic_pages(tmp_path):
    c, llm = ready(tmp_path)
    s = state(tmp_path)
    review = next(t for t in s.tasks if t.kind == "review")
    r = c.get(f"/study/{review.id}")
    assert r.status_code == 200
    body = text(r)
    assert links_to(body, by_title(s, "리스트와 딕셔너리").id)
    assert links_to(body, by_title(s, PIECE1).id) or links_to(body, by_title(s, PIECE2).id)
    before = raw_state(tmp_path)
    r = c.post(f"/study/{review.id}/generate", follow_redirects=True)
    assert r.status_code < 500
    assert llm.lesson_calls == 0                 # no lesson for review tasks
    assert raw_state(tmp_path) == before


# --- bad ids and order (L9) ---

def test_unknown_task_id_is_not_a_server_error(tmp_path):
    c, llm = ready(tmp_path)
    assert c.get("/study/9999", follow_redirects=True).status_code < 500
    assert c.post("/study/9999/generate", follow_redirects=True).status_code < 500
    assert c.post("/study/9999/quiz", data=ALL_RIGHT,
                  follow_redirects=True).status_code < 500
    assert llm.lesson_calls == 0


def test_quiz_before_the_lesson_exists_is_not_a_server_error(tmp_path):
    c, _ = ready(tmp_path)
    tid = by_title(state(tmp_path), PIECE1).id
    r = c.post(f"/study/{tid}/quiz", data=ALL_RIGHT, follow_redirects=True)
    assert r.status_code < 500
    assert not by_title(state(tmp_path), PIECE1).done
