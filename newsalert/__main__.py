"""명령줄: python -m newsalert run|collect|send|check|chat-id|test|trends

GitHub에서는 collect → 상태 저장 → send → 상태 저장 순서로 돈다.
보내기 전에 편지함을 먼저 저장해 두면 중간에 실패해도 알림이 사라지지 않는다.
"""
from __future__ import annotations

import argparse
import logging
import os
import random
import sys
from datetime import datetime, timedelta, timezone
from html import escape
from pathlib import Path

from . import pipeline
from . import state as store
from .config import ConfigError, load_config
from .fetch import fetch_all
from .judge import RuleJudge
from .telegram import Telegram, TelegramError

ROOT = Path(__file__).resolve().parent.parent
log = logging.getLogger("newsalert")


def telegram(need_chat: bool = True) -> Telegram:
    token, chat = os.environ.get("TELEGRAM_BOT_TOKEN", ""), os.environ.get("TELEGRAM_CHAT_ID", "")
    if not token or (need_chat and not chat):
        sys.exit("환경변수 TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID를 설정하세요 (README 참고)")
    return Telegram(token, chat)


def collect(config_path: Path, state: dict, now: datetime) -> None:
    """수집·판정해서 보낼 메시지를 편지함에 넣는다."""
    try:
        config = load_config(config_path)
    except ConfigError as e:
        log.error("%s", e)
        if state["config_error"] != str(e):
            pipeline.enqueue(state, f"⚠️ 설정 파일 오류로 알림이 멈췄습니다.\n{escape(str(e)[:500])}")
        state["config_error"] = str(e)
        return
    state["config_error"] = ""
    queries = config.build_queries()
    random.shuffle(queries)  # 제한에 걸려도 매번 같은 품목이 빠지지 않게
    articles, failed = fetch_all(queries, now)
    log.info("요청 %d건(실패 %d), 기사 %d건", len(queries), failed, len(articles))
    pipeline.note_fetch(state, len(articles), failed, len(queries))
    pipeline.collect(state, config, articles, RuleJudge(config), now)
    pipeline.queue_instants(state, config, now)
    pipeline.queue_digest(state, config, now)
    store.prune(state, now)
    log.info("보낼 메시지 %d건", len(state["outbox"]))


def trends(path: Path, config_path: Path, state_path: Path, dry_run: bool) -> int:
    """새로 뜨는 소비재 후보 보고(최근 7일 기사 + 네이버 검색량). 실패하면 텔레그램으로 한 줄 알린다."""
    from . import trends as weekly

    weekly.load_env(ROOT / ".env")
    key_id, key = os.environ.get("NAVER_API_KEY_ID", ""), os.environ.get("NAVER_API_KEY", "")
    bot = None if dry_run else telegram()
    try:
        if not key_id or not key:
            raise weekly.TrendError("환경변수 NAVER_API_KEY_ID, NAVER_API_KEY가 없습니다")
        today = datetime.now(timezone(timedelta(hours=9))).date()
        text, image = weekly.build(
            path, load_config(config_path), store.load(state_path), weekly.Naver(key_id, key), today
        )
    except (weekly.TrendError, ConfigError) as e:
        log.error("%s", e)
        if bot:
            bot.send(f"⚠️ 새로 뜨는 소비재 후보 보고 실패: {escape(str(e))}")
        return 1
    if bot:
        bot.send(text)
        if image:
            bot.send_photo(image)
    else:
        print(text)
        if image:
            out = ROOT / "state" / "trends.png"
            out.parent.mkdir(exist_ok=True)
            out.write_bytes(image)
            print(f"(차트: {out})")
    return 0


def run(config_path: Path, state_path: Path, send, collecting: bool = True, dry_run: bool = False) -> int:
    """send가 None이면 수집만 한다. 전송까지 했을 때만 이상 여부를 종료 코드로 알린다."""
    now = datetime.now(timezone.utc)
    state = store.load(state_path)

    def save() -> None:
        if not dry_run:
            store.save(state_path, state)

    if collecting:
        collect(config_path, state, now)
        save()
    if send is None:
        return 0
    sent = pipeline.flush(state, send, save, now)
    return 0 if sent and not state["config_error"] and not state["fetch_failures"] else 1


def main() -> int:
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8")
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    parser = argparse.ArgumentParser(prog="newsalert")
    parser.add_argument("--config", type=Path, default=ROOT / "config" / "keywords.yaml")
    parser.add_argument("--state", type=Path, default=ROOT / "state" / "state.json")
    commands = parser.add_subparsers(dest="command", required=True)
    run_command = commands.add_parser("run", help="한 번 수집하고 알림 보내기")
    run_command.add_argument("--dry-run", action="store_true", help="보내지 않고 화면에만 출력")
    commands.add_parser("collect", help="수집만 하고 보낼 메시지를 저장")
    commands.add_parser("send", help="저장된 메시지 보내기")
    commands.add_parser("check", help="설정 파일 검사")
    commands.add_parser("chat-id", help="봇에게 말을 건 채팅방 ID 보기")
    commands.add_parser("test", help="시험 메시지 보내기")
    trends_command = commands.add_parser("trends", help="새로 뜨는 소비재 후보 보고")
    trends_command.add_argument("--dry-run", action="store_true", help="보내지 않고 화면과 state/trends.png에만")
    trends_command.add_argument("--trends-config", type=Path, default=ROOT / "config" / "trends.yaml")
    args = parser.parse_args()
    try:
        if args.command == "run":
            if args.dry_run:
                return run(args.config, args.state, lambda text: print(f"{text}\n{'─' * 40}"), dry_run=True)
            return run(args.config, args.state, telegram().send)
        if args.command == "collect":
            return run(args.config, args.state, None)
        if args.command == "send":
            return run(args.config, args.state, telegram().send, collecting=False)
        if args.command == "trends":
            return trends(args.trends_config, args.config, args.state, args.dry_run)
        if args.command == "check":
            print(f"설정 정상. 실행당 검색 요청 {len(load_config(args.config).build_queries())}건")
        elif args.command == "chat-id":
            chats = telegram(need_chat=False).chats()
            for chat_id, name in chats.items():
                print(chat_id, name)
            if not chats:
                print("채팅방이 없습니다. 텔레그램에서 봇에게 아무 말이나 보낸 뒤 다시 실행하세요")
        else:
            telegram().send("✅ 뉴스 알림 봇이 연결됐습니다.")
            print("보냈습니다")
    except (ConfigError, TelegramError) as e:
        sys.exit(str(e))
    return 0


if __name__ == "__main__":
    sys.exit(main())
