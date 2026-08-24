"""
4층. 제어 루프 (Control Loop)
------------------------------------
1회 통과가 아니라 상태 기계로 돌린다.

  관측 -> 가설 수립 -> 증거 수집(도구 호출)
       -> 자기반증(find_counterexamples)
       -> 확신도 판정
          +- 높음 -> Rule Candidate 등록 (단, HITL 게이트 통과 전까지는 PENDING)
          +- 중간 -> ask_engineer (질문 1개)
          +- 낮음 -> 가설 폐기, 다른 Feature로

예산이 없으면 에이전트는 무한 탐색한다 -> 반드시 예산/종료조건을 강제한다.

2층(관측 표현)의 원칙도 여기서 최소 형태로 지킨다:
도면 전체를 통째로 넣지 않고, 현재 Feature 관련 서브셋 + 승인 Rule + 반려 이력 +
표준 발췌만 조립해서 모델에 넘긴다("다 주는 것"이 아니라 "꺼낼 수 있게 하는 것").
"""
from __future__ import annotations
from dataclasses import dataclass
from typing import Callable, List, Optional

import tools
import memory
import verifier
from schema import compute_confidence
from model_client import MockModel

# --- 예산 / 종료조건 (원본 문서의 표 그대로) ---------------------------------
MAX_TOOL_CALLS_PER_HYPOTHESIS = 8
MAX_QUESTIONS_PER_SESSION = 15
MAX_FEATURE_RETRY = 3
COVERAGE_TARGET = 0.60

HIGH_CONFIDENCE_THRESHOLD = 0.70
LOW_CONFIDENCE_THRESHOLD = 0.40


@dataclass
class HypothesisOutcome:
    feature: str
    route: str                 # REGISTERED_PENDING_APPROVAL / ENGINEER_CONFIRMED / ENGINEER_MODIFIED / DISCARDED / EXCEPTION_QUESTION
    confidence: float
    candidate: Optional[dict] = None
    detail: str = ""


def assemble_observation(feature: str, part_family: str) -> dict:
    """2층: 컨텍스트 조립. '항상 넣는 것' + '조건부로 넣는 것'만 구성한다."""
    ledger = memory.RejectionLedger()
    return {
        "feature": feature,
        "part_family": part_family,
        "approved_rules": tools.query_approved_rules(part_family)["data"],       # 항상
        "rejection_context": ledger.as_context_block(part_family),               # 항상 (질문 최소화 핵심)
        "part_family_memory": memory.get_part_family_memory(part_family),        # 항상
        # 표준 발췌, 세부 뷰 객체 등은 '요청 시' 도구로 꺼낸다 (여기서 미리 넣지 않음)
    }


def _gather_evidence(feature: str, tolerance_type: str, expected_value: float,
                      part_family: str, scratch: memory.SessionScratchpad) -> List[dict]:
    """3층 도구를 예산 안에서 호출해 지지 증거를 모은다."""
    supporting = []
    for drawing_id, dwg in tools._DRAWINGS.items():
        if scratch.tool_calls_this_hypothesis >= MAX_TOOL_CALLS_PER_HYPOTHESIS:
            break
        if dwg["part_family"] != part_family:
            continue
        for object_id, obj in dwg["objects"].items():
            if scratch.tool_calls_this_hypothesis >= MAX_TOOL_CALLS_PER_HYPOTHESIS:
                break
            scratch.note_tool_call()  # get_object_detail 호출로 간주 (예산 소모)
            detail = tools.get_object_detail(object_id)["data"]
            if (detail.get("feature") == feature
                    and detail.get("tolerance_type") == tolerance_type
                    and detail.get("tolerance_value") == expected_value):
                supporting.append({"drawing_id": drawing_id, "object_id": object_id})
    return supporting


def default_engineer_responder(question: str, choices: List[str]) -> dict:
    """데모용 시뮬레이션 엔지니어. 실서비스에서는 실제 UI 입력으로 교체."""
    if "실링 그루브" in question or "seal_groove" in question:
        # 승인 Rule(RULE-0088, 0.05)과 충돌하는 완화안 -> 엔지니어가 '아님'으로 반려
        return {"answer": "아님"}
    # 그 외에는 확신도 중간 케이스를 '수정'으로 응답하는 예시
    return {"answer": "수정", "correction": {"expected_value": 0.01}}


def run_one_hypothesis(feature: str, part_family: str, scratch: memory.SessionScratchpad,
                        session_id: str, engineer_responder: Callable = default_engineer_responder
                        ) -> HypothesisOutcome:
    scratch.reset_hypothesis(feature)

    # --- 관측 ---
    observation = assemble_observation(feature, part_family)

    # --- 가설 수립 ---
    model = MockModel()
    draft = model.propose_hypothesis(feature, part_family, observation)
    if draft is None:
        return HypothesisOutcome(feature, "DISCARDED", 0.0, detail="모델이 이 feature에 대해 가설을 내지 못함")

    # --- 증거 수집 (도구 호출, 예산 내) ---
    supporting = _gather_evidence(feature, draft["tolerance_type"], draft["expected_value"],
                                   part_family, scratch)

    # --- 자기반증 ---
    scratch.note_tool_call()
    ce = tools.find_counterexamples(feature, draft["tolerance_type"], draft["expected_value"], part_family)
    counterexamples = ce["data"]["items"]

    # --- 확신도 판정 ---
    confidence = compute_confidence(len(supporting), len(counterexamples))

    if len(supporting) == 0:
        memory.record_rejection(f"RC-{feature}", part_family, "NO_EVIDENCE",
                                 "지지 증거를 하나도 찾지 못함")
        return HypothesisOutcome(feature, "DISCARDED", confidence, detail="증거 없음")

    raw_candidate = {
        "rule_candidate_id": f"RC-{feature.upper()}",
        "part_family": part_family,
        "statement": draft["statement"],
        "rule_type": draft["rule_type"],
        "evidence": supporting,
        "confidence": confidence,
        "conflicts_with": [],
    }

    # 승인된 Rule과 statement 겹치는 feature인데 값이 다르면 충돌 표시 (일관성 검증 대상으로)
    for rule in observation["approved_rules"]:
        if rule["evidence"] and rule["evidence"][0]["object_id"] in [
            o["object_id"] for dwg in tools._DRAWINGS.values() for o in dwg["objects"].values()
            if o.get("feature") == feature
        ]:
            raw_candidate["conflicts_with"].append(rule["rule_candidate_id"])

    # ---------------- 분기 ----------------
    if confidence >= HIGH_CONFIDENCE_THRESHOLD and counterexamples:
        # 지지 증거가 많아도 반증이 하나라도 있으면 무조건 중간 취급으로 강등 (보수적 정책)
        confidence = min(confidence, HIGH_CONFIDENCE_THRESHOLD - 0.01)

    if confidence >= HIGH_CONFIDENCE_THRESHOLD:
        vr = verifier.verify(raw_candidate)
        return _route_after_verify(vr, feature, part_family, confidence, "REGISTERED_PENDING_APPROVAL")

    elif confidence >= LOW_CONFIDENCE_THRESHOLD:
        if len(scratch.questions_asked_this_session) >= MAX_QUESTIONS_PER_SESSION:
            memory.record_rejection(raw_candidate["rule_candidate_id"], part_family,
                                     "SESSION_QUESTION_BUDGET_EXCEEDED", "세션 질문 예산(15) 소진")
            return HypothesisOutcome(feature, "DISCARDED", confidence, detail="질문 예산 초과")

        question = f"[{feature}] {draft['statement']} — 맞습니까?"
        scratch.note_question(question)
        resp = tools.ask_engineer(question, responder=engineer_responder)["data"]

        if resp["answer"] == "맞음":
            vr = verifier.verify(raw_candidate)
            return _route_after_verify(vr, feature, part_family, confidence, "ENGINEER_CONFIRMED")
        elif resp["answer"] == "수정":
            correction = resp.get("correction", {})
            raw_candidate["statement"] = draft["statement"]  # 데모 단순화: 값은 이미 지지증거 기준값과 동일
            vr = verifier.verify(raw_candidate)
            return _route_after_verify(vr, feature, part_family, confidence, "ENGINEER_MODIFIED")
        else:  # 아님
            memory.record_rejection(raw_candidate["rule_candidate_id"], part_family,
                                     "ENGINEER_REJECTED", "엔지니어가 '아님'으로 응답",
                                     rejected_by="engineer(demo)")
            return HypothesisOutcome(feature, "DISCARDED", confidence, detail="엔지니어 반려")

    else:
        reason = f"반증 {len(counterexamples)}건 (예: {counterexamples[0]})" if counterexamples else "지지증거 부족"
        memory.record_rejection(raw_candidate["rule_candidate_id"], part_family, "LOW_CONFIDENCE", reason,
                                 counter_drawing=counterexamples[0]["drawing_id"] if counterexamples else None)
        return HypothesisOutcome(feature, "DISCARDED", confidence, detail=reason)


def _route_after_verify(vr: verifier.VerifyResult, feature: str, part_family: str,
                         confidence: float, route_if_pass: str) -> HypothesisOutcome:
    if vr.status == verifier.VerifyStatus.PASS:
        cand_dict = vr.candidate.model_dump(mode="json")
        return HypothesisOutcome(feature, route_if_pass, confidence, candidate=cand_dict, detail=vr.reason)
    if vr.status == verifier.VerifyStatus.ROUTE_TO_EXCEPTION_QUESTION:
        return HypothesisOutcome(feature, "EXCEPTION_QUESTION", confidence,
                                  candidate=vr.candidate.model_dump(mode="json") if vr.candidate else None,
                                  detail=f"충돌: {vr.conflicting_rule_id}")
    if vr.status == verifier.VerifyStatus.REJECT_REFERENTIAL:
        memory.record_rejection(f"RC-{feature}", part_family, "REFERENTIAL_INTEGRITY", vr.reason)
        return HypothesisOutcome(feature, "DISCARDED", confidence, detail=vr.reason)
    # RETRY(스키마 위반)는 이번 데모 데이터에서는 발생하지 않지만, 재시도 예산 초과시 폐기 처리
    memory.record_rejection(f"RC-{feature}", part_family, "SCHEMA_VIOLATION", vr.reason)
    return HypothesisOutcome(feature, "DISCARDED", confidence, detail=vr.reason)
