"""
모델 클라이언트 (LLM 어댑터) + 모델 라우팅 정책
------------------------------------
7층 문서의 "모델 라우팅" 항목:
  - 객체 분류 / 추출        -> 저가 모델
  - 설계 의도 추론           -> 고성능 모델

이 파일은 실제 LLM 호출을 감추는 어댑터다. 오늘은 API 키가 없는 로컬 데모라
MockModel(규칙 기반 시뮬레이터)을 기본으로 쓰고, 나중에 ClaudeModel로 교체하면
control_loop.py 나머지 코드는 한 줄도 안 바꿔도 되게 인터페이스를 맞춰뒀다.
"""
from __future__ import annotations
from typing import Protocol, Optional


class ModelRouter:
    """작업 성격에 따라 어떤 모델 등급을 쓸지 결정 (실제 라우팅은 배포시 연결)."""
    TASK_MODEL_MAP = {
        "OBJECT_CLASSIFICATION": "low-cost",     # 피처/객체 분류, 추출
        "HYPOTHESIS_GENERATION": "high-perf",    # 설계 의도 추론이 핵심이라 고성능 모델 권장
        "QUESTION_PHRASING": "low-cost",         # 이미 정해진 후보를 질문 문장으로 바꾸는 정도는 저가 모델로 충분
    }

    @classmethod
    def model_for(cls, task_type: str) -> str:
        return cls.TASK_MODEL_MAP.get(task_type, "high-perf")


class HypothesisModel(Protocol):
    def propose_hypothesis(self, feature: str, part_family: str, observation: dict) -> Optional[dict]:
        ...


class MockModel:
    """
    실제 LLM 없이 하네스 전체 흐름(관측->가설->도구호출->자기반증->판정->분기)을
    오늘 바로 실행/검증하기 위한 결정론적 시뮬레이터.
    나중에 진짜 Claude 호출로 바꿀 때는 이 클래스만 교체하면 된다 (ClaudeModel 예시는 하단 주석 참고).
    """

    # feature -> (statement 템플릿, rule_type, tolerance_type, expected_value)
    KNOWN_PATTERNS = {
        "bearing_seat_face": (
            "베어링 안착면은 축선 대비 직각도 {value} 이하",
            "TOLERANCE", "PERPENDICULARITY", 0.01,
        ),
        "seal_groove": (
            "실링 그루브 면 평면도는 {value} 이하로 강화 (기존 승인 RULE-0088의 0.05보다 엄격)",
            "TOLERANCE", "FLATNESS", 0.03,  # 실제 도면 실측값과는 일치하지만 승인 Rule(0.05)과는 충돌하도록 설계
        ),
    }

    def propose_hypothesis(self, feature: str, part_family: str, observation: dict) -> Optional[dict]:
        pattern = self.KNOWN_PATTERNS.get(feature)
        if not pattern:
            return None
        statement_tmpl, rule_type, tolerance_type, expected_value = pattern
        return {
            "feature": feature,
            "part_family": part_family,
            "statement": statement_tmpl.format(value=expected_value),
            "rule_type": rule_type,
            "tolerance_type": tolerance_type,
            "expected_value": expected_value,
        }


# ---------------------------------------------------------------------------
# 실제 LLM 연결 예시 (참고용, 미실행) — API 키가 생기면 이 클래스를 완성해서
# control_loop.py 의 model = MockModel() 한 줄만 model = ClaudeModel() 로 바꾸면 됨.
# ---------------------------------------------------------------------------
# class ClaudeModel:
#     def __init__(self, api_key: str, model_name: str = "claude-...-latest"):
#         import anthropic
#         self.client = anthropic.Anthropic(api_key=api_key)
#         self.model_name = model_name
#
#     def propose_hypothesis(self, feature: str, part_family: str, observation: dict) -> Optional[dict]:
#         # observation(2층에서 조립한 컨텍스트 서브셋)을 프롬프트에 넣고
#         # RuleCandidate 스키마를 tool-use/JSON 강제 출력으로 요청한다.
#         ...
