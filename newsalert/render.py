"""텔레그램 메시지 문구(HTML)."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from html import escape

KST = timezone(timedelta(hours=9))
LIMIT = 4096


def _cut(text: str, size: int) -> str:
    return text if len(text) <= size else text[: size - 1] + "…"


def _link(group: dict) -> str:
    return f'<a href="{escape(group["link"], quote=True)}">{escape(_cut(group["title"], 200))}</a>'


def _more(group: dict) -> str:
    return f" 외 {group['count'] - 1}건" if group["count"] > 1 else ""


def _when(group: dict) -> str:
    return f"{datetime.fromisoformat(group['published']).astimezone(KST):%m/%d %H:%M}"


def instant(group: dict) -> str:
    lines = [
        f"🚨 <b>{escape(' · '.join(group['signals']))}</b> | {escape(_cut(', '.join(group['items']), 200))}",
        _link(group),
        f"{escape(_cut(group['source'], 60))} · {_when(group)}{_more(group)}",
    ]
    if group["stocks"]:
        lines.append(f"관련 종목: {escape(_cut(', '.join(group['stocks'][:6]), 200))}")
    return "\n".join(lines)


def digest(
    day: datetime, strong: list[dict], weak: list[dict], alerted: list[dict], max_strong: int, max_weak: int,
    watched: list[dict] = (), max_watch: int = 15, consumer: list[dict] = (), max_consumer: int = 15,
) -> list[str]:
    lines = [
        f"🗞 <b>아침 묶음 알림 {day:%m/%d}</b>",
        f"어제까지 즉시 알림 {len(alerted)}건 / 이번 묶음 {len(strong) + len(weak) + len(watched) + len(consumer)}건",
    ]
    sections = (
        ("🏢 관심 기업", watched, max_watch),
        ("📌 신호어+품목어", strong, max_strong),
        ("🛍 소비재", consumer, max_consumer),
        ("🔎 참고", weak, max_weak),
    )
    for head, groups, cap in sections:
        if not groups:
            continue
        lines += ["", f"<b>{head}</b>"]
        for group in groups[:cap]:
            tag = _cut(" · ".join(group.get("watch", []) + group["signals"] + group["items"][:2]), 200)
            where = f"{escape(_cut(group['source'], 60))} {_when(group)}{_more(group)}"
            lines.append(f"• {_link(group)} ({where}) — {escape(tag)}")
        if len(groups) > cap:
            lines.append(f"… {len(groups) - cap}건 생략")
    if alerted:
        lines += ["", "<b>📈 즉시 알림 보낸 사건의 누적 기사 수</b>"]
        lines += [f"• {_link(group)} — {group['count']}건" for group in alerted]
    if not (strong or weak or alerted or watched or consumer):
        lines += ["", "새로 잡힌 기사가 없습니다."]
    return split(lines)


def late(texts: list[str]) -> list[str]:
    """전송 장애로 밀린 즉시 알림을 한 번에 묶는다."""
    lines = [f"⏰ <b>전송이 늦어진 알림 {len(texts)}건</b>"]
    for text in texts:
        lines += ["", *text.split("\n")]
    return split(lines)


def split(lines: list[str]) -> list[str]:
    """줄 단위로 나눠 HTML 태그가 중간에 잘리지 않게 한다."""
    parts, current = [], ""
    for line in lines:
        if current and len(current) + 1 + len(line) > LIMIT:
            parts.append(current)
            current = line
        else:
            current = f"{current}\n{line}" if current else line
    return [part.strip("\n") for part in parts + [current] if part.strip()]
