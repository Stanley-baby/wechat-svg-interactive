#!/usr/bin/env python3
"""Wrap a WeChat SVG/HTML interactive snippet into a standalone 375px mobile preview HTML."""

from __future__ import annotations

import argparse
import html
import json
import sys
from pathlib import Path

TEMPLATE = """<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8" />
<meta name="viewport" content="width=device-width, initial-scale=1.0" />
<title>{title} — 公众号 375px 预览</title>
<style>
  :root {{
    --shell-bg: #EFECE6;
    --bar-bg: #1C1B18;
    --bar-fg: #F5F1E8;
    --phone-bg: #FFFFFF;
    --article-fg: #222222;
    --article-muted: #7F7F7F;
    --border: rgba(0, 0, 0, 0.08);
  }}
  body.dark {{
    --shell-bg: #101010;
    --phone-bg: #191919;
    --article-fg: #E5E5E5;
    --article-muted: #8E8E93;
    --border: rgba(255, 255, 255, 0.08);
  }}
  * {{ box-sizing: border-box; }}
  body {{
    margin: 0;
    padding: 0 16px 48px;
    background: var(--shell-bg);
    font-family: 'PingFang SC', 'Noto Sans CJK SC', -apple-system, BlinkMacSystemFont, sans-serif;
    transition: background 0.2s ease;
  }}
  .toolbar {{
    position: sticky;
    top: 0;
    z-index: 20;
    max-width: 680px;
    margin: 0 auto 20px;
    padding: 12px 16px;
    background: var(--bar-bg);
    color: var(--bar-fg);
    border-radius: 0 0 14px 14px;
    display: flex;
    flex-wrap: wrap;
    gap: 8px;
    align-items: center;
    justify-content: space-between;
    box-shadow: 0 8px 24px rgba(0, 0, 0, 0.16);
  }}
  .meta {{
    font-size: 12px;
    opacity: 0.85;
  }}
  .actions {{
    display: flex;
    gap: 8px;
    flex-wrap: wrap;
  }}
  button {{
    border: 1px solid rgba(255, 255, 255, 0.18);
    background: rgba(255, 255, 255, 0.08);
    color: #FFFFFF;
    padding: 7px 12px;
    border-radius: 8px;
    font-size: 13px;
    cursor: pointer;
    font-family: inherit;
  }}
  button.primary {{
    background: #D4532A;
    border-color: #D4532A;
    font-weight: 600;
  }}
  button:hover {{ opacity: 0.92; }}
  .phone {{
    width: 375px;
    max-width: 100%;
    margin: 0 auto;
    background: var(--phone-bg);
    color: var(--article-fg);
    border-radius: 24px;
    border: 1px solid var(--border);
    box-shadow: 0 16px 48px rgba(0, 0, 0, 0.12);
    overflow: hidden;
    transition: background 0.2s ease, color 0.2s ease;
  }}
  .wechat-head {{
    padding: 20px 20px 12px;
    border-bottom: 1px solid var(--border);
  }}
  .wechat-title {{
    margin: 0 0 8px;
    font-size: 20px;
    line-height: 1.4;
    font-weight: 700;
  }}
  .wechat-sub {{
    font-size: 13px;
    color: var(--article-muted);
  }}
  .article-body {{
    padding: 18px 16px 28px;
  }}
  .prose {{
    margin: 0 0 16px;
    font-size: 15px;
    line-height: 1.75;
    color: var(--article-fg);
  }}
  .prose.muted {{
    color: var(--article-muted);
    font-size: 13px;
  }}
  .checklist {{
    max-width: 375px;
    margin: 16px auto 0;
    padding: 12px 16px;
    background: rgba(28, 27, 24, 0.06);
    border-radius: 12px;
    font-size: 12px;
    line-height: 1.7;
    color: #555;
  }}
  body.dark .checklist {{
    background: rgba(255, 255, 255, 0.06);
    color: #AAA;
  }}
  #toast {{
    position: fixed;
    bottom: 24px;
    left: 50%;
    transform: translateX(-50%);
    background: #1C1B18;
    color: #FFF;
    padding: 10px 18px;
    border-radius: 999px;
    font-size: 13px;
    opacity: 0;
    pointer-events: none;
    transition: opacity 0.2s ease;
  }}
  #toast.show {{ opacity: 1; }}
</style>
</head>
<body>
  <div class="toolbar">
    <div class="meta"><strong>375px 公众号预览</strong> · 源码 {size_kb} KB</div>
    <div class="actions">
      <button class="primary" onclick="copyRichText()">复制为富文本（粘到公众号）</button>
      <button onclick="replayModule()">重播交互</button>
      <button onclick="toggleDark()">深色模式</button>
    </div>
  </div>

  <main class="phone">
    <header class="wechat-head">
      <h1 class="wechat-title">{title}</h1>
      <div class="wechat-sub">微信公众号草稿预览 · 375px 视口模拟</div>
    </header>
    <article class="article-body">
      <p class="prose muted">（上方正文上下文占位：确认交互模块与正文段落的间距和视觉节奏是否舒适。）</p>
      <div id="module-stage"></div>
      <p class="prose muted" style="margin-top:16px;">（下方正文上下文占位：关键标题与参数请保留在真实 HTML 正文中，确保微信站内可搜索。）</p>
    </article>
  </main>

  <section class="checklist">
    <strong>发布前 3 项真机确认：</strong><br />
    1. 点击上方「复制为富文本」，粘贴进公众号后台草稿箱（勿经二次清洗工具）；<br />
    2. 用 <strong>iOS + Android 真机微信</strong> 预览点按与滑动效果（勿以电脑端微信为准）；<br />
    3. 切换「深色模式」并确认所有图片链接已替换为 <code>mmbiz.qpic.cn</code>。
  </section>

  <div id="toast">已复制为富文本，可直接 Cmd+V 粘贴到公众号草稿箱</div>

  <script>
    const RAW_SNIPPET = {raw_json};
    function mountSnippet() {{
      const stage = document.getElementById('module-stage');
      stage.innerHTML = '';
      requestAnimationFrame(() => {{
        stage.innerHTML = RAW_SNIPPET;
      }});
    }}
    function replayModule() {{
      mountSnippet();
      showToast('已重置交互状态');
    }}
    function toggleDark() {{
      document.body.classList.toggle('dark');
    }}
    function showToast(msg) {{
      const el = document.getElementById('toast');
      el.textContent = msg;
      el.classList.add('show');
      setTimeout(() => el.classList.remove('show'), 2200);
    }}
    async function copyRichText() {{
      try {{
        if (navigator.clipboard && window.ClipboardItem) {{
          const blobHtml = new Blob([RAW_SNIPPET], {{ type: 'text/html' }});
          const blobText = new Blob([RAW_SNIPPET], {{ type: 'text/plain' }});
          await navigator.clipboard.write([new ClipboardItem({{ 'text/html': blobHtml, 'text/plain': blobText }})]);
          showToast('已复制为富文本，可直接粘贴到公众号草稿箱');
          return;
        }}
      }} catch (e) {{}}
      const tmp = document.createElement('div');
      tmp.style.position = 'fixed';
      tmp.style.left = '-9999px';
      tmp.innerHTML = RAW_SNIPPET;
      document.body.appendChild(tmp);
      const range = document.createRange();
      range.selectNodeContents(tmp);
      const sel = window.getSelection();
      sel.removeAllRanges();
      sel.addRange(range);
      document.execCommand('copy');
      sel.removeAllRanges();
      document.body.removeChild(tmp);
      showToast('已复制富文本（兼容模式）');
    }}
    mountSnippet();
  </script>
</body>
</html>
"""


def build_preview(input_path: Path, output_path: Path, title: str) -> dict:
    raw = input_path.read_text(encoding="utf-8").strip()
    if raw.lower().startswith("<svg"):
        snippet = f'<section style="margin:16px 0;">\n{raw}\n</section>'
    else:
        snippet = raw
    size_kb = round(len(snippet.encode("utf-8")) / 1024, 1)
    safe_json = json.dumps(snippet, ensure_ascii=False).replace("</", "<\\/")
    page = TEMPLATE.format(title=html.escape(title), size_kb=size_kb, raw_json=safe_json)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(page, encoding="utf-8")
    return {"ok": True, "input": str(input_path), "output": str(output_path), "size_kb": size_kb}


def main() -> int:
    ap = argparse.ArgumentParser(description="Build a 375px WeChat preview HTML with one-click rich-text copy and Dark Mode toggle.")
    ap.add_argument("input_file", help="Path to WeChat HTML or SVG snippet")
    ap.add_argument("-o", "--output", required=True, help="Output preview HTML path")
    ap.add_argument("--title", default="公众号交互模块预览", help="Preview article title")
    args = ap.parse_args()

    src = Path(args.input_file)
    if not src.is_file():
        print(f"Error: file not found: {src}", file=sys.stderr)
        return 2

    res = build_preview(src, Path(args.output), args.title)
    print(json.dumps(res, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
