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
