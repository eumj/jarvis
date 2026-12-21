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
MAX_DAY_HOURS = 24        # the one hard limit per day; daily_hours is only a recommendation
HOURS_STEP = 0.25         # how far an over-the-recommendation level goes up at a time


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


def used_hours(tasks, today: date) -> dict[date, float]:
    """Hours already taken per day by unfinished tasks due today or later (M3)."""
    used: dict[date, float] = defaultdict(float)
    for t in tasks:
        if not t.done and t.due >= today.isoformat():
            used[date.fromisoformat(t.due)] += float(t.hours or 0)
    return dict(used)


def _room(days, height, used) -> float:
    return sum(max(0.0, height - used.get(d, 0.0)) for d in days)


def level(topic_hours: float, days: list[date], daily_hours: float,
          used: dict[date, float] | None = None) -> float:
    """How high the study days must be filled for topic_hours to fit (H2).

    The recommendation itself if the hours fit under it; otherwise the lowest
    daily_hours + k * HOURS_STEP (k >= 1) that holds them. No study day, or more
    than MAX_DAY_HOURS a day needed: Infeasible (shortfall counted against 24h).
    """
    used = used or {}
    if not days:
        raise Infeasible(round(topic_hours, 2),
                         "마감일이 너무 가까워 공부할 날이 없습니다. 마감일을 늦추세요.")
    if _room(days, daily_hours, used) >= topic_hours - EPS:
        return daily_hours
    cap = _room(days, MAX_DAY_HOURS, used)
    if cap < topic_hours - EPS:
        raise Infeasible(round(topic_hours - cap, 2),
                         f"하루 {MAX_DAY_HOURS}시간을 모두 써도 공부 시간이 "
                         f"{round(topic_hours - cap, 2):g}시간 부족합니다. "
                         "주제를 줄이거나 마감일을 늦추세요.")
    k = 1
    while _room(days, daily_hours + k * HOURS_STEP, used) < topic_hours - EPS:
        k += 1
    return min(daily_hours + k * HOURS_STEP, float(MAX_DAY_HOURS))


def over_days(load: dict, daily_hours: float) -> dict:
    """{day: hours over the recommendation} for the days over it, keys as given."""
    return {k: h - daily_hours for k, h in load.items() if h > daily_hours + EPS}


def build_schedule(topics: list[Topic], today: date, deadline: date,
                   daily_hours: float, used: dict[date, float] | None = None) -> list[Slot]:
    """Place every topic's hours on study days, then add the review day.

    daily_hours is a recommendation (H2): if the topics fit under it they are
    packed as before, earliest day first; otherwise every study day is raised to
    the same level() and packed the same way. `used` holds the hours other plans
    already take per day (M3). The review slot gets what is left of the
    recommendation on the day before the deadline, at least min(1, daily) (H3).

    Raises Infeasible with no study day or past 24h a day, and ValueError if a
    topic has no hours yet (it still needs checking).
    """
    validate_inputs(deadline, daily_hours, today)
    if any(t.hours is None or t.hours <= 0 for t in topics):
        raise ValueError("공부 시간이 정해지지 않은 주제가 있습니다 (확인 필요).")
    used = used or {}
    days = study_days(today, deadline)
    total = sum(t.hours for t in topics)
    height = level(total, days, daily_hours, used)
    rooms = [max(0.0, height - used.get(d, 0.0)) for d in days]
    review_day = deadline - timedelta(days=1)
    if review_day < today:
        raise Infeasible(round(total, 2),
                         "마감일이 오늘이라 복습일을 둘 수 없습니다. 마감일을 늦추세요.")
    left_on_review = daily_hours - used.get(review_day, 0.0)
    review_hours = round(left_on_review if left_on_review >= 1 - EPS else min(1.0, daily_hours), 4)
    if used.get(review_day, 0.0) + review_hours > MAX_DAY_HOURS + EPS:
        raise Infeasible(round(review_hours, 2),
                         f"복습일({review_day})에 이미 하루 {MAX_DAY_HOURS}시간 가까이 잡혀 있어 "
                         "복습 시간을 넣을 수 없습니다. 마감일을 바꾸세요.")

    slots: list[Slot] = []
    day_i, room = 0, rooms[0] if rooms else 0.0
    for i, t in enumerate(topics):
        parts: list[tuple[int, float]] = []
        left = t.hours
        while left > EPS:
            if room <= EPS:
                if day_i + 1 >= len(days):   # only float dust can be left here
                    break
                day_i, room = day_i + 1, rooms[day_i + 1]
                continue
            take = min(left, room)
            parts.append((day_i, round(take, 4)))
            left -= take
            room -= take
        n = len(parts)
        for k, (d, h) in enumerate(parts, 1):
            title = t.title if n == 1 else f"{t.title} ({k}/{n})"
            slots.append(Slot(days[d], title, h, "study", i))
    review = daily_hours if not used.get(review_day) and daily_hours >= 1 else review_hours
    slots.append(Slot(review_day, REVIEW_TITLE, review, "review", None))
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
        if h > MAX_DAY_HOURS + EPS:     # daily_hours is a recommendation (H2); 24h is not
            problems.append(f"{d}의 공부 시간 {h:g}시간이 하루 {MAX_DAY_HOURS}시간을 넘습니다.")
    if not any(s.kind == "review" and s.day < deadline for s in slots):
        problems.append("마감일 전에 복습일이 없습니다.")
    return problems
