"""
7층. 감독 & 게이트 (Supervisor / Gate)
------------------------------------
### 정체 감지 트리거
- 같은 Feature 유형에서 3회 연속 반려 -> 가설 방향 전환
- 커버리지가 목표 대비 정체 -> 다른 Part Family / 도면으로 전환
- 이미 답한 질문의 변형이 재출현 -> 차단
- 승인 Rule과 충돌하는 Candidate 생성 -> 예외 질문으로 승격

### HITL 게이트
    Rule Candidate -> [엔지니어 승인] -> Knowledge
AI는 절대 이 게이트를 스스로 통과하지 못한다.
-> 이 파일의 promote_to_knowledge()는 human_approval=True 를 코드 밖(사람)이
   명시적으로 넘기지 않으면 무조건 거부한다. 이 값을 True로 하드코딩하는 순간
   HITL 게이트를 우회하는 것이므로, 이 파일 안에서는 절대 True를 만들지 않는다.
"""
from __future__ import annotations
from dataclasses import dataclass, field
from typing import Callable, List, Optional

import memory
import tools
from control_loop import HypothesisOutcome, COVERAGE_TARGET


@dataclass
class SessionReport:
    outcomes: List[HypothesisOutcome] = field(default_factory=list)
    consecutive_rejects_by_feature: dict = field(default_factory=dict)
    pivot_signals: List[str] = field(default_factory=list)

    def record(self, outcome: HypothesisOutcome):
        self.outcomes.append(outcome)
        if outcome.route == "DISCARDED":
            n = self.consecutive_rejects_by_feature.get(outcome.feature, 0) + 1
            self.consecutive_rejects_by_feature[outcome.feature] = n
            if n >= 3:
                self.pivot_signals.append(
                    f"[정체감지] feature='{outcome.feature}' 3회 연속 반려 -> 가설 방향 전환 필요"
                )
        else:
            self.consecutive_rejects_by_feature[outcome.feature] = 0

    def coverage(self) -> float:
        if not self.outcomes:
            return 0.0
        approved_like = [o for o in self.outcomes
                          if o.route in ("REGISTERED_PENDING_APPROVAL", "ENGINEER_CONFIRMED", "ENGINEER_MODIFIED")]
        return round(len(approved_like) / len(self.outcomes), 3)

    def coverage_stagnant(self) -> bool:
        return self.coverage() < COVERAGE_TARGET and len(self.outcomes) >= 3


def handle_exception_question(outcome: HypothesisOutcome, part_family: str,
                               engineer_responder: Callable) -> HypothesisOutcome:
    """승인 Rule과 충돌하는 Candidate -> 즉시 폐기가 아니라 '예외 확인 질문'으로 승격."""
    if outcome.route != "EXCEPTION_QUESTION" or outcome.candidate is None:
        return outcome
    question = (f"[{outcome.feature}] 기존 승인 Rule과 값이 다릅니다 ({outcome.detail}). "
                f"이번 건은 예외로 처리할까요, 아니면 기존 Rule을 개정할까요?")
    resp = tools.ask_engineer(question, choices=["예외", "Rule 개정", "아님"],
                               responder=engineer_responder)["data"]
    if resp["answer"] == "예외":
        outcome.candidate["conflicts_with"] = []  # 예외 처리되었으므로 충돌 해소
        memory.update_part_family_memory(part_family, new_exception=question)
        outcome.route = "ENGINEER_CONFIRMED_AS_EXCEPTION"
    elif resp["answer"] == "Rule 개정":
        outcome.route = "ROUTED_FOR_RULE_REVISION"
    else:
        memory.record_rejection(outcome.candidate["rule_candidate_id"], part_family,
                                 "ENGINEER_REJECTED_EXCEPTION", "예외/개정 모두 거부", rejected_by="engineer(demo)")
        outcome.route = "DISCARDED"
    return outcome


def promote_to_knowledge(outcome: HypothesisOutcome, *, human_approval: bool, approver: Optional[str] = None
                          ) -> str:
    """
    HITL 게이트 본체. human_approval이 True이고 approver가 명시된 경우에만 knowledge_base에 반영한다.
    이 함수를 파이프라인 안에서 자동으로 True를 넣어 호출하는 코드는 이 저장소 어디에도 없다 —
    반드시 사람이 검토 UI/승인 절차를 거쳐 별도로 호출해야 한다.
    """
    if outcome.candidate is None:
        return "NO_CANDIDATE"
    if not human_approval or not approver:
        return "PENDING_HUMAN_APPROVAL"
    memory.append_to_knowledge_base(outcome.candidate, approved_by=approver)
    memory.update_part_family_memory(outcome.candidate["part_family"],
                                      new_approved_id=outcome.candidate["rule_candidate_id"])
    return "PROMOTED_TO_KNOWLEDGE"
