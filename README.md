# Interview Agent 프로토타입 (EKP 하네스 7층 구조 기반)

김상태님이 공유해주신 "AI 에이전트 하네스 방법론" 요건정의 초안의 7개 층을 그대로 파일 단위로 매핑해서 만든 실행 가능한 프로토타입입니다. 실제 CATIA/도면 데이터 없이도 구조와 흐름을 오늘 바로 검증할 수 있도록, SPINDLE_HOUSING 부품군의 가상(mock) semantic 데이터로 end-to-end 데모가 돌아갑니다.

## 실행 방법

```bash
pip install pydantic --break-system-packages   # 이미 설치돼 있으면 생략
python3 run_demo.py
```

## 파일 ↔ 하네스 층 매핑

| 파일 | 층 | 내용 |
|---|---|---|
| `schema.py` | 1층 출력 계약 | `RuleCandidate` 스키마(pydantic), evidence 필수, `SchemaViolationPolicy` |
| `data/semantic_drawings.json` 등 + `control_loop.assemble_observation()` | 2층 관측 표현 | 항상/조건부/요청시 넣을 컨텍스트 조립 규칙(최소 구현) |
| `tools.py` | 3층 도구 층 | 7개 도구, 좌표는 반환만 하고 입력받지 않는 원칙 적용 |
| `control_loop.py` | 4층 제어 루프 | 관측→가설→증거수집→자기반증→확신도판정→분기, 예산/종료조건 상수 |
| `memory.py` | 5층 메모리 3계층 | 세션 스크래치패드 / Part Family 지식 / 전사 Rule Base + 반려 원장(Rejection Ledger) |
| `verifier.py` | 6층 검증 & 복구 | 스키마/참조무결성/일관성 3단 검증, 실패 사유를 재시도 컨텍스트로 반환 |
| `supervisor.py` | 7층 감독 & 게이트 | 정체 감지(3회 연속 반려 등), 예외 질문 라우팅, **HITL 게이트**(사람이 명시적으로 승인해야만 Knowledge로 승격) |
| `model_client.py` | 모델 라우팅 + 모델 어댑터 | `MockModel`(오늘 데모용) / 실제 Claude 연동 자리(`ClaudeModel` 주석 스텁), 작업유형별 모델 등급 매핑 |
| `run_demo.py` | 데모 실행 | 3개 feature(bearing_seat_face, seal_groove, 미등록 feature)로 한 세션 시뮬레이션 |

## 오늘 데모가 실제로 보여주는 것

1. **bearing_seat_face**: D-001·D-014에서 지지 증거 2건을 찾았지만, D-022에서 반증(tolerance_value 0.02) 1건이 걸려 confidence가 0.5로 낮아짐 → "중간" 구간이라 `ask_engineer` 호출 → "수정" 응답 → 검증 통과 → **PENDING_HUMAN_APPROVAL** 상태로 대기 (자동 승인 안 됨) → 데모 마지막에 사람이 승인하는 별도 단계를 거쳐야 비로소 Knowledge Base에 들어감.
2. **seal_groove**: 증거는 확실(confidence 1.0)하지만 이미 승인된 RULE-0088(평면도 0.05)과 값이 달라 6층 일관성 검증에서 충돌 감지 → 즉시 거부가 아니라 **예외 확인 질문**으로 승격 → 시뮬레이션된 엔지니어가 예외/개정 모두 거부 → 반려 원장에 기록.
3. **(미등록 feature)**: 모델이 아예 가설을 못 내는 경우도 깨끗하게 처리되는지 확인용.

세션 종료 후 반려 원장 내용이 `data/rejection_ledger.json`에 남고, 다음 세션 시작 시 `assemble_observation()`이 이걸 자동으로 컨텍스트에 먼저 주입합니다 — 문서에서 강조한 "질문 최소화"의 핵심 메커니즘입니다.

## 지금은 가짜인 부분 (다음 단계에서 교체해야 할 것)

- **`model_client.MockModel`** — 규칙 기반 시뮬레이터입니다. 실제 Claude API 키가 생기면 `ClaudeModel` 스텁(파일 하단 주석)을 완성해서 `control_loop.py`의 `model = MockModel()` 한 줄만 바꾸면 나머지 코드는 그대로 씁니다.
- **`data/semantic_drawings.json`** — 지난번에 검토한 PDF evidence 추출 파이프라인(`extract_evidence.py`)이 여기로 이어질 자리입니다. 실제 도면 PDF/CATIA 데이터를 이 스키마(`drawing_id/views/objects`) 형태로만 변환해주면 `tools.py`는 수정 없이 그대로 동작합니다.
- **`tools.highlight()`** — 실제 도면 뷰어가 없어서 지금은 "뷰어에 보낼 커맨드"만 반환합니다. 뷰어 연동 시 이 함수 안에서 실제 API 호출로 바꾸면 됩니다.
- **`default_engineer_responder`** — 지금은 코드로 흉내낸 가짜 엔지니어입니다. 실제 인터뷰 UI(챗봇 화면)가 생기면 `ask_engineer` 도구의 `responder` 파라미터에 실제 사용자 입력을 연결하면 됩니다.

## 다음에 하면 좋은 것 (제안)

1. 내일 공유해주실 실제 Cover/샘플 도면으로 `data/semantic_drawings.json`을 실측 데이터로 교체
2. `model_client.ClaudeModel` 완성해서 진짜 LLM이 가설을 내도록 연결
3. 반려 원장이 세션을 거듭할수록 질문 수를 실제로 줄이는지 확인 (평가 하네스의 "질문 1개당 확보 Decision 수" 지표)
