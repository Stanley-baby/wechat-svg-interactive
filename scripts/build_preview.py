#!/usr/bin/env python3
"""Wrap WeChat SVG/HTML payloads into a standalone multi-mode workbench HTML."""

from __future__ import annotations

import argparse
import html
import json
import re
import sys
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from validate_wechat_svg import validate_file  # noqa: E402

DUR_RE = re.compile(r'\bdur\s*=\s*["\']([0-9]+(?:\.[0-9]+)?)s["\']', re.I)

TEMPLATE = """<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8" />
<meta name="viewport" content="width=device-width, initial-scale=1.0" />
<title>{title} — 公众号活画布工作台</title>
<style>
  :root {{
    --shell-bg: #EFECE6;
    --bar-bg: #141413;
    --bar-fg: #F5F1E8;
    --panel-bg: rgba(255, 255, 255, 0.08);
    --phone-bg: #FFFFFF;
    --article-fg: #222222;
    --article-muted: #7F7F7F;
    --border: rgba(0, 0, 0, 0.1);
    --accent: #D4532A;
    --ok: #2D8A5E;
    --warn: #B7791F;
    --err: #C53030;
  }}
  body.dark {{
    --shell-bg: #101010;
    --phone-bg: #191919;
    --article-fg: #E5E5E5;
    --article-muted: #8E8E93;
    --border: rgba(255, 255, 255, 0.12);
  }}
  * {{ box-sizing: border-box; }}
  body {{
    margin: 0;
    padding: 0 16px 56px;
    background: var(--shell-bg);
    font-family: 'PingFang SC', 'Noto Sans CJK SC', -apple-system, BlinkMacSystemFont, sans-serif;
    transition: background 0.2s ease;
  }}
  .toolbar {{
    position: sticky;
    top: 0;
    z-index: 30;
    max-width: 1180px;
    margin: 0 auto 20px;
    padding: 12px 16px;
    background: var(--bar-bg);
    color: var(--bar-fg);
    border-radius: 0 0 14px 14px;
    display: flex;
    flex-direction: column;
    gap: 10px;
    box-shadow: 0 8px 28px rgba(0, 0, 0, 0.18);
  }}
  .bar-row {{
    display: flex;
    flex-wrap: wrap;
    gap: 10px;
    align-items: center;
    justify-content: space-between;
  }}
  .meta {{
    font-size: 13px;
    display: flex;
    align-items: center;
    gap: 10px;
    flex-wrap: wrap;
  }}
  .controls {{
    display: flex;
    gap: 8px;
    flex-wrap: wrap;
    align-items: center;
  }}
  .seg {{
    display: inline-flex;
    background: var(--panel-bg);
    border-radius: 8px;
    padding: 2px;
    border: 1px solid rgba(255, 255, 255, 0.12);
  }}
  .seg button {{
    border: none;
    background: transparent;
    padding: 5px 10px;
    border-radius: 6px;
    font-size: 12px;
  }}
  .seg button.active {{
    background: var(--accent);
    color: #FFFFFF;
    font-weight: 600;
  }}
  button {{
    border: 1px solid rgba(255, 255, 255, 0.18);
    background: var(--panel-bg);
    color: #FFFFFF;
    padding: 6px 12px;
    border-radius: 8px;
    font-size: 12px;
    cursor: pointer;
    font-family: inherit;
  }}
  button.primary {{
    background: var(--accent);
    border-color: var(--accent);
    font-weight: 600;
  }}
  button:hover {{ opacity: 0.92; }}
  .scrubber {{
    display: flex;
    align-items: center;
    gap: 10px;
    font-size: 12px;
    color: #D5CFC4;
    border-top: 1px solid rgba(255, 255, 255, 0.1);
    padding-top: 8px;
  }}
  .scrubber input[type="range"] {{
    flex: 1;
    min-width: 140px;
    accent-color: var(--accent);
    cursor: pointer;
  }}
  .variants-root.comment-picking,
  .variants-root.comment-picking * {{
    cursor: crosshair !important;
  }}
  .variants-root {{
    max-width: 1320px;
    margin: 0 auto;
    display: flex;
    flex-wrap: wrap;
    justify-content: center;
    gap: 24px;
    align-items: flex-start;
  }}
  .variant-col {{
    width: var(--vp-width, 375px);
    max-width: 100%;
    display: flex;
    flex-direction: column;
    gap: 10px;
    transition: width 0.2s ease;
  }}
  .variant-bar {{
    background: #FFFFFF;
    border: 1px solid var(--border);
    border-radius: 12px;
    padding: 10px 12px;
    display: flex;
    flex-direction: column;
    gap: 8px;
    font-size: 12px;
    color: #222;
  }}
  body.dark .variant-bar {{
    background: #1C1B18;
    color: #F5F1E8;
  }}
  .variant-top {{
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 8px;
    flex-wrap: wrap;
  }}
  .variant-title {{
    font-weight: 700;
    font-size: 13px;
  }}
  .lamp {{
    display: inline-flex;
    align-items: center;
    gap: 6px;
    padding: 3px 9px;
    border-radius: 999px;
    font-size: 11px;
    font-weight: 600;
    color: #FFFFFF;
  }}
  .lamp.ok {{ background: var(--ok); }}
  .lamp.warn {{ background: var(--warn); }}
  .lamp.err {{ background: var(--err); }}
  .variant-actions {{
    display: flex;
    gap: 8px;
    flex-wrap: wrap;
    align-items: center;
  }}
  .variant-actions button {{
    color: #FFFFFF;
    background: #2D2B28;
    border-color: transparent;
  }}
  .variant-actions button.copy-btn {{
    background: var(--accent);
  }}
  .variant-actions button.copy-btn.blocked {{
    background: var(--err);
  }}
  details.issues {{
    font-size: 11px;
    line-height: 1.55;
    background: rgba(0, 0, 0, 0.04);
    border-radius: 8px;
    padding: 6px 10px;
  }}
  body.dark details.issues {{
    background: rgba(255, 255, 255, 0.06);
  }}
  details.issues summary {{
    cursor: pointer;
    font-weight: 600;
  }}
  details.issues ul {{
    margin: 6px 0 0;
    padding-left: 16px;
  }}
  .phone {{
    width: 100%;
    background: var(--phone-bg);
    color: var(--article-fg);
    border-radius: 20px;
    border: 1px solid var(--border);
    box-shadow: 0 14px 40px rgba(0, 0, 0, 0.1);
    overflow: hidden;
    transition: background 0.2s ease, color 0.2s ease;
  }}
  .wechat-head {{
    padding: 18px 18px 12px;
    border-bottom: 1px solid var(--border);
  }}
  .wechat-title {{
    margin: 0 0 6px;
    font-size: 19px;
    line-height: 1.4;
    font-weight: 700;
  }}
  .wechat-sub {{
    font-size: 12px;
    color: var(--article-muted);
  }}
  .article-body {{
    padding: 16px;
  }}
  .article-body section::-webkit-scrollbar {{
    display: none;
  }}
  ::-webkit-scrollbar {{
    width: 6px;
    height: 6px;
  }}
  ::-webkit-scrollbar-track {{
    background: transparent;
  }}
  ::-webkit-scrollbar-thumb {{
    background: rgba(128, 128, 128, 0.28);
    border-radius: 999px;
  }}
  .prose {{
    margin: 0 0 14px;
    font-size: 15px;
    line-height: 1.75;
    color: var(--article-fg);
  }}
  .prose.muted {{
    color: var(--article-muted);
    font-size: 13px;
  }}
  .checklist {{
    max-width: 780px;
    margin: 22px auto 0;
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
    background: #141413;
    color: #FFF;
    padding: 10px 18px;
    border-radius: 999px;
    font-size: 13px;
    opacity: 0;
    pointer-events: none;
    transition: opacity 0.2s ease;
    z-index: 50;
  }}
  #toast.show {{ opacity: 1; }}
</style>
</head>
<body>
  <div class="toolbar">
    <div class="bar-row">
      <div class="meta">
        <strong>{title}</strong>
        <span style="opacity:0.75;">· 共 {variant_count} 个方案 · 支持文本 / 图文 / 纯图 / SVG</span>
      </div>
      <div class="controls">
        <div class="seg" role="group" aria-label="视口宽度切换">
          <button type="button" data-vp="375" onclick="setViewport(375)">375px 小屏</button>
          <button type="button" data-vp="393" onclick="setViewport(393)">393px 主流</button>
          <button type="button" data-vp="677" onclick="setViewport(677)">677px PC</button>
        </div>
        <button type="button" id="comment-btn" style="display:none;" onclick="toggleCommentMode()">钉评论</button>
        <button type="button" onclick="replayAll()">全部重播</button>
        <button type="button" id="dark-btn" onclick="toggleDark()">深色模式</button>
      </div>
    </div>
    <div class="scrubber">
      <button type="button" id="play-btn" onclick="togglePlay()">暂停时间轴</button>
      <label for="time-range">SMIL 时间轴</label>
      <input id="time-range" type="range" min="0" max="{max_dur}" step="0.1" value="0" oninput="scrubTime(this.value)" />
      <span id="time-readout" style="min-width:68px;text-align:right;font-variant-numeric:tabular-nums;">0.0s / {max_dur}s</span>
    </div>
  </div>

  <main id="variants-root" class="variants-root"></main>

  <section class="checklist">
    <strong>微信真机发布前 3 项确认：</strong><br />
    1. 点击方案卡片上的「复制为公众号富文本」（仅复制纯净白名单源码，绝不带入画布外壳与脚本）；<br />
    2. 粘贴进公众号草稿箱后，务必用 <strong>iOS + Android 真机微信</strong> 预览点按与横滑效果（电脑版微信对部分 SMIL 点击支持不完整）；<br />
    3. 切换「深色模式」，并确认所有非 <code>mmbiz.qpic.cn</code> 图片已上传公众号素材库替换。
  </section>

  <div id="toast"></div>

  <script>
    const VARIANTS = {variants_json};
    const FULL_ARTICLE = {full_article_json};
    const MAX_DUR = {max_dur};
    const PREFS_KEY = 'wxsvg_preview_prefs';
    let isPlaying = true;
    let commentsApi = null;
    let commentMode = false;

    function toggleCommentMode() {{
      if (!commentsApi) {{
        showToast('当前离线预览模式不支持页面钉评论');
        return;
      }}
      commentMode = !commentMode;
      const btn = document.getElementById('comment-btn');
      const root = document.getElementById('variants-root');
      if (btn) {{
        btn.classList.toggle('primary', commentMode);
        btn.textContent = commentMode ? '点击画布选点…(取消)' : '钉评论';
      }}
      if (root) root.classList.toggle('comment-picking', commentMode);
      if (commentMode) {{
        showToast('评论模式已开启：点击画布任意位置即可钉评论并发送给 Agent');
      }}
    }}

    document.addEventListener('click', async function (e) {{
      if (!commentMode || !commentsApi) return;
      const root = document.getElementById('variants-root');
      if (!root || !root.contains(e.target)) return;
      e.preventDefault();
      e.stopPropagation();
      const targetEl = e.target;
      commentMode = false;
      const btn = document.getElementById('comment-btn');
      if (btn) {{
        btn.classList.remove('primary');
        btn.textContent = '钉评论';
      }}
      root.classList.remove('comment-picking');
      try {{
        await commentsApi.openComposer({{ element: targetEl }});
      }} catch (err) {{
        try {{
          await commentsApi.openComposer();
        }} catch (err2) {{
          showToast('打开评论框失败，请重试');
        }}
      }}
    }}, true);

    (async () => {{
      try {{
        if (window.openArtifact && typeof window.openArtifact.use === 'function') {{
          commentsApi = await window.openArtifact.use('comments');
          if (commentsApi) {{
            const btn = document.getElementById('comment-btn');
            if (btn) btn.style.display = 'inline-block';
          }}
        }}
      }} catch (e) {{}}
    }})();

    function loadPrefs() {{
      try {{
        return JSON.parse(localStorage.getItem(PREFS_KEY) || '{{}}');
      }} catch (e) {{
        return {{}};
      }}
    }}
    function savePrefs(patch) {{
      try {{
        const cur = loadPrefs();
        localStorage.setItem(PREFS_KEY, JSON.stringify({{ ...cur, ...patch }}));
      }} catch (e) {{}}
    }}
    function setViewport(px) {{
      document.documentElement.style.setProperty('--vp-width', px + 'px');
      document.querySelectorAll('.seg button[data-vp]').forEach(btn => {{
        btn.classList.toggle('active', Number(btn.dataset.vp) === Number(px));
      }});
      savePrefs({{ viewport: Number(px) }});
    }}
    function applyDark(dark) {{
      document.body.classList.toggle('dark', Boolean(dark));
      document.getElementById('dark-btn').textContent = dark ? '浅色模式' : '深色模式';
    }}
    function toggleDark() {{
      const next = !document.body.classList.contains('dark');
      applyDark(next);
      savePrefs({{ dark: next }});
    }}
    function showToast(msg) {{
      const el = document.getElementById('toast');
      el.textContent = msg;
      el.classList.add('show');
      clearTimeout(showToast._timer);
      showToast._timer = setTimeout(() => el.classList.remove('show'), 2400);
    }}
    function getAllSvgs() {{
      return Array.from(document.querySelectorAll('#variants-root svg'));
    }}
    function scrubTime(val) {{
      const t = Number(val);
      isPlaying = false;
      document.getElementById('play-btn').textContent = '继续播放';
      document.getElementById('time-readout').textContent = t.toFixed(1) + 's / ' + MAX_DUR.toFixed(1) + 's';
      getAllSvgs().forEach(svg => {{
        if (typeof svg.pauseAnimations === 'function') svg.pauseAnimations();
        if (typeof svg.setCurrentTime === 'function') svg.setCurrentTime(t);
      }});
    }}
    function togglePlay() {{
      isPlaying = !isPlaying;
      document.getElementById('play-btn').textContent = isPlaying ? '暂停时间轴' : '继续播放';
      getAllSvgs().forEach(svg => {{
        if (isPlaying && typeof svg.unpauseAnimations === 'function') svg.unpauseAnimations();
        if (!isPlaying && typeof svg.pauseAnimations === 'function') svg.pauseAnimations();
      }});
    }}
    function escapeHtml(s) {{
      return String(s).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;');
    }}
    function mountVariant(idx) {{
      const stage = document.getElementById('stage-' + idx);
      if (!stage) return;
      stage.innerHTML = '';
      requestAnimationFrame(() => {{
        stage.innerHTML = VARIANTS[idx].snippet;
      }});
    }}
    function replayVariant(idx) {{
      mountVariant(idx);
      showToast('已重置「' + VARIANTS[idx].label + '」交互状态');
    }}
    function replayAll() {{
      VARIANTS.forEach((_, idx) => mountVariant(idx));
      document.getElementById('time-range').value = 0;
      document.getElementById('time-readout').textContent = '0.0s / ' + MAX_DUR.toFixed(1) + 's';
      isPlaying = true;
      document.getElementById('play-btn').textContent = '暂停时间轴';
      showToast('已重播全部方案');
    }}
    async function copyVariant(idx) {{
      const v = VARIANTS[idx];
      if (v.report.error_count > 0) {{
        const proceed = window.confirm('当前方案有 ' + v.report.error_count + ' 项微信白名单错误（会被草稿箱剥离或拒收）。仍要复制源码吗？');
        if (!proceed) return;
      }}
      const raw = v.snippet;
      try {{
        if (navigator.clipboard && window.ClipboardItem) {{
          const blobHtml = new Blob([raw], {{ type: 'text/html' }});
          const blobText = new Blob([raw], {{ type: 'text/plain' }});
          await navigator.clipboard.write([new ClipboardItem({{ 'text/html': blobHtml, 'text/plain': blobText }})]);
          showToast('已复制「' + v.label + '」纯净富文本，可直接粘贴到公众号草稿箱');
          return;
        }}
      }} catch (e) {{}}
      const tmp = document.createElement('div');
      tmp.style.position = 'fixed';
      tmp.style.left = '-9999px';
      tmp.innerHTML = raw;
      document.body.appendChild(tmp);
      const range = document.createRange();
      range.selectNodeContents(tmp);
      const sel = window.getSelection();
      sel.removeAllRanges();
      sel.addRange(range);
      document.execCommand('copy');
      sel.removeAllRanges();
      document.body.removeChild(tmp);
      showToast('已复制「' + v.label + '」纯净富文本（兼容模式）');
    }}
    function renderAll() {{
      const root = document.getElementById('variants-root');
      root.innerHTML = VARIANTS.map((v, idx) => {{
        const r = v.report;
        let lampClass = 'ok';
        let lampText = '✓ 微信白名单通过 (0 errors)';
        if (r.error_count > 0) {{
          lampClass = 'err';
          lampText = '✕ 拦截 ' + r.error_count + ' 项微信禁区';
        }} else if (r.warning_count > 0) {{
          lampClass = 'warn';
          lampText = '✓ 0 errors · ' + r.warning_count + ' 条提醒';
        }}
        const allItems = [
          ...r.errors.map(x => '<li><strong>ERROR L' + x.line + ' [' + x.code + ']</strong>: ' + escapeHtml(x.message) + '</li>'),
          ...r.warnings.map(x => '<li><strong>WARN L' + x.line + ' [' + x.code + ']</strong>: ' + escapeHtml(x.message) + '</li>')
        ];
        const issuesHtml = allItems.length
          ? '<details class="issues"' + (r.error_count > 0 ? ' open' : '') + '><summary>查看校验明细（' + allItems.length + ' 条）</summary><ul>' + allItems.join('') + '</ul></details>'
          : '';
        const topProse = FULL_ARTICLE ? '' : '<p class="prose muted">（上方正文上下文占位：确认模块与正文段落的间距和视觉节奏。）</p>';
        const botProse = FULL_ARTICLE ? '' : '<p class="prose muted" style="margin-top:14px;">（下方正文上下文占位：核心标题与参数建议保留真实 HTML 文字，方便微信搜索。）</p>';
        const copyClass = r.error_count > 0 ? 'copy-btn blocked' : 'copy-btn';
        const copyLabel = r.error_count > 0 ? '复制源码（含报错）' : '复制为公众号富文本';
        return `
          <section class="variant-col">
            <div class="variant-bar">
              <div class="variant-top">
                <span class="variant-title">${{escapeHtml(v.label)}} · ${{r.size_kb}} KB</span>
                <span class="lamp ${{lampClass}}">${{lampText}}</span>
              </div>
              <div class="variant-actions">
                <button type="button" class="${{copyClass}}" onclick="copyVariant(${{idx}})">${{copyLabel}}</button>
                <button type="button" onclick="replayVariant(${{idx}})">重播</button>
              </div>
              ${{issuesHtml}}
            </div>
            <main class="phone">
              <header class="wechat-head">
                <h1 class="wechat-title">{title}</h1>
                <div class="wechat-sub">${{escapeHtml(v.label)}} · 公众号草稿模拟</div>
              </header>
              <article class="article-body">
                ${{topProse}}
                <div id="stage-${{idx}}"></div>
                ${{botProse}}
              </article>
            </main>
          </section>
        `;
      }}).join('');
      VARIANTS.forEach((_, idx) => mountVariant(idx));
    }}

    const prefs = loadPrefs();
    setViewport(prefs.viewport || 375);
    applyDark(Boolean(prefs.dark));
    renderAll();
  </script>
</body>
</html>
"""


def _normalize_snippet(raw: str) -> str:
    stripped = raw.strip()
    if stripped.lower().startswith("<svg"):
        return f'<section style="margin:16px 0;">\n{stripped}\n</section>'
    return stripped


def _detect_duration(snippets: list[str]) -> float:
    found = [float(m.group(1)) for s in snippets for m in DUR_RE.finditer(s)]
    return round(max(found) if found else 12.0, 1)


def build_preview(
    input_paths: list[Path],
    output_path: Path,
    title: str,
    labels: list[str] | None = None,
    full_article: bool = False,
    duration: float | None = None,
) -> dict:
    variants: list[dict] = []
    snippets: list[str] = []

    for idx, src in enumerate(input_paths):
        raw = src.read_text(encoding="utf-8")
        snippet = _normalize_snippet(raw)
        snippets.append(snippet)
        report = validate_file(src)
        if labels and idx < len(labels) and labels[idx].strip():
            label = labels[idx].strip()
        elif len(input_paths) == 1:
            label = "主方案"
        else:
            label = f"方案 {chr(65 + idx)} ({src.stem})"
        variants.append(
            {
                "label": label,
                "file": str(src),
                "snippet": snippet,
                "report": report,
            }
        )

    max_dur = round(duration, 1) if duration is not None else _detect_duration(snippets)
    variants_json = json.dumps(variants, ensure_ascii=False).replace("</", "<\\/")
    page = TEMPLATE.format(
        title=html.escape(title),
        variant_count=len(variants),
        max_dur=max_dur,
        variants_json=variants_json,
        full_article_json="true" if full_article else "false",
    )
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(page, encoding="utf-8")

    return {
        "ok": all(v["report"]["ok"] for v in variants),
        "output": str(output_path),
        "variant_count": len(variants),
        "full_article": full_article,
        "max_duration": max_dur,
        "variants": [
            {
                "label": v["label"],
                "file": v["file"],
                "size_kb": v["report"]["size_kb"],
                "error_count": v["report"]["error_count"],
                "warning_count": v["report"]["warning_count"],
            }
            for v in variants
        ],
    }


def main() -> int:
    ap = argparse.ArgumentParser(
        description="Build a multi-mode WeChat live workbench HTML (375/393/677px, Dark Mode, SMIL scrubber, whitelist lamp, rich-text copy)."
    )
    ap.add_argument("input_files", nargs="+", help="One or more WeChat HTML/SVG snippet files")
    ap.add_argument("-o", "--output", required=True, help="Output workbench HTML path")
    ap.add_argument("--title", default="公众号交互排版预览", help="Preview article title")
    ap.add_argument("--labels", default="", help="Comma-separated labels for variants")
    ap.add_argument("--full-article", action="store_true", help="Hide placeholder prose for full-article previews")
    ap.add_argument("--duration", type=float, default=None, help="Override SMIL timeline scrubber max seconds")
    args = ap.parse_args()

    paths: list[Path] = []
    for raw_p in args.input_files:
        p = Path(raw_p)
        if not p.is_file():
            print(f"Error: file not found: {p}", file=sys.stderr)
            return 2
        paths.append(p)

    label_list = [s.strip() for s in args.labels.split(",")] if args.labels else None
    res = build_preview(
        paths,
        Path(args.output),
        title=args.title,
        labels=label_list,
        full_article=args.full_article,
        duration=args.duration,
    )
    print(json.dumps(res, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
