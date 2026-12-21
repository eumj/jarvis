"""Real-LLM evaluation for several plans at once (PLAN.md section 6, ME1).

Run by hand after the build, never from pytest (it calls OpenRouter and costs money):

    .venv/bin/python eval/run_multi_eval.py                 # S8 and S9, 3 runs each
    .venv/bin/python eval/run_multi_eval.py --runs 5
    .venv/bin/python eval/run_multi_eval.py --only S9 --json eval/last_multi_run.json

Each scenario in eval/scenarios_multi.json is run --runs times (default 3)
through agent.run_agent with a fresh state, so code checks and rollbacks apply
as in the app. A run counts as correct when the recorded action is one of the
scenario's allowed actions. After each run the schedule rules are checked per
plan (open tasks before their own plan's deadline, a review task before it,
per-day open hours over all plans within the shared daily hours) and any
violation is printed. Criterion (ME1): at least 5 of the 6 runs correct.
Re-run eval/run_eval.py --only scenarios and eval/run_lesson_eval.py --only
scenarios for S1-S7. Results are saved to eval/last_multi_run.json.
"""
import argparse
import json
import sys
from collections import defaultdict
from datetime import date
from pathlib import Path

EVAL = Path(__file__).resolve().parent
sys.path.insert(0, str(EVAL.parent))

from jarvis import models                       # noqa: E402
from jarvis.agent import run_agent              # noqa: E402
from jarvis.planner import openrouter_complete  # noqa: E402

RUNS = 3
ACCURACY_MIN = 5 / 6
OUT = EVAL / "last_multi_run.json"
EPS = 1e-9


def scenario_state(sc: dict) -> models.State:
    tasks = [models.Task(**t) for t in sc["tasks"]]
    goals = [models.Goal(**g) for g in sc["goals"]]
    state = models.State(goals=goals, tasks=tasks,
                         next_id=max([t.id for t in tasks] + [g.id for g in goals]) + 1)
    state.plans = [dict(p) for p in sc["plans"]]
    state.study = dict(sc["study"])
    return state


def violations(state: models.State) -> list[str]:
    """Schedule rules 7-9 per plan, with the daily limit over all plans (M6)."""
    problems = []
    daily = float(state.study["daily_hours"])
    for p in state.plans:
        deadline = date.fromisoformat(p["deadline"])
        mine = [t for t in state.tasks if t.goal_id == p["goal_id"]]
        for t in mine:
            if not t.done and date.fromisoformat(t.due) >= deadline:
                problems.append(f"[{p['title']}] '{t.title}'이(가) 마감일({p['deadline']}) "
                                f"당일 또는 이후({t.due})에 있습니다.")
        if not any(t.kind == "review" and date.fromisoformat(t.due) < deadline for t in mine):
            problems.append(f"[{p['title']}] 마감일 전에 복습 항목이 없습니다.")
    per_day = defaultdict(float)
    for t in state.tasks:
        if not t.done:
            per_day[t.due] += float(t.hours or 0)
    for d, h in sorted(per_day.items()):
        if h > daily + EPS:
            problems.append(f"{d}의 배정 시간 {h:g}시간이 하루 가능 시간 {daily:g}시간을 넘습니다.")
    return problems


def eval_scenarios(complete, runs: int = RUNS, only: str | None = None) -> dict:
    data = json.loads((EVAL / "scenarios_multi.json").read_text(encoding="utf-8"))
    rows = []
    print(f"\n## 시나리오 (여러 일정, 각 {runs}회)")
    for sc in data["scenarios"]:
        if only and sc["id"] != only:
            continue
        today = date.fromisoformat(sc["today"])
        print(f"\n### {sc['id']} {sc['name']} (허용: {', '.join(sc['allowed'])})")
        for k in range(1, runs + 1):
            state = scenario_state(sc)
            d = run_agent(state, today, complete)
            chosen = d["action"]
            proposed = (d.get("proposed") or {}).get("action")
            ok = chosen in sc["allowed"]
            broken = violations(state)
            print(f"  {k}회: {chosen} targets={d['targets']} {'O' if ok else 'X'}")
            if proposed:
                print(f"     제안했다가 되돌림: {proposed} {d['proposed'].get('targets')}")
            obs = d["observation"]
            print(f"     관찰: 밀린 항목 {obs.get('overdue')}, 옮길 수 있는 항목 {obs.get('carry_fits')}")
            for p in obs.get("plans", []):
                print(f"       일정 {p.get('title')}: 마감 {p.get('deadline')}, "
                      f"남은 {p.get('remaining_days')}일, 미완료 {p.get('open_hours')}시간, "
                      f"완료율 {p.get('completion_rate')}")
            print(f"     이유: {d['reason']}")
            if d.get("question"):
                print(f"     질문: {d['question']}")
            for c in d["changes"]:
                print(f"     변경: {c['id']}번 {c['before']} -> {c['after']}")
            for b in broken:
                print(f"     규칙 위반: {b}")
            rows.append({"id": sc["id"], "run": k, "action": chosen, "proposed": proposed,
                         "targets": d["targets"], "reason": d["reason"],
                         "question": d.get("question", ""), "changes": d["changes"],
                         "observation": obs, "allowed": sc["allowed"], "ok": ok,
                         "violations": broken})
    accuracy = sum(r["ok"] for r in rows) / len(rows) if rows else 0.0
    per_scenario = {}
    for r in rows:
        s = per_scenario.setdefault(r["id"], {"ok": 0, "runs": 0})
        s["ok"] += r["ok"]
        s["runs"] += 1
    return {"runs": runs, "accuracy": accuracy, "per_scenario": per_scenario,
            "violations": sum(len(r["violations"]) for r in rows), "results": rows}


def verdict(ok: bool) -> str:
    return "통과" if ok else "미달"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Jarvis 여러 일정 동시 진행 실제 LLM 평가")
    ap.add_argument("--runs", type=int, default=RUNS, help=f"시나리오마다 반복 횟수 (기본 {RUNS})")
    ap.add_argument("--only", help="시나리오 id 하나만 (예: S8)")
    ap.add_argument("--json", type=Path, default=OUT, help=f"결과 저장 위치 (기본 {OUT.name})")
    args = ap.parse_args(argv)
    if args.runs < 1:
        ap.error("--runs는 1 이상이어야 합니다.")

    result = eval_scenarios(openrouter_complete, args.runs, args.only)

    print("\n## 요약")
    for sid, s in result["per_scenario"].items():
        print(f"  {sid}: {s['ok']}/{s['runs']}회 허용 행동")
    a = result["accuracy"]
    acc_ok = a >= ACCURACY_MIN - EPS
    rules_ok = result["violations"] == 0
    print(f"  정확도 {a:.0%} (기준 {ACCURACY_MIN:.0%} 이상, 3회씩이면 6회 중 5회): {verdict(acc_ok)}")
    print(f"  실행 뒤 일정 규칙 위반 {result['violations']}건 (기준 0건): {verdict(rules_ok)}")
    args.json.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"  결과 저장: {args.json}")
    return 0 if acc_ok and rules_ok else 1


if __name__ == "__main__":
    sys.exit(main())
