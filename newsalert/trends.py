"""주간 소비재 검색량 보고(네이버 검색어 트렌드).

검색량은 제품마다 따로 요청해 '조회 기간 최고 주 = 100'인 상대값이다. 제품끼리 크기는 비교하지 않고
제품 안에서의 변화(전주 대비, 4주 평균 대비, 연속 상승·하락)만 본다.
"""
from __future__ import annotations

import io
import os
from dataclasses import dataclass
from datetime import date, timedelta
from html import escape
from pathlib import Path

import requests
import yaml

URL = "https://naverapihub.apigw.ntruss.com/search-trend/v1/search"
FETCH_WEEKS = 52  # 표에는 4주 평균까지, 차트에는 최근 chart_weeks주만
HOT, COLD = 0.3, -0.3  # 4주 평균 대비 ±30%
STREAK = 3
FLOOR = 1.0  # 4주 평균이 이보다 작으면 검색이 거의 없어 비율을 내지 않는다
HINTS = {401: "키가 잘못됨", 403: "API 사용 권한 없음", 429: "호출 한도 초과"}


class TrendError(Exception):
    """사용자에게 그대로 보여 줄 수 있는 오류. 키나 응답 본문은 담지 않는다."""


@dataclass
class Product:
    name: str
    keywords: list[str]
    stock: str = ""


@dataclass
class Row:
    product: Product
    weeks: list[date]
    values: list[float]

    @property
    def last(self) -> float:
        return self.values[-1]

    @property
    def wow(self) -> float | None:
        prev = self.values[-2] if len(self.values) > 1 else 0
        return self.last / prev - 1 if prev >= FLOOR else None

    @property
    def vs4(self) -> float | None:
        prev = self.values[-5:-1]
        mean = sum(prev) / len(prev) if len(prev) == 4 else 0
        return self.last / mean - 1 if mean >= FLOOR else None

    @property
    def streak(self) -> int:
        """연속 상승 주 수(양수) 또는 하락 주 수(음수)."""
        count, sign = 0, 0
        for a, b in zip(self.values[-2::-1], self.values[::-1]):
            step = (b > a) - (b < a)
            if step == 0 or (sign and step != sign):
                break
            sign, count = step, count + 1
        return count * sign

    @property
    def flag(self) -> str:
        vs4, streak = self.vs4, self.streak
        if (vs4 is not None and vs4 >= HOT) or streak >= STREAK:
            return "🔥"
        if (vs4 is not None and vs4 <= COLD) or streak <= -STREAK:
            return "⚠️"
        return "•"


def load_products(path: Path) -> tuple[list[Product], int]:
    try:
        raw = yaml.safe_load(Path(path).read_text(encoding="utf-8-sig")) or {}
    except (OSError, yaml.YAMLError, UnicodeDecodeError) as e:
        raise TrendError(f"{Path(path).name}를 읽을 수 없습니다") from e
    weeks = raw.get("chart_weeks", 26)
    if type(weeks) is not int or not 8 <= weeks <= FETCH_WEEKS:
        raise TrendError(f"chart_weeks는 8~{FETCH_WEEKS} 사이 숫자여야 합니다")
    products = []
    for entry in raw.get("products") or []:
        if not isinstance(entry, dict) or not entry.get("name"):
            raise TrendError("products: name이 없는 항목이 있습니다")
        words = entry.get("keywords") or [entry["name"]]
        if not isinstance(words, list) or not 1 <= len(words) <= 20 or not all(isinstance(w, str) and w.strip() for w in words):
            raise TrendError(f"'{entry['name']}' keywords는 단어 1~20개 목록이어야 합니다")
        products.append(Product(str(entry["name"]), [w.strip() for w in words], str(entry.get("stock") or "")))
    if not products:
        raise TrendError("products가 비어 있습니다")
    return products, weeks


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

    def weekly(self, product: Product, start: date, end: date) -> Row:
        body = {
            "startDate": start.isoformat(), "endDate": end.isoformat(), "timeUnit": "week",
            "keywordGroups": [{"groupName": product.name, "keywords": product.keywords}],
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
        found = {date.fromisoformat(d["period"]): float(d["ratio"]) for d in data["results"][0]["data"]}
        # 검색이 없던 주는 응답에서 빠지므로 0으로 채운다
        weeks = [start + timedelta(weeks=i) for i in range(FETCH_WEEKS)]
        return Row(product, weeks, [found.get(w, 0.0) for w in weeks])


def _pct(value: float | None) -> str:
    return "-" if value is None else f"{value:+.0%}"


def report(rows: list[Row]) -> str:
    end = rows[0].weeks[-1] + timedelta(days=6)
    lines = [
        f"📊 <b>주간 소비재 검색량 {rows[0].weeks[-1]:%m/%d}~{end:%m/%d}</b>",
        "네이버 검색량, 제품마다 최근 1년 최고 주 = 100",
        "",
    ]
    order = {"🔥": 0, "⚠️": 2, "•": 1}
    for row in sorted(rows, key=lambda r: (order[r.flag], -(r.vs4 or 0))):
        stock = f" ({escape(row.product.stock)})" if row.product.stock else ""
        streak = row.streak
        run = f" · {abs(streak)}주 연속 {'상승' if streak > 0 else '하락'}" if abs(streak) >= 2 else ""
        lines.append(
            f"{row.flag} <b>{escape(row.product.name)}</b>{stock} {row.last:.0f} · "
            f"전주 {_pct(row.wow)} · 4주 평균 대비 {_pct(row.vs4)}{run}"
        )
    lines += ["", "🔥 4주 평균보다 30% 이상 높거나 3주 연속 상승 · ⚠️ 그 반대"]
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

    cols = 2 if len(rows) <= 4 else 3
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
        mark = {"🔥": "▲ ", "⚠️": "▼ "}.get(row.flag, "")  # 차트 글꼴에는 이모지가 없다
        ax.set_title(f"{mark}{row.product.name}  4주 대비 {_pct(row.vs4)}",
                     loc="left", fontsize=11, color=ink)
        ax.set_ylim(0, max(max(ys) * 1.15, 5))
        ax.grid(axis="y", color=grid, linewidth=0.8)
        ax.tick_params(colors=muted, labelsize=8, length=0)
        for side in ("top", "right", "left"):
            ax.spines[side].set_visible(False)
        ax.spines["bottom"].set_color(grid)
        ax.xaxis.set_major_formatter(matplotlib.dates.DateFormatter("%m/%d"))
        ax.xaxis.set_major_locator(matplotlib.dates.MonthLocator(interval=2))
    fig.suptitle(f"네이버 주간 검색량 (최근 {weeks}주, 제품마다 1년 최고 = 100)", x=0.01, ha="left", fontsize=12, color=muted)
    fig.tight_layout()
    buffer = io.BytesIO()
    fig.savefig(buffer, format="png", dpi=150, facecolor="white")
    plt.close(fig)
    return buffer.getvalue()


def build(path: Path, naver: Naver, today: date) -> tuple[str, bytes]:
    products, weeks = load_products(path)
    start, end = week_range(today)
    rows = [naver.weekly(p, start, end) for p in products]
    return report(rows), chart(rows, weeks)
