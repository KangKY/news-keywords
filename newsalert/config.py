"""keywords.yaml 읽기, 검증, 검색어 만들기."""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlencode

import yaml

from .models import Query

LOCALES = {
    "ko": {"hl": "ko", "gl": "KR", "ceid": "KR:ko"},
    "en": {"hl": "en-US", "gl": "US", "ceid": "US:en"},
}
# 구글은 검색어가 길면 오류 없이 결과를 빼 버린다(품목어 14개: 2건, 4개: 47건. 2026-12-16 실측)
SIGNAL_WORDS = 15
ITEM_WORDS = 9
MAX_QUERIES = 50
SEARCH_TERMS = 2  # 검색어에는 신호어·품목마다 앞의 두 단어만 쓴다(제목 판정에는 전부 사용)
SETTINGS = {
    "max_instant_per_day": 20,
    "max_instant_per_run": 8,
    "digest_hour": 8,
    "digest_max_strong": 25,
    "digest_max_weak": 10,
    "digest_max_watch": 15,
    "digest_max_consumer": 15,
}
FILTERS = ("ignore_phrases", "exclude", "digest_only_phrases", "block_sources", "digest_only_sources", "companies")


class ConfigError(Exception):
    """사용자에게 그대로 보여 줄 수 있는 설정 오류."""


def compile_terms(terms: list[str]) -> re.Pattern | None:
    """용어 목록을 정규식 하나로. 영문 끝은 단어 경계, 공백·하이픈은 느슨하게.

    `*`는 사이에 낀 조사와 세 단어까지를 허용한다 ("가격 * 하락" → "가격이 12% 하락").
    대문자 약어는 뒤의 세대 번호까지 잡는다 (HBM → HBM4, HBM3E).
    """
    parts = []
    for term in terms:
        pieces = [[re.escape(w) for w in re.split(r"[\s\-]+", piece) if w] for piece in term.split("*")]
        if not all(pieces):
            raise ConfigError(f"글자가 없는 단어입니다 ({term!r})")
        body = r"\S*\s+(?:\S+\s+){0,3}?".join(r"[\s\-‐‑–]*".join(words) for words in pieces)
        if re.match(r"[A-Za-z0-9]", term):
            body = r"(?<![A-Za-z0-9])" + body
        if re.fullmatch(r"[A-Z]{3,}", term):
            body += r"(?:\d{1,2}[A-Z]?)?"
        if re.search(r"[A-Za-z]$", term):
            body += r"(?:s|es)?"
        if re.search(r"[A-Za-z0-9]$", term):
            body += r"(?![A-Za-z0-9])"
        parts.append(body)
    return re.compile("|".join(parts), re.IGNORECASE) if parts else None


@dataclass
class Signal:
    name: str
    instant: bool
    search: bool
    ko: list[str]
    en: list[str]

    def __post_init__(self):
        self.pattern = compile_terms(self.ko + self.en)


@dataclass
class Item:
    name: str
    group: str
    instant: bool
    ko: list[str]
    en: list[str]
    stocks: list[str]
    section: str = ""

    def __post_init__(self):
        self.pattern = compile_terms(self.ko + self.en)

    @property
    def label(self) -> str:
        return f"{self.group} > {self.name}"


@dataclass
class Watch:
    name: str
    ko: list[str]
    en: list[str]

    def __post_init__(self):
        self.pattern = compile_terms(self.ko + self.en)


@dataclass
class Config:
    settings: dict[str, int]
    signals: list[Signal]
    items: list[Item]
    group_search: dict[str, str]
    filters: dict[str, list[str]]
    watch: list[Watch]
    group_signals: dict[str, list[str]] = field(default_factory=dict)  # 품목군별 검색 신호어(없으면 search: true 전부)
    group_section: dict[str, str] = field(default_factory=dict)

    def build_queries(self) -> list[Query]:
        queries = []
        for lang in LOCALES:
            for group, mode in self.group_search.items():
                names = self.group_signals.get(group)
                chosen = [s for s in self.signals if (s.name in names if names else s.search)]
                signal_chunks = _chunk([t for s in chosen for t in getattr(s, lang)[:SEARCH_TERMS]], SIGNAL_WORDS)
                section = self.group_section.get(group, "")
                terms = [t for i in self.items if i.group == group for t in getattr(i, lang)[:SEARCH_TERMS]]
                for chunk in _chunk(terms, ITEM_WORDS):
                    if mode == "item":
                        queries.append(_query(_any(chunk), lang, False, section))
                    else:
                        queries += [
                            _query(f"{_any(signals)} {_any(chunk)}", lang, True, section) for signals in signal_chunks
                        ]
            for company in self.watch:
                if getattr(company, lang):
                    queries.append(_query(_any(getattr(company, lang)[:SEARCH_TERMS]), lang, False))
        return queries


def _words(term: str) -> int:
    return len(re.split(r"[\s\-]+", term))


def _chunk(terms: list[str], limit: int) -> list[list[str]]:
    terms = [t for t in terms if "*" not in t]  # 우리 문법이라 구글 검색어로는 쓰지 않는다
    chunks: list[list[str]] = []
    size = 0
    for term in dict.fromkeys(terms):
        if not chunks or size + _words(term) > limit:
            chunks.append([])
            size = 0
        chunks[-1].append(term)
        size += _words(term)
    return chunks


def _any(terms: list[str]) -> str:
    return "(" + " OR ".join(f'"{t}"' if _words(t) > 1 else t for t in terms) + ")"


def _query(text: str, lang: str, has_signal: bool, section: str = "") -> Query:
    params = urlencode({"q": f"{text} when:1d", **LOCALES[lang]})
    return Query(f"https://news.google.com/rss/search?{params}", has_signal, section)


def _strings(raw, where: str) -> list[str]:
    if raw is None:
        return []
    if not isinstance(raw, list):
        raise ConfigError(f"{where}: [단어, 단어] 형태의 목록이어야 합니다")
    out = []
    for value in raw:
        if isinstance(value, (dict, list, bool)) or value is None or not str(value).strip():
            raise ConfigError(f"{where}: 잘못된 값이 있습니다 ({value!r})")
        out.append(str(value).strip())
    return out


def _flag(entry: dict, key: str, where: str) -> bool:
    if not isinstance(entry.get(key), bool):
        raise ConfigError(f"{where}: {key}는 true 또는 false여야 합니다")
    return entry[key]


def _entries(raw, where: str) -> list[dict]:
    if not isinstance(raw, list) or not raw:
        raise ConfigError(f"{where}: 항목이 하나 이상 있어야 합니다")
    for entry in raw:
        if not isinstance(entry, dict) or not entry.get("name"):
            raise ConfigError(f"{where}: name이 없는 항목이 있습니다")
    return raw


def _terms(entry: dict, where: str) -> tuple[list[str], list[str]]:
    ko, en = _strings(entry.get("ko"), f"{where} ko"), _strings(entry.get("en"), f"{where} en")
    if not ko and not en:
        raise ConfigError(f"{where}: ko나 en 단어가 하나는 있어야 합니다")
    return ko, en


def _section(raw: dict, key: str, allowed) -> dict:
    section = raw.get(key) or {}
    if not isinstance(section, dict):
        raise ConfigError(f"{key}: 형식이 잘못됐습니다")
    for name in section:
        if name not in allowed:
            raise ConfigError(f"{key}: 모르는 항목입니다 ({name})")
    return section


def parse_config(raw) -> Config:
    if not isinstance(raw, dict):
        raise ConfigError("설정 파일이 비어 있거나 형식이 잘못됐습니다")

    settings = dict(SETTINGS)
    for key, value in _section(raw, "settings", SETTINGS).items():
        if type(value) is not int or value < 0 or (key == "digest_hour" and value > 23):
            raise ConfigError(f"settings {key}: 숫자가 잘못됐습니다 ({value!r})")
        settings[key] = value

    signals = []
    for entry in _entries(raw.get("signals"), "signals"):
        where = f"신호어 '{entry['name']}'"
        ko, en = _terms(entry, where)
        signals.append(
            Signal(str(entry["name"]), _flag(entry, "instant", where), _flag(entry, "search", where), ko, en)
        )

    items, group_search, group_signals, group_section = [], {}, {}, {}
    signal_names = {s.name for s in signals}
    for group in _entries(raw.get("groups"), "groups"):
        name, where = str(group["name"]), f"품목군 '{group['name']}'"
        if name in group_search:
            raise ConfigError(f"{where}: 이름이 겹칩니다")
        if group.get("search") not in ("signal", "item"):
            raise ConfigError(f"{where}: search는 signal 또는 item여야 합니다")
        group_search[name] = group["search"]
        instant = _flag(group, "instant", where)
        if "search_signals" in group:
            chosen = _strings(group["search_signals"], f"{where} search_signals")
            unknown = [n for n in chosen if n not in signal_names]
            if unknown or not chosen:
                raise ConfigError(f"{where} search_signals: 없는 신호어입니다 ({', '.join(unknown) or '비어 있음'})")
            if group["search"] != "signal":
                raise ConfigError(f"{where}: search_signals는 search: signal 품목군에만 씁니다")
            group_signals[name] = chosen
        section = group.get("section") or ""
        if not isinstance(section, str):
            raise ConfigError(f"{where}: section은 글자여야 합니다")
        group_section[name] = section.strip()
        for entry in _entries(group.get("items"), where):
            spot = f"{where} 품목 '{entry['name']}'"
            ko, en = _terms(entry, spot)
            stocks = _strings(entry.get("stocks"), f"{spot} stocks")
            items.append(Item(str(entry["name"]), name, instant, ko, en, stocks, group_section[name]))

    raw_filters = _section(raw, "filters", FILTERS)
    filters = {key: _strings(raw_filters.get(key), f"filters {key}") for key in FILTERS}

    watch = []
    for entry in raw.get("watch") or []:
        if not isinstance(entry, dict) or not entry.get("name"):
            raise ConfigError("watch: name이 없는 항목이 있습니다")
        ko, en = _terms(entry, f"관심 기업 '{entry['name']}'")
        watch.append(Watch(str(entry["name"]), ko, en))

    config = Config(settings, signals, items, group_search, filters, watch, group_signals, group_section)
    count = len(config.build_queries())
    if count > MAX_QUERIES:
        raise ConfigError(
            f"검색 요청이 {count}건으로 한도({MAX_QUERIES}건)를 넘습니다. 품목어나 신호어를 줄여 주세요"
        )
    return config


def load_config(path: Path) -> Config:
    try:
        raw = yaml.safe_load(Path(path).read_text(encoding="utf-8-sig"))
    except OSError as e:
        raise ConfigError(f"설정 파일을 열 수 없습니다: {Path(path).name}") from e
    except (yaml.YAMLError, UnicodeDecodeError) as e:
        mark = getattr(e, "problem_mark", None)
        line = f" ({mark.line + 1}번째 줄 근처)" if mark else ""
        raise ConfigError(f"설정 파일 문법이 잘못됐습니다{line}") from e
    return parse_config(raw)
