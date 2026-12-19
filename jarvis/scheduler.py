"""Input checks and schedule building. All date and hour arithmetic is here.

Layout: study days run from today to two days before the deadline; the day
before the deadline is the review day. Topics are packed into study days in
order, earliest first, so free days are left near the end for re-planning.
"""
from collections import defaultdict
from dataclasses import dataclass
from datetime import date, timedelta

from jarvis.scope import Topic

EPS = 1e-9
REVIEW_TITLE = "전체 복습"


@dataclass
class Slot:
    day: date
    title: str
    hours: float
    kind: str                # "study" | "review"
    topic_index: int | None  # None for the review slot


class Infeasible(Exception):
    """Not enough study time. `shortfall` is the missing number of hours."""

    def __init__(self, shortfall: float, message: str = ""):
        self.shortfall = shortfall
        super().__init__(message or
                         f"공부 가능 시간이 {shortfall:g}시간 부족합니다. "
                         "범위를 줄이거나 마감일을 늦추세요.")


def validate_inputs(deadline: date | None, daily_hours: float, today: date) -> None:
    """Raise ValueError with a Korean message if the inputs cannot be used."""
    if deadline is None:
        raise ValueError("마감일을 입력하세요.")
    if deadline < today:
        raise ValueError("마감일이 오늘보다 이전입니다.")
    if daily_hours is None or daily_hours <= 0:
        raise ValueError("하루 공부 시간은 0보다 커야 합니다.")
    if daily_hours > 24:
        raise ValueError("하루 공부 시간은 24시간을 넘을 수 없습니다.")


def study_days(today: date, deadline: date) -> list[date]:
    """today .. deadline-2 (inclusive). Empty if the deadline is too close."""
    n = (deadline - today).days - 1
    return [today + timedelta(days=i) for i in range(max(0, n))]


def build_schedule(topics: list[Topic], today: date, deadline: date,
                   daily_hours: float) -> list[Slot]:
    """Place every topic's hours on study days, then add the review day.

    Raises Infeasible if the topics need more hours than the study days hold,
    and ValueError if a topic has no hours yet (it still needs checking).
    """
    validate_inputs(deadline, daily_hours, today)
    if any(t.hours is None or t.hours <= 0 for t in topics):
        raise ValueError("공부 시간이 정해지지 않은 주제가 있습니다 (확인 필요).")
    days = study_days(today, deadline)
    total = sum(t.hours for t in topics)
    capacity = len(days) * daily_hours
    if total > capacity + EPS:
        raise Infeasible(round(total - capacity, 2))
    review_day = deadline - timedelta(days=1)
    if review_day < today:
        raise Infeasible(round(total, 2),
                         "마감일이 오늘이라 복습일을 둘 수 없습니다. 마감일을 늦추세요.")

    slots: list[Slot] = []
    day_i, room = 0, daily_hours
    for i, t in enumerate(topics):
        parts: list[tuple[int, float]] = []
        left = t.hours
        while left > EPS:
            if room <= EPS:
                if day_i + 1 >= len(days):   # only float dust can be left here
                    break
                day_i, room = day_i + 1, daily_hours
            take = min(left, room)
            parts.append((day_i, round(take, 4)))
            left -= take
            room -= take
        n = len(parts)
        for k, (d, h) in enumerate(parts, 1):
            title = t.title if n == 1 else f"{t.title} ({k}/{n})"
            slots.append(Slot(days[d], title, h, "study", i))
    slots.append(Slot(review_day, REVIEW_TITLE, daily_hours, "review", None))
    return slots


def check_schedule(slots: list[Slot], deadline: date, daily_hours: float) -> list[str]:
    """Describe every broken rule (REQUIREMENTS 7-9). Empty list if none."""
    problems = []
    per_day: dict[date, float] = defaultdict(float)
    for s in slots:
        per_day[s.day] += s.hours
        if s.hours <= 0:
            problems.append(f"'{s.title}'의 시간이 0 이하입니다.")
        if s.day >= deadline:
            problems.append(f"'{s.title}'이(가) 마감일 당일 또는 이후({s.day})에 있습니다.")
    for d, h in sorted(per_day.items()):
        if h > daily_hours + EPS:
            problems.append(f"{d}의 공부 시간 {h:g}시간이 하루 가능 시간 {daily_hours:g}시간을 넘습니다.")
    if not any(s.kind == "review" and s.day < deadline for s in slots):
        problems.append("마감일 전에 복습일이 없습니다.")
    return problems
