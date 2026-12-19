"""Project 2 model changes (REQUIREMENTS 13, PLAN.md section 2).

Task gains hours, evidence, completed_on; State gains study (a dict with
"deadline" and "daily_hours") and decisions. Project 1 files still load.
"""
import json
from datetime import date

from jarvis import models

D1, D2 = date(2026, 12, 1), date(2026, 12, 2)

PROJECT1_FILE = {
    "goals": [{"id": 1, "title": "파이썬"}],
    "tasks": [{"id": 2, "goal_id": 1, "title": "문제 풀기", "due": "2026-10-30",
               "difficulty": 2, "kind": "normal", "done": True}],
    "xp": 22, "points": 22, "streak": 1, "last_done": "2026-10-30",
    "inventory": [], "equipped": {}, "next_id": 3,
}


def test_project1_state_file_still_loads(tmp_path):
    p = tmp_path / "state.json"
    p.write_text(json.dumps(PROJECT1_FILE, ensure_ascii=False), encoding="utf-8")
    s = models.load(p)
    t = s.tasks[0]
    assert (t.title, t.done, s.xp, s.next_id) == ("문제 풀기", True, 22, 3)
    assert t.completed_on is None
    assert s.decisions == []


def test_new_task_fields_have_defaults():
    t = models.Task(1, None, "읽기", "2026-12-01")
    assert t.completed_on is None
    assert hasattr(t, "hours") and not t.evidence


def test_state_has_study_and_its_own_decision_list():
    a, b = models.State(), models.State()
    assert hasattr(a, "study")
    a.decisions.append({"action": "no_action"})
    assert b.decisions == []


def test_new_fields_survive_save_and_load(tmp_path):
    s = models.State()
    s.study = {"deadline": "2026-12-08", "daily_hours": 2.0}
    t = models.add_task(s, "변수와 자료형", D1, difficulty=1)
    t.hours = 2.5
    t.evidence = "1장에서는 파이썬 변수와 자료형을 다룬다."
    models.complete_task(s, t.id, D1)
    s.decisions.append({"time": "2026-12-01T09:00:00", "observation": {"overdue": []},
                        "action": "no_action", "targets": [], "reason": "계획대로",
                        "changes": []})
    p = tmp_path / "state.json"
    models.save(s, p)

    loaded = models.load(p)
    lt = loaded.tasks[0]
    assert (lt.hours, lt.evidence, lt.completed_on) == (2.5, t.evidence, "2026-12-01")
    assert loaded.study == {"deadline": "2026-12-08", "daily_hours": 2.0}
    assert loaded.decisions == s.decisions
    assert loaded == s


def test_complete_task_records_completed_on_and_pays_as_before():
    s = models.State()
    a = models.add_task(s, "문제 풀기", D1, difficulty=2)
    b = models.add_task(s, "복습", D2, difficulty=1)
    r = models.complete_task(s, a.id, D1)
    assert a.completed_on == "2026-12-01"
    assert r["xp"] == 22 and s.xp == s.points == 22      # same reward as Project 1
    models.complete_task(s, b.id, D2)
    assert b.completed_on == "2026-12-02" and s.streak == 2
