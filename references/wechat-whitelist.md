# WeChat Official Account SVG/HTML Sanitizer Whitelist & Survival Rules

> Synthesized from real WeChat MP draft-box round-trip testing and community consensus (`xiaoer-wx-svg`, `wechat-animating`, `svg-bubbling-strategy-SVG`). WeChat does not publish an official sanitizer spec—always verify on real iOS + Android WeChat before publishing.

## 1. Allowed Tags & Attributes (Safe to Use)

| Category | Safe Elements / Attributes | Notes |
| --- | --- | --- |
| Structural HTML | `<section>`, `<div>`, `<p>`, `<span>`, `<br>`, `<h1>`–`<h6>`, `<ul>`, `<ol>`, `<li>` | Prefer `<section>` as outer wrapper; inline `style="..."` only |
| Core SVG | `<svg>`, `<g>`, `<path>`, `<rect>`, `<circle>`, `<ellipse>`, `<line>`, `<polyline>`, `<polygon>`, `<text>`, `<tspan>`, `<image>` | Always set explicit `viewBox`, `width="100%"`, `style="display:block;"` |
| SMIL Animation | `<animate>`, `<animateTransform>`, `<animateMotion>`, `<set>` | Primary motion engine since `<style>` keyframes are stripped |
| Safe `attributeName` | `x`, `y`, `width`, `height`, `opacity`, `d`, `points`, `stroke-width`, `stroke-linecap`, `stroke-dashoffset`, `fill`, `visibility`, `translate`, `scale`, `rotate`, `skewX`, `skewY` | Avoid `fill-opacity` animation (breaks text visibility) |
| Safe Triggers & Timing | `begin="click"`, `begin="touchstart"`, `begin="click;3s"`, `begin="click+0.5s"`, `begin="0s"`, `dur`, `values`, `keyTimes`, `calcMode` (`linear`/`discrete`/`spline`), `keySplines`, `repeatCount`, `fill="freeze"`, `restart="never"` | WeChat may lowercase attribute names like `repeatCount`—playback still works |
| Safe Static Transforms | `transform="matrix(...)"`, `translate(...)`, `rotate(...)`, `scale(...)` | Reliable across clients |
| Custom Data Anchors | `data-*` (e.g., `data-cue="..."`) | Preserved by WeChat; useful for timeline compilation |
| Images in SVG | `<image href="https://mmbiz.qpic.cn/..." preserveAspectRatio="xMidYMid slice" .../>` | Must use `href` (not `xlink:href`) and WeChat CDN (`mmbiz.qpic.cn`) |
| Scroll Containers | `overflow-x: auto; -webkit-overflow-scrolling: touch;` | Basis for zero-cost swipe galleries and horizontal parallax |

## 2. Stripped, Broken, or Rejection-Causing Items (Forbidden)

| Item | WeChat Behavior | Safe Workaround |
| --- | --- | --- |
| `<script>`, `on*`, `javascript:` | Stripped; risks account compliance flag | Pure SMIL + HTML scroll containers only |
| `<style>` blocks, `@keyframes`, `class` | `<style>` cleared; `class` often stripped | Write SVG presentation attributes (`fill`, `stroke`) or minimal inline `style=""` |
| `id="..."` on any element | Stripped on save/publish; breaks `id.click` cross-triggers | Use nested `<g>` event bubbling or overlay self-dismiss (`begin="click"`) |
| `xlink:href` | Stripped | Always use `href` |
| `<clipPath>`, `<mask>`, `<filter>` | Stripped or fails silently in draft API | Pre-render masked/blurred/complex logos as transparent PNGs |
| `<linearGradient>`, `<radialGradient>`, `<defs>` | Often stripped in draft API or breaks without `id` | Use layered semi-transparent fills or pre-baked PNG images |
| `fill-opacity` inside `<animate>` | `<tspan>` / text stays permanently invisible | Animate `opacity` on `<g>` or individual `<text>` nodes (or `visibility` discrete) |
| `<mpvoice>` audio tag | Triggers API error `45166` (whole draft rejected) | Do not embed raw `<mpvoice>` inside SVG modules |
| External `@font-face` / Web Fonts | Ignored; falls back to system font | Use system fonts or convert hero display headings to SVG `<path>` |
| External non-`mmbiz.qpic.cn` URLs in `<image>` | Editor does not auto-migrate SVG `<image>` URLs; image breaks | Upload photos to WeChat media library first, then paste `mmbiz.qpic.cn` URLs |
| `position: fixed`, `z-index`, `!important`, pseudo-elements | Rewritten or dropped | Use DOM painting order + `height: 0; overflow: visible;` for stacking |
| `visibility="hidden"` on click target | Hidden elements receive no pointer events | Put `pointer-events="all"` transparent `<rect fill="transparent">` inside deepest clickable `<g>` |

## 3. Hard Numeric Limits & Readability Guardrails

| Metric | Limit / Threshold | Action if Exceeded |
| --- | --- | --- |
| Total article / SVG payload | Hard limit ~`1MB` (keep modules `< 500KB`) | Round path coords to 1 decimal, compress images, split long zines |
| Single SVG `viewBox` height | `< 20000` units | Split into 2–3 `<svg>` blocks separated by `<section>` |
| Text size on `750`-wide canvas | `>= 22` (maps to ~`11px` on 375px phone) | Keep body labels `24–30`, headings `36–56` |
| System font stacks | Sans: `'PingFang SC','Noto Sans CJK SC',sans-serif`<br>Serif: `'Songti SC','Noto Serif CJK SC',serif`<br>Mono: `Menlo,'Courier New',monospace` | Only rely on `400` and `700` Chinese weights |

## 4. Dark Mode, Images & Real-Device Pre-Publish Checklist

1. **Upload images first**: external URLs in `<image href="...">` will not be auto-cached by WeChat editor. Mark placeholder URLs clearly (`REPLACE_WITH_MMBIZ_URL`) until the user replaces them with `https://mmbiz.qpic.cn/...` links.
2. **Dark Mode audit**: WeChat Dark Mode inverts light page backgrounds to dark (`#191919`). Always give SVG cards an explicit background `<rect>` (or test transparent elements on both `#FFFFFF` and `#191919`) so dark text/strokes never disappear.
3. **Real-device verification**: desktop WeChat (Mac/Windows) has partial SMIL click bugs and font metric differences. Always save to WeChat MP draft box and send preview to **both iOS and Android** phones.
4. **Searchability & accessibility**: text inside `<svg>` cannot be selected or indexed by WeChat search. Keep key headlines, specs, and CTA copy in normal HTML paragraphs around the module.
5. **Paste path**: open the generated `preview.html` → click **"复制为富文本"** → `Cmd+V` into WeChat MP editor. If a third-party editor strips attributes, paste via raw HTML source mode.
