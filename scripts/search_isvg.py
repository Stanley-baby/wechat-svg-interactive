#!/usr/bin/env python3
"""Search verified iSVG brand cases locally and optionally live from www.isvg.com."""

from __future__ import annotations

import argparse
import html
import json
import re
import sys
import urllib.request
from pathlib import Path

INDEX_PATH = Path(__file__).resolve().parent.parent / "references" / "isvg-case-index.md"
ISVG_LIST_URL = "https://www.isvg.com/?page={page}&list_id=contentgridviewv2_8d05d92c"

CATEGORY_MAP = {
    "expand": "点击展开",
    "explode": "产品拆解",
    "parallax": "视差滑动",
    "swipe": "横向画廊",
    "line": "一条线路径动画",
    "marquee": "一条线路径动画",
    "auto": "点缀微动效",
    "editorial": "品牌方法论",
}


def parse_local_index(path: Path) -> list[dict]:
    if not path.is_file():
        return []
    items: list[dict] = []
    current_section = ""
    link_re = re.compile(r"\[([^\]]+)\]\((https?://[^)]+)\)")
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if line.startswith("## "):
            current_section = line[3:].strip()
            continue
        if not line.startswith("|") or line.startswith("| ---") or line.startswith("| 品牌"):
            continue
        cols = [c.strip() for c in line.strip("|").split("|")]
        if len(cols) < 3:
            continue
        brand = re.sub(r"\*+", "", cols[0]).strip()
        m = link_re.search(cols[1])
        if not m:
            continue
        title, url = m.group(1).strip(), m.group(2).strip()
        if len(cols) >= 5:
            tags, highlight, fidelity = cols[2], cols[3], cols[4]
        else:
            tags, highlight, fidelity = "品牌方法论拆解", cols[2], "方法论参考"
        items.append(
            {
                "source": "curated-index",
                "section": current_section,
                "brand": brand,
                "title": title,
                "url": url,
                "tags": tags,
                "highlight": highlight,
                "fidelity": fidelity,
            }
        )
    return items


def fetch_live_cases(pages: int = 3, timeout: int = 8) -> list[dict]:
    results: list[dict] = []
    seen: set[str] = set()
    for page in range(1, max(1, pages) + 1):
        url = ISVG_LIST_URL.format(page=page)
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        try:
            raw = urllib.request.urlopen(req, timeout=timeout).read().decode("utf-8", errors="ignore")
        except Exception as exc:
            print(f"Warning: live fetch failed on page {page}: {exc}", file=sys.stderr)
            continue
        for m in re.finditer(r'href=["\'](/case/[a-z0-9]+/)["\']', raw):
            rel = m.group(1)
            full_url = f"https://www.isvg.com{rel}"
            if full_url in seen:
                continue
            snippet = raw[m.start() : m.end() + 650]
            txt = html.unescape(re.sub(r"<[^>]+>", " ", snippet))
            txt = re.sub(r"\s+", " ", txt).strip()
            txt = re.sub(r'^href=["\'][^"\']+["\']>\s*', "", txt)
            parts = re.split(r"[｜|]", txt, maxsplit=2)
            if len(parts) < 3:
                continue
            title = parts[0].strip()
            tags = parts[1].strip()
            rest = parts[2].strip().split(" ", 1)
            brand = rest[0].strip()
            highlight = rest[1].strip()[:140] if len(rest) > 1 else ""
            seen.add(full_url)
            results.append(
                {
                    "source": f"isvg-live-p{page}",
                    "section": "Live iSVG",
                    "brand": brand,
                    "title": title,
                    "url": full_url,
                    "tags": tags,
                    "highlight": highlight,
                    "fidelity": "需按白名单规则评估 0 成本还原度",
                }
            )
    return results


def filter_items(items: list[dict], query: str, category: str) -> list[dict]:
    out = items
    if category:
        cat_key = CATEGORY_MAP.get(category.lower(), category)
        out = [x for x in out if cat_key.lower() in x["section"].lower() or category.lower() in x["section"].lower()]
    if query:
        terms = [t.strip().lower() for t in re.split(r"[\s,，/]+", query) if t.strip()]
        scored: list[tuple[int, dict]] = []
        for item in out:
            haystack = " ".join(
                [item["brand"], item["title"], item["tags"], item["highlight"], item["section"], item["fidelity"]]
            ).lower()
            hits = sum(1 for t in terms if t in haystack)
            if hits > 0:
                scored.append((hits, item))
        scored.sort(key=lambda pair: pair[0], reverse=True)
        out = [pair[1] for pair in scored]
    return out


def render_table(items: list[dict]) -> str:
    if not items:
        return "未匹配到 iSVG 参考案例。可尝试放宽关键词、加上 `--live --pages 5`，或使用联网搜索 `site:isvg.com <关键词>`。"
    lines = [
        "| 品牌 | iSVG 真实参考案例（点击预览） | 交互标签 | 借鉴亮点 | 0 成本还原说明 |",
        "| :--- | :--- | :--- | :--- | :--- |",
    ]
    for it in items:
        lines.append(
            f"| **{it['brand']}** | [{it['title']}]({it['url']}) | {it['tags']} | {it['highlight']} | {it['fidelity']} |"
        )
    return "\n".join(lines)


def main() -> int:
    ap = argparse.ArgumentParser(description="Search curated high-end iSVG cases and optional live iSVG pages.")
    ap.add_argument("-q", "--query", default="", help="Keywords (brand, effect, or theme), e.g. '喜茶 滚动' or '视差'")
    ap.add_argument(
        "-c",
        "--category",
        default="",
        choices=["", "expand", "explode", "parallax", "swipe", "line", "marquee", "auto", "editorial"],
        help="Filter by interaction family",
    )
    ap.add_argument("--live", action="store_true", help="Also scan live www.isvg.com listing pages")
    ap.add_argument("--pages", type=int, default=3, help="Number of live pages to fetch when --live is set (default 3)")
    ap.add_argument("-n", "--limit", type=int, default=6, help="Max results to return (default 6)")
    ap.add_argument("--format", choices=["table", "json"], default="table", help="Output format")
    args = ap.parse_args()

    items = parse_local_index(INDEX_PATH)
    if args.live:
        existing_urls = {it["url"] for it in items}
        for live_it in fetch_live_cases(pages=args.pages):
            if live_it["url"] not in existing_urls:
                items.append(live_it)
                existing_urls.add(live_it["url"])

    matched = filter_items(items, args.query, args.category)[: max(1, args.limit)]

    if args.format == "json":
        print(json.dumps({"count": len(matched), "items": matched}, ensure_ascii=False, indent=2))
    else:
        print(render_table(matched))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
