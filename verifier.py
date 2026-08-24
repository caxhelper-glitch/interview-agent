"""
6층. 검증 & 복구 (Verifier / Recovery)
------------------------------------
모델 출력을 그대로 믿지 않는 층. 3단 검증.
  1. 스키마 검증        — 필드 누락 시 재시도
  2. 참조 무결성        — object_id가 실제 Semantic JSON에 존재하는가? 없으면 즉시 거부.
  3. 일관성 검증        — 승인된 Rule과 충돌하는가? 충돌 시 Candidate가 아니라
                          '예외 확인 질문'으로 라우팅한다 (거부가 아님).

재시도 규칙: 같은 프롬프트를 반복하지 않는다. 실패 사유를 컨텍스트에 넣어서 다시 돌린다
            (control_loop.py 의 retry_context 로 전달됨).
"""
from __future__ import annotations
from dataclasses import dataclass, field
from enum import Enum
from typing import Optional

import tools
from schema import RuleCandidate, SchemaViolationPolicy


class VerifyStatus(str, Enum):
    PASS = "PASS"
    RETRY = "RETRY"                         # 스키마 위반 -> 실패 사유와 함께 재시도
    REJECT_REFERENTIAL = "REJECT_REFERENTIAL"  # 존재하지 않는 object_id 참조 -> 즉시 거부
    ROUTE_TO_EXCEPTION_QUESTION = "ROUTE_TO_EXCEPTION_QUESTION"  # 승인 Rule과 충돌 -> 예외질문으로


@dataclass
class VerifyResult:
    status: VerifyStatus
    reason: str
    candidate: Optional[RuleCandidate] = None
    conflicting_rule_id: Optional[str] = None
    retry_context: str = ""  # 다음 재시도 프롬프트에 그대로 주입할 실패 사유


def verify(raw_candidate: dict) -> VerifyResult:
    # 1. 스키마 검증
    candidate, err = SchemaViolationPolicy.try_parse(raw_candidate)
    if candidate is None:
        return VerifyResult(
            status=VerifyStatus.RETRY,
            reason="스키마 위반",
            retry_context=f"[이전 시도 실패: 스키마 위반] {err}\n필드를 모두 채우고 evidence는 최소 1건 이상 포함해서 다시 생성하라.",
        )

    # 2. 참조 무결성 — evidence의 object_id가 실제 semantic JSON에 존재하는가
    missing = []
    for ev in candidate.evidence:
        detail = tools.get_object_detail(ev.object_id)
        if "error" in detail:
            missing.append(ev.object_id)
    if missing:
        return VerifyResult(
            status=VerifyStatus.REJECT_REFERENTIAL,
            reason=f"존재하지 않는 object_id 참조: {missing}",
            candidate=candidate,
        )

    # 3. 일관성 검증 — 같은 part_family의 승인된 Rule과 충돌하는가
    #    (동일 feature 로 보이는 statement 문자열 비교는 데모 단순화를 위한 근사치.
    #     실서비스에서는 feature/tolerance_type 등 구조화 필드로 비교해야 함)
    approved = tools.query_approved_rules(candidate.part_family)["data"]
    for rule in approved:
        if rule["rule_candidate_id"] in candidate.conflicts_with:
            return VerifyResult(
                status=VerifyStatus.ROUTE_TO_EXCEPTION_QUESTION,
                reason=f"승인된 {rule['rule_candidate_id']} 와 충돌 명시됨",
                candidate=candidate,
                conflicting_rule_id=rule["rule_candidate_id"],
            )

    return VerifyResult(status=VerifyStatus.PASS, reason="검증 통과", candidate=candidate)


if __name__ == "__main__":
    ok_case = {
        "rule_candidate_id": "RC-0142",
        "part_family": "SPINDLE_HOUSING",
        "statement": "베어링 안착면은 축선 대비 직각도 0.01 이하",
        "rule_type": "TOLERANCE",
        "evidence": [
            {"drawing_id": "D-001", "object_id": "GDT_0037"},
            {"drawing_id": "D-014", "object_id": "GDT_0009"},
        ],
        "confidence": 0.62,
        "conflicts_with": [],
    }
    print("PASS 케이스:", verify(ok_case).status)

    bad_ref = dict(ok_case, evidence=[{"drawing_id": "D-999", "object_id": "GDT_9999"}])
    print("참조무결성 실패 케이스:", verify(bad_ref).status)

    conflict_case = dict(ok_case, statement="실링 그루브 면 평면도는 0.10 이하로 완화",
                          conflicts_with=["RULE-0088"])
    print("충돌 케이스:", verify(conflict_case).status)
