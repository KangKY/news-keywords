import traceback

import pytest
import requests

from newsalert import telegram as module
from newsalert.telegram import BadMessage, Telegram, TelegramError

TOKEN = "123:SECRET"


class Session:
    def __init__(self, *replies):
        self.replies, self.calls = list(replies), []

    def post(self, url, json, timeout):
        self.calls.append(json)
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        response = requests.Response()
        response.status_code, response._content = reply
        return response


@pytest.fixture(autouse=True)
def no_sleep(monkeypatch):
    monkeypatch.setattr(module.time, "sleep", lambda seconds: None)


def test_token_never_leaks():
    session = Session(requests.ConnectionError(f"https://api.telegram.org/bot{TOKEN}/sendMessage"))
    with pytest.raises(TelegramError) as caught:
        Telegram(TOKEN, "1", session).send("x")
    assert "SECRET" not in "".join(traceback.format_exception(caught.value))


def test_rate_limit_is_retried():
    session = Session((429, b'{"ok":false,"parameters":{"retry_after":1}}'), (200, b'{"ok":true,"result":{}}'))
    Telegram(TOKEN, "1", session).send("x")
    assert len(session.calls) == 2


def test_server_text_never_reaches_the_error():
    body = b'{"ok":false,"description":"Bad Request: chat 987654 not found 123%3ASECRET"}'
    with pytest.raises(TelegramError) as caught:
        Telegram(TOKEN, "987654", Session((400, body))).send("x")
    assert str(caught.value) == "텔레그램 오류 400: 채팅방 ID가 잘못됨"
    assert not isinstance(caught.value, BadMessage)


def test_bad_markup_falls_back_to_plain_text():
    session = Session((400, b'{"ok":false,"description":"Wrong HTTP URL"}'), (200, b'{"ok":true,"result":{}}'))
    Telegram(TOKEN, "1", session).send("<b>A &amp; B</b>")
    assert session.calls[1]["text"] == "A & B" and "parse_mode" not in session.calls[1]
