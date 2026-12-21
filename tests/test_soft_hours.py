"""Daily hours are a recommendation (REQUIREMENTS H2, H3, H6, H7; PLAN.md 7): scheduler and agent.

Contracts used by these tests (PLAN.md section 7):
- scheduler.MAX_DAY_HOURS == 24, scheduler.HOURS_STEP == 0.25.
- scheduler.level(topic_hours, days, daily_hours, used=None): daily_hours if the
  hours fit; else the smallest daily_hours + k*0.25 (k >= 1) with
  sum(max(0, L - used[d]) for d in days) >= topic_hours. Over 24 or no days -> Infeasible.
- scheduler.over_days(load, daily_hours) -> {key: hours over} for the days over only.
- build_schedule fills each study day up to level(...) - used[d], front first.
  The review slot gets daily - used(deadline-1), or min(1, daily) if that is below 1.
- check_schedule only enforces MAX_DAY_HOURS per day (the other rules stay).
- Agent: carry_over / split / add_review first try the recommendation as before;
  if nothing fits they retry at daily+0.25, daily+0.5, ... up to 24 and use the
  first height that works. Own-plan deadline, review day, 24h, the 3-change limit
  and done-task protection still hold; a broken result is rolled back.
- observe(...)["over_days"] == [{"date", "hours", "over"}] from today on, by date.
- observe(...)["over_needed"] == [{"id", "title", "over"}]: overdue tasks not in
  carry_fits, with (total - recommendation) of the least-over own study day if
  moved whole.
- run_agent(...)["over_days"]: the over days after the decision (same format).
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
from jarvis.scheduler import Infeasible, Slot, build_schedule
from jarvis.scope import Topic

EPS = 1e-9


def d(day: int) -> date:
    return date(2026, 12, day)


def topics(*hours):
    return [Topic(f"주제{i}", h, 2, f"주제{i} 근거 문장") for i, h in enumerate(hours)]


def totals(slots, used=None, kind=None):
    """Per-day hours of the slots (only `kind` if given), plus `used`."""
    t = defaultdict(float, used or {})
    for s in slots:
        if kind is None or s.kind == kind:
            t[s.day] += s.hours
    return dict(t)


def fits(hours, days, height, used=None):
    used = used or {}
    return sum(max(0.0, height - used.get(x, 0.0)) for x in days) >= hours - EPS


# =============================================================================
# scheduler: constants, level, over_days
# =============================================================================

def test_constants():
    assert scheduler.MAX_DAY_HOURS == 24
    assert scheduler.HOURS_STEP == 0.25


def test_level_is_the_recommendation_when_the_hours_fit():
    assert scheduler.level(4, [d(1), d(2)], 2) == pytest.approx(2)       # exactly full
    assert scheduler.level(3, [d(1), d(2)], 2) == pytest.approx(2)
    assert scheduler.level(0.5, [d(1)], 2) == pytest.approx(2)
    assert scheduler.level(4, [d(1), d(2)], 2, used=None) == pytest.approx(2)


@pytest.mark.parametrize("hours, n_days, daily, expected", [
    (6, 2, 2, 3.0),
    (5, 2, 2, 2.5),
    (4.1, 2, 2, 2.25),
    (6.5, 3, 2, 2.25),
    (3, 2, 1.3, 1.55),        # steps are counted from the recommendation, not from 0
    (48, 2, 2, 24.0),         # the hard cap itself still works
])
def test_level_goes_up_in_quarter_steps_to_the_lowest_height_that_fits(hours, n_days, daily,
                                                                        expected):
    days = [d(1 + i) for i in range(n_days)]
    got = scheduler.level(hours, days, daily)
    assert got == pytest.approx(expected)
    k = (got - daily) / 0.25
    assert k == pytest.approx(round(k)) and round(k) >= 1
    assert fits(hours, days, got)
    assert not fits(hours, days, got - 0.25)


def test_level_counts_only_what_used_leaves_free():
    # rooms at L: (L-3) + (L-1) >= 5.5 -> L = 4.75 (4.5 gives only 5)
    assert scheduler.level(5.5, [d(1), d(2)], 3, used={d(1): 3, d(2): 1}) == pytest.approx(4.75)
    # a day already above the height gives nothing (never a negative room)
    assert scheduler.level(4, [d(1), d(2)], 2, used={d(1): 10}) == pytest.approx(4)


def test_level_past_24_hours_is_infeasible():
    with pytest.raises(Infeasible):
        scheduler.level(48.25, [d(1), d(2)], 2)
    with pytest.raises(Infeasible):
        scheduler.level(5, [d(1)], 2, used={d(1): 20})           # would need 25


def test_level_without_study_days_is_infeasible():
    with pytest.raises(Infeasible):
        scheduler.level(1, [], 2)


def test_over_days_lists_only_the_days_over_with_the_same_keys():
    load = {"2026-12-01": 3, "2026-12-02": 2, "2026-12-03": 2.5, "2026-12-04": 0.5}
    got = scheduler.over_days(load, 2)
    assert set(got) == {"2026-12-01", "2026-12-03"}
    assert got["2026-12-01"] == pytest.approx(1)
    assert got["2026-12-03"] == pytest.approx(0.5)

    by_date = scheduler.over_days({d(1): 4.0, d(2): 1.0}, 3)
    assert list(by_date) == [d(1)] and by_date[d(1)] == pytest.approx(1)


def test_over_days_is_empty_when_nothing_is_over():
    """Assumption: float dust within 1e-9 of the recommendation is not "over"."""
    assert scheduler.over_days({}, 2) == {}
    assert scheduler.over_days({"2026-12-01": 2, "2026-12-02": 1.5}, 2) == {}
    assert scheduler.over_days({"2026-12-01": 0.1 + 0.2 + 1.7}, 2) == {}


# =============================================================================
# scheduler: build_schedule over the recommendation (H2)
# =============================================================================

def test_schedule_within_the_recommendation_is_unchanged():
    slots = build_schedule(topics(2, 3), d(1), d(7), 3)
    assert slots == [
        Slot(d(1), "주제0", 2, "study", 0),
        Slot(d(1), "주제1 (1/2)", 1, "study", 1),
        Slot(d(2), "주제1 (2/2)", 2, "study", 1),
        Slot(d(6), "전체 복습", 3, "review", None),
    ]


def test_over_schedule_is_built_with_every_topic_hour():
    # deadline 12/5: study days 12/1-12/3 hold 6h at 2h a day; topics need 6.5h
    ts = topics(2, 3, 1.5)
    slots = build_schedule(ts, d(1), d(5), 2)
    study = [s for s in slots if s.kind == "study"]
    for i, t in enumerate(ts):
        assert sum(s.hours for s in study if s.topic_index == i) == pytest.approx(t.hours)
    assert all(d(1) <= s.day <= d(3) for s in study)
    review = [s for s in slots if s.kind == "review"]
    assert [(s.day, s.hours) for s in review] == [(d(4), pytest.approx(2))]


def test_over_schedule_raises_every_study_day_to_the_level_front_first():
    days = [d(1), d(2), d(3)]
    slots = build_schedule(topics(2, 3, 1.5), d(1), d(5), 2)
    per_day = totals(slots, kind="study")
    assert per_day == {d(1): pytest.approx(2.25), d(2): pytest.approx(2.25),
                       d(3): pytest.approx(2.0)}                 # only the last day is lower
    assert max(per_day.values()) == pytest.approx(scheduler.level(6.5, days, 2))


def test_over_schedule_with_used_fills_up_to_level_minus_used():
    # rooms at L: (L-2) + (L-1) + L >= 5 -> L = 2.75
    used = {d(1): 2.0, d(2): 1.0}
    slots = build_schedule(topics(2, 3), d(1), d(5), 2, used=used)
    per_day = totals([s for s in slots if s.kind == "study"], used)
    assert per_day == {d(1): pytest.approx(2.75), d(2): pytest.approx(2.75),
                       d(3): pytest.approx(2.5)}
    assert scheduler.level(5, [d(1), d(2), d(3)], 2, used=used) == pytest.approx(2.75)


@pytest.mark.parametrize("hours, deadline_day, daily, used", [
    ((2, 3, 1.5), 5, 2, {}),
    ((4, 4, 4), 6, 2.5, {}),
    ((3,), 4, 1.3, {}),
    ((2, 2), 5, 2, {d(1): 2.0, d(2): 1.0}),
    ((10, 7.5), 5, 3, {d(2): 3.0}),
])
def test_over_schedule_peak_is_recommendation_plus_quarter_steps(hours, deadline_day, daily, used):
    days = scheduler.study_days(d(1), d(deadline_day))
    slots = build_schedule(topics(*hours), d(1), d(deadline_day), daily, used=dict(used))
    per_day = totals([s for s in slots if s.kind == "study"], used)
    peak = max(per_day[x] for x in days)
    assert peak > daily + EPS
    k = (peak - daily) / 0.25
    assert k == pytest.approx(round(k))
    assert peak == pytest.approx(scheduler.level(sum(hours), days, daily, used=dict(used)))
    assert not fits(sum(hours), days, peak - 0.25, used)       # 0.25 lower is not enough
    assert peak <= scheduler.MAX_DAY_HOURS + EPS


def test_more_than_24_hours_a_day_is_infeasible():
    """Assumption: the shortfall is counted against 24h a day (here 50 - 48 = 2)."""
    with pytest.raises(Infeasible) as e:
        build_schedule(topics(25, 25), d(1), d(4), 2)
    assert e.value.shortfall == pytest.approx(2)


def test_exactly_24_hours_a_day_fits():
    slots = build_schedule(topics(24, 24), d(1), d(4), 2)
    per_day = totals(slots, kind="study")
    assert per_day == {d(1): pytest.approx(24), d(2): pytest.approx(24)}


def test_24_hours_counts_the_hours_other_plans_use():
    # deadline 12/3: one study day (12/1) with 20h used -> 4h left under the cap
    slots = build_schedule(topics(4), d(1), d(3), 2, used={d(1): 20.0})
    assert totals(slots, {d(1): 20.0}, kind="study")[d(1)] == pytest.approx(24)
    with pytest.raises(Infeasible):
        build_schedule(topics(4.25), d(1), d(3), 2, used={d(1): 20.0})


@pytest.mark.parametrize("deadline_day", [1, 2], ids=["deadline-today", "deadline-tomorrow"])
def test_no_study_day_is_still_infeasible(deadline_day):
    with pytest.raises(Infeasible):
        build_schedule(topics(1), d(1), d(deadline_day), 2)


# =============================================================================
# scheduler: review slot hours (H3)
# =============================================================================

@pytest.mark.parametrize("daily, used_on_review, expected", [
    (3, None, 3), (3, 1, 2), (3, 2, 1), (2, 0.75, 1.25),
    (3, 2.5, 1),        # 0.5 left -> 1
    (3, 3, 1),          # nothing left: no longer Infeasible
    (3, 5, 1),          # already over on that day
    (0.5, None, 0.5),
    (0.5, 0.5, 0.5),    # recommendation below 1h -> min(1, 0.5)
])
def test_review_slot_hours(daily, used_on_review, expected):
    used = {} if used_on_review is None else {d(6): float(used_on_review)}
    slots = build_schedule(topics(1), d(1), d(7), daily, used=used)
    review = [s for s in slots if s.kind == "review"]
    assert len(review) == 1 and review[0].day == d(6)
    assert review[0].hours == pytest.approx(expected)


def test_review_slot_may_not_push_the_review_day_past_24_hours():
    """Assumption: a review day that cannot take even its 1h under 24h is Infeasible."""
    with pytest.raises(Infeasible):
        build_schedule(topics(1), d(1), d(7), 3, used={d(6): 23.5})


# =============================================================================
# scheduler: check_schedule only enforces 24h a day
# =============================================================================

def test_check_schedule_allows_days_over_the_recommendation():
    slots = [Slot(d(1), "가", 5, "study", 0), Slot(d(2), "나", 3, "study", 1),
             Slot(d(7), "전체 복습", 2, "review", None)]
    assert scheduler.check_schedule(slots, d(8), 2) == []


def test_check_schedule_still_rejects_more_than_24_hours_a_day():
    ok = [Slot(d(1), "가", 20, "study", 0), Slot(d(1), "나", 4, "study", 1),
          Slot(d(7), "전체 복습", 2, "review", None)]
    assert scheduler.check_schedule(ok, d(8), 2) == []
    bad = [Slot(d(1), "가", 20, "study", 0), Slot(d(1), "나", 4.5, "study", 1),
           Slot(d(7), "전체 복습", 2, "review", None)]
    problems = scheduler.check_schedule(bad, d(8), 2)
    assert problems and all(isinstance(p, str) and p for p in problems)


def test_check_schedule_keeps_the_other_rules():
    on_deadline = [Slot(d(8), "가", 1, "study", 0), Slot(d(7), "전체 복습", 1, "review", None)]
    no_review = [Slot(d(1), "가", 1, "study", 0)]
    assert scheduler.check_schedule(on_deadline, d(8), 2)
    assert scheduler.check_schedule(no_review, d(8), 2)


def test_built_over_schedule_passes_check_schedule():
    slots = build_schedule(topics(2, 3, 1.5), d(1), d(5), 2)
    assert scheduler.check_schedule(slots, d(5), 2) == []


# =============================================================================
# agent: fixtures
# =============================================================================

TODAY = d(5)
REVIEW = {"kind": "review"}
DONE = {"done": True}


def single(daily, deadline, specs):
    """One plan. A spec is (title, day, hours) or (title, day, hours, options) with
    options "done", "kind", "score". Returns (state, {title: id})."""
    s = models.State()
    g = models.add_goal(s, f"범위 (마감 {deadline})")
    s.study = {"deadline": deadline, "daily_hours": daily, "goal_id": g.id}
    return s, _add(s, g.id, specs)


def _add(s, goal_id, specs):
    ids = {}
    for spec in specs:
        title, day, hours = spec[:3]
        opts = spec[3] if len(spec) > 3 else {}
        t = models.add_task(s, title, d(day), 2, goal_id=goal_id, kind=opts.get("kind", "normal"))
        t.hours = hours
        t.quiz_score = opts.get("score")
        if opts.get("score") is not None:
            t.quiz_attempts = 1
        if opts.get("done"):
            t.done, t.completed_on = True, d(day).isoformat()
        ids[title] = t.id
    return ids


def roomy_state():
    """Deadline 12/10, 3h a day. B (2h) overdue; 12/8 is free (the old behaviour applies)."""
    return single(3, "2026-12-10", [
        ("A 변수", 3, 2, DONE), ("B 조건문", 4, 2), ("C 반복문", 5, 2), ("D 함수", 6, 2),
        ("E 모듈", 7, 2), ("전체 복습", 9, 2, REVIEW)])


def carry_over_state():
    """Deadline 12/8, 2h a day: study days 12/5 (2h) and 12/6 (1.5h), review 12/7 (2h).
    B (2h) is overdue and fits nowhere within 2h. Lowest height: 12/6 -> 3.5."""
    return single(2, "2026-12-08", [
        ("B 조건문", 4, 2), ("C 반복문", 5, 2), ("D 함수", 6, 1.5), ("전체 복습", 7, 2, REVIEW)])


def light_review_day_state():
    """Study days 12/5 and 12/6 hold 2h each, the review day 12/7 only 0.5h.
    B (2h) must go to a study day (height 4), never to the emptier review day."""
    return single(2, "2026-12-08", [
        ("B 조건문", 4, 2), ("C 반복문", 5, 2), ("D 함수", 6, 2), ("전체 복습", 7, 0.5, REVIEW)])


def split_over_state():
    """Deadline 12/9, 2h a day: 12/5 2h, 12/6 1.5h, 12/7 2h, review 12/8.
    B (3h, pieces at most 1.5h) overdue. 2.75 gives 2.75h of room, 3 gives 3.5h -> height 3:
    12/5 1h, 12/6 1.5h, 12/7 0.5h."""
    return single(2, "2026-12-09", [
        ("B 조건문", 4, 3), ("C 반복문", 5, 2), ("D 함수", 6, 1.5), ("E 모듈", 7, 2),
        ("전체 복습", 8, 2, REVIEW)])


def review_over_state():
    """Deadline 12/8, 2h a day. X (2h, score 0.3) -> 1h supplementary review.
    12/5 has 2h (X), 12/6 1.5h. Lowest height: 12/6 -> 2.5."""
    return single(2, "2026-12-08", [
        ("X 재귀", 5, 2, {"score": 0.3}), ("Y 정렬", 6, 1.5), ("전체 복습", 7, 1, REVIEW)])


def no_study_day_state():
    """Deadline 12/6, today 12/5: no study day is left (12/5 is the review day).
    B (2h, overdue, score 0.3) cannot be carried, split or reviewed at any height."""
    return single(2, "2026-12-06", [
        ("B 조건문", 4, 2, {"score": 0.3}), ("전체 복습", 5, 1, REVIEW)])


def full_24h_state():
    """Deadline 12/8: 12/5 and 12/6 hold 23.5h each. B (2h, overdue, score 0.3):
    whole (25.5h), in pieces (only 1h left in all) or its 1h review (24.5h) breaks 24h."""
    return single(2, "2026-12-08", [
        ("B 조건문", 4, 2, {"score": 0.3}), ("C 반복문", 5, 23.5), ("D 함수", 6, 23.5),
        ("전체 복습", 7, 2, REVIEW)])


A_DEADLINE, B_DEADLINE = "2026-12-09", "2026-12-16"


def two_plans(a_specs, b_specs, daily=3):
    """Plan A (deadline 12/9: study 12/5-12/7, review 12/8) and plan B (12/16, latest)."""
    s = models.State()
    ga = models.add_goal(s, f"A 시험 (마감 {A_DEADLINE})")
    gb = models.add_goal(s, f"B 과제 (마감 {B_DEADLINE})")
    s.plans = [{"goal_id": ga.id, "title": "A 시험", "deadline": A_DEADLINE, "source": ""},
               {"goal_id": gb.id, "title": "B 과제", "deadline": B_DEADLINE, "source": ""}]
    s.study = {"deadline": B_DEADLINE, "daily_hours": daily, "goal_id": gb.id, "source": ""}
    ids = _add(s, ga.id, a_specs)
    ids.update(_add(s, gb.id, b_specs))
    return s, ids


B_PLAN = [("B 정렬", 5, 1), ("B 탐색", 6, 3), ("B 그래프", 10, 3), ("B 트리", 11, 2),
          ("B 전체 복습", 15, 3, REVIEW)]


def two_plans_over_state():
    """A 함수 (2h) overdue. Loads over both plans: 12/5 3h, 12/6 3h, 12/7 2.5h.
    B's days from 12/12 are free but past A's deadline. Lowest height: 12/7 -> 4.5."""
    a = [("A 집합", 3, 2, DONE), ("A 함수", 4, 2), ("A 극한", 5, 2), ("A 미분", 7, 2.5),
         ("A 전체 복습", 8, 3, REVIEW)]
    return two_plans(a, B_PLAN)


def two_plans_24h_state():
    """A's study days hold 23.5h each over both plans: A 함수 (2h) fits before A's
    deadline neither whole nor in pieces (1.5h left in all), even at 24h, while B's
    days after it are free."""
    a = [("A 집합", 3, 2, DONE), ("A 함수", 4, 2), ("A 극한", 5, 22.5), ("A 응용", 6, 20.5),
         ("A 미분", 7, 23.5), ("A 전체 복습", 8, 3, REVIEW)]
    return two_plans(a, B_PLAN)


def task(s, task_id):
    return next(t for t in s.tasks if t.id == task_id)


def snapshot(s):
    return [asdict(t) for t in s.tasks], s.next_id


def rewards(s):
    return (s.xp, s.points, s.streak, s.last_done, copy.deepcopy(s.inventory), dict(s.equipped))


def open_load(s):
    load = defaultdict(float)
    for t in s.tasks:
        if not t.done:
            load[t.due] += t.hours or 0
    return dict(load)


def peak(s, first: int, last: int) -> float:
    """Highest open load over 12/first .. 12/last."""
    load = open_load(s)
    return max(load.get(d(x).isoformat(), 0.0) for x in range(first, last + 1))


def deadlines(s):
    if s.plans:
        return {p["goal_id"]: date.fromisoformat(p["deadline"]) for p in s.plans}
    return {s.study["goal_id"]: date.fromisoformat(s.study["deadline"])}


def assert_hard_rules(s):
    """What still holds after any change: open tasks before their own deadline, a
    review task before each deadline, no day over 24h."""
    for gid, deadline in deadlines(s).items():
        mine = [t for t in s.tasks if t.goal_id == gid]
        assert all(date.fromisoformat(t.due) < deadline for t in mine if not t.done), mine
        assert any(t.kind == "review" and date.fromisoformat(t.due) < deadline for t in mine)
    assert all(h <= 24 + EPS for h in open_load(s).values()), open_load(s)


def over_rows(rows):
    return [(r["date"], round(r["hours"], 4), round(r["over"], 4)) for r in rows]


def needed_rows(rows):
    return [(r["id"], r["title"], round(r["over"], 4)) for r in rows]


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


def act(kind, targets, reason="재조정"):
    return agent.Action(kind, list(targets), reason)


# =============================================================================
# agent: actions go over the recommendation when nothing fits (H6)
# =============================================================================

def test_carry_over_within_the_recommendation_is_unchanged():
    s, ids = roomy_state()
    changes = agent.apply_action(s, act("carry_over", [ids["B 조건문"]]), TODAY)
    assert changes and changes[0]["id"] == ids["B 조건문"]
    assert task(s, ids["B 조건문"]).due == "2026-12-08"      # first day with 2h free
    assert peak(s, 5, 8) <= 3 + EPS


def test_carry_over_with_no_room_goes_to_the_least_loaded_day_at_the_lowest_height():
    s, ids = carry_over_state()
    money = rewards(s)
    changes = agent.apply_action(s, act("carry_over", [ids["B 조건문"]]), TODAY)
    assert changes and changes[0]["id"] == ids["B 조건문"]
    assert changes[0]["before"]["due"] == "2026-12-04"
    assert task(s, ids["B 조건문"]).due == "2026-12-06"
    assert peak(s, 5, 6) == pytest.approx(3.5)          # 12/5 would need 4
    assert_hard_rules(s)
    assert rewards(s) == money


def test_carry_over_never_uses_the_review_day_even_when_it_is_emptier():
    s, ids = light_review_day_state()
    changes = agent.apply_action(s, act("carry_over", [ids["B 조건문"]]), TODAY)
    assert changes
    assert task(s, ids["B 조건문"]).due == "2026-12-05"      # 4h; the review day 12/7 is off-limits
    assert peak(s, 5, 6) == pytest.approx(4)
    assert_hard_rules(s)


def test_split_with_no_room_uses_the_lowest_height_that_holds_all_pieces():
    s, ids = split_over_state()
    changes = agent.apply_action(s, act("split", [ids["B 조건문"]]), TODAY)
    assert len(changes) >= 2
    pieces = sorted((t for t in s.tasks if t.title.startswith("B 조건문")), key=lambda t: t.due)
    assert sum(t.hours for t in pieces) == pytest.approx(3)
    assert [(t.due, t.hours) for t in pieces] == [
        ("2026-12-05", pytest.approx(1)), ("2026-12-06", pytest.approx(1.5)),
        ("2026-12-07", pytest.approx(0.5))]
    assert all(t.hours <= 1.5 + EPS for t in pieces)
    assert peak(s, 5, 7) == pytest.approx(3)
    assert_hard_rules(s)


def test_add_review_with_no_room_goes_to_the_least_loaded_day_at_the_lowest_height():
    s, ids = review_over_state()
    changes = agent.apply_action(s, act("add_review", [ids["X 재귀"]]), TODAY)
    assert len(changes) == 1 and changes[0]["before"] is None
    new = task(s, changes[0]["id"])
    assert new.title == "보충 복습: X 재귀"
    assert (new.due, new.hours) == ("2026-12-06", pytest.approx(1))
    assert peak(s, 5, 6) == pytest.approx(2.5)
    assert_hard_rules(s)


def test_two_plans_carry_over_goes_over_but_stays_before_its_own_deadline():
    s, ids = two_plans_over_state()
    changes = agent.apply_action(s, act("carry_over", [ids["A 함수"]]), TODAY)
    assert changes
    assert task(s, ids["A 함수"]).due == "2026-12-07"         # not B's free days after 12/9
    assert peak(s, 5, 7) == pytest.approx(4.5)
    assert_hard_rules(s)


@pytest.mark.parametrize("make, kind, target", [
    (no_study_day_state, "carry_over", "B 조건문"),
    (no_study_day_state, "split", "B 조건문"),
    (no_study_day_state, "add_review", "B 조건문"),
    (full_24h_state, "carry_over", "B 조건문"),
    (full_24h_state, "split", "B 조건문"),
    (full_24h_state, "add_review", "B 조건문"),
    (two_plans_24h_state, "carry_over", "A 함수"),
    (two_plans_24h_state, "split", "A 함수"),
], ids=["deadline-carry", "deadline-split", "deadline-review", "24h-carry", "24h-split",
        "24h-review", "own-deadline-carry", "own-deadline-split"])
def test_deadline_review_day_and_24h_are_still_rolled_back(make, kind, target):
    s, ids = make()
    before = snapshot(s)
    assert agent.apply_action(s, act(kind, [ids[target]]), TODAY) == []
    assert snapshot(s) == before


def test_done_target_and_more_than_three_targets_are_still_refused():
    s, ids = carry_over_state()
    done = models.add_task(s, "끝난 항목", d(3), 1, goal_id=s.study["goal_id"])
    done.hours, done.done, done.completed_on = 1, True, "2026-12-03"
    before = snapshot(s)
    for action in (act("carry_over", [done.id]),
                   act("reprioritize", [ids["B 조건문"], ids["C 반복문"], ids["D 함수"], done.id])):
        try:
            changes = agent.apply_action(s, action, TODAY)
        except (PlannerError, ValueError):
            changes = []
        assert changes == []
        assert snapshot(s) == before


def test_run_agent_records_the_over_change_instead_of_rolling_it_back():
    s, ids = carry_over_state()
    dec = agent.run_agent(s, TODAY, FakeLLM(action_json("carry_over", [ids["B 조건문"]], "밀렸다")))
    assert dec["action"] == "carry_over" and dec["targets"] == [ids["B 조건문"]]
    assert dec["changes"] and "proposed" not in dec
    assert task(s, ids["B 조건문"]).due == "2026-12-06"
    assert_hard_rules(s)


# =============================================================================
# agent: observe over_days / over_needed, decision over_days (H7)
# =============================================================================

def over_days_state():
    """Deadline 12/10, 2h a day. 12/4 (past, 3h) is overdue; 12/5 has 3h, 12/6 2h,
    12/7 2.5h, 12/8 nothing, review 12/9 2h."""
    return single(2, "2026-12-10", [
        ("O 지난 항목", 4, 3), ("P 큰 항목", 5, 3), ("Q 보통 항목", 6, 2),
        ("R 작은 항목", 7, 1), ("S 작은 항목", 7, 1.5), ("전체 복습", 9, 2, REVIEW)])


def test_observe_lists_the_over_days_from_today_by_date():
    s, _ = over_days_state()
    before = snapshot(s)
    obs = agent.observe(s, TODAY)
    assert snapshot(s) == before
    assert over_rows(obs["over_days"]) == [("2026-12-05", 3, 1), ("2026-12-07", 2.5, 0.5)]


def test_observe_over_days_is_empty_within_the_recommendation():
    s, _ = roomy_state()
    assert agent.observe(s, TODAY)["over_days"] == []


def test_observe_over_needed_for_an_overdue_task_that_fits_nowhere():
    """Assumption: carry_fits keeps its old meaning (fits whole within the recommendation),
    since PLAN.md 7 defines over_needed as the overdue tasks missing from carry_fits."""
    s, ids = carry_over_state()
    obs = agent.observe(s, TODAY)
    assert obs["carry_fits"] == []                     # still computed within the recommendation
    assert needed_rows(obs["over_needed"]) == [(ids["B 조건문"], "B 조건문", 1.5)]   # 12/6: 3.5 - 2


def test_observe_over_needed_is_empty_when_the_overdue_task_fits():
    s, ids = roomy_state()
    obs = agent.observe(s, TODAY)
    assert obs["carry_fits"] == [ids["B 조건문"]]
    assert obs["over_needed"] == []


def test_observe_over_needed_lists_only_tasks_missing_from_carry_fits():
    s, ids = single(3, "2026-12-10", [
        ("X 짧은 항목", 3, 1), ("Y 긴 항목", 4, 3), ("가", 5, 2), ("나", 6, 2), ("다", 7, 2),
        ("라", 8, 2), ("전체 복습", 9, 3, REVIEW)])
    obs = agent.observe(s, TODAY)
    assert obs["carry_fits"] == [ids["X 짧은 항목"]]
    assert needed_rows(obs["over_needed"]) == [(ids["Y 긴 항목"], "Y 긴 항목", 2)]   # 2 + 3 - 3


def test_observe_over_needed_uses_the_task_own_plan_deadline():
    s, ids = two_plans_over_state()
    obs = agent.observe(s, TODAY)
    # B's free days after A's deadline do not count: least over is 12/7 (2.5 + 2 - 3)
    assert needed_rows(obs["over_needed"]) == [(ids["A 함수"], "A 함수", 1.5)]


def test_run_agent_records_the_over_days_after_the_decision():
    s, ids = carry_over_state()
    dec = agent.run_agent(s, TODAY, FakeLLM(action_json("carry_over", [ids["B 조건문"]], "밀렸다")))
    assert over_rows(dec["over_days"]) == [("2026-12-06", 3.5, 1.5)]
    assert over_rows(dec["observation"]["over_days"]) == []        # before: nothing was over
    json.dumps(dec, ensure_ascii=False)


def test_run_agent_over_days_without_a_change_match_the_observation():
    s, _ = over_days_state()
    dec = agent.run_agent(s, TODAY, FakeLLM(action_json("no_action", [], "그대로")))
    assert over_rows(dec["over_days"]) == over_rows(dec["observation"]["over_days"])
    assert over_rows(dec["over_days"]) == [("2026-12-05", 3, 1), ("2026-12-07", 2.5, 0.5)]


def test_run_agent_over_days_is_empty_when_nothing_is_over():
    s, _ = roomy_state()
    dec = agent.run_agent(s, TODAY, FakeLLM(action_json("no_action", [], "계획대로")))
    assert dec["over_days"] == []


def test_over_days_survive_save_and_load(tmp_path):
    s, ids = carry_over_state()
    agent.run_agent(s, TODAY, FakeLLM(action_json("carry_over", [ids["B 조건문"]], "밀렸다")))
    path = tmp_path / "state.json"
    models.save(s, path)
    assert models.load(path).decisions[-1]["over_days"] == s.decisions[-1]["over_days"]


def test_prompt_calls_the_hours_a_recommendation_and_explains_over_needed():
    s, _ = carry_over_state()
    llm = FakeLLM(action_json("no_action", [], "그대로"))
    agent.run_agent(s, TODAY, llm)
    p = llm.prompts[0]
    assert "권장" in p
    assert "over_needed" in p
    assert "절반" in p                  # the half-of-the-recommendation rule (PLAN.md 7)
