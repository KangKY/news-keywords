"""단계 사이에 오가는 데이터 형식."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime

INSTANT = "instant"  # 바로 알림
DIGEST = "digest"  # 묶음 알림 (제목에 신호어+품목어)
WATCH = "watch"  # 묶음 알림 (관심 기업)
WEAK = "weak"  # 묶음 알림 (제목에 하나만)
DROP = "drop"  # 보내지 않음


@dataclass(frozen=True)
class Query:
    url: str
    has_signal: bool  # 신호어까지 넣어 검색했는가
    section: str = ""  # 묶음 알림에서 따로 모을 칸 (소비재 등)


@dataclass
class Article:
    title: str
    source: str
    link: str
    published: datetime
    from_signal_query: bool
    section: str = ""


@dataclass
class Verdict:
    tier: str
    signals: list[str] = field(default_factory=list)
    items: list[str] = field(default_factory=list)  # "기판 > CCL"
    stocks: list[str] = field(default_factory=list)
    watch: list[str] = field(default_factory=list)  # 제목에 나온 관심 기업
    section: str = ""  # 묶음 알림에서 따로 모을 칸 (소비재 등)
    reason: str = ""
