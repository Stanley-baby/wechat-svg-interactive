# Live Canvas Workbench (Free Canvas + Inline Edit + Wake Bridge)

Build a zero-dependency WeChat Official Account workbench (`scripts/build_preview.py`) with two modes:

1. **Standalone offline HTML (default)** — double-click to open, share with anyone, no server required.
2. **Live collaboration mode (`--serve`)** — localhost hot reload, inline edits written back with `.bak` backup, draft-and-batch pin comments (`发给 AI (N)`), direct `agentapi` wake in Antigravity, and `--wait-comment` fallback for other agents.

## 1. Standalone Free Canvas

```bash
python3 scripts/build_preview.py variant-a.html variant-b.html \
  -o canvas.html \
  --title "产品交互推文" \
  --labels "黑蓝A,黑蓝B"
```

Add `--full-article` for complete articles (hides top/bottom placeholder prose).

Features built into the single HTML file:
- **Infinite canvas & navigation**: drag blank space (or `Space` + drag / middle / right mouse) to pan; wheel / pinch to zoom around cursor; `Shift+0` (`100%`), `Shift+1` (fit all), `Shift+2` (focus selected); `#canvas-viewport` uses `overflow: clip` to prevent stray scroll clipping; drag any artboard header to arrange freely; double-click title area to focus; layout persists in `localStorage`.
  - **Outline navigator & minimap**: collapsible left outline drawer peeks out on left-edge hover (`nav-edge-zone`) and pins/collapses cleanly; minimap highlights the selected card in place, clamps the viewport frame with concentric corners, and clicks jump straight to that artboard (`drag` pans without changing selection).
  - **Synced compare mode (`M`)**: pick 2+ cards via `比` in the outline (or card `⋯` menu) to auto-enable compare mode (falls back to viewport-visible cards if fewer than 2 are selected). Shares the SMIL scrub clock, mirrors `begin="click"` clicks across compared artboards with a visual ripple, and provides `居中` / `重播` (resets click states from `0s`) controls in the top pill.
  - **HUD, performance & tooltips**: theme-aware light/dark solid translucent bars (zero `backdrop-filter` blur), single-row artboard hover bar (segmented decision, primary copy/merge action, inline accordion lineage selector), global `#wx-tip` tooltips, and on-demand SMIL playback (`动画: 仅选中/悬停 (省电)` by default, paused outside viewport or during zoom).
  - **Lineage connectors**: four-way auto-routed Bezier curves (side-by-side, top/bottom, and arching over intervening cards) with fixed-size open chevrons (`#wx-arrow` / `#wx-arrow-patch`), hollow source rings, and canvas-colored halos for clear separation in light and dark modes.
- **Viewports, Exact Width & Dark Mode**: `320 / 375 / 390 / 430 / 677px` (switching width preserves the current zoom level), exact inner width (`375px` with `16px` padding = `343px`, because `.phone` uses `box-shadow` instead of layout-stealing borders), toggleable `--article-pad-x` (`16px` / `0px`), dark-mode contrast toggle, collapsible SMIL timeline scrubber, replay all.
- **Inline edits (`E` / 改字换图)**:
  - Double-click text or SVG `<text>`/`<tspan>` to edit while preserving surrounding styles and SVG attributes.
  - Drag a local image onto `<img>` or SVG `<image>` for instant `data:` preview. A warning banner reminds you WeChat strips `data:` URLs before publishing.
- **Top-level section reorder (`S` / 排序)**: move or drag top-level `<section>` blocks only; never splits inside `<svg>` so SMIL `begin="id.click"` chains stay intact.
- **Coordinate pin comments (`C` / 钉批注)**: click anywhere on an artboard to pin a numbered comment (`xPct`, `yPct`, target summary). Offline mode saves to `localStorage` and exports/copies Markdown to paste back to the agent.
- **Whitelist compliance & clean copy**: live error/warning lamp per artboard, clean `text/html` + `text/plain` rich-text copy (warns on whitelist errors or `data:` images), and clean HTML download.

## 2. Live Collaboration, Draft Batching & AI Wake Bridge (`--serve`)

Start the local server (stdlib `ThreadingHTTPServer`, bound to `127.0.0.1` only; browser polls `/api/state?since=<ver>` for lightweight incremental updates):

```bash
python3 scripts/build_preview.py variant-a.html variant-b.html \
  -o canvas.html \
  --title "产品交互推文" \
  --labels "黑蓝A,黑蓝B" \
  --serve --port 4318 --open
```

Comment workflow (draft by default, batch push):
1. On the canvas, press `C`, click the spot (or drag a box), type the edit request, and press **Enter** — by default it saves as **`待发`** (amber pin) so you can collect multiple comments before waking the agent.
2. When ready, click **`发给 AI (N)`** in the drawer header (`POST /api/comments/send`) to bundle all unsent comments into **one** wakeup message, or click **`发送`** / **`重推`** on a single card. Send buttons stay disabled with `发送中…` while the request is in flight to prevent duplicate pushes.
3. Optional: check **`立即发给 AI`** inside the popover (saved in `localStorage`) if you want Enter to push immediately on every comment.

Wake transport (check `notify_mode` in the server startup JSON):
- **`agentapi` (Antigravity)**: auto-detected via `ANTIGRAVITY_CONVERSATION_ID` + `agentapi` (wraps `language_server agentapi` when `ANTIGRAVITY_AGENTAPI_EXE` points to `language_server`). Pushes directly into the active session — **do not** run `--wait-comment`.
- **`file` fallback (Codex / Claude Code / other agents)**: run the printed `wait_command` in the background (`IsDaemon: false`); it ignores `draft` comments and exits `0` once comments are sent:
  ```bash
  python3 scripts/build_preview.py --wait-comment --comments-file <out_dir>/.wxsvg_comments.json
  ```
- After editing the source file and validating with `scripts/validate_wechat_svg.py`, mark each comment resolved (the canvas hot-reloads in ~1.2s):
  ```bash
  python3 scripts/build_preview.py --resolve <comment_id> --reply "已调整间距并重跑校验" --comments-file <out_dir>/.wxsvg_comments.json
  ```
- Re-arm `--wait-comment` only when using `file` fallback mode.

## WeChat-Safe Guarantees

- Editor chrome, pins, and drag handles live outside the clean `snippet` payload.
- Saving edits back to disk (`POST /api/save-variant`) only permits files explicitly passed on startup, writes a `.bak` backup first, and re-runs `validate_wechat_svg.py`.
- Dragged local images are also archived into `<out_dir>/.wxsvg_assets/` in `--serve` mode for later upload to WeChat Media Library / `mmbiz.qpic.cn`.

## 3. Patch Cards (Partial Module Branch & Merge)

For localized `branch` comments (`branchScope: "patch"`, the default on pin/region comments), write only the modified `<svg>`/`<section>` module with a leading header comment instead of duplicating the full article:

```html
<!-- wxsvg-patch: {"parent": "demo.html", "targetIndex": 0, "targetLabel": "Header 胶囊", "targetSha": "<12-char sha1>"} -->
<svg viewBox="0 0 750 240" width="100%" style="display:block;overflow:hidden;">...</svg>
```

- Patch cards render compactly beside their parent (no fake article header or placeholder prose) with dashed lineage edges and disabled single-fragment copy/export buttons.
- **套用到原稿** swaps only that module in the browser DOM temporarily (no disk write) so you can check surrounding color harmony.
- **采纳并合并** (`POST /api/merge-patch`) checks `targetSha` for conflicts (`409 target_conflict`), backs up the parent to `.bak`, splices only the targeted span byte-for-byte (stripping the `wxsvg-patch` comment), re-validates, and moves the patch card plus sibling patches for the same module into `.wxsvg_trash/`.

## 4. Real-Device Focus Preview & LAN QR Server

- **Device presets in `逐张看`** (estimated iOS WeChat scrolled chrome heights, labeled `参考估算值` in UI):
  - `SE1 320×568` (`20+44` top, `50+0` bottom → `454px` visible)
  - `SE2/3 375×667` (`20+44` top, `50+0` bottom → `553px` visible)
  - `X/mini 375×812` (`44+44` top, `50+34` bottom → `640px` visible)
  - `12/13/14 390×844` (`47+44` top, `50+34` bottom → `669px` visible)
  - `Pro Max 430×932` (`59+44` top, `50+34` bottom → `745px` visible)
  - `PC/Mac 微信 677` (no mobile chrome bars)
- **Independent toggles**: `上下栏: 开/关` (default ON inside `逐张看`, scrolls `.wechat-head` away and mirrors the title into the sticky nav bar), `留白: 16px / 通栏 0px` (`articlePadMode`, saved in `localStorage`), `适屏: 开/关` (`focusFitScale`), and `一屏参考线 (G)` (`showFoldGuide`, overlays dashed fold line and hover ratio badge showing px height & % of one visible screen, warning tint when `> 100%`).
- **On-demand LAN QR real-device preview (`--serve` only)**:
  - Main server stays strictly on `127.0.0.1` (`GET /api/mobile/status`, `POST /api/mobile/start`, `POST /api/mobile/stop`); write APIs are never exposed on the LAN.
  - Starting the modal spawns an ephemeral read-only `ThreadingHTTPServer(("0.0.0.0", 0), MobileHandler)` gated by a random token (`/m/<token>/...`), rendered with a pure-stdlib QR Code SVG and selectable LAN IP.
  - The phone page uses `viewport-fit=cover` and reports live `window.innerWidth × innerHeight`, `env(safe-area-inset-top/bottom)`, `devicePixelRatio`, and `MicroMessenger` detection back to the desktop modal via `/m/<token>/ver`; stopping the modal or hitting idle timeout tears down the ephemeral listener. Final WeChat sanitizer verification still requires pasting into a draft box and opening on a real phone.
