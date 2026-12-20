"""Real-LLM evaluation for study materials and quizzes (PLAN.md section 5, LE1 and LE3).

Run by hand after the build, never from pytest (it calls OpenRouter and costs money):

    .venv/bin/python eval/run_lesson_eval.py                  # lessons and scenarios
    .venv/bin/python eval/run_lesson_eval.py --only lessons
    .venv/bin/python eval/run_lesson_eval.py --only scenarios --json eval/last_lesson_run.json

LE1: makes lessons for 3 topics from each document in eval/docs/ (topics and
their evidence lines come from eval/answer_keys.json), and reports how many
passed the format check (retry included), how many retries were needed and how
many links ended up in the lessons. The lessons are saved to
eval/last_lessons.json so 5 of them can be graded in eval/human-grading.md (LE2).

LE3: runs scenarios S6 and S7 (eval/scenarios_study.json) through
agent.run_agent and prints the chosen action against the allowed ones.
Re-run eval/run_eval.py --only scenarios for S1-S5.
"""
import argparse
import json
import re
import sys
from dataclasses import asdict
from datetime import date
from pathlib import Path

EVAL = Path(__file__).resolve().parent
sys.path.insert(0, str(EVAL.parent))

from jarvis import models                                   # noqa: E402
from jarvis.agent import run_agent                          # noqa: E402
from jarvis.lesson import MAX_SOURCE_CHARS, generate_lesson  # noqa: E402
from jarvis.planner import PlannerError, openrouter_complete  # noqa: E402

TOPICS_PER_DOC = 3
LESSONS_OUT = EVAL / "last_lessons.json"
LINK_RE = re.compile(r"https?://|www\.", re.IGNORECASE)


def norm(s: str) -> str:
    return "".join(s.split()).lower()


def evidence_line(text: str, keywords: list[str]) -> str:
    """First line of the document that mentions one of the topic's keywords."""
    for line in text.splitlines():
        body = re.sub(r"^\s*(?:[-*]|\d+\.)\s*", "", line).strip()
        if body and not body.startswith("#") and any(norm(k) in norm(body) for k in keywords):
            return body
    return ""


def pick_topics(answers: list[dict], n: int = TOPICS_PER_DOC) -> list[dict]:
    """n topics spread over the answer key (first, middle, later)."""
    if len(answers) <= n:
        return list(answers)
    return [answers[i * len(answers) // n] for i in range(n)]


class CountingLLM:
    """Wraps the real LLM to count calls (calls - 1 = retries for one lesson)."""

    def __init__(self, complete):
        self.complete, self.calls = complete, 0

    def __call__(self, prompt):
        self.calls += 1
        return self.complete(prompt)


def eval_lessons(complete) -> dict:
    keys = json.loads((EVAL / "answer_keys.json").read_text(encoding="utf-8"))
    rows = []
    for name, key in keys.items():
        if name.startswith("_"):
            continue
        text = (EVAL / "docs" / name).read_text(encoding="utf-8")
        source = text[:MAX_SOURCE_CHARS]
        print(f"\n## {name}")
        for answer in pick_topics(key["topics"]):
            topic = answer["title"]
            evidence = evidence_line(text, answer["keywords"])
            llm = CountingLLM(complete)
            row = {"doc": name, "topic": topic, "evidence": evidence}
            try:
                les = generate_lesson(topic, evidence, source, llm)
            except PlannerError as e:
                row.update(ok=False, error=str(e), lesson=None, links=0)
                print(f"  - {topic}: 실패 ({e})")
            else:
                data = asdict(les)
                links = len(LINK_RE.findall(json.dumps(data, ensure_ascii=False)))
                row.update(ok=True, error="", lesson=data, links=links)
                print(f"  - {topic}: 통과 (목표 {len(les.objectives)}개, 문제 {len(les.quiz)}개, "
                      f"검색어 {len(les.keywords)}개, 링크 {links}개)")
            row["calls"] = llm.calls
            row["retries"] = max(0, llm.calls - 1)
            if row["retries"]:
                print(f"     재시도 {row['retries']}회")
            if not evidence:
                print("     (근거 문장을 문서에서 찾지 못해 빈 근거로 만들었습니다)")
            rows.append(row)
    LESSONS_OUT.write_text(json.dumps(rows, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n  자료 저장: {LESSONS_OUT} (eval/human-grading.md의 공부 자료 채점에 사용)")
    return {"total": len(rows), "passed": sum(r["ok"] for r in rows),
            "retries": sum(r["retries"] for r in rows),
            "links": sum(r["links"] for r in rows), "lessons": rows}


def scenario_state(sc: dict) -> models.State:
    tasks = [models.Task(goal_id=None, **t) for t in sc["tasks"]]
    state = models.State(tasks=tasks, next_id=max(t.id for t in tasks) + 1)
    state.study = dict(sc["study"])
    return state


def eval_scenarios(complete) -> dict:
    data = json.loads((EVAL / "scenarios_study.json").read_text(encoding="utf-8"))
    rows = []
    print("\n## 시나리오 (공부 자료)")
    for sc in data["scenarios"]:
        state = scenario_state(sc)
        today = date.fromisoformat(sc["today"])
        d = run_agent(state, today, complete)
        chosen = d["action"]
        proposed = (d.get("proposed") or {}).get("action")
        ok = chosen in sc["allowed"]
        print(f"  {sc['id']} {sc['name']}: {chosen} targets={d['targets']} "
              f"(허용: {', '.join(sc['allowed'])}) {'O' if ok else 'X'}")
        if proposed:
            print(f"     제안했다가 되돌림: {proposed} {d['proposed'].get('targets')}")
        print(f"     관찰한 약한 항목: {d['observation'].get('weak')}")
        print(f"     이유: {d['reason']}")
        if d.get("question"):
            print(f"     질문: {d['question']}")
        for c in d["changes"]:
            print(f"     변경: {c['id']}번 {c['before']} -> {c['after']}")
        rows.append({"id": sc["id"], "action": chosen, "proposed": proposed,
                     "targets": d["targets"], "reason": d["reason"],
                     "question": d.get("question", ""), "changes": d["changes"],
                     "allowed": sc["allowed"], "ok": ok})
    accuracy = sum(r["ok"] for r in rows) / len(rows) if rows else 0.0
    return {"accuracy": accuracy, "scenarios": rows}


def verdict(ok: bool) -> str:
    return "통과" if ok else "미달"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Jarvis 공부 자료·퀴즈 실제 LLM 평가")
    ap.add_argument("--only", choices=["lessons", "scenarios"])
    ap.add_argument("--json", type=Path, help="결과를 JSON 파일로도 저장")
    args = ap.parse_args(argv)

    result = {}
    if args.only in (None, "lessons"):
        result["lessons"] = eval_lessons(openrouter_complete)
    if args.only in (None, "scenarios"):
        result["scenarios"] = eval_scenarios(openrouter_complete)

    print("\n## 요약")
    passed = True
    if "lessons" in result:
        r = result["lessons"]
        fmt_ok, link_ok = r["passed"] == r["total"], r["links"] == 0
        passed &= fmt_ok and link_ok
        print(f"  형식 통과 {r['passed']}/{r['total']} (재시도 포함, 기준 전부): {verdict(fmt_ok)}")
        print(f"  재시도 {r['retries']}회")
        print(f"  링크 {r['links']}개 (기준 0개): {verdict(link_ok)}")
    if "scenarios" in result:
        s = result["scenarios"]
        all_ok = all(x["ok"] for x in s["scenarios"])
        passed &= all_ok
        for x in s["scenarios"]:
            print(f"  {x['id']}: 선택 {x['action']} / 허용 {', '.join(x['allowed'])}: "
                  f"{verdict(x['ok'])}")
    if args.json:
        args.json.write_text(json.dumps(result, ensure_ascii=False, indent=2),
                             encoding="utf-8")
        print(f"  결과 저장: {args.json}")
    return 0 if passed else 1


if __name__ == "__main__":
    sys.exit(main())
