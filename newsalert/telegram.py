"""텔레그램 전송. 요청 URL에 토큰이 들어가므로 원래 예외를 밖으로 내보내지 않는다."""
from __future__ import annotations

import re
import time
from html import unescape

import requests


HINTS = {
    401: "봇 토큰이 잘못됨",
    403: "봇이 차단됐거나 채팅방에 없음",
    404: "봇 토큰이 잘못됨",
    429: "전송이 너무 잦음",
}


class TelegramError(Exception):
    pass


class BadMessage(TelegramError):
    """받는 곳이 아니라 메시지 내용이 거절된 경우."""


class Telegram:
    def __init__(self, token: str, chat_id: str = "", session: requests.Session | None = None):
        self._token, self._chat_id = token.strip(), chat_id.strip()
        self._base = f"https://api.telegram.org/bot{self._token}"
        self._session = session or requests.Session()

    def _call(self, method: str, payload: dict, files: dict | None = None):
        for attempt in range(3):
            problem = None
            try:
                if files:
                    response = self._session.post(f"{self._base}/{method}", data=payload, files=files, timeout=60)
                else:
                    response = self._session.post(f"{self._base}/{method}", json=payload, timeout=20)
                data = response.json()
            except (requests.RequestException, ValueError) as e:
                problem = type(e).__name__
            if problem:  # except 밖에서 던져야 토큰이 든 원래 예외가 딸려 가지 않는다
                raise TelegramError(f"텔레그램 연결 실패 ({problem})")
            if data.get("ok"):
                return data["result"]
            wait = (data.get("parameters") or {}).get("retry_after", 0)
            if response.status_code == 429 and wait <= 60 and attempt < 2:
                time.sleep(wait + 1)
                continue
            # 응답 문구는 분류에만 쓰고 공개 로그에는 내보내지 않는다
            status, about_chat = response.status_code, "chat" in str(data.get("description", "")).lower()
            if status == 400 and not about_chat:
                raise BadMessage("텔레그램 오류 400: 메시지 내용이 거절됨")
            hint = "채팅방 ID가 잘못됨" if status == 400 else HINTS.get(status, "기타")
            raise TelegramError(f"텔레그램 오류 {status}: {hint}")

    def send(self, text: str) -> None:
        payload = {"chat_id": self._chat_id, "text": text, "link_preview_options": {"is_disabled": True}}
        try:
            self._call("sendMessage", {**payload, "parse_mode": "HTML"})
        except BadMessage:
            # 서식이 문제면 글자만이라도 보낸다
            plain = unescape(re.sub(r"<[^>]+>", "", text))[:4000] or "(빈 메시지)"
            self._call("sendMessage", {**payload, "text": plain})
        time.sleep(1)  # 같은 채팅방은 초당 1건 권장

    def send_photo(self, image: bytes, caption: str = "") -> None:
        self._call("sendPhoto", {"chat_id": self._chat_id, "caption": caption[:1000]}, {"photo": ("chart.png", image, "image/png")})
        time.sleep(1)

    def chats(self) -> dict[int, str]:
        found = {}
        for update in self._call("getUpdates", {}):
            for body in update.values():
                if isinstance(body, dict) and "chat" in body:
                    chat = body["chat"]
                    found[chat["id"]] = chat.get("title") or chat.get("first_name") or ""
        return found
