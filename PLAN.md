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
