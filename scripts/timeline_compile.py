#!/usr/bin/env python3
"""Compile timeline.json into WeChat-whitelist-safe SMIL animations on a data-cue SVG skeleton."""

from __future__ import annotations

import argparse
import json
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

SVG_NS = "http://www.w3.org/2000/svg"
ET.register_namespace("", SVG_NS)


def _tag(name: str) -> str:
    return f"{{{SVG_NS}}}{name}"


def _fmt(val: float) -> str:
    text = f"{val:.4f}".rstrip("0").rstrip(".")
    return text if text else "0"


def _clamp(val: float, lo: float = 0.0, hi: float = 1.0) -> float:
    return max(lo, min(hi, val))


def _make_node(tag_name: str, attrs: dict[str, str]) -> ET.Element:
    el = ET.Element(_tag(tag_name))
    for k, v in attrs.items():
        el.set(k, str(v))
    return el


def _find_by_cue(root: ET.Element) -> dict[str, tuple[ET.Element, ET.Element | None]]:
    found: dict[str, tuple[ET.Element, ET.Element | None]] = {}

    def walk(node: ET.Element, parent: ET.Element | None) -> None:
        cue = node.get("data-cue")
        if cue:
            found[cue] = (node, parent)
        for child in list(node):
            walk(child, node)

    walk(root, None)
    return found


def _apply_cue(el: ET.Element, cue: dict, duration: float, loop: bool) -> int:
    at = float(cue["at"])
    dur = float(cue["dur"])
    effect = cue["effect"]
    a = _clamp(at / duration)
    b = _clamp((at + dur) / duration, a, 1.0)
    kt = f"0;{_fmt(a)};{_fmt(b)};1"
    common = {
        "begin": "0s",
        "dur": f"{_fmt(duration)}s",
        "repeatCount": "indefinite" if loop else "1",
    }
    if not loop:
        common["fill"] = "freeze"

    nodes: list[ET.Element] = []
    if effect == "fade-in":
        el.set("opacity", "0")
        nodes.append(_make_node("animate", {**common, "attributeName": "opacity", "values": "0;0;1;1", "keyTimes": kt}))
    elif effect == "fade-out":
        nodes.append(_make_node("animate", {**common, "attributeName": "opacity", "values": "1;1;0;0", "keyTimes": kt}))
    elif effect == "appear":
        el.set("visibility", "hidden")
        nodes.append(_make_node("animate", {**common, "attributeName": "visibility", "values": "hidden;hidden;visible;visible", "keyTimes": kt, "calcMode": "discrete"}))
    elif effect == "vanish":
        nodes.append(_make_node("animate", {**common, "attributeName": "visibility", "values": "visible;visible;hidden;hidden", "keyTimes": kt, "calcMode": "discrete"}))
    elif effect == "flash":
        kt_flash = f"0;{_fmt(a)};{_fmt(a)};{_fmt(b)};{_fmt(b)};1"
        nodes.append(_make_node("animate", {**common, "attributeName": "opacity", "values": "1;1;0;0;1;1", "keyTimes": kt_flash}))
    elif effect == "rise":
        dy = float(cue.get("dy", 16))
        el.set("opacity", "0")
        nodes.append(_make_node("animate", {**common, "attributeName": "opacity", "values": "0;0;1;1", "keyTimes": kt}))
        nodes.append(_make_node("animateTransform", {**common, "attributeName": "transform", "type": "translate", "values": f"0 {_fmt(dy)};0 {_fmt(dy)};0 0;0 0", "keyTimes": kt}))
    elif effect == "sink":
        dy = float(cue.get("dy", 16))
        nodes.append(_make_node("animate", {**common, "attributeName": "opacity", "values": "1;1;0;0", "keyTimes": kt}))
        nodes.append(_make_node("animateTransform", {**common, "attributeName": "transform", "type": "translate", "values": f"0 0;0 0;0 {_fmt(dy)};0 {_fmt(dy)}", "keyTimes": kt}))
    elif effect == "wipe":
        dx = float(cue.get("dx", 80))
        el.set("opacity", "0")
        nodes.append(_make_node("animate", {**common, "attributeName": "opacity", "values": "0;0;1;1", "keyTimes": kt}))
        nodes.append(_make_node("animateTransform", {**common, "attributeName": "transform", "type": "translate", "values": f"-{_fmt(dx)} 0;-{_fmt(dx)} 0;0 0;0 0", "keyTimes": kt}))
    elif effect == "draw":
        length = float(cue.get("length", 100))
        el.set("pathLength", _fmt(length))
        el.set("stroke-dasharray", f"{_fmt(length)} {_fmt(length)}")
        el.set("stroke-dashoffset", _fmt(length))
        nodes.append(_make_node("animate", {**common, "attributeName": "stroke-dashoffset", "values": f"{_fmt(length)};{_fmt(length)};0;0", "keyTimes": kt}))
    else:
        raise ValueError(f"Unsupported cue effect: {effect}")

    for n in nodes:
        el.append(n)
    return len(nodes)


def _apply_loop(el: ET.Element, spec: dict) -> int:
    effect = spec["effect"]
    dur = f"{_fmt(float(spec['dur']))}s"
    common = {"begin": "0s", "dur": dur, "repeatCount": "indefinite"}

    if effect == "blink":
        node = _make_node("animate", {**common, "attributeName": "opacity", "values": "1;1;0;0", "keyTimes": "0;0.5;0.5;1"})
    elif effect == "flicker":
        node = _make_node("animate", {**common, "attributeName": "opacity", "values": "1;1;0;1;1", "keyTimes": "0;0.92;0.95;0.98;1"})
    elif effect == "pulse":
        v_from = _fmt(float(spec.get("from", 1)))
        v_to = _fmt(float(spec.get("to", 0.35)))
        node = _make_node("animate", {**common, "attributeName": "opacity", "values": f"{v_from};{v_to};{v_from}", "keyTimes": "0;0.5;1"})
    elif effect == "breathe":
        dy = _fmt(float(spec.get("dy", -10)))
        node = _make_node("animateTransform", {**common, "attributeName": "transform", "type": "translate", "values": f"0 0;0 {dy};0 0", "keyTimes": "0;0.5;1"})
    elif effect == "swing":
        amp = float(spec.get("amp", 6))
        cx, cy = spec["pivot"]
        node = _make_node("animateTransform", {**common, "attributeName": "transform", "type": "rotate", "values": f"-{_fmt(amp)} {_fmt(cx)} {_fmt(cy)};{_fmt(amp)} {_fmt(cx)} {_fmt(cy)};-{_fmt(amp)} {_fmt(cx)} {_fmt(cy)}", "keyTimes": "0;0.5;1"})
    elif effect == "spin":
        cx, cy = spec["pivot"]
        node = _make_node("animateTransform", {**common, "attributeName": "transform", "type": "rotate", "from": f"0 {_fmt(cx)} {_fmt(cy)}", "to": f"360 {_fmt(cx)} {_fmt(cy)}"})
    elif effect == "marquee":
        dx = _fmt(float(spec.get("dx", -1200)))
        node = _make_node("animateTransform", {**common, "attributeName": "transform", "type": "translate", "from": "0 0", "to": f"{dx} 0"})
    else:
        raise ValueError(f"Unsupported loop effect: {effect}")

    el.append(node)
    return 1


def _apply_interactive(el: ET.Element, spec: dict) -> int:
    effect = spec["effect"]
    delay = float(spec.get("delay", 0))
    dur = f"{_fmt(float(spec.get('dur', 0.4)))}s"
    begin = "click" if delay <= 0 else f"click+{_fmt(delay)}s"
    common = {"begin": begin, "dur": dur, "fill": "freeze", "restart": "never"}

    nodes: list[ET.Element] = []
    if effect == "fade-in":
        el.set("opacity", "0")
        nodes.append(_make_node("animate", {**common, "attributeName": "opacity", "from": "0", "to": "1"}))
    elif effect == "fade-out":
        nodes.append(_make_node("animate", {**common, "attributeName": "opacity", "from": "1", "to": "0"}))
    elif effect == "dismiss-up":
        dy = float(spec.get("dy", -600))
        nodes.append(_make_node("animate", {**common, "attributeName": "opacity", "from": "1", "to": "0"}))
        shift_begin = f"click+{_fmt(delay + float(spec.get('dur', 0.4)))}s"
        nodes.append(_make_node("animateTransform", {"begin": shift_begin, "dur": "0.01s", "fill": "freeze", "restart": "never", "attributeName": "transform", "type": "translate", "from": "0 0", "to": f"0 {_fmt(dy)}"}))
    elif effect == "rise":
        dy = float(spec.get("dy", 16))
        el.set("opacity", "0")
        nodes.append(_make_node("animate", {**common, "attributeName": "opacity", "from": "0", "to": "1"}))
        nodes.append(_make_node("animateTransform", {**common, "attributeName": "transform", "type": "translate", "from": f"0 {_fmt(dy)}", "to": "0 0"}))
    elif effect == "draw":
        length = float(spec.get("length", 100))
        el.set("pathLength", _fmt(length))
        el.set("stroke-dasharray", f"{_fmt(length)} {_fmt(length)}")
        el.set("stroke-dashoffset", _fmt(length))
        nodes.append(_make_node("animate", {**common, "attributeName": "stroke-dashoffset", "from": _fmt(length), "to": "0"}))
    else:
        raise ValueError(f"Unsupported interactive effect: {effect}")

    for n in nodes:
        el.append(n)
    return len(nodes)


def _apply_typewriter(
    el: ET.Element,
    parent: ET.Element | None,
    spec: dict,
    duration: float,
    loop: bool,
    cue_map: dict[str, tuple[ET.Element, ET.Element | None]],
) -> int:
    text_content = "".join(el.itertext())
    if not text_content:
        return 0
    at = float(spec["at"])
    per = float(spec.get("per", 0.25))
    mode = spec.get("mode", "text-opacity")
    font_size = float(el.get("font-size", "32"))
    step = float(spec.get("step", font_size))
    common = {
        "begin": "0s",
        "dur": f"{_fmt(duration)}s",
        "repeatCount": "indefinite" if loop else "1",
    }
    if not loop:
        common["fill"] = "freeze"

    injected = 0
    if mode == "text-opacity" and parent is not None:
        base_x = float(el.get("x", "0"))
        wrapper = ET.Element(_tag("g"))
        if el.get("data-cue"):
            wrapper.set("data-cue", el.get("data-cue", ""))
        base_attrs = {k: v for k, v in el.attrib.items() if k not in ("x", "data-cue")}
        for idx, ch in enumerate(text_content):
            t_char = _clamp((at + idx * per) / duration)
            char_el = ET.Element(_tag("text"), {**base_attrs, "x": _fmt(base_x + idx * step), "opacity": "0"})
            char_el.text = ch
            char_el.append(
                _make_node(
                    "animate",
                    {
                        **common,
                        "attributeName": "opacity",
                        "values": "0;1;1",
                        "keyTimes": f"0;{_fmt(t_char)};1",
                        "calcMode": "discrete",
                    },
                )
            )
            wrapper.append(char_el)
            injected += 1
        idx_in_parent = list(parent).index(el)
        parent.remove(el)
        parent.insert(idx_in_parent, wrapper)
    else:
        el.text = None
        for child in list(el):
            el.remove(child)
        for idx, ch in enumerate(text_content):
            t_char = _clamp((at + idx * per) / duration)
            sp = ET.Element(_tag("tspan"))
            sp.text = ch
            sp.append(
                _make_node(
                    "animate",
                    {
                        **common,
                        "attributeName": "visibility",
                        "values": "hidden;visible;visible",
                        "keyTimes": f"0;{_fmt(t_char)};1",
                        "calcMode": "discrete",
                    },
                )
            )
            el.append(sp)
            injected += 1

    cursor_id = spec.get("cursor")
    if cursor_id and cursor_id in cue_map:
        cursor_el, _ = cue_map[cursor_id]
        kt_list = ["0"]
        val_list = ["0 0"]
        for idx in range(len(text_content)):
            t_char = _clamp((at + idx * per) / duration)
            kt_list.append(_fmt(t_char))
            val_list.append(f"{_fmt((idx + 1) * step)} 0")
        kt_list.append("1")
        val_list.append(f"{_fmt(len(text_content) * step)} 0")
        cursor_el.append(
            _make_node(
                "animateTransform",
                {
                    **common,
                    "attributeName": "transform",
                    "type": "translate",
                    "values": ";".join(val_list),
                    "keyTimes": ";".join(kt_list),
                    "calcMode": "discrete",
                },
            )
        )
        injected += 1

    return injected


def compile_timeline(timeline_path: Path, skeleton_path: Path, out_path: Path, strip_cues: bool = False) -> dict:
    cfg = json.loads(timeline_path.read_text(encoding="utf-8"))
    tl = cfg.get("timeline", {})
    duration = float(tl.get("duration", 16.0))
    loop = bool(tl.get("loop", True))

    tree = ET.parse(skeleton_path)
    root = tree.getroot()
    cue_map = _find_by_cue(root)

    missing: list[str] = []
    injected = 0

    for cue in cfg.get("cues", []):
        cid = cue["id"]
        if cid not in cue_map:
            missing.append(cid)
            continue
        injected += _apply_cue(cue_map[cid][0], cue, duration, loop)

    for spec in cfg.get("loops", []):
        cid = spec["id"]
        if cid not in cue_map:
            missing.append(cid)
            continue
        injected += _apply_loop(cue_map[cid][0], spec)

    for spec in cfg.get("interactive", []):
        cid = spec["id"]
        if cid not in cue_map:
            missing.append(cid)
            continue
        injected += _apply_interactive(cue_map[cid][0], spec)

    for spec in cfg.get("typewriter", []):
        cid = spec["id"]
        if cid not in cue_map:
            missing.append(cid)
            continue
        el, parent = cue_map[cid]
        injected += _apply_typewriter(el, parent, spec, duration, loop, cue_map)

    if strip_cues:
        for node in root.iter():
            if "data-cue" in node.attrib:
                del node.attrib["data-cue"]

    ET.indent(tree, space="  ")
    out_path.parent.mkdir(parents=True, exist_ok=True)
    tree.write(out_path, encoding="utf-8", xml_declaration=False)

    return {
        "ok": len(missing) == 0,
        "output": str(out_path),
        "duration": duration,
        "loop": loop,
        "injected_nodes": injected,
        "missing_cues": missing,
    }


def main() -> int:
    ap = argparse.ArgumentParser(description="Compile timeline.json into a WeChat-safe SMIL SVG.")
    ap.add_argument("timeline_json", help="Path to timeline.json")
    ap.add_argument("skeleton_svg", help="Path to skeleton .svg with data-cue attributes")
    ap.add_argument("-o", "--output", required=True, help="Output compiled .svg path")
    ap.add_argument("--strip-cues", action="store_true", help="Remove data-cue attributes after compiling")
    args = ap.parse_args()

    result = compile_timeline(Path(args.timeline_json), Path(args.skeleton_svg), Path(args.output), strip_cues=args.strip_cues)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
