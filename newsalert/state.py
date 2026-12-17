"""실행 사이에 이어지는 상태(JSON 파일)."""
from __future__ import annotations

import json
import os
from datetime import datetime, timedelta
from pathlib import Path

KEEP = timedelta(days=7)


def empty() -> dict:
    return {
        "version": 1,
        "articles": {},  # 기사 키 → 제목·판정·사건 번호
        "groups": {},  # 사건 번호 → 대표 기사·기사 수·알림 여부
        "next_group": 1,
        "outbox": [],  # 아직 못 보낸 메시지
        "rejected": [],  # 내용이 거절돼 건너뛴 메시지(최근 20건)
        "instant_day": "",
        "instant_count": 0,
        "last_digest": "",
        "fetch_failures": 0,
        "config_error": "",
    }


def load(path: Path) -> dict:
    """파일이 없을 때만 새로 시작한다.

    깨진 파일은 예외로 둔다. 빈 상태로 넘어가면 이미 보낸 알림이 전부 다시 나간다.
    """
    if not Path(path).exists():
        return empty()
    state = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(state, dict) or state.get("version") != 1 or not empty().keys() <= state.keys():
        raise ValueError("상태 파일 형식이 맞지 않습니다")
    return state


def save(path: Path, state: dict) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, path)


def prune(state: dict, now: datetime) -> None:
    cutoff = (now - KEEP).isoformat()
    state["articles"] = {k: a for k, a in state["articles"].items() if a["seen"] >= cutoff}
    alive = {a["group"] for a in state["articles"].values()}
    state["groups"] = {k: g for k, g in state["groups"].items() if k in alive}
