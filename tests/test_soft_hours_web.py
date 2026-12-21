"""Daily hours are a recommendation, in the web flow (REQUIREMENTS H1, H2, H4, H5, H7; PLAN.md 7).

Routes and rules (PLAN.md section 7):
- The input page and the plan page call the daily hours "권장" (recommended).
  daily_hours <= 0 or > 24 is still a 400 at /scope.
- POST /topics/confirm succeeds (200 after the redirect) when the topics need more
  than the recommendation; only more than 24h a day, or no study day, is refused (400).
- If the new schedule has days over the recommendation, the confirm message says
  "권장 시간보다 많은 날 N일(최대 +X시간)".
- A lower recommendation than the open tasks already take is accepted (H4).
- GET /plan marks each day over the recommendation with "권장 +N시간" (N with %g),
  and no day when nothing is over.
- The agent's decision record keeps "over_days".
No network: every test passes a fake `complete`.
"""
import json
import re
from collections import defaultdict
from dataclasses import asdict
from datetime import date

import pytest

from jarvis import agent, models, scope
from jarvis.web.app import create_app

TODAY = date(2026, 12, 1)

TITLE1, TITLE2 = "자료구조 시험 범위", "웹 과제 안내"     # never contain the word being checked
MARK1 = "시험 원문표지: 시험은 서술형 다섯 문항이다."
MARK2 = "과제 원문표지: 보고서를 PDF로 낸다."
EV1 = ["1주차에는 리스트와 딕셔너리를 익힌다.", "2주차에는 예외 처리 방법을 연습한다."]
EV2 = ["정렬 알고리즘 세 가지를 구현하고 비교한다.", "이진 탐색과 선형 탐색의 차이를 설명한다."]
DOC1 = "\n".join([TITLE1, MARK1, *EV1])
DOC2 = "\n".join([TITLE2, MARK2, *EV2])

TOPICS1 = json.dumps([
    {"title": "리스트와 딕셔너리", "hours": 2, "difficulty": 1, "evidence": EV1[0]},
    {"title": "예외 처리", "hours": 3, "difficulty": 2, "evidence": EV1[1]},
], ensure_ascii=False)
TOPICS2 = json.dumps([
    {"title": "정렬 알고리즘", "hours": 3, "difficulty": 2, "evidence": EV2[0]},
    {"title": "탐색 알고리즘", "hours": 2.5, "difficulty": 2, "evidence": EV2[1]},
], ensure_ascii=False)

CONFIRM1 = {"title_0": "리스트와 딕셔너리", "hours_0": "2", "title_1": "예외 처리", "hours_1": "3"}
CONFIRM2 = {"title_0": "정렬 알고리즘", "hours_0": "3", "title_1": "탐색 알고리즘", "hours_1": "2.5"}

# 5h of topics, deadline 12/8 at 2h a day: study days 12/1-12/6 hold 12h -> fits.
SCOPE_FITS = {"text": DOC1, "deadline": "2026-12-08", "daily_hours": "2"}
# 5h of topics, deadline 12/4 at 1h a day: study days 12/1-12/2 hold 2h -> height 2.5,
# both study days +1.5 over, review 12/3 gets 1h (not over).
SCOPE_OVER = {"text": DOC1, "deadline": "2026-12-04", "daily_hours": "1"}
# Plan 1 for two-plan tests: deadline 12/6, 3h a day -> 12/1 3h, 12/2 2h, review 12/5 3h.
SCOPE1 = {"text": DOC1, "deadline": "2026-12-06", "daily_hours": "3"}
SCOPE2 = {"text": DOC2, "deadline": "2026-12-10", "daily_hours": "3"}

SCOPE_HEAD = scope.PROMPT.splitlines()[0]
AGENT_HEAD = agent.PROMPT.splitlines()[0]
NO_ACTION = json.dumps({"action": "no_action", "targets": [], "reason": "계획대로"},
                       ensure_ascii=False)


class FakeLLM:
    """Plan 2's topics for DOC2's scope prompt, plan 1's for other scope prompts,
    `agent_reply` for agent prompts."""

    def __init__(self, agent_reply=NO_ACTION):
        self.agent_reply = agent_reply

    def __call__(self, prompt):
        if SCOPE_HEAD in prompt:
            return TOPICS2 if MARK2 in prompt else TOPICS1
        if AGENT_HEAD in prompt:
            return self.agent_reply
        raise AssertionError("unexpected prompt")


def make_client(tmp_path, llm=None, today=TODAY):
    app = create_app(tmp_path / "state.json", complete=llm or FakeLLM(), today_fn=lambda: today)
    return app.test_client()


def state(tmp_path):
    return models.load(tmp_path / "state.json")


def text(resp):
    return resp.get_data(as_text=True)


def add_plan(c, scope_form, confirm_form):
    """Scope -> confirm, following redirects. Returns the first non-200 response."""
    r = c.post("/scope", data=scope_form, follow_redirects=True)
    if r.status_code != 200:
        return r
    return c.post("/topics/confirm", data=confirm_form, follow_redirects=True)


def open_per_day(s):
    per_day = defaultdict(float)
    for t in s.tasks:
        if not t.done:
            per_day[t.due] += t.hours or 0
    return {k: round(v, 4) for k, v in per_day.items()}


def over_message(body, days, most):
    """The confirm message of PLAN.md 7: "권장 시간보다 많은 날 N일(최대 +X시간)".
    Assumption: that wording, give or take spaces."""
    return (re.search(rf"많은 날\s*{days}\s*일", body) is not None
            and re.search(rf"최대\s*\+\s*{re.escape(most)}\s*시간", body) is not None)


# --- H1: the wording and the input checks ----------------------------------------

def test_input_page_calls_the_daily_hours_a_recommendation(tmp_path):
    assert "권장" in text(make_client(tmp_path).get("/"))


def test_topics_page_calls_the_daily_hours_a_recommendation(tmp_path):
    """Assumption: the topic check page, which shows the study time available
    (PLAN.md 7 lists topics.html), also says "권장"."""
    c = make_client(tmp_path)
    assert c.post("/scope", data=SCOPE_FITS, follow_redirects=True).status_code == 200
    assert "권장" in text(c.get("/topics"))


def test_plan_page_calls_the_daily_hours_a_recommendation(tmp_path):
    c = make_client(tmp_path)
    assert add_plan(c, SCOPE_FITS, CONFIRM1).status_code == 200
    assert "권장" in text(c.get("/plan"))


@pytest.mark.parametrize("hours", ["0", "-1", "24.5", "25"])
def test_hours_at_or_below_zero_or_above_24_are_still_400(tmp_path, hours):
    c = make_client(tmp_path)
    r = c.post("/scope", data={**SCOPE_FITS, "daily_hours": hours})
    assert r.status_code == 400
    assert state(tmp_path).tasks == []


def test_24_hours_is_still_accepted(tmp_path):
    c = make_client(tmp_path)
    r = c.post("/scope", data={**SCOPE_FITS, "daily_hours": "24"})
    assert r.status_code in (302, 303)


# --- H2/H5: a schedule over the recommendation is made and reported -------------

def test_over_plan_is_confirmed_and_saved(tmp_path):
    c = make_client(tmp_path)
    r = add_plan(c, SCOPE_OVER, CONFIRM1)
    assert r.status_code == 200
    s = state(tmp_path)
    assert float(s.study["daily_hours"]) == 1
    assert sum(t.hours for t in s.tasks if t.kind != "review") == pytest.approx(5)
    assert open_per_day(s) == {"2026-12-01": 2.5, "2026-12-02": 2.5, "2026-12-03": 1}
    assert [t.due for t in s.tasks if t.kind == "review"] == ["2026-12-03"]


def test_over_confirm_message_names_the_over_days(tmp_path):
    c = make_client(tmp_path)
    body = text(add_plan(c, SCOPE_OVER, CONFIRM1))
    assert over_message(body, 2, "1.5"), body


def test_plan_within_the_recommendation_has_no_over_message_or_marks(tmp_path):
    c = make_client(tmp_path)
    body = text(add_plan(c, SCOPE_FITS, CONFIRM1))
    assert "많은 날" not in body
    assert "권장 +" not in text(c.get("/plan"))


def test_plan_page_marks_only_the_over_days(tmp_path):
    c = make_client(tmp_path)
    assert add_plan(c, SCOPE_OVER, CONFIRM1).status_code == 200
    body = text(c.get("/plan"))
    assert body.count("권장 +1.5시간") == 2           # 12/1 and 12/2; review 12/3 is within
    assert body.count("권장 +") == 2


def test_more_than_24_hours_a_day_is_400_with_the_shortfall(tmp_path):
    """Assumption: the shortfall is counted against 24h a day (60h - 2 days x 24h = 12h)."""
    c = make_client(tmp_path)
    r = add_plan(c, SCOPE_OVER, {**CONFIRM1, "hours_0": "30", "hours_1": "30"})
    assert r.status_code == 400
    body = text(r)
    assert "부족" in body and "12시간" in body
    assert state(tmp_path).tasks == []


def test_no_study_day_is_still_400(tmp_path):
    c = make_client(tmp_path)
    r = add_plan(c, {**SCOPE_FITS, "deadline": "2026-12-02"}, CONFIRM1)
    assert r.status_code == 400
    assert state(tmp_path).tasks == []


# --- two plans: the shared recommendation ------------------------------------------

def test_second_plan_over_the_shared_recommendation_is_confirmed(tmp_path):
    # plan 2 (5.5h, deadline 12/4) after plan 1 (12/1 3h, 12/2 2h):
    # (L - 3) + (L - 2) >= 5.5 -> height 5.25 on both study days
    c = make_client(tmp_path)
    assert add_plan(c, SCOPE1, CONFIRM1).status_code == 200
    plan1 = [asdict(t) for t in state(tmp_path).tasks]

    r = add_plan(c, {**SCOPE2, "deadline": "2026-12-04"}, CONFIRM2)

    assert r.status_code == 200
    s = state(tmp_path)
    assert len(models.plans(s)) == 2
    assert [asdict(t) for t in s.tasks][:len(plan1)] == plan1
    per_day = open_per_day(s)
    assert per_day["2026-12-01"] == pytest.approx(5.25)
    assert per_day["2026-12-02"] == pytest.approx(5.25)
    assert max(per_day.values()) == pytest.approx(5.25)
    assert over_message(text(r), 2, "2.25"), text(r)


def test_lower_recommendation_than_open_tasks_is_accepted_and_marked(tmp_path):
    # H4: plan 1 at 3h a day, then plan 2 at 2h -> 12/1 (3h) and 12/5 (3h) are +1
    c = make_client(tmp_path)
    assert add_plan(c, SCOPE1, CONFIRM1).status_code == 200
    plan1 = [asdict(t) for t in state(tmp_path).tasks]

    r = add_plan(c, {**SCOPE2, "daily_hours": "2"}, CONFIRM2)

    assert r.status_code == 200
    s = state(tmp_path)
    assert float(s.study["daily_hours"]) == 2
    assert [asdict(t) for t in s.tasks][:len(plan1)] == plan1        # untouched
    body = text(c.get("/plan"))
    assert body.count("권장 +1시간") == 2
    assert body.count("권장 +") == 2


# --- H7: the agent run through the web keeps over_days ---------------------------

def test_agent_run_records_over_days_and_the_plan_marks_them(tmp_path):
    # deadline 12/8, 2h a day, today 12/5: B (2h) overdue, 12/5 2h, 12/6 1.5h
    s = models.State()
    g = models.add_goal(s, "범위 (마감 2026-12-08)")
    s.study = {"deadline": "2026-12-08", "daily_hours": 2, "goal_id": g.id, "source": ""}
    for title, day, hours, kind in [("B 조건문", 4, 2, "normal"), ("C 반복문", 5, 2, "normal"),
                                    ("D 함수", 6, 1.5, "normal"), ("전체 복습", 7, 2, "review")]:
        t = models.add_task(s, title, date(2026, 12, day), 2, goal_id=g.id, kind=kind)
        t.hours = hours
    b_id = s.tasks[0].id
    models.save(s, tmp_path / "state.json")
    reply = json.dumps({"action": "carry_over", "targets": [b_id], "reason": "밀렸다"},
                       ensure_ascii=False)
    c = make_client(tmp_path, FakeLLM(reply), today=date(2026, 12, 5))

    assert c.post("/agent/run", follow_redirects=True).status_code == 200

    s = state(tmp_path)
    dec = s.decisions[-1]
    assert dec["action"] == "carry_over"
    assert [(o["date"], round(o["hours"], 4), round(o["over"], 4)) for o in dec["over_days"]] \
        == [("2026-12-06", 3.5, 1.5)]
    assert next(t for t in s.tasks if t.id == b_id).due == "2026-12-06"
    body = text(c.get("/plan"))
    assert body.count("권장 +1.5시간") == 1
