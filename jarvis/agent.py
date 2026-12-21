"""Re-planning agent: observe progress, let the LLM pick one action, apply it in code.

The LLM only chooses an action kind, its target task ids and a reason. Code
decides the new dates and hours, refuses actions on finished tasks or on more
than MAX_CHANGES tasks, and rolls a change back if the schedule would break
REQUIREMENTS 7-9. Rewards (XP, points, items) are never touched here.
"""
import copy
import json
import re
from collections import defaultdict
from dataclasses import dataclass
from datetime import date, datetime, timedelta

from jarvis import models, scheduler
from jarvis.lesson import PASS_SCORE, REVIEW_PREFIX, lesson_key
from jarvis.models import State, Task
from jarvis.planner import PlannerError, openrouter_complete
from jarvis.scheduler import HOURS_STEP, MAX_DAY_HOURS

ACTIONS = ("carry_over", "split", "reprioritize", "ask", "no_action")
STUDY_ACTIONS = ("add_review",)          # study-materials extension (REQUIREMENTS L7)
ALL_ACTIONS = ACTIONS + STUDY_ACTIONS
CHANGING = ("carry_over", "split", "reprioritize", "add_review")
MAX_CHANGES = 3
EPS = 1e-9
MIN_PART = 0.25          # smallest piece split puts on a day (hours)
MIN_REVIEW = 0.5         # shortest supplementary review (hours)

ACTION_LABELS = {"carry_over": "이월", "split": "쪼개기", "reprioritize": "우선순위 변경",
                 "ask": "질문", "no_action": "무행동", "add_review": "보충 복습"}

PROMPT = """당신은 학생의 공부 일정을 관리하는 에이전트입니다. 아래 상황을 보고 행동 하나를 고르세요.

오늘: {today}
일정과 마감일 (마감일 당일에는 그 일정의 공부 항목을 둘 수 없고, 마감 전날은 그 일정의 복습일입니다):
{plans}
하루 권장 공부 시간: {daily}시간 (모든 일정이 함께 나눠 씁니다)

관찰:
{observation}

항목 목록 (id, 제목, 날짜, 시간, 난이도, 종류, 상태, 확인 문제 점수):
{tasks}

오늘부터 마감 전날까지 날짜별 배정 시간 / 권장 시간까지 남는 시간:
{days}

고를 수 있는 행동:
- carry_over: 밀린 항목을 남는 시간이 충분한 날로 통째로 옮긴다. 그 항목 시간 이상 비어 있는 날이 있을 때 쓴다.
- split: 하루에 통째로 들어가지 않는 항목을 여러 날의 남는 시간에 나눠 넣는다.
- reprioritize: targets에 쓴 순서대로 앞의 항목일수록 이른 날짜를 갖도록 대상 항목끼리 날짜를 바꾼다. 시간이 모자랄 때 중요한 항목을 앞으로 당기고 덜 중요한 항목을 뒤로 미룬다.
- ask: 남은 시간으로 모두 끝낼 수 없어 범위 축소나 마감 연장처럼 사용자의 결정이 필요할 때 질문한다. question에 질문을 쓴다.
- no_action: 밀린 항목이 없고 관찰의 weak도 비어 있어 계획대로 진행 중이면 아무것도 바꾸지 않는다. weak가 있으면 no_action이 아니라 add_review나 ask를 고른다.
- add_review: 관찰의 weak(확인 문제 점수가 60% 미만인 미완료 항목)에 보충 복습 항목(원래 시간의 절반, 최소 0.5시간)을 추가한다. 관찰의 review_fits는 프로그램이 계산한, 보충 복습이 들어갈 빈 날이 있는 항목 id 목록이다. targets에는 review_fits에 있는 id만 쓸 수 있다.
- weak가 있는데 review_fits가 비어 있으면 보충 복습을 넣을 시간이 없다는 뜻이다. add_review를 고르지 말고 ask로 범위 축소나 마감 연장 등을 사용자에게 묻는다.

규칙:
- 완료한 항목과 복습 항목은 targets에 넣지 마세요. 복습일은 마감 전날로 고정입니다.
- 항목은 자기 일정의 마감일 전에만 옮길 수 있습니다. 다른 일정의 남는 시간이 자기 마감일 뒤에만 있으면 쓸 수 없습니다.
- 관찰의 carry_fits와 review_fits는 프로그램이 날짜별 남는 시간으로 계산한 값이니 그대로 따르세요.
  carry_fits는 권장 시간 안에서 통째로 옮길 수 있는 밀린 항목, split_fits는 권장 시간 안에서 자기 마감일 전에 나눠 넣을 수 있는 밀린 항목입니다. 여기에 있으면 그대로 carry_over나 split을 고르세요.
  밀린 항목이 carry_fits에도 split_fits에도 없으면 관찰의 over_needed와 over_fits를 보세요. over_needed의 over는 그 항목을 자기 마감일 전의 가장 덜 찬 날로 통째로 옮길 때 하루 권장 시간을 몇 시간 넘게 되는지이고,
  over_fits는 그 값이 하루 권장 시간의 절반보다 작다고 프로그램이 계산한 항목 id입니다. over_fits에 있으면 carry_over나 split을 골라도 됩니다(프로그램이 권장 시간을 조금 넘겨 덜 찬 날에 넣습니다).
  밀린 항목이 carry_fits, split_fits, over_fits 어디에도 없으면 권장 시간을 절반 이상 넘겨야 하는 무리한 일정이니 반드시 ask로 범위 축소나 마감 연장을 물으세요. 자기 마감일 뒤의 여유 시간은 쓸 수 없습니다.
- 관찰의 needs_decision은 프로그램이 계산한, 학생이 정해야 하는 항목 목록입니다(why에 이유). needs_decision이 비어 있지 않으면 다른 행동 대신 ask를 고르고, question에서 그 항목들을 어떻게 할지(범위 축소, 마감 연장, 하루 시간 늘리기 등) 물으세요.
  add_review의 targets는 review_fits에 있는 id만 됩니다. 보충 복습은 권장 시간을 넘겨 넣지 않으니, weak가 있는데 review_fits가 비어 있으면 add_review가 아니라 반드시 ask를 고르세요.
- targets는 최대 {max_changes}개의 항목 id입니다. ask와 no_action은 빈 배열이어도 됩니다.
- 날짜와 시간은 정하지 마세요. 프로그램이 계산합니다.
- reason에는 관찰한 숫자를 근거로 이유를 한두 문장의 한국어로 쓰세요. reason과 question은 학생에게 그대로 보여 줍니다.
  관찰의 키 이름(overdue, capacity_left, weak, carry_fits, split_fits, review_fits, over_needed, over_fits, needs_decision 등)이나 행동 이름(carry_over, split 등) 같은 영어 변수 이름은 쓰지 마세요.
  "밀린 항목", "여유 시간", "확인 문제 점수가 낮은 항목", "이월", "쪼개기", "보충 복습"처럼 쉬운 말로 쓰고, 항목은 id 번호 대신 제목으로 부르세요.
- JSON 객체 하나만 출력하세요. 설명이나 코드블록은 쓰지 마세요.
형식: {{"action": "...", "targets": [id, ...], "reason": "...", "question": "ask일 때만"}}"""


# Internal names the LLM may still copy into a reason shown to the student.
PLAIN_WORDS = {
    "overdue_titles": "밀린 항목", "overdue_hours": "밀린 시간", "overdue": "밀린 항목",
    "remaining_days": "남은 일수", "remaining_hours": "남은 시간",
    "completion_rate": "완료율", "capacity_left": "여유 시간", "shortfall": "부족한 시간",
    "carry_fits": "통째로 옮길 수 있는 항목", "review_fits": "보충 복습을 넣을 수 있는 항목",
    "split_fits": "나눠 넣을 수 있는 항목", "open_hours": "남은 공부 시간",
    "over_needed": "권장 시간을 넘는 시간", "over_days": "권장 시간을 넘는 날",
    "over_fits": "권장 시간을 조금 넘겨 옮길 수 있는 항목", "needs_decision": "정해야 할 항목",
    "weak": "확인 문제 점수가 낮은 항목", "quiz_score": "확인 문제 점수",
    "targets": "대상", **ACTION_LABELS,
}
_NAME = "|".join(sorted(map(re.escape, PLAIN_WORDS), key=len, reverse=True))
_PAREN_NAME = re.compile(rf"\s*\(\s*(?:{_NAME})\s*\)")
_BARE_NAME = re.compile(rf"(?<![A-Za-z_])({_NAME})(?![A-Za-z_])(으로|을|를|이|가|은|는|과|와|로)?")
_PARTICLES = {"을": ("을", "를"), "를": ("을", "를"), "이": ("이", "가"), "가": ("이", "가"),
              "은": ("은", "는"), "는": ("은", "는"), "과": ("과", "와"), "와": ("과", "와"),
              "으로": ("으로", "로"), "로": ("으로", "로")}


def _with_particle(word: str, particle: str | None) -> str:
    if not particle:
        return word
    code = ord(word[-1]) - 0xAC00
    final = code % 28 if 0 <= code < 11172 else 0      # 0: no final consonant
    after_consonant, after_vowel = _PARTICLES[particle]
    if particle in ("으로", "로"):
        return word + ("로" if final in (0, 8) else "으로")   # 8: ㄹ
    return word + (after_consonant if final else after_vowel)


def plain_reason(text: str) -> str:
    """Replace internal field and action names with plain Korean words.
    "여유 시간(capacity_left)" drops the parenthesis; a bare name is translated
    and a particle right after it is fixed ("split을" -> "쪼개기를")."""
    text = _PAREN_NAME.sub("", text or "")
    return _BARE_NAME.sub(lambda m: _with_particle(PLAIN_WORDS[m.group(1)], m.group(2)), text)


@dataclass
class Action:
    kind: str
    targets: list[int]       # Task ids
    reason: str
    question: str = ""       # only for "ask"


# --- helpers -----------------------------------------------------------------

def plan_tasks(state: State) -> list[Task]:
    """Tasks of every plan in progress (M6). A plan with no goal recorded (an
    older file) takes all tasks; with no plan at all, all tasks."""
    gids = {p["goal_id"] for p in models.plans(state)}
    if not gids or None in gids:
        return list(state.tasks)
    return [t for t in state.tasks if t.goal_id in gids]


def _study(state: State) -> tuple[date, float]:
    """(latest plan deadline, shared daily hours)."""
    ps = models.plans(state)
    if not ps:
        raise ValueError("공부 일정이 없습니다. 먼저 범위를 입력해 일정을 만드세요.")
    return (max(date.fromisoformat(p["deadline"]) for p in ps),
            float(state.study["daily_hours"]))


def _deadline_of(state: State, task: Task) -> date:
    """The deadline of the task's own plan (the latest one if it has none)."""
    p = models.plan_of(state, task)
    return date.fromisoformat(p["deadline"]) if p else _study(state)[0]


def _plan_summaries(state: State, today: date) -> list[dict]:
    tasks = plan_tasks(state)
    out = []
    for p in models.plans(state):
        mine = [t for t in tasks if models.plan_of(state, t) == p]
        deadline = date.fromisoformat(p["deadline"])
        out.append({
            "goal_id": p["goal_id"], "title": p["title"], "deadline": p["deadline"],
            "remaining_days": (deadline - today).days,
            "open_hours": round(sum(_hours(t) for t in mine if not t.done), 2),
            "completion_rate": round(sum(t.done for t in mine) / len(mine), 4) if mine else 0.0,
        })
    return out


def _hours(t: Task) -> float:
    return float(t.hours or 0)


def _load_by_day(tasks: list[Task], skip: set[int] = frozenset()) -> dict[str, float]:
    load: dict[str, float] = defaultdict(float)
    for t in tasks:
        if t.id not in skip:
            load[t.due] += _hours(t)
    return load


def _snapshot(t: Task) -> dict:
    return {"title": t.title, "due": t.due, "hours": t.hours}


def _days(start: date, end: date) -> list[date]:
    """start .. end inclusive."""
    return [start + timedelta(days=i) for i in range((end - start).days + 1)]


# --- observe -----------------------------------------------------------------

def observe(state: State, today: date) -> dict:
    """Progress summary the agent decides on. Changes nothing."""
    deadline, daily = _study(state)
    tasks = plan_tasks(state)
    open_tasks = [t for t in tasks if not t.done]
    overdue = [t.id for t in sorted(open_tasks, key=lambda t: (t.due, t.id))
               if date.fromisoformat(t.due) < today]
    remaining_hours = sum(_hours(t) for t in open_tasks)
    available = max(0, (deadline - today).days) * daily     # today .. deadline-1
    obs = {
        "today": today.isoformat(),
        "overdue": overdue,
        "overdue_titles": [t.title for t in sorted(open_tasks, key=lambda t: (t.due, t.id))
                           if t.id in overdue],          # titles as they were when observed
        "overdue_hours": round(sum(_hours(t) for t in open_tasks if t.id in overdue), 2),
        "remaining_days": (deadline - today).days,
        "remaining_hours": round(remaining_hours, 2),
        "completion_rate": round(sum(t.done for t in tasks) / len(tasks), 4) if tasks else 0.0,
        "capacity_left": round(max(0.0, available - remaining_hours), 2),
        "shortfall": round(max(0.0, remaining_hours - available), 2),
        "weak": [{"id": t.id, "title": t.title, "score": t.quiz_score}
                 for t in sorted(open_tasks, key=lambda t: (t.due, t.id)) if _is_weak(t)],
        # overdue ids that fit whole on some study day before their own plan's
        # deadline: carry_over can move them (code-computed, all plans' hours counted)
        "carry_fits": [t.id for t in sorted(open_tasks, key=lambda t: (t.due, t.id))
                       if t.id in overdue
                       and _carry_day(tasks, t, today, _deadline_of(state, t), daily)],
        # overdue ids that split can spread over free hours before their own plan's
        # deadline (several plans can make this differ from what the totals suggest)
        "split_fits": [t.id for t in sorted(open_tasks, key=lambda t: (t.due, t.id))
                       if t.id in overdue and t.kind != "review"
                       and _split_pieces(tasks, t, today, _deadline_of(state, t), daily)],
        # weak ids whose supplementary review fits on some study day (computed by code)
        "review_fits": [t.id for t in sorted(open_tasks, key=lambda t: (t.due, t.id))
                        if _is_weak(t)
                        and _review_day(tasks, t, today, _deadline_of(state, t), daily)],
        "plans": _plan_summaries(state, today),
        # days from today over the recommendation, and how far each overdue task that
        # does not fit whole would push its least-loaded own study day over it (H7)
        "over_days": over_day_rows(state, today),
        "over_needed": _over_needed(state, tasks, open_tasks, overdue, today, daily),
    }
    # ids from over_needed that go over by less than half the recommendation: code
    # does the comparison so the LLM only has to follow the list (as with carry_fits)
    obs["over_fits"] = [r["id"] for r in obs["over_needed"] if r["over"] < daily / 2 - EPS]
    # what only the student can settle: overdue tasks that fit nowhere without going
    # over by half the recommendation or more, and weak tasks with no room for a review
    movable = set(obs["carry_fits"]) | set(obs["split_fits"]) | set(obs["over_fits"])
    titles = {t.id: t.title for t in open_tasks}
    obs["needs_decision"] = (
        [{"id": i, "title": titles[i], "why": "권장 시간을 절반 이상 넘겨야 옮길 수 있음"}
         for i in overdue if i not in movable]
        + [{"id": w["id"], "title": w["title"], "why": "보충 복습을 넣을 시간이 없음"}
           for w in obs["weak"] if w["id"] not in obs["review_fits"]])
    return obs


def _carry_day(tasks: list[Task], task: Task, today: date, deadline: date,
               daily: float) -> date | None:
    """Earliest study day where the whole task fits (the same rule _carry_over uses)."""
    due = date.fromisoformat(task.due)
    start = today if due < today else due + timedelta(days=1)
    load = _load_by_day(tasks, skip={task.id})
    for d in _study_days(start, deadline):
        if load.get(d.isoformat(), 0.0) + _hours(task) <= daily + EPS:
            return d
    return None


def _review_day(tasks: list[Task], task: Task, today: date, deadline: date,
                daily: float) -> date | None:
    """Earliest study day (today .. deadline-2) with room for task's supplementary review."""
    hours = _review_hours(_hours(task))
    load = _load_by_day(tasks)
    for d in _study_days(today, deadline):
        if load.get(d.isoformat(), 0.0) + hours <= daily + EPS:
            return d
    return None


def _first_height(place, daily: float):
    """Run place(height) at the recommendation, then 0.25h higher each time up to
    24h, and return the first result that is not None (H6: lowest height wins)."""
    heights, k = [], 0
    while daily + k * HOURS_STEP < MAX_DAY_HOURS - EPS:
        heights.append(daily + k * HOURS_STEP)
        k += 1
    for height in heights + [float(MAX_DAY_HOURS)]:
        got = place(height)
        if got is not None:
            return got
    return None


def over_day_rows(state: State, today: date) -> list[dict]:
    """Days from today whose unfinished tasks (all plans) pass the recommendation."""
    if not models.plans(state):
        return []
    daily = float(state.study["daily_hours"])
    load: dict[str, float] = defaultdict(float)
    for t in plan_tasks(state):
        if not t.done and t.due >= today.isoformat():
            load[t.due] += _hours(t)
    over = scheduler.over_days(dict(sorted(load.items())), daily)
    return [{"date": d, "hours": round(load[d], 4), "over": round(h, 4)} for d, h in over.items()]


def _over_needed(state, tasks, open_tasks, overdue, today, daily) -> list[dict]:
    """Overdue tasks that fit whole on no study day within the recommendation, with
    how far the least-loaded study day before their own deadline would go over."""
    rows = []
    for t in sorted(open_tasks, key=lambda t: (t.due, t.id)):
        if t.id not in overdue:
            continue
        deadline = _deadline_of(state, t)
        if _carry_day(tasks, t, today, deadline, daily):
            continue
        days = _study_days(today, deadline)
        if not days:
            continue
        load = _load_by_day(tasks, skip={t.id})
        least = min(load.get(d.isoformat(), 0.0) for d in days) + _hours(t)
        rows.append({"id": t.id, "title": t.title, "over": round(least - daily, 4)})
    return rows


def _is_weak(t: Task) -> bool:
    """Open study task whose latest quiz score is below the pass line (L7)."""
    return (not t.done and t.kind != "review" and t.quiz_score is not None
            and t.quiz_score < PASS_SCORE - EPS)


# --- parse / decide ----------------------------------------------------------

def _check_targets(kind: str, targets, state: State) -> list[int]:
    if not isinstance(targets, list) or not all(
            isinstance(i, int) and not isinstance(i, bool) for i in targets):
        raise PlannerError("targets는 항목 id(정수)의 배열이어야 합니다.")
    if len(targets) > MAX_CHANGES:
        raise PlannerError(f"한 번에 바꿀 수 있는 항목은 {MAX_CHANGES}개까지입니다.")
    if len(set(targets)) != len(targets):
        raise PlannerError("targets에 같은 id가 두 번 있습니다.")
    by_id = {t.id: t for t in plan_tasks(state)}
    for i in targets:
        if i not in by_id:
            raise PlannerError(f"{i}번 항목이 없습니다.")
        if by_id[i].done:
            raise PlannerError(f"{i}번 항목은 이미 완료해서 바꿀 수 없습니다.")
        if by_id[i].kind == "review" and kind in ("carry_over", "split", "reprioritize"):
            raise PlannerError(f"{i}번은 복습 항목이라 옮기거나 나눌 수 없습니다 (복습일은 마감 전날 고정).")
    if kind in ("carry_over", "split", "add_review") and not targets:
        raise PlannerError(f"{kind}에는 대상 항목이 필요합니다.")
    if kind == "reprioritize" and len(targets) < 2:
        raise PlannerError("reprioritize에는 대상 항목이 2개 이상 필요합니다.")
    if kind == "add_review":
        open_titles = {t.title for t in plan_tasks(state) if not t.done}
        for i in targets:
            t = by_id[i]
            if t.kind == "review":
                raise PlannerError(f"{i}번은 복습 항목이라 보충 복습 대상이 아닙니다.")
            if not _is_weak(t):
                raise PlannerError(f"{i}번은 확인 문제 점수가 60% 미만이 아니라 보충 복습 대상이 아닙니다.")
            if REVIEW_PREFIX + lesson_key(t.title) in open_titles:
                raise PlannerError(f"{i}번 주제는 이미 보충 복습이 잡혀 있습니다.")
    return list(targets)


def parse_action(raw: str, state: State) -> Action:
    """Validate the LLM's action reply. Raises PlannerError on any problem."""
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
    kind = data.get("action")
    if kind not in ALL_ACTIONS:
        raise PlannerError(f"허용되지 않은 행동입니다: {kind!r}")
    reason = data.get("reason")
    if not isinstance(reason, str) or not reason.strip():
        raise PlannerError("이유(reason)가 없습니다.")
    targets = _check_targets(kind, data.get("targets", []), state)
    question = data.get("question") or ""
    if not isinstance(question, str):
        raise PlannerError("question은 문자열이어야 합니다.")
    if kind == "ask" and not question.strip():
        raise PlannerError("ask에는 질문(question)이 필요합니다.")
    return Action(kind, targets, plain_reason(reason.strip()),
                  plain_reason(question.strip()) if kind == "ask" else "")


def build_prompt(obs: dict, state: State) -> str:
    deadline, daily = _study(state)
    today = date.fromisoformat(obs["today"]) if obs.get("today") else date.today()
    tasks = sorted(plan_tasks(state), key=lambda t: (t.due, t.id))
    overdue = set(obs.get("overdue", []))
    ps = models.plans(state)
    many = len(ps) > 1
    lines = []
    for t in tasks:
        status = "완료" if t.done else ("밀림" if t.id in overdue else "예정")
        kind = "복습" if t.kind == "review" else "공부"
        score = "-" if t.quiz_score is None else f"{round(t.quiz_score * 100)}%"
        p = models.plan_of(state, t) if many else None
        title = f"[{p['title']}] {t.title}" if p else t.title
        last = ""
        if status == "밀림":         # where it may go: its own plan's study days only
            last_day = _deadline_of(state, t) - timedelta(days=2)
            last = (f", 옮길 수 있는 마지막 날 {last_day}" if last_day >= today
                    else ", 마감 전에 옮길 수 있는 날 없음")
        lines.append(f"- {t.id}, {title}, {t.due}, {_hours(t):g}시간, "
                     f"난이도 {t.difficulty}, {kind}, {status}, {score}{last}")
    summary = {p["goal_id"]: p for p in obs.get("plans") or []}
    plan_lines = []
    for p in ps:
        line = (f"- {p['title'] + ': ' if many else ''}마감 {p['deadline']} (복습일 "
                f"{date.fromisoformat(p['deadline']) - timedelta(days=1)})")
        s = summary.get(p["goal_id"])
        if s and many:
            line += (f", 남은 {s['remaining_days']}일, 남은 공부 {s['open_hours']:g}시간, "
                     f"완료율 {round(s['completion_rate'] * 100)}%")
        plan_lines.append(line)
    # the per-plan summary is written out above; the JSON keeps the totals
    shown = {k: v for k, v in obs.items() if k != "plans"}
    review_days = {date.fromisoformat(p["deadline"]) - timedelta(days=1): p["title"] for p in ps}
    load = _load_by_day(tasks)
    day_lines = []
    for d in _days(today, deadline - timedelta(days=1)):
        used = load.get(d.isoformat(), 0.0)
        mark = ""
        if d in review_days:
            mark = f" ({review_days[d]} 복습일)" if many else " (복습일)"
        left = f"남는 시간 {daily - used:g}시간" if used <= daily + EPS else f"권장보다 {used - daily:g}시간 많음"
        day_lines.append(f"- {d}{mark}: {used:g}시간 / {left}")
    return PROMPT.format(
        today=today, plans="\n".join(plan_lines), daily=f"{daily:g}",
        observation=json.dumps(shown, ensure_ascii=False),
        tasks="\n".join(lines) or "(없음)", days="\n".join(day_lines) or "(없음)",
        max_changes=MAX_CHANGES)


def decide(obs: dict, state: State, complete=None, retries: int = 1) -> Action:
    """Ask the LLM for one action. Retries once on an invalid reply; on failure
    (or if the call itself fails) returns no_action with the reason why."""
    complete = complete or openrouter_complete
    prompt = build_prompt(obs, state)
    last_error = None
    for attempt in range(retries + 1):
        p = prompt if attempt == 0 else (
            f"{prompt}\n\n직전 응답은 거부되었습니다: {last_error}\n규칙을 지켜 다시 답하세요.")
        try:
            reply = complete(p)
        except PlannerError as e:
            return Action("no_action", [], f"LLM 호출 실패로 계획을 바꾸지 않았습니다: {e}")
        try:
            return parse_action(reply, state)
        except PlannerError as e:
            last_error = e
    return Action("no_action", [],
                  f"LLM 응답이 재시도 후에도 형식을 지키지 않아 계획을 바꾸지 않았습니다: {last_error}")


# --- apply -------------------------------------------------------------------

def _violations(state: State, today: date) -> list[str]:
    """REQUIREMENTS 7-9 for every plan (M6): each task before its own plan's
    deadline, a review day before each deadline, and the daily limit over the
    tasks of all plans together."""
    _, daily = _study(state)
    tasks = plan_tasks(state)
    ps = models.plans(state)
    many = len(ps) > 1
    problems = []
    for t in tasks:
        deadline = _deadline_of(state, t)
        if not t.done and date.fromisoformat(t.due) >= deadline:
            where = f"자기 일정의 마감일({deadline})" if many else "마감일"
            problems.append(f"'{t.title}'이(가) {where} 당일 또는 이후({t.due})에 있습니다.")
        if t.hours is not None and t.hours <= 0:
            problems.append(f"'{t.title}'의 시간이 0 이하입니다.")
    for d, h in sorted(_load_by_day(tasks).items()):
        if h > MAX_DAY_HOURS + EPS:       # the recommendation may be passed (H6), 24h not
            problems.append(f"{d}의 배정 시간 {h:g}시간이 하루 {MAX_DAY_HOURS}시간을 넘습니다.")
    for p in ps:
        deadline = date.fromisoformat(p["deadline"])
        mine = [t for t in tasks if models.plan_of(state, t) == p]
        if not any(t.kind == "review" and date.fromisoformat(t.due) < deadline for t in mine):
            problems.append(f"'{p['title']}' 마감일 전에 복습일이 없습니다." if many
                            else "마감일 전에 복습일이 없습니다.")
    return problems


def _study_days(today: date, deadline: date) -> list[date]:
    """Days a study item may move to: today .. deadline-2 (the day before is review)."""
    last = deadline - timedelta(days=2)
    return _days(today, last) if last >= today else []


PART_RE = re.compile(r"^(.*) \((\d+)/(\d+)\)$")   # "주제 (2/3)": a piece of a split topic


def _renumber_parts(state: State, task: Task) -> list[tuple[Task, dict]]:
    """Keep the unfinished "(k/n)" pieces of one topic numbered in date order.

    After a piece moves past a later piece, the numbers the unfinished pieces
    hold are handed out again by date, so (1/n) is always the earliest. Done
    pieces keep their titles. Returns (task, snapshot before rename) pairs.
    """
    m = PART_RE.match(task.title)
    if not m:
        return []
    base, n = m.group(1), m.group(3)
    pieces = []
    for t in plan_tasks(state):
        mt = PART_RE.match(t.title)
        if (mt and mt.group(1) == base and mt.group(3) == n
                and t.goal_id == task.goal_id and not t.done):
            pieces.append((t, int(mt.group(2))))
    numbers = sorted(k for _, k in pieces)
    by_date = sorted(pieces, key=lambda p: (p[0].due, p[1]))
    renamed = []
    for (t, _), k in zip(by_date, numbers):
        title = f"{base} ({k}/{n})"
        if t.title != title:
            renamed.append((t, _snapshot(t)))
            t.title = title
    return renamed


def _changes_since(state: State, before: dict[int, dict], first: list[int]) -> list[dict]:
    """One {"id","before","after"} record per plan task that differs from `before`.
    Tasks listed in `first` (the action's targets) come first, in that order."""
    changed = [t for t in plan_tasks(state) if before.get(t.id) != _snapshot(t)]
    rank = {i: k for k, i in enumerate(first)}
    changed.sort(key=lambda t: (rank.get(t.id, len(rank)), t.due, t.id))
    return [{"id": t.id, "before": before.get(t.id), "after": _snapshot(t)} for t in changed]


def _carry_over(state, task, today, deadline, daily) -> list[dict]:
    d = _first_height(lambda h: _carry_day(plan_tasks(state), task, today, deadline, h), daily)
    if d is None:
        raise _NoRoom(f"'{task.title}'({_hours(task):g}시간)을 옮길 만큼 비어 있는 날이 없습니다.")
    before = {t.id: _snapshot(t) for t in plan_tasks(state)}
    task.due = d.isoformat()
    _renumber_parts(state, task)
    return _changes_since(state, before, [task.id])


def _split_pieces(tasks, task, today, deadline, daily) -> list[tuple[date, float]] | None:
    """Where split would put the task's pieces (each at most half of it, on study
    days before its own deadline), or None if it does not fit in 2+ pieces."""
    total = _hours(task)
    cap = total / 2                     # every piece is at most half: at least 2 pieces
    load = _load_by_day(tasks, skip={task.id})
    pieces: list[tuple[date, float]] = []
    left = total
    for d in _study_days(today, deadline):
        if left <= EPS:
            break
        room = daily - load.get(d.isoformat(), 0.0)
        take = min(left, room, cap)
        if take < MIN_PART - EPS and take < left - EPS:
            continue
        if take > EPS:
            pieces.append((d, round(take, 4)))
            left -= take
    return None if left > EPS or len(pieces) < 2 else pieces


def _split(state, task, today, deadline, daily) -> list[dict]:
    total = _hours(task)
    pieces = _first_height(
        lambda h: _split_pieces(plan_tasks(state), task, today, deadline, h), daily)
    if pieces is None:
        raise _NoRoom(f"'{task.title}'({total:g}시간)을 나눠 넣을 빈 시간이 부족합니다.")
    n = len(pieces)
    base_title, changes = task.title, []
    before = _snapshot(task)
    task.due, task.hours = pieces[0][0].isoformat(), pieces[0][1]
    task.title = f"{base_title} (1/{n})"
    changes.append({"id": task.id, "before": before, "after": _snapshot(task)})
    for k, (d, h) in enumerate(pieces[1:], 2):
        new = models.add_task(state, f"{base_title} ({k}/{n})", d, task.difficulty,
                              goal_id=task.goal_id, kind=task.kind)
        new.hours, new.evidence = h, task.evidence
        changes.append({"id": new.id, "before": None, "after": _snapshot(new)})
    return changes


def _reprioritize(state, tasks, today) -> list[dict]:
    """Earlier-listed targets get the earlier dates among the targets' own dates.
    Past dates count as the latest (they mean "not scheduled in time").
    Pieces of a split topic are renumbered afterwards so they stay in date order."""
    dates = sorted((t.due for t in tasks),
                   key=lambda d: (date.fromisoformat(d) < today, d))
    before = {t.id: _snapshot(t) for t in plan_tasks(state)}
    for t, d in zip(tasks, dates):
        t.due = d
    for t in tasks:
        _renumber_parts(state, t)
    changes = _changes_since(state, before, [t.id for t in tasks])
    if not any(before[t.id]["due"] != t.due for t in tasks):
        raise _NoRoom("대상 항목이 이미 그 순서라 바꿀 것이 없습니다.")
    return changes


def _review_hours(h: float) -> float:
    """Half of the original, rounded to 0.25h, at least MIN_REVIEW, at most the original."""
    return min(h, max(MIN_REVIEW, round(h / 2 * 4) / 4))


def _add_review(state, task, today, deadline, daily) -> list[dict]:
    hours = _review_hours(_hours(task))
    d = _first_height(lambda h: _review_day(plan_tasks(state), task, today, deadline, h), daily)
    if d is None:
        raise _NoRoom(f"'{task.title}'의 보충 복습({hours:g}시간)을 넣을 빈 날이 없습니다.")
    new = models.add_task(state, REVIEW_PREFIX + lesson_key(task.title), d,
                          task.difficulty, goal_id=task.goal_id, kind="normal")
    new.hours, new.evidence = hours, task.evidence
    return [{"id": new.id, "before": None, "after": _snapshot(new)}]


class _NoRoom(Exception):
    pass


def _apply(state: State, action: Action, today: date) -> tuple[list[dict], list[str]]:
    """Apply in place. Returns (changes, problems); on problems the state is restored."""
    if action.kind not in ALL_ACTIONS:
        raise PlannerError(f"허용되지 않은 행동입니다: {action.kind!r}")
    if action.kind in ("ask", "no_action"):
        return [], []
    targets = _check_targets(action.kind, action.targets, state)
    _, daily = _study(state)
    by_id = {t.id: t for t in plan_tasks(state)}
    saved_tasks, saved_next = copy.deepcopy(state.tasks), state.next_id
    try:
        changes: list[dict] = []
        if action.kind == "reprioritize":
            changes = _reprioritize(state, [by_id[i] for i in targets], today)
        else:
            step = {"carry_over": _carry_over, "split": _split,
                    "add_review": _add_review}[action.kind]
            for i in targets:      # each task moves only before its own plan's deadline
                changes += step(state, by_id[i], today, _deadline_of(state, by_id[i]), daily)
        problems = _violations(state, today)
    except _NoRoom as e:
        changes, problems = [], [str(e)]
    if problems:
        state.tasks, state.next_id = saved_tasks, saved_next
        return [], problems
    return changes, []


def apply_action(state: State, action: Action, today: date) -> list[dict]:
    """Apply an action; returns [{"id", "before", "after"}, ...].

    ask/no_action change nothing. A done target, an unknown id or more than
    MAX_CHANGES targets raise PlannerError before anything changes. If the
    result would break the schedule rules, the state is restored and [] returned.
    """
    changes, _ = _apply(state, action, today)
    return changes


# --- run ---------------------------------------------------------------------

def run_agent(state: State, today: date, complete=None) -> dict:
    """Observe, decide, apply, and append one decision record to state.decisions."""
    obs = observe(state, today)
    action = decide(obs, state, complete)
    proposed = None
    titles = {t.id: t.title for t in state.tasks}     # before any rename by the action
    try:
        changes, problems = _apply(state, action, today)
    except (PlannerError, ValueError) as e:
        changes, problems = [], [str(e)]
    kind, targets, reason, question = action.kind, list(action.targets), action.reason, action.question
    if action.kind in CHANGING and not changes:
        proposed = {"action": action.kind, "targets": targets, "reason": action.reason}
        reason = (f"{_with_particle(ACTION_LABELS[action.kind], '을')} 적용하면 일정 제약을 어겨 "
                  f"되돌렸습니다: {'; '.join(problems)} (원래 이유: {action.reason})")
        kind, targets, question = "no_action", [], ""
    decision = {
        "time": datetime.now().isoformat(timespec="seconds"),
        "observation": obs,
        "action": kind,
        "targets": targets,
        "target_titles": [titles.get(i, f"{i}번") for i in targets],
        "reason": reason,
        "question": question,
        "changes": changes,
    }
    if proposed:
        decision["proposed"] = proposed
    decision["over_days"] = over_day_rows(state, today)     # after the decision (H7)
    state.decisions.append(decision)
    return decision
