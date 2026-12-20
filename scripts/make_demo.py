"""Build demo data: a plan started on 12/15 with five days of real progress,
left in a state where the agent has something to do on 12/21.

It drives the real app routes (Flask test client) and the real LLM, moving a
fake clock forward one day at a time:
  12/15  범위 입력 → 주제 확인 → 일정. 첫 항목은 공부 자료 + 확인 문제 전부 맞힘(통과, 완료)
  12/16  그날 첫 항목은 확인 문제 1개만 틀림(통과), 나머지는 완료 체크
  12/17  아무것도 안 함 (밀림)
  12/18  재조정 실행 (에이전트 결정 1건), 그날 항목 완료 체크
  12/19  그날 항목 완료 체크
  12/20  그날 첫 항목은 확인 문제를 대부분 틀림(미통과, 약한 주제), 나머지는 안 함
After this, open the app on the real date (12/21) and press 재조정 실행.

Usage (costs a few LLM calls):
  PYTHONPATH=. .venv/bin/python scripts/make_demo.py /tmp/jarvis-demo.json
"""
import json
import sys
from datetime import date, timedelta
from pathlib import Path

from dotenv import load_dotenv

from jarvis import lesson as lessons
from jarvis import models
from jarvis.web.app import create_app

START = date(2026, 12, 15)
DEADLINE = "2027-01-02"
DAILY = "3"
DOC = Path("eval/docs/doc1_syllabus.md")


def main() -> None:
    out = Path(sys.argv[1] if len(sys.argv) > 1 else "/tmp/jarvis-demo.json")
    if out.exists():
        sys.exit(f"{out} 파일이 이미 있습니다. 다른 경로를 주세요.")
    load_dotenv(Path.cwd() / ".env")
    clock = {"d": START}
    app = create_app(out, today_fn=lambda: clock["d"])
    c = app.test_client()

    def state():
        return models.load(out)

    def due(d):
        return sorted((t for t in state().tasks if t.due == d.isoformat()
                       and not t.done and t.kind != "review"), key=lambda t: t.id)

    def day(d):
        clock["d"] = d
        print(f"\n== {d}")

    def quiz(task, wrong):
        r = c.post(f"/study/{task.id}/generate")
        assert r.status_code == 302, r.status_code
        saved = state().lessons.get(lessons.lesson_key(task.title))
        if saved is None:
            sys.exit(f"공부 자료 생성 실패: {task.title}")
        n = len(saved["quiz"])
        form = {f"q{i}": str(q["answer"] if i >= wrong else (q["answer"] + 1) % 4)
                for i, q in enumerate(saved["quiz"])}
        c.post(f"/study/{task.id}/quiz", data=form)
        t = next(x for x in state().tasks if x.id == task.id)
        print(f"  확인 문제 '{task.title}': {n - min(wrong, n)}/{n} → "
              f"{'통과, 완료' if t.done else '미통과'}")

    def done(task):
        c.post(f"/done/{task.id}")
        print(f"  완료 체크 '{task.title}'")

    # 12/15: scope → topics → plan
    day(START)
    r = c.post("/scope", data={"text": DOC.read_text(encoding="utf-8"),
                               "deadline": DEADLINE, "daily_hours": DAILY})
    if r.status_code != 302:
        sys.exit("주제 추출 실패")
    draft = json.loads(out.with_name(out.stem + ".draft.json").read_text(encoding="utf-8"))
    form = {f"hours_{i}": f"{t['hours'] or 3:g}" for i, t in enumerate(draft["topics"])}
    r = c.post("/topics/confirm", data=form)
    if r.status_code != 302:
        sys.exit("일정 만들기 실패")
    print(f"  주제 {len(draft['topics'])}개, 항목 {len(state().tasks)}개")
    quiz(due(START)[0], wrong=0)
    for t in due(START):
        done(t)

    # 12/16: pass with one wrong answer, check off the rest
    d = START + timedelta(days=1)
    day(d)
    quiz(due(d)[0], wrong=1)
    for t in due(d):
        done(t)

    # 12/17: nothing
    day(START + timedelta(days=2))
    print("  (공부하지 않음)")

    # 12/18: re-plan, then that day's items
    d = START + timedelta(days=3)
    day(d)
    c.post("/agent/run")
    last = state().decisions[-1]
    print(f"  재조정: {last['action']} {last.get('targets')} - {last['reason']}")
    for t in due(d):
        done(t)

    # 12/19: that day's items
    d = START + timedelta(days=4)
    day(d)
    for t in due(d):
        done(t)

    # 12/20: fail the quiz on the first item, leave the rest
    d = START + timedelta(days=5)
    day(d)
    quiz(due(d)[0], wrong=4)

    s = state()
    left = [t for t in s.tasks if not t.done and t.due <= d.isoformat()]
    print(f"\n완료 {sum(t.done for t in s.tasks)}/{len(s.tasks)}, XP {s.xp}, 포인트 {s.points}, "
          f"연속 {s.streak}일")
    print("12/21 기준 밀린 항목:", ", ".join(t.title for t in left) or "없음")
    print(f"저장: {out}")


if __name__ == "__main__":
    main()
