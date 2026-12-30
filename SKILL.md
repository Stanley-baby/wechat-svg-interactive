---
name: wechat-svg-interactive
description: "Plan and build WeChat Official Account SVG/HTML interactive modules and timeline-compiled SVG zines: diagnose articles or briefs to decide what modules, how many, and why; align first with high-end iSVG brand references; output WeChat-whitelist-safe click-expand, bubbling reveal, pathLength callout, swipe gallery, parallax, marquee, and multi-screen zines with 375px preview and compliance checks. Trigger for 微信公众号 SVG 动画、互动排版、iSVG 案例参考、点击展开、滑动视差、长卷动效. Exclude full-article copywriting, static Markdown layout, JS/mini-program games, and paid editor proprietary formats."
---

# WeChat SVG Interactive

Zero-cost, WeChat-whitelist-safe interactive module and zine builder with iSVG reference alignment.

## Entry Modes

1. **Diagnostic + Reference Alignment (Default)**: never hard-cap module count. Dynamically decide **which modules**, **how many**, and **why**. Match clickable [iSVG Case Index](references/isvg-case-index.md) cases via `python3 scripts/search_isvg.py` (prioritize iconic brands like HEYTEA, Apple, LV, Chanel, Tiffany, Nike, GQ; **never fabricate URLs**), state zero-cost fidelity, and confirm first. If curated cases don't fit well, tell the user and ask to expand via `--live` or `site:isvg.com`.
2. **Direct Build**: skip alignment when requested and build directly.

## Workflow

1. **Whitelist**: read [WeChat Whitelist](references/wechat-whitelist.md). Forbid `<script>`, `<style>`, `id`, `clipPath`, `mask`, `<filter>`, `xlink:href`, `<mpvoice>`, and `fill-opacity` animation; flag non-`mmbiz.qpic.cn` images.
2. **Recipes**: read [Interaction Recipes](references/interaction-recipes.md) for `<g>` bubbling + `pointer-events="all"` hotspot, `pathLength="100"` draw, `overflow-x: auto` swipe gallery, `height: 0` parallax, and marquee. Mid/bottom auto-motion uses **4–7s loops** or click triggers.
3. **Timeline zines**: read [Timeline DSL](references/timeline-dsl.md); compile via `python3 scripts/timeline_compile.py <timeline.json> <skeleton.svg> -o <out.svg>`.
4. **Validate**: run `python3 scripts/validate_wechat_svg.py <file>` until `0 errors`.
5. **Live Canvas**: follow [Live Canvas](references/live-canvas.md); run `python3 scripts/build_preview.py <files...> -o <out.html>` for a standalone infinite canvas (pan/zoom with `overflow: clip`, artboard drag, collapsible outline navigator + minimap sync, synced compare mode `M` with click mirroring, on-demand SMIL playback, inline text edit, local image drop preview, top-level `<section>` reorder, coordinate pin comments, `320/375/390/430/677px` presets with exact `375 → 343px` inner width, focus real-device chrome & fold guide `G` / ratio badge, Dark Mode, SMIL scrub, whitelist lamp, rich-text copy), or add `--serve --open` for live hot reload via incremental `/api/state?since=<ver>` polling and on-demand read-only LAN QR real-device preview. Comments default to draft batching (`待发` + `发给 AI (N)`) with an optional `立即发给 AI` toggle; in Antigravity, `agentapi` pushes directly to the current session (no `--wait-comment` needed), while other agents fall back to `--wait-comment` / `--read-feedback` / `--resolve`.

## Output Contract & Boundaries

- Deliver: alignment table, WeChat-safe source (plus `timeline.json` for zines), `0-error` validator output, preview HTML path, and iOS/Android + Dark Mode check note.
- Clarify core ambiguity in 1 question/round (max 2); infer styling visibly.
- Routing evals: `evals/trigger_cases.json`; profiles: `reports/`.
- Exclusions: no full-article copywriting, static Markdown layout, JS/mini-program games, or paid editor proprietary formats.
