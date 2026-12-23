# Jarvis 프로젝트 2 구현 계획

`REQUIREMENTS.md`의 요구사항 1~18을 구현하는 계획이다. 결정 사항: 화면은 Flask(로컬 실행), 테스트는 pytest, LLM은 기존 OpenRouter 호출(`planner.openrouter_complete`)을 재사용한다.

작업 순서는 세 세션으로 나눈다. 세션마다 커밋해서 git 기록에 순서가 남게 한다.
1. 이 문서와 `REQUIREMENTS.md` 커밋 (코드 없음)
2. 별도 세션: `tests/`와 `eval/` 작성. 구현이 없으므로 새 테스트는 **실패해야 한다**
3. 또 다른 세션: 구현. 새 테스트가 **통과해야 하고**, 기존 테스트 65개도 그대로 통과해야 한다

## 1. 인수 기준 (요구사항마다 하나)

| # | 인수 기준 | 확인 방법 |
|---|---|---|
| 1 | 빈 문자열이나 공백만 있는 입력은 `ValueError`, 화면에는 "범위 문서를 입력하세요." | 테스트 |
| 2 | 마감일 없음, 오늘 이전, 하루 시간 0 이하는 각각 `ValueError`와 한글 메시지 | 테스트 |
| 3 | `parse_topics`가 돌려주는 주제마다 `title`, `hours`, `difficulty`, `evidence`가 있다 | 테스트 |
| 4 | 근거 문장이 원문에 없는 주제는 결과에서 빠진다 (공백 차이는 무시하고 비교) | 테스트 |
| 5 | `eval/run_eval.py`로 예시 문서 2개를 실제 LLM에 돌려 재현율 80% 이상, 문서에 없는 주제 10% 이하 | 수동 실행, 결과를 README에 기록 |
| 6 | `hours`가 `null`인 주제는 `needs_check=True`. 주제 확인 화면에서 제목·시간 수정과 삭제가 반영된 뒤에만 일정이 만들어진다 | 테스트 + 브라우저 |
| 7 | 일정의 모든 항목 날짜가 마감일보다 이르다 | 테스트 (`check_schedule`) |
| 8 | 날짜별 시간 합계가 하루 가능 시간 이하다 | 테스트 |
| 9 | 마감일 전날까지 `kind="review"` 항목이 1개 이상 있다 | 테스트 |
| 10 | LLM 응답에 날짜가 있어도 무시되고, 날짜는 `build_schedule`만 정한다 | 테스트 |
| 11 | 형식 오류나 범위 밖 값(시간 0 이하, 난이도 1~3 밖)은 1회 재시도 후 `PlannerError`. 상태 파일은 바뀌지 않는다 | 테스트 |
| 12 | 필요 시간 > 가능 시간이면 `Infeasible`이 부족한 시간을 담아 나오고 일정은 저장되지 않는다 | 테스트 |
| 13 | 완료 체크 시 `completed_on`에 그날 날짜가 저장되고 기존 보상(XP 등)은 예전처럼 지급된다 | 테스트 |
| 14 | 에이전트 행동은 `carry_over`, `split`, `reprioritize`, `ask`, `no_action` 중 하나이고, 그 밖의 값은 거부된다 | 테스트 |
| 15 | `eval/scenarios.json`의 시나리오 5개를 실제 LLM에 돌려 허용 범주를 고른 비율이 80% 이상 | 수동 실행, 결과를 README에 기록 |
| 16 | 완료한 항목을 대상으로 한 행동, 대상 4개 이상인 행동은 거부된다. 적용 후 `check_schedule` 위반이 생기면 되돌리고 `no_action`으로 기록한다 | 테스트 |
| 17 | 실행할 때마다 결정 1건이 `time`, `observation`, `action`, `targets`, `reason`, `changes`(이전 값 포함)와 함께 저장되고 `/log`에 보인다. 본인 채점 5건 이상이 `eval/human-grading.md`에 있다 | 테스트 + 문서 |
| 18 | Flask 테스트 클라이언트로 6단계 흐름이 끝까지 200 응답으로 진행된다. 실제 브라우저로도 같은 흐름을 직접 수행한다. LLM 오류 시에도 500이 아닌 안내 화면이 나온다 | 테스트 + 브라우저 |

## 2. 만들 파일

| 파일 | 내용 |
|---|---|
| `jarvis/scope.py` | 문서에서 주제 추출, 응답 검증 |
| `jarvis/scheduler.py` | 입력 검증, 일정 생성, 제약 검사 |
| `jarvis/agent.py` | 관찰, 행동 선택, 행동 적용, 결정 기록 |
| `jarvis/web/app.py`, `jarvis/web/templates/*.html` | Flask 화면 |
| `jarvis/models.py` (수정) | `Task`에 `hours`, `evidence`, `completed_on` 추가, `State`에 `study`(마감일·하루 시간)와 `decisions` 추가. 기존 JSON도 그대로 읽힌다 |
| `tests/test_scope.py`, `test_scheduler.py`, `test_agent.py`, `test_web.py`, `test_models_p2.py` | 세션 2에서 작성 |
| `eval/docs/*.md` (2개), `eval/answer_keys.json`, `eval/scenarios.json`, `eval/run_eval.py`, `eval/human-grading.md` | 세션 2에서 작성. 예시 문서는 직접 쓴 것만 |
| `requirements.txt` (수정) | `flask` 추가 |

## 3. 테스트가 부를 함수

```python
# jarvis/scope.py
@dataclass
class Topic:
    title: str
    hours: float | None      # None이면 needs_check
    difficulty: int          # 1~3
    evidence: str            # 원문에 있는 문장
    needs_check: bool = False

def parse_topics(raw: str, source: str) -> list[Topic]        # 형식 오류: PlannerError
def extract_topics(text: str, complete, retries: int = 1) -> list[Topic]  # 빈 입력: ValueError

# jarvis/scheduler.py
@dataclass
class Slot:
    day: date
    title: str
    hours: float
    kind: str                # "study" | "review"
    topic_index: int | None  # review면 None

class Infeasible(Exception):
    shortfall: float         # 부족한 시간

def validate_inputs(deadline: date | None, daily_hours: float, today: date) -> None
def build_schedule(topics: list[Topic], today: date, deadline: date,
                   daily_hours: float) -> list[Slot]
def check_schedule(slots: list[Slot], deadline: date, daily_hours: float) -> list[str]  # 위반 설명, 없으면 []

# jarvis/agent.py
ACTIONS = ("carry_over", "split", "reprioritize", "ask", "no_action")
MAX_CHANGES = 3

@dataclass
class Action:
    kind: str
    targets: list[int]       # Task id
    reason: str
    question: str = ""       # ask일 때만

def observe(state: State, today: date) -> dict          # overdue, remaining_days, remaining_hours, completion_rate, capacity_left
def parse_action(raw: str, state: State) -> Action      # 위반: PlannerError
def decide(obs: dict, state: State, complete, retries: int = 1) -> Action  # 실패 시 no_action
def apply_action(state: State, action: Action, today: date) -> list[dict]  # 변경 목록(before/after), 위반 시 되돌림
def run_agent(state: State, today: date, complete) -> dict  # 결정 1건을 state.decisions에 추가하고 반환

# jarvis/web/app.py
def create_app(data_path: Path, complete=None, today_fn=date.today) -> Flask
```

화면 경로: `GET /`(입력), `POST /scope`, `GET /topics`, `POST /topics/confirm`, `GET /plan`, `POST /done/<id>`, `POST /agent/run`, `GET /log`.

## 4. 설계 메모
- 일정 배치는 코드가 한다. 오늘부터 마감 이틀 전까지를 공부일, 마감 전날을 복습일로 둔다. 하루 시간보다 긴 주제는 여러 날로 나눈다.
- 테스트는 모두 가짜 `complete` 함수를 쓴다. 실제 LLM은 `eval/run_eval.py`와 화면 수동 확인에서만 부른다.
- 에이전트는 `complete_task`, XP, 포인트를 건드리지 않는다. `apply_action`은 `Task`의 `due`, `hours`, 순서만 바꾼다.
- 범위 밖: PDF·파일 업로드, 3회 반복 일치율, 로그인, 배포, 다중 사용자.

## 5. 추가 계획: 공부 자료와 확인 문제 (L1~L9, 12/21)

순서는 처음과 같다: 이 계획 커밋 → 별도 세션에서 테스트와 평가 작성(구현 전이라 실패해야 함) → 구현(새 테스트와 기존 171개 모두 통과).

기존 시험 `test_agent.py`는 `ACTIONS`가 다섯 개인지 검사한다. 시험을 고치지 않기 위해 `ACTIONS`는 그대로 두고 `add_review`는 `STUDY_ACTIONS`에 따로 둔다. `parse_action`과 프롬프트는 `ALL_ACTIONS`를 쓴다.

### 인수 기준

| # | 인수 기준 | 확인 방법 |
|---|---|---|
| L1 | `parse_lesson`이 돌려주는 `Lesson`에 목표 2~5개, 설명, 예제, 문제 3~5개, 검색어 0~5개가 있다 | 테스트 |
| L2 | 개수 위반, 보기 수 ≠ 4, 중복 보기, 정답 번호 범위 밖, 빈 문자열, `http`가 들어간 응답은 `PlannerError`. `generate_lesson`은 1회 재시도 후 `PlannerError`. 화면 실패 시 상태 파일이 바뀌지 않는다 | 테스트 |
| L3 | 프롬프트에 주제, 근거 문장, 원문이 들어간다. 원문은 `/topics/confirm` 때 `state.study["source"]`에 저장된다(20,000자에서 자름) | 테스트 |
| L4 | 같은 주제 자료는 한 번만 생성된다(가짜 LLM 호출 수로 확인). "(k/n)"과 "보충 복습: " 항목은 같은 `lesson_key`. `force`일 때만 다시 만든다 | 테스트 |
| L5 | 제출 전 HTML에 정답 표시나 해설이 없다. `grade`가 문제별 결과와 점수를 돌려준다. 답을 안 고른 문제는 오답 | 테스트 |
| L6 | 점수 ≥ 0.6이면 `complete_task`와 같은 보상, 미만이면 미완료 + 점수 기록, `quiz_attempts` 증가. `/done`은 그대로 | 테스트 |
| L7 | `observe`에 `weak` 목록. `add_review`가 규칙대로 항목을 추가하고, 잘못된 대상은 `PlannerError`, 빈 날이 없으면 되돌린 뒤 `no_action` 기록 | 테스트 |
| L8 | `add_review` 결정이 `changes`(이전 값 `None`)와 함께 기록된다 | 테스트 |
| L9 | 테스트 클라이언트로 일정 → 공부 화면 → 자료 생성 → 제출 → 결과 흐름이 200. LLM 오류 시에도 500이 아니다. 브라우저로도 직접 수행 | 테스트 + 브라우저 |
| LE1 | 실제 LLM으로 예시 문서 2개에서 주제 3개씩, 자료 6개 생성: 형식 통과 6/6(재시도 포함), 링크 0개 | 수동 실행 |
| LE2 | 자료 5개를 본인이 채점(설명이 맞는가, 범위 안인가, 문제 정답과 해설이 맞는가): 세 항목 모두 "예"인 자료 4개 이상 | `eval/human-grading.md` |
| LE3 | 실제 LLM 시나리오: S6(약한 주제 + 빈 시간 있음) → `add_review`, S7(약한 주제 + 빈 시간 없음) → `ask`. 기존 S1~S5도 다시 돌려 허용 행동 유지 | 수동 실행 |

### 바꿀 파일
| 파일 | 내용 |
|---|---|
| `jarvis/lesson.py` (새 파일) | 자료 프롬프트, 응답 검증, 생성, 채점 |
| `jarvis/models.py` | `Task.quiz_score`, `Task.quiz_attempts`, `State.lessons`, `record_quiz`. 예전 JSON도 읽힌다 |
| `jarvis/agent.py` | `weak` 관찰, `add_review` 검증과 적용, 프롬프트 설명 |
| `jarvis/web/app.py`, `templates/study.html`, `plan.html` | 공부 화면, 경로 3개, 일정에 링크와 점수 |
| `tests/test_lesson.py`, `tests/test_study_web.py` | 별도 세션에서 작성 |
| `eval/run_lesson_eval.py`, `eval/scenarios_study.json` | 별도 세션에서 작성 (기존 평가 파일은 고치지 않음) |

### 테스트가 부를 함수
```python
# jarvis/lesson.py
PASS_SCORE = 0.6
MAX_SOURCE_CHARS = 20000

@dataclass
class Question:
    q: str
    choices: list[str]       # 4개
    answer: int              # 0~3
    explain: str

@dataclass
class Lesson:
    topic: str
    objectives: list[str]    # 2~5
    summary: str
    example: str
    quiz: list[Question]     # 3~5
    keywords: list[str]      # 0~5

def lesson_key(title: str) -> str          # "주제 (2/3)" → "주제", "보충 복습: 주제" → "주제"
def build_lesson_prompt(topic: str, evidence: str, source: str) -> str
def parse_lesson(raw: str, topic: str) -> Lesson                       # 위반: PlannerError
def generate_lesson(topic: str, evidence: str, source: str, complete, retries: int = 1) -> Lesson
def grade(lesson: Lesson, answers: list[int | None]) -> dict
    # {"correct": int, "total": int, "score": float(0~1), "passed": bool,
    #  "results": [{"chosen": int|None, "answer": int, "correct": bool, "explain": str}]}

# jarvis/models.py
Task.quiz_score: float | None = None
Task.quiz_attempts: int = 0
State.lessons: dict = {}                    # lesson_key -> asdict(Lesson)
def record_quiz(state: State, task_id: int, result: dict, today: date) -> dict
    # {"passed", "score", "reward": complete_task 결과 또는 None}. 이미 완료한 항목은 점수만 갱신

# jarvis/agent.py
ACTIONS = (...기존 5개 그대로...)
STUDY_ACTIONS = ("add_review",)
ALL_ACTIONS = ACTIONS + STUDY_ACTIONS
REVIEW_PREFIX = "보충 복습: "
# observe(...)["weak"] == [{"id": int, "title": str, "score": float}, ...]
```

LLM이 돌려줄 JSON 형식(`parse_lesson`의 입력, 코드블록이나 앞뒤 설명이 붙어도 JSON 객체를 찾아 읽음):
```json
{"objectives": ["...", "..."], "summary": "...", "example": "...",
 "quiz": [{"q": "...", "choices": ["...", "...", "...", "..."], "answer": 0, "explain": "..."}],
 "keywords": ["..."]}
```
`answer`는 0부터 센 보기 번호다. `keywords`는 없어도 된다(빈 목록).

세부 규칙:
- `grade`: `answers` 길이가 문제 수보다 짧으면 모자란 문제는 `None`(오답). `score = correct / total`, `passed = score >= PASS_SCORE`.
- `record_quiz`: 복습 항목(`kind="review"`)이나 없는 id는 각각 `ValueError`, `KeyError`. 미완료 항목은 통과 시 `complete_task`를 불러 그 결과를 `reward`로 돌려준다. 이미 완료한 항목은 점수와 시도 횟수만 갱신하고 `reward`는 `None`.
- `weak`: 미완료이고 복습 항목이 아니며 `quiz_score`가 있고 `PASS_SCORE` 미만인 계획 항목. 원소는 `{"id", "title", "score"}`.
- `add_review` 적용: 대상마다 `"보충 복습: " + lesson_key(제목)` 제목의 `kind="normal"` 항목을 만든다. 시간은 `min(원래 시간, max(0.5, 원래 시간/2를 0.25 단위로 반올림))`, 난이도·`goal_id`·근거 문장은 원래 항목과 같다. 날짜는 오늘부터 마감 이틀 전까지 중 그 시간이 들어가는 가장 이른 날이다. 변경 기록은 `{"id": 새 id, "before": None, "after": {...}}`.
- `add_review` 거부(`PlannerError`): 대상이 없음, 4개 이상, 완료·복습 항목, `weak`에 없는 항목, 같은 제목의 미완료 보충 복습 항목이 이미 있음.

화면 경로: `GET /study/<id>`, `POST /study/<id>/generate`(폼 `force=1`이면 다시 만들기), `POST /study/<id>/quiz`(폼 `q0`, `q1`, ... = 고른 보기 번호). 복습 항목의 공부 화면은 앞 주제들의 공부 화면 링크를 보여 준다.

### 설계 메모
- 자료 생성은 사용자가 버튼을 눌렀을 때만 한다(일정을 만들 때 한꺼번에 만들지 않음). LLM 호출 수와 비용을 줄이기 위해서다.
- 정답은 서버에만 있다. 채점은 `grade`가 하고 LLM은 채점에 쓰지 않는다.
- 검색어만 주고 링크는 받지 않는다. LLM이 없는 주소를 만들어 낼 수 있어서다.
- 범위 밖: 서술형 문제, 진단 퀴즈, 문제 자동 난이도 조절, 자료 PDF 내보내기.

## 6. 추가 계획: 여러 일정 동시 진행 (M1~M8, 12/21)

순서는 앞과 같다: 이 계획 커밋(브랜치 `multi-plan`) → 별도 세션에서 테스트와 평가 작성(구현 전이라 실패해야 함) → 구현(새 테스트와 기존 277개 모두 통과) → 실제 LLM 평가와 브라우저 확인 → 검증이 끝나면 `main`에 합친다. 제출본(`main`)은 그 전까지 바뀌지 않는다.

기존 시험은 `state.study`(`deadline`, `daily_hours`, `goal_id`, `source`)가 일정 하나라고 가정한다. 시험을 고치지 않기 위해 `study`는 그대로 두고 뜻을 이렇게 정한다: `study["daily_hours"]`는 모든 일정이 나눠 쓰는 하루 시간이고, 나머지 키는 가장 최근에 만든 일정을 가리킨다. 일정 목록은 새 필드 `state.plans`에 둔다.

### 인수 기준

| # | 인수 기준 | 확인 방법 |
|---|---|---|
| M1 | `State.plans`가 저장·로드된다. `plans`가 없고 `study`에 마감일이 있는 예전 JSON은 `models.plans(state)`가 일정 1개로 돌려준다 | 테스트 |
| M2 | `/topics/confirm`을 두 번 하면 일정 2개, 첫 일정 항목의 `id`, `due`, `hours`, `done`이 그대로다. 새 항목의 `goal_id`는 새 목표 | 테스트 |
| M3 | `build_schedule(..., used=)`가 `used`를 뺀 남은 시간에만 배치한다. 두 번째 확정 뒤 날짜별 합계(모든 일정) ≤ 하루 시간. 남은 시간이 모자라면 `Infeasible`(부족 시간), 화면은 400과 부족 시간, 상태 파일 그대로. 복습일에 남은 시간이 없으면 `Infeasible` | 테스트 |
| M4 | 다른 하루 시간으로 확정하면 `study["daily_hours"]`가 바뀐다. 기존 미완료 항목이 새 값을 넘는 날이 있으면 400, 그 날짜가 메시지에 있고 상태 파일 그대로 | 테스트 |
| M5 | `POST /plans/<goal_id>/end`가 그 일정의 미완료 항목과 `plans` 원소를 지운다. 완료 항목, XP, 포인트, 다른 일정 항목은 그대로. 없는 일정은 한글 오류(500 아님) | 테스트 |
| M6 | `observe(...)["plans"]`. 대상 항목 일정의 마감일 뒤로 옮기는 이월·쪼개기·보충 복습은 없다(되돌림). 재조정 뒤 모든 일정에서 항목 < 자기 마감일, 일정마다 복습일, 날짜별 합계(모든 일정) ≤ 하루 시간 | 테스트 |
| M7 | 일정 2개일 때 `/plan`에 두 제목, 마감일, 끝내기 폼, 항목별 일정 표시. `/plan?plan=<goal_id>`는 그 일정 항목만. 공부 자료 프롬프트에 그 항목 일정의 원문이 들어간다 | 테스트 + 브라우저 |
| M8 | 기존 테스트 277개 수정 없이 통과 | 테스트 |
| ME1 | 실제 LLM: S8(일정 2개, 마감이 가까운 일정 A에 밀린 항목, A 마감 전에 빈 날 있음) → `carry_over`, S9(일정 2개, A에 밀린 항목, A 마감 전에 빈 시간 없음) → `ask`. 각 3회 중 5/6 이상. 기존 S1~S7도 다시 돌려 80% 이상 유지 | 수동 실행 |

### 바꿀 파일
| 파일 | 내용 |
|---|---|
| `jarvis/models.py` | `State.plans`, `plans(state)`, `plan_of(state, task)`, `end_plan(state, goal_id)` |
| `jarvis/scheduler.py` | `build_schedule`의 `used` 인자, `used_hours(tasks, today)` |
| `jarvis/agent.py` | 모든 일정 항목 관찰, `plans` 요약, 항목별 마감일, 일정별 제약 검사, 프롬프트에 일정 표시 |
| `jarvis/web/app.py`, `templates/plan.html`, `index.html` | 확정 시 일정 추가, 하루 시간 변경 검사, 끝내기 경로, 일정 요약·표시·필터, 자료 원문을 항목 일정에서 |
| `tests/test_multi_plan.py`, `tests/test_multi_plan_web.py` | 별도 세션에서 작성 |
| `eval/scenarios_multi.json` | 별도 세션에서 작성 (S8, S9. 기존 평가 파일은 고치지 않음) |

### 테스트가 부를 함수
```python
# jarvis/models.py
State.plans: list[dict] = []     # [{"goal_id": int, "title": str, "deadline": ISO, "source": str}]
def plans(state: State) -> list[dict]
    # state.plans가 있으면 그대로. 없고 state.study에 deadline이 있으면
    # [{"goal_id": study.get("goal_id"), "title": 그 목표 제목 또는 "공부 범위",
    #   "deadline": study["deadline"], "source": study.get("source", "")}]. 둘 다 없으면 []
def plan_of(state: State, task: Task) -> dict | None   # task.goal_id가 같은 일정. 일정이 1개면 그 일정
def end_plan(state: State, goal_id: int) -> int        # 지운 미완료 항목 수. 없는 일정은 KeyError

# jarvis/scheduler.py
def used_hours(tasks: list[Task], today: date) -> dict[date, float]   # 미완료이고 due >= today인 항목의 날짜별 시간 합
def build_schedule(topics, today, deadline, daily_hours, used: dict[date, float] | None = None) -> list[Slot]
    # 날마다 쓸 수 있는 시간 = daily_hours - used.get(day, 0). 복습 Slot 시간 = 마감 전날 남은 시간
    # used가 None이면 지금과 똑같다

# jarvis/agent.py
# plan_tasks(state): 모든 일정의 항목 (일정이 1개면 지금과 같음)
# observe(...)["plans"] == [{"goal_id": int, "title": str, "deadline": ISO, "remaining_days": int,
#                            "open_hours": float, "completion_rate": float}, ...]
```

화면 경로: `POST /plans/<goal_id>/end`(끝낸 뒤 `/plan`으로), `GET /plan?plan=<goal_id>`(그 일정 항목만).

세부 규칙:
- 확정: 기존 일정이 있으면 `plans(state)` 목록을 `state.plans`에 옮기고 새 일정을 덧붙인다. `study`는 새 일정의 `deadline`, `goal_id`, `source`와 새 `daily_hours`로 바뀐다.
- `used`는 확정 시점의 기존 미완료 항목(`due >= today`)으로 계산한다. 이미 밀린 항목은 `used`에 들어가지 않는다(재조정이 다룬다).
- 에이전트의 날짜 계산은 대상 항목의 `plan_of(...)["deadline"]`을 쓴다. 하루 시간은 `study["daily_hours"]` 하나다.
- 일정별 제약(`_violations`): 일정마다 자기 항목이 자기 마감일 전에 있고 복습 항목이 마감일 전에 1개 이상. 날짜별 합계는 모든 미완료 항목으로 계산.
- 프롬프트: 항목 줄에 일정 제목을 붙이고, 일정 요약 목록을 보여 준다. 규칙에 "항목은 자기 일정의 마감일 전에만 옮길 수 있다"를 더한다.

### 설계 메모
- 하루 시간을 일정마다 따로 두지 않은 이유: 사용자의 하루는 하나라서, 따로 두면 합친 분량이 실제 가능한 시간을 넘어도 막을 수 없다(12/21 사용자 결정).
- 일정을 끝내도 완료 기록과 보상은 남긴다. 보상은 에이전트와 일정 관리가 건드리지 않는다는 기존 제약을 지킨다.
- 범위 밖: 일정 사이 우선순위 수동 지정, 일정 이름 바꾸기, 끝낸 일정 되살리기.

## 7. 추가 계획: 하루 시간은 권장값 (H1~H8, 12/21)

순서는 앞과 같다: 이 계획 커밋(브랜치 `soft-hours`) → 별도 세션에서 테스트와 평가 작성·수정(구현 전이라 새 테스트는 실패해야 함) → 구현 → 실제 LLM 평가와 브라우저 확인 → 사용자 확인 뒤 `main`에 합친다.

`study["daily_hours"]`는 이름을 그대로 두고 뜻만 "권장 시간"으로 바꾼다(저장 파일 호환). 새 상수 `scheduler.MAX_DAY_HOURS = 24`, `scheduler.HOURS_STEP = 0.25`.

### 인수 기준

| # | 인수 기준 | 확인 방법 |
|---|---|---|
| H1 | 입력 화면과 일정 화면에 "권장"이 보인다. 0 이하, 24 초과는 지금처럼 400 | 테스트 |
| H2 | 권장 시간 안에 들어가면 `build_schedule` 결과가 지금과 같다. 넘으면 `Infeasible` 없이 모든 주제 시간이 배치되고, 날짜별 합계(used 포함)의 최댓값이 `level(...)`과 같고, 그 값은 권장 시간 + 0.25의 배수이며 0.25 낮추면 모자란다. 24시간으로도 모자라거나 공부일이 없으면 `Infeasible` | 테스트 |
| H3 | 복습 Slot 시간 = 권장 − used(마감 전날), 1보다 작으면 min(1, 권장) | 테스트 |
| H4 | 기존 항목이 새 권장 시간을 넘는 날이 있어도 확정이 200, `study["daily_hours"]`가 새 값 | 테스트 |
| H5 | `/plan`의 넘는 날에 "권장 +N시간"(N은 `%g`). 넘는 날이 없으면 그 표시가 없다. 넘는 일정 확정 메시지에 넘는 날 수 | 테스트 + 브라우저 |
| H6 | 권장 안에 빈 날이 있으면 이월·쪼개기·보충 복습 결과가 지금과 같다. 없으면 자기 마감 전 공부일에 배치되고(되돌리지 않음), 그 결과 가장 많이 찬 날 = 들어가는 가장 낮은 높이. 마감일·복습일·24시간 위반은 되돌림 | 테스트 |
| H7 | `observe(...)["over_days"]`, `observe(...)["over_needed"]`, 결정 기록의 `"over_days"` | 테스트 |
| H8 | 고친 기존 테스트 목록이 커밋 메시지에 있고, 나머지 기존 테스트는 수정 없이 통과 | 테스트 |
| HE1 | 실제 LLM: S10(밀린 항목을 옮기면 권장을 절반 미만으로 넘음) → `carry_over` 또는 `split`, S11(절반 이상 넘음) → `ask`. 각 3회 중 5/6 이상. S1~S9도 다시 돌려 80% 이상(허용 행동이 바뀐 시나리오는 테스트 세션이 근거와 함께 고침) | 수동 실행 |

### 바꿀 파일
| 파일 | 내용 |
|---|---|
| `jarvis/scheduler.py` | `level`, `over_days`, 넘는 배치, 복습 시간, `check_schedule`은 24시간만 검사 |
| `jarvis/agent.py` | 높이를 올려 가며 배치, `_violations`는 24시간 상한, 관찰 `over_days`·`over_needed`, 프롬프트 규칙, 결정 기록 `over_days` |
| `jarvis/web/app.py`, `templates/index.html`, `topics.html`, `plan.html` | 권장 문구, 확정 시 거부 없애기와 넘는 날 메시지, 날짜별 넘는 표시 |
| 테스트·평가 | 별도 세션: 새 `tests/test_soft_hours.py`(+웹), 아래 목록의 기존 테스트 수정, `eval/scenarios_soft.json`(S10, S11) |

### 테스트가 부를 함수
```python
# jarvis/scheduler.py
MAX_DAY_HOURS = 24
HOURS_STEP = 0.25
def level(topic_hours: float, days: list[date], daily_hours: float,
          used: dict[date, float] | None = None) -> float
    # 권장 안에 들어가면 daily_hours. 아니면 daily_hours + k*HOURS_STEP(k>=1) 중
    # sum(max(0, L - used[d]) for d in days) >= topic_hours인 가장 작은 L.
    # L > MAX_DAY_HOURS이거나 days가 비어 있으면 Infeasible
def over_days(load: dict, daily_hours: float) -> dict           # {날짜: 넘는 시간} (넘는 날만, 키는 load의 키 그대로)
def build_schedule(topics, today, deadline, daily_hours, used=None) -> list[Slot]
    # 날마다 채우는 한도 = level(...) - used[d]. 앞 날부터 채우는 순서는 지금과 같다
def check_schedule(slots, deadline, daily_hours) -> list[str]   # 하루 합계는 MAX_DAY_HOURS만 검사

# jarvis/agent.py
# observe(...)["over_days"]   == [{"date": ISO, "hours": float, "over": float}, ...]   오늘 이후, 날짜순
# observe(...)["over_needed"] == [{"id": int, "title": str, "over": float}, ...]
#     밀린 항목 중 carry_fits에 없는 것: 자기 마감 전 공부일에 통째로 옮길 때 가장 덜 넘는 날의 (합계 - 권장)
# run_agent(...)["over_days"]  결정 뒤 넘는 날 (observe와 같은 형식)
```

세부 규칙:
- 넘는 배치의 순서: 주제 순서대로 앞 날부터 채우되 날마다 한도는 `level - used[d]`. 그래서 마지막 공부일만 덜 찰 수 있다.
- 에이전트의 높이 찾기: `daily`, `daily+0.25`, … `24`까지 차례로 기존 계산(`_carry_day`, `_split_pieces`, `_review_day`)을 그 높이로 돌려 처음 성공하는 높이를 쓴다.
- 프롬프트: "하루 권장 시간"으로 바꾸고 규칙 추가 — "권장 시간 안에 넣을 수 없으면 over_needed를 본다. 넘는 시간이 권장 시간의 절반보다 작으면 이월이나 쪼개기를 골라도 되고, 절반 이상이면 ask로 묻는다."
- 확정 메시지: 넘는 날이 있으면 "권장 시간보다 많은 날 N일(최대 +X시간)".

### 고칠 기존 테스트 (H8, 테스트 세션이 결정)
`test_scheduler.py`의 `test_daily_total_never_exceeds_daily_hours`, `test_built_schedule_passes_check_schedule`, `test_not_enough_time_raises_infeasible_with_shortfall`, `test_web.py`의 `test_infeasible_plan_shows_shortfall_and_saves_nothing`, `test_multi_plan.py`의 부족·복습일 없음·되돌림(시간 부족 원인) 테스트와 `RUNS`의 no_room 경우, `test_multi_plan_web.py`의 400 세 개, `test_agent.py`·`test_lesson.py`의 시간 부족으로 되돌리는 테스트. 마감일을 넘겨서 되돌리는 테스트는 그대로 유효하다.

### 설계 메모
- 넘는 시간을 고르게 나눈 이유: 한 날에 몰리면 그날을 못 지켜 다시 밀린다(12/21 사용자 결정).
- 24시간 상한은 남긴다: 넘는 날 표시만 있으면 물리적으로 불가능한 일정도 만들어진다.
- 에이전트가 넘길 수 있게 하면 "시간이 없어 질문"이 줄어든다. 너무 많이 넘는 경우를 사용자에게 묻도록 `over_needed`와 절반 기준을 둔다.
- 범위 밖: 요일별 다른 권장 시간, 날짜별 가능 시간 직접 입력.

## 8. 추가 계획: PDF 입력 (P1~P7, 12/21)

순서는 앞과 같다: 이 계획 커밋(브랜치 `pdf-input`) → 별도 세션에서 테스트 작성(구현 전이라 새 테스트는 실패해야 함) → 구현 → 실제 PDF로 브라우저 확인 → 사용자 확인 뒤 `main`에 합친다.

사용자 결정(12/21): PDF에서 뽑은 글자는 바로 주제 추출에 쓰지 않고 **범위 입력 칸에 채워** 사용자가 확인·수정한 뒤 "주제 뽑기"를 누른다. 라이브러리는 **pypdf**(순수 Python, `requirements.txt`에 추가). 스캔본(그림만 있는 PDF)의 글자 인식(OCR)은 하지 않는다.

### 인수 기준

| # | 인수 기준 | 확인 방법 |
|---|---|---|
| P1 | 입력 화면의 같은 폼 안에 PDF 파일 칸(`name="pdf"`, `accept=".pdf,application/pdf"`)과 "PDF에서 글자 가져오기" 버튼(`formaction`=`/scope/pdf`, `formenctype="multipart/form-data"`)이 있다 | 테스트 + 브라우저 |
| P2 | 글자가 있는 PDF를 `/scope/pdf`로 올리면 200, 범위 입력 칸에 뽑은 글자가 들어 있고, 함께 보낸 마감일·권장 시간이 칸에 그대로 남는다. "N쪽에서 M자를 읽었습니다" 안내가 보인다. 초안·상태 파일은 만들어지지 않고 LLM은 호출되지 않는다 | 테스트 |
| P3 | `extract_pdf_text`: 쪽 순서대로 이어 붙이고 쪽 사이는 빈 줄 하나, 줄 끝 공백 제거, 연속 빈 줄은 하나로, 앞뒤 공백 제거. 반환값은 `(글자, 쪽 수)` | 테스트 |
| P4 | 거부: 파일 없음·빈 파일, PDF가 아님(첫 바이트가 `%PDF-`가 아님), 암호가 걸림, 깨진 PDF, 글자가 없음(스캔본), 100쪽 초과. 모두 400, 한글 이유, 입력한 글자·마감일·권장 시간 유지, 저장 없음. 글자 없음은 "스캔한 PDF" 안내를 포함 | 테스트 |
| P5 | 10MB를 넘는 업로드는 413 대신 입력 화면에 한글 이유("10MB 이하")를 보여 준다(상태 코드 413 유지, 서버 오류 아님) | 테스트 |
| P6 | 채워진 글자로 "주제 뽑기"를 누르면 지금과 같은 흐름이다(가짜 LLM으로 `/scope` → `/topics` 302) | 테스트 |
| P7 | 기존 테스트는 수정 없이 통과. 한글 PDF(실제 수업 자료) 한 개로 브라우저에서 P1→P2→주제 뽑기까지 확인 | 테스트 + 브라우저 |
| P8 | (12/23 추가, 브라우저 확인에서 발견) 근거 문장 검사는 공백·줄바꿈을 **모두 빼고** 비교한다: `re.sub(r"\s+", "", evidence)`가 `re.sub(r"\s+", "", 문서)`에 들어 있으면 남긴다. PDF에서 단어 중간에 줄이 바뀐 문장(`실제 프\n로젝트`)도 LLM이 붙여 쓴 근거(`실제 프로젝트`)와 맞는다. 글자가 하나라도 다르면 지금처럼 버린다. 저장되는 `evidence`는 LLM이 쓴 그대로 | 테스트 + 실제 PDF |

### 바꿀 파일
| 파일 | 내용 |
|---|---|
| `jarvis/pdf_text.py` (새 파일) | `extract_pdf_text`, `PdfError`, 상수 |
| `jarvis/web/app.py` | `POST /scope/pdf`, `MAX_CONTENT_LENGTH`, 413 처리 |
| `jarvis/scope.py` | P8: 근거 문장 비교에서 공백을 모두 뺀다 |
| `jarvis/web/templates/index.html` | 파일 칸과 버튼, 안내 문구 ("붙여넣거나 PDF에서 가져오기") |
| `requirements.txt` | `pypdf` |
| 테스트 | 별도 세션: 새 `tests/test_pdf_text.py`, `tests/test_pdf_web.py`. 테스트용 PDF는 테스트 안에서 만든다(pypdf `PdfWriter`의 빈 쪽·암호, 또는 직접 쓴 작은 PDF 바이트). 큰 파일이나 저작권 있는 PDF는 커밋하지 않는다 |

### 테스트가 부를 함수
```python
# jarvis/pdf_text.py
MAX_PDF_BYTES = 10 * 1024 * 1024
MAX_PDF_PAGES = 100
class PdfError(ValueError): ...           # str(e)는 화면에 그대로 보여 줄 한글 문장
def extract_pdf_text(data: bytes) -> tuple[str, int]
    # (정리한 글자, 쪽 수). 빈 데이터, %PDF- 아님, 암호, 깨짐, 쪽 수 초과, 글자 없음이면 PdfError

# jarvis/web/app.py
# POST /scope/pdf   form: pdf(파일), text, deadline, daily_hours
#   성공: 200, index.html, form["text"] = 뽑은 글자, 안내 "N쪽에서 M자를 읽었습니다. 확인하고 고친 뒤 '주제 뽑기'를 누르세요."
#   실패: 400 (PdfError), 413 (크기 초과), form은 보낸 값 그대로
# app.config["MAX_CONTENT_LENGTH"] == MAX_PDF_BYTES + 여유 1MB (폼 글자 몫)
```

세부 규칙:
- 글자 수 M은 정리한 뒤의 `len(text)`. 쪽 수 N은 PDF 전체 쪽 수.
- 정리한 글자가 공백뿐이면 "글자를 읽을 수 없습니다. 스캔한 PDF(그림으로 된 PDF)는 지원하지 않습니다."
- 업로드한 PDF는 디스크에 저장하지 않는다(메모리에서 읽고 버림).

### 설계 메모
- 칸에 채우는 이유: PDF 글자 추출은 머리글·쪽 번호·깨진 줄바꿈이 섞이기 쉽다. 사용자가 범위 밖 내용을 지우고 넘기면 주제 추출이 정확해지고, 근거 문장 검사도 사용자가 본 글자 기준으로 동작한다.
- 같은 폼에 버튼 두 개(`formaction`)를 둔 이유: PDF를 가져와도 이미 입력한 마감일과 권장 시간이 남는다. 자바스크립트가 필요 없다.
- 범위 밖: 스캔본 OCR, `.txt`·`.docx` 업로드, 여러 파일 한 번에, 쪽 범위 고르기.