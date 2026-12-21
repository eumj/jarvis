"""Project 2: input checks and schedule building (REQUIREMENTS 2, 7-10, 12).

Layout used by these tests (PLAN.md section 4): study days run from today to
two days before the deadline, the day before the deadline is the review day.
So the time available for topics is (deadline - 1 - today).days * daily_hours.
"""
import importlib
import json
from collections import defaultdict
from datetime import date, timedelta

import pytest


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
scheduler = _need("jarvis.scheduler")

TODAY = date(2026, 12, 1)
DEADLINE = date(2026, 12, 8)     # study 12/1-12/6, review 12/7
HANGUL = r"[가-힣]"


def topic(title, hours, difficulty=2):
    return scope.Topic(title=title, hours=hours, difficulty=difficulty,
                       evidence=f"{title}을 공부한다.")


def slot(day, hours, kind="study", topic_index=0, title="주제"):
    return scheduler.Slot(day=day, title=title, hours=hours, kind=kind,
                          topic_index=None if kind == "review" else topic_index)


def day_totals(slots):
    totals = defaultdict(float)
    for s in slots:
        totals[s.day] += s.hours
    return totals


# --- validate_inputs (req 2) ---

def test_valid_inputs_pass():
    assert scheduler.validate_inputs(DEADLINE, 2, TODAY) is None


def test_missing_deadline_is_rejected():
    with pytest.raises(ValueError, match=HANGUL):
        scheduler.validate_inputs(None, 2, TODAY)


def test_deadline_before_today_is_rejected():
    with pytest.raises(ValueError, match=HANGUL):
        scheduler.validate_inputs(TODAY - timedelta(days=1), 2, TODAY)


@pytest.mark.parametrize("hours", [0, -1, -0.5])
def test_daily_hours_zero_or_less_is_rejected(hours):
    with pytest.raises(ValueError, match=HANGUL):
        scheduler.validate_inputs(DEADLINE, hours, TODAY)


# --- build_schedule (req 7-10) ---

def three_topics():
    return [topic("변수", 2), topic("반복문", 3), topic("함수", 1.5)]


def test_every_slot_is_between_today_and_the_deadline():
    slots = scheduler.build_schedule(three_topics(), TODAY, DEADLINE, 2)
    assert slots
    assert all(TODAY <= s.day < DEADLINE for s in slots)


def test_daily_total_never_exceeds_daily_hours():
    slots = scheduler.build_schedule(three_topics(), TODAY, DEADLINE, 2)
    assert all(h <= 2 + 1e-9 for h in day_totals(slots).values())


def test_review_day_exists_before_the_deadline():
    slots = scheduler.build_schedule(three_topics(), TODAY, DEADLINE, 2)
    reviews = [s for s in slots if s.kind == "review"]
    assert reviews
    assert all(s.day <= DEADLINE - timedelta(days=1) for s in reviews)
    assert all(s.topic_index is None and s.hours > 0 for s in reviews)


def test_every_topic_gets_all_its_hours():
    topics = three_topics()
    slots = scheduler.build_schedule(topics, TODAY, DEADLINE, 2)
    for i, t in enumerate(topics):
        got = sum(s.hours for s in slots if s.kind == "study" and s.topic_index == i)
        assert got == pytest.approx(t.hours)
    assert {s.kind for s in slots} == {"study", "review"}


def test_topic_longer_than_a_day_is_split_over_days():
    slots = scheduler.build_schedule([topic("자료구조", 5)], TODAY, DEADLINE, 2)
    parts = [s for s in slots if s.kind == "study" and s.topic_index == 0]
    assert len(parts) >= 3
    assert len({s.day for s in parts}) == len(parts)
    assert all(s.hours <= 2 for s in parts)


@pytest.mark.parametrize("hours, daily, deadline", [
    ([2, 3, 1.5], 2, date(2026, 12, 8)),
    ([4, 2.5, 3], 1.5, date(2026, 12, 15)),
    ([3, 4], 4, date(2026, 12, 4)),
    ([1, 1, 1, 1, 1, 1], 3, date(2026, 12, 5)),
])
def test_built_schedule_passes_check_schedule(hours, daily, deadline):
    topics = [topic(f"주제{i}", h) for i, h in enumerate(hours)]
    slots = scheduler.build_schedule(topics, TODAY, deadline, daily)
    assert scheduler.check_schedule(slots, deadline, daily) == []


def test_dates_in_llm_reply_do_not_change_the_schedule():
    doc = "1장 변수를 공부한다.\n2장 함수를 공부한다.\n"
    raw = json.dumps([
        {"title": "변수", "hours": 2, "difficulty": 1,
         "evidence": "1장 변수를 공부한다.", "date": "2030-01-01"},
        {"title": "함수", "hours": 2, "difficulty": 2,
         "evidence": "2장 함수를 공부한다.", "date": "2020-05-05", "day": 30},
    ], ensure_ascii=False)
    topics = scope.parse_topics(raw, doc)
    slots = scheduler.build_schedule(topics, TODAY, DEADLINE, 2)
    assert all(TODAY <= s.day < DEADLINE for s in slots)
    assert scheduler.check_schedule(slots, DEADLINE, 2) == []


# --- Infeasible (req 12) ---

def test_not_enough_time_raises_infeasible_with_shortfall():
    # H2 (12/21): daily hours are a recommendation; only 24h a day is a hard limit.
    deadline = date(2026, 12, 4)       # study 12/1-12/2 = 48h at the 24h cap, review 12/3
    with pytest.raises(scheduler.Infeasible) as exc:
        scheduler.build_schedule([topic("가", 25), topic("나", 25)], TODAY, deadline, 2)
    assert isinstance(exc.value, Exception)
    assert exc.value.shortfall == pytest.approx(2)


def test_exact_fit_is_not_infeasible():
    deadline = date(2026, 12, 4)
    slots = scheduler.build_schedule([topic("가", 2), topic("나", 2)], TODAY, deadline, 2)
    assert scheduler.check_schedule(slots, deadline, 2) == []


# --- check_schedule (req 7-9) ---

def test_check_schedule_accepts_a_valid_schedule():
    slots = [slot(TODAY, 2), slot(TODAY + timedelta(days=1), 1.5, topic_index=1),
             slot(DEADLINE - timedelta(days=1), 2, kind="review")]
    assert scheduler.check_schedule(slots, DEADLINE, 2) == []


REVIEW_DAY = DEADLINE - timedelta(days=1)


@pytest.mark.parametrize("specs", [
    # study slot on the deadline itself
    [(DEADLINE, 1, "study", 0), (REVIEW_DAY, 1, "review", None)],
    # study slot after the deadline
    [(DEADLINE + timedelta(days=2), 1, "study", 0), (REVIEW_DAY, 1, "review", None)],
    # two slots on one day add up to more than 24 hours (H2: the daily hours are
    # only a recommendation, 24h is the hard limit)
    [(TODAY, 20, "study", 0), (TODAY, 4.5, "study", 1), (REVIEW_DAY, 1, "review", None)],
    # no review day
    [(TODAY, 1, "study", 0), (TODAY + timedelta(days=1), 1, "study", 1)],
    # review only on the deadline, not before it
    [(TODAY, 1, "study", 0), (DEADLINE, 1, "review", None)],
], ids=["on-deadline", "after-deadline", "over-24h", "no-review", "review-on-deadline"])
def test_check_schedule_reports_violations(specs):
    slots = [slot(day, hours, kind, i) for day, hours, kind, i in specs]
    problems = scheduler.check_schedule(slots, DEADLINE, 2)
    assert problems and all(isinstance(p, str) and p for p in problems)
