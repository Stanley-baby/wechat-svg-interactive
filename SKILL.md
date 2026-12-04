---
name: wechat-svg-interactive
description: "Plan and build WeChat Official Account SVG/HTML interactive modules and timeline-compiled SVG zines: diagnose articles or briefs to decide what modules, how many, and why; align first with high-end iSVG brand references; output WeChat-whitelist-safe click-expand, bubbling reveal, pathLength callout, swipe gallery, parallax, marquee, and multi-screen zines with 375px preview and compliance checks. Trigger for 微信公众号 SVG 动画、互动排版、iSVG 案例参考、点击展开、滑动视差、长卷动效. Exclude full-article copywriting, static Markdown layout, JS/mini-program games, and paid editor proprietary formats."
---

# WeChat SVG Interactive

Zero-cost, WeChat-whitelist-safe SVG/HTML interactive module and zine builder with high-end iSVG reference alignment.

## Entry Modes

1. **Diagnostic + Reference Alignment (Default)**: never hard-cap module count (no fixed 1–2 limit). Dynamically decide **which modules**, **how many**, and **why each spot needs that module**. Before coding, match real clickable [iSVG Case Index](references/isvg-case-index.md) cases via `python3 scripts/search_isvg.py` (prioritizing iconic, brand-forward accounts like HEYTEA, Apple, LV, Chanel, Tiffany, Nike, GQ; **never fabricate URLs**), state zero-cost fidelity, and confirm with the user. If curated cases are not a close fit, tell the user and ask whether to expand live via `search_isvg.py --live` or `site:isvg.com`.
2. **Direct Build**: when asked to skip alignment or build one specific module, go straight to authoring, validation, and preview.

## Workflow

1. **Whitelist**: read [WeChat Whitelist](references/wechat-whitelist.md). Forbid `<script>`, `<style>`, `id`, `clipPath`, `mask`, `<filter>`, `xlink:href`, `<mpvoice>`, and `fill-opacity` animation; flag non-`mmbiz.qpic.cn` images.
2. **Recipes**: read [Interaction Recipes](references/interaction-recipes.md) for nested `<g>` bubbling + deepest `pointer-events="all"` hotspot, `pathLength="100"` draw, `overflow-x: auto` swipe gallery, `height: 0` parallax, and SVG marquee. Mid/bottom auto-motion uses **4–7s independent loops** or click triggers.
3. **Timeline zines**: read [Timeline DSL](references/timeline-dsl.md); compile via `python3 scripts/timeline_compile.py <timeline.json> <skeleton.svg> -o <out.svg>`.
4. **Validate**: run `python3 scripts/validate_wechat_svg.py <file>` until `0 errors`.
5. **Preview**: run `python3 scripts/build_preview.py <file> -o <preview.html>` (375px viewport, Dark Mode, replay, rich-text copy).

## Output Contract & Boundaries

- Deliver: alignment table (`Position | Module | iSVG Ref | Why | Fidelity`), WeChat-safe source (plus `timeline.json` for zines), `0-error` validator output, preview HTML path, and iOS/Android + Dark Mode reminder.
- Clarify core ambiguity in 1 question/round (max 2); infer styling visibly.
- Routing evals: `evals/trigger_cases.json`; profiles: `reports/`.
- Exclusions: no full-article copywriting, static Markdown layout, JS/mini-program games, or paid editor proprietary formats.
