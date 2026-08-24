"""
데모 실행 스크립트
------------------------------------
EKP 하네스 문서의 구현 순서 제안(1층 -> 6층 -> 5층 -> 4층 -> 7층)에 따라 만든
7층 전체를 SPINDLE_HOUSING 예시 데이터로 한 세션 돌려보는 엔드투엔드 데모.

실행: python3 run_demo.py
"""
import json
from pathlib import Path

import memory
import control_loop
import supervisor
from control_loop import default_engineer_responder

SESSION_ID = "SESSION-DEMO-001"
PART_FAMILY = "SPINDLE_HOUSING"
FEATURE_SEEDS = ["bearing_seat_face", "seal_groove", "bearing_seat_face_retry_probe"]
# bearing_seat_face_retry_probe 는 실제 KNOWN_PATTERNS에 없는 feature를 하나 섞어서
# '모델이 가설을 못 내는 경우'도 로그로 확인하기 위한 항목.


def reset_demo_state():
    """반복 실행해도 항상 같은 결과를 보여주기 위해 영속 파일들을 초기화."""
    for name in ("rejection_ledger.json", "part_family_memory.json", "knowledge_base.json"):
        p = memory.DATA_DIR / name
        if p.exists():
            p.unlink()


def main():
    reset_demo_state()
    scratch = memory.SessionScratchpad(session_id=SESSION_ID)
    report = supervisor.SessionReport()

    print(f"=== Interview Agent 데모 세션 시작: {SESSION_ID} (part_family={PART_FAMILY}) ===\n")

    for feature in FEATURE_SEEDS:
        retry_n = scratch.bump_retry(feature)
        if retry_n > control_loop.MAX_FEATURE_RETRY:
            print(f"[{feature}] 재시도 예산({control_loop.MAX_FEATURE_RETRY}) 초과 -> 스킵")
            continue

        outcome = control_loop.run_one_hypothesis(feature, PART_FAMILY, scratch, SESSION_ID,
                                                    engineer_responder=default_engineer_responder)

        if outcome.route == "EXCEPTION_QUESTION":
            outcome = supervisor.handle_exception_question(outcome, PART_FAMILY, default_engineer_responder)

        report.record(outcome)

        print(f"[{feature}] route={outcome.route}  confidence={outcome.confidence}")
        print(f"           detail: {outcome.detail}")
        if outcome.candidate:
            print(f"           candidate: {json.dumps(outcome.candidate, ensure_ascii=False)}")

        # HITL 게이트 시연: REGISTERED_PENDING_APPROVAL / ENGINEER_CONFIRMED 등은
        # 여기서 자동으로 knowledge_base에 들어가지 않는다. 그냥 물어만 본다.
        gate_status = supervisor.promote_to_knowledge(outcome, human_approval=False)
        print(f"           HITL gate: {gate_status}")
        print()

    print("=== 세션 요약 ===")
    print(f"처리한 feature 수: {len(report.outcomes)}")
    print(f"커버리지(승인성 outcome 비율): {report.coverage()}  (목표 {control_loop.COVERAGE_TARGET})")
    print(f"세션 내 질문 수: {len(scratch.questions_asked_this_session)} / 예산 {control_loop.MAX_QUESTIONS_PER_SESSION}")
    for signal in report.pivot_signals:
        print(signal)

    print("\n=== 반려 원장 (Rejection Ledger) ===")
    ledger = memory.RejectionLedger()
    print(ledger.as_context_block(PART_FAMILY))

    # --- 사람이 실제로 승인 버튼을 눌렀다고 가정하는 별도 단계 (파이프라인과 분리) ---
    print("\n=== HITL 승인 시연: 사람이 REGISTERED_PENDING_APPROVAL 건 1개를 승인했다고 가정 ===")
    pending = [o for o in report.outcomes if o.route in ("REGISTERED_PENDING_APPROVAL", "ENGINEER_CONFIRMED",
                                                            "ENGINEER_MODIFIED", "ENGINEER_CONFIRMED_AS_EXCEPTION")]
    if pending:
        chosen = pending[0]
        status = supervisor.promote_to_knowledge(chosen, human_approval=True, approver="김상태")
        print(f"[{chosen.feature}] {status}")
    else:
        print("승인 대상 없음")

    print("\n=== 전사 Rule Base (Knowledge Base) 최종 상태 ===")
    print(json.dumps(memory.get_knowledge_base(), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
