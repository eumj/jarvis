"""Data model, JSON persistence and task completion."""
import json
import os
import random
from dataclasses import asdict, dataclass, field
from datetime import date
from pathlib import Path

from jarvis.rewards import (BOSS_BONUS_POINTS, GRADES, SLOTS, Item,
                            level_for_xp, open_box, task_xp, update_streak)

DEFAULT_PATH = Path("data/state.json")


@dataclass
class Goal:
    id: int
    title: str


@dataclass
class Task:
    id: int
    goal_id: int | None
    title: str
    due: str                # ISO date
    difficulty: int = 1
    kind: str = "normal"    # "normal" | "boss" | "review"
    done: bool = False
    hours: float | None = None      # planned study hours (Project 2)
    evidence: str = ""              # sentence from the scope document
    completed_on: str | None = None  # ISO date set by complete_task
    quiz_score: float | None = None  # latest quiz score 0-1 (study materials)
    quiz_attempts: int = 0


@dataclass
class State:
    goals: list[Goal] = field(default_factory=list)
    tasks: list[Task] = field(default_factory=list)
    xp: int = 0
    points: int = 0
    streak: int = 0
    last_done: str | None = None
    inventory: list[dict] = field(default_factory=list)   # asdict(Item)
    equipped: dict = field(default_factory=dict)          # slot -> item name
    next_id: int = 1
    # Project 2: {"deadline": ISO date, "daily_hours": number, "goal_id": int?}
    study: dict = field(default_factory=dict)
    decisions: list[dict] = field(default_factory=list)   # agent decision log
    lessons: dict = field(default_factory=dict)           # lesson_key -> asdict(Lesson)
    # Several plans at once (M1): [{"goal_id", "title", "deadline": ISO, "source"}].
    # study["daily_hours"] is the budget they share; study's other keys point at the
    # newest plan. Empty in files written before M1: see plans().
    plans: list[dict] = field(default_factory=list)

    def new_id(self) -> int:
        n = self.next_id
        self.next_id += 1
        return n


def data_path() -> Path:
    return Path(os.environ.get("JARVIS_DATA", DEFAULT_PATH))


def load(path: Path | None = None) -> State:
    path = path or data_path()
    if not path.exists():
        return State()
    raw = json.loads(path.read_text(encoding="utf-8"))
    raw["goals"] = [Goal(**g) for g in raw.get("goals", [])]
    raw["tasks"] = [Task(**t) for t in raw.get("tasks", [])]
    return State(**raw)


def save(state: State, path: Path | None = None) -> None:
    path = path or data_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(asdict(state), ensure_ascii=False, indent=2),
                   encoding="utf-8")
    tmp.replace(path)


def add_goal(state: State, title: str) -> Goal:
    goal = Goal(state.new_id(), title)
    state.goals.append(goal)
    return goal


def plans(state: State) -> list[dict]:
    """The study plans in progress (M1).

    state.plans when it has any; otherwise the single plan an older file keeps in
    state.study; otherwise none."""
    if state.plans:
        return state.plans
    if not state.study or not state.study.get("deadline"):
        return []
    gid = state.study.get("goal_id")
    title = next((g.title for g in state.goals if g.id == gid), None) or "공부 범위"
    return [{"goal_id": gid, "title": title, "deadline": state.study["deadline"],
             "source": state.study.get("source", "")}]


def plan_of(state: State, task: Task) -> dict | None:
    """The plan a task belongs to. With one plan, that plan (older tasks may have no goal)."""
    ps = plans(state)
    if len(ps) == 1:
        return ps[0]
    return next((p for p in ps if p["goal_id"] == task.goal_id), None)


def end_plan(state: State, goal_id: int) -> int:
    """End one plan (M5): drop its unfinished tasks and its entry. Done tasks and
    rewards stay. Returns how many tasks were removed. Unknown plan: KeyError."""
    ps = list(plans(state))
    ended = next((p for p in ps if p["goal_id"] == goal_id), None)
    if ended is None:
        raise KeyError("그런 일정이 없습니다.")
    keep = [t for t in state.tasks if t.goal_id != goal_id or t.done]
    removed = len(state.tasks) - len(keep)
    state.tasks = keep
    state.plans = [p for p in ps if p is not ended]
    daily = (state.study or {}).get("daily_hours")
    if state.plans:
        if state.study.get("goal_id") == goal_id:     # study pointed at the ended plan
            last = state.plans[-1]
            state.study = {**state.study, "deadline": last["deadline"],
                           "goal_id": last["goal_id"], "source": last["source"]}
    else:                       # no plan left: keep only the shared daily hours
        state.study = {"daily_hours": daily} if daily is not None else {}
    return removed


def add_task(state: State, title: str, due: date, difficulty: int = 1,
             goal_id: int | None = None, kind: str = "normal") -> Task:
    if difficulty not in (1, 2, 3):
        raise ValueError("difficulty must be 1, 2 or 3")
    task = Task(state.new_id(), goal_id, title, due.isoformat(), difficulty, kind)
    state.tasks.append(task)
    return task


def buy_box(state: State, rng: random.Random) -> Item:
    """Spend points on a loot box and add the item to the inventory."""
    item, state.points = open_box(state.points, rng)
    state.inventory.append(asdict(item))
    return item


def inventory_summary(state: State) -> list[tuple[dict, int]]:
    """(item, count) pairs, rarest grade first."""
    counts: dict[tuple, int] = {}
    for it in state.inventory:
        key = (it["grade"], it["slot"], it["name"])
        counts[key] = counts.get(key, 0) + 1
    ordered = sorted(counts.items(),
                     key=lambda kv: (-GRADES.index(kv[0][0]), SLOTS.index(kv[0][1]),
                                     kv[0][2]))
    return [({"grade": g, "slot": s, "name": n}, c) for (g, s, n), c in ordered]


def equip_item(state: State, name: str) -> dict:
    """Wear an owned item; it replaces whatever is worn in the same slot."""
    item = next((i for i in state.inventory if i["name"] == name), None)
    if item is None:
        raise KeyError(f"보유하지 않은 아이템입니다: {name}")
    state.equipped[item["slot"]] = item["name"]
    return item


def unequip_item(state: State, slot: str) -> str:
    """Take off whatever is worn in `slot`. Returns the item name."""
    if slot not in state.equipped:
        raise KeyError(f"{slot}에 입은 아이템이 없습니다.")
    return state.equipped.pop(slot)


def complete_task(state: State, task_id: int, today: date) -> dict:
    """Mark a task done and apply rewards. Returns a summary dict."""
    task = next((t for t in state.tasks if t.id == task_id), None)
    if task is None:
        raise KeyError(f"{task_id}번 과제가 없습니다.")
    if task.done:
        raise ValueError("이미 완료한 과제입니다.")

    last = date.fromisoformat(state.last_done) if state.last_done else None
    old_level = level_for_xp(state.xp)
    state.streak = update_streak(last, state.streak, today)
    gained = task_xp(task.difficulty, state.streak, boss=task.kind == "boss")

    task.done = True
    task.completed_on = today.isoformat()
    state.last_done = today.isoformat()
    bonus = BOSS_BONUS_POINTS if task.kind == "boss" else 0
    state.xp += gained
    state.points += gained + bonus
    new_level = level_for_xp(state.xp)
    return {"xp": gained, "bonus_points": bonus, "streak": state.streak,
            "level": new_level, "leveled_up": new_level > old_level}


def record_quiz(state: State, task_id: int, result: dict, today: date) -> dict:
    """Store a graded quiz on its task. A pass completes an open task with the
    usual rewards; a done task only gets its score updated (L6)."""
    task = next((t for t in state.tasks if t.id == task_id), None)
    if task is None:
        raise KeyError(f"{task_id}번 항목이 없습니다.")
    if task.kind == "review":
        raise ValueError("복습 항목에는 확인 문제가 없습니다.")
    passed = bool(result["passed"])
    reward = complete_task(state, task_id, today) if passed and not task.done else None
    task.quiz_score = float(result["score"])
    task.quiz_attempts += 1
    return {"passed": passed, "score": task.quiz_score, "reward": reward}
