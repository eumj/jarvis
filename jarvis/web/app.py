"""Flask web UI: scope input -> topic check -> plan -> done -> agent -> decision log.

Run locally (reads OPENROUTER_API_KEY from .env, saves to data/state.json or $JARVIS_DATA):

    .venv/bin/python -m jarvis.web.app            # http://127.0.0.1:5000
    PORT=8000 .venv/bin/python -m jarvis.web.app

Topics extracted from a document are kept in a draft file next to the state
file until the user confirms them; only then is the schedule saved as Tasks.
"""
import json
import os
import random
import secrets
from dataclasses import asdict
from datetime import date
from pathlib import Path

from flask import Flask, flash, redirect, render_template, request, session, url_for
from werkzeug.exceptions import HTTPException

from jarvis import lesson as lessons
from jarvis import models, sprites
from jarvis.agent import ACTION_LABELS, over_day_rows, plain_reason, plan_tasks, run_agent
from jarvis.pdf_text import MAX_PDF_BYTES, PdfError, extract_pdf_text
from jarvis.planner import PlannerError, openrouter_complete
from jarvis.rewards import (BOX_COST, GRADE_WEIGHTS, GRADES, ITEM_POOL, SLOTS,
                            InsufficientPoints, level_for_xp, xp_for_level)
from jarvis.scheduler import (Infeasible, build_schedule, study_days, used_hours,
                              validate_inputs)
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


def create_app(data_path: Path | None = None, complete=None, today_fn=date.today,
               rng: random.Random | None = None) -> Flask:
    app = Flask(__name__)
    app.config["MAX_CONTENT_LENGTH"] = MAX_PDF_BYTES + 1024 * 1024   # PDF + the other fields
    rng = rng or random.Random()
    app.secret_key = os.environ.get("JARVIS_SECRET_KEY") or secrets.token_hex(16)
    data_path = Path(data_path or models.data_path())
    draft_path = data_path.with_name(data_path.stem + ".draft.json")
    llm = complete or openrouter_complete
    app.jinja_env.filters["plain"] = plain_reason    # older records may hold internal names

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
        # levelup: shown once by base.html's arcade effect, right after the level changes
        return {"labels": ACTION_LABELS, "levelup": session.pop("levelup", None)}

    # --- 1. scope input ---
    @app.get("/")
    def index():
        return render_template("index.html", form={}, error=None,
                               has_draft=load_draft() is not None,
                               has_plan=bool(models.plans(load_state())))

    TOO_LARGE = f"PDF 파일이 너무 큽니다. {MAX_PDF_BYTES // (1024 * 1024)}MB 이하 파일만 올릴 수 있습니다."

    def input_page(form, status, error=None, notice=None):
        # reads only: an upload must not create a state or draft file
        has_plan = data_path.exists() and bool(models.plans(load_state()))
        return render_template("index.html", form=form, error=error, notice=notice,
                               has_draft=draft_path.exists(), has_plan=has_plan), status

    @app.post("/scope/pdf")
    def scope_pdf():
        form = {k: request.form.get(k, "") for k in ("text", "deadline", "daily_hours")}
        upload = request.files.get("pdf")
        try:
            if upload is None or not upload.filename:
                raise PdfError("PDF 파일을 골라 주세요.")
            data = upload.read(MAX_PDF_BYTES + 1)     # kept in memory only
            if len(data) > MAX_PDF_BYTES:
                return input_page(form, 413, error=TOO_LARGE)
            text, pages = extract_pdf_text(data)
        except PdfError as e:
            return input_page(form, 400, error=str(e))
        form["text"] = text
        return input_page(form, 200, notice=f"{pages}쪽에서 {len(text)}자를 읽었습니다. "
                                            "확인하고 고친 뒤 '주제 뽑기'를 누르세요.")

    @app.errorhandler(413)
    def too_large(e):
        # the request was over MAX_CONTENT_LENGTH, so its form cannot be read
        return input_page({}, 413, error=TOO_LARGE)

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
                    "source": text[:lessons.MAX_SOURCE_CHARS],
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
        state = load_state()
        existing = list(models.plans(state))
        # M3: plans share one recommended daily time; the new plan first goes into
        # what the unfinished tasks of the other plans leave free. H2/H4: past the
        # recommendation it is still made (evenly higher days), only 24h a day or no
        # study day stops it. A lower recommendation than existing days is accepted.
        used = used_hours(state.tasks, today) if existing else {}
        try:
            slots = build_schedule(chosen, today, deadline, daily, used=used)
        except Infeasible as e:
            return render_topics(draft, rows, [str(e)], 400)
        except ValueError as e:
            return render_topics(draft, rows, [str(e)], 400)

        title = draft.get("title") or "공부 범위"
        goal = models.add_goal(state, f"{title} (마감 {deadline})")
        for s in slots:
            review = s.kind == "review"
            topic = None if review else chosen[s.topic_index]
            task = models.add_task(state, s.title, s.day,
                                   REVIEW_DIFFICULTY if review else topic.difficulty,
                                   goal_id=goal.id, kind="review" if review else "normal")
            task.hours = s.hours
            task.evidence = "" if review else topic.evidence
        source = draft.get("source", "")[:lessons.MAX_SOURCE_CHARS]
        state.plans = existing + [{"goal_id": goal.id, "title": title,
                                   "deadline": deadline.isoformat(), "source": source}]
        state.study = {"deadline": deadline.isoformat(), "daily_hours": daily,
                       "goal_id": goal.id, "source": source}
        save_state(state)
        draft_path.unlink(missing_ok=True)
        more = f" 진행 중인 일정 {len(state.plans)}개." if len(state.plans) > 1 else ""
        over = over_day_rows(state, today)            # H5: say how far past the recommendation
        if over:
            more += (f" 권장 시간보다 많은 날 {len(over)}일"
                     f"(최대 +{max(o['over'] for o in over):g}시간)이 있습니다.")
        flash(f"일정을 만들었습니다: 주제 {len(chosen)}개, 항목 {len(slots)}개.{more}", "ok")
        return redirect(url_for("plan"))

    # --- end one plan (M5) ---
    @app.post("/plans/<int:goal_id>/end")
    def plan_end(goal_id):
        state = load_state()
        try:
            title = next(p["title"] for p in models.plans(state) if p["goal_id"] == goal_id)
            removed = models.end_plan(state, goal_id)
        except (KeyError, StopIteration):
            flash("그런 일정이 없습니다. 이미 끝냈거나 잘못된 주소입니다.", "error")
            return redirect(url_for("plan"))
        save_state(state)
        flash(f"'{title}' 일정을 끝냈습니다. 남은 항목 {removed}개를 지웠고, "
              "완료한 항목과 XP·포인트는 그대로입니다.", "ok")
        return redirect(url_for("plan"))

    # --- 3. plan ---
    @app.get("/plan")
    def plan():
        state = load_state()
        today = today_fn()
        ps = models.plans(state)
        all_tasks = sorted(plan_tasks(state), key=lambda t: (t.due, t.id)) if ps else []
        # M7: one summary per plan, a plan label per task, and ?plan=<goal_id> to filter
        label = {t.id: (models.plan_of(state, t) or {}).get("title", "") for t in all_tasks}
        summaries = []
        for p in ps:
            mine = [t for t in all_tasks if models.plan_of(state, t) == p]
            summaries.append({**p, "done": sum(t.done for t in mine), "total": len(mine),
                              "open_hours": sum(t.hours or 0 for t in mine if not t.done),
                              "index": len(summaries) % 4})
        color = {s["title"]: s["index"] for s in summaries}
        chosen = None
        arg = request.args.get("plan", "")
        if arg:
            chosen = next((p for p in ps if str(p["goal_id"]) == arg), None)
            if chosen is None:
                flash("그런 일정이 없습니다. 전체 일정을 보여 줍니다.", "error")
        tasks = [t for t in all_tasks if chosen is None or models.plan_of(state, t) == chosen]
        days: dict[str, list] = {}
        for t in tasks:
            days.setdefault(t.due, []).append(t)
        daily = state.study.get("daily_hours") if ps else None
        last = state.decisions[-1] if state.decisions else None
        level = level_for_xp(state.xp)
        lo, hi = xp_for_level(level), xp_for_level(level + 1)
        load: dict[str, float] = {}
        for t in all_tasks:
            if not t.done:
                load[t.due] = load.get(t.due, 0) + (t.hours or 0)
        over = {o["date"]: o["over"] for o in over_day_rows(state, today)}   # H5
        return render_template(
            "plan.html", state=state, days=days, today=today.isoformat(), daily=daily,
            level=level, xp_next=hi, xp_in=state.xp - lo,
            last=last, has_plan=bool(all_tasks), plans=summaries, chosen=chosen,
            label=label, color=color, many=len(ps) > 1, load=load, over=over,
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
            session["levelup"] = r["level"]
        flash(msg, "ok")
        return redirect(url_for("plan"))

    # --- 5. agent run ---
    @app.post("/agent/run")
    def agent_run():
        state = load_state()
        if not models.plans(state):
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

    # --- study materials and quiz (REQUIREMENTS L1-L9) ---
    def find_task(state, task_id):
        return next((t for t in state.tasks if t.id == task_id), None)

    def render_study(state, task, result=None):
        today = today_fn()
        key = lessons.lesson_key(task.title)
        topics = []
        if task.kind == "review":           # a review day points back to its plan's topics
            seen = set()
            own = models.plan_of(state, task)
            for t in sorted(plan_tasks(state), key=lambda t: (t.due, t.id)):
                k = lessons.lesson_key(t.title)
                if own is not None and models.plan_of(state, t) != own:
                    continue
                if t.kind != "review" and k not in seen:
                    seen.add(k)
                    topics.append({"id": t.id, "key": k, "has_lesson": k in state.lessons,
                                   "score": t.quiz_score})
        return render_template(
            "study.html", task=task, key=key, lesson=state.lessons.get(key),
            topics=topics, result=result, today=today.isoformat(),
            pass_pct=round(lessons.PASS_SCORE * 100))

    @app.get("/study/<int:task_id>")
    def study(task_id):
        state = load_state()
        task = find_task(state, task_id)
        if task is None:
            flash(f"{task_id}번 항목이 없습니다.", "error")
            return redirect(url_for("plan"))
        return render_study(state, task)

    @app.post("/study/<int:task_id>/generate")
    def study_generate(task_id):
        state = load_state()
        task = find_task(state, task_id)
        if task is None:
            flash(f"{task_id}번 항목이 없습니다.", "error")
            return redirect(url_for("plan"))
        if task.kind == "review":
            flash("복습 항목은 따로 자료를 만들지 않습니다. 아래 주제별 자료로 복습하세요.", "error")
            return redirect(url_for("study", task_id=task_id))
        key = lessons.lesson_key(task.title)
        if key in state.lessons and request.form.get("force") != "1":
            return redirect(url_for("study", task_id=task_id))
        try:
            own = models.plan_of(state, task)         # M7: the task's own plan's document
            source = own["source"] if own else (state.study or {}).get("source", "")
            les = lessons.generate_lesson(key, task.evidence, source, llm)
        except PlannerError as e:
            flash(f"공부 자료를 만들지 못했습니다. 잠시 뒤 다시 시도해 주세요. (생성 실패: {e})", "error")
            return redirect(url_for("study", task_id=task_id))
        state.lessons[key] = asdict(les)
        save_state(state)
        flash("공부 자료를 만들었습니다. 읽고 아래 확인 문제를 풀어 보세요.", "ok")
        return redirect(url_for("study", task_id=task_id))

    @app.post("/study/<int:task_id>/quiz")
    def study_quiz(task_id):
        state = load_state()
        task = find_task(state, task_id)
        if task is None:
            flash(f"{task_id}번 항목이 없습니다.", "error")
            return redirect(url_for("plan"))
        saved = state.lessons.get(lessons.lesson_key(task.title))
        if task.kind == "review" or saved is None:
            flash("먼저 공부 자료를 만든 뒤 확인 문제를 풀 수 있습니다.", "error")
            return redirect(url_for("study", task_id=task_id))
        les = lessons.lesson_from_dict(saved)
        answers = []
        for i in range(len(les.quiz)):
            v = request.form.get(f"q{i}", "")
            answers.append(int(v) if v.isdigit() and int(v) < lessons.CHOICES else None)
        result = lessons.grade(les, answers)
        was_done = task.done
        r = models.record_quiz(state, task_id, result, today_fn())
        save_state(state)
        result["reward"] = r["reward"]
        result["was_done"] = was_done
        if r["reward"] and r["reward"]["leveled_up"]:
            session["levelup"] = r["reward"]["level"]
        return render_study(state, task, result)

    # --- 7. closet: loot box and dress-up (never touches the plan or XP) ---
    @app.get("/closet")
    def closet():
        state = load_state()
        slot = request.args.get("slot")
        slot = slot if slot in SLOTS else None
        worn = set(state.equipped.values())
        items = [{**it, "count": n, "worn": it["name"] in worn,
                  "icon": sprites.icon_svg(it["name"])}
                 for it, n in models.inventory_summary(state)
                 if slot is None or it["slot"] == slot]
        equipped = [{"slot": s, "name": state.equipped.get(s),
                     "grade": sprites.ITEM_INFO.get(state.equipped.get(s), ("", ""))[0],
                     "icon": sprites.icon_svg(state.equipped[s], 40) if s in state.equipped else ""}
                    for s in SLOTS]
        got = request.args.get("got")
        got = got if got in sprites.ITEM_INFO else None
        # play the box-opening effect once, on the page right after opening (not on reload)
        reveal = got is not None and session.pop("reveal", None) == got
        total_weight = sum(GRADE_WEIGHTS)
        return render_template(
            "closet.html", state=state, level=level_for_xp(state.xp), slot=slot,
            slots=SLOTS, items=items, equipped=equipped,
            kinds=len({i["name"] for i in state.inventory}),
            pool_size=sum(len(v) for v in ITEM_POOL.values()),
            character=sprites.character_svg(state.equipped),
            box=sprites.box_svg(opened=got is not None), got=got,
            got_info=sprites.ITEM_INFO.get(got), box_cost=BOX_COST, reveal=reveal,
            box_closed=sprites.box_svg(scale=12), box_open=sprites.box_svg(opened=True, scale=12),
            got_icon=sprites.icon_svg(got, 128) if got else "",
            odds=[(g, round(w * 100 / total_weight)) for g, w in zip(GRADES, GRADE_WEIGHTS)])

    @app.post("/closet/open")
    def closet_open():
        state = load_state()
        try:
            item = models.buy_box(state, rng)
        except InsufficientPoints:
            flash(f"포인트가 부족합니다. 상자는 {BOX_COST}포인트, 지금 {state.points}포인트입니다. "
                  "일정 항목을 완료하면 포인트가 쌓입니다.", "error")
            return redirect(url_for("closet"))
        save_state(state)
        session["reveal"] = item.name
        flash(f"상자에서 [{item.grade}] {item.name} ({item.slot})을(를) 얻었습니다!", "ok")
        return redirect(url_for("closet", got=item.name))

    @app.post("/closet/equip")
    def closet_equip():
        state = load_state()
        name = request.form.get("name", "")
        try:
            item = models.equip_item(state, name)
        except KeyError as e:
            flash(e.args[0], "error")
            return redirect(url_for("closet"))
        save_state(state)
        flash(f"{item['name']}을(를) 입었습니다.", "ok")
        return redirect(url_for("closet", slot=request.form.get("back_slot") or None))

    @app.post("/closet/unequip")
    def closet_unequip():
        state = load_state()
        try:
            name = models.unequip_item(state, request.form.get("slot", ""))
        except KeyError as e:
            flash(e.args[0], "error")
            return redirect(url_for("closet"))
        save_state(state)
        flash(f"{name}을(를) 벗었습니다.", "ok")
        return redirect(url_for("closet"))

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
