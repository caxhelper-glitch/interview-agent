"""
1층. 출력 계약 (Output Contract)
------------------------------------
모델이 자연어로 답하게 두지 않고 스키마를 강제한다.
evidence를 필수 필드로 두고, 비어 있으면 파싱 단계(pydantic validation)에서 거부한다.
"증거 없는 결론 금지" 원칙이 프롬프트 훈계가 아니라 스키마 제약이 되도록 한다.
"""
from __future__ import annotations
from enum import Enum
from typing import List, Optional
from pydantic import BaseModel, Field, field_validator, ValidationError


class RuleType(str, Enum):
    """rule_type 열거값. 필요시 여기만 확장한다."""
    TOLERANCE = "TOLERANCE"           # 공차/GD&T
    DIMENSION = "DIMENSION"           # 치수 기입 방식
    VIEW = "VIEW"                     # 뷰 구성/배치
    NOTE = "NOTE"                     # 주기/표기
    SHEETMETAL = "SHEETMETAL"         # 판금 고유 지시
    SHEET = "SHEET"                   # 시트/축척/난이도


class Evidence(BaseModel):
    drawing_id: str
    object_id: str


class RuleCandidate(BaseModel):
    rule_candidate_id: str
    part_family: str
    statement: str
    rule_type: RuleType
    evidence: List[Evidence] = Field(..., min_length=1)  # 필수, 최소 1건 -> 빈 리스트 자체를 스키마 레벨에서 거부
    confidence: float = Field(..., ge=0.0, le=1.0)
    conflicts_with: List[str] = Field(default_factory=list)

    @field_validator("statement")
    @classmethod
    def statement_not_empty(cls, v: str) -> str:
        if not v or not v.strip():
            raise ValueError("statement는 비어 있을 수 없다")
        return v


class SchemaViolationPolicy:
    """
    ### 정의해야 할 것 중 '스키마 위반 시 처리 정책'
    - 최초 위반: 실패 사유를 담아 재시도 큐로 반환 (같은 프롬프트 반복 X, 실패 사유를 컨텍스트에 주입해 재시도 — 6층 참조)
    - 동일 hypothesis 재시도 3회 초과: 폐기하고 Rejection Ledger에 SCHEMA_VIOLATION으로 기록
    """
    MAX_RETRY = 3

    @staticmethod
    def try_parse(raw: dict) -> tuple[Optional[RuleCandidate], Optional[str]]:
        """raw dict -> (RuleCandidate 또는 None, 실패사유 문자열 또는 None)"""
        try:
            return RuleCandidate(**raw), None
        except ValidationError as e:
            return None, e.errors(include_url=False).__repr__()


# confidence 산출 기준 (mock_model에서 사용하는 단순 휴리스틱 — 실제 배포시 모델 자체 self-eval로 대체)
# supporting_evidence 수, counterexample 수를 이용한 예시 산식:
#   confidence = supporting / (supporting + 2*counterexamples)  (반증에 더 큰 페널티)
def compute_confidence(supporting: int, counterexamples: int) -> float:
    if supporting == 0:
        return 0.0
    val = supporting / (supporting + 2 * counterexamples)
    return round(min(max(val, 0.0), 1.0), 3)


if __name__ == "__main__":
    # 최소 자체 테스트: evidence 빈 값이면 반드시 거부되는지 확인
    bad = {
        "rule_candidate_id": "RC-TEST",
        "part_family": "SPINDLE_HOUSING",
        "statement": "테스트",
        "rule_type": "TOLERANCE",
        "evidence": [],
        "confidence": 0.9,
    }
    cand, err = SchemaViolationPolicy.try_parse(bad)
    assert cand is None and err is not None, "evidence 빈 리스트는 반드시 거부되어야 한다"
    print("OK: evidence 없는 candidate는 거부됨 ->", err[:120], "...")
