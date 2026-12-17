from conftest import NOW

from newsalert.render import LIMIT, digest, instant


def group(title="A & B <HBM>", **extra):
    return {
        "title": title, "held": False, "source": "S&P", "link": "https://a.test/?x=1&y=2", "count": 3, "signals": ["품절"],
        "items": ["메모리 > HBM"], "stocks": ["삼성전자"], "published": NOW.isoformat(), **extra,
    }


def test_instant_escapes_html():
    text = instant(group())
    assert "A &amp; B &lt;HBM&gt;" in text and "x=1&amp;y=2" in text
    assert "S&amp;P · 12/16 12:00 외 2건" in text and "관련 종목: 삼성전자" in text


def test_long_digest_is_split_between_lines():
    groups = [group("가" * 300) for _ in range(40)]
    parts = digest(NOW, groups, groups, groups, 25, 10)
    assert len(parts) > 1
    for part in parts:
        assert len(part) <= LIMIT and part.count("<a ") == part.count("</a>")
    assert "… 15건 생략" in "\n".join(parts)


def test_empty_digest_still_reports():
    assert "새로 잡힌 기사가 없습니다" in digest(NOW, [], [], [], 25, 10)[0]
