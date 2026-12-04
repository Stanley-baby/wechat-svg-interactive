# Timeline DSL Specification (`timeline.json`)

Used with `scripts/timeline_compile.py` when building multi-screen auto-playing SVG zines or complex multi-beat animations. Humans author readable timestamps in seconds; the compiler computes exact normalized `keyTimes` (`0`–`1`) and injects SMIL nodes into tagged `data-cue="..."` SVG elements.

## Top-Level Schema

```json
{
  "timeline": {
    "duration": 20.0,
    "loop": true
  },
  "cues": [],
  "loops": [],
  "typewriter": [],
  "interactive": []
}
```

Each `data-cue` element should belong to **only one** section to prevent conflicting SMIL animations.

## 1. `timeline`
- `duration` (number, required): Master cycle duration in seconds (recommended `12`–`30`s).
- `loop` (bool, optional, default `true`): `true` → `repeatCount="indefinite"`, `false` → `repeatCount="1"` + `fill="freeze"`.

## 2. `cues[]` — Master Timeline Four-Segment Beats
Every cue compiles `a = clamp(at / T, 0, 1)` and `b = clamp((at + dur) / T, a, 1)` into a 4-segment sequence (`0→a` hold initial · `a→b` transition · `b→1` hold final).

| Field | Type | Notes |
| --- | --- | --- |
| `id` | string | Matches `data-cue="<id>"` in skeleton SVG |
| `at` | number | Start time in seconds (`0 <= at < duration`) |
| `dur` | number | Transition duration in seconds |
| `effect` | string | `fade-in`, `fade-out`, `appear`, `vanish`, `flash`, `rise`, `sink`, `draw`, `wipe` |
| `dx` / `dy` | number | Optional offset for `rise`/`sink` (default `dy=16`) or `wipe` (default `dx=80`) |
| `length` | number | Optional stroke length for `draw` (default `100`, paired with `pathLength="100"`) |

## 3. `loops[]` — Independent Short Cycles (Recommended for Mid/Bottom Cards)
Runs on its own cycle (`dur`, typically `4`–`7`s), completely independent of `timeline.duration`.

| `effect` | Optional Fields | Behavior |
| --- | --- | --- |
| `blink` | `dur` | Crisp on/off blink (`opacity` `1;1;0;0`) |
| `flicker` | `dur` | Natural occasional blink (`keyTimes="0;0.92;0.95;0.98;1"`) |
| `pulse` | `dur`, `from` (`1`), `to` (`0.35`) | Soft breathing opacity |
| `breathe` | `dur`, `dy` (`-10`) | Gentle vertical float (`translate`) |
| `swing` | `dur`, `amp` (`6`), `pivot` (`[cx, cy]` required) | Pendulum rotation |
| `spin` | `dur`, `pivot` (`[cx, cy]` required) | Continuous 360° rotation |
| `marquee` | `dur`, `dx` (`-1200`) | Linear infinite horizontal translation |

## 4. `typewriter[]` — Per-Character Reveal
Expands a placeholder `<text data-cue="hero-line">你好，世界。</text>` into character-level animated nodes.

| Field | Type | Notes |
| --- | --- | --- |
| `id` | string | Matches `<text data-cue="<id>">` |
| `at` | number | Start second of first character |
| `per` | number | Seconds per character (default `0.25`) |
| `mode` | string | `"text-opacity"` (default, safest across WeChat clients) or `"tspan-visibility"` |
| `step` | number | Horizontal step per character in `text-opacity` mode (defaults to `font-size`) |
| `cursor` | string | Optional `data-cue` of a cursor `<rect>` to step along with each character |

## 5. `interactive[]` — Click-Triggered SMIL Actions
Injects `begin="click"` (or `click+<delay>s`), `fill="freeze"`, `restart="never"` animations onto `data-cue` nodes (combine with nested `<g>` bubbling for multi-layer reveal).

| Field | Type | Notes |
| --- | --- | --- |
| `id` | string | Matches `data-cue="<id>"` |
| `effect` | string | `fade-in`, `fade-out`, `draw`, `dismiss-up`, `rise` |
| `delay` | number | Optional delay in seconds after click (`0` → `begin="click"`, `0.2` → `begin="click+0.2s"`) |
| `dur` | number | Duration in seconds (default `0.4`) |
| `dy` | number | Optional vertical travel for `rise` (`16`) or `dismiss-up` (`-600`) |

## Usage

```bash
python3 scripts/timeline_compile.py timeline.json skeleton.svg -o compiled.svg
python3 scripts/validate_wechat_svg.py compiled.svg
python3 scripts/build_preview.py compiled.svg -o preview.html
```
