#!/usr/bin/env python3
"""仓库浏览量曲线：拉 GitHub 流量 API，把每日浏览量存进 docs/views-data.json，
并重画 docs/views-chart.svg（浅色）与 docs/views-chart-dark.svg（深色）。

由 .github/workflows/views-chart.yml 每天调用一次。环境变量：
  VIEWS_TOKEN       有该仓库流量读取权限的令牌（细粒度 PAT：Administration 只读）
  GITHUB_REPOSITORY owner/repo（Actions 自动提供）
  VIEWS_API_JSON    可选：本地测试时用一份保存好的 API 响应代替联网请求

流量 API 只返回最近 14 天，所以必须每天攒；中断超过 14 天的日期补不回来。
"""
from __future__ import annotations

import json
import os
import sys
import urllib.request
from datetime import date, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA_FILE = ROOT / "docs" / "views-data.json"
MAX_DAYS = 180  # 图上最多画最近多少天


def fetch_views(repo: str, token: str) -> list[dict]:
    stub = os.environ.get("VIEWS_API_JSON")
    if stub:
        return json.loads(Path(stub).read_text(encoding="utf-8")).get("views", [])
    req = urllib.request.Request(
        f"https://api.github.com/repos/{repo}/traffic/views",
        headers={
            "Authorization": f"Bearer {token}",
            "Accept": "application/vnd.github+json",
            "User-Agent": "CilantroTab-views-chart",
        },
    )
    with urllib.request.urlopen(req, timeout=30) as resp:
        return json.loads(resp.read().decode("utf-8")).get("views", [])


def load_data() -> dict:
    if DATA_FILE.is_file():
        try:
            return json.loads(DATA_FILE.read_text(encoding="utf-8"))
        except ValueError:
            pass
    return {}


def render(days: list[str], counts: list[int], dark: bool, out: Path) -> None:
    """days/counts 为等长的每日浏览量；图画的是累计曲线。"""
    if dark:
        bg, fg, muted, grid, axis, line = "#0d1117", "#e6edf3", "#8b949e", "#21262d", "#30363d", "#2fd67c"
    else:
        bg, fg, muted, grid, axis, line = "#ffffff", "#1f2328", "#59636e", "#e3e8ee", "#d1d9e0", "#1f883d"
    W, H, L, R, T, B = 820, 440, 64, 20, 44, 56
    iw, ih = W - L - R, H - T - B
    cum, s = [], 0
    for v in counts:
        s += v
        cum.append(s)
    total = cum[-1] if cum else 0
    today = counts[-1] if counts else 0
    parts = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}">',
        f'<rect width="{W}" height="{H}" fill="{bg}"/>',
        f'<text x="{W // 2}" y="26" fill="{fg}" font-size="16" font-weight="600" '
        f'text-anchor="middle" font-family="sans-serif">Repository Views</text>',
    ]
    if len(days) >= 2:
        mx = max(cum) * 1.08 or 1
        n = len(days)

        def X(i: int) -> float:
            return L + iw * i / (n - 1)

        def Y(v: float) -> float:
            return T + ih * (1 - v / mx)

        for f in (0, 0.25, 0.5, 0.75, 1.0):
            y = T + ih * (1 - f)
            val = mx * f
            lab = f"{val / 1000:.1f}k" if val >= 1000 else f"{val:.0f}"
            parts.append(
                f'<line x1="{L}" y1="{y:.0f}" x2="{W - R}" y2="{y:.0f}" stroke="{grid}"/>'
                f'<text x="{L - 8}" y="{y + 4:.0f}" fill="{muted}" font-size="11" '
                f'text-anchor="end" font-family="sans-serif">{lab}</text>')
        pts = " ".join(f"{X(i):.1f},{Y(v):.1f}" for i, v in enumerate(cum))
        area = (f"M{X(0):.1f},{Y(cum[0]):.1f} "
                + " ".join(f"L{X(i):.1f},{Y(v):.1f}" for i, v in enumerate(cum))
                + f" L{X(n - 1):.1f},{T + ih} L{X(0):.1f},{T + ih} Z")
        parts.append(f'<path d="{area}" fill="{line}" opacity="0.12"/>')
        parts.append(f'<polyline points="{pts}" fill="none" stroke="{line}" stroke-width="2.2"/>')
        seen_months = set()
        for i, d in enumerate(days):
            ym = d[:7]
            if ym not in seen_months:
                seen_months.add(ym)
                parts.append(
                    f'<text x="{X(i):.0f}" y="{T + ih + 22}" fill="{muted}" font-size="11" '
                    f'text-anchor="middle" font-family="sans-serif">{d[5:7]}/{d[:4]}</text>')
    else:
        parts.append(
            f'<text x="{W // 2}" y="{H // 2}" fill="{muted}" font-size="14" '
            f'text-anchor="middle" font-family="sans-serif">Collecting data…</text>')
    parts.append(f'<line x1="{L}" y1="{T}" x2="{L}" y2="{T + ih}" stroke="{axis}"/>')
    parts.append(f'<line x1="{L}" y1="{T + ih}" x2="{W - R}" y2="{T + ih}" stroke="{axis}"/>')
    parts.append(
        f'<text x="16" y="{T + ih / 2}" fill="{muted}" font-size="11" font-family="sans-serif" '
        f'transform="rotate(-90 16 {T + ih / 2})" text-anchor="middle">Total views</text>')
    parts.append(
        f'<text x="{W - R}" y="{H - 12}" fill="{line}" font-size="11" font-family="sans-serif" '
        f'text-anchor="end">total {total:,} · today {today}</text>')
    parts.append("</svg>")
    out.write_text("\n".join(parts), encoding="utf-8")


def main() -> int:
    repo = os.environ.get("GITHUB_REPOSITORY", "")
    token = os.environ.get("VIEWS_TOKEN", "")
    if not repo:
        print("GITHUB_REPOSITORY 未设置", file=sys.stderr)
        return 1
    try:
        views = fetch_views(repo, token)
    except Exception as e:  # noqa: BLE001 - 拉取失败不改任何文件，下次重试
        print(f"拉取流量数据失败：{e}", file=sys.stderr)
        return 1
    data = load_data()
    for item in views:
        day = str(item.get("timestamp", ""))[:10]
        if day:
            data[day] = {"count": int(item.get("count", 0)),
                         "uniques": int(item.get("uniques", 0))}
    DATA_FILE.parent.mkdir(parents=True, exist_ok=True)
    DATA_FILE.write_text(json.dumps(data, ensure_ascii=False, indent=1, sort_keys=True),
                         encoding="utf-8")
    days = sorted(data)[-MAX_DAYS:]
    counts = [int(data[d].get("count", 0)) for d in days]
    render(days, counts, dark=False, out=ROOT / "docs" / "views-chart.svg")
    render(days, counts, dark=True, out=ROOT / "docs" / "views-chart-dark.svg")
    print(f"已更新：{len(data)} 天数据，图中 {len(days)} 天，累计 {sum(counts)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
