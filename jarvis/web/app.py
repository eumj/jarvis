"""Flask web UI: scope input -> topic check -> plan -> done -> agent -> decision log.

Run locally (reads OPENROUTER_API_KEY from .env, saves to data/state.json or $JARVIS_DATA):

    .venv/bin/python -m jarvis.web.app            # http://127.0.0.1:5000
    PORT=8000 .venv/bin/python -m jarvis.web.app

Topics extracted from a document are kept in a draft file next to the state
file until the user confirms them; only then is the schedule saved as Tasks.
"""
import json
import os
import secrets
from dataclasses import asdict
from datetime import date
from pathlib import Path

from flask import Flask, flash, redirect, render_template, request, url_for
from werkzeug.exceptions import HTTPException

from jarvis import models
from jarvis.agent import ACTION_LABELS, plan_tasks, run_agent
from jarvis.planner import PlannerError, openrouter_complete
from jarvis.rewards import level_for_xp
from jarvis.scheduler import Infeasible, build_schedule, study_days, validate_inputs
from jarvis.scope import Topic, extract_topics

REVIEW_DIFFICULTY = 2


def _parse_date(text: str) -> date | None:
    text = (text or "").strip()
    if not text:
        return None
    try:
        return date.fromisoformat(text)
    except ValueError:
        raise ValueError("마감일 형식이 올바르지 않습니다 (예: 2026-12-20).")


def _parse_hours(text: str, what: str) -> float:
    try:
        value = float((text or "").strip())
    except ValueError:
        raise ValueError(f"{what}은(는) 숫자로 입력하세요.")
    if value != value or value in (float("inf"), float("-inf")):
        raise ValueError(f"{what}은(는) 숫자로 입력하세요.")
    return value


def create_app(data_path: Path | None = None, complete=None, today_fn=date.today) -> Flask:
    app = Flask(__name__)
    app.secret_key = os.environ.get("JARVIS_SECRET_KEY") or secrets.token_hex(16)
    data_path = Path(data_path or models.data_path())
    draft_path = data_path.with_name(data_path.stem + ".draft.json")
    llm = complete or openrouter_complete

    # --- storage helpers ---
    def load_state() -> models.State:
        return models.load(data_path)

    def save_state(state: models.State) -> None:
        models.save(state, data_path)

    def load_draft() -> dict | None:
        if not draft_path.exists():
            return None
        try:
            return json.loads(draft_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None

    def save_draft(draft: dict) -> None:
        draft_path.parent.mkdir(parents=True, exist_ok=True)
        draft_path.write_text(json.dumps(draft, ensure_ascii=False, indent=2), encoding="utf-8")

    @app.context_processor
    def _globals():
        return {"labels": ACTION_LABELS}

    # --- 1. scope input ---
    @app.get("/")
    def index():
        return render_template("index.html", form={}, error=None,
                               has_draft=load_draft() is not None,
                               has_plan=bool(load_state().study))

    @app.post("/scope")
    def scope():
        form = {k: request.form.get(k, "") for k in ("text", "deadline", "daily_hours")}
        today = today_fn()
        try:
            text = form["text"]
            if not text.strip():
                raise ValueError("범위 문서를 입력하세요.")
            deadline = _parse_date(form["deadline"])
            daily = _parse_hours(form["daily_hours"], "하루 공부 시간") \
                if form["daily_hours"].strip() else 0
            validate_inputs(deadline, daily, today)
            topics = extract_topics(text, llm)
        except ValueError as e:
            return render_template("index.html", form=form, error=str(e),
                                   has_draft=False, has_plan=False), 400
        except PlannerError as e:
            return render_template("index.html", form=form,
                                   error=f"주제 추출에 실패했습니다. 다시 시도해 주세요. ({e})",
                                   has_draft=False, has_plan=False), 200   # a guidance page, not a crash
        save_draft({"deadline": deadline.isoformat(), "daily_hours": daily,
                    "title": text.strip().splitlines()[0][:40],
                    "topics": [asdict(t) for t in topics]})
        return redirect(url_for("topics"))

    # --- 2. topic check ---
    def render_topics(draft, rows, errors=(), status=200):
        today = today_fn()
        deadline = date.fromisoformat(draft["deadline"])
        days = study_days(today, deadline)
        known = sum(float(r["hours"]) for r in rows
                    if not r.get("deleted") and _is_positive(r.get("hours")))
        return render_template(
            "topics.html", draft=draft, rows=rows, errors=list(errors),
            capacity=len(days) * draft["daily_hours"], study_day_count=len(days),
            known_hours=known), status

    @app.get("/topics")
    def topics():
        draft = load_draft()
        if draft is None:
            flash("먼저 범위 문서를 입력하세요.", "error")
            return redirect(url_for("index"))
        rows = [{**t, "hours": "" if t["hours"] is None else f"{t['hours']:g}"}
                for t in draft["topics"]]
        return render_topics(draft, rows)

    @app.post("/topics/confirm")
    def confirm():
        draft = load_draft()
        if draft is None:
            flash("먼저 범위 문서를 입력하세요.", "error")
            return redirect(url_for("index"))
        today = today_fn()
        rows, errors, chosen = [], [], []
        for i, t in enumerate(draft["topics"]):
            title = request.form.get(f"title_{i}", t["title"]).strip() or t["title"]
            hours_text = request.form.get(f"hours_{i}", "").strip()
            deleted = request.form.get(f"delete_{i}") == "on"
            row = {**t, "title": title, "hours": hours_text, "deleted": deleted,
                   "needs_check": t["needs_check"] or not _is_positive(hours_text)}
            rows.append(row)
            if deleted:
                continue
            if not hours_text:
                errors.append(f"'{title}'의 공부 시간을 입력하세요 (확인 필요).")
                continue
            if not _is_positive(hours_text):
                errors.append(f"'{title}'의 공부 시간은 0보다 큰 숫자여야 합니다 (확인 필요).")
                continue
            chosen.append(Topic(title, float(hours_text), t["difficulty"], t["evidence"]))
        if not errors and not chosen:
            errors.append("주제가 하나 이상 있어야 합니다. 모두 삭제했다면 범위를 다시 입력하세요.")
        if errors:
            return render_topics(draft, rows, errors, 400)

        deadline = date.fromisoformat(draft["deadline"])
        daily = float(draft["daily_hours"])
        try:
            slots = build_schedule(chosen, today, deadline, daily)
        except Infeasible as e:
            msg = (f"공부 가능 시간이 {e.shortfall:g}시간 부족합니다. "
                   "주제를 삭제하거나 시간을 줄이거나, 마감일을 늦춰 다시 입력하세요.")
            if str(e) and "복습일" in str(e):
                msg = f"{e} (부족한 시간 {e.shortfall:g}시간)"
            return render_topics(draft, rows, [msg], 400)
        except ValueError as e:
            return render_topics(draft, rows, [str(e)], 400)

        state = load_state()
        old_goal = state.study.get("goal_id") if state.study else None
        if old_goal is not None:      # replace the unfinished part of the previous plan
            state.tasks = [t for t in state.tasks if t.goal_id != old_goal or t.done]
        goal = models.add_goal(state, f"{draft.get('title') or '공부 범위'} (마감 {deadline})")
        for s in slots:
            review = s.kind == "review"
            topic = None if review else chosen[s.topic_index]
            task = models.add_task(state, s.title, s.day,
                                   REVIEW_DIFFICULTY if review else topic.difficulty,
                                   goal_id=goal.id, kind="review" if review else "normal")
            task.hours = s.hours
            task.evidence = "" if review else topic.evidence
        state.study = {"deadline": deadline.isoformat(), "daily_hours": daily,
                       "goal_id": goal.id}
        save_state(state)
        draft_path.unlink(missing_ok=True)
        flash(f"일정을 만들었습니다: 주제 {len(chosen)}개, 항목 {len(slots)}개.", "ok")
        return redirect(url_for("plan"))

    # --- 3. plan ---
    @app.get("/plan")
    def plan():
        state = load_state()
        today = today_fn()
        tasks = sorted(plan_tasks(state), key=lambda t: (t.due, t.id)) if state.study else []
        days: dict[str, list] = {}
        for t in tasks:
            days.setdefault(t.due, []).append(t)
        daily = state.study.get("daily_hours") if state.study else None
        last = state.decisions[-1] if state.decisions else None
        return render_template(
            "plan.html", state=state, days=days, today=today.isoformat(), daily=daily,
            level=level_for_xp(state.xp), last=last, has_plan=bool(tasks),
            done_count=sum(t.done for t in tasks), total=len(tasks))

    # --- 4. done check ---
    @app.post("/done/<int:task_id>")
    def done(task_id):
        state = load_state()
        try:
            r = models.complete_task(state, task_id, today_fn())
        except KeyError:
            flash(f"{task_id}번 항목이 없습니다.", "error")
            return redirect(url_for("plan"))
        except ValueError as e:
            flash(str(e), "error")
            return redirect(url_for("plan"))
        save_state(state)
        msg = f"완료! +{r['xp']} XP, 연속 {r['streak']}일"
        if r["leveled_up"]:
            msg += f", 레벨 {r['level']} 달성"
        flash(msg, "ok")
        return redirect(url_for("plan"))

    # --- 5. agent run ---
    @app.post("/agent/run")
    def agent_run():
        state = load_state()
        if not state.study:
            flash("일정이 없습니다. 먼저 범위를 입력해 일정을 만드세요.", "error")
            return redirect(url_for("index"))
        d = run_agent(state, today_fn(), llm)
        save_state(state)
        label = ACTION_LABELS.get(d["action"], d["action"])
        msg = f"에이전트 결정: {label} ({len(d['changes'])}건 변경). {d['reason']}"
        if d.get("question"):
            msg += f" 질문: {d['question']}"
        flash(msg, "ok" if "실패" not in d["reason"] else "error")
        return redirect(url_for("plan"))

    # --- 6. decision log ---
    @app.get("/log")
    def log():
        state = load_state()
        titles = {t.id: t.title for t in state.tasks}
        return render_template("log.html", decisions=list(reversed(state.decisions)),
                               titles=titles)

    @app.errorhandler(Exception)
    def on_error(e):
        if isinstance(e, HTTPException):
            return e
        app.logger.exception("처리하지 못한 오류")
        return render_template("error.html", message=str(e)), 500

    return app


def _is_positive(text) -> bool:
    try:
        v = float(text)
    except (TypeError, ValueError):
        return False
    return 0 < v < float("inf")


if __name__ == "__main__":
    port = int(os.environ.get("PORT", "5000"))
    create_app().run(host=os.environ.get("HOST", "127.0.0.1"), port=port, debug=False)
