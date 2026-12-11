# WeChat SVG & HTML Interaction Recipes

Zero-budget patterns combining pure SVG SMIL, `id`-free bubbling, and HTML/CSS scroll containers to replace paid commercial editor components.

---

## Part A: Dynamic Placement Diagnosis (Never Hard-Cap Module Count)

When given an article, product brief, or reference materials, **do not force a fixed count** (such as "always 1–2"). Decide **which modules, how many, and why** from the content itself:

| Content Signal / Reader Pain Point | Recommended Module | Why It Earns Its Spot |
| --- | --- | --- |
| Opening needs hook / mood without delaying reading | **Click-to-Reveal Cover** or **Subtle Short-Loop Header** | Creates editorial curiosity in 1 tap (never require >1 tap to reach body text) |
| Product hero shot with 3–6 structural details (zipper, lining, strap, material) | **Bubbling Multi-Layer Reveal** + **`pathLength="100"` Line Callouts** | Replaces 4 vertical close-up photos with one tactile "tap to inspect" moment |
| Multiple colorways, angles, or before/after comparisons | **Horizontal Swipe Gallery** or **Click-Peel Switcher** | Prevents vertical scroll fatigue; swipe feels native on mobile |
| Dense spec table, sizing guide, FAQ, or technical footnote | **Tap-to-Expand Drawer / Accordion** | Keeps main visual flow airy while letting detail-seekers expand on demand |
| Brand logo strip, customer quotes, filmstrip gallery | **Seamless SVG Auto Marquee** | Adds quiet kinetic polish without distracting from body prose |
| Editorial storytelling / depth / launch reveal | **Dual-Layer Horizontal Parallax** or **Multi-Screen Timeline Zine** | Turns a feature release or brand manifesto into an immersive visual sequence |
| Closing CTA, giveaway, easter egg, or brand sign-off | **Tap-to-Flip Card / Unbox Reveal** | Rewards reading to the end and boosts interaction rate |

**Pacing rule of thumb (diagnostic, not rigid)**:
- Short post (<800 chars): often 1–2 focused modules.
- Standard product/brand post (1000–2500 chars): often 2–4 well-spaced modules separated by real prose breathing room.
- Launch showcase / visual special / zine: 4+ coordinated modules or a full multi-screen timeline SVG zine.
- **Avoid**: putting motion inside dense long-form reading paragraphs where it interrupts concentration, or adding decoration with zero information gain.

---

## Part B: Pure SVG Click & Bubbling Recipes (Zero `id`)

### Recipe 1: Click-to-Reveal / Tap-to-Expand Overlay
Simplest ultra-reliable WeChat click interaction: place a cover layer above the revealed layer; tapping the cover fades and shifts it away permanently.

```html
<section style="margin:16px 0;">
  <svg viewBox="0 0 750 520" width="100%" style="display:block;overflow:hidden;">
    <!-- Revealed bottom layer -->
    <rect x="0" y="0" width="750" height="520" rx="16" fill="#F6F4EF"/>
    <image href="https://mmbiz.qpic.cn/REPLACE_DETAIL_IMG" x="30" y="30" width="690" height="360" preserveAspectRatio="xMidYMid slice"/>
    <text x="40" y="445" font-size="28" font-weight="700" fill="#1C1B18" font-family="'PingFang SC','Noto Sans CJK SC',sans-serif">内部结构细节</text>
    <text x="40" y="485" font-size="24" fill="#5C5852" font-family="'PingFang SC','Noto Sans CJK SC',sans-serif">加厚缓冲内衬 + 琴颈固定带</text>

    <!-- Clickable cover layer (self-dismisses on click) -->
    <g style="cursor:pointer;">
      <image href="https://mmbiz.qpic.cn/REPLACE_COVER_IMG" x="0" y="0" width="750" height="520" preserveAspectRatio="xMidYMid slice"/>
      <rect x="225" y="424" width="300" height="56" rx="28" fill="#1C1B18" opacity="0.82"/>
      <text x="375" y="461" text-anchor="middle" font-size="24" fill="#FFFFFF" font-family="'PingFang SC','Noto Sans CJK SC',sans-serif">点击展开内部细节 ↓</text>
      <rect x="0" y="0" width="750" height="520" fill="transparent" pointer-events="all"/>
      <animate attributeName="opacity" from="1" to="0" begin="click" dur="0.45s" fill="freeze" restart="never"/>
      <animateTransform attributeName="transform" type="translate" from="0 0" to="0 -560" begin="click+0.35s" dur="0.01s" fill="freeze" restart="never"/>
    </g>
  </svg>
</section>
```
*(Moving the dismissed cover off-canvas with `translate(0 -560)` guarantees it never blocks later taps or selection.)*

### Recipe 2: Multi-Layer Onion Bubbling + `pathLength="100"` Callout Line
Core insight from `svg-bubbling-strategy-SVG` + `wechat-animating`:
- **Strict Ancestor Chain Rule**: every `begin="click"` `<animate>` / `<animateTransform>` MUST sit directly inside an **ancestor `<g>`** of the deepest clickable `<rect pointer-events="all">`, NEVER inside a sibling `<path>` or sibling `<g>` (siblings do not receive bubbled clicks!).
- To reveal callout lines: animate `stroke-dashoffset` (`100 -> 0`) directly on an ancestor `<g stroke-dashoffset="100">`; child `<path pathLength="100" stroke-dasharray="100 100">` inherits `stroke-dashoffset` automatically.
- To reveal callout cards without hiding the clickable hotspot: use the **施加 → 抵消 (Apply → Counter-Offset)** pattern: place cards off-canvas (`transform="translate(0 700)"`), translate the ancestor `<g>` up (`0 -> -700`), and apply the inverse translate (`0 -> 700`) on an inner wrapper holding the hotspot.

```html
<section style="margin:16px 0;">
  <svg viewBox="0 0 750 560" width="100%" style="display:block;overflow:hidden;">
    <rect x="0" y="0" width="750" height="560" rx="16" fill="#161614"/>
    <image href="https://mmbiz.qpic.cn/REPLACE_PRODUCT_IMG" x="0" y="0" width="750" height="560" preserveAspectRatio="xMidYMid slice"/>

    <!-- Ancestor Layer 1: Leader line inherits stroke-dashoffset -->
    <g stroke-dashoffset="100">
      <animate attributeName="stroke-dashoffset" from="100" to="0" begin="click+0.08s" dur="0.4s" fill="freeze" restart="never"/>
      <path d="M 320 280 L 385 152 L 430 152" fill="none" stroke="#F5F1E8" stroke-width="3" stroke-linecap="round"
            pathLength="100" stroke-dasharray="100 100"/>

      <!-- Ancestor Layer 2: 施加 (slide card up into viewBox) + 抵消 (keep hotspot still) -->
      <g>
        <animateTransform attributeName="transform" type="translate" from="0 0" to="0 -700" begin="click+0.25s" dur="0.32s" fill="freeze" restart="never"/>
        <g transform="translate(0 700)">
          <rect x="430" y="106" width="276" height="92" rx="12" fill="#161614" opacity="0.9"/>
          <text x="454" y="146" font-size="24" font-weight="700" fill="#F5F1E8" font-family="'PingFang SC','Noto Sans CJK SC',sans-serif">YKK 防水双拉链</text>
          <text x="454" y="180" font-size="22" fill="#C9C3B8" font-family="'PingFang SC','Noto Sans CJK SC',sans-serif">顺滑防泼水 · 5000次开合</text>
        </g>

        <g>
          <animateTransform attributeName="transform" type="translate" from="0 0" to="0 700" begin="click+0.25s" dur="0.32s" fill="freeze" restart="never"/>
          <circle cx="320" cy="280" r="8" fill="#E86A33"/>

          <!-- Deepest Layer 3: Pulse + Prompt (fades out) + Transparent Hit Target -->
          <g style="cursor:pointer;">
            <circle cx="320" cy="280" r="18" fill="none" stroke="#FFFFFF" stroke-width="2" opacity="0.85">
              <animate attributeName="r" values="12;24;12" dur="2.2s" repeatCount="indefinite"/>
              <animate attributeName="opacity" values="0.9;0.2;0.9" dur="2.2s" repeatCount="indefinite"/>
            </circle>
            <rect x="210" y="482" width="330" height="48" rx="24" fill="#161614" opacity="0.78"/>
            <text x="375" y="514" text-anchor="middle" font-size="22" fill="#FFFFFF" font-family="'PingFang SC','Noto Sans CJK SC',sans-serif">点击光点 · 查看结构标注</text>
            <animate attributeName="opacity" from="1" to="0" begin="click" dur="0.25s" fill="freeze" restart="never"/>
            <rect x="0" y="0" width="750" height="560" fill="transparent" pointer-events="all"/>
          </g>
        </g>
      </g>
    </g>
  </svg>
</section>
```

### Recipe 3: Sequential Multi-Image Click Switcher (Peel-Off Stack)
Without `id`, stack N full-bleed clickable layers (`Image 1` on top → `Image 2` → `Image 3` at bottom). Each tap peels the top layer off-canvas (`opacity 1->0` + `translate(0 -height)`), revealing the next colorway or angle cleanly. Add a crisp counter badge (`1/3 · 点击切换下一配色`) on each layer.

### Recipe 4: Mid/Bottom-Article Independent Short-Loop Card (4–7s)
**Critical rule**: Elements tied to a long global timeline have declining visibility `(T - t) / T` by the time the reader scrolls down. Any local auto-playing diagram or product feature card placed mid/bottom-article MUST use an independent **4–7 second** `repeatCount="indefinite"` cycle (e.g., gentle `breathe`, `pulse`, `flicker`, or looping `pathLength="100"` line trace).

---

## Part C: Zero-Cost HTML/CSS Scroll & Parallax Recipes (Replaces Paid Editors)

### Recipe 5: Horizontal Follow-Finger Swipe Gallery
Native tactile swipe in both iOS and Android WeChat with zero JS and zero cost.

```html
<section style="margin:18px 0;">
  <section style="display:flex;justify-content:space-between;align-items:center;margin:0 0 8px 0;font-size:13px;color:#7A756E;font-family:'PingFang SC','Noto Sans CJK SC',sans-serif;">
    <span>左右滑动查看多角度实拍</span>
    <span>← 滑动 →</span>
  </section>
  <section style="overflow-x:auto;-webkit-overflow-scrolling:touch;scrollbar-width:none;-ms-overflow-style:none;padding-bottom:2px;">
    <section style="display:flex;width:270%;gap:10px;box-sizing:border-box;">
      <section style="flex:1;min-width:0;border-radius:10px;overflow:hidden;background:#F6F4EF;">
        <img src="https://mmbiz.qpic.cn/REPLACE_CARD_1" style="display:block;width:100%;height:auto;" alt="角度一"/>
        <p style="margin:0;padding:10px 12px;font-size:13px;color:#2C2A27;line-height:1.5;">01 · 防泼水高密牛津布</p>
      </section>
      <section style="flex:1;min-width:0;border-radius:10px;overflow:hidden;background:#F6F4EF;">
        <img src="https://mmbiz.qpic.cn/REPLACE_CARD_2" style="display:block;width:100%;height:auto;" alt="角度二"/>
        <p style="margin:0;padding:10px 12px;font-size:13px;color:#2C2A27;line-height:1.5;">02 · 减压透气背负系统</p>
      </section>
      <section style="flex:1;min-width:0;border-radius:10px;overflow:hidden;background:#F6F4EF;">
        <img src="https://mmbiz.qpic.cn/REPLACE_CARD_3" style="display:block;width:100%;height:auto;" alt="角度三"/>
        <p style="margin:0;padding:10px 12px;font-size:13px;color:#2C2A27;line-height:1.5;">03 · 大容量配件收纳袋</p>
      </section>
    </section>
  </section>
</section>
```
*Sizing guide*: for `N` cards showing ~1.15 cards per viewport (so the next card peeks in as a natural affordance), set inner container width to `round(N * 86)%` (e.g., 3 cards → `260%`–`270%`, 4 cards → `345%`).

### Recipe 6: Seamless Auto Marquee (Pure SVG `animateTransform`)
Far more stable than CSS `@keyframes` (which WeChat strips). Duplicate the strip (`0..W` and `W..2W`) and translate `-W` linearly with `repeatCount="indefinite"`.

```html
<section style="margin:16px 0;">
  <svg viewBox="0 0 750 180" width="100%" style="display:block;overflow:hidden;">
    <rect x="0" y="0" width="750" height="180" fill="#181816"/>
    <!-- Total strip width W = 1200; duplicate at x=1200 for seamless wrap -->
    <g>
      <g>
        <rect x="20" y="24" width="270" height="132" rx="12" fill="#262622"/>
        <text x="155" y="98" text-anchor="middle" font-size="24" fill="#F2EDE4" font-family="'PingFang SC',sans-serif">特性 01 · 防撞加厚</text>
        <rect x="320" y="24" width="270" height="132" rx="12" fill="#262622"/>
        <text x="455" y="98" text-anchor="middle" font-size="24" fill="#F2EDE4" font-family="'PingFang SC',sans-serif">特性 02 · 防泼水面料</text>
        <rect x="620" y="24" width="270" height="132" rx="12" fill="#262622"/>
        <text x="755" y="98" text-anchor="middle" font-size="24" fill="#F2EDE4" font-family="'PingFang SC',sans-serif">特性 03 · 人体工学背带</text>
        <rect x="920" y="24" width="270" height="132" rx="12" fill="#262622"/>
        <text x="1055" y="98" text-anchor="middle" font-size="24" fill="#F2EDE4" font-family="'PingFang SC',sans-serif">特性 04 · 多仓收纳</text>
      </g>
      <g transform="translate(1200 0)">
        <rect x="20" y="24" width="270" height="132" rx="12" fill="#262622"/>
        <text x="155" y="98" text-anchor="middle" font-size="24" fill="#F2EDE4" font-family="'PingFang SC',sans-serif">特性 01 · 防撞加厚</text>
        <rect x="320" y="24" width="270" height="132" rx="12" fill="#262622"/>
        <text x="455" y="98" text-anchor="middle" font-size="24" fill="#F2EDE4" font-family="'PingFang SC',sans-serif">特性 02 · 防泼水面料</text>
        <rect x="620" y="24" width="270" height="132" rx="12" fill="#262622"/>
        <text x="755" y="98" text-anchor="middle" font-size="24" fill="#F2EDE4" font-family="'PingFang SC',sans-serif">特性 03 · 人体工学背带</text>
        <rect x="920" y="24" width="270" height="132" rx="12" fill="#262622"/>
        <text x="1055" y="98" text-anchor="middle" font-size="24" fill="#F2EDE4" font-family="'PingFang SC',sans-serif">特性 04 · 多仓收纳</text>
      </g>
      <animateTransform attributeName="transform" type="translate" from="0 0" to="-1200 0" dur="14s" repeatCount="indefinite"/>
    </g>
  </svg>
</section>
```

### Recipe 7: Zero-Height Overlay & Dual-Layer Horizontal Parallax
Stack a static backdrop using `height: 0; overflow: visible;` beneath a horizontally scrollable foreground (`overflow-x: auto`). As the reader swipes the foreground transparent PNG/SVG horizontally, the background stays anchored—creating instant editorial parallax with zero JS.

```html
<section style="margin:18px 0;overflow:hidden;border-radius:12px;">
  <!-- Static backdrop layer (zero flow height) -->
  <section style="height:0;overflow:visible;pointer-events:none;">
    <svg viewBox="0 0 750 420" width="100%" style="display:block;">
      <rect x="0" y="0" width="750" height="420" fill="#18191B"/>
      <image href="https://mmbiz.qpic.cn/REPLACE_BG_SCENE" x="0" y="0" width="750" height="420" preserveAspectRatio="xMidYMid slice"/>
    </svg>
  </section>
  <!-- Horizontally scrollable foreground layer -->
  <section style="overflow-x:auto;-webkit-overflow-scrolling:touch;scrollbar-width:none;-ms-overflow-style:none;position:relative;">
    <section style="width:200%;display:block;">
      <svg viewBox="0 0 1500 420" width="100%" style="display:block;">
        <!-- Left panel: title card floating over backdrop -->
        <rect x="44" y="268" width="420" height="106" rx="12" fill="#18191B" opacity="0.82"/>
        <text x="72" y="314" font-size="28" font-weight="700" fill="#FFFFFF" font-family="'PingFang SC',sans-serif">场景一 · 舞台后台</text>
        <text x="72" y="352" font-size="22" fill="#D5D2CC" font-family="'PingFang SC',sans-serif">向左滑动，滑出产品主体 →</text>
        <!-- Right panel: cutout product PNG sliding across backdrop -->
        <image href="https://mmbiz.qpic.cn/REPLACE_FOREGROUND_PNG" x="820" y="40" width="600" height="340" preserveAspectRatio="xMidYMid meet"/>
      </svg>
    </section>
  </section>
</section>
```

---

## Part D: Typewriter Caution

- **Safest default (`text-opacity` mode)**: split each character into its own `<text>` positioned along `x` and animate `opacity` (`0;0;1;1` discrete/stepped) to avoid WeChat's `<tspan>` `fill-opacity` invisibility bug.
- **Compact alternative (`tspan-visibility` mode)**: split into `<tspan>` animating `visibility` (`hidden;visible;visible`, `calcMode="discrete"`). Never add manual `dx` spacing on CJK `<tspan>` (CJK glyphs already advance naturally). Always real-device verify both iOS and Android before publishing.
