"""Several study plans sharing one daily budget (REQUIREMENTS M1, M3, M5, M6; PLAN.md 6).

Contracts used by these tests (PLAN.md section 6):
- State.plans: list of {"goal_id": int, "title": str, "deadline": ISO, "source": str}.
- models.plans(state): state.plans if it has any; else one plan made from
  state.study (title = the goal's title or "공부 범위"); else [].
- models.plan_of(state, task): the plan with task.goal_id; with one plan, that plan.
- models.end_plan(state, goal_id) -> number of open tasks removed; KeyError if unknown.
- scheduler.used_hours(tasks, today) -> {date: hours} of open tasks with due >= today.
- scheduler.build_schedule(..., used=) places only into daily_hours - used[day];
  the review slot gets what is left on deadline-1; used=None is the old behaviour.
- agent.observe(...)["plans"]: one summary per plan; old keys cover all plans.
- An action may never move a task to or past its own plan's deadline; the daily
  load is counted over the open tasks of every plan. Broken results are rolled back.
- H2/H3/H6 (12/21): daily_hours is a recommendation. Schedules and actions may go
  over it (24h a day is the hard limit), and the review slot gets at least
  min(1, daily_hours). The tests below that changed for this say so.
- state.study["daily_hours"] is the shared daily budget; the other study keys
  point at the most recently made plan.
No network: every LLM is a fake.
"""
import copy
import json
from collections import defaultdict
from dataclasses import asdict
from datetime import date

import pytest

from jarvis import agent, models, scheduler
from jarvis.planner import PlannerError
from jarvis.scheduler import Infeasible, build_schedule
from jarvis.scope import Topic

EPS = 1e-9
TODAY = date(2026, 12, 5)

A_TITLE, B_TITLE = "A 중간고사", "B 기말 과제"
A_DEADLINE, B_DEADLINE = "2026-12-09", "2026-12-16"     # A: study 12/5-12/7, review 12/8
A_SOURCE, B_SOURCE = "A 원문: 중간고사는 1~4장이다.", "B 원문: 보고서를 제출한다."
DAILY = 3


def d(day: int) -> date:
    return date(2026, 12, day)


class FakeLLM:
    """Returns the given replies in order (the last one repeats) and keeps the prompts."""

    def __init__(self, *replies):
        self.replies = list(replies)
        self.prompts = []

    def __call__(self, prompt):
        self.prompts.append(prompt)
        return self.replies[min(len(self.prompts), len(self.replies)) - 1]


def action_json(kind, targets, reason="이유", question=""):
    data = {"action": kind, "targets": targets, "reason": reason}
    if question:
        data["question"] = question
    return json.dumps(data, ensure_ascii=False)


def two_plans(a_specs, b_specs, daily=DAILY):
    """Plan A (deadline 12/9) and plan B (deadline 12/16, the latest, so study points at it).

    A spec is (title, day in December, hours) or (title, day, hours, options) with
    options "done", "kind", "score". Returns (state, goal A id, goal B id, {title: id}).
    """
    s = models.State()
    ga = models.add_goal(s, f"{A_TITLE} (마감 {A_DEADLINE})")
    gb = models.add_goal(s, f"{B_TITLE} (마감 {B_DEADLINE})")
    s.plans = [
        {"goal_id": ga.id, "title": A_TITLE, "deadline": A_DEADLINE, "source": A_SOURCE},
        {"goal_id": gb.id, "title": B_TITLE, "deadline": B_DEADLINE, "source": B_SOURCE},
    ]
    s.study = {"deadline": B_DEADLINE, "daily_hours": daily, "goal_id": gb.id,
               "source": B_SOURCE}
    ids = {}
    for gid, specs in ((ga.id, a_specs), (gb.id, b_specs)):
        for spec in specs:
            title, day, hours = spec[:3]
            opts = spec[3] if len(spec) > 3 else {}
            t = models.add_task(s, title, d(day), 2, goal_id=gid,
                                kind=opts.get("kind", "normal"))
            t.hours = hours
            t.quiz_score = opts.get("score")
            if opts.get("done"):
                t.done, t.completed_on = True, d(day).isoformat()
            ids[title] = t.id
    return s, ga.id, gb.id, ids


REVIEW = {"kind": "review"}
DONE = {"done": True}
B_TASKS = [("B 정렬", 5, 1), ("B 탐색", 6, 3), ("B 그래프", 10, 3), ("B 트리", 11, 2),
           ("B 전체 복습", 15, 3, REVIEW)]


def carry_fits_state():
    """A 함수 (2h) is overdue. 12/5 and 12/6 are full only when B's tasks are counted
    (A alone uses 2h and 0h there); 12/7 has 2h free, so 12/7 is the one day it fits."""
    a = [("A 집합", 3, 2, DONE), ("A 함수", 4, 2), ("A 극한", 5, 2), ("A 미분", 7, 1),
         ("A 전체 복습", 8, 3, REVIEW)]
    return two_plans(a, B_TASKS)


def carry_no_room_state():
    """Like carry_fits_state but 12/7 is full too: no room before A's deadline,
    while B's days from 12/9 on are free (12/9 is A's deadline itself)."""
    a = [("A 집합", 3, 2, DONE), ("A 함수", 4, 2), ("A 극한", 5, 2), ("A 미분", 7, 3),
         ("A 전체 복습", 8, 3, REVIEW)]
    return two_plans(a, B_TASKS)


def split_fits_state():
    """A 함수 (3h) overdue; 1.5h free on 12/5 and on 12/6, 12/7 full."""
    a = [("A 집합", 3, 2, DONE), ("A 함수", 4, 3), ("A 극한", 5, 0.5), ("A 미분", 7, 3),
         ("A 전체 복습", 8, 3, REVIEW)]
    b = [("B 정렬", 5, 1), ("B 탐색", 6, 1.5)] + B_TASKS[2:]
    return two_plans(a, b)


def split_no_room_state():
    """A 함수 (3h) overdue; only 2h free before A's review day (1h on 12/5 and 12/6)."""
    a = [("A 집합", 3, 2, DONE), ("A 함수", 4, 3), ("A 극한", 5, 1), ("A 미분", 7, 3),
         ("A 전체 복습", 8, 3, REVIEW)]
    b = [("B 정렬", 5, 1), ("B 탐색", 6, 2)] + B_TASKS[2:]
    return two_plans(a, b)


def review_fits_state():
    """A 극한 (2h) has quiz score 0.3 -> its supplementary review is 1h. 12/7 is free."""
    a = [("A 집합", 3, 2, DONE), ("A 극한", 5, 2, {"score": 0.3}), ("A 미분", 6, 1),
         ("A 전체 복습", 8, 3, REVIEW)]
    b = [("B 정렬", 5, 1), ("B 탐색", 6, 2)] + B_TASKS[2:]
    return two_plans(a, b)


def review_no_room_state():
    """Like review_fits_state but 12/7 is full: no free study day before A's review day."""
    a = [("A 집합", 3, 2, DONE), ("A 극한", 5, 2, {"score": 0.3}), ("A 미분", 6, 1),
         ("A 응용", 7, 3), ("A 전체 복습", 8, 3, REVIEW)]
    b = [("B 정렬", 5, 1), ("B 탐색", 6, 2)] + B_TASKS[2:]
    return two_plans(a, b)


def task(s, task_id):
    return next(t for t in s.tasks if t.id == task_id)


def snapshot(s):
    return [asdict(t) for t in s.tasks], s.next_id


def rewards(s):
    return (s.xp, s.points, s.streak, s.last_done,
            copy.deepcopy(s.inventory), dict(s.equipped))


def assert_all_plans_ok(s, limit=None):
    """REQUIREMENTS 7-9 per plan (M6): open tasks before the plan's own deadline,
    a review task before it, and per-day open hours over all plans within daily
    (or within `limit` when an action went over the recommendation, H6)."""
    daily = float(s.study["daily_hours"]) if limit is None else limit
    for p in s.plans:
        deadline = date.fromisoformat(p["deadline"])
        mine = [t for t in s.tasks if t.goal_id == p["goal_id"]]
        for t in mine:
            if not t.done:
                assert date.fromisoformat(t.due) < deadline, (p["title"], t)
        assert any(t.kind == "review" and date.fromisoformat(t.due) < deadline
                   for t in mine), p["title"]
    per_day = defaultdict(float)
    for t in s.tasks:
        if not t.done:
            per_day[t.due] += t.hours or 0
    assert all(h <= daily + EPS for h in per_day.values()), dict(per_day)


# --- M1: State.plans, plans(), plan_of() --------------------------------------

def test_state_has_an_empty_plan_list_by_default():
    assert models.State().plans == []


def test_plans_survive_save_and_load(tmp_path):
    s, ga, gb, _ = carry_fits_state()
    path = tmp_path / "state.json"
    models.save(s, path)
    loaded = models.load(path)
    assert loaded.plans == s.plans
    assert [p["goal_id"] for p in loaded.plans] == [ga, gb]
    assert json.loads(path.read_text(encoding="utf-8"))["plans"] == s.plans


def test_plans_returns_the_stored_list_when_there_is_one():
    s, _, _, _ = carry_fits_state()
    assert models.plans(s) == s.plans


def test_old_json_without_plans_reads_as_one_plan(tmp_path):
    s = models.State()
    goal = models.add_goal(s, "자료구조 시험 (마감 2026-12-10)")
    t = models.add_task(s, "스택", d(5), 1, goal_id=goal.id)
    t.hours = 2
    s.study = {"deadline": "2026-12-10", "daily_hours": 3, "goal_id": goal.id,
               "source": "자료구조 시험 범위 원문"}
    raw = asdict(s)
    raw.pop("plans", None)                       # a file written before M1
    path = tmp_path / "state.json"
    path.write_text(json.dumps(raw, ensure_ascii=False), encoding="utf-8")

    loaded = models.load(path)

    assert models.plans(loaded) == [{"goal_id": goal.id, "title": goal.title,
                                     "deadline": "2026-12-10",
                                     "source": "자료구조 시험 범위 원문"}]


def test_old_study_without_goal_or_source_gets_default_title():
    s = models.State()
    s.study = {"deadline": "2026-12-10", "daily_hours": 2}
    assert models.plans(s) == [{"goal_id": None, "title": "공부 범위",
                                "deadline": "2026-12-10", "source": ""}]


def test_no_plans_and_no_study_means_no_plans():
    assert models.plans(models.State()) == []


def test_plan_of_finds_the_plan_with_the_task_goal():
    s, ga, gb, ids = carry_fits_state()
    assert models.plan_of(s, task(s, ids["A 함수"]))["goal_id"] == ga
    assert models.plan_of(s, task(s, ids["B 정렬"]))["deadline"] == B_DEADLINE
    assert models.plan_of(s, task(s, ids["A 전체 복습"]))["title"] == A_TITLE


def test_plan_of_with_one_plan_returns_it_for_any_task():
    s = models.State()
    s.study = {"deadline": "2026-12-10", "daily_hours": 2, "goal_id": 77}
    t = models.add_task(s, "목표 없는 항목", d(5), 1)          # goal_id None
    p = models.plan_of(s, t)
    assert p is not None and p["deadline"] == "2026-12-10"


def test_plan_of_unknown_goal_with_two_plans_is_none():
    # Assumption: "dict | None" in PLAN.md 6 -> None when nothing matches and there are 2+ plans.
    s, _, _, _ = carry_fits_state()
    stray = models.add_task(s, "다른 목표 항목", d(6), 1, goal_id=999)
    assert models.plan_of(s, stray) is None


# --- M5: end_plan --------------------------------------------------------------

def test_end_plan_removes_open_tasks_and_the_plan_entry():
    s, ga, gb, ids = carry_fits_state()
    a_open = [t.id for t in s.tasks if t.goal_id == ga and not t.done]

    removed = models.end_plan(s, ga)

    assert removed == len(a_open) == 4
    assert not any(t.id in a_open for t in s.tasks)
    assert [p["goal_id"] for p in s.plans] == [gb]
    assert [p["goal_id"] for p in models.plans(s)] == [gb]


def test_end_plan_keeps_done_tasks_rewards_and_other_plans():
    s, ga, gb, ids = carry_fits_state()
    s.xp, s.points, s.streak, s.last_done = 40, 25, 2, "2026-12-03"
    s.inventory = [{"grade": "일반", "slot": "모자", "name": "밀짚모자"}]
    s.equipped = {"모자": "밀짚모자"}
    before_rewards = rewards(s)
    done_a = asdict(task(s, ids["A 집합"]))
    b_tasks = [asdict(t) for t in s.tasks if t.goal_id == gb]
    b_plan = copy.deepcopy(s.plans[1])

    models.end_plan(s, ga)

    assert asdict(task(s, ids["A 집합"])) == done_a
    assert [asdict(t) for t in s.tasks if t.goal_id == gb] == b_tasks
    assert s.plans == [b_plan]
    assert rewards(s) == before_rewards


def test_end_plan_unknown_goal_raises_key_error_and_changes_nothing():
    s, _, _, _ = carry_fits_state()
    before = snapshot(s), copy.deepcopy(s.plans)
    with pytest.raises(KeyError):
        models.end_plan(s, 9999)
    assert (snapshot(s), s.plans) == before


# --- M3: used_hours and build_schedule(used=) ----------------------------------

def test_used_hours_sums_open_tasks_from_today_by_date():
    s = models.State()
    for title, day, hours, done in [("오늘1", 5, 2, False), ("오늘2", 5, 1, False),
                                    ("내일", 6, 1.5, False), ("완료", 5, 2, True),
                                    ("밀림", 4, 2, False)]:
        t = models.add_task(s, title, d(day), 1)
        t.hours, t.done = hours, done

    used = scheduler.used_hours(s.tasks, TODAY)

    assert used == {d(5): pytest.approx(3.0), d(6): pytest.approx(1.5)}
    assert all(isinstance(k, date) for k in used)


TOPICS = [Topic("가 주제", 2, 1, "가 근거"), Topic("나 주제", 3, 2, "나 근거")]
# today 12/1, deadline 12/7: study days 12/1-12/5, review day 12/6
B_TODAY, B_DEADLINE_DATE = date(2026, 12, 1), date(2026, 12, 7)


def per_day_with(slots, used):
    total = defaultdict(float, {k: v for k, v in used.items()})
    for sl in slots:
        total[sl.day] += sl.hours
    return total


def test_build_schedule_places_topics_only_into_leftover_hours():
    used = {d(1): 3.0, d(2): 2.0, d(4): 3.0}
    slots = build_schedule(TOPICS, B_TODAY, B_DEADLINE_DATE, 3, used=used)

    study = [sl for sl in slots if sl.kind == "study"]
    assert not any(sl.day in (d(1), d(4)) for sl in study)       # no hours left there
    assert all(B_TODAY <= sl.day <= d(5) for sl in study)
    for i, t in enumerate(TOPICS):
        assert sum(sl.hours for sl in study if sl.topic_index == i) == pytest.approx(t.hours)
    total = per_day_with(slots, used)
    assert all(h <= 3 + EPS for h in total.values()), dict(total)


def test_review_slot_gets_what_is_left_on_the_day_before_the_deadline():
    slots = build_schedule(TOPICS, B_TODAY, B_DEADLINE_DATE, 3, used={d(6): 1.0})
    review = [sl for sl in slots if sl.kind == "review"]
    assert len(review) == 1
    assert review[0].day == d(6)
    assert review[0].hours == pytest.approx(2.0)


def test_no_room_on_the_review_day_gets_a_one_hour_review():
    # H3 (12/21): no longer Infeasible; the review slot gets min(1, daily) = 1h
    slots = build_schedule(TOPICS, B_TODAY, B_DEADLINE_DATE, 3, used={d(6): 3.0})
    review = [sl for sl in slots if sl.kind == "review"]
    assert [(sl.day, sl.hours) for sl in review] == [(d(6), pytest.approx(1.0))]


def test_not_enough_leftover_hours_is_infeasible_with_the_shortfall():
    # H2 (12/21): only 24h a day is a hard limit. deadline 12/3: one study day (12/1)
    # with 22h used leaves 2h under the cap, topics need 4h
    topics = [Topic("가 주제", 2, 1, "가"), Topic("나 주제", 2, 1, "나")]
    with pytest.raises(Infeasible) as e:
        build_schedule(topics, B_TODAY, d(3), 2, used={d(1): 22.0})
    assert e.value.shortfall == pytest.approx(2.0)


def test_exactly_enough_leftover_hours_fits():
    topics = [Topic("가 주제", 3, 1, "가")]
    slots = build_schedule(topics, B_TODAY, d(5), 2, used={d(1): 2.0, d(2): 1.0})
    total = per_day_with(slots, {d(1): 2.0, d(2): 1.0})
    assert sum(sl.hours for sl in slots if sl.kind == "study") == pytest.approx(3.0)
    assert all(h <= 2 + EPS for h in total.values())


def test_used_none_or_empty_is_the_old_behaviour():
    old = build_schedule(TOPICS, B_TODAY, B_DEADLINE_DATE, 3)
    assert build_schedule(TOPICS, B_TODAY, B_DEADLINE_DATE, 3, used=None) == old
    assert build_schedule(TOPICS, B_TODAY, B_DEADLINE_DATE, 3, used={}) == old
    assert [sl for sl in old if sl.kind == "review"][0].hours == 3


# --- M6: agent over several plans ----------------------------------------------

def test_plan_tasks_covers_every_plan():
    s, ga, gb, _ = carry_fits_state()
    ids = {t.id for t in agent.plan_tasks(s)}
    assert {t.id for t in s.tasks if t.goal_id in (ga, gb)} <= ids


def test_observe_has_a_summary_per_plan():
    s, ga, gb, ids = carry_fits_state()
    before = snapshot(s)
    obs = agent.observe(s, TODAY)
    assert snapshot(s) == before

    by_goal = {p["goal_id"]: p for p in obs["plans"]}
    assert set(by_goal) == {ga, gb}
    for p in by_goal.values():
        assert {"goal_id", "title", "deadline", "remaining_days", "open_hours",
                "completion_rate"} <= set(p)
    a, b = by_goal[ga], by_goal[gb]
    assert (a["title"], a["deadline"], a["remaining_days"]) == (A_TITLE, A_DEADLINE, 4)
    assert a["open_hours"] == pytest.approx(8)           # 2 + 2 + 1 + 3
    assert a["completion_rate"] == pytest.approx(0.2)    # 1 of 5
    assert (b["title"], b["deadline"], b["remaining_days"]) == (B_TITLE, B_DEADLINE, 11)
    assert b["open_hours"] == pytest.approx(12)
    assert b["completion_rate"] == pytest.approx(0.0)


def test_observe_old_keys_cover_all_plans():
    s, ga, gb, ids = carry_fits_state()
    obs = agent.observe(s, TODAY)
    assert obs["overdue"] == [ids["A 함수"]]             # A's task, though study points at B
    assert obs["remaining_hours"] == pytest.approx(20)


def test_carry_fits_uses_the_task_own_plan_deadline():
    s, _, _, ids = carry_fits_state()
    assert agent.observe(s, TODAY)["carry_fits"] == [ids["A 함수"]]
    s, _, _, ids = carry_no_room_state()
    assert agent.observe(s, TODAY)["carry_fits"] == []    # B's free days are past A's deadline


def test_carry_over_moves_within_own_plan_and_counts_all_plans_per_day():
    s, ga, _, ids = carry_fits_state()
    changes = agent.apply_action(s, agent.Action("carry_over", [ids["A 함수"]], "밀림"), TODAY)
    assert changes and changes[0]["id"] == ids["A 함수"]
    assert task(s, ids["A 함수"]).due == "2026-12-07"   # 12/5, 12/6 are full with B's tasks
    assert_all_plans_ok(s)


def test_carry_over_with_no_room_goes_over_but_not_past_own_plan_deadline():
    # H6 (12/21): with no room before A's deadline the task goes over the
    # recommendation (12/5-12/7 all hold 3h -> lowest height 5 on 12/5) instead of
    # being rolled back; B's free days after A's deadline are still never used.
    s, _, _, ids = carry_no_room_state()
    changes = agent.apply_action(s, agent.Action("carry_over", [ids["A 함수"]], "밀림"), TODAY)
    assert changes and changes[0]["id"] == ids["A 함수"]
    assert task(s, ids["A 함수"]).due == "2026-12-05"
    assert_all_plans_ok(s, limit=5)


def test_split_stays_before_own_plan_deadline():
    s, ga, _, ids = split_fits_state()
    changes = agent.apply_action(s, agent.Action("split", [ids["A 함수"]], "길다"), TODAY)
    assert len(changes) >= 2
    pieces = [t for t in s.tasks if t.title.startswith("A 함수")]
    assert sum(t.hours for t in pieces) == pytest.approx(3)
    assert all(t.goal_id == ga for t in pieces)
    assert all(TODAY <= date.fromisoformat(t.due) <= d(7) for t in pieces)
    assert_all_plans_ok(s)


def test_split_with_no_room_goes_over_but_not_past_own_plan_deadline():
    # H6 (12/21): 12/5 2h, 12/6 2h, 12/7 3h; pieces of at most 1.5h first fit at
    # height 3.5 (12/5 1.5h + 12/6 1.5h), all before A's review day.
    s, ga, _, ids = split_no_room_state()
    changes = agent.apply_action(s, agent.Action("split", [ids["A 함수"]], "길다"), TODAY)
    assert len(changes) >= 2
    pieces = [t for t in s.tasks if t.title.startswith("A 함수")]
    assert sum(t.hours for t in pieces) == pytest.approx(3)
    assert all(t.goal_id == ga for t in pieces)
    assert all(TODAY <= date.fromisoformat(t.due) <= d(7) for t in pieces)
    assert_all_plans_ok(s, limit=3.5)


def test_add_review_goes_before_own_plan_review_day():
    s, ga, _, ids = review_fits_state()
    changes = agent.apply_action(s, agent.Action("add_review", [ids["A 극한"]], "약함"), TODAY)
    assert len(changes) == 1 and changes[0]["before"] is None
    new = task(s, changes[0]["id"])
    assert new.title == "보충 복습: A 극한"
    assert new.goal_id == ga
    assert new.hours == pytest.approx(1.0)
    assert new.due == "2026-12-07"                      # A's deadline - 2
    assert_all_plans_ok(s)


def test_add_review_with_no_room_goes_over_but_not_past_own_plan_review_day():
    # H6 (12/21): 12/5-12/7 all hold 3h; the 1h review goes over to height 4 on
    # 12/5 instead of being rolled back, never onto A's review day or later.
    s, ga, _, ids = review_no_room_state()
    changes = agent.apply_action(s, agent.Action("add_review", [ids["A 극한"]], "약함"), TODAY)
    assert len(changes) == 1 and changes[0]["before"] is None
    new = task(s, changes[0]["id"])
    assert (new.title, new.goal_id) == ("보충 복습: A 극한", ga)
    assert (new.due, new.hours) == ("2026-12-05", pytest.approx(1.0))
    assert_all_plans_ok(s, limit=4)


def test_reprioritize_across_plans_past_a_deadline_is_rolled_back():
    # B 그래프 (12/10) first -> it takes A 극한's 12/5 and A 극한 gets 12/10 >= A's deadline
    # Assumption: refusing a cross-plan reprioritize up front (PlannerError) is also fine;
    # PLAN.md 6 only requires that the state ends up unchanged.
    s, _, _, ids = carry_fits_state()
    before = snapshot(s)
    action = agent.Action("reprioritize", [ids["B 그래프"], ids["A 극한"]], "순서")
    try:
        assert agent.apply_action(s, action, TODAY) == []
    except PlannerError:
        pass
    assert snapshot(s) == before


def test_prompt_shows_every_plan_and_its_tasks():
    s, _, _, ids = carry_fits_state()
    llm = FakeLLM(action_json("no_action", [], "계획대로"))
    agent.run_agent(s, TODAY, llm)
    p = llm.prompts[0]
    for text in (A_TITLE, B_TITLE, A_DEADLINE, B_DEADLINE, "A 함수", "B 그래프"):
        assert text in p, text


# The last value is the highest allowed day total after the run: the shared
# recommendation (DAILY) when the action fits, or the lowest height the action
# needs when it has to go over it (H6, 12/21: the no_room cases are no longer
# rolled back).
RUNS = [
    (carry_fits_state, "carry_over", "A 함수", "carry_over", DAILY),
    (carry_no_room_state, "carry_over", "A 함수", "carry_over", 5),
    (split_fits_state, "split", "A 함수", "split", DAILY),
    (split_no_room_state, "split", "A 함수", "split", 3.5),
    (review_fits_state, "add_review", "A 극한", "add_review", DAILY),
    (review_no_room_state, "add_review", "A 극한", "add_review", 4),
]


@pytest.mark.parametrize("make, kind, target, recorded, limit", RUNS,
                         ids=[f"{m.__name__}-{k}" for m, k, _, _, _ in RUNS])
def test_run_agent_keeps_every_plan_valid(make, kind, target, recorded, limit):
    s, _, _, ids = make()
    before = snapshot(s)
    xp_points = rewards(s)

    dec = agent.run_agent(s, TODAY, FakeLLM(action_json(kind, [ids[target]], "재조정")))

    assert dec["action"] == recorded
    assert "plans" in dec["observation"]
    assert len(s.decisions) == 1
    if recorded == "no_action":
        assert snapshot(s) == before                     # rolled back
        assert dec["changes"] == []
    else:
        assert dec["changes"]
    assert_all_plans_ok(s, limit=limit)
    assert rewards(s) == xp_points


def test_run_agent_with_ask_changes_nothing_and_sees_both_plans():
    s, ga, gb, _ = carry_no_room_state()
    before = snapshot(s)
    dec = agent.run_agent(s, TODAY, FakeLLM(action_json(
        "ask", [], "A 마감 전에 시간이 없다", "A 범위를 줄일까요?")))
    assert dec["action"] == "ask"
    assert {p["goal_id"] for p in dec["observation"]["plans"]} == {ga, gb}
    assert snapshot(s) == before
    assert_all_plans_ok(s)
