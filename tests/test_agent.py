"""Project 2: re-planning agent (REQUIREMENTS 14, 16, 17).

Contracts used by these tests:
- state.study is a dict {"deadline": ISO date, "daily_hours": number}.
- A schedule lives in state.tasks; each Task has `hours`; the review task has
  kind="review".
- LLM reply for an action: a JSON object
  {"action": one of ACTIONS, "targets": [task ids], "reason": str,
   "question": str (only for "ask")}.
- observe(): overdue is a list of task ids, remaining_days is
  (deadline - today).days, remaining_hours is the sum of hours of tasks not done,
  completion_rate is done / all tasks.
- apply_action() returns a list of {"id", "before", "after"} dicts.
"""
import copy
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


agent = _need("jarvis.agent")

TODAY = date(2026, 12, 5)


def _task(s, title, due, hours, kind="normal", difficulty=2):
    t = models.add_task(s, title, due, difficulty, kind=kind)
    t.hours = hours
    return t


def base_state():
    """Deadline 12/10, 3h a day. A done, B overdue, C-E upcoming, review 12/9.

    Ids: A=1, B=2, C=3, D=4, E=5, review=6. 12/8 is free.
    """
    s = models.State()
    s.study = {"deadline": "2026-12-10", "daily_hours": 3}
    a = _task(s, "A 변수", date(2026, 12, 3), 2)
    _task(s, "B 조건문", date(2026, 12, 4), 2)
    _task(s, "C 반복문", date(2026, 12, 5), 2)
    _task(s, "D 함수", date(2026, 12, 6), 2)
    _task(s, "E 모듈", date(2026, 12, 7), 2)
    _task(s, "전체 복습", date(2026, 12, 9), 2, kind="review")
    models.complete_task(s, a.id, date(2026, 12, 3))
    return s


def full_state():
    """Deadline 12/8, 2h a day, every study day already full up to the 24h hard
    limit (H6, 12/21: going over the 2h recommendation alone is allowed now);
    B (id 1) overdue."""
    s = models.State()
    s.study = {"deadline": "2026-12-08", "daily_hours": 2}
    _task(s, "B 조건문", date(2026, 12, 4), 2)
    _task(s, "C 반복문", date(2026, 12, 5), 23)
    _task(s, "D 함수", date(2026, 12, 6), 23)
    _task(s, "전체 복습", date(2026, 12, 7), 2, kind="review")
    return s


def split_state():
    """Deadline 12/10, 3h a day, nothing overdue. D (id 2) is 3h, 12/8 is free."""
    s = models.State()
    s.study = {"deadline": "2026-12-10", "daily_hours": 3}
    _task(s, "C 반복문", date(2026, 12, 5), 2)
    _task(s, "D 함수", date(2026, 12, 6), 3)
    _task(s, "E 모듈", date(2026, 12, 7), 2)
    _task(s, "전체 복습", date(2026, 12, 9), 2, kind="review")
    return s


def task(s, task_id):
    return next(t for t in s.tasks if t.id == task_id)


def rewards(s):
    return (s.xp, s.points, s.streak, s.last_done,
            copy.deepcopy(s.inventory), dict(s.equipped))


def open_hours(s):
    return sum(t.hours for t in s.tasks if not t.done)


def assert_schedule_ok(s):
    """REQUIREMENTS 7-9 on the tasks: before the deadline, within daily hours, review day."""
    deadline = date.fromisoformat(s.study["deadline"])
    daily = s.study["daily_hours"]
    per_day = defaultdict(float)
    for t in s.tasks:
        if not t.done:
            assert date.fromisoformat(t.due) < deadline, t
        per_day[t.due] += t.hours
    assert all(h <= daily + 1e-9 for h in per_day.values()), dict(per_day)
    assert any(t.kind == "review" and date.fromisoformat(t.due) < deadline
               for t in s.tasks)


def action_json(action, targets, reason="이유", question=""):
    d = {"action": action, "targets": targets, "reason": reason}
    if question:
        d["question"] = question
    return json.dumps(d, ensure_ascii=False)


class FakeLLM:
    """Returns the given replies in order (the last one repeats)."""

    def __init__(self, *replies):
        self.replies = list(replies)
        self.prompts = []

    def __call__(self, prompt):
        self.prompts.append(prompt)
        return self.replies[min(len(self.prompts), len(self.replies)) - 1]


def broken_llm(prompt):
    raise PlannerError("API 호출 실패 (HTTP 500).")


# --- constants (req 14, 16) ---

def test_action_kinds_and_change_limit():
    assert agent.ACTIONS == ("carry_over", "split", "reprioritize", "ask", "no_action")
    assert agent.MAX_CHANGES == 3


# --- observe (req 14) ---

def test_observe_reports_overdue_days_hours_and_completion():
    s = models.State()
    s.study = {"deadline": "2026-12-10", "daily_hours": 3}
    a = _task(s, "A", date(2026, 12, 3), 2)
    b = _task(s, "B", date(2026, 12, 4), 2)
    _task(s, "C", date(2026, 12, 5), 2)
    _task(s, "D", date(2026, 12, 6), 2)
    models.complete_task(s, a.id, date(2026, 12, 3))
    before = copy.deepcopy(s)

    obs = agent.observe(s, TODAY)

    assert {"overdue", "remaining_days", "remaining_hours",
            "completion_rate", "capacity_left"} <= set(obs)
    assert list(obs["overdue"]) == [b.id]
    assert obs["remaining_days"] == 5
    assert obs["remaining_hours"] == pytest.approx(6)
    assert obs["completion_rate"] == pytest.approx(0.25)
    assert obs["capacity_left"] >= 0
    assert s == before                       # observing changes nothing


# --- parse_action (req 14, 16, 17) ---

def test_parse_action_reads_a_valid_reply():
    s = base_state()
    a = agent.parse_action(action_json("carry_over", [2], "B가 하루 밀렸다"), s)
    assert (a.kind, a.targets, a.reason) == ("carry_over", [2], "B가 하루 밀렸다")


def test_parse_action_reads_ask_with_question():
    s = base_state()
    a = agent.parse_action(
        action_json("ask", [], "시간이 부족하다", question="범위를 줄일까요?"), s)
    assert a.kind == "ask" and a.question == "범위를 줄일까요?"


def test_parse_action_accepts_no_action_without_targets():
    a = agent.parse_action(action_json("no_action", [], "계획대로 진행 중"), base_state())
    assert a.kind == "no_action" and a.targets == []


@pytest.mark.parametrize("raw", [
    action_json("delete_task", [2]),                 # not an allowed action
    action_json("carry_over", [1]),                  # task 1 is already done
    action_json("reprioritize", [2, 3, 4, 5]),       # more than MAX_CHANGES targets
    action_json("carry_over", [99]),                 # no such task
    action_json("carry_over", [2], reason=""),       # no reason
    json.dumps({"action": "carry_over", "targets": 2, "reason": "x"}),  # targets not a list
    "이월하겠습니다",                                  # not JSON
], ids=["unknown-action", "done-target", "too-many", "unknown-id",
        "no-reason", "targets-not-list", "not-json"])
def test_parse_action_rejects_invalid_replies(raw):
    with pytest.raises(PlannerError):
        agent.parse_action(raw, base_state())


# --- decide (req 14) ---

def test_decide_returns_the_llm_action_and_lists_the_choices():
    s = base_state()
    llm = FakeLLM(action_json("carry_over", [2], "B가 밀렸다"))
    a = agent.decide(agent.observe(s, TODAY), s, llm)
    assert (a.kind, a.targets) == ("carry_over", [2])
    assert len(llm.prompts) == 1
    assert all(kind in llm.prompts[0] for kind in agent.ACTIONS)


def test_decide_retries_once_after_invalid_reply():
    s = base_state()
    llm = FakeLLM(action_json("delete_task", [2]), action_json("carry_over", [2], "B"))
    a = agent.decide(agent.observe(s, TODAY), s, llm)
    assert a.kind == "carry_over" and len(llm.prompts) == 2


def test_decide_falls_back_to_no_action_after_retry():
    s = base_state()
    llm = FakeLLM("엉뚱한 응답")
    a = agent.decide(agent.observe(s, TODAY), s, llm, retries=1)
    assert a.kind == "no_action" and a.reason
    assert len(llm.prompts) == 2


def test_decide_falls_back_to_no_action_when_llm_call_fails():
    s = base_state()
    a = agent.decide(agent.observe(s, TODAY), s, broken_llm)
    assert a.kind == "no_action" and a.reason


# --- apply_action (req 16) ---

def test_carry_over_moves_overdue_task_and_keeps_schedule_valid():
    s = base_state()
    done_before, money = copy.deepcopy(task(s, 1)), rewards(s)
    changes = agent.apply_action(s, agent.Action("carry_over", [2], "B가 밀렸다"), TODAY)

    assert changes
    assert all({"id", "before", "after"} <= set(c) for c in changes)
    b_change = next(c for c in changes if c["id"] == 2)
    assert "2026-12-04" in str(b_change["before"])
    assert b_change["before"] != b_change["after"]
    assert date.fromisoformat(task(s, 2).due) >= TODAY
    assert_schedule_ok(s)
    assert task(s, 1) == done_before and rewards(s) == money


def test_split_breaks_a_long_task_and_keeps_its_hours():
    s = split_state()
    total, money = open_hours(s), rewards(s)
    changes = agent.apply_action(s, agent.Action("split", [2], "D가 너무 길다"), TODAY)

    assert changes
    assert open_hours(s) == pytest.approx(total)
    assert max(t.hours for t in s.tasks if t.kind != "review") < 3
    assert_schedule_ok(s)
    assert rewards(s) == money


def test_reprioritize_reorders_without_touching_done_task():
    s = base_state()
    total, done_before, money = open_hours(s), copy.deepcopy(task(s, 1)), rewards(s)
    changes = agent.apply_action(
        s, agent.Action("reprioritize", [5, 4], "E를 먼저 해야 한다"), TODAY)

    assert changes
    assert open_hours(s) == pytest.approx(total)
    assert_schedule_ok(s)
    assert task(s, 1) == done_before and rewards(s) == money


@pytest.mark.parametrize("action", [
    ("ask", [], "시간이 부족하다", "범위를 줄일까요?"),
    ("no_action", [], "계획대로 진행 중", ""),
])
def test_ask_and_no_action_change_nothing(action):
    s = base_state()
    before = copy.deepcopy(s)
    assert agent.apply_action(s, agent.Action(*action), TODAY) == []
    assert s == before


def test_action_on_done_task_is_refused():
    s = base_state()
    before = copy.deepcopy(s)
    try:
        changes = agent.apply_action(s, agent.Action("carry_over", [1], "A"), TODAY)
    except (PlannerError, ValueError):
        changes = []
    assert changes == [] and s == before


def test_action_with_more_than_three_targets_is_refused():
    s = base_state()
    before = copy.deepcopy(s)
    try:
        changes = agent.apply_action(
            s, agent.Action("reprioritize", [2, 3, 4, 5], "전부"), TODAY)
    except (PlannerError, ValueError):
        changes = []
    assert changes == [] and s == before


def test_action_that_breaks_the_schedule_is_rolled_back():
    s = full_state()
    before = copy.deepcopy(s)
    changes = agent.apply_action(s, agent.Action("carry_over", [1], "B가 밀렸다"), TODAY)
    assert changes == []
    assert s == before


# --- run_agent (req 16, 17) ---

def test_run_agent_records_one_decision_with_reason_and_before_values():
    s = base_state()
    d = agent.run_agent(s, TODAY, FakeLLM(action_json("carry_over", [2], "B가 하루 밀렸다")))

    assert {"time", "observation", "action", "targets", "reason", "changes"} <= set(d)
    assert isinstance(d["time"], str) and d["time"]
    assert d["observation"]
    assert d["action"] == "carry_over" and d["targets"] == [2]
    assert d["reason"] == "B가 하루 밀렸다"
    assert d["changes"] and "2026-12-04" in str(d["changes"][0]["before"])
    assert s.decisions == [d]


def test_each_run_adds_one_decision():
    s = base_state()
    agent.run_agent(s, TODAY, FakeLLM(action_json("no_action", [], "계획대로")))
    agent.run_agent(s, TODAY, FakeLLM(action_json("no_action", [], "여전히 계획대로")))
    assert [d["reason"] for d in s.decisions] == ["계획대로", "여전히 계획대로"]


def test_decision_survives_save_and_load(tmp_path):
    s = base_state()
    d = agent.run_agent(s, TODAY, FakeLLM(action_json("carry_over", [2], "B가 밀렸다")))
    json.dumps(d, ensure_ascii=False)        # must be plain JSON data
    p = tmp_path / "state.json"
    models.save(s, p)
    assert models.load(p).decisions == s.decisions


def test_run_agent_records_no_action_when_llm_fails():
    s = base_state()
    tasks_before = copy.deepcopy(s.tasks)
    d = agent.run_agent(s, TODAY, broken_llm)
    assert d["action"] == "no_action" and d["changes"] == []
    assert s.tasks == tasks_before and len(s.decisions) == 1


def test_run_agent_records_no_action_when_change_is_rolled_back():
    s = full_state()
    tasks_before = copy.deepcopy(s.tasks)
    d = agent.run_agent(s, TODAY, FakeLLM(action_json("carry_over", [1], "B가 밀렸다")))
    assert d["action"] == "no_action" and d["changes"] == []
    assert s.tasks == tasks_before and len(s.decisions) == 1


def test_run_agent_refuses_more_than_three_changes():
    s = base_state()
    tasks_before, money = copy.deepcopy(s.tasks), rewards(s)
    d = agent.run_agent(s, TODAY, FakeLLM(action_json("reprioritize", [2, 3, 4, 5], "전부")))
    assert d["action"] == "no_action" and d["changes"] == []
    assert s.tasks == tasks_before and rewards(s) == money
