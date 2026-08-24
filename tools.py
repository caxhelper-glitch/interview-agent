"""
3층. 도구 층 (Action Space)
------------------------------------
LLM이 할 수 있는 행동을 유한한 목록으로 정의한다.

설계 원칙: 좌표를 '반환'하는 도구는 있어도, 좌표를 '입력'받는 도구는 없다.
LLM은 ID만 다루고 좌표 해석은 Extractor(본 파일의 데이터 로더)가 담당한다.
-> 모든 함수 시그니처는 *_id 또는 keyword만 입력으로 받는다. bbox/좌표 입력 파라미터 없음.

도구 호출 실패 시 공통 반환 형식:
    {"error": {"code": "<ERROR_CODE>", "message": "<설명>"}}
성공 시:
    {"ok": True, "data": <payload>}
"""
from __future__ import annotations
import json
from pathlib import Path
from typing import Callable, List, Optional

DATA_DIR = Path(__file__).parent / "data"

with open(DATA_DIR / "semantic_drawings.json", encoding="utf-8") as f:
    _DRAWINGS = json.load(f)
with open(DATA_DIR / "approved_rules.json", encoding="utf-8") as f:
    _APPROVED_RULES = json.load(f)
with open(DATA_DIR / "standards.json", encoding="utf-8") as f:
    _STANDARDS = json.load(f)


def _err(code: str, message: str) -> dict:
    return {"error": {"code": code, "message": message}}


def _ok(data) -> dict:
    return {"ok": True, "data": data}


# ---------------------------------------------------------------------------
# 읽기 전용 도구 (권한: READ_ONLY)
# ---------------------------------------------------------------------------

def get_view_objects(view_id: str, drawing_id: Optional[str] = None) -> dict:
    """view_id -> 해당 뷰의 객체(object_id) 목록. drawing_id를 주면 그 도면 안에서만 탐색."""
    dwgs = [_DRAWINGS[drawing_id]] if drawing_id else list(_DRAWINGS.values())
    for dwg in dwgs:
        if view_id in dwg["views"]:
            return _ok({
                "drawing_id": dwg["drawing_id"],
                "view_id": view_id,
                "object_ids": dwg["views"][view_id]["object_ids"],
            })
    return _err("VIEW_NOT_FOUND", f"view_id={view_id} 를 찾을 수 없음")


def get_object_detail(object_id: str) -> dict:
    """object_id -> 치수/GD&T/Datum 속성 전체. 좌표(bbox)는 반환되지만 입력으로는 절대 받지 않는다."""
    for dwg in _DRAWINGS.values():
        if object_id in dwg["objects"]:
            obj = dict(dwg["objects"][object_id])
            obj["drawing_id"] = dwg["drawing_id"]
            return _ok(obj)
    return _err("OBJECT_NOT_FOUND", f"object_id={object_id} 를 찾을 수 없음")


def query_approved_rules(part_family: str) -> dict:
    """part_family -> 이미 승인되어 Knowledge로 등록된 Rule 목록."""
    rules = [r for r in _APPROVED_RULES.values() if r["part_family"] == part_family]
    return _ok(rules)


def find_counterexamples(rule_statement_feature: str, tolerance_type: str, expected_value: float,
                          part_family: str) -> dict:
    """
    자기반증용 도구. 같은 feature/tolerance_type을 갖지만 expected_value와 다른 값이 실제 도면에
    존재하는지 전수 검색한다 (가설을 스스로 깨보려는 용도 — 4층 제어루프의 '자기반증' 단계에서 호출).
    """
    counterexamples = []
    for dwg in _DRAWINGS.values():
        if dwg["part_family"] != part_family:
            continue
        for obj in dwg["objects"].values():
            if (obj.get("feature") == rule_statement_feature
                    and obj.get("tolerance_type") == tolerance_type
                    and obj.get("tolerance_value") is not None
                    and obj["tolerance_value"] != expected_value):
                counterexamples.append({
                    "drawing_id": dwg["drawing_id"],
                    "object_id": obj["object_id"],
                    "tolerance_value": obj["tolerance_value"],
                })
    return _ok({"counterexample_count": len(counterexamples), "items": counterexamples})


def lookup_standard(std_no: str, keyword: str) -> dict:
    """표준번호 + 키워드 -> 조항 텍스트 (mock 발췌본)."""
    section = _STANDARDS.get(std_no)
    if not section:
        return _err("STANDARD_NOT_FOUND", f"{std_no} 표준을 찾을 수 없음")
    text = section.get(keyword.upper())
    if not text:
        return _err("SECTION_NOT_FOUND", f"{std_no} 안에 keyword={keyword} 조항 없음")
    return _ok({"std_no": std_no, "keyword": keyword, "text": text})


def highlight(object_ids: List[str]) -> dict:
    """뷰어 줌/하이라이트 명령을 생성한다 (읽기전용 도구지만 뷰어 상태 갱신 신호는 보냄).
    실제 도면 뷰어가 없는 이번 프로토타입에서는 '뷰어에 보낼 커맨드 payload'만 반환한다."""
    unresolved = [oid for oid in object_ids if get_object_detail(oid).get("error")]
    if unresolved:
        return _err("UNKNOWN_OBJECT_IDS", f"뷰어에 전달 불가한 object_id: {unresolved}")
    return _ok({"viewer_command": "ZOOM_HIGHLIGHT", "object_ids": object_ids})


# ---------------------------------------------------------------------------
# 상태를 바꾸는 유일한 도구 (권한: HUMAN_INTERACTION)
# ---------------------------------------------------------------------------

def ask_engineer(question: str, choices: Optional[List[str]] = None, *,
                  responder: Callable[[str, Optional[List[str]]], dict]) -> dict:
    """
    설계자에게 실제로 질문을 던지는 유일한 도구.
    choices 기본값은 ["맞음", "수정", "아님"] (+선택적 "예외") 이며,
    응답 로직 자체는 외부에서 주입한다(responder) — 실서비스에서는 실제 UI/챗봇 입력을,
    이번 데모에서는 시뮬레이션된 설계자 응답 함수를 주입해서 재현한다.
    """
    choices = choices or ["맞음", "수정", "아님"]
    resp = responder(question, choices)
    if "answer" not in resp:
        return _err("BAD_RESPONDER_OUTPUT", "responder는 {'answer': ..., 'correction': optional} 형식을 반환해야 함")
    return _ok(resp)
