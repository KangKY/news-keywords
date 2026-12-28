"""판정 → 사건 묶기 → 보낼 편지함(outbox) → 전송."""
from __future__ import annotations

import hashlib
import logging
import re
from datetime import datetime, timedelta
from typing import Callable

from . import render
from .config import Config
from .grouping import features, normalize, same_story
from .judge import Judge
from .models import DIGEST, DROP, INSTANT, WATCH, WEAK, Article
from .telegram import BadMessage, TelegramError

log = logging.getLogger(__name__)
TOPIC_WINDOW = timedelta(hours=72)  # 신호어+품목어가 같을 때 느슨하게 묶는 기간
FAILURES_BEFORE_NOTICE = 3
LATE = timedelta(hours=6)  # 이보다 오래 못 보낸 즉시 알림은 하나로 묶어 보낸다
RANK = {WEAK: 0, WATCH: 1, DIGEST: 2, INSTANT: 3}


def article_key(article: Article) -> str:
    return hashlib.sha1(f"{normalize(article.title)}|{article.source}".encode()).hexdigest()[:16]


def enqueue(state: dict, text: str, instant_at: datetime | None = None) -> None:
    state["outbox"].append({"text": text, "instant_at": instant_at.isoformat() if instant_at else ""})


def company_finder(config: Config) -> Callable[[str], set[str]]:
    names = {
        *config.filters["companies"],
        *(stock for item in config.items for stock in item.stocks),
        *(term for company in config.watch for term in company.ko + company.en),
    }
    pattern = re.compile("|".join(sorted(map(re.escape, names), key=len, reverse=True)) or r"(?!)", re.IGNORECASE)
    return lambda title: {name.casefold() for name in pattern.findall(title)}


def _clash(a: set[str], b: set[str]) -> bool:
    return bool(a and b and not a & b)


def collect(state: dict, config: Config, articles: list[Article], judge: Judge, now: datetime) -> None:
    """새 기사만 판정해 사건에 붙인다."""
    merged: dict[str, Article] = {}
    for article in articles:
        kept = merged.setdefault(article_key(article), article)
        kept.from_signal_query |= article.from_signal_query
        kept.section = kept.section or article.section

    companies = company_finder(config)
    cutoff = (now - TOPIC_WINDOW).isoformat()
    known = [
        (features(a["title"]), set(a["signals"]), set(a["items"]), companies(a["title"]), a["seen"] >= cutoff, a["group"])
        for a in state["articles"].values()
        if a["group"] in state["groups"]
    ]
    for key, article in sorted(merged.items(), key=lambda pair: pair[1].published):
        if key in state["articles"]:
            continue
        verdict = judge.judge(article)
        if verdict.tier == DROP and not (verdict.signals and verdict.items):
            continue  # 후보가 아니었던 기사는 기록하지 않는다
        record = {
            "title": article.title,
            "source": article.source,
            "seen": now.isoformat(),
            "tier": verdict.tier,
            "reason": verdict.reason,
            "signals": verdict.signals,
            "items": verdict.items,
            "group": "",
        }
        state["articles"][key] = record
        if verdict.tier == DROP:
            continue

        feats, signals, items = features(article.title), set(verdict.signals), set(verdict.items)
        firms = companies(article.title)
        group_id = next(
            (
                gid for f, s, i, c, recent, gid in known
                # 품목이나 회사가 서로 다르면 문장이 비슷해도 다른 사건이다 ("MLCC 공급 부족" / "펠리클 공급 부족")
                if not _clash(i, items) and not _clash(c, firms)
                and same_story(feats, f, bool(recent and s & signals and i & items))
            ),
            None,
        )
        if group_id is None:
            group_id = str(state["next_group"])
            state["next_group"] += 1
            state["groups"][group_id] = {
                "count": 0, "tier": WEAK, "title": "",
                "alerted": "", "digested": "", "held": False, "reported": False, "watch": [],
            }
        group = state["groups"][group_id]
        group["count"] += 1
        group["watch"] = sorted({*group.get("watch", []), *verdict.watch})
        if not group["title"] or RANK[verdict.tier] > RANK[group["tier"]]:
            # 더 강한 기사가 오면 대표로 삼고, 묶음에 이미 실렸더라도 다시 알릴 수 있게 한다
            group.update(
                tier=verdict.tier, title=article.title, source=article.source, link=article.link,
                published=article.published.isoformat(), signals=verdict.signals,
                items=verdict.items, stocks=verdict.stocks, digested="", section=verdict.section,
            )
        record["group"] = group_id
        known.append((feats, signals, items, firms, True, group_id))


def queue_instants(state: dict, config: Config, now: datetime) -> None:
    today = now.astimezone(render.KST).date().isoformat()
    if state["instant_day"] != today:
        state["instant_day"], state["instant_count"] = today, 0
    per_day = config.settings["max_instant_per_day"]
    unsent = sum(bool(m["instant_at"]) for m in state["outbox"])
    room = min(config.settings["max_instant_per_run"] - unsent, per_day - state["instant_count"])
    waiting = [
        g for g in state["groups"].values()
        if g["tier"] == INSTANT and not (g["alerted"] or g["digested"] or g["held"])
    ]
    waiting.sort(key=lambda g: (g["count"], g["published"]), reverse=True)
    for group in waiting[: max(room, 0)]:
        enqueue(state, render.instant(group), instant_at=now)
        group["alerted"] = now.isoformat()
        state["instant_count"] += 1
    if state["instant_count"] >= per_day:
        # 하루 상한을 넘긴 사건은 묶음 알림으로. 자정에 몰려 나가지 않게 표시해 둔다
        for group in waiting[max(room, 0) :]:
            group["held"] = True


def queue_digest(state: dict, config: Config, now: datetime) -> None:
    local = now.astimezone(render.KST)
    today = local.date().isoformat()
    if local.hour < config.settings["digest_hour"] or state["last_digest"] == today:
        return
    groups = list(state["groups"].values())
    # 실행당 상한 때문에 다음 실행을 기다리는 즉시 알림은 묶음에 넣지 않는다
    fresh = [
        g for g in groups
        if not g["alerted"] and not g["digested"] and (g["tier"] != INSTANT or g["held"])
    ]
    fresh.sort(key=lambda g: (g["held"], g["count"], g["published"]), reverse=True)
    # 오늘 보낸 사건은 하루치 기사 수가 쌓인 내일 보고한다
    alerted = [
        g for g in groups
        if g["alerted"] and not g["reported"]
        and datetime.fromisoformat(g["alerted"]).astimezone(render.KST).date() < local.date()
    ]
    alerted.sort(key=lambda g: g["count"], reverse=True)
    watched = [g for g in fresh if g.get("watch")]
    # 소비재는 기사가 많아 신호어+품목어가 함께 있는 사건만 싣는다
    consumer = [g for g in fresh if not g.get("watch") and g.get("section") and g["tier"] != WEAK]
    others = [g for g in fresh if not g.get("watch") and not g.get("section")]
    parts = render.digest(
        local,
        [g for g in others if g["tier"] != WEAK],
        [g for g in others if g["tier"] == WEAK],
        alerted,
        max(config.settings["digest_max_strong"], sum(g["held"] for g in fresh)),  # 상한에 밀린 사건은 생략하지 않는다
        config.settings["digest_max_weak"],
        watched,
        config.settings["digest_max_watch"],
        consumer,
        config.settings["digest_max_consumer"],
    )
    for part in parts:
        enqueue(state, part)
    for group in fresh:
        group["digested"] = today
    for group in alerted:
        group["reported"] = True
    state["last_digest"] = today


def note_fetch(state: dict, articles: int, failed: int, total: int) -> bool:
    """수집이 정상이었는지. 연속 실패가 쌓이면 한 번만 알린다."""
    if articles and failed * 2 < total:
        if state["fetch_failures"] >= FAILURES_BEFORE_NOTICE:
            enqueue(state, "✅ 뉴스 수집이 다시 정상으로 돌아왔습니다.")
        state["fetch_failures"] = 0
        return True
    state["fetch_failures"] += 1
    log.error("수집 이상: 요청 %d건 중 %d건 실패, 기사 %d건", total, failed, articles)
    if state["fetch_failures"] == FAILURES_BEFORE_NOTICE:
        enqueue(
            state,
            f"⚠️ 뉴스 수집이 {FAILURES_BEFORE_NOTICE}번 연속 실패했습니다. "
            f"(요청 {total}건 중 {failed}건 실패, 기사 {articles}건)",
        )
    return False


def flush(state: dict, send: Callable[[str], None], save: Callable[[], None], now: datetime) -> bool:
    """편지함을 앞에서부터 보낸다.

    연결이나 채팅방 문제면 멈추고 다음 실행에서 잇는다. 특정 메시지만 거절되면 따로 남기고 넘어간다.
    """
    ok = True
    late_before = (now - LATE).isoformat()
    late = [m for m in state["outbox"] if m["instant_at"] and m["instant_at"] < late_before]
    if len(late) > 1:
        rest = [m for m in state["outbox"] if m not in late]
        state["outbox"] = []
        for part in render.late([m["text"] for m in late]):
            enqueue(state, part, instant_at=now)  # 다 나갈 때까지 새 즉시 알림의 상한에 포함된다
        state["outbox"] += rest
        save()
    while state["outbox"]:
        try:
            send(state["outbox"][0]["text"])
        except BadMessage as e:
            log.error("%s. 이 메시지는 건너뜁니다", e)
            state["rejected"] = [*state["rejected"], state["outbox"][0]][-20:]
            ok = False
        except TelegramError as e:
            log.error("%s", e)
            return False
        state["outbox"].pop(0)
        save()
    return ok
