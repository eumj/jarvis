"""Several plans in the web flow, with the Flask test client (REQUIREMENTS M2-M5, M7; PLAN.md 6).

Routes and rules (PLAN.md section 6):
- POST /topics/confirm adds a plan: plans(state) moves into state.plans and the new
  plan is appended; study gets the new deadline, goal_id, source and daily_hours.
- New topics only go into the hours the open tasks (due >= today) leave free.
  H2 (12/21): daily_hours is a recommendation; a schedule may go over it, and only
  more than 24h a day -> 400 with the shortfall, state file unchanged.
- H4 (12/21): a different daily_hours is accepted even if some day's open tasks
  already exceed it. H3: a full review day still gets a 1h review.
- POST /plans/<goal_id>/end removes that plan's open tasks and its entry, then
  redirects to /plan. Unknown plan -> Korean error, not 500.
- GET /plan shows every plan (title, deadline, end form) and a plan label per task;
  GET /plan?plan=<goal_id> shows only that plan's tasks.
- The lesson prompt uses the source of the task's own plan.
No network: every test passes a fake `complete`.
"""
import json
import re
from collections import defaultdict
from dataclasses import asdict
from datetime import date
from urllib.parse import urlparse

import pytest

from jarvis import agent, models, scope
from jarvis.web.app import create_app

TODAY = date(2026, 12, 1)

TITLE1, TITLE2 = "중간고사 범위", "기말 과제 안내"         # first lines -> plan titles
MARK1 = "중간고사 원문표지: 시험은 객관식 20문항이다."
MARK2 = "기말 과제 원문표지: 보고서는 PDF로 낸다."
EV1 = ["1주차에는 리스트와 딕셔너리를 익힌다.", "2주차에는 예외 처리 방법을 연습한다."]
EV2 = ["정렬 알고리즘 세 가지를 구현하고 비교한다.", "이진 탐색과 선형 탐색의 차이를 설명한다."]
DOC1 = "\n".join([TITLE1, MARK1, *EV1])
DOC2 = "\n".join([TITLE2, MARK2, *EV2])

TOPICS1 = json.dumps([
    {"title": "리스트와 딕셔너리", "hours": 2, "difficulty": 1, "evidence": EV1[0]},
    {"title": "예외 처리", "hours": 2, "difficulty": 2, "evidence": EV1[1]},
], ensure_ascii=False)
TOPICS2 = json.dumps([
    {"title": "정렬 알고리즘", "hours": 3, "difficulty": 2, "evidence": EV2[0]},
    {"title": "탐색 알고리즘", "hours": 2.5, "difficulty": 2, "evidence": EV2[1]},
], ensure_ascii=False)
PLAN1_TOPICS = ("리스트와 딕셔너리", "예외 처리")
PLAN2_TOPICS = ("정렬 알고리즘", "탐색 알고리즘")
PLAN2_HOURS = 5.5

# Plan 1: deadline 12/6, 3h a day -> 4h of topics on 12/1-12/2, review (3h) on 12/5.
SCOPE1 = {"text": DOC1, "deadline": "2026-12-06", "daily_hours": "3"}
CONFIRM1 = {"title_0": "리스트와 딕셔너리", "hours_0": "2",
            "title_1": "예외 처리", "hours_1": "2"}
# Plan 2: deadline 12/10 (study 12/1-12/8, review 12/9), 5.5h of topics.
SCOPE2 = {"text": DOC2, "deadline": "2026-12-10", "daily_hours": "3"}
CONFIRM2 = {"title_0": "정렬 알고리즘", "hours_0": "3",
            "title_1": "탐색 알고리즘", "hours_1": "2.5"}

LESSON_REPLY = json.dumps({
    "objectives": ["개념을 설명할 수 있다", "예제를 풀 수 있다"],
    "summary": "핵심 설명입니다.",
    "example": "예제입니다.",
    "quiz": [{"q": f"문제{i}", "choices": [f"보기{i}{c}" for c in "가나다라"],
              "answer": 0, "explain": f"해설{i}"} for i in range(3)],
    "keywords": [],
}, ensure_ascii=False)

SCOPE_HEAD = scope.PROMPT.splitlines()[0]
AGENT_HEAD = agent.PROMPT.splitlines()[0]


class FakeLLM:
    """Plan 2's topics when the scope prompt holds DOC2, plan 1's otherwise;
    no_action for agent prompts; a lesson for anything else (prompts kept)."""

    def __init__(self):
        self.lesson_prompts = []

    def __call__(self, prompt):
        if SCOPE_HEAD in prompt:
            return TOPICS2 if MARK2 in prompt else TOPICS1
        if AGENT_HEAD in prompt:
            return json.dumps({"action": "no_action", "targets": [], "reason": "계획대로"},
                              ensure_ascii=False)
        self.lesson_prompts.append(prompt)
        return LESSON_REPLY


def make_client(tmp_path, llm=None):
    llm = llm or FakeLLM()
    app = create_app(tmp_path / "state.json", complete=llm, today_fn=lambda: TODAY)
    return app.test_client(), llm


def state(tmp_path):
    return models.load(tmp_path / "state.json")


def raw_state(tmp_path):
    return (tmp_path / "state.json").read_bytes()


def text(resp):
    return resp.get_data(as_text=True)


def by_title(s, title):
    return next(t for t in s.tasks if t.title.startswith(title))


def links_to(body, task_id):
    return re.search(rf"/study/{task_id}[\"'?#]", body) is not None


def add_plan(c, scope_form, confirm_form):
    """Scope -> confirm, following redirects. Returns the first non-200 response
    (a rejection at the input step counts too) or the final page."""
    r = c.post("/scope", data=scope_form, follow_redirects=True)
    if r.status_code != 200:
        return r
    return c.post("/topics/confirm", data=confirm_form, follow_redirects=True)


def one_plan(tmp_path):
    c, llm = make_client(tmp_path)
    assert add_plan(c, SCOPE1, CONFIRM1).status_code == 200
    s = state(tmp_path)
    return c, llm, s.study["goal_id"]


def two_plans(tmp_path):
    c, llm, g1 = one_plan(tmp_path)
    assert add_plan(c, SCOPE2, CONFIRM2).status_code == 200
    g2 = state(tmp_path).study["goal_id"]
    return c, llm, g1, g2


def open_per_day(s, since=None):
    per_day = defaultdict(float)
    for t in s.tasks:
        if not t.done and (since is None or date.fromisoformat(t.due) >= since):
            per_day[t.due] += t.hours or 0
    return per_day


def date_marks(iso):
    """Ways a page may write a date."""
    d = date.fromisoformat(iso)
    return (iso, iso[5:], f"{d.month}/{d.day}", f"{d.month}월 {d.day}일", f"{d.month}월{d.day}일")


# --- M2: confirming a second scope adds a plan ---------------------------------

def test_second_confirm_adds_a_plan_and_keeps_the_first(tmp_path):
    c, _, g1 = one_plan(tmp_path)
    s = state(tmp_path)
    first_id = by_title(s, "리스트와 딕셔너리").id
    c.post(f"/done/{first_id}", follow_redirects=True)
    s = state(tmp_path)
    plan1 = [asdict(t) for t in s.tasks if t.goal_id == g1]
    xp, points = s.xp, s.points
    assert plan1 and any(t["done"] for t in plan1)

    assert add_plan(c, SCOPE2, CONFIRM2).status_code == 200

    s = state(tmp_path)
    assert [asdict(t) for t in s.tasks if t.goal_id == g1] == plan1     # id, due, hours, done
    assert len(s.plans) == 2 and len(models.plans(s)) == 2
    p1, p2 = s.plans
    assert p1["goal_id"] == g1 and p1["deadline"] == "2026-12-06" and p1["source"] == DOC1
    g2 = s.study["goal_id"]
    assert g2 != g1 and any(g.id == g2 for g in s.goals)
    assert p2["goal_id"] == g2 and p2["deadline"] == "2026-12-10" and p2["source"] == DOC2
    assert all(isinstance(p["title"], str) and p["title"] for p in s.plans)
    new = [t for t in s.tasks if t.id not in {x["id"] for x in plan1}]
    assert {t.goal_id for t in new} == {g2}
    assert {t.title.split(" (")[0] for t in new if t.kind != "review"} == set(PLAN2_TOPICS)
    assert sum(1 for t in new if t.kind == "review") == 1
    assert s.study["deadline"] == "2026-12-10" and s.study["source"] == DOC2
    assert (s.xp, s.points) == (xp, points)


def test_old_state_file_without_plans_gets_a_second_plan(tmp_path):
    """M1 + M2: a file from before this feature (study, no plans key) keeps its plan."""
    s = models.State()
    goal = models.add_goal(s, "예전 시험 (마감 2026-12-06)")
    for title, day, hours, kind in [("예전 주제", 1, 2, "normal"), ("전체 복습", 5, 3, "review")]:
        t = models.add_task(s, title, date(2026, 12, day), 1, goal_id=goal.id, kind=kind)
        t.hours = hours
    s.study = {"deadline": "2026-12-06", "daily_hours": 3, "goal_id": goal.id,
               "source": "예전 원문"}
    raw = asdict(s)
    raw.pop("plans", None)
    (tmp_path / "state.json").write_text(json.dumps(raw, ensure_ascii=False), encoding="utf-8")
    c, _ = make_client(tmp_path)

    assert add_plan(c, SCOPE2, CONFIRM2).status_code == 200

    s = state(tmp_path)
    assert s.plans[0] == {"goal_id": goal.id, "title": goal.title,
                          "deadline": "2026-12-06", "source": "예전 원문"}
    assert len(s.plans) == 2
    assert [t.title for t in s.tasks if t.goal_id == goal.id] == ["예전 주제", "전체 복습"]


# --- M3: the daily budget is shared ----------------------------------------------

def test_second_plan_fits_into_leftover_hours(tmp_path):
    c, _, g1, g2 = two_plans(tmp_path)
    s = state(tmp_path)
    assert sum(1 for t in s.tasks if t.goal_id == g1 and not t.done) == 4    # plan 1 kept
    daily = float(s.study["daily_hours"])
    per_day = open_per_day(s)
    assert all(h <= daily + 1e-9 for h in per_day.values()), dict(per_day)
    new_study = [t for t in s.tasks if t.goal_id == g2 and t.kind != "review"]
    assert sum(t.hours for t in new_study) == pytest.approx(PLAN2_HOURS)
    assert all(date.fromisoformat(t.due) < date(2026, 12, 9) for t in new_study)
    review = [t for t in s.tasks if t.goal_id == g2 and t.kind == "review"]
    assert [t.due for t in review] == ["2026-12-09"]


def test_second_plan_that_does_not_fit_is_400_with_shortfall(tmp_path):
    # H2 (12/21): only 24h a day is a hard limit, so the topics are 30h + 20h here
    c, _, g1 = one_plan(tmp_path)
    s = state(tmp_path)
    used = open_per_day(s, since=TODAY)
    # deadline 12/4: study days 12/1-12/2, review 12/3
    left = sum(max(0.0, 24 - used.get(d, 0.0)) for d in ("2026-12-01", "2026-12-02"))
    shortfall = 50 - left
    assert shortfall > 0
    before = raw_state(tmp_path)

    r = add_plan(c, {**SCOPE2, "deadline": "2026-12-04"},
                 {**CONFIRM2, "hours_0": "30", "hours_1": "20"})

    assert r.status_code == 400
    body = text(r)
    assert "부족" in body
    assert f"{shortfall:g}" in body
    assert raw_state(tmp_path) == before


def test_second_plan_with_no_room_on_its_review_day_gets_a_one_hour_review(tmp_path):
    # deadline 12/6 -> review day 12/5, which plan 1's 3h review already fills.
    # H3 (12/21): no longer a 400; the new plan's review gets min(1, daily) = 1h.
    c, _, _ = one_plan(tmp_path)
    assert open_per_day(state(tmp_path))["2026-12-05"] == 3

    r = add_plan(c, {**SCOPE2, "deadline": "2026-12-06"}, CONFIRM2)

    assert r.status_code == 200
    s = state(tmp_path)
    g2 = s.study["goal_id"]
    review = [t for t in s.tasks if t.goal_id == g2 and t.kind == "review"]
    assert [(t.due, t.hours) for t in review] == [("2026-12-05", pytest.approx(1.0))]
    assert open_per_day(s)["2026-12-05"] == pytest.approx(4)


# --- M4: changing the shared daily hours ----------------------------------------

def test_new_daily_hours_replace_the_shared_value(tmp_path):
    c, _, g1 = one_plan(tmp_path)
    assert add_plan(c, {**SCOPE2, "daily_hours": "4"}, CONFIRM2).status_code == 200
    s = state(tmp_path)
    assert float(s.study["daily_hours"]) == 4
    assert all(h <= 4 + 1e-9 for h in open_per_day(s).values())
    assert len(models.plans(s)) == 2


def test_lower_daily_hours_than_existing_open_tasks_is_accepted(tmp_path):
    # H4 (12/21): no longer a 400; the days already over the new value stay as
    # they are and are shown as over days.
    c, _, g1 = one_plan(tmp_path)
    s = state(tmp_path)
    too_full = sorted(d for d, h in open_per_day(s, since=TODAY).items() if h > 2)
    assert too_full                         # 12/1 (3h) and the review day 12/5 (3h)
    plan1 = [asdict(t) for t in s.tasks if t.goal_id == g1]

    r = add_plan(c, {**SCOPE2, "daily_hours": "2"}, CONFIRM2)

    assert r.status_code == 200
    s = state(tmp_path)
    assert float(s.study["daily_hours"]) == 2
    assert [asdict(t) for t in s.tasks if t.goal_id == g1] == plan1
    assert len(models.plans(s)) == 2


def test_lower_daily_hours_is_fine_once_those_tasks_are_done(tmp_path):
    c, _, g1 = one_plan(tmp_path)
    for t in state(tmp_path).tasks:
        c.post(f"/done/{t.id}", follow_redirects=True)
    assert add_plan(c, {**SCOPE2, "daily_hours": "2"}, CONFIRM2).status_code == 200
    s = state(tmp_path)
    assert float(s.study["daily_hours"]) == 2
    assert all(h <= 2 + 1e-9 for h in open_per_day(s).values())
    assert [p["goal_id"] for p in models.plans(s)][0] == g1           # plan 1 still listed


# --- M5: ending a plan -----------------------------------------------------------

def test_ending_a_plan_removes_its_open_tasks_only(tmp_path):
    c, _, g1, g2 = two_plans(tmp_path)
    done_id = by_title(state(tmp_path), "리스트와 딕셔너리").id
    c.post(f"/done/{done_id}", follow_redirects=True)
    s = state(tmp_path)
    done_task = asdict(next(t for t in s.tasks if t.id == done_id))
    plan2 = [asdict(t) for t in s.tasks if t.goal_id == g2]
    plan2_entry = next(p for p in s.plans if p["goal_id"] == g2)
    xp, points = s.xp, s.points

    r = c.post(f"/plans/{g1}/end")

    assert r.status_code in (302, 303)
    assert urlparse(r.headers["Location"]).path == "/plan"
    s = state(tmp_path)
    assert not any(t.goal_id == g1 and not t.done for t in s.tasks)
    assert asdict(next(t for t in s.tasks if t.id == done_id)) == done_task
    assert [asdict(t) for t in s.tasks if t.goal_id == g2] == plan2
    assert s.plans == [plan2_entry]
    assert (s.xp, s.points) == (xp, points)
    assert c.get("/plan").status_code == 200


def test_ending_an_unknown_plan_is_a_korean_error_not_500(tmp_path):
    c, _, g1, g2 = two_plans(tmp_path)
    before = raw_state(tmp_path)
    r = c.post("/plans/9999/end", follow_redirects=True)
    assert r.status_code < 500
    assert "없" in text(r)                     # e.g. "그런 일정이 없습니다"
    assert raw_state(tmp_path) == before


# --- M7: plan page and lesson source ---------------------------------------------

def test_plan_page_shows_both_plans_with_end_forms(tmp_path):
    c, _, g1, g2 = two_plans(tmp_path)
    body = text(c.get("/plan"))
    for title, deadline, gid in ((TITLE1, "2026-12-06", g1), (TITLE2, "2026-12-10", g2)):
        assert title in body
        assert deadline in body
        assert f"/plans/{gid}/end" in body
    s = state(tmp_path)
    for t in s.tasks:
        assert links_to(body, t.id), t.title


def test_plan_page_labels_each_task_with_its_plan(tmp_path):
    # Assumption: the per-task label shows the plan's title (whose text includes the
    # document's first line, TITLE1/TITLE2). So each title appears once in the plan
    # summary and once more per task of that plan.
    c, _, g1, g2 = two_plans(tmp_path)
    body = text(c.get("/plan"))
    s = state(tmp_path)
    for title, gid in ((TITLE1, g1), (TITLE2, g2)):
        n = sum(1 for t in s.tasks if t.goal_id == gid)
        assert body.count(title) >= n + 1, (title, body.count(title), n)


def test_plan_filter_shows_only_that_plan(tmp_path):
    c, _, g1, g2 = two_plans(tmp_path)
    s = state(tmp_path)
    for gid, other in ((g1, g2), (g2, g1)):
        r = c.get(f"/plan?plan={gid}")
        assert r.status_code == 200
        body = text(r)
        for t in s.tasks:
            if t.goal_id == gid:
                assert links_to(body, t.id), t.title
            elif t.goal_id == other:
                assert not links_to(body, t.id), t.title


def test_bad_plan_filter_is_not_a_server_error(tmp_path):
    c, _, _, _ = two_plans(tmp_path)
    assert c.get("/plan?plan=9999").status_code < 500
    assert c.get("/plan?plan=abc").status_code < 500


def test_lesson_prompt_uses_the_source_of_the_task_plan(tmp_path):
    c, llm, g1, g2 = two_plans(tmp_path)
    s = state(tmp_path)
    t1 = by_title(s, "리스트와 딕셔너리")
    t2 = by_title(s, "정렬 알고리즘")
    assert (t1.goal_id, t2.goal_id) == (g1, g2)

    assert c.post(f"/study/{t1.id}/generate", follow_redirects=True).status_code == 200
    assert c.post(f"/study/{t2.id}/generate", follow_redirects=True).status_code == 200

    assert len(llm.lesson_prompts) == 2
    p1, p2 = llm.lesson_prompts
    assert MARK1 in p1 and MARK2 not in p1          # study["source"] is plan 2's now
    assert MARK2 in p2 and MARK1 not in p2
