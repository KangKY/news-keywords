"""주간 "새로 뜨는 소비재 후보" 보고.

최근 기사 제목에서 이름을 뽑고, 네이버 검색량이 실제로 느는 것만 남긴다.
검색량은 기준 검색어와 함께 요청한다. 변화는 '1년 최고 주 = 100'으로, 규모는 기준 검색어 대비로 본다.
"""
from __future__ import annotations

import io
import os
import re
from dataclasses import dataclass
from datetime import date, timedelta
from html import escape
from pathlib import Path

import requests
import yaml

from .config import Config
from .grouping import normalize

URL = "https://naverapihub.apigw.ntruss.com/search-trend/v1/search"
FETCH_WEEKS = 52
RECENT = 8  # 이 기간 전에는 거의 검색되지 않았으면 '새로 등장'으로 본다
HOT = 0.3  # 4주 평균 대비 +30%
STREAK = 3
NEW = 0.2  # 예전 평균이 지금의 20%보다 작으면 새로 등장
LIMITS = {  # 설정 이름: (기본값, 최소, 최대)
    "chart_weeks": (26, 8, FETCH_WEEKS),
    "max_candidates": (60, 1, 200),
    "max_report": (9, 1, 12),
    "min_share": (3, 0, 100),
    "max_share": (5000, 100, 1000000),
}
QUOTED = re.compile(r"[‘'“\"]([^‘’'“”\"]{2,16})[’'”\"]")
LEADING = re.compile(r"^([가-힣A-Za-z0-9&·.]{2,14}(?: [가-힣A-Za-z0-9&·.]{2,10})?)(?:\([^)]*\))?\s*,\s")
# 이름이 아니라 문장 조각인 경우 (조사·어미로 끝남, 숫자·단위)
PHRASE = re.compile(r"(?:다|요|까|네|죠|는|은|을|를|에서|에게|으로|하고|하는|하기|시대|열풍|효과|전략|시장|업계|뉴스|세일|페스티벌|축제|어워즈|구도|신경전)$|\d+(?:%|원|만|억|조|개|종|월|일|년|분기|위)|^\d+$")
HINTS = {401: "키가 잘못됨", 403: "API 사용 권한 없음", 429: "호출 한도 초과"}


class TrendError(Exception):
    """사용자에게 그대로 보여 줄 수 있는 오류. 키나 응답 본문은 담지 않는다."""


@dataclass
class Options:
    chart_weeks: int
    max_candidates: int
    max_report: int
    min_share: int
    max_share: int
    benchmark: str
    ignore: set[str]


@dataclass
class Candidate:
    name: str
    count: int  # 기사 수
    title: str
    link: str
    firms: list[str]  # 기사 제목에 함께 나온 알려진 회사


@dataclass
class Row:
    candidate: Candidate
    weeks: list[date]
    values: list[float]  # 1년 최고 주 = 100
    share: float  # 최근 4주 검색량이 기준 검색어의 몇 %인가

    @property
    def last(self) -> float:
        return self.values[-1]

    @property
    def wow(self) -> float | None:
        prev = self.values[-2] if len(self.values) > 1 else 0
        return self.last / prev - 1 if prev > 0 else None

    @property
    def vs4(self) -> float | None:
        prev = self.values[-5:-1]
        mean = sum(prev) / len(prev) if len(prev) == 4 else 0
        return self.last / mean - 1 if mean > 0 else None

    @property
    def streak(self) -> int:
        """연속 상승 주 수."""
        count = 0
        for a, b in zip(self.values[-2::-1], self.values[::-1]):
            if b <= a:
                break
            count += 1
        return count

    @property
    def fresh(self) -> bool:
        old = self.values[:-RECENT]
        now = sum(self.values[-2:]) / 2
        return bool(old) and now > 0 and sum(old) / len(old) < now * NEW

    @property
    def rising(self) -> bool:
        if self.last <= 0:
            return False
        return self.vs4 is None or self.vs4 >= HOT or (self.streak >= STREAK and self.vs4 > 0)


def load_options(path: Path) -> Options:
    try:
        raw = yaml.safe_load(Path(path).read_text(encoding="utf-8-sig")) or {}
    except (OSError, yaml.YAMLError, UnicodeDecodeError) as e:
        raise TrendError(f"{Path(path).name}를 읽을 수 없습니다") from e
    if not isinstance(raw, dict):
        raise TrendError(f"{Path(path).name} 형식이 잘못됐습니다")
    unknown = set(raw) - {*LIMITS, "benchmark", "ignore"}
    if unknown:
        raise TrendError(f"모르는 항목입니다 ({', '.join(map(str, unknown))})")
    numbers = {}
    for key, (default, low, high) in LIMITS.items():
        value = raw.get(key, default)
        if type(value) is not int or not low <= value <= high:
            raise TrendError(f"{key}는 {low}~{high} 사이 숫자여야 합니다")
        numbers[key] = value
    benchmark = raw.get("benchmark")
    if not isinstance(benchmark, str) or not benchmark.strip():
        raise TrendError("benchmark에 기준 검색어를 적어 주세요")
    words: list[str] = []
    ignore = raw.get("ignore") or []
    if not isinstance(ignore, list):
        raise TrendError("ignore는 목록이어야 합니다")
    for entry in ignore:
        words += map(str, entry if isinstance(entry, list) else [entry])
    return Options(**numbers, benchmark=benchmark.strip(), ignore={normalize(w) for w in [*words, benchmark]})


def candidates(state: dict, config: Config, options: Options) -> list[Candidate]:
    """소비재 기사 제목에서 이름 후보를 뽑는다. 기사가 많은 순."""
    firms = {*config.filters["companies"], *(s for i in config.items for s in i.stocks)}
    known = options.ignore | {normalize(f) for f in firms}
    patterns = [x.pattern for x in [*config.signals, *config.watch]]
    items = {normalize(t) for i in config.items for t in i.ko + i.en}
    found: dict[str, dict] = {}
    for article in state["articles"].values():
        group = state["groups"].get(article["group"])
        if not group or not group.get("section") or not re.search("[가-힣]", article["title"]):
            continue
        title = re.sub(r"^.*?::\s*", "", article["title"])  # "화장품신문 :: 제목"
        title = re.sub(r"\[[^\]]*\]|【[^】]*】", " ", title).strip()
        lead = LEADING.match(title)
        names = QUOTED.findall(title) + ([lead.group(1)] if lead else [])
        for name in {normalize(n): n.strip(" .,…!?") for n in names}.values():
            key = normalize(name)
            if (
                len(key) < 2 or len(name.split()) > 3 or key in known or key in items or PHRASE.search(name)
                or any(p.search(name) for p in patterns)
            ):
                continue
            entry = found.setdefault(key, {"name": name, "count": 0, "group": group, "title": title, "firms": set()})
            entry["count"] += 1
            entry["firms"] |= {f for f in firms if f in title and f != name}
    ranked = sorted(found.values(), key=lambda e: -e["count"])[: options.max_candidates]
    return [Candidate(e["name"], e["count"], e["title"], e["group"]["link"], sorted(e["firms"])) for e in ranked]


def load_env(path: Path) -> None:
    """로컬 실행용: 환경변수가 없을 때만 .env에서 채운다. 값은 출력하지 않는다."""
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        key, eq, value = line.partition("=")
        if eq and not key.strip().startswith("#") and not os.environ.get(key.strip()):
            os.environ[key.strip()] = value.strip()


def week_range(today: date) -> tuple[date, date]:
    """끝난 마지막 주(월~일)까지 FETCH_WEEKS주."""
    end = today - timedelta(days=today.weekday() + 1)
    return end - timedelta(weeks=FETCH_WEEKS) + timedelta(days=1), end


class Naver:
    def __init__(self, key_id: str, key: str, session: requests.Session | None = None):
        self._headers = {"X-NCP-APIGW-API-KEY-ID": key_id.strip(), "X-NCP-APIGW-API-KEY": key.strip()}
        self._session = session or requests.Session()

    def weekly(self, candidate: Candidate, benchmark: str, start: date, end: date) -> Row:
        body = {
            "startDate": start.isoformat(), "endDate": end.isoformat(), "timeUnit": "week",
            "keywordGroups": [
                {"groupName": "candidate", "keywords": [candidate.name]},
                {"groupName": "benchmark", "keywords": [benchmark]},
            ],
        }
        problem = None
        try:
            response = self._session.post(URL, headers=self._headers, json=body, timeout=30)
            data = response.json() if response.status_code == 200 else None
        except (requests.RequestException, ValueError) as e:
            problem = type(e).__name__
        if problem:  # 요청 헤더에 키가 있으므로 원래 예외를 딸려 보내지 않는다
            raise TrendError(f"네이버 연결 실패 ({problem})")
        if data is None:
            status = response.status_code
            raise TrendError(f"네이버 오류 {status}: {HINTS.get(status, '기타')}")
        # 검색이 없던 주는 응답에서 빠지므로 0으로 채운다
        weeks = [start + timedelta(weeks=i) for i in range(FETCH_WEEKS)]
        series = []
        for result in data["results"]:
            found = {date.fromisoformat(d["period"]): float(d["ratio"]) for d in result["data"]}
            series.append([found.get(w, 0.0) for w in weeks])
        values, base = series
        peak, base_recent = max(values), sum(base[-4:])
        share = sum(values[-4:]) / base_recent * 100 if base_recent else 0.0
        return Row(candidate, weeks, [v / peak * 100 if peak else 0.0 for v in values], share)


def _pct(value: float | None) -> str:
    return "-" if value is None else f"{value:+.0%}"


def _size(share: float, benchmark: str) -> str:
    return f"{benchmark}의 {share / 100:.1f}배" if share >= 100 else f"{benchmark}의 {share:.0f}%"


def report(rows: list[Row], checked: int, failed: int, options: Options, end: date) -> str:
    start = end - timedelta(days=6)
    lines = [
        f"🌱 <b>새로 뜨는 소비재 후보 {start:%m/%d}~{end:%m/%d}</b>",
        f"뉴스에 나온 이름 {checked}개 중 네이버 검색이 느는 {len(rows)}개",
    ]
    if failed:
        lines.append(f"(조회 실패 {failed}개)")
    for row in rows:
        c = row.candidate
        change = f"4주 평균 대비 {_pct(row.vs4)}" if row.vs4 is not None else "4주 전까지 검색 없음"
        run = f" · {row.streak}주 연속 상승" if row.streak >= 2 else ""
        firms = f" · 함께 나온 회사: {escape(', '.join(c.firms[:3]))}" if c.firms else ""
        lines += [
            "",
            f"{'🆕' if row.fresh else '🔥'} <b>{escape(c.name)}</b> {change}{run}",
            f"검색 규모 {escape(_size(row.share, options.benchmark))} · 기사 {c.count}건{firms}",
            f'<a href="{escape(c.link, quote=True)}">{escape(c.title[:80])}</a>',
        ]
    lines += ["", "🆕 두 달 전까지 거의 검색되지 않던 이름 · 🔥 검색이 늘고 있는 이름"] if rows else ["", "이번 주는 조건에 맞는 이름이 없습니다."]
    return "\n".join(lines)


def chart(rows: list[Row], weeks: int) -> bytes:
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib import font_manager

    installed = {f.name for f in font_manager.fontManager.ttflist}
    plt.rcParams["font.family"] = next(
        (f for f in ("NanumGothic", "Malgun Gothic", "AppleGothic") if f in installed), "sans-serif"
    )
    plt.rcParams["axes.unicode_minus"] = False
    ink, muted, grid, line = "#1f1f1f", "#6b6b6b", "#e7e7e7", "#257de0"

    cols = min(len(rows), 2 if len(rows) <= 4 else 3)
    rows_n = -(-len(rows) // cols)
    fig, axes = plt.subplots(rows_n, cols, figsize=(4.2 * cols, 2.6 * rows_n), squeeze=False, sharex=True)
    for ax in axes.flat[len(rows):]:
        ax.set_visible(False)
    for index in range(len(rows)):
        if index + cols >= len(rows):  # 아래 칸이 비어 있으면 이 칸에 날짜를 단다
            axes.flat[index].xaxis.set_tick_params(labelbottom=True)
    for ax, row in zip(axes.flat, rows):
        xs, ys = row.weeks[-weeks:], row.values[-weeks:]
        ax.plot(xs, ys, color=line, linewidth=2)
        ax.plot(xs[-1], ys[-1], "o", color=line, markersize=7, markeredgecolor="white", markeredgewidth=2)
        ax.annotate(f"{ys[-1]:.0f}", (xs[-1], ys[-1]), xytext=(6, 0), textcoords="offset points",
                    va="center", fontsize=9, color=ink)
        ax.set_title(f"{row.candidate.name}  4주 대비 {_pct(row.vs4)}",
                     loc="left", fontsize=11, color=ink)
        ax.set_ylim(0, max(max(ys) * 1.15, 5))
        ax.grid(axis="y", color=grid, linewidth=0.8)
        ax.tick_params(colors=muted, labelsize=8, length=0)
        for side in ("top", "right", "left"):
            ax.spines[side].set_visible(False)
        ax.spines["bottom"].set_color(grid)
        ax.xaxis.set_major_formatter(matplotlib.dates.DateFormatter("%m/%d"))
        ax.xaxis.set_major_locator(matplotlib.dates.MonthLocator(interval=2))
    note = f"네이버 주간 검색량 (최근 {weeks}주, 이름마다 1년 최고 = 100)"
    fig.suptitle(note, x=0.01, ha="left", fontsize=12 if cols > 1 else 9, color=muted)
    fig.tight_layout()
    buffer = io.BytesIO()
    fig.savefig(buffer, format="png", dpi=150, facecolor="white")
    plt.close(fig)
    return buffer.getvalue()


def build(path: Path, config: Config, state: dict, naver: Naver, today: date) -> tuple[str, bytes | None]:
    options = load_options(path)
    start, end = week_range(today)
    names = candidates(state, config, options)
    rows, errors = [], []
    for candidate in names:
        try:
            rows.append(naver.weekly(candidate, options.benchmark, start, end))
        except TrendError as e:
            errors.append(e)
            if len(errors) >= 5 and not rows:  # 키나 연결 문제면 더 해 봐야 같다
                break
    if errors and not rows:
        raise errors[0]
    rising = [r for r in rows if r.rising and options.min_share <= r.share <= options.max_share]
    rising.sort(key=lambda r: (r.fresh, r.vs4 if r.vs4 is not None else float("inf")), reverse=True)
    rising = rising[: options.max_report]
    return report(rising, len(names), len(errors), options, end), chart(rising, options.chart_weeks) if rising else None
