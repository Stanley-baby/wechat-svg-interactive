#!/usr/bin/env python3
"""Validate HTML/SVG snippets against WeChat Official Account sanitizer rules."""

from __future__ import annotations

import argparse
import json
import re
import sys
from html.parser import HTMLParser
from pathlib import Path

FORBIDDEN_TAGS = {
    "script",
    "style",
    "mpvoice",
    "form",
    "input",
    "button",
    "select",
    "textarea",
    "object",
    "embed",
    "audio",
    "clippath",
    "mask",
    "filter",
}

WARN_TAGS = {
    "lineargradient": "Gradients are often stripped or broken in WeChat MP draft API; prefer layered fills or PNG.",
    "radialgradient": "Gradients are often stripped or broken in WeChat MP draft API; prefer layered fills or PNG.",
    "defs": "<defs> relies on id references which WeChat strips; inline styles or pre-bake assets instead.",
}

MAX_HARD_BYTES = 1_000_000
MAX_RECOMMENDED_BYTES = 500_000
MAX_VIEWBOX_HEIGHT = 20_000
SAFE_ATTR_NAMES = {
    "x",
    "y",
    "width",
    "height",
    "opacity",
    "d",
    "points",
    "r",
    "rx",
    "ry",
    "cx",
    "cy",
    "stroke-width",
    "stroke-linecap",
    "stroke-dashoffset",
    "stroke-dasharray",
    "fill",
    "stroke",
    "visibility",
    "transform",
}


class WeChatSVGValidator(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=False)
        self.errors: list[dict] = []
        self.warnings: list[dict] = []
        self.stack: list[tuple[str, dict[str, str]]] = []
        self.svg_count = 0
        self.animate_count = 0
        self.current_svg_width: float | None = None

    def _add(self, bucket: list[dict], code: str, message: str, line: int) -> None:
        bucket.append({"code": code, "line": line, "message": message})

    def _error(self, code: str, message: str, line: int) -> None:
        self._add(self.errors, code, message, line)

    def _warn(self, code: str, message: str, line: int) -> None:
        self._add(self.warnings, code, message, line)

    def _handle_open(self, tag: str, attrs_list: list[tuple[str, str | None]], self_closing: bool) -> None:
        line, _ = self.getpos()
        tag_lower = tag.lower()
        attrs = {k.lower(): (v or "") for k, v in attrs_list}

        if tag_lower in FORBIDDEN_TAGS:
            extra = " (triggers WeChat API error 45166)" if tag_lower == "mpvoice" else ""
            self._error("FORBIDDEN_TAG", f"Forbidden tag <{tag}>{extra} will be stripped or rejected by WeChat.", line)

        if tag_lower in WARN_TAGS:
            self._warn("FRAGILE_TAG", f"<{tag}>: {WARN_TAGS[tag_lower]}", line)

        if tag_lower == "iframe":
            if "video_iframe" not in attrs.get("class", "") or "data-mpvid" not in attrs:
                self._error("FORBIDDEN_IFRAME", "<iframe> is stripped by WeChat unless it is an official data-mpvid video_iframe.", line)

        # Attribute checks
        for raw_k, raw_v in attrs_list:
            k = raw_k.lower()
            v = raw_v or ""
            if k == "id":
                self._error("FORBIDDEN_ID", f'id="{v}" on <{tag}> will be stripped by WeChat; use nested <g> bubbling or data-cue.', line)
            elif k == "xlink:href":
                self._error("FORBIDDEN_XLINK", f'xlink:href on <{tag}> is stripped by WeChat; use href="..." instead.', line)
            elif k.startswith("on"):
                self._error("INLINE_EVENT_HANDLER", f'Inline JS handler "{raw_k}" on <{tag}> is forbidden by WeChat.', line)
            elif k in ("href", "src") and v.strip().lower().startswith("javascript:"):
                self._error("JAVASCRIPT_URI", f'javascript: URI in {raw_k} on <{tag}> is forbidden.', line)
            elif k == "class" and tag_lower != "iframe":
                self._warn("CLASS_ATTR", f'class="{v}" on <{tag}> is often stripped by WeChat; use inline style or SVG attributes.', line)
            elif k == "style":
                low_style = v.lower()
                if "position:fixed" in low_style.replace(" ", ""):
                    self._warn("FIXED_POSITION", f'position:fixed in style on <{tag}> is rewritten/dropped by WeChat.', line)
                if "!important" in low_style:
                    self._warn("IMPORTANT_STYLE", f'!important in style on <{tag}> may be stripped by WeChat.', line)
                if "@font-face" in low_style:
                    self._error("WEB_FONT", f"@font-face on <{tag}> is unsupported in WeChat.", line)

        # SVG-specific checks
        if tag_lower == "svg":
            self.svg_count += 1
            vb = attrs.get("viewbox", "").strip()
            if not vb:
                self._warn("MISSING_VIEWBOX", "<svg> is missing viewBox; mobile scaling may break.", line)
            else:
                parts = re.split(r"[\s,]+", vb)
                if len(parts) == 4:
                    try:
                        w = float(parts[2])
                        h = float(parts[3])
                        self.current_svg_width = w
                        if h > MAX_VIEWBOX_HEIGHT:
                            self._warn("TALL_VIEWBOX", f"SVG viewBox height {h:g} exceeds recommended {MAX_VIEWBOX_HEIGHT}; split into sections.", line)
                    except ValueError:
                        self._error("INVALID_VIEWBOX", f'Invalid viewBox="{vb}" on <svg>.', line)

        if tag_lower in ("image", "img"):
            url = attrs.get("href", "") or attrs.get("src", "")
            if url:
                if url.startswith("data:"):
                    self._warn("DATA_URI_IMAGE", f"<{tag}> uses data: URI; check total payload stays well under 1MB.", line)
                elif not re.match(r"^https?://mmbiz\.qpic\.cn/", url):
                    self._warn(
                        "NON_MMBIZ_IMAGE",
                        f'<{tag}> points to non-WeChat URL "{url[:72]}"; upload to WeChat media library and replace with mmbiz.qpic.cn URL before publishing.',
                        line,
                    )

        if tag_lower == "text" and self.current_svg_width and self.current_svg_width >= 600:
            fs = attrs.get("font-size", "")
            if fs:
                m = re.match(r"^([0-9]+(?:\.[0-9]+)?)", fs.strip())
                if m and float(m.group(1)) < 22:
                    self._warn("SMALL_SVG_FONT", f'font-size="{fs}" on {self.current_svg_width:g}-wide SVG may be hard to read on phones (recommend >= 22).', line)

        if tag_lower in ("animate", "animatetransform", "animatemotion", "set"):
            self.animate_count += 1
            self._validate_smil(tag_lower, attrs, line)

        if not self_closing:
            self.stack.append((tag_lower, attrs))

    def _validate_smil(self, tag: str, attrs: dict[str, str], line: int) -> None:
        attr_name = attrs.get("attributename", "").strip()
        if attr_name == "fill-opacity":
            self._error("FILL_OPACITY_BUG", 'attributeName="fill-opacity" breaks text visibility in WeChat; animate "opacity" instead.', line)
        elif attr_name and attr_name not in SAFE_ATTR_NAMES:
            self._warn("UNCOMMON_SMIL_ATTR", f'attributeName="{attr_name}" is outside the verified WeChat safe whitelist; verify on iOS and Android.', line)

        if attr_name == "stroke-dashoffset" and self.stack:
            parent_tag, parent_attrs = self.stack[-1]
            if parent_tag in ("path", "line", "polyline", "polygon", "rect", "circle", "ellipse"):
                if "pathlength" not in parent_attrs:
                    self._warn(
                        "MISSING_PATHLENGTH",
                        f'<{parent_tag}> animates stroke-dashoffset without pathLength="100"; long paths may draw incompletely.',
                        line,
                    )

        # Dead hotspot check: visibility="hidden" on parent with click trigger directly on it
        begin_val = attrs.get("begin", "").lower()
        if ("click" in begin_val or "touchstart" in begin_val) and self.stack:
            parent_tag, parent_attrs = self.stack[-1]
            if parent_attrs.get("visibility", "").lower() == "hidden":
                self._warn(
                    "HIDDEN_CLICK_TARGET",
                    f'<{parent_tag} visibility="hidden"> has click-triggered <{tag}>; hidden elements cannot receive clicks unless a visible/transparent pointer-events="all" child triggers bubbling.',
                    line,
                )

        # Validate keyTimes and values alignment
        key_times_raw = attrs.get("keytimes", "").strip()
        values_raw = attrs.get("values", "").strip()
        if key_times_raw:
            kt_parts = [p.strip() for p in key_times_raw.split(";") if p.strip() != ""]
            nums: list[float] = []
            for p in kt_parts:
                try:
                    val = float(p)
                except ValueError:
                    self._error("INVALID_KEYTIMES", f'Non-numeric keyTimes entry "{p}" on <{tag}>.', line)
                    return
                if val < 0.0 or val > 1.0:
                    self._error("KEYTIMES_RANGE", f'keyTimes value "{p}" outside [0, 1] on <{tag}>.', line)
                nums.append(val)
            for i in range(1, len(nums)):
                if nums[i] < nums[i - 1]:
                    self._error("KEYTIMES_ORDER", f'keyTimes "{key_times_raw}" is not monotonically non-decreasing on <{tag}>.', line)
                    break
            if values_raw:
                val_parts = [p.strip() for p in values_raw.split(";")]
                if len(val_parts) != len(kt_parts):
                    self._error(
                        "KEYTIMES_VALUES_MISMATCH",
                        f"keyTimes count ({len(kt_parts)}) != values count ({len(val_parts)}) on <{tag}>.",
                        line,
                    )

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self._handle_open(tag, attrs, self_closing=False)

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self._handle_open(tag, attrs, self_closing=True)

    def handle_endtag(self, tag: str) -> None:
        tag_lower = tag.lower()
        for idx in range(len(self.stack) - 1, -1, -1):
            if self.stack[idx][0] == tag_lower:
                self.stack = self.stack[:idx]
                if tag_lower == "svg":
                    self.current_svg_width = None
                return


def validate_file(path: Path) -> dict:
    raw_bytes = path.read_bytes()
    size_bytes = len(raw_bytes)
    text = raw_bytes.decode("utf-8", errors="replace")

    parser = WeChatSVGValidator()
    parser.feed(text)
    parser.close()

    if size_bytes > MAX_HARD_BYTES:
        parser.errors.append(
            {
                "code": "PAYLOAD_TOO_LARGE",
                "line": 1,
                "message": f"File size {size_bytes:,} bytes exceeds WeChat's ~1MB limit; compress or split into multiple blocks.",
            }
        )
    elif size_bytes > MAX_RECOMMENDED_BYTES:
        parser.warnings.append(
            {
                "code": "PAYLOAD_LARGE",
                "line": 1,
                "message": f"File size {size_bytes:,} bytes exceeds recommended 500KB ceiling.",
            }
        )

    return {
        "file": str(path),
        "ok": len(parser.errors) == 0,
        "size_bytes": size_bytes,
        "size_kb": round(size_bytes / 1024, 1),
        "svg_count": parser.svg_count,
        "animate_count": parser.animate_count,
        "error_count": len(parser.errors),
        "warning_count": len(parser.warnings),
        "errors": parser.errors,
        "warnings": parser.warnings,
    }


def main() -> int:
    ap = argparse.ArgumentParser(description="Validate WeChat Official Account HTML/SVG interactive snippets.")
    ap.add_argument("input_file", help="Path to .svg or .html snippet file")
    ap.add_argument("--json", action="store_true", help="Output JSON report")
    args = ap.parse_args()

    target = Path(args.input_file)
    if not target.is_file():
        print(f"Error: file not found: {target}", file=sys.stderr)
        return 2

    report = validate_file(target)
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        status = "PASS (0 errors)" if report["ok"] else f"FAIL ({report['error_count']} errors)"
        print(f"[WeChat SVG Validator] {status}")
        print(
            f"File: {report['file']} | Size: {report['size_kb']} KB | "
            f"SVGs: {report['svg_count']} | SMIL nodes: {report['animate_count']} | "
            f"Warnings: {report['warning_count']}"
        )
        for err in report["errors"]:
            print(f"  ERROR   L{err['line']} [{err['code']}]: {err['message']}")
        for warn in report["warnings"]:
            print(f"  WARNING L{warn['line']} [{warn['code']}]: {warn['message']}")

    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
