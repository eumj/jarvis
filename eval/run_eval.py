"""Real-LLM evaluation for Jarvis Project 2 (REQUIREMENTS 5 and 15).

Run by hand after the build, never from pytest (it calls OpenRouter and costs money):

    .venv/bin/python eval/run_eval.py              # docs and scenarios
    .venv/bin/python eval/run_eval.py --only docs
    .venv/bin/python eval/run_eval.py --json eval/last_run.json

Prints topic recall, extra-topic rate and scenario accuracy, plus each
decision's reason so they can be graded in eval/human-grading.md.
"""
import argparse
import json
import sys
from datetime import date
from pathlib import Path

EVAL = Path(__file__).resolve().parent
sys.path.insert(0, str(EVAL.parent))

from jarvis import models                                   # noqa: E402
from jarvis.agent import decide, observe                    # noqa: E402
from jarvis.planner import PlannerError, openrouter_complete  # noqa: E402
from jarvis.scope import extract_topics                     # noqa: E402

RECALL_MIN, EXTRA_MAX, ACCURACY_MIN = 0.80, 0.10, 0.80


def norm(s: str) -> str:
    return "".join(s.split()).lower()


def matches(text: str, keywords: list[str]) -> bool:
    t = norm(text)
    return any(norm(k) in t for k in keywords)


def match_topic(title: str, evidence: str, answers: list[dict]) -> list[int]:
    """Indexes of answer topics this extracted topic matches: by title, else by evidence."""
    hits = [i for i, a in enumerate(answers) if matches(title, a["keywords"])]
    if not hits:
        hits = [i for i, a in enumerate(answers) if matches(evidence, a["keywords"])]
    return hits


def eval_docs(complete) -> dict:
    keys = json.loads((EVAL / "answer_keys.json").read_text(encoding="utf-8"))
    found_total = answer_total = extra_total = predicted_total = 0
    per_doc = []
    for name, key in keys.items():
        if name.startswith("_"):
            continue
        answers = key["topics"]
        text = (EVAL / "docs" / name).read_text(encoding="utf-8")
        print(f"\n## {name}")
        try:
            topics = extract_topics(text, complete)
        except (PlannerError, ValueError) as e:
            print(f"  실패: {e}")
            topics = []
        found, extras = set(), []
        for t in topics:
            hits = match_topic(t.title, t.evidence, answers)
            found.update(hits)
            mark = ", ".join(answers[i]["title"] for i in hits) if hits else "문서에 없는 주제"
            hours = "확인 필요" if t.hours is None else f"{t.hours}h"
            print(f"  - {t.title} ({hours}, 난이도 {t.difficulty}) -> {mark}")
            if not hits:
                extras.append(t.title)
        missed = [a["title"] for i, a in enumerate(answers) if i not in found]
        recall = len(found) / len(answers)
        extra = len(extras) / len(topics) if topics else 0.0
        print(f"  재현율 {recall:.0%} ({len(found)}/{len(answers)}), "
              f"문서에 없는 주제 {extra:.0%} ({len(extras)}/{len(topics)})")
        if missed:
            print(f"  놓친 주제: {', '.join(missed)}")
        per_doc.append({"doc": name, "recall": recall, "extra_rate": extra,
                        "missed": missed, "extras": extras,
                        "topics": [t.title for t in topics]})
        found_total += len(found)
        answer_total += len(answers)
        extra_total += len(extras)
        predicted_total += len(topics)
    return {"recall": found_total / answer_total if answer_total else 0.0,
            "extra_rate": extra_total / predicted_total if predicted_total else 0.0,
            "docs": per_doc}


def scenario_state(sc: dict) -> models.State:
    tasks = [models.Task(goal_id=None, **t) for t in sc["tasks"]]
    state = models.State(tasks=tasks, next_id=max(t.id for t in tasks) + 1)
    state.study = dict(sc["study"])
    return state


def eval_scenarios(complete) -> dict:
    data = json.loads((EVAL / "scenarios.json").read_text(encoding="utf-8"))
    rows = []
    print("\n## 시나리오")
    for sc in data["scenarios"]:
        state = scenario_state(sc)
        today = date.fromisoformat(sc["today"])
        action = decide(observe(state, today), state, complete)
        ok = action.kind in sc["allowed"]
        print(f"  {sc['id']} {sc['name']}: {action.kind} targets={action.targets} "
              f"(허용: {', '.join(sc['allowed'])}) {'O' if ok else 'X'}")
        print(f"     이유: {action.reason}")
        if action.question:
            print(f"     질문: {action.question}")
        rows.append({"id": sc["id"], "action": action.kind, "targets": action.targets,
                     "reason": action.reason, "question": action.question,
                     "allowed": sc["allowed"], "ok": ok})
    accuracy = sum(r["ok"] for r in rows) / len(rows) if rows else 0.0
    return {"accuracy": accuracy, "scenarios": rows}


def verdict(ok: bool) -> str:
    return "통과" if ok else "미달"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Jarvis 프로젝트 2 실제 LLM 평가")
    ap.add_argument("--only", choices=["docs", "scenarios"])
    ap.add_argument("--json", type=Path, help="결과를 JSON 파일로도 저장")
    args = ap.parse_args(argv)

    result = {}
    if args.only in (None, "docs"):
        result["docs"] = eval_docs(openrouter_complete)
    if args.only in (None, "scenarios"):
        result["scenarios"] = eval_scenarios(openrouter_complete)

    print("\n## 요약")
    passed = True
    if "docs" in result:
        r, x = result["docs"]["recall"], result["docs"]["extra_rate"]
        passed &= r >= RECALL_MIN and x <= EXTRA_MAX
        print(f"  주제 재현율 {r:.0%} (기준 {RECALL_MIN:.0%} 이상): {verdict(r >= RECALL_MIN)}")
        print(f"  문서에 없는 주제 {x:.0%} (기준 {EXTRA_MAX:.0%} 이하): {verdict(x <= EXTRA_MAX)}")
    if "scenarios" in result:
        a = result["scenarios"]["accuracy"]
        passed &= a >= ACCURACY_MIN
        print(f"  시나리오 정확도 {a:.0%} (기준 {ACCURACY_MIN:.0%} 이상): {verdict(a >= ACCURACY_MIN)}")
    if args.json:
        args.json.write_text(json.dumps(result, ensure_ascii=False, indent=2),
                             encoding="utf-8")
        print(f"  결과 저장: {args.json}")
    return 0 if passed else 1


if __name__ == "__main__":
    sys.exit(main())
