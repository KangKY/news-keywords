"""제목이 비슷한 기사를 같은 사건으로 본다."""
from __future__ import annotations

import re

SAME = 0.45  # 이 이상 겹치면 같은 사건
SAME_TOPIC = 0.3  # 신호어와 품목어까지 같으면 더 느슨하게


def normalize(title: str) -> str:
    return re.sub(r"[^0-9a-z가-힣]+", " ", title.casefold()).strip()


def features(title: str) -> frozenset[str]:
    """한글은 글자 2개씩(조사 차이에 강함), 영문·숫자는 단어째."""
    out = set()
    for word in re.findall(r"[a-z0-9]+|[가-힣]+", normalize(title)):
        if re.match(r"[가-힣]", word):
            out.update(word[i : i + 2] for i in range(max(1, len(word) - 1)))
        elif len(word) > 2 or word.isdigit():
            out.add(word)
    return frozenset(out)


def similarity(a: frozenset[str], b: frozenset[str]) -> float:
    return 2 * len(a & b) / (len(a) + len(b)) if a and b else 0.0


def same_story(a: frozenset[str], b: frozenset[str], same_topic: bool) -> bool:
    return similarity(a, b) >= (SAME_TOPIC if same_topic else SAME)
