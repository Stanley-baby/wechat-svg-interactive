# Live Canvas Integration (`open-artifact` + Standalone Workbench)

Use a strict **two-layer separation** so users get Artideck-style live review, side-by-side comparison, and one-click comment feedback without risking WeChat Official Account compatibility.

```text
[ Live Canvas Shell: Open Artifact `page` or standalone HTML ]
  ├── Multi-variant comparison (A/B/C side-by-side)
  ├── 375px / 393px / 677px viewport switch + Dark Mode (persisted in localStorage)
  ├── SMIL timeline scrubber (pauseAnimations / setCurrentTime)
  ├── Live WeChat whitelist compliance lamp (0 errors green / warnings amber / errors red)
  └── Built-in "Send to agent" comment thread (when open-artifact is available)
          ▲
          │ reads & validates ONLY clean WeChat payload file(s)
          ▼
[ Clean Core: Pure WeChat Whitelist Payload ]
  ├── Pure text / mixed text+images / pure images / embedded SVG / timeline zine
  ├── Always validated by `scripts/validate_wechat_svg.py` -> 0 errors
  └── One-click "复制为公众号富文本" copies ONLY this clean payload
```

## 1. Mode A — When `open-artifact` Is Available (Live Comment Loop)

1. Write the clean WeChat payload into dedicated source file(s), e.g. `wechat-payload.html` (or `option-a.html`, `option-b.html` for multi-option comparison).
2. Run `python3 scripts/validate_wechat_svg.py <payload>` and fix all errors first (`0 errors`).
3. Create a `page` artifact with `comments` capability enabled:
   `Artifact {action: "publish", type_url: "open-artifact://type/page", title: "<article title>", capabilities: {"comments": true}, open: "after_first_write"}`.
4. Render the workbench directly into the artifact's `root/index.html`:
   ```bash
   python3 scripts/build_preview.py <payloads...> -o <artifact_root>/index.html \
     --title "<article title>" [--labels "方案 A,方案 B"] [--full-article]
   ```
5. Share `view_url` with the user. Remind them they can switch `375px / 393px / 677px`, toggle Dark Mode, scrub the SMIL timeline, pin comments directly on the canvas, and click **"Send to agent"**.
6. **Comment Revision Loop**:
   - Read comments via `ArtifactComments {action: "read", url}`.
   - Edit **only** the clean payload file(s), re-run `validate_wechat_svg.py`, and re-run `build_preview.py` overwriting `<artifact_root>/index.html` (the Open Artifact page auto-reloads while preserving the user's viewport/Dark Mode prefs in `localStorage`).
   - Reply to each thread via `ArtifactComments {action: "reply", url, thread_id, text, resolve: true}`.

## 2. Mode B — Portable Fallback (No `open-artifact` Installed)

Run `build_preview.py` to generate a standalone `preview.html`:

```bash
python3 scripts/build_preview.py option-a.html option-b.html -o preview.html \
  --labels "方案 A · 点击展开,方案 B · 横滑画廊"
```

All workbench features (`375/393/677px`, Dark Mode, timeline scrub, whitelist lamp, clean rich-text copy) work 100% offline with zero external dependencies.

## 3. Strict Separation Rule

- **Never** copy the Open Artifact wrapper HTML or preview toolbar into WeChat MP.
- Always copy via the card's **"复制为公众号富文本"** button (which serializes only the validated `VARIANTS[i].snippet`), or directly from the clean payload file after `validate_wechat_svg.py` reports `0 errors`.
