"""
5층. 메모리 3계층
------------------------------------
| 계층 | 수명 | 내용 |
|---|---|---|
| 세션 스크래치패드 | 인터뷰 1회 | 현재 가설, 이번에 물어본 질문 |
| Part Family 지식 | 프로젝트 | 승인 / 반려 이력, 예외 사례 |
| 전사 Rule Base | 영구 | 확정된 Knowledge |

+ 반려 원장 (Rejection Ledger) — 별도 테이블.
  다음 세션에서 이걸 컨텍스트에 먼저 주입하면 질문 수가 눈에 띄게 줄어든다.
  ("질문 최소화" 목표를 구조적으로 달성하는 유일한 방법 — 원본 문서 그대로)
"""
from __future__ import annotations
import json
from dataclasses import dataclass, field, asdict
from datetime import datetime, timezone
from pathlib import Path
from typing import List, Dict, Any

DATA_DIR = Path(__file__).parent / "data"
LEDGER_PATH = DATA_DIR / "rejection_ledger.json"
PART_FAMILY_MEMORY_PATH = DATA_DIR / "part_family_memory.json"
KNOWLEDGE_BASE_PATH = DATA_DIR / "knowledge_base.json"


def _load_json(path: Path, default):
    if not path.exists():
        return default
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def _save_json(path: Path, obj):
    with open(path, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2)


# ---------------------------------------------------------------------------
# 세션 스크래치패드 — 프로세스 메모리에만 존재, 세션 종료시 소멸
# ---------------------------------------------------------------------------
@dataclass
class SessionScratchpad:
    session_id: str
    current_hypothesis: Dict[str, Any] = field(default_factory=dict)
    questions_asked_this_session: List[str] = field(default_factory=list)
    tool_calls_this_hypothesis: int = 0
    feature_retry_count: Dict[str, int] = field(default_factory=dict)

    def reset_hypothesis(self, feature_key: str):
        self.current_hypothesis = {}
        self.tool_calls_this_hypothesis = 0

    def note_question(self, question: str):
        self.questions_asked_this_session.append(question)

    def note_tool_call(self):
        self.tool_calls_this_hypothesis += 1

    def bump_retry(self, feature_key: str) -> int:
        self.feature_retry_count[feature_key] = self.feature_retry_count.get(feature_key, 0) + 1
        return self.feature_retry_count[feature_key]


# ---------------------------------------------------------------------------
# Rejection Ledger — 반려된 Candidate 이력 (part_family 단위 영구 저장)
# ---------------------------------------------------------------------------
@dataclass
class RejectionRecord:
    candidate_id: str
    part_family: str
    reject_reason_code: str          # 분류값 (예: SCHEMA_VIOLATION, REFERENTIAL, LOW_CONFIDENCE, ENGINEER_REJECTED)
    reject_reason_text: str          # 자유기술
    counter_drawing: str | None
    rejected_at: str
    rejected_by: str                 # "SYSTEM" 또는 엔지니어 이름/ID


class RejectionLedger:
    def __init__(self):
        self._records: List[dict] = _load_json(LEDGER_PATH, [])

    def add(self, record: RejectionRecord):
        self._records.append(asdict(record))
        _save_json(LEDGER_PATH, self._records)

    def for_part_family(self, part_family: str) -> List[dict]:
        return [r for r in self._records if r["part_family"] == part_family]

    def as_context_block(self, part_family: str) -> str:
        """다음 세션 시작 시 컨텍스트에 먼저 주입할 요약 텍스트.
        이미 반려된 가설을 다시 묻지 않도록 하는 것이 핵심 목적."""
        recs = self.for_part_family(part_family)
        if not recs:
            return "(반려 이력 없음)"
        lines = [f"- [{r['reject_reason_code']}] {r['candidate_id']}: {r['reject_reason_text']}" for r in recs]
        return "이전에 반려된 가설 목록 (동일/유사 가설 재질문 금지):\n" + "\n".join(lines)


def record_rejection(candidate_id: str, part_family: str, reason_code: str, reason_text: str,
                      counter_drawing: str | None = None, rejected_by: str = "SYSTEM"):
    ledger = RejectionLedger()
    ledger.add(RejectionRecord(
        candidate_id=candidate_id,
        part_family=part_family,
        reject_reason_code=reason_code,
        reject_reason_text=reason_text,
        counter_drawing=counter_drawing,
        rejected_at=datetime.now(timezone.utc).isoformat(),
        rejected_by=rejected_by,
    ))


# ---------------------------------------------------------------------------
# Part Family 지식 — 승인/반려 이력 요약, 예외 사례 (프로젝트 수명)
# ---------------------------------------------------------------------------
def get_part_family_memory(part_family: str) -> dict:
    mem = _load_json(PART_FAMILY_MEMORY_PATH, {})
    return mem.get(part_family, {"exceptions": [], "approved_candidate_ids": []})


def update_part_family_memory(part_family: str, *, new_exception: str | None = None,
                               new_approved_id: str | None = None):
    mem = _load_json(PART_FAMILY_MEMORY_PATH, {})
    entry = mem.setdefault(part_family, {"exceptions": [], "approved_candidate_ids": []})
    if new_exception:
        entry["exceptions"].append(new_exception)
    if new_approved_id:
        entry["approved_candidate_ids"].append(new_approved_id)
    _save_json(PART_FAMILY_MEMORY_PATH, mem)


# ---------------------------------------------------------------------------
# 전사 Rule Base — HITL 승인까지 마친 확정 Knowledge만 여기 들어간다 (영구)
# ---------------------------------------------------------------------------
def get_knowledge_base() -> List[dict]:
    return _load_json(KNOWLEDGE_BASE_PATH, [])


def append_to_knowledge_base(candidate: dict, approved_by: str):
    kb = _load_json(KNOWLEDGE_BASE_PATH, [])
    kb.append({**candidate, "approved_by": approved_by,
               "approved_at": datetime.now(timezone.utc).isoformat()})
    _save_json(KNOWLEDGE_BASE_PATH, kb)


if __name__ == "__main__":
    record_rejection("RC-TEST-001", "SPINDLE_HOUSING", "LOW_CONFIDENCE",
                      "반증 도면 D-022 에서 tolerance_value 0.02 발견, 가설 폐기",
                      counter_drawing="D-022")
    print(RejectionLedger().as_context_block("SPINDLE_HOUSING"))
