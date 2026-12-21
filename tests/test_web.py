"""Project 2 web flow with the Flask test client (REQUIREMENTS 1, 2, 6, 12, 13, 17, 18).

Form fields used by these tests:
- POST /scope: text, deadline (YYYY-MM-DD), daily_hours
- POST /topics/confirm: title_<i>, hours_<i>, delete_<i>="on" for topic i
  (0-based, in the order shown on /topics)
The schedule is saved to data_path as Tasks (review task: kind="review").
No network: every test passes a fake `complete`.
"""
import importlib
import json
from collections import defaultdict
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


web = _need("jarvis.web.app")

TODAY = date(2026, 12, 1)
MARK = "이 문서는 웹 흐름 테스트용 안내문이다."    # only scope prompts contain it
EV = ["1주차에는 리스트와 딕셔너리를 익힌다.",
      "2주차에는 예외 처리 방법을 연습한다.",
      "3주차에는 파일 입출력을 실습한다."]
DOC = "\n".join([MARK, *EV, "과제는 매주 금요일까지 제출한다."])

TOPICS_REPLY = json.dumps([
    {"title": "리스트와 딕셔너리", "hours": 2, "difficulty": 1, "evidence": EV[0]},
    {"title": "예외 처리", "hours": 2, "difficulty": 2, "evidence": EV[1]},
    {"title": "파일 입출력", "hours": None, "difficulty": 2, "evidence": EV[2]},
], ensure_ascii=False)
AGENT_REASON = "밀린 항목이 없어 계획을 그대로 둡니다."
AGENT_REPLY = json.dumps({"action": "no_action", "targets": [], "reason": AGENT_REASON},
                         ensure_ascii=False)

SCOPE_FORM = {"text": DOC, "deadline": "2026-12-08", "daily_hours": "2"}
CONFIRM_FORM = {                     # rename 0, delete 1, give 2 its hours
    "title_0": "리스트·딕셔너리 정리", "hours_0": "2",
    "title_1": "예외 처리", "hours_1": "2", "delete_1": "on",
    "title_2": "파일 입출력", "hours_2": "3",
}


class FakeLLM:
    """Topic JSON for scope prompts, `agent_reply` (or its exception) otherwise."""

    def __init__(self, scope_reply=TOPICS_REPLY, agent_reply=AGENT_REPLY):
        self.scope_reply, self.agent_reply = scope_reply, agent_reply
        self.scope_calls = 0

    def __call__(self, prompt):
        if MARK in prompt:
            self.scope_calls += 1
            reply = self.scope_reply
        else:
            reply = self.agent_reply
        if isinstance(reply, Exception):
            raise reply
        return reply


def make_client(tmp_path, complete=None):
    app = web.create_app(tmp_path / "state.json", complete=complete or FakeLLM(),
                         today_fn=lambda: TODAY)
    return app.test_client()


def state(tmp_path):
    return models.load(tmp_path / "state.json")


def text(resp):
    return resp.get_data(as_text=True)


def assert_schedule_ok(s, deadline, daily):
    per_day = defaultdict(float)
    for t in s.tasks:
        assert date.fromisoformat(t.due) < deadline, t
        per_day[t.due] += t.hours
    assert all(h <= daily + 1e-9 for h in per_day.values()), dict(per_day)
    assert any(t.kind == "review" for t in s.tasks)


def plan_ready(client):
    assert client.post("/scope", data=SCOPE_FORM, follow_redirects=True).status_code == 200
    resp = client.post("/topics/confirm", data=CONFIRM_FORM, follow_redirects=True)
    assert resp.status_code == 200


# --- the six steps (req 18) ---

def test_full_flow_from_scope_to_decision_log(tmp_path):
    c = make_client(tmp_path)

    # 1. scope input
    assert c.get("/").status_code == 200
    assert c.get("/plan", follow_redirects=True).status_code == 200  # no plan yet
    r = c.post("/scope", data=SCOPE_FORM, follow_redirects=True)
    assert r.status_code == 200
    assert state(tmp_path).tasks == []                # nothing scheduled before confirming

    # 2. topic check: hours=null shows as 확인 필요
    r = c.get("/topics")
    assert r.status_code == 200
    body = text(r)
    assert all(t in body for t in ["리스트와 딕셔너리", "예외 처리", "파일 입출력"])
    assert "확인 필요" in body
    r = c.post("/topics/confirm", data=CONFIRM_FORM, follow_redirects=True)
    assert r.status_code == 200

    # 3. plan: edits applied, constraints hold
    r = c.get("/plan")
    assert r.status_code == 200
    body = text(r)
    assert "리스트·딕셔너리 정리" in body and "파일 입출력" in body
    assert "예외 처리" not in body
    s = state(tmp_path)
    study = [t for t in s.tasks if t.kind != "review"]
    assert sum(t.hours for t in study) == pytest.approx(5)
    assert_schedule_ok(s, date(2026, 12, 8), 2)

    # 4. done check
    tid = study[0].id
    r = c.post(f"/done/{tid}", follow_redirects=True)
    assert r.status_code == 200
    s = state(tmp_path)
    t = next(t for t in s.tasks if t.id == tid)
    assert t.done and t.completed_on == "2026-12-01" and s.xp > 0

    # 5. agent run
    r = c.post("/agent/run", follow_redirects=True)
    assert r.status_code == 200
    assert len(state(tmp_path).decisions) == 1

    # 6. decision log
    r = c.get("/log")
    assert r.status_code == 200 and AGENT_REASON in text(r)


# --- input errors (req 1, 2) ---

def test_empty_scope_text_shows_korean_message(tmp_path):
    c = make_client(tmp_path)
    r = c.post("/scope", data={**SCOPE_FORM, "text": "   "}, follow_redirects=True)
    assert r.status_code < 500
    assert "범위 문서를 입력하세요." in text(r)
    assert state(tmp_path).tasks == []


@pytest.mark.parametrize("field, value", [
    ("deadline", ""), ("deadline", "2026-11-30"),
    ("daily_hours", "0"), ("daily_hours", "-1"),
])
def test_bad_deadline_or_hours_is_rejected_without_crash(tmp_path, field, value):
    c = make_client(tmp_path)
    r = c.post("/scope", data={**SCOPE_FORM, field: value}, follow_redirects=True)
    assert r.status_code < 500
    assert state(tmp_path).tasks == []


# --- topic confirmation (req 6) ---

def test_unresolved_needs_check_topic_blocks_the_schedule(tmp_path):
    c = make_client(tmp_path)
    c.post("/scope", data=SCOPE_FORM, follow_redirects=True)
    r = c.post("/topics/confirm", data={**CONFIRM_FORM, "hours_2": ""},
               follow_redirects=True)
    assert r.status_code < 500
    assert "확인 필요" in text(r)
    assert state(tmp_path).tasks == []


# --- not enough time (req 12) ---

def test_infeasible_plan_shows_shortfall_and_saves_nothing(tmp_path):
    c = make_client(tmp_path)
    # H2 (12/21): the daily hours are a recommendation; only 24h a day is a hard
    # limit, so 2 study days hold at most 48h and 60h of topics do not fit.
    form = {**SCOPE_FORM, "deadline": "2026-12-04", "daily_hours": "1"}
    c.post("/scope", data=form, follow_redirects=True)
    r = c.post("/topics/confirm", data={**CONFIRM_FORM, "hours_0": "30", "hours_2": "30"},
               follow_redirects=True)
    assert r.status_code < 500
    assert "부족" in text(r)
    assert state(tmp_path).tasks == []


# --- LLM errors never crash the server (req 11, 18) ---

def test_llm_failure_on_scope_shows_error_page(tmp_path):
    c = make_client(tmp_path, FakeLLM(scope_reply=PlannerError("API 호출 실패 (HTTP 500).")))
    r = c.post("/scope", data=SCOPE_FORM, follow_redirects=True)
    assert r.status_code < 500
    body = text(r)
    assert "오류" in body or "실패" in body
    assert state(tmp_path).tasks == []


def test_malformed_llm_reply_is_retried_once_then_shown_as_error(tmp_path):
    llm = FakeLLM(scope_reply="JSON이 아닌 응답")
    c = make_client(tmp_path, llm)
    r = c.post("/scope", data=SCOPE_FORM, follow_redirects=True)
    assert r.status_code < 500
    assert llm.scope_calls == 2
    assert state(tmp_path).tasks == []


def test_llm_failure_on_agent_run_records_no_action(tmp_path):
    c = make_client(tmp_path, FakeLLM(agent_reply=PlannerError("API 호출 실패.")))
    plan_ready(c)
    tasks_before = state(tmp_path).tasks
    r = c.post("/agent/run", follow_redirects=True)
    assert r.status_code < 500
    s = state(tmp_path)
    assert [d["action"] for d in s.decisions] == ["no_action"]
    assert s.tasks == tasks_before
    assert c.get("/log").status_code == 200


def test_unknown_task_id_does_not_crash(tmp_path):
    c = make_client(tmp_path)
    plan_ready(c)
    r = c.post("/done/9999", follow_redirects=True)
    assert r.status_code < 500
