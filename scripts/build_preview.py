#!/usr/bin/env python3
"""WeChat SVG/HTML free-canvas workbench with local annotations, inline edits, and live AI wake bridge.

Zero third-party dependencies (Python stdlib only).

Modes:
  1. Standalone HTML (default):
       python3 build_preview.py a.html b.html -o canvas.html --title "Preview"
       python3 build_preview.py ./drafts/ -o canvas.html --title "Preview"
  2. Live collaboration server (hot reload + dir watch + Enter-to-save comments + write-back edits):
       python3 build_preview.py ./drafts/ -o canvas.html --serve --port 4318 --open
  3. Wake bridge (block until a pending comment arrives, then print JSON and exit 0):
       python3 build_preview.py --wait-comment --comments-file .wxsvg_comments.json [--new-only]
  4. Resolve a comment after editing:
       python3 build_preview.py --resolve <id> --reply "Done" --comments-file .wxsvg_comments.json
  5. Read feedback embedded in a returned offline HTML copy (or state JSON):
       python3 build_preview.py --read-feedback returned-copy.html
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import html
import json
import mimetypes
import os
import re
import secrets
import shutil
import socket
import subprocess
import sys
import threading
import time
import urllib.parse
import uuid
import webbrowser
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from validate_wechat_svg import validate_file  # noqa: E402

DUR_RE = re.compile(r'\bdur\s*=\s*["\']([0-9]+(?:\.[0-9]+)?)s["\']', re.I)
DATA_IMG_RE = re.compile(r'''(?:src|href)\s*=\s*["']data:image/''', re.I)
FEEDBACK_BLOCK_RE = re.compile(
    r'<script\s+type="application/json"\s+id="wxsvg-feedback-data">(.*?)</script>',
    re.S | re.I,
)
SUPPORTED_EXTS = {".html", ".htm", ".svg"}
SKIP_DIRS = {".git", "__pycache__", "node_modules", ".wxsvg_assets", ".wxsvg_trash", ".venv", "venv"}
VALID_DECISIONS = {"", "adopt", "reject", "keep"}
DEFAULT_COMMENTS_NAME = ".wxsvg_comments.json"
DEFAULT_STATE_NAME = ".wxsvg_state.json"
DEFAULT_ASSETS_DIR = ".wxsvg_assets"
DEFAULT_TRASH_DIR = ".wxsvg_trash"

HTML_TEMPLATE = r"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8" />
<meta name="viewport" content="width=device-width, initial-scale=1.0" />
<meta name="wxsvg-canvas" content="1" />
<title>__TITLE__ — 公众号自由画布工作台</title>
<style>
  :root {
    --canvas-bg: #EDE9E1;
    --canvas-dot: rgba(20, 20, 19, 0.13);
    --bar-bg: rgba(255, 255, 255, 0.96);
    --bar-fg: #1E1D1B;
    --bar-muted: #5C5851;
    --bar-border: rgba(20, 20, 19, 0.12);
    --bar-surface: rgba(20, 20, 19, 0.055);
    --bar-surface-hover: rgba(20, 20, 19, 0.10);
    --bar-surface-active: rgba(20, 20, 19, 0.14);
    --bar-stroke: rgba(20, 20, 19, 0.14);
    --bar-shadow: 0 8px 26px rgba(0, 0, 0, 0.09);
    --minimap-bg: rgba(255, 255, 255, 0.96);
    --minimap-item-fill: rgba(30, 29, 27, 0.16);
    --minimap-item-stroke: rgba(30, 29, 27, 0.24);
    --minimap-view-stroke: #D4532A;
    --surface: #FFFFFF;
    --surface-2: #F7F4EE;
    --fg: #1E1D1B;
    --muted: #6F6B64;
    --phone-bg: #FFFFFF;
    --article-fg: #222222;
    --article-muted: #7F7F7F;
    --border: rgba(0, 0, 0, 0.11);
    --accent: #D4532A;
    --accent-soft: rgba(212, 83, 42, 0.12);
    --ok: #2D8A5E;
    --warn: #B7791F;
    --err: #C53030;
    --pin-bg: #D4532A;
    --pin-draft: #D98A1C;
    --pin-done: #2D8A5E;
    --shadow: 0 18px 46px rgba(0, 0, 0, 0.14);
    --article-pad-x: 16px;
  }
  body.dark {
    --canvas-bg: #111110;
    --canvas-dot: rgba(255, 255, 255, 0.09);
    --bar-bg: rgba(24, 24, 22, 0.96);
    --bar-fg: #F5F1E8;
    --bar-muted: #D5CFC4;
    --bar-border: rgba(255, 255, 255, 0.12);
    --bar-surface: rgba(255, 255, 255, 0.08);
    --bar-surface-hover: rgba(255, 255, 255, 0.16);
    --bar-surface-active: rgba(255, 255, 255, 0.22);
    --bar-stroke: rgba(255, 255, 255, 0.16);
    --bar-shadow: 0 8px 24px rgba(0, 0, 0, 0.28);
    --minimap-bg: rgba(24, 24, 22, 0.96);
    --minimap-item-fill: rgba(245, 241, 232, 0.34);
    --minimap-item-stroke: rgba(255, 255, 255, 0.2);
    --minimap-view-stroke: #F08A68;
    --surface: #1C1B19;
    --surface-2: #24221F;
    --fg: #F2EEE6;
    --muted: #9E988E;
    --phone-bg: #191919;
    --article-fg: #E5E5E5;
    --article-muted: #8E8E93;
    --border: rgba(255, 255, 255, 0.12);
    --shadow: 0 22px 52px rgba(0, 0, 0, 0.52);
  }
  * { box-sizing: border-box; }
  html, body {
    margin: 0;
    padding: 0;
    width: 100%;
    height: 100%;
    overflow: hidden;
    background: var(--canvas-bg);
    color: var(--fg);
    font-family: 'PingFang SC', 'Noto Sans CJK SC', -apple-system, BlinkMacSystemFont, sans-serif;
    user-select: none;
  }

  /* ---------- Topbar (compact single row) ---------- */
  .topbar {
    position: fixed;
    top: 10px;
    left: 12px;
    right: 12px;
    z-index: 60;
    background: var(--bar-bg);
    color: var(--bar-fg);
    border: 1px solid var(--bar-border);
    border-radius: 12px;
    padding: 5px 10px;
    min-height: 44px;
    box-shadow: var(--bar-shadow);
    display: flex;
    flex-direction: column;
    justify-content: center;
    gap: 6px;
  }
  .bar-row {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 10px;
    flex-wrap: nowrap;
  }
  .meta {
    display: flex;
    align-items: center;
    gap: 8px;
    font-size: 12.5px;
    min-width: 0;
    flex: 1 1 auto;
  }
  .meta strong {
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
    max-width: clamp(120px, 28vw, 420px);
  }
  .nav-toggle-btn {
    border: 1px solid var(--bar-stroke);
    background: var(--bar-surface);
    color: var(--bar-fg);
    padding: 4px 8px;
    border-radius: 7px;
    font-size: 11.5px;
    cursor: pointer;
    font-family: inherit;
    display: inline-flex;
    align-items: center;
    gap: 5px;
    white-space: nowrap;
    flex-shrink: 0;
  }
  .nav-toggle-btn:hover { background: var(--bar-surface-hover); }
  .nav-toggle-btn.active { background: var(--bar-surface-active); border-color: var(--bar-stroke); }
  .more-wrap { position: relative; flex-shrink: 0; }
  .more-menu {
    position: absolute;
    top: calc(100% + 7px);
    right: 0;
    width: 248px;
    max-height: calc(100vh - 76px);
    overflow-y: auto;
    overscroll-behavior: contain;
    background: var(--surface);
    color: var(--fg);
    border: 1px solid var(--bar-border);
    border-radius: 12px;
    padding: 6px;
    box-shadow: 0 18px 44px rgba(0, 0, 0, 0.18), 0 2px 6px rgba(0, 0, 0, 0.06);
    display: none;
    flex-direction: column;
    gap: 2px;
    z-index: 75;
    text-align: left;
  }
  body.dark .more-menu {
    background: rgba(28, 27, 25, 0.98);
    box-shadow: 0 20px 48px rgba(0, 0, 0, 0.48), 0 2px 8px rgba(0, 0, 0, 0.28);
  }
  .more-menu.open { display: flex; }
  .more-sep { height: 1px; background: var(--bar-border); margin: 4px 2px; }
  .more-row {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 8px;
    min-height: 32px;
    padding: 5px 8px;
    border-radius: 8px;
    border: none;
    background: transparent;
    color: var(--fg);
    font-size: 12px;
    font-weight: 500;
    font-family: inherit;
    cursor: pointer;
    text-align: left;
    width: 100%;
    transition: background 0.12s ease, color 0.12s ease;
  }
  .more-row:hover { background: var(--bar-surface-hover); }
  .more-menu button:focus-visible {
    outline: 2px solid var(--accent);
    outline-offset: -1px;
  }
  .more-filter-wrap {
    display: flex;
    flex-direction: column;
  }
  .more-menu .ab-parent-trigger {
    padding: 6px 8px;
  }
  .more-menu .ab-parent-list {
    position: fixed;
    z-index: 90;
    margin-top: 0;
    max-height: 240px;
    padding: 4px;
    border-radius: 10px;
    background: var(--surface);
    border: 1px solid var(--bar-border);
    box-shadow: 0 14px 34px rgba(0, 0, 0, 0.16), 0 2px 6px rgba(0, 0, 0, 0.06);
  }
  body.dark .more-menu .ab-parent-list {
    background: rgba(34, 32, 30, 0.98);
    box-shadow: 0 16px 38px rgba(0, 0, 0, 0.5), 0 2px 8px rgba(0, 0, 0, 0.28);
  }
  .more-menu .ab-parent-opt-title {
    font-weight: 500;
  }
  .more-menu .ab-parent-opt.active .ab-parent-opt-title {
    font-weight: 600;
  }
  .top-center {
    display: flex;
    align-items: center;
    justify-content: center;
    flex-shrink: 0;
  }
  .mode-pill {
    display: inline-flex;
    align-items: center;
    gap: 5px;
    padding: 2px 8px;
    border-radius: 999px;
    font-size: 11px;
    font-weight: 600;
    background: var(--bar-surface);
    white-space: nowrap;
  }
  .mode-pill .dot {
    width: 7px;
    height: 7px;
    border-radius: 50%;
    background: #888;
  }
  .mode-pill.live .dot { background: #3ECF8E; box-shadow: 0 0 8px rgba(62, 207, 142, 0.8); }
  .mode-pill.offline .dot { background: #D9A05B; }

  .controls {
    display: flex;
    align-items: center;
    gap: 6px;
    flex-wrap: nowrap;
    flex-shrink: 0;
  }
  .seg {
    display: inline-flex;
    background: var(--bar-surface);
    border: 1px solid var(--bar-border);
    border-radius: 8px;
    padding: 2px;
    gap: 1px;
  }
  .seg button {
    border: none;
    background: transparent;
    color: var(--bar-muted);
    padding: 4px 9px;
    border-radius: 6px;
    font-size: 11.5px;
    cursor: pointer;
    font-family: inherit;
    white-space: nowrap;
  }
  .seg button:hover { color: var(--bar-fg); background: var(--bar-surface-hover); }
  .seg button.active {
    background: var(--accent);
    color: #FFF;
    font-weight: 600;
  }
  .btn {
    border: 1px solid var(--bar-stroke);
    background: var(--bar-surface);
    color: var(--bar-fg);
    padding: 5px 10px;
    border-radius: 8px;
    font-size: 11.5px;
    cursor: pointer;
    font-family: inherit;
    display: inline-flex;
    align-items: center;
    gap: 5px;
    white-space: nowrap;
  }
  .btn:hover { background: var(--bar-surface-hover); }
  .btn.active, .btn.primary {
    background: var(--accent);
    border-color: var(--accent);
    color: #FFF;
    font-weight: 600;
  }
  .badge {
    display: inline-flex;
    align-items: center;
    justify-content: center;
    min-width: 17px;
    height: 17px;
    padding: 0 5px;
    border-radius: 999px;
    font-size: 10px;
    font-weight: 700;
    background: var(--accent);
    color: #FFF;
  }
  .badge.zero { background: var(--bar-surface-active); color: var(--bar-muted); }

  .scrubber {
    display: none;
    align-items: center;
    gap: 10px;
    font-size: 11.5px;
    color: var(--bar-muted);
    border-top: 1px solid var(--bar-border);
    padding-top: 7px;
  }
  .scrubber.open { display: flex; }
  .scrubber input[type="range"] {
    flex: 1;
    min-width: 120px;
    accent-color: var(--accent);
    cursor: pointer;
  }

  /* ---------- Canvas Viewport ---------- */
  #canvas-viewport {
    position: fixed;
    inset: 0;
    overflow: clip;
    background-color: var(--canvas-bg);
    background-image: radial-gradient(var(--canvas-dot) 1.15px, transparent 1.15px);
    background-size: 24px 24px;
    background-position: 0 0;
    cursor: grab;
    touch-action: none;
  }
  #canvas-viewport.panning { cursor: grabbing; }
  #canvas-viewport.space-ready { cursor: grab; }
  #canvas-viewport.mode-comment .phone,
  #canvas-viewport.mode-comment .phone * { cursor: crosshair !important; }

  #canvas-world {
    position: absolute;
    left: 0;
    top: 0;
    transform-origin: 0 0;
  }
  /* ---------- Left Outline Navigator ---------- */
  .nav-panel {
    position: fixed;
    top: var(--topbar-bottom, 64px);
    left: 12px;
    bottom: 66px;
    width: 214px;
    max-width: calc(100vw - 24px);
    background: rgba(255, 255, 255, 0.97);
    color: var(--fg);
    border: 1px solid var(--border);
    border-radius: 13px;
    box-shadow: 0 12px 32px rgba(0, 0, 0, 0.14);
    z-index: 48;
    display: flex;
    flex-direction: column;
    overflow: hidden;
    transform: translateX(-240px);
    opacity: 0;
    pointer-events: none;
    transition: transform 0.2s cubic-bezier(.23,1,.32,1), opacity 0.16s ease;
  }
  body.dark .nav-panel { background: rgba(28, 28, 26, 0.97); }
  .nav-panel.open { transform: translateX(0); opacity: 1; pointer-events: auto; }
  .nav-panel.peek {
    transform: translateX(0);
    opacity: 1;
    pointer-events: auto;
    box-shadow: 0 18px 44px rgba(0, 0, 0, 0.22);
  }
  .nav-edge-zone {
    position: fixed;
    left: 0;
    top: var(--topbar-bottom, 64px);
    bottom: 0;
    width: 14px;
    z-index: 47;
    display: flex;
    align-items: center;
    justify-content: flex-start;
    padding-left: 4px;
    cursor: pointer;
    background: transparent;
    transition: opacity 0.16s ease;
  }
  .nav-edge-pill {
    width: 3px;
    height: 48px;
    border-radius: 999px;
    background: var(--fg);
    opacity: 0.26;
    pointer-events: none;
    transition: width 0.16s ease, height 0.16s ease, opacity 0.16s ease, background 0.16s ease;
  }
  .nav-edge-zone:hover .nav-edge-pill,
  .nav-edge-zone.peeking .nav-edge-pill {
    width: 4px;
    height: 64px;
    opacity: 0.85;
    background: var(--accent);
  }
  body.has-nav-panel .nav-edge-zone,
  body.is-zooming .nav-edge-zone,
  body.focus-mode .nav-edge-zone {
    opacity: 0;
    pointer-events: none;
  }
  .nav-head {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 6px;
    padding: 9px 11px;
    border-bottom: 1px solid var(--border);
    font-size: 11.5px;
    font-weight: 700;
  }
  .nav-head-actions { display: inline-flex; gap: 4px; }
  .nav-mini-btn {
    border: 1px solid var(--border);
    background: var(--surface-2);
    color: var(--muted);
    border-radius: 6px;
    font-size: 10.5px;
    padding: 2px 6px;
    cursor: pointer;
    font-family: inherit;
  }
  .nav-mini-btn:hover { color: var(--fg); }
  .nav-list {
    flex: 1;
    overflow-y: auto;
    padding: 6px;
    display: flex;
    flex-direction: column;
    gap: 2px;
  }
  .nav-item {
    display: flex;
    align-items: center;
    gap: 7px;
    width: 100%;
    border: 1px solid transparent;
    background: transparent;
    color: var(--fg);
    padding: 6px 8px;
    border-radius: 8px;
    font-size: 11.5px;
    font-family: inherit;
    text-align: left;
    cursor: pointer;
    transition: background 0.12s ease, border-color 0.12s ease;
  }
  .nav-item:hover { background: var(--surface-2); }
  .nav-item.active {
    background: rgba(212, 83, 42, 0.12);
    border-color: rgba(212, 83, 42, 0.36);
    font-weight: 600;
  }
  .nav-item.is-patch { padding-left: 20px; font-size: 11px; color: var(--muted); }
  .nav-item.is-patch.active { color: var(--fg); }
  .nav-item.is-hidden { opacity: 0.42; }
  .nav-dot {
    width: 7px;
    height: 7px;
    border-radius: 50%;
    background: rgba(128, 128, 128, 0.45);
    flex-shrink: 0;
  }
  .nav-dot.adopt { background: var(--ok); }
  .nav-dot.keep { background: var(--warn); }
  .nav-dot.reject { background: var(--err); }
  .nav-dot.patch { border-radius: 2px; background: #2B7A78; }
  .nav-name {
    flex: 1;
    min-width: 0;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }
  .nav-meta {
    display: inline-flex;
    align-items: center;
    gap: 4px;
    flex-shrink: 0;
    font-size: 10px;
  }
  .nav-pill {
    display: inline-flex;
    align-items: center;
    justify-content: center;
    min-width: 15px;
    height: 15px;
    padding: 0 4px;
    border-radius: 999px;
    font-size: 9.5px;
    font-weight: 700;
    color: #FFF;
  }
  .nav-pill.err { background: var(--err); }
  .nav-pill.pin { background: var(--pin-bg); }
  .nav-pill.queued { background: var(--pin-draft); }
  .nav-pill.patch { background: rgba(43, 122, 120, 0.16); color: #1F5E5B; font-weight: 600; }
  body.dark .nav-pill.patch { color: #7DE2C6; background: rgba(125, 226, 198, 0.16); }
  .nav-foot {
    padding: 7px 10px;
    border-top: 1px solid var(--border);
    font-size: 10.5px;
    color: var(--muted);
    display: flex;
    justify-content: space-between;
    align-items: center;
  }
  /* ---------- Bottom Center Tool Dock ---------- */
  .tool-dock {
    position: fixed;
    left: 50%;
    bottom: 14px;
    transform: translateX(-50%);
    z-index: 52;
    display: inline-flex;
    align-items: center;
    gap: 2px;
    background: var(--bar-bg);
    color: var(--bar-fg);
    border: 1px solid var(--bar-border);
    border-radius: 12px;
    padding: 4px;
    box-shadow: var(--bar-shadow);
    transition: left 0.2s ease, bottom 0.2s ease, transform 0.2s ease;
  }
  .tool-dock button {
    border: none;
    background: transparent;
    color: var(--bar-muted);
    padding: 6px 11px;
    border-radius: 8px;
    font-size: 11.5px;
    font-weight: 500;
    cursor: pointer;
    font-family: inherit;
    white-space: nowrap;
    display: inline-flex;
    align-items: center;
    gap: 5px;
  }
  .tool-dock button:hover { color: var(--bar-fg); background: var(--bar-surface-hover); }
  .tool-dock button.active {
    background: var(--accent);
    color: #FFF;
    font-weight: 600;
  }
  .tool-dock .kbd {
    font-size: 9.5px;
    opacity: 0.65;
    padding: 0 3px;
    border-radius: 3px;
    border: 1px solid var(--bar-stroke);
    line-height: 1.35;
  }
  /* ---------- Minimap ---------- */
  .minimap {
    position: fixed;
    right: 14px;
    bottom: 58px;
    width: 172px;
    height: 106px;
    z-index: 49;
    background: var(--minimap-bg);
    border: 1px solid var(--bar-border);
    border-radius: 11px;
    box-shadow: var(--bar-shadow);
    overflow: hidden;
    cursor: crosshair;
    transition: right 0.2s ease, opacity 0.16s ease, transform 0.16s ease;
    touch-action: none;
  }
  .minimap.collapsed { opacity: 0; pointer-events: none; transform: translateY(8px) scale(0.96); }
  .minimap > svg { display: block; width: 100%; height: 100%; }
  .minimap-fit-btn {
    position: absolute;
    top: 5px;
    right: 5px;
    z-index: 2;
    width: 22px;
    height: 22px;
    padding: 0;
    border-radius: 6px;
    border: 1px solid var(--bar-border);
    background: var(--bar-bg);
    color: var(--bar-muted);
    display: inline-flex;
    align-items: center;
    justify-content: center;
    cursor: pointer;
    opacity: 0.52;
    transition: opacity 0.14s ease, background-color 0.14s ease, color 0.14s ease, border-color 0.14s ease;
  }
  @media (hover: hover) and (pointer: fine) {
    .minimap-fit-btn { opacity: 0; }
    .minimap:hover .minimap-fit-btn,
    .minimap-fit-btn:focus-visible,
    .minimap-fit-btn.active { opacity: 0.92; }
  }
  .minimap-fit-btn:hover {
    background: var(--bar-surface-hover);
    color: var(--bar-fg);
    opacity: 1;
  }
  .minimap-fit-btn.active {
    background: var(--accent-soft);
    border-color: var(--accent);
    color: var(--accent);
  }
  .minimap-fit-btn svg { pointer-events: none; display: block; }
  .minimap-item { fill: var(--minimap-item-fill); stroke: var(--minimap-item-stroke); stroke-width: 0.8; }
  .minimap-item.is-patch { fill: rgba(43, 122, 120, 0.28); stroke: rgba(43, 122, 120, 0.68); }
  body.dark .minimap-item.is-patch { fill: rgba(108, 224, 169, 0.34); stroke: rgba(108, 224, 169, 0.55); }
  .minimap-item.adopt { fill: rgba(45, 138, 94, 0.55); }
  .minimap-item.reject { fill: rgba(197, 48, 48, 0.3); }
  .minimap-item.is-selected { fill: rgba(212, 83, 42, 0.28); stroke: var(--fg); stroke-width: 1.8; }
  .minimap-item.adopt.is-selected { fill: rgba(45, 138, 94, 0.68); }
  .minimap-item.reject.is-selected { fill: rgba(197, 48, 48, 0.42); }
  .minimap-item.is-patch.is-selected { fill: rgba(43, 122, 120, 0.45); }
  body.dark .minimap-item.is-patch.is-selected { fill: rgba(108, 224, 169, 0.48); }
  .minimap-view {
    fill: rgba(212, 83, 42, 0.14);
    stroke: var(--minimap-view-stroke);
    stroke-width: 1.5;
    rx: 7;
  }
  body.has-right-drawer .minimap,
  body.has-right-drawer .zoom-dock {
    right: 344px;
  }
  body.has-right-drawer .tool-dock {
    left: clamp(168px, calc((100vw - 556px) / 2), calc(100vw - 712px));
  }
  body.has-right-drawer.has-nav-panel .tool-dock {
    left: clamp(392px, calc((100vw - 556px + 238px) / 2), calc(100vw - 712px));
  }
  @media (max-width: 1120px) {
    body.has-right-drawer .tool-dock,
    body.has-right-drawer.has-nav-panel .tool-dock {
      left: 14px;
      bottom: 60px;
      transform: none;
    }
    body.has-right-drawer .minimap {
      bottom: 108px;
    }
  }

  /* ---------- Artboard ---------- */
  .artboard {
    position: absolute;
    left: 0;
    top: 0;
    width: var(--vp-width, 375px);
    display: flex;
    flex-direction: column;
    gap: 8px;
    user-select: text;
    contain: layout style;
    will-change: transform;
  }
  .artboard.selected .phone {
    outline: 2px solid var(--accent);
    outline-offset: 2px;
  }
  .artboard.decision-adopt .phone {
    outline: 3px solid var(--ok);
    outline-offset: 2px;
  }
  .artboard.decision-keep .phone {
    outline: 2.5px dashed var(--warn);
    outline-offset: 2px;
  }
  .artboard.decision-reject {
    opacity: 0.56;
  }
  .artboard.decision-reject .phone {
    outline: 2px solid var(--err);
    outline-offset: 2px;
    filter: grayscale(0.45);
  }
  .artboard.hidden-by-filter { display: none; }
  .artboard.dragging { z-index: 40; }

  /* ---------- Lineage Edges Layer ---------- */
  #lineage-svg {
    --lineage-main: var(--accent);
    --lineage-patch: #2B7A78;
    position: absolute;
    left: 0;
    top: 0;
    overflow: visible;
    pointer-events: none;
    z-index: 0;
  }
  body.dark #lineage-svg {
    --lineage-patch: #6FD6BC;
  }
  .lineage-edge-halo {
    fill: none;
    stroke: var(--canvas-bg);
    stroke-width: 5.5;
    stroke-linecap: round;
    stroke-linejoin: round;
    opacity: 0.94;
  }
  .lineage-edge {
    fill: none;
    stroke: var(--lineage-main);
    stroke-width: 1.85;
    stroke-linecap: round;
    stroke-linejoin: round;
    opacity: 0.86;
  }
  .lineage-edge.patch {
    stroke-dasharray: 5.5 4.5;
    stroke: var(--lineage-patch);
    opacity: 0.86;
  }
  .lineage-dot-halo {
    fill: var(--canvas-bg);
    stroke: none;
  }
  .lineage-dot {
    fill: var(--surface);
    stroke: var(--lineage-main);
    stroke-width: 1.8;
  }
  .lineage-dot.patch {
    stroke: var(--lineage-patch);
  }
  .artboard.is-patch {
    z-index: 5;
  }
  .artboard.is-patch .phone {
    border: 1.5px dashed rgba(43, 122, 120, 0.72);
    border-radius: 14px;
  }
  .patch-strip {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 6px;
    padding: 7px 12px;
    font-size: 11px;
    color: var(--article-muted);
    background: rgba(43, 122, 120, 0.08);
    border-bottom: 1px dashed rgba(43, 122, 120, 0.28);
  }
  .patch-strip strong { color: #2B7A78; font-weight: 700; }
  body.dark .patch-strip strong { color: #6CE0A9; }
  .patch-badge {
    display: inline-flex;
    align-items: center;
    padding: 1px 6px;
    border-radius: 999px;
    font-size: 10px;
    font-weight: 700;
    color: #1F5E5B;
    background: rgba(43, 122, 120, 0.14);
    border: 1px solid rgba(43, 122, 120, 0.35);
    white-space: nowrap;
  }
  body.dark .patch-badge { color: #7DE2C6; background: rgba(125, 226, 198, 0.14); }
  .ab-btn.apply {
    color: #1F5E5B;
    border-color: rgba(43, 122, 120, 0.42);
    background: rgba(43, 122, 120, 0.09);
    font-weight: 600;
  }
  body.dark .ab-btn.apply { color: #7DE2C6; }
  .ab-btn.apply.active {
    background: #2B7A78;
    border-color: #2B7A78;
    color: #FFF;
  }
  .ab-btn.merge {
    background: var(--ok);
    border-color: var(--ok);
    color: #FFF;
    font-weight: 600;
  }
  .ab-btn.disabled-patch {
    opacity: 0.46;
    cursor: not-allowed;
  }
  .ab-notice.preview {
    background: rgba(43, 122, 120, 0.12);
    color: #1B5451;
    border-color: rgba(43, 122, 120, 0.32);
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 6px;
    flex-wrap: wrap;
  }
  body.dark .ab-notice.preview { color: #7DE2C6; }
  .ab-notice.preview .pv-btns { display: inline-flex; gap: 4px; }
  .lineage-edge-label {
    fill: var(--muted);
    font-size: 10.5px;
    font-family: inherit;
    font-weight: 600;
  }

  /* ---------- Decision Chips & Focus Overlay ---------- */
  .decision-row {
    display: flex;
    align-items: center;
    gap: 4px;
    flex-wrap: wrap;
  }
  .dec-btn {
    border: 1px solid rgba(255, 255, 255, 0.18);
    background: rgba(255, 255, 255, 0.08);
    color: rgba(245, 241, 232, 0.8);
    padding: 3px 9px;
    border-radius: 7px;
    font-size: 11px;
    cursor: pointer;
    font-family: inherit;
    font-weight: 600;
    transition: background 0.14s ease, border-color 0.14s ease, color 0.14s ease;
  }
  .dec-btn:hover { color: #FFF; background: rgba(255, 255, 255, 0.15); }
  .dec-btn.active.adopt { background: rgba(45, 138, 94, 0.28); border-color: rgba(108, 224, 169, 0.55); color: #8BF0BF; }
  .dec-btn.active.keep { background: rgba(183, 121, 31, 0.30); border-color: rgba(245, 203, 118, 0.55); color: #F9D991; }
  .dec-btn.active.reject { background: rgba(192, 57, 43, 0.30); border-color: rgba(255, 155, 145, 0.55); color: #FFB3AB; }
  .ab-group-tag {
    font-size: 10px;
    color: var(--muted);
    background: var(--bar-surface);
    border-radius: 5px;
    padding: 2px 6px;
    max-width: 140px;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }

  .filter-bar {
    display: flex;
    align-items: center;
    gap: 6px;
    flex-wrap: wrap;
  }
  .filter-bar select {
    border: 1px solid rgba(255, 255, 255, 0.2);
    background: rgba(255, 255, 255, 0.1);
    color: #FFF;
    border-radius: 7px;
    padding: 4px 7px;
    font-size: 11.5px;
    font-family: inherit;
  }
  .filter-bar select option { color: #111; background: #FFF; }

  .focus-overlay {
    position: fixed;
    inset: 0;
    z-index: 90;
    background: rgba(14, 14, 13, 0.94);
    display: none;
    flex-direction: column;
    align-items: center;
  }
  .focus-overlay.open { display: flex; }
  .focus-head {
    width: 100%;
    padding: 10px 16px;
    display: flex;
    flex-direction: column;
    gap: 8px;
    color: #F5F1E8;
    border-bottom: 1px solid rgba(255, 255, 255, 0.12);
    background: rgba(18, 18, 17, 0.98);
    flex-shrink: 0;
  }
  .focus-head-row {
    width: 100%;
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 10px;
    flex-wrap: wrap;
  }
  .focus-head-sub {
    width: 100%;
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 8px;
    flex-wrap: wrap;
    padding-top: 6px;
    border-top: 1px solid rgba(255, 255, 255, 0.08);
  }
  .focus-head-left, .focus-head-right {
    display: flex;
    align-items: center;
    gap: 6px;
    flex-wrap: wrap;
  }
  .focus-head .btn {
    border-color: rgba(255, 255, 255, 0.18);
    background: rgba(255, 255, 255, 0.09);
    color: #F5F1E8;
    padding: 4px 9px;
  }
  .focus-head .btn:hover { background: rgba(255, 255, 255, 0.18); }
  .focus-head .btn.active, .focus-head .btn.primary {
    background: var(--accent);
    border-color: var(--accent);
    color: #FFF;
  }
  .focus-head .btn.is-on {
    background: rgba(45, 138, 94, 0.28);
    border-color: rgba(125, 226, 198, 0.52);
    color: #B7F4DD;
  }
  .focus-head .btn:disabled {
    opacity: 0.42;
    cursor: not-allowed;
  }
  .focus-seg {
    display: inline-flex;
    background: rgba(255, 255, 255, 0.07);
    border: 1px solid rgba(255, 255, 255, 0.14);
    border-radius: 8px;
    padding: 2px;
    gap: 2px;
    flex-wrap: wrap;
  }
  .focus-seg button {
    border: none;
    background: transparent;
    color: #CFC8BC;
    padding: 3px 8px;
    border-radius: 6px;
    font-size: 11px;
    cursor: pointer;
    font-family: inherit;
    white-space: nowrap;
  }
  .focus-seg button:hover {
    color: #FFF;
    background: rgba(255, 255, 255, 0.12);
  }
  .focus-seg button.active {
    background: var(--accent);
    color: #FFF;
    font-weight: 600;
  }
  .focus-metrics {
    font-size: 11px;
    color: #C7C0B4;
    font-variant-numeric: tabular-nums;
    display: inline-flex;
    align-items: center;
    gap: 6px;
  }
  .focus-metrics .est-tag {
    font-size: 10px;
    padding: 1px 6px;
    border-radius: 999px;
    background: rgba(255, 255, 255, 0.10);
    color: #DED8CE;
  }
  .focus-body {
    flex: 1;
    width: 100%;
    overflow: auto;
    padding: 18px 16px 36px;
    display: flex;
    justify-content: center;
    align-items: flex-start;
    color-scheme: dark;
    scrollbar-width: thin;
    scrollbar-color: rgba(255, 255, 255, 0.24) transparent;
  }
  .focus-body::-webkit-scrollbar { width: 10px; height: 10px; }
  .focus-body::-webkit-scrollbar-track { background: transparent; }
  .focus-body::-webkit-scrollbar-thumb {
    background-color: rgba(255, 255, 255, 0.22);
    border: 3px solid transparent;
    background-clip: content-box;
    border-radius: 999px;
  }
  .focus-body::-webkit-scrollbar-thumb:hover { background-color: rgba(255, 255, 255, 0.36); }
  .focus-body::-webkit-scrollbar-corner { background: transparent; }
  .focus-phone-wrap {
    width: var(--vp-width, 375px);
    max-width: 100%;
    position: relative;
    flex-shrink: 0;
  }
  .focus-phone-wrap.is-fit-scale {
    transform-origin: top center;
  }
  .focus-scale-shell {
    display: flex;
    justify-content: center;
    align-items: flex-start;
    width: 100%;
  }
  #focus-phone.has-wx-chrome {
    display: flex;
    flex-direction: column;
    border-radius: 38px;
    box-shadow: 0 0 0 1px rgba(255, 255, 255, 0.16), 0 0 0 8px #1B1B1D, 0 24px 64px rgba(0, 0, 0, 0.6);
  }
  #focus-phone.has-wx-chrome.is-classic-se {
    border-radius: 18px;
    box-shadow: 0 0 0 1px rgba(255, 255, 255, 0.16), 0 0 0 6px #1B1B1D, 0 24px 64px rgba(0, 0, 0, 0.55);
  }
  .wx-sim-top {
    display: none;
    flex-direction: column;
    background: var(--phone-bg);
    color: var(--article-fg);
    border-bottom: none;
    box-shadow: inset 0 -1px 0 var(--border);
    flex-shrink: 0;
    user-select: none;
    z-index: 6;
  }
  #focus-phone.has-wx-chrome .wx-sim-top { display: flex; }
  .wx-status-bar {
    position: relative;
    display: flex;
    align-items: center;
    justify-content: space-between;
    padding: 0 18px;
    font-size: 11px;
    font-weight: 600;
    font-variant-numeric: tabular-nums;
    letter-spacing: 0.01em;
    flex-shrink: 0;
  }
  .wx-cutout {
    position: absolute;
    left: 50%;
    transform: translateX(-50%);
    background: #0C0C0D;
    pointer-events: none;
  }
  .wx-cutout.notch {
    top: 0;
    width: 142px;
    height: 26px;
    border-radius: 0 0 16px 16px;
  }
  .wx-cutout.island {
    top: 10px;
    width: 112px;
    height: 30px;
    border-radius: 999px;
  }
  .wx-status-icons {
    display: inline-flex;
    align-items: center;
    gap: 5px;
    opacity: 0.9;
  }
  .wx-nav-bar {
    height: 44px;
    display: flex;
    align-items: center;
    justify-content: space-between;
    padding: 0 12px;
    gap: 8px;
    flex-shrink: 0;
  }
  .wx-nav-side {
    width: 44px;
    display: inline-flex;
    align-items: center;
    color: var(--article-fg);
    opacity: 0.85;
    flex-shrink: 0;
  }
  .wx-nav-side.right { justify-content: flex-end; }
  .wx-nav-title {
    flex: 1;
    min-width: 0;
    text-align: center;
    font-size: 14.5px;
    font-weight: 600;
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
    opacity: 0;
    transition: opacity 0.16s ease;
  }
  .wx-nav-title.show { opacity: 1; }
  .focus-scroll-host {
    position: relative;
    flex: 1;
    min-height: 0;
    display: flex;
    flex-direction: column;
  }
  .focus-scroll-area {
    position: relative;
    flex: 1;
    min-height: 0;
    overflow-y: auto;
    overflow-x: hidden;
    -webkit-overflow-scrolling: touch;
  }
  .focus-scroll-area.is-grab-ready {
    cursor: grab;
  }
  .focus-scroll-area.is-grab-ready a,
  .focus-scroll-area.is-grab-ready button,
  .focus-scroll-area.is-grab-ready summary {
    cursor: pointer;
  }
  .focus-scroll-area.is-grab-ready input,
  .focus-scroll-area.is-grab-ready textarea,
  .focus-scroll-area.is-grab-ready select {
    cursor: auto;
  }
  .focus-scroll-area.is-vdragging,
  .focus-scroll-area.is-vdragging * {
    cursor: grabbing !important;
    user-select: none !important;
    -webkit-user-select: none !important;
  }
  #focus-phone.has-wx-chrome .focus-scroll-area {
    scrollbar-width: none;
  }
  #focus-phone.has-wx-chrome .focus-scroll-area::-webkit-scrollbar { display: none; }
  .focus-vbar {
    display: none;
    position: absolute;
    top: 4px;
    right: 3px;
    bottom: 4px;
    width: 3px;
    pointer-events: none;
    z-index: 8;
    opacity: 0;
    transition: opacity 0.24s ease;
  }
  #focus-phone.has-wx-chrome .focus-vbar {
    display: block;
  }
  .focus-vbar.is-scrolling {
    opacity: 1;
    transition: opacity 0.08s ease;
  }
  .focus-vbar-thumb {
    position: absolute;
    top: 0;
    left: 0;
    width: 100%;
    height: 24px;
    border-radius: 999px;
    background: rgba(28, 25, 23, 0.32);
    transform: translateY(0);
    will-change: transform;
  }
  body.dark .focus-vbar-thumb {
    background: rgba(255, 255, 255, 0.36);
  }
  .wx-sim-bottom {
    display: none;
    flex-direction: column;
    background: var(--phone-bg);
    color: var(--article-fg);
    border-top: none;
    box-shadow: inset 0 1px 0 var(--border);
    flex-shrink: 0;
    user-select: none;
    z-index: 6;
  }
  #focus-phone.has-wx-chrome .wx-sim-bottom { display: flex; }
  .wx-act-bar {
    height: 50px;
    display: flex;
    align-items: center;
    justify-content: space-between;
    padding: 0 14px;
    gap: 10px;
    flex-shrink: 0;
  }
  .wx-act-comment {
    flex: 1;
    min-width: 0;
    height: 30px;
    border-radius: 999px;
    background: var(--bar-surface);
    color: var(--article-muted);
    font-size: 11.5px;
    display: flex;
    align-items: center;
    padding: 0 12px;
  }
  .wx-act-icons {
    display: inline-flex;
    align-items: center;
    gap: 14px;
    color: var(--article-fg);
    opacity: 0.78;
    font-size: 11px;
    flex-shrink: 0;
  }
  .wx-act-icon {
    display: inline-flex;
    align-items: center;
    gap: 3px;
  }
  .wx-home-bar {
    display: flex;
    align-items: center;
    justify-content: center;
    flex-shrink: 0;
  }
  .wx-home-pill {
    width: 124px;
    height: 4.5px;
    border-radius: 999px;
    background: currentColor;
    opacity: 0.28;
    margin-bottom: 8px;
  }

  /* Fold guide line & module viewport ratio badge */
  .wx-fold-layer {
    position: absolute;
    inset: 0;
    pointer-events: none;
    z-index: 18;
    overflow: hidden;
  }
  .wx-fold-line {
    position: absolute;
    left: 0;
    right: 0;
    height: 0;
    border-top: 1.5px dashed rgba(212, 83, 42, 0.85);
    pointer-events: none;
  }
  .wx-fold-tag {
    position: absolute;
    right: 6px;
    top: -19px;
    font-size: 10px;
    font-weight: 600;
    font-variant-numeric: tabular-nums;
    color: #FFF;
    background: #D4532A;
    padding: 1px 6px;
    border-radius: 4px;
    white-space: nowrap;
    box-shadow: 0 2px 6px rgba(0, 0, 0, 0.2);
  }
  .wx-ratio-badge {
    position: fixed;
    z-index: 130;
    pointer-events: none;
    padding: 3px 8px;
    border-radius: 6px;
    background: rgba(20, 20, 19, 0.92);
    color: #F5F1E8;
    font-size: 11px;
    font-weight: 600;
    font-variant-numeric: tabular-nums;
    box-shadow: 0 6px 18px rgba(0, 0, 0, 0.28);
    border: 1px solid rgba(255, 255, 255, 0.14);
    white-space: nowrap;
    display: none;
  }
  .wx-ratio-badge.show { display: block; }
  .wx-ratio-badge.is-over {
    background: #B45309;
    border-color: rgba(253, 224, 71, 0.55);
    color: #FFF;
  }
  .wx-ratio-hl {
    position: fixed;
    z-index: 129;
    pointer-events: none;
    border: 1.5px dashed rgba(212, 83, 42, 0.78);
    border-radius: 4px;
    background: rgba(212, 83, 42, 0.04);
    display: none;
  }
  .wx-ratio-hl.show { display: block; }
  .wx-ratio-hl.is-over {
    border-color: rgba(217, 119, 6, 0.92);
    background: rgba(217, 119, 6, 0.06);
  }

  /* Real-device LAN QR modal */
  .mobile-modal-backdrop {
    position: fixed;
    inset: 0;
    z-index: 140;
    background: rgba(12, 12, 11, 0.72);
    display: none;
    align-items: center;
    justify-content: center;
    padding: 18px;
  }
  .mobile-modal-backdrop.open { display: flex; }
  .mobile-modal {
    width: 100%;
    max-width: 630px;
    background: var(--surface);
    color: var(--fg);
    border: 1px solid var(--border);
    border-radius: 16px;
    box-shadow: 0 24px 72px rgba(0, 0, 0, 0.42);
    overflow: hidden;
  }
  .mobile-modal-head {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 10px;
    padding: 14px 18px;
    border-bottom: 1px solid var(--border);
  }
  .mobile-modal-head h3 {
    margin: 0;
    font-size: 14.5px;
    font-weight: 700;
  }
  .mobile-modal-body {
    padding: 16px 18px;
    display: flex;
    gap: 18px;
    align-items: flex-start;
    flex-wrap: wrap;
  }
  .mobile-qr-box {
    width: 204px;
    min-height: 204px;
    background: #FFFFFF;
    border: 1px solid rgba(0, 0, 0, 0.12);
    border-radius: 12px;
    padding: 10px;
    display: flex;
    align-items: center;
    justify-content: center;
    flex-shrink: 0;
  }
  .mobile-qr-box svg {
    width: 100%;
    height: auto;
    display: block;
  }
  .mobile-info-col {
    flex: 1;
    min-width: 240px;
    display: flex;
    flex-direction: column;
    gap: 10px;
  }
  .mobile-field-label {
    font-size: 11px;
    font-weight: 600;
    color: var(--muted);
    margin-bottom: 3px;
  }
  .mobile-ip-select {
    width: 100%;
    padding: 6px 8px;
    border-radius: 8px;
    border: 1px solid var(--border);
    background: var(--surface-2);
    color: var(--fg);
    font-size: 12px;
    font-family: inherit;
  }
  .mobile-url-row {
    display: flex;
    gap: 6px;
    align-items: center;
  }
  .mobile-url-input {
    flex: 1;
    min-width: 0;
    padding: 6px 8px;
    border-radius: 8px;
    border: 1px solid var(--border);
    background: var(--surface-2);
    color: var(--fg);
    font-size: 11.5px;
    font-family: ui-monospace, SFMono-Regular, Menlo, monospace;
  }
  .mobile-device-box {
    padding: 9px 11px;
    border-radius: 10px;
    border: 1px solid var(--border);
    background: var(--surface-2);
    font-size: 11.5px;
    line-height: 1.55;
    font-variant-numeric: tabular-nums;
  }
  .mobile-device-box .status-dot {
    display: inline-block;
    width: 7px;
    height: 7px;
    border-radius: 50%;
    background: #9E988E;
    margin-right: 6px;
    vertical-align: middle;
  }
  .mobile-device-box.connected .status-dot { background: var(--ok); }
  .mobile-note {
    padding: 8px 11px;
    border-radius: 9px;
    background: rgba(183, 121, 31, 0.11);
    border: 1px solid rgba(183, 121, 31, 0.28);
    color: var(--fg);
    font-size: 11px;
    line-height: 1.5;
  }
  .mobile-modal-foot {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 8px;
    padding: 12px 18px;
    border-top: 1px solid var(--border);
    background: var(--surface-2);
  }

  .artboard-head {
    position: relative;
    background: var(--surface);
    color: var(--fg);
    border: 1px solid var(--border);
    border-radius: 10px;
    padding: 6px 10px;
    display: flex;
    flex-direction: column;
    gap: 5px;
    box-shadow: 0 4px 14px rgba(0, 0, 0, 0.07);
    cursor: grab;
    user-select: none;
    z-index: 12;
  }
  .artboard-head:active { cursor: grabbing; }
  .artboard:hover, .artboard.selected, .artboard:focus-within { z-index: 25; }
  .artboard.ab-menu-open { z-index: 60; }
  .artboard.dragging { z-index: 40; }
  .ab-top {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 6px;
    flex-wrap: nowrap;
  }
  .ab-title {
    font-size: 12px;
    font-weight: 700;
    display: flex;
    align-items: center;
    gap: 5px;
    min-width: 0;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }
  .ab-title-text {
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
    min-width: 0;
  }
  .ab-hover-bar {
    position: absolute;
    left: -1px;
    right: -1px;
    bottom: 100%;
    padding-bottom: 7px;
    z-index: 30;
    opacity: 0;
    pointer-events: none;
    transform: translateY(4px);
    transition: opacity 0.14s ease, transform 0.14s ease;
  }
  .artboard:hover .ab-hover-bar,
  .artboard.selected .ab-hover-bar,
  .artboard:focus-within .ab-hover-bar,
  .artboard.ab-menu-open .ab-hover-bar {
    opacity: 1;
    pointer-events: auto;
    transform: translateY(0);
  }
  .artboard.dragging .ab-hover-bar {
    opacity: 0;
    pointer-events: none;
  }
  .ab-hover-bar button:focus-visible,
  .ab-menu button:focus-visible {
    outline: none;
    box-shadow: 0 0 0 2px var(--accent-soft);
  }
  .ab-hover-inner {
    position: relative;
    background: var(--bar-bg);
    border: 1px solid var(--bar-border);
    border-radius: 12px;
    padding: 5px;
    box-shadow: 0 10px 28px rgba(20, 20, 19, 0.12), 0 1px 2px rgba(20, 20, 19, 0.05);
    display: flex;
    flex-direction: column;
    gap: 5px;
  }
  body.dark .ab-hover-inner {
    box-shadow: 0 12px 32px rgba(0, 0, 0, 0.38), 0 1px 2px rgba(0, 0, 0, 0.2);
  }
  .ab-bar-row {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 6px;
    flex-wrap: nowrap;
    min-width: 0;
  }
  .ab-seg {
    display: inline-flex;
    align-items: center;
    gap: 2px;
    background: var(--bar-surface);
    padding: 2px;
    border-radius: 8px;
    height: 30px;
    flex-shrink: 0;
  }
  .ab-seg-btn {
    display: inline-flex;
    align-items: center;
    justify-content: center;
    gap: 4px;
    height: 26px;
    padding: 0 8px;
    border: none;
    border-radius: 6px;
    background: transparent;
    color: var(--bar-muted);
    font-size: 11.5px;
    font-weight: 500;
    font-family: inherit;
    white-space: nowrap;
    cursor: pointer;
    transition: background 0.13s ease, color 0.13s ease, box-shadow 0.13s ease;
  }
  .ab-seg-btn:hover {
    color: var(--bar-fg);
    background: var(--bar-surface-hover);
  }
  .ab-seg-dot {
    width: 5px;
    height: 5px;
    border-radius: 50%;
    background: currentColor;
    opacity: 0.9;
    flex-shrink: 0;
  }
  .ab-seg-btn.active.adopt {
    background: rgba(45, 138, 94, 0.15);
    color: #1B6842;
    font-weight: 600;
    box-shadow: inset 0 0 0 1px rgba(45, 138, 94, 0.22);
  }
  body.dark .ab-seg-btn.active.adopt {
    background: rgba(74, 210, 145, 0.18);
    color: #76E6B0;
    box-shadow: inset 0 0 0 1px rgba(118, 230, 176, 0.28);
  }
  .ab-seg-btn.active.keep {
    background: rgba(196, 131, 24, 0.15);
    color: #8A5607;
    font-weight: 600;
    box-shadow: inset 0 0 0 1px rgba(196, 131, 24, 0.24);
  }
  body.dark .ab-seg-btn.active.keep {
    background: rgba(240, 180, 64, 0.18);
    color: #F5CB76;
    box-shadow: inset 0 0 0 1px rgba(245, 203, 118, 0.28);
  }
  .ab-seg-btn.active.reject {
    background: rgba(192, 57, 43, 0.13);
    color: #9E2B20;
    font-weight: 600;
    box-shadow: inset 0 0 0 1px rgba(192, 57, 43, 0.22);
  }
  body.dark .ab-seg-btn.active.reject {
    background: rgba(235, 100, 86, 0.18);
    color: #FF9B91;
    box-shadow: inset 0 0 0 1px rgba(255, 155, 145, 0.28);
  }
  .ab-bar-right {
    display: inline-flex;
    align-items: center;
    gap: 4px;
    flex-shrink: 0;
  }
  .ab-act-btn {
    display: inline-flex;
    align-items: center;
    justify-content: center;
    gap: 5px;
    height: 30px;
    padding: 0 10px;
    border-radius: 8px;
    border: 1px solid transparent;
    background: var(--bar-surface);
    color: var(--bar-fg);
    font-size: 11.5px;
    font-weight: 600;
    font-family: inherit;
    white-space: nowrap;
    cursor: pointer;
    transition: background 0.13s ease, border-color 0.13s ease, color 0.13s ease, filter 0.13s ease;
  }
  .ab-act-btn:hover { background: var(--bar-surface-hover); }
  .ab-act-btn svg { width: 13.5px; height: 13.5px; flex-shrink: 0; }
  .ab-act-btn.primary {
    background: var(--accent);
    color: #FFF;
  }
  .ab-act-btn.primary:hover { filter: brightness(0.94); background: var(--accent); }
  .ab-act-btn.primary.blocked { background: var(--err); }
  .ab-act-btn.soft-teal {
    background: rgba(43, 122, 120, 0.12);
    color: #1B5451;
    border-color: rgba(43, 122, 120, 0.22);
  }
  .ab-act-btn.soft-teal:hover { background: rgba(43, 122, 120, 0.2); }
  .ab-act-btn.soft-teal.active {
    background: #2B7A78;
    color: #FFF;
    border-color: #2B7A78;
  }
  body.dark .ab-act-btn.soft-teal { color: #7DE2C6; border-color: rgba(125, 226, 198, 0.28); }
  .ab-act-btn.merge {
    background: var(--ok);
    color: #FFF;
  }
  .ab-act-btn.merge:hover { filter: brightness(0.94); background: var(--ok); }
  .ab-icon-btn {
    display: inline-flex;
    align-items: center;
    justify-content: center;
    width: 30px;
    height: 30px;
    padding: 0;
    border: 1px solid transparent;
    border-radius: 8px;
    background: transparent;
    color: var(--bar-muted);
    cursor: pointer;
    flex-shrink: 0;
    transition: background 0.13s ease, color 0.13s ease, border-color 0.13s ease;
  }
  .ab-icon-btn:hover {
    background: var(--bar-surface-hover);
    color: var(--bar-fg);
  }
  .ab-icon-btn.branch:hover {
    background: var(--accent-soft);
    color: var(--accent);
  }
  .ab-icon-btn.active {
    background: var(--bar-surface-active);
    color: var(--bar-fg);
    border-color: var(--bar-stroke);
  }
  .ab-icon-btn svg { width: 15px; height: 15px; }
  .ab-dirty-row {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 8px;
    padding: 4px 6px 2px;
    border-top: 1px solid var(--bar-border);
    font-size: 11px;
    color: var(--accent);
  }
  .ab-dirty-label {
    display: inline-flex;
    align-items: center;
    gap: 5px;
    font-weight: 600;
    white-space: nowrap;
  }
  .ab-dirty-btns {
    display: inline-flex;
    align-items: center;
    gap: 4px;
    flex-shrink: 0;
  }
  .ab-dirty-btns .ab-btn {
    padding: 3px 8px;
    border-radius: 6px;
    font-size: 11px;
  }
  .ab-more-wrap {
    position: relative;
    display: inline-flex;
    flex-shrink: 0;
  }
  .ab-menu {
    position: absolute;
    top: calc(100% + 7px);
    right: -5px;
    width: 248px;
    background: var(--surface);
    color: var(--fg);
    border: 1px solid var(--bar-border);
    border-radius: 12px;
    padding: 6px;
    box-shadow: 0 18px 44px rgba(0, 0, 0, 0.18), 0 2px 6px rgba(0, 0, 0, 0.06);
    display: none;
    flex-direction: column;
    gap: 2px;
    z-index: 80;
    text-align: left;
  }
  body.dark .ab-menu {
    background: rgba(28, 27, 25, 0.98);
    box-shadow: 0 20px 48px rgba(0, 0, 0, 0.48), 0 2px 8px rgba(0, 0, 0, 0.28);
  }
  .ab-menu.open { display: flex; }
  .ab-menu-section {
    padding: 4px 8px 3px;
    font-size: 10.5px;
    font-weight: 600;
    color: var(--muted);
    letter-spacing: 0.02em;
  }
  .ab-menu-sep {
    height: 1px;
    background: var(--bar-border);
    margin: 4px 2px;
  }
  .ab-parent-trigger {
    width: 100%;
    display: flex;
    align-items: center;
    gap: 8px;
    padding: 7px 8px;
    border-radius: 8px;
    border: 1px solid var(--bar-border);
    background: var(--bar-surface);
    color: var(--fg);
    font-family: inherit;
    font-size: 12px;
    text-align: left;
    cursor: pointer;
    transition: background 0.13s ease, border-color 0.13s ease;
  }
  .ab-parent-trigger:hover {
    background: var(--bar-surface-hover);
  }
  .ab-parent-trigger.expanded {
    border-color: var(--accent);
    background: var(--surface);
    box-shadow: 0 0 0 2px var(--accent-soft);
  }
  .ab-parent-trigger-body {
    flex: 1;
    min-width: 0;
    display: flex;
    flex-direction: column;
    gap: 1px;
  }
  .ab-parent-trigger-title {
    font-size: 12px;
    font-weight: 600;
    color: var(--fg);
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }
  .ab-parent-trigger-sub {
    font-size: 10.5px;
    color: var(--muted);
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }
  .ab-parent-chev {
    width: 14px;
    height: 14px;
    color: var(--muted);
    flex-shrink: 0;
    transition: transform 0.16s ease;
  }
  .ab-parent-trigger.expanded .ab-parent-chev {
    transform: rotate(180deg);
    color: var(--accent);
  }
  .ab-parent-list {
    display: none;
    flex-direction: column;
    gap: 2px;
    max-height: 260px;
    overflow-y: auto;
    overscroll-behavior: contain;
    margin-top: 4px;
    padding: 3px;
    border-radius: 9px;
    background: var(--bar-surface);
    border: 1px solid var(--bar-border);
  }
  .ab-parent-list.open { display: flex; }
  .ab-parent-opt {
    width: 100%;
    flex-shrink: 0;
    display: flex;
    align-items: center;
    gap: 8px;
    padding: 6px 8px;
    border: none;
    border-radius: 7px;
    background: transparent;
    color: var(--fg);
    font-family: inherit;
    text-align: left;
    cursor: pointer;
    transition: background 0.12s ease;
  }
  .ab-parent-opt:hover { background: var(--bar-surface-hover); }
  .ab-parent-opt.active { background: var(--accent-soft); }
  .ab-parent-opt-text {
    flex: 1;
    min-width: 0;
    display: flex;
    flex-direction: column;
    gap: 1px;
  }
  .ab-parent-opt-title {
    font-size: 12px;
    font-weight: 600;
    color: var(--fg);
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }
  .ab-parent-opt.active .ab-parent-opt-title { color: var(--accent); }
  .ab-parent-opt-sub {
    font-size: 10.5px;
    color: var(--muted);
    font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }
  .ab-parent-check {
    width: 14px;
    height: 14px;
    color: var(--accent);
    flex-shrink: 0;
  }
  .ab-menu-item {
    width: 100%;
    display: flex;
    align-items: center;
    gap: 8px;
    min-height: 32px;
    padding: 5px 8px;
    border: none;
    border-radius: 8px;
    background: transparent;
    color: var(--fg);
    font-size: 12px;
    font-weight: 500;
    font-family: inherit;
    text-align: left;
    cursor: pointer;
    transition: background 0.12s ease, color 0.12s ease;
  }
  .ab-menu-item:hover { background: var(--bar-surface-hover); }
  .ab-menu-item svg { width: 14.5px; height: 14.5px; color: var(--muted); flex-shrink: 0; }
  .ab-menu-item.muted { color: var(--muted); }
  .ab-menu-item.muted:hover { background: var(--bar-surface); }
  .ab-menu-item.danger { color: var(--err); }
  .ab-menu-item.danger svg { color: var(--err); }
  .ab-menu-item.danger:hover { background: rgba(192, 57, 43, 0.09); }
  body.dark .ab-menu-item.danger:hover { background: rgba(235, 100, 86, 0.14); }
  .ab-menu-meta {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 8px;
    padding: 5px 8px;
    font-size: 11px;
    color: var(--muted);
  }
  .ab-menu-meta-val {
    color: var(--fg);
    font-weight: 500;
    max-width: 140px;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }
  .drag-grip {
    color: var(--muted);
    font-size: 12px;
    letter-spacing: -1px;
  }
  .ab-size {
    color: var(--muted);
    font-weight: 500;
    font-size: 11px;
  }
  .lamp {
    display: inline-flex;
    align-items: center;
    gap: 4px;
    padding: 2px 7px;
    border-radius: 999px;
    font-size: 10px;
    font-weight: 600;
    color: #FFF;
    white-space: nowrap;
    flex-shrink: 0;
  }
  .lamp.ok { background: var(--ok); }
  .lamp.warn { background: var(--warn); }
  .lamp.err { background: var(--err); }
  .ab-actions {
    display: flex;
    align-items: center;
    gap: 5px;
    flex-wrap: wrap;
  }
  .ab-btn {
    border: 1px solid var(--border);
    background: var(--surface-2);
    color: var(--fg);
    padding: 4px 8px;
    border-radius: 7px;
    font-size: 11px;
    cursor: pointer;
    font-family: inherit;
    font-weight: 500;
  }
  .ab-btn:hover { filter: brightness(0.95); }
  .ab-btn.copy {
    background: var(--accent);
    color: #FFF;
    border-color: var(--accent);
    font-weight: 600;
  }
  .ab-btn.copy.blocked { background: var(--err); border-color: var(--err); }
  .ab-btn.save {
    background: var(--ok);
    color: #FFF;
    border-color: var(--ok);
    font-weight: 600;
  }
  .ab-btn.danger {
    color: var(--err);
    border-color: rgba(192, 57, 43, 0.35);
    background: rgba(192, 57, 43, 0.06);
  }
  .ab-btn.danger:hover {
    background: var(--err);
    border-color: var(--err);
    color: #FFF;
    filter: none;
  }
  .ab-btn.branch {
    color: var(--accent);
    border-color: rgba(201, 100, 66, 0.42);
    background: rgba(201, 100, 66, 0.08);
    font-weight: 600;
  }
  .ab-btn.branch:hover {
    background: var(--accent);
    border-color: var(--accent);
    color: #FFF;
    filter: none;
  }
  .ab-notice {
    font-size: 10.5px;
    line-height: 1.45;
    padding: 5px 8px;
    border-radius: 7px;
    background: rgba(183, 121, 31, 0.14);
    color: #8A5A10;
    border: 1px solid rgba(183, 121, 31, 0.25);
  }
  body.dark .ab-notice { color: #F0C476; }
  .ab-notice.sync {
    background: rgba(45, 138, 94, 0.14);
    color: #1F6845;
    border-color: rgba(45, 138, 94, 0.28);
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 6px;
  }
  body.dark .ab-notice.sync { color: #6CE0A9; }
  details.issues {
    font-size: 10.5px;
    line-height: 1.5;
    background: var(--surface-2);
    border-radius: 7px;
    padding: 5px 8px;
    border: 1px solid var(--border);
  }
  details.issues summary { cursor: pointer; font-weight: 600; }
  details.issues ul { margin: 5px 0 0; padding-left: 15px; }

  .phone {
    position: relative;
    width: 100%;
    background: var(--phone-bg);
    color: var(--article-fg);
    border-radius: 18px;
    border: none;
    box-shadow: 0 0 0 1px var(--border), var(--shadow);
    overflow: hidden;
    contain: layout style paint;
    transition: background 0.2s ease, color 0.2s ease;
  }
  .wechat-head {
    padding: 16px 16px 10px;
    border-bottom: 1px solid var(--border);
  }
  .wechat-title {
    margin: 0 0 5px;
    font-size: 18px;
    line-height: 1.38;
    font-weight: 700;
  }
  .wechat-sub {
    font-size: 11.5px;
    color: var(--article-muted);
  }
  .article-body {
    padding: 14px var(--article-pad-x, 16px);
    position: relative;
  }
  .article-body section::-webkit-scrollbar { display: none; }
  .prose {
    margin: 0 0 12px;
    font-size: 14.5px;
    line-height: 1.7;
    color: var(--article-fg);
  }
  .prose.muted {
    color: var(--article-muted);
    font-size: 12.5px;
  }

  /* Inline edit & image drop highlights */
  #canvas-viewport.mode-edit .stage-host [data-editable-hover="1"],
  #canvas-viewport.mode-edit .stage-host img:hover,
  #canvas-viewport.mode-edit .stage-host image:hover {
    outline: 1.5px dashed var(--accent) !important;
    outline-offset: 2px;
    cursor: text;
  }
  #canvas-viewport.mode-edit .stage-host img:hover,
  #canvas-viewport.mode-edit .stage-host image:hover {
    cursor: copy;
  }
  .drop-target-active {
    outline: 3px solid var(--accent) !important;
    outline-offset: 2px;
  }

  /* Top-level section sort overlay */
  .sort-block {
    position: relative;
    outline: 1.5px dashed rgba(212, 83, 42, 0.55);
    outline-offset: 2px;
    margin-bottom: 10px;
    border-radius: 6px;
  }
  .sort-block.drag-over {
    outline: 2.5px solid var(--accent);
    background: var(--accent-soft);
  }
  .sort-bar {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 6px;
    padding: 4px 8px;
    background: rgba(20, 20, 19, 0.88);
    color: #FFF;
    font-size: 10.5px;
    border-radius: 5px 5px 0 0;
    cursor: grab;
    user-select: none;
  }
  .sort-bar-btns { display: flex; gap: 4px; }
  .sort-bar button {
    border: 1px solid rgba(255, 255, 255, 0.25);
    background: rgba(255, 255, 255, 0.12);
    color: #FFF;
    font-size: 10px;
    padding: 1px 6px;
    border-radius: 4px;
    cursor: pointer;
    font-family: inherit;
  }
  .sort-bar button:disabled { opacity: 0.35; cursor: default; }

  /* ---------- Annotation Pins ---------- */
  .phone-wrap {
    position: relative;
    width: 100%;
  }
  .pin-layer {
    position: absolute;
    inset: 0;
    pointer-events: none;
    z-index: 25;
  }
  .pin-rail {
    position: absolute;
    top: 0;
    bottom: 0;
    left: calc(100% + 8px);
    width: 24px;
    pointer-events: none;
    z-index: 26;
    display: none;
  }
  body.pins-rail .pin-rail { display: block; }
  body.pins-hidden .pin-layer > :not(.draft-pin):not(.draft),
  body.pins-hidden .pin-rail { display: none !important; }
  body.pins-rail .pin-layer > .pin,
  body.pins-rail .pin-layer > .pin-cluster { display: none; }

  .pin, .pin-rail-dot, .pin-cluster {
    position: absolute;
    border-radius: 999px;
    background: var(--pin-bg);
    color: #FFF;
    font-weight: 700;
    display: flex;
    align-items: center;
    justify-content: center;
    border: 1.5px solid rgba(255, 255, 255, 0.94);
    box-shadow: 0 1px 5px rgba(0, 0, 0, 0.24);
    pointer-events: auto;
    cursor: pointer;
    padding: 0;
    line-height: 1;
    transition: width 0.14s ease, height 0.14s ease, margin 0.14s ease, opacity 0.16s ease, transform 0.14s ease, box-shadow 0.14s ease;
  }
  .pin {
    width: 11px;
    height: 11px;
    margin-left: -5.5px;
    margin-top: -5.5px;
    font-size: 0;
    opacity: 0.86;
  }
  .pin span { display: block; line-height: 1; }
  body.pins-show-num .pin,
  .pin:hover,
  .pin.active,
  .pin.is-hover,
  .pin.pulse {
    width: 20px;
    height: 20px;
    margin-left: -10px;
    margin-top: -10px;
    font-size: 10px;
    opacity: 1;
    box-shadow: 0 2px 8px rgba(0, 0, 0, 0.28);
    z-index: 32;
  }
  .pin-cluster {
    width: 21px;
    height: 21px;
    margin-left: -10.5px;
    margin-top: -10.5px;
    font-size: 10px;
    box-shadow: 0 0 0 3px rgba(212, 83, 42, 0.2), 0 2px 8px rgba(0, 0, 0, 0.26);
    z-index: 28;
  }
  .pin-cluster.queued { box-shadow: 0 0 0 3px rgba(217, 138, 28, 0.24), 0 2px 8px rgba(0, 0, 0, 0.24); }
  .pin-cluster.resolved { box-shadow: 0 0 0 3px rgba(45, 138, 94, 0.22), 0 2px 8px rgba(0, 0, 0, 0.2); }
  .pin-cluster:hover, .pin-cluster.is-hover, .pin-cluster.pulse { transform: scale(1.14); z-index: 34; }
  .pin-rail-dot {
    left: 2px;
    width: 20px;
    height: 20px;
    margin-top: -10px;
    font-size: 10px;
    opacity: 0.92;
  }
  .pin-rail-dot:hover, .pin-rail-dot.is-hover, .pin-rail-dot.pulse {
    transform: scale(1.14);
    opacity: 1;
    z-index: 34;
    box-shadow: 0 2px 8px rgba(0, 0, 0, 0.3);
  }
  .pin-rail-anchor {
    position: absolute;
    width: 8px;
    height: 8px;
    margin: -4px 0 0 -4px;
    border-radius: 999px;
    background: var(--pin-bg);
    border: 1.5px solid #FFF;
    box-shadow: 0 0 0 2px rgba(212, 83, 42, 0.28);
    pointer-events: none;
    opacity: 0;
    transition: opacity 0.14s ease;
    z-index: 24;
  }
  .pin-rail-anchor.queued { background: var(--pin-draft); box-shadow: 0 0 0 2px rgba(217, 138, 28, 0.32); }
  .pin-rail-anchor.resolved { background: var(--pin-done); box-shadow: 0 0 0 2px rgba(45, 138, 94, 0.28); }
  .pin-rail-anchor.is-hover, .pin-rail-anchor.pulse { opacity: 1; }
  .pin-rail-line {
    position: absolute;
    height: 0;
    border-top: 1px dashed var(--pin-bg);
    opacity: 0;
    pointer-events: none;
    transition: opacity 0.14s ease;
    z-index: 23;
  }
  .pin-rail-line.queued { border-top-color: var(--pin-draft); }
  .pin-rail-line.resolved { border-top-color: var(--pin-done); }
  .pin-rail-line.is-hover, .pin-rail-line.pulse { opacity: 0.72; }
  .pin.queued, .pin-cluster.queued, .pin-rail-dot.queued { background: var(--pin-draft); }
  .pin.resolved, .pin-cluster.resolved, .pin-rail-dot.resolved { background: var(--pin-done); }
  .pin.resolved { opacity: 0.68; }
  @keyframes pinPulse {
    0%, 100% { box-shadow: 0 0 0 0 rgba(212, 83, 42, 0.7); }
    50% { box-shadow: 0 0 0 10px rgba(212, 83, 42, 0); }
  }
  .pin.pulse, .pin-cluster.pulse, .pin-rail-dot.pulse { animation: pinPulse 0.75s ease 3; }
  .draft-pin {
    position: absolute;
    width: 14px;
    height: 14px;
    margin: -7px 0 0 -7px;
    border-radius: 999px;
    background: var(--pin-bg);
    border: 2px solid #FFF;
    box-shadow: 0 2px 10px rgba(212, 83, 42, 0.55);
    pointer-events: none;
    z-index: 26;
    animation: pinPulse 1.1s ease infinite;
  }
  .pin-region {
    position: absolute;
    border: 1.5px dashed var(--pin-bg);
    background: rgba(212, 83, 42, 0.09);
    border-radius: 4px;
    pointer-events: none;
    box-sizing: border-box;
    z-index: 10;
    opacity: 0;
    transition: opacity 0.14s ease;
  }
  .pin-region.is-hover,
  .pin-region.pulse,
  .pin-region.temp-reveal {
    opacity: 1;
  }
  .pin-region.draft {
    opacity: 1;
    background: rgba(212, 83, 42, 0.14);
    border-style: solid;
    z-index: 24;
  }
  .pin-region.queued {
    border-color: var(--pin-draft);
    background: rgba(217, 138, 28, 0.10);
  }
  .pin-region.resolved {
    border-color: var(--pin-done);
    background: rgba(45, 138, 94, 0.08);
  }
  @keyframes regionPulse {
    0%, 100% { box-shadow: 0 0 0 0 rgba(212, 83, 42, 0.45); }
    50% { box-shadow: 0 0 0 5px rgba(212, 83, 42, 0); }
  }
  .pin-region.pulse { animation: regionPulse 0.7s ease 3; }
  .pin-cluster-menu {
    position: fixed;
    display: none;
    min-width: 196px;
    max-width: 260px;
    max-height: 240px;
    overflow-y: auto;
    background: var(--surface);
    color: var(--fg);
    border: 1px solid var(--border);
    border-radius: 10px;
    box-shadow: 0 12px 30px rgba(0, 0, 0, 0.22);
    padding: 5px;
    z-index: 92;
  }
  .pin-cluster-menu.open { display: flex; flex-direction: column; gap: 3px; }
  .pcm-item {
    display: flex;
    align-items: center;
    gap: 6px;
    width: 100%;
    text-align: left;
    border: 0;
    background: transparent;
    color: inherit;
    padding: 6px 7px;
    border-radius: 7px;
    font-size: 11.5px;
    cursor: pointer;
  }
  .pcm-item:hover { background: var(--surface-2); }
  .pcm-dot {
    min-width: 18px;
    height: 18px;
    border-radius: 999px;
    background: var(--pin-bg);
    color: #FFF;
    font-size: 10px;
    font-weight: 700;
    display: inline-flex;
    align-items: center;
    justify-content: center;
    flex-shrink: 0;
  }
  .pcm-dot.queued { background: var(--pin-draft); }
  .pcm-dot.resolved { background: var(--pin-done); }
  .pcm-text {
    min-width: 0;
    flex: 1;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }
  .pcm-state { font-size: 10px; color: var(--muted); flex-shrink: 0; }
  .btn.pins-off { color: var(--muted); text-decoration: line-through; }
  .comment-hover-box {
    position: fixed;
    pointer-events: none;
    z-index: 38;
    border: 1.5px dashed var(--accent);
    background: rgba(212, 83, 42, 0.08);
    border-radius: 4px;
    box-sizing: border-box;
  }
  .comment-hover-box.is-region {
    border-style: solid;
    border-width: 2px;
    background: rgba(212, 83, 42, 0.12);
  }
  .comment-hover-label {
    position: fixed;
    pointer-events: none;
    z-index: 39;
    background: rgba(20, 20, 19, 0.92);
    color: #F6F3EC;
    font-size: 11px;
    line-height: 1.35;
    padding: 4px 8px;
    border-radius: 6px;
    max-width: min(360px, calc(100vw - 24px));
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
    box-shadow: 0 6px 18px rgba(0, 0, 0, 0.28);
  }

  /* ---------- Right Drawer (Comments) ---------- */
  .drawer {
    position: fixed;
    top: var(--topbar-bottom, 68px);
    right: 12px;
    bottom: 66px;
    width: 320px;
    max-width: calc(100vw - 24px);
    background: var(--surface);
    color: var(--fg);
    border: 1px solid var(--border);
    border-radius: 14px;
    box-shadow: 0 16px 40px rgba(0, 0, 0, 0.22);
    z-index: 55;
    display: flex;
    flex-direction: column;
    overflow: hidden;
    transform: translateX(350px);
    opacity: 0;
    pointer-events: none;
    transition: transform 0.2s ease, opacity 0.18s ease;
    user-select: text;
  }
  .drawer.open { transform: translateX(0); opacity: 1; pointer-events: auto; }
  .drawer-head {
    padding: 11px 12px;
    border-bottom: 1px solid var(--border);
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 8px;
  }
  .drawer-head h2 { margin: 0; font-size: 13px; }
  .drawer-tools {
    padding: 8px 12px;
    border-bottom: 1px solid var(--border);
    display: flex;
    gap: 6px;
    flex-wrap: wrap;
    background: var(--surface-2);
  }
  .drawer-list {
    flex: 1;
    overflow-y: auto;
    padding: 10px;
    display: flex;
    flex-direction: column;
    gap: 8px;
  }
  .c-card {
    border: 1px solid var(--border);
    border-radius: 10px;
    padding: 9px 10px;
    background: var(--surface);
    font-size: 12px;
    display: flex;
    flex-direction: column;
    gap: 5px;
    cursor: pointer;
  }
  .c-card:hover { border-color: var(--accent); }
  .c-card.queued { border-color: rgba(217, 138, 28, 0.48); }
  .c-card.resolved { opacity: 0.7; }
  .c-meta {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 6px;
    font-size: 10.5px;
    color: var(--muted);
  }
  .c-meta > span:first-child {
    min-width: 0;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }
  .c-num {
    display: inline-flex;
    align-items: center;
    justify-content: center;
    min-width: 18px;
    height: 18px;
    border-radius: 999px;
    background: var(--pin-bg);
    color: #FFF;
    font-weight: 700;
    font-size: 10px;
    padding: 0 4px;
  }
  .c-card.queued .c-num { background: var(--pin-draft); }
  .c-card.resolved .c-num { background: var(--pin-done); }
  .c-status { font-weight: 600; white-space: nowrap; flex-shrink: 0; }
  .c-status.queued { color: var(--pin-draft); }
  .c-status.sent { color: var(--pin-bg); }
  .c-status.resolved { color: var(--pin-done); }
  .ab-btn:disabled { opacity: 0.45; cursor: not-allowed; }
  .cp-send-now {
    display: inline-flex;
    align-items: center;
    gap: 5px;
    font-size: 11px;
    color: var(--fg);
    cursor: pointer;
    user-select: none;
    white-space: nowrap;
  }
  .cp-send-now input { margin: 0; accent-color: var(--accent); cursor: pointer; }
  .cp-hint-row { font-size: 10px; color: var(--muted); margin-top: -2px; }
  .c-text { white-space: pre-wrap; line-height: 1.5; }
  .c-target {
    font-size: 10.5px;
    color: var(--muted);
    background: var(--surface-2);
    padding: 2px 6px;
    border-radius: 5px;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }
  .c-reply {
    font-size: 11px;
    color: var(--ok);
    background: rgba(45, 138, 94, 0.09);
    border-left: 2px solid var(--ok);
    padding: 4px 7px;
    border-radius: 0 5px 5px 0;
  }
  .c-actions {
    display: flex;
    gap: 6px;
    margin-top: 2px;
  }
  .c-empty {
    text-align: center;
    color: var(--muted);
    font-size: 12px;
    padding: 28px 12px;
    line-height: 1.6;
  }

  /* ---------- Bottom Zoom Dock ---------- */
  .zoom-dock {
    position: fixed;
    right: 14px;
    bottom: 14px;
    z-index: 50;
    display: flex;
    align-items: center;
    gap: 2px;
    background: var(--bar-bg);
    color: var(--bar-fg);
    border: 1px solid var(--bar-border);
    border-radius: 11px;
    padding: 4px 6px;
    box-shadow: var(--bar-shadow);
    transition: right 0.2s ease;
  }
  .zoom-dock button {
    border: none;
    background: transparent;
    color: var(--bar-fg);
    padding: 4px 8px;
    border-radius: 6px;
    font-size: 12px;
    cursor: pointer;
    font-family: inherit;
    min-width: 28px;
  }
  .zoom-dock button:hover { background: var(--bar-surface-hover); }
  .zoom-dock button.active {
    background: var(--accent);
    color: #FFF;
  }
  .zoom-dock button.active:hover { background: var(--accent); filter: brightness(1.08); }
  .overlap-banner {
    position: fixed;
    left: 50%;
    top: var(--topbar-bottom, 64px);
    transform: translateX(-50%);
    z-index: 48;
    display: none;
    align-items: center;
    gap: 8px;
    border: 1px solid rgba(196, 127, 23, 0.55);
    background: rgba(34, 29, 21, 0.96);
    color: #F6DFB1;
    font-size: 11.5px;
    font-weight: 600;
    padding: 5px 12px;
    border-radius: 999px;
    cursor: pointer;
    font-family: inherit;
    box-shadow: 0 8px 20px rgba(0, 0, 0, 0.24);
  }
  .overlap-banner.show { display: inline-flex; }
  .overlap-banner:hover { background: rgba(48, 40, 27, 0.96); }
  .zoom-readout {
    min-width: 46px;
    text-align: center;
    font-size: 11.5px;
    font-variant-numeric: tabular-nums;
    color: var(--bar-muted);
  }

  .hint-pill {
    position: fixed;
    left: 50%;
    bottom: 62px;
    transform: translateX(-50%) translateY(6px);
    z-index: 46;
    background: rgba(20, 20, 19, 0.94);
    color: #E8E3D9;
    font-size: 11px;
    padding: 5px 12px;
    border-radius: 999px;
    pointer-events: none;
    max-width: calc(100vw - 40px);
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
    opacity: 0;
    transition: opacity 0.18s ease, transform 0.18s ease;
  }
  .hint-pill.show {
    opacity: 1;
    transform: translateX(-50%) translateY(0);
  }

  /* ---------- Popover Modal (Composer / Text Editor) ---------- */
  .popover {
    position: fixed;
    z-index: 80;
    width: 320px;
    max-width: calc(100vw - 24px);
    background: var(--surface);
    color: var(--fg);
    border: 1px solid var(--border);
    border-radius: 12px;
    padding: 11px;
    box-shadow: 0 18px 46px rgba(0, 0, 0, 0.28);
    display: none;
    flex-direction: column;
    gap: 8px;
    user-select: text;
  }
  .popover.open { display: flex; }
  .popover-title {
    font-size: 12px;
    font-weight: 700;
    display: flex;
    justify-content: space-between;
    align-items: center;
    gap: 8px;
  }
  .popover-title > span {
    min-width: 0;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }
  .popover-title button {
    flex-shrink: 0;
    white-space: nowrap;
  }
  .popover-sub {
    font-size: 10.5px;
    color: var(--muted);
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
  }
  .popover textarea {
    width: 100%;
    min-height: 76px;
    resize: vertical;
    border-radius: 8px;
    border: 1px solid var(--border);
    background: var(--surface-2);
    color: var(--fg);
    padding: 8px;
    font-family: inherit;
    font-size: 12.5px;
    line-height: 1.5;
    outline: none;
  }
  .popover textarea:focus { border-color: var(--accent); }
  /* 透明轨道并上下内缩，避免原生直角滚动条盖住圆角边框 */
  .popover textarea::-webkit-scrollbar { width: 10px; height: 10px; }
  .popover textarea::-webkit-scrollbar-track { background: transparent; margin: 6px 0; }
  .popover textarea::-webkit-scrollbar-thumb {
    background-color: rgba(20, 20, 19, 0.22);
    border-radius: 999px;
    border: 2px solid transparent;
    background-clip: content-box;
  }
  .popover textarea::-webkit-scrollbar-thumb:hover { background-color: rgba(20, 20, 19, 0.36); }
  body.dark .popover textarea::-webkit-scrollbar-thumb { background-color: rgba(255, 255, 255, 0.24); }
  body.dark .popover textarea::-webkit-scrollbar-thumb:hover { background-color: rgba(255, 255, 255, 0.38); }
  .popover textarea::-webkit-scrollbar-corner { background: transparent; }
  .popover-foot {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 6px;
    font-size: 10.5px;
    color: var(--muted);
  }
  .popover-foot .btns { display: flex; gap: 6px; }
  .cp-mode-row {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    justify-content: flex-start;
    gap: 6px;
  }
  #comment-popover {
    width: 380px;
  }
  #comment-popover textarea {
    resize: none;
    min-height: 82px;
  }
  .cp-seg {
    display: inline-flex;
    align-items: center;
    background: var(--surface-2);
    border: 1px solid var(--border);
    border-radius: 7px;
    padding: 2px;
    gap: 2px;
  }
  .cp-seg-btn {
    border: none;
    background: transparent;
    color: var(--muted);
    font-family: inherit;
    font-size: 11px;
    font-weight: 500;
    padding: 3px 9px;
    border-radius: 5px;
    cursor: pointer;
    white-space: nowrap;
  }
  .cp-seg-btn:hover { color: var(--fg); }
  .cp-seg-btn.active {
    background: var(--surface);
    color: var(--fg);
    font-weight: 600;
    box-shadow: 0 1px 2px rgba(0, 0, 0, 0.12);
  }
  .cp-seg-btn[data-mode="branch"].active {
    background: var(--accent);
    color: #FFF;
  }
  .cp-scope-seg .cp-seg-btn.active,
  .cp-count-seg .cp-seg-btn.active {
    box-shadow: inset 0 0 0 1px rgba(201, 100, 66, 0.42), 0 1px 2px rgba(0, 0, 0, 0.08);
    color: var(--fg);
  }
  .c-mode-badge {
    display: inline-flex;
    align-items: center;
    padding: 1px 6px;
    border-radius: 999px;
    font-size: 10px;
    font-weight: 600;
    color: var(--accent);
    background: rgba(201, 100, 66, 0.14);
    border: 1px solid rgba(201, 100, 66, 0.35);
    margin-left: 4px;
  }

  #toast {
    position: fixed;
    top: calc(var(--topbar-bottom, 68px) + 8px);
    left: 50%;
    transform: translateX(-50%);
    background: #141413;
    color: #FFF;
    padding: 9px 16px;
    border-radius: 999px;
    font-size: 12.5px;
    opacity: 0;
    pointer-events: none;
    transition: opacity 0.2s ease;
    z-index: 95;
    max-width: 90vw;
    text-align: center;
    box-shadow: 0 10px 26px rgba(0, 0, 0, 0.25);
  }
  #toast.show { opacity: 1; }
  body:has(#focus-overlay.open) #toast {
    top: auto;
    bottom: 24px;
    z-index: 150;
  }
  /* ---------- Custom Tooltip ---------- */
  .ab-icon-btn svg,
  .ab-act-btn svg,
  .ab-menu-item svg,
  .tool-dock .kbd {
    pointer-events: none;
  }
  #wx-tip {
    position: fixed;
    left: 0;
    top: 0;
    z-index: 200;
    pointer-events: none;
    max-width: min(320px, calc(100vw - 16px));
    padding: 5px 9px;
    border-radius: 7px;
    background: #1B1B19;
    color: #F7F5F0;
    border: 1px solid rgba(255, 255, 255, 0.14);
    box-shadow: 0 8px 22px rgba(0, 0, 0, 0.28);
    font-size: 11.5px;
    line-height: 1.4;
    font-weight: 500;
    white-space: normal;
    word-break: break-word;
    opacity: 0;
    transform: translate3d(-9999px, -9999px, 0);
    transition: opacity 0.12s ease;
  }
  #wx-tip.show { opacity: 1; }
  body.dark #wx-tip {
    background: #2C2B28;
    color: #F5F1E8;
    border-color: rgba(255, 255, 255, 0.18);
    box-shadow: 0 10px 26px rgba(0, 0, 0, 0.48);
  }
  body.is-zooming #wx-tip { opacity: 0 !important; }
  /* ---------- Compare Sync Mode ---------- */
  .compare-pill {
    display: inline-flex;
    align-items: center;
    gap: 3px;
    padding: 2px 4px 2px 8px;
    border-radius: 999px;
    background: rgba(43, 122, 120, 0.14);
    border: 1px solid rgba(43, 122, 120, 0.34);
    color: #1A5C59;
    font-size: 11px;
    font-weight: 600;
    white-space: nowrap;
    flex-shrink: 0;
  }
  .compare-pill[hidden] { display: none; }
  body.dark .compare-pill {
    background: rgba(125, 226, 198, 0.14);
    border-color: rgba(125, 226, 198, 0.36);
    color: #8DE8CE;
  }
  .compare-pill button {
    border: none;
    background: transparent;
    color: inherit;
    padding: 2px 5px;
    border-radius: 999px;
    font-size: 10.5px;
    font-weight: 600;
    cursor: pointer;
    font-family: inherit;
    line-height: 1.3;
  }
  .compare-pill button:hover { background: rgba(43, 122, 120, 0.18); }
  body.dark .compare-pill button:hover { background: rgba(125, 226, 198, 0.22); }
  .artboard.is-comparing .phone {
    outline: 2px solid rgba(43, 122, 120, 0.56);
    outline-offset: 2px;
  }
  body.dark .artboard.is-comparing .phone {
    outline-color: rgba(125, 226, 198, 0.58);
  }
  .nav-mini-btn.active {
    background: rgba(43, 122, 120, 0.18);
    border-color: rgba(43, 122, 120, 0.42);
    color: #1A5C59;
    font-weight: 600;
  }
  body.dark .nav-mini-btn.active {
    background: rgba(125, 226, 198, 0.2);
    border-color: rgba(125, 226, 198, 0.44);
    color: #8DE8CE;
  }
  .nav-row {
    display: flex;
    align-items: center;
    gap: 2px;
    min-width: 0;
  }
  .nav-row .nav-item { flex: 1 1 auto; min-width: 0; }
  .nav-cmp-btn {
    flex: 0 0 22px;
    height: 22px;
    border: 1px solid transparent;
    border-radius: 6px;
    background: transparent;
    color: var(--muted);
    font-size: 10px;
    font-weight: 600;
    cursor: pointer;
    padding: 0;
    opacity: 0.28;
    font-family: inherit;
    transition: opacity 0.12s ease, background 0.12s ease, color 0.12s ease, border-color 0.12s ease;
  }
  .nav-row:hover .nav-cmp-btn,
  .nav-cmp-btn:focus-visible { opacity: 0.85; background: var(--surface-2); }
  .nav-cmp-btn.checked {
    opacity: 1;
    background: rgba(43, 122, 120, 0.16);
    border-color: rgba(43, 122, 120, 0.42);
    color: #1A5C59;
  }
  body.dark .nav-cmp-btn.checked {
    background: rgba(125, 226, 198, 0.2);
    border-color: rgba(125, 226, 198, 0.46);
    color: #8DE8CE;
  }
  .mirror-ripple {
    position: fixed;
    width: 28px;
    height: 28px;
    margin: -14px 0 0 -14px;
    border-radius: 50%;
    border: 2px solid #2B7A78;
    background: rgba(43, 122, 120, 0.18);
    pointer-events: none;
    z-index: 160;
    animation: wx-mirror-pulse 0.46s ease-out forwards;
  }
  @keyframes wx-mirror-pulse {
    0% { transform: scale(0.45); opacity: 0.95; }
    100% { transform: scale(1.65); opacity: 0; }
  }
  #canvas-viewport.mode-browse [data-hscroll="1"],
  #focus-stage [data-hscroll="1"] {
    cursor: grab;
  }
  #canvas-viewport.mode-browse [data-hscroll="1"].is-hdragging,
  #canvas-viewport.mode-browse [data-hscroll="1"].is-hdragging *,
  #focus-stage [data-hscroll="1"].is-hdragging,
  #focus-stage [data-hscroll="1"].is-hdragging * {
    cursor: grabbing !important;
    user-select: none !important;
    -webkit-user-select: none !important;
  }
</style>
</head>
<body>
  <header class="topbar" id="topbar">
    <div class="bar-row">
      <div class="meta">
        <button type="button" class="nav-toggle-btn" id="nav-toggle-btn" onclick="toggleNavPanel()" title="展开/收起左侧画板大纲">大纲</button>
        <strong title="__TITLE__">__TITLE__</strong>
        <span id="mode-pill" class="mode-pill offline"><span class="dot"></span><span id="mode-pill-text">离线单文件</span></span>
      </div>
      <div class="top-center">
        <div class="seg" role="group" aria-label="视口宽度">
          <button type="button" data-vp="320" onclick="setViewport(320)" title="iPhone SE1 (320×568)">320</button>
          <button type="button" data-vp="375" onclick="setViewport(375)" title="iPhone X / mini / SE2 (375)">375</button>
          <button type="button" data-vp="390" onclick="setViewport(390)" title="iPhone 12/13/14 (390×844)">390</button>
          <button type="button" data-vp="430" onclick="setViewport(430)" title="iPhone Pro Max (430×932)">430</button>
          <button type="button" data-vp="677" onclick="setViewport(677)" title="PC / Mac 微信宽屏 (677)">677</button>
        </div>
      </div>
      <div class="controls">
        <div class="compare-pill" id="compare-pill" hidden>
          <span id="compare-pill-label">对比</span>
          <button type="button" onclick="fitCompareView()" title="将对比画板并排居中">居中</button>
          <button type="button" onclick="replayCompare()" title="重置展开状态并从 0s 同步播放">重播</button>
          <button type="button" onclick="toggleCompareSync(false)" title="退出同步对比 (M)" aria-label="退出同步对比">×</button>
        </div>
        <button type="button" class="btn" id="drawer-btn" onclick="toggleDrawer()">批注 <span class="badge zero" id="pending-badge">0</span></button>
        <button type="button" class="btn" id="trash-btn" onclick="toggleTrashDrawer()" title="回收站与批量清理">回收站 <span class="badge zero" id="trash-badge">0</span></button>
        <div class="more-wrap">
          <button type="button" class="btn" id="more-btn" aria-haspopup="menu" aria-expanded="false" onclick="toggleMoreMenu(event)" title="更多选项">⋯</button>
          <div class="more-menu" id="more-menu" role="menu">
            <div class="more-filter-wrap" id="filter-decision-wrap">
              <div class="ab-menu-section">状态筛选</div>
              <button type="button" class="ab-parent-trigger" id="filter-decision-trigger" aria-expanded="false" aria-controls="filter-decision-list" onclick="toggleMoreAccordion('decision', event)">
                <span class="ab-parent-trigger-body">
                  <span class="ab-parent-trigger-title" id="filter-decision-label">全部状态</span>
                </span>
                <svg class="ab-parent-chev" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M4 6l4 4 4-4"/></svg>
              </button>
              <div class="ab-parent-list" id="filter-decision-list" role="listbox" aria-label="按决策筛选"></div>
            </div>
            <div class="more-filter-wrap" id="filter-group-row" style="display:none; margin-top:4px;">
              <div class="ab-menu-section">目录筛选</div>
              <button type="button" class="ab-parent-trigger" id="filter-group-trigger" aria-expanded="false" aria-controls="filter-group-list" onclick="toggleMoreAccordion('group', event)">
                <span class="ab-parent-trigger-body">
                  <span class="ab-parent-trigger-title" id="filter-group-label">全部目录</span>
                </span>
                <svg class="ab-parent-chev" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M4 6l4 4 4-4"/></svg>
              </button>
              <div class="ab-parent-list" id="filter-group-list" role="listbox" aria-label="按目录筛选"></div>
            </div>
            <div class="more-sep"></div>
            <button type="button" class="more-row" id="pins-vis-btn" onclick="togglePinsVisible()">隐藏画板图钉 (H)</button>
            <button type="button" class="more-row" onclick="toggleAvoidOverlap(); closeMoreMenu();">切换防重叠 / 自由叠放</button>
            <button type="button" class="more-row" onclick="toggleMinimap(); closeMoreMenu();">显示 / 隐藏小地图</button>
            <div class="more-sep"></div>
            <button type="button" class="more-row" id="fold-guide-btn" onclick="toggleFoldGuide(); closeMoreMenu();">一屏参考线: 关 (G)</button>
            <button type="button" class="more-row" id="article-pad-btn" onclick="toggleArticlePad(); closeMoreMenu();">左右留白: 16px</button>
            <div class="more-sep"></div>
            <button type="button" class="more-row" id="smil-mode-btn" onclick="toggleSmilPlayAll(); closeMoreMenu();">动画: 仅选中/悬停 (省电)</button>
            <button type="button" class="more-row" id="compare-mode-btn" onclick="toggleCompareSync(); closeMoreMenu();">同步对比: 关 (M)</button>
            <button type="button" class="more-row" onclick="toggleScrubber(); closeMoreMenu();">SMIL 时间轴</button>
            <button type="button" class="more-row" onclick="replayAll(); closeMoreMenu();">重播全部动画</button>
            <button type="button" class="more-row" onclick="saveFeedbackCopy(); closeMoreMenu();">保存离线副本 HTML</button>
            <button type="button" class="more-row" id="dark-btn" onclick="toggleDark(); closeMoreMenu();">切换深色模式</button>
          </div>
        </div>
      </div>
    </div>
    <div class="scrubber" id="scrubber-row">
      <button type="button" class="btn" id="play-btn" onclick="togglePlay()">暂停</button>
      <label for="time-range">SMIL</label>
      <input id="time-range" type="range" min="0" max="__MAX_DUR__" step="0.1" value="0" oninput="scrubTime(this.value)" />
      <span id="time-readout" style="min-width:74px;text-align:right;font-variant-numeric:tabular-nums;">0.0s / __MAX_DUR__s</span>
      <button type="button" class="btn" onclick="toggleScrubber()">收起</button>
    </div>
  </header>

  <div class="nav-edge-zone" id="nav-edge-zone" role="button" tabindex="-1" aria-label="悬停或点击展开画板大纲" title="悬停或点击展开画板大纲">
    <span class="nav-edge-pill" aria-hidden="true"></span>
  </div>
  <aside class="nav-panel" id="nav-panel" aria-label="画板大纲导航">
    <div class="nav-head">
      <span id="nav-count-title">画板大纲</span>
      <div class="nav-head-actions">
        <button type="button" class="nav-mini-btn" id="nav-cmp-toggle" onclick="toggleCompareSync()" title="同步对比模式：时间轴与点击交互同步 (M)">对比</button>
        <button type="button" class="nav-mini-btn" onclick="autoArrange(true)" title="按血缘自动齐排">齐排</button>
        <button type="button" class="nav-mini-btn" id="nav-pin-btn" onclick="onNavPinBtnClick()" title="收起大纲">收起</button>
      </div>
    </div>
    <div class="nav-list" id="nav-list"></div>
    <div class="nav-foot">
      <span>Shift+1 适应 · Shift+2 定位</span>
    </div>
  </aside>

  <div id="canvas-viewport">
    <div id="canvas-world"></div>
  </div>

  <!-- Focus ("逐张看") Overlay -->
  <div class="focus-overlay" id="focus-overlay" aria-label="逐张专注预览">
    <div class="focus-head">
      <div class="focus-head-row">
        <div class="focus-head-left">
          <button type="button" class="btn" onclick="stepFocus(-1)">← 上一张</button>
          <strong id="focus-title">主方案</strong>
          <span id="focus-counter" style="font-size:11.5px;color:#B9B2A6;">1 / 1</span>
          <button type="button" class="btn" onclick="stepFocus(1)">下一张 →</button>
        </div>
        <div class="focus-head-right" id="focus-decisions"></div>
        <div class="focus-head-right">
          <button type="button" class="btn" onclick="replayFocus()">重播</button>
          <button type="button" class="btn" id="focus-mobile-btn" onclick="openMobileModal()" title="启动局域网临时只读页面供手机扫码实测">真机实测</button>
          <button type="button" class="btn" onclick="copyVariant(focusIdx)">复制富文本</button>
          <button type="button" class="btn primary" onclick="closeFocusOverlay()">退出 (Esc)</button>
        </div>
      </div>
      <div class="focus-head-sub">
        <div class="focus-head-left">
          <div class="focus-seg" id="focus-preset-seg" role="group" aria-label="真机机型预设"></div>
          <span class="focus-metrics" id="focus-metrics"></span>
        </div>
        <div class="focus-head-right">
          <button type="button" class="btn" id="focus-chrome-btn" onclick="toggleFocusChrome()" title="模拟微信上下栏占位并锁定整屏高度">上下栏: 开</button>
          <button type="button" class="btn" id="focus-grab-btn" onclick="toggleFocusGrab()" title="按住拖动模拟手指划屏（按住 Alt 可临时选字）">抓手: 开</button>
          <button type="button" class="btn" id="focus-pad-btn" onclick="toggleArticlePad()" title="切换公众号标准左右留白 16px / 通栏 0px">留白: 16px</button>
          <button type="button" class="btn" id="focus-fold-btn" onclick="toggleFoldGuide()" title="显示一屏可视线与模块占比 (G)">参考线: 关</button>
          <button type="button" class="btn" id="focus-fit-btn" onclick="toggleFocusFitScale()" title="当手机外框高于浏览器窗口时自动缩放整屏显示">适屏: 关</button>
        </div>
      </div>
    </div>
    <div class="focus-body" id="focus-body">
      <div class="focus-scale-shell" id="focus-scale-shell">
        <div class="focus-phone-wrap" id="focus-phone-wrap">
          <main class="phone" id="focus-phone">
            <div class="wx-sim-top" id="wx-sim-top" aria-hidden="true">
              <div class="wx-status-bar" id="wx-status-bar">
                <span class="wx-time">9:41</span>
                <span class="wx-cutout" id="wx-cutout" style="display:none;"></span>
                <span class="wx-status-icons">
                  <svg viewBox="0 0 16 10" width="13" height="8" fill="currentColor"><rect x="0" y="6" width="2.6" height="4" rx="0.6"/><rect x="4" y="4" width="2.6" height="6" rx="0.6"/><rect x="8" y="2" width="2.6" height="8" rx="0.6"/><rect x="12" y="0" width="2.6" height="10" rx="0.6"/></svg>
                  <svg viewBox="0 0 18 10" width="16" height="9" fill="none" stroke="currentColor" stroke-width="1.2"><rect x="0.6" y="1" width="14" height="8" rx="2"/><rect x="2.4" y="2.8" width="9.5" height="4.4" rx="0.8" fill="currentColor" stroke="none"/><path d="M16 3.5v3" stroke-linecap="round"/></svg>
                </span>
              </div>
              <div class="wx-nav-bar">
                <span class="wx-nav-side">
                  <svg viewBox="0 0 16 16" width="16" height="16" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="M10 3L5 8l5 5"/></svg>
                </span>
                <span class="wx-nav-title" id="wx-nav-title">__TITLE__</span>
                <span class="wx-nav-side right">
                  <svg viewBox="0 0 16 16" width="16" height="16" fill="currentColor"><circle cx="3" cy="8" r="1.4"/><circle cx="8" cy="8" r="1.4"/><circle cx="13" cy="8" r="1.4"/></svg>
                </span>
              </div>
            </div>
            <div class="focus-scroll-host">
              <div class="focus-scroll-area" id="focus-scroll-area">
                <header class="wechat-head" id="focus-wechat-head">
                  <h1 class="wechat-title" id="focus-article-title">__TITLE__</h1>
                  <div class="wechat-sub" id="focus-article-sub"></div>
                </header>
                <article class="article-body" id="focus-article-body">
                  <div id="focus-stage" class="stage-host"></div>
                </article>
                <div class="wx-fold-layer" id="focus-fold-layer"></div>
              </div>
              <div class="focus-vbar" id="focus-vbar" aria-hidden="true"><div class="focus-vbar-thumb" id="focus-vbar-thumb"></div></div>
            </div>
            <div class="wx-sim-bottom" id="wx-sim-bottom" aria-hidden="true">
              <div class="wx-act-bar">
                <div class="wx-act-comment">写留言…</div>
                <div class="wx-act-icons">
                  <span class="wx-act-icon"><svg viewBox="0 0 16 16" width="14" height="14" fill="none" stroke="currentColor" stroke-width="1.4"><path d="M5 7l2-4.5c.8 0 1.5.7 1.5 1.5V6h3.8c.8 0 1.4.7 1.2 1.5l-.8 4.2c-.1.7-.7 1.3-1.5 1.3H5V7z"/><path d="M2.5 7H5v6H2.5z"/></svg></span>
                  <span class="wx-act-icon"><svg viewBox="0 0 16 16" width="14" height="14" fill="none" stroke="currentColor" stroke-width="1.4"><path d="M8 13.5S2.5 9.8 2.5 6.2A3 3 0 0 1 8 4.6a3 3 0 0 1 5.5 1.6c0 3.6-5.5 7.3-5.5 7.3z"/></svg></span>
                  <span class="wx-act-icon"><svg viewBox="0 0 16 16" width="14" height="14" fill="none" stroke="currentColor" stroke-width="1.4"><path d="M9.5 3.5L13.5 7.5 9.5 11.5"/><path d="M13 7.5H6.5a4 4 0 0 0-4 4v1.5"/></svg></span>
                </div>
              </div>
              <div class="wx-home-bar" id="wx-home-bar"><span class="wx-home-pill" id="wx-home-pill"></span></div>
            </div>
          </main>
        </div>
      </div>
    </div>
  </div>

  <!-- Real-device LAN QR Modal -->
  <div class="mobile-modal-backdrop" id="mobile-modal" role="dialog" aria-modal="true" aria-labelledby="mobile-modal-title" onclick="if(event.target===this) closeMobileModal()">
    <div class="mobile-modal">
      <div class="mobile-modal-head">
        <h3 id="mobile-modal-title">真机扫码实测（只读临时局域网）</h3>
        <button type="button" class="ab-btn" onclick="closeMobileModal()">关闭</button>
      </div>
      <div class="mobile-modal-body">
        <div class="mobile-qr-box" id="mobile-qr-box"><span style="font-size:12px;color:#666;">正在启动…</span></div>
        <div class="mobile-info-col">
          <div>
            <div class="mobile-field-label">局域网网卡 IP</div>
            <select class="mobile-ip-select" id="mobile-ip-select" onchange="switchMobileIp(this.value)"></select>
          </div>
          <div>
            <div class="mobile-field-label">手机访问地址（含随机令牌，仅只读）</div>
            <div class="mobile-url-row">
              <input type="text" class="mobile-url-input" id="mobile-url-input" readonly value="" />
              <button type="button" class="ab-btn" onclick="copyMobileUrl()">复制</button>
            </div>
          </div>
          <div class="mobile-device-box" id="mobile-device-box">
            <span class="status-dot"></span>等待手机扫码访问…（手机与电脑需在同一 Wi-Fi）
          </div>
          <div class="mobile-note">
            真机扫码只测实际屏幕尺寸、安全区与动画观感；主编辑/批注服务仍只绑定本机 127.0.0.1。发布前仍需粘贴到公众号草稿箱并手机预览，以确认微信过滤规则。
          </div>
        </div>
      </div>
      <div class="mobile-modal-foot">
        <span style="font-size:11px;color:var(--muted);" id="mobile-foot-hint">闲置 30 分钟自动关闭 · 不开放写入接口</span>
        <div style="display:flex;gap:8px;">
          <button type="button" class="ab-btn danger" id="mobile-stop-btn" onclick="stopMobilePreview()">停止共享</button>
          <button type="button" class="ab-btn copy" onclick="closeMobileModal()">完成</button>
        </div>
      </div>
    </div>
  </div>
  <div class="wx-ratio-hl" id="wx-ratio-hl"></div>
  <div class="wx-ratio-badge" id="wx-ratio-badge"></div>

  <aside class="drawer" id="comment-drawer" aria-label="画布批注列表">
    <div class="drawer-head">
      <h2>画布批注</h2>
      <button type="button" class="ab-btn" onclick="toggleDrawer(false)">收起</button>
    </div>
    <div class="drawer-tools">
      <button type="button" class="ab-btn copy" id="send-batch-btn" onclick="sendQueuedComments()" disabled>发给 AI (0)</button>
      <button type="button" class="ab-btn" onclick="copyCommentsMarkdown()">复制 Markdown</button>
      <button type="button" class="ab-btn" onclick="exportCommentsJson()">导出 JSON</button>
      <button type="button" class="ab-btn" onclick="triggerImportComments()">导入</button>
      <button type="button" class="ab-btn" id="filter-btn" onclick="toggleCommentFilter()">只看待处理</button>
      <button type="button" class="ab-btn" id="pin-resolved-btn" onclick="toggleShowResolvedPins()" title="画板上是否显示绿色已完成图钉">已完成钉: 隐</button>
      <button type="button" class="ab-btn" id="pin-layout-btn" onclick="togglePinLayout()" title="切换原位圆点/聚合 或 右侧轨道（不遮挡正文）">位置: 原位</button>
      <button type="button" class="ab-btn danger" id="clean-resolved-btn" onclick="clearResolvedComments()" disabled>清理已完成 (0)</button>
      <input type="file" id="import-comments-input" accept="application/json,.json" style="display:none;" onchange="handleImportComments(event)" />
    </div>
    <div class="drawer-list" id="comment-list"></div>
  </aside>

  <aside class="drawer" id="trash-drawer" aria-label="回收站">
    <div class="drawer-head">
      <h2 id="trash-drawer-title">回收站</h2>
      <button type="button" class="ab-btn" onclick="toggleTrashDrawer(false)">收起</button>
    </div>
    <div class="drawer-tools">
      <button type="button" class="ab-btn" id="clean-rejected-btn" onclick="cleanRejectedVariants()">清理已弃用 (0)</button>
      <button type="button" class="ab-btn danger" id="empty-trash-btn" onclick="emptyTrash()">清空回收站</button>
    </div>
    <div class="drawer-list" id="trash-list"></div>
  </aside>

  <div class="pin-cluster-menu" id="pin-cluster-menu" role="menu" aria-label="聚合批注列表"></div>

  <div class="hint-pill" id="hint-pill"></div>

  <button type="button" class="overlap-banner" id="overlap-banner" onclick="autoArrange(true)">发现画板重叠 · 一键齐排</button>

  <div class="tool-dock" role="group" aria-label="工具模式">
    <button type="button" data-tool="browse" onclick="setTool('browse')" title="浏览与点击交互 (V)">浏览 <span class="kbd">V</span></button>
    <button type="button" data-tool="edit" onclick="setTool('edit')" title="双击改字 / 拖图换图 (E)">改字换图 <span class="kbd">E</span></button>
    <button type="button" data-tool="sort" onclick="setTool('sort')" title="顶层模块上下排序 (S)">排序 <span class="kbd">S</span></button>
    <button type="button" data-tool="comment" onclick="setTool('comment')" title="点击画板钉批注 (C)">钉批注 <span class="kbd">C</span></button>
  </div>

  <div class="minimap" id="minimap" aria-label="画布小地图（点击定位 / 拖拽视口框平移）">
    <svg id="minimap-svg"></svg>
    <button type="button" class="minimap-fit-btn" id="minimap-fit-btn" onclick="toggleMinimapAutoFit(event)" aria-label="当前：固定 172×106（点此自适应比例）" aria-pressed="false" data-tip="当前：固定 172×106（点此自适应比例）">
      <svg viewBox="0 0 16 16" width="12" height="12" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"><path d="M2 6V3a1 1 0 0 1 1-1h3M10 2h3a1 1 0 0 1 1 1v3M14 10v3a1 1 0 0 1-1 1h-3M6 14H3a1 1 0 0 1-1-1v-3"/></svg>
    </button>
  </div>

  <div class="zoom-dock">
    <button type="button" onclick="zoomStep(-1)" title="缩小 (-)">-</button>
    <span class="zoom-readout" id="zoom-readout" onclick="zoomToPreset(1)" style="cursor:pointer;" title="点击回到 100% (Shift+0)">100%</span>
    <button type="button" onclick="zoomStep(1)" title="放大 (+)">+</button>
    <button type="button" onclick="fitAll()" title="适应全部画板 (Shift+1)">适应</button>
    <button type="button" id="minimap-btn" onclick="toggleMinimap()" title="显示/隐藏小地图">图</button>
  </div>

  <!-- Comment Composer Popover -->
  <div class="popover" id="comment-popover">
    <div class="popover-title">
      <span id="cp-title">新增批注</span>
      <button type="button" class="ab-btn" onclick="closeCommentPopover()">取消</button>
    </div>
    <div class="popover-sub" id="cp-target"></div>
    <div class="cp-mode-row" id="cp-mode-row">
      <div class="cp-seg" role="group" aria-label="处理方式">
        <button type="button" class="cp-seg-btn active" data-mode="edit" aria-pressed="true" onclick="setCommentMode('edit')">原地改</button>
        <button type="button" class="cp-seg-btn" data-mode="branch" aria-pressed="false" onclick="setCommentMode('branch')">衍生对比</button>
      </div>
      <div class="cp-seg cp-scope-seg" id="cp-scope-seg" role="group" aria-label="衍生范围" style="display:none;">
        <button type="button" class="cp-seg-btn active" data-scope="patch" aria-pressed="true" onclick="setBranchScope('patch')">局部</button>
        <button type="button" class="cp-seg-btn" data-scope="full" aria-pressed="false" onclick="setBranchScope('full')">整版</button>
      </div>
      <div class="cp-seg cp-count-seg" id="cp-count-seg" role="group" aria-label="衍生数量" style="display:none;">
        <button type="button" class="cp-seg-btn" data-count="2" aria-pressed="false" onclick="setBranchCount(2)">2 版</button>
        <button type="button" class="cp-seg-btn active" data-count="3" aria-pressed="true" onclick="setBranchCount(3)">3 版</button>
      </div>
    </div>
    <textarea id="cp-input" placeholder="输入修改意见，Enter 直接提交（Shift+Enter 换行）"></textarea>
    <div class="cp-hint-row" id="cp-hint">Enter 暂存，攒完在抽屉点「发给 AI」</div>
    <div class="popover-foot">
      <label class="cp-send-now" id="cp-send-now-wrap"><input type="checkbox" id="cp-send-now" onchange="setSendNowPref(this.checked)" />立即发给 AI</label>
      <div class="btns">
        <button type="button" class="ab-btn copy" id="cp-submit" onclick="submitComment()">暂存批注</button>
      </div>
    </div>
  </div>
  <div class="comment-hover-box" id="comment-hover-box" style="display:none;"></div>
  <div class="comment-hover-label" id="comment-hover-label" style="display:none;"></div>

  <!-- Inline Text Editor Popover -->
  <div class="popover" id="text-popover">
    <div class="popover-title">
      <span>编辑文字</span>
      <button type="button" class="ab-btn" onclick="closeTextPopover()">取消</button>
    </div>
    <div class="popover-sub" id="tp-target"></div>
    <textarea id="tp-input" placeholder="修改文本内容，Enter 应用（Shift+Enter 换行）"></textarea>
    <div class="popover-foot">
      <span>保留样式与 SVG 属性</span>
      <div class="btns">
        <button type="button" class="ab-btn copy" onclick="applyTextEdit()">应用</button>
      </div>
    </div>
  </div>

  <div id="toast"></div>
  <div id="wx-tip" role="tooltip" aria-hidden="true"></div>

  <script type="application/json" id="wxsvg-feedback-data">__FEEDBACK_JSON__</script>
  <script>
    const INITIAL_VARIANTS = __VARIANTS_JSON__;
    const FULL_ARTICLE = __FULL_ARTICLE_JSON__;
    let MAX_DUR = __MAX_DUR__;
    const TITLE = __TITLE_JSON__;
    const WORKSPACE_KEY = __WORKSPACE_KEY_JSON__;
    const SERVER_CFG = __SERVER_CFG_JSON__;

    const PREFS_KEY = 'wxsvg_canvas_prefs_' + WORKSPACE_KEY;
    const COMMENTS_KEY = 'wxsvg_canvas_comments_' + WORKSPACE_KEY;
    const LAYOUT_KEY = 'wxsvg_canvas_layout_' + WORKSPACE_KEY;
    const META_KEY = 'wxsvg_canvas_meta_' + WORKSPACE_KEY;
    const HIDDEN_KEY = 'wxsvg_canvas_hidden_' + WORKSPACE_KEY;

    function readEmbeddedFeedback() {
      const el = document.getElementById('wxsvg-feedback-data');
      if (!el) return { comments: [], meta: {}, revision: 0 };
      try {
        const parsed = JSON.parse(el.textContent || '{}');
        return {
          comments: Array.isArray(parsed.comments) ? parsed.comments : [],
          meta: (parsed.meta && typeof parsed.meta === 'object') ? parsed.meta : {},
          revision: Number(parsed.revision || 0)
        };
      } catch (e) {
        return { comments: [], meta: {}, revision: 0 };
      }
    }
    const EMBEDDED_FB = readEmbeddedFeedback();

    let variants = INITIAL_VARIANTS.map((v, i) => ({
      ...v,
      idx: i,
      key: v.key || v.file,
      group: v.group || '',
      sha: v.sha || '',
      origSnippet: v.snippet,
      dirty: false,
      editCount: 0,
      pendingServerSnippet: null,
      localDataImages: countDataImages(v.snippet)
    }));

    let comments = [];
    let variantMeta = {}; // fileKey -> { decision, parent, group, note, pos }
    let stateRevision = Number(SERVER_CFG.revision || EMBEDDED_FB.revision || 0);
    let focusIdx = -1;
    let onlyPending = false;
    let pinsVisible = true;
    let showResolvedPins = false;
    let pinLayout = 'dots'; // dots | rail
    let tempRevealId = '';
    let _tempRevealTimer = 0;
    let toolMode = 'browse'; // browse | edit | sort | comment
    let drawerOpen = false;
    let trashDrawerOpen = false;
    let navOpen = window.innerWidth >= 960;
    let navPeek = false;
    let _navPeekOpenTimer = 0;
    let _navPeekCloseTimer = 0;
    let _navPeekCooldownUntil = 0;
    let minimapOpen = true;
    let minimapAutoFit = false;
    let _camAnimId = 0;
    let _camAnim = null;
    let _settleTimer = 0;
    let _hintTimer = 0;
    let _rawLogZ = 0;
    let _gestureBaseZ = 1;
    let _gestureActive = false;
    let trashItems = [];
    let hiddenKeys = [];
    let isPlaying = true;
    let smilPlayAll = false;
    let compareSync = false;
    let compareKeys = [];
    let _mirroringClick = false;
    let _smilCullTimer = 0;
    let hoveredVariantIdx = -1;
    let spaceDown = false;
    let currentVp = 375;
    let devicePresetId = '375x812';
    let focusChromeOn = true;
    let articlePadMode = 16; // 16 | 0
    let showFoldGuide = false;
    let focusFitScale = false;
    let focusGrabMode = 'auto'; // 'auto' | 'on' | 'off'
    let _mobilePollTimer = 0;
    let _mobileModalOpen = false;
    let autoAvoidOverlap = true;
    let serverVersion = SERVER_CFG.version || '';
    let selectedVariantIdx = 0;

    // Camera state
    let cam = { x: 48, y: 92, scale: 1 };
    let artboardPos = {}; // idx -> { x, y }
    let pendingPinDraft = null;
    let textEditDraft = null;
    let hoverLayers = [];
    let hoverLayerIdx = 0;
    let hoverPhone = null;
    let hoverPt = { x: 0, y: 0 };
    let boxDrag = null;
    let suppressNextCommentClick = false;
    let activePatchPreviews = {}; // parentKey -> { patchKey, patchLabel, targetIndex }

    const viewportEl = document.getElementById('canvas-viewport');
    const worldEl = document.getElementById('canvas-world');

    /* ---------- Utils ---------- */
    function escapeHtml(s) {
      return String(s).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;');
    }
    function countDataImages(snippet) {
      const m = String(snippet || '').match(/(?:src|href)\s*=\s*["']data:image\//gi);
      return m ? m.length : 0;
    }
    function showToast(msg, ms = 2500) {
      const el = document.getElementById('toast');
      el.textContent = msg;
      el.classList.add('show');
      clearTimeout(showToast._t);
      showToast._t = setTimeout(() => el.classList.remove('show'), ms);
    }
    function loadJson(key, fallback) {
      try {
        const raw = localStorage.getItem(key);
        return raw ? JSON.parse(raw) : fallback;
      } catch (e) { return fallback; }
    }
    function saveJson(key, val) {
      try { localStorage.setItem(key, JSON.stringify(val)); } catch (e) {}
    }

    /* ---------- Camera & Layout ---------- */
    let _camRaf = 0;
    let _layoutSaveTimer = 0;
    let _zoomIdleTimer = 0;
    let _isZooming = false;
    function beginCamZoom() {
      if (_zoomIdleTimer) { clearTimeout(_zoomIdleTimer); _zoomIdleTimer = 0; }
      if (!_isZooming) {
        _isZooming = true;
        document.body.classList.add('is-zooming');
        clearNavPeek(true);
        syncArtboardSmil();
      }
    }
    function scheduleEndZoom(delay = 180) {
      if (_zoomIdleTimer) clearTimeout(_zoomIdleTimer);
      _zoomIdleTimer = setTimeout(() => {
        _zoomIdleTimer = 0;
        if (_camAnim) return;
        _isZooming = false;
        document.body.classList.remove('is-zooming');
        syncArtboardSmil();
      }, delay);
    }
    function markZoomActive() {
      beginCamZoom();
      scheduleEndZoom(160);
    }
    function scheduleSaveLayout() {
      if (_layoutSaveTimer) clearTimeout(_layoutSaveTimer);
      _layoutSaveTimer = setTimeout(() => {
        _layoutSaveTimer = 0;
        saveJson(LAYOUT_KEY, { cam, artboardPos });
      }, 250);
    }
    const CAM_MIN = 0.1, CAM_MAX = 8.0, CAM_STOPS = [0.1, 0.25, 0.5, 1, 2, 4, 8];
    const CAM_RATE = 0.998; // momentum decay per ms (~500ms tau)
    const _reducedMotion = () => window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches;
    const _clamp = (v, a, b) => Math.min(b, Math.max(a, v));
    function _easeOutCubic(t) { return 1 - Math.pow(1 - t, 3); }
    function _easeInOutQuad(t) { return t < 0.5 ? 2 * t * t : 1 - Math.pow(-2 * t + 2, 2) / 2; }
    function clampScale(s) { return _clamp(s, CAM_MIN, CAM_MAX); }
    function rubberScale(z, min = CAM_MIN, max = CAM_MAX, stretch = 1.25) {
      if (_reducedMotion()) return _clamp(z, min, max);
      const band = (o, d) => d * (1 - 1 / (o * 0.55 / d + 1));
      const D = Math.log(stretch), L = Math.log(Math.max(1e-4, z));
      if (L > Math.log(max)) return max * Math.exp(band(L - Math.log(max), D));
      if (L < Math.log(min)) return min / Math.exp(band(Math.log(min) - L, D));
      return z;
    }
    function normalizeWheel(e) {
      const pageH = (typeof viewportEl !== 'undefined' && viewportEl && viewportEl.clientHeight) || window.innerHeight || 800;
      const k = e.deltaMode === 1 ? 16 : (e.deltaMode === 2 ? pageH : 1);
      let dx = e.deltaX * k, dy = e.deltaY * k;
      if (e.shiftKey && !e.ctrlKey && !e.metaKey && Math.abs(dy) >= Math.abs(dx)) { dx = dy; dy = 0; }
      return { dx, dy, pinch: !!(e.ctrlKey || e.metaKey) };
    }
    function nextZoomStop(z, dir) {
      if (dir > 0) return CAM_STOPS.find(s => s > z * 1.02) ?? CAM_STOPS[CAM_STOPS.length - 1];
      for (let i = CAM_STOPS.length - 1; i >= 0; i--) { if (CAM_STOPS[i] < z / 1.02) return CAM_STOPS[i]; }
      return CAM_STOPS[0];
    }
    function getSafeInsets() {
      const tb = document.getElementById('topbar');
      const top = tb ? Math.ceil(tb.getBoundingClientRect().bottom + 14) : 68;
      const left = navOpen ? 238 : 18;
      const right = (drawerOpen || trashDrawerOpen) ? 348 : 18;
      const bottom = 74;
      return { top, right, bottom, left };
    }
    function stopCamAnim() {
      if (_camAnimId) { cancelAnimationFrame(_camAnimId); _camAnimId = 0; }
      const hadAnim = Boolean(_camAnim);
      _camAnim = null;
      if (hadAnim || _isZooming) scheduleEndZoom(180);
    }
    function runCamAnim(stepFn, duration, doneFn) {
      stopCamAnim();
      if (_reducedMotion() || duration <= 0) {
        const fin = stepFn(1, duration);
        cam = { x: fin.x, y: fin.y, scale: fin.scale };
        _rawLogZ = Math.log(cam.scale);
        applyCamera(true);
        if (doneFn) doneFn();
        return;
      }
      const t0 = performance.now();
      _camAnim = { t0, duration, stepFn, doneFn };
      beginCamZoom();
      const tick = (now) => {
        if (!_camAnim) return;
        const elapsed = now - t0;
        const u = _clamp(elapsed / Math.max(1, duration), 0, 1);
        const nxt = stepFn(u, elapsed);
        cam = { x: nxt.x, y: nxt.y, scale: nxt.scale };
        _rawLogZ = Math.log(cam.scale);
        applyCamera(false);
        if (u >= 1) {
          const cb = _camAnim.doneFn;
          _camAnim = null;
          _camAnimId = 0;
          scheduleSaveLayout();
          scheduleEndZoom(180);
          if (cb) cb();
          return;
        }
        _camAnimId = requestAnimationFrame(tick);
      };
      _camAnimId = requestAnimationFrame(tick);
    }
    function buildFlight(from, to, vw, vh) {
      const rho = 1.4;
      const c0x = (vw / 2 - from.x) / from.scale, c0y = (vh / 2 - from.y) / from.scale;
      const c1x = (vw / 2 - to.x) / to.scale, c1y = (vh / 2 - to.y) / to.scale;
      const w0 = vw / from.scale, w1 = vw / to.scale;
      const dx = c1x - c0x, dy = c1y - c0y;
      const d2 = dx * dx + dy * dy, d1 = Math.sqrt(d2), r2 = rho * rho, r4 = r2 * r2;
      let S, at;
      if (d1 < 1e-6 * w0) {
        S = Math.abs(Math.log(w1 / w0)) / rho;
        at = (u) => [c0x + dx * u, c0y + dy * u, w0 * Math.exp(Math.log(w1 / w0) * u)];
      } else {
        const b0 = (w1 * w1 - w0 * w0 + r4 * d2) / (2 * w0 * r2 * d1);
        const b1 = (w1 * w1 - w0 * w0 - r4 * d2) / (2 * w1 * r2 * d1);
        const q0 = Math.log(Math.sqrt(b0 * b0 + 1) - b0);
        const q1 = Math.log(Math.sqrt(b1 * b1 + 1) - b1);
        S = (q1 - q0) / rho;
        at = (u) => {
          const s = u * S, ch = Math.cosh(q0);
          const k = w0 / (r2 * d1) * (ch * Math.tanh(rho * s + q0) - Math.sinh(q0));
          return [c0x + k * dx, c0y + k * dy, w0 * ch / Math.cosh(rho * s + q0)];
        };
      }
      const duration = _clamp(240 + 180 * S, 280, 860);
      return {
        duration,
        step: (u) => {
          if (u >= 1) return { ...to };
          const [cx, cy, ww] = at(_easeInOutQuad(u));
          const z = vw / ww;
          return { x: vw / 2 - cx * z, y: vh / 2 - cy * z, scale: z };
        }
      };
    }
    function flyToCamera(target, customDuration = null) {
      const vw = window.innerWidth, vh = window.innerHeight;
      const to = { x: target.x, y: target.y, scale: clampScale(target.scale) };
      const fl = buildFlight(cam, to, vw, vh);
      runCamAnim(fl.step, customDuration !== null ? customDuration : fl.duration);
    }
    function settleZoomLimits(anchorX = window.innerWidth / 2, anchorY = window.innerHeight / 2) {
      const target = clampScale(cam.scale);
      if (Math.abs(target - cam.scale) < 1e-4) return;
      const from = { ...cam };
      const L0 = Math.log(from.scale), L1 = Math.log(target);
      runCamAnim((u) => {
        const z = Math.exp(L0 + (L1 - L0) * _easeOutCubic(u));
        return { x: anchorX - (anchorX - from.x) * (z / from.scale), y: anchorY - (anchorY - from.y) * (z / from.scale), scale: z };
      }, 280);
    }
    function scheduleSettleLimits(ax, ay) {
      if (_settleTimer) clearTimeout(_settleTimer);
      _settleTimer = setTimeout(() => {
        _settleTimer = 0;
        if (cam.scale < CAM_MIN - 1e-4 || cam.scale > CAM_MAX + 1e-4) settleZoomLimits(ax, ay);
      }, 140);
    }
    function applyCamera(immediateSave = false) {
      closePinClusterMenu();
      if (viewportEl && (viewportEl.scrollTop || viewportEl.scrollLeft)) {
        viewportEl.scrollTop = 0;
        viewportEl.scrollLeft = 0;
      }
      const dpr = window.devicePixelRatio || 1;
      const rx = _isZooming || _camAnim ? cam.x : Math.round(cam.x * dpr) / dpr;
      const ry = _isZooming || _camAnim ? cam.y : Math.round(cam.y * dpr) / dpr;
      worldEl.style.transform = `translate3d(${rx}px, ${ry}px, 0) scale(${cam.scale})`;
      const pct = cam.scale * 100;
      const ro = document.getElementById('zoom-readout');
      if (ro) ro.textContent = (pct < 10 ? pct.toFixed(1) : Math.round(pct)) + '%';
      if (typeof drawMinimap === 'function') drawMinimap();
      if (typeof syncDraftHoverBox === 'function') syncDraftHoverBox();
      if (typeof scheduleSmilViewportSync === 'function') scheduleSmilViewportSync();
      if (immediateSave) {
        if (_layoutSaveTimer) { clearTimeout(_layoutSaveTimer); _layoutSaveTimer = 0; }
        saveJson(LAYOUT_KEY, { cam, artboardPos });
      } else {
        scheduleSaveLayout();
      }
    }
    function scheduleCamera() {
      if (_camRaf) return;
      _camRaf = requestAnimationFrame(() => {
        _camRaf = 0;
        applyCamera(false);
      });
    }
    function zoomAt(clientX, clientY, factor, useRubber = false) {
      stopCamAnim();
      const prev = cam.scale;
      const targetRaw = prev * factor;
      const next = useRubber ? rubberScale(targetRaw) : clampScale(targetRaw);
      if (Math.abs(next - prev) < 0.0005) return;
      const wx = (clientX - cam.x) / prev;
      const wy = (clientY - cam.y) / prev;
      cam.scale = next;
      cam.x = clientX - wx * next;
      cam.y = clientY - wy * next;
      _rawLogZ = Math.log(next);
      markZoomActive();
      scheduleCamera();
      if (useRubber && (next < CAM_MIN || next > CAM_MAX)) scheduleSettleLimits(clientX, clientY);
    }
    function zoomBy(factor) {
      zoomAt(window.innerWidth / 2, window.innerHeight / 2, factor, false);
    }
    function zoomToPreset(targetZ, ax = window.innerWidth / 2, ay = window.innerHeight / 2) {
      const from = { ...cam };
      const L0 = Math.log(from.scale), L1 = Math.log(clampScale(targetZ));
      runCamAnim((u) => {
        const z = Math.exp(L0 + (L1 - L0) * _easeOutCubic(u));
        return { x: ax - (ax - from.x) * (z / from.scale), y: ay - (ay - from.y) * (z / from.scale), scale: z };
      }, 200);
    }
    function zoomStep(dir) {
      zoomToPreset(nextZoomStop(cam.scale, dir));
    }
    function computeReleaseVelocity(samples, now) {
      const s = samples.filter(p => now - p[0] <= 100);
      if (s.length < 2 || now - s[s.length - 1][0] > 40) return [0, 0];
      const n = s.length;
      const mt = s.reduce((a, p) => a + p[0], 0) / n;
      const mx = s.reduce((a, p) => a + p[1], 0) / n;
      const my = s.reduce((a, p) => a + p[2], 0) / n;
      let tt = 0, tx = 0, ty = 0;
      for (const [t, x, y] of s) { tt += (t - mt) ** 2; tx += (t - mt) * (x - mx); ty += (t - mt) * (y - my); }
      if (!tt) return [0, 0];
      let vx = tx / tt, vy = ty / tt;
      const sp = Math.hypot(vx, vy), cap = 4.5;
      if (sp > cap) { vx = vx / sp * cap; vy = vy / sp * cap; }
      return [vx, vy];
    }
    function startMomentum(vx, vy) {
      const speed = Math.hypot(vx, vy);
      if (speed < 0.08 || _reducedMotion()) return;
      const tau = -1 / Math.log(CAM_RATE);
      const duration = Math.min(1800, tau * Math.log(speed / 0.01));
      const startX = cam.x, startY = cam.y, startZ = cam.scale;
      runCamAnim((_, elapsed) => {
        const k = tau * (1 - Math.exp(-Math.min(elapsed, duration) / tau));
        return { x: startX + vx * k, y: startY + vy * k, scale: startZ };
      }, duration);
    }
    function getVisibleArtboardBoxes(capHeight = true) {
      const boxes = [];
      variants.forEach((_, idx) => {
        const el = document.getElementById('artboard-' + idx);
        if (!el || el.classList.contains('hidden-by-filter')) return;
        const p = artboardPos[idx] || { x: 0, y: 0 };
        const rawH = el.offsetHeight || 600;
        boxes.push({
          idx,
          x: p.x,
          y: p.y,
          w: el.offsetWidth || currentVp,
          h: capHeight ? Math.min(rawH, 900) : rawH
        });
      });
      return boxes;
    }
    function boxesOverlap(a, b, pad = 8) {
      return a.x < b.x + b.w - pad && a.x + a.w - pad > b.x && a.y < b.y + b.h - pad && a.y + a.h - pad > b.y;
    }
    function hasArtboardOverlap() {
      const boxes = getVisibleArtboardBoxes();
      for (let i = 0; i < boxes.length; i++) {
        for (let j = i + 1; j < boxes.length; j++) {
          if (boxesOverlap(boxes[i], boxes[j], 8)) return true;
        }
      }
      return false;
    }
    function syncOverlapUI() {
      const btn = document.getElementById('avoid-overlap-btn');
      if (btn) {
        btn.classList.toggle('active', autoAvoidOverlap);
        btn.setAttribute('aria-pressed', autoAvoidOverlap ? 'true' : 'false');
        btn.textContent = autoAvoidOverlap ? '防重叠' : '自由叠放';
      }
      const banner = document.getElementById('overlap-banner');
      if (!banner) return;
      const show = !autoAvoidOverlap && hasArtboardOverlap();
      banner.classList.toggle('show', show);
    }
    function applyAvoidOverlap(enabled, savePref = false) {
      autoAvoidOverlap = Boolean(enabled);
      if (savePref) {
        const prefs = loadJson(PREFS_KEY, {});
        saveJson(PREFS_KEY, { ...prefs, autoAvoidOverlap });
      }
      if (autoAvoidOverlap && document.getElementById('artboard-0') && hasArtboardOverlap()) {
        autoArrange(true);
        return;
      }
      syncOverlapUI();
    }
    function toggleAvoidOverlap() {
      const next = !autoAvoidOverlap;
      const hadOverlap = next && hasArtboardOverlap();
      applyAvoidOverlap(next, true);
      if (next) showToast(hadOverlap ? '已开启防重叠，并自动齐排重叠画板' : '已开启防重叠：启动、拖放与切宽度自动避让');
      else showToast('已切到自由叠放：可任意叠放，重叠时仅顶部提示');
    }
    function resolveOverlapFor(targetIdx, gap = 24) {
      const boxes = getVisibleArtboardBoxes();
      const target = boxes.find(b => b.idx === targetIdx);
      if (!target) return false;
      const others = boxes.filter(b => b.idx !== targetIdx);
      if (!others.some(b => boxesOverlap(target, b, 4))) return false;
      const origX = target.x;
      const candidates = [];
      others.forEach(b => {
        if (target.y < b.y + b.h && target.y + target.h > b.y) {
          candidates.push(b.x + b.w + gap, b.x - target.w - gap);
        }
      });
      const clear = candidates.filter(cx => {
        const probe = { ...target, x: cx };
        return !others.some(b => boxesOverlap(probe, b, 4));
      });
      if (!clear.length) return false;
      clear.sort((a, b) => Math.abs(a - origX) - Math.abs(b - origX));
      target.x = clear[0];
      artboardPos[targetIdx] = { x: Math.round(target.x), y: Math.round(target.y) };
      const el = document.getElementById('artboard-' + targetIdx);
      if (el) el.style.transform = `translate(${artboardPos[targetIdx].x}px, ${artboardPos[targetIdx].y}px)`;
      return true;
    }
    function getEffectiveParentKey(v) {
      if (!v) return '';
      const mp = getMeta(v.key).parent;
      if (mp) return mp;
      return (v.patch && v.patch.parentKey) ? v.patch.parentKey : '';
    }
    function isPatchVariant(v) {
      return Boolean(v && v.patch && typeof v.patch === 'object');
    }
    function stripPatchComment(raw) {
      return String(raw || '').replace(/^\s*<!--\s*wxsvg-patch:[\s\S]*?-->\s*/i, '').trim();
    }
    function getPatchModuleList(root) {
      if (!root) return [];
      const isMod = el => {
        const tag = (el.tagName || '').toUpperCase();
        return tag === 'SECTION' || tag === 'SVG';
      };
      const top = Array.from(root.children).filter(isMod);
      if (top.length === 1 && (top[0].tagName || '').toUpperCase() === 'SECTION') {
        const inner = Array.from(top[0].children).filter(isMod);
        if (inner.length >= 2) return inner;
      }
      return top;
    }
    function findVariantIdxByKey(key) {
      if (!key) return -1;
      return variants.findIndex(v => v.key === key || v.file === key);
    }
    function getActivePreviewForParent(parentKey) {
      const pv = activePatchPreviews[parentKey];
      if (!pv) return null;
      const pIdx = findVariantIdxByKey(pv.patchKey);
      if (pIdx < 0) {
        delete activePatchPreviews[parentKey];
        return null;
      }
      return { ...pv, patchIdx: pIdx };
    }
    function togglePatchPreview(patchIdx) {
      const pv = variants[patchIdx];
      if (!isPatchVariant(pv)) return;
      const parentKey = pv.patch.parentKey || '';
      const parentIdx = findVariantIdxByKey(parentKey);
      if (parentIdx < 0) {
        showToast('未在当前画布找到对应的原稿文件');
        return;
      }
      const cur = activePatchPreviews[parentKey];
      if (cur && cur.patchKey === pv.key) {
        delete activePatchPreviews[parentKey];
        renderArtboardBar(parentIdx);
        renderArtboardBar(patchIdx);
        mountVariant(parentIdx);
        showToast('已退出临时预览，原稿已复原');
        return;
      }
      const tIdx = Number(pv.patch.targetIndex || 0);
      const pDoc = new DOMParser().parseFromString(variants[parentIdx].snippet, 'text/html');
      const pModules = getPatchModuleList(pDoc.body);
      if (!pModules[tIdx]) {
        showToast(`未能在原稿定位目标模块（索引 ${tIdx}，共识别 ${pModules.length} 个模块）`, 3600);
        return;
      }
      activePatchPreviews[parentKey] = {
        patchKey: pv.key,
        patchLabel: pv.label,
        targetIndex: tIdx
      };
      renderArtboardBar(parentIdx);
      variants.forEach((ov, i) => { if (isPatchVariant(ov) && ov.patch.parentKey === parentKey) renderArtboardBar(i); });
      mountVariant(parentIdx);
      showToast(`已在原稿临时套用「${pv.label}」（未写盘）`);
    }
    function clearPatchPreview(parentKey) {
      const parentIdx = findVariantIdxByKey(parentKey);
      if (!activePatchPreviews[parentKey]) return;
      delete activePatchPreviews[parentKey];
      if (parentIdx >= 0) {
        renderArtboardBar(parentIdx);
        mountVariant(parentIdx);
      }
      variants.forEach((ov, i) => { if (isPatchVariant(ov) && ov.patch.parentKey === parentKey) renderArtboardBar(i); });
      showToast('已退出临时预览，原稿已复原');
    }
    async function mergePatchVariant(patchIdx, forceOverwrite = false) {
      const pv = variants[patchIdx];
      if (!isPatchVariant(pv)) return;
      if (!SERVER_CFG.enabled) {
        showToast('离线单文件无法写回原稿，请使用 --serve 实时模式执行「采纳并合并」', 3500);
        return;
      }
      const parentIdx = findVariantIdxByKey(pv.patch.parentKey || '');
      const parentLabel = parentIdx >= 0 ? variants[parentIdx].label : (pv.patch.parent || '原稿');
      const targetDesc = pv.patch.targetLabel || `第 ${(Number(pv.patch.targetIndex || 0) + 1)} 模块`;
      const siblingCount = variants.filter(ov =>
        isPatchVariant(ov) && ov.patch.parentKey === pv.patch.parentKey &&
        Number(ov.patch.targetIndex || 0) === Number(pv.patch.targetIndex || 0)
      ).length;
      if (!forceOverwrite) {
        const msg = `将局部方案「${pv.label}」合并回「${parentLabel}」的【${targetDesc}】？\n`
          + `• 自动为原稿创建 .bak 备份\n`
          + `• 合并后把此局部模块的 ${siblingCount} 个碎片卡移入回收站（可随时还原）`;
        if (!window.confirm(msg)) return;
      }
      try {
        const resp = await fetch('/api/merge-patch', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({
            key: pv.key,
            trashSiblings: true,
            force: Boolean(forceOverwrite),
            expectedRevision: stateRevision
          })
        });
        const res = await resp.json();
        if (resp.status === 409 && res.error === 'target_conflict') {
          if (window.confirm(`冲突提醒：${res.message || '原稿对应模块已被修改'}。\n仍要强制用「${pv.label}」覆盖该模块吗？（会自动备份 .bak）`)) {
            return mergePatchVariant(patchIdx, true);
          }
          return;
        }
        if (resp.status === 409) {
          if (res.state) applyServerSnapshot(res.state, res.revision);
          showToast('状态已被其他窗口更新，请重试', 3200);
          return;
        }
        if (!resp.ok || !res.ok) throw new Error(res.error || '合并失败');
        if (pv.patch.parentKey) delete activePatchPreviews[pv.patch.parentKey];
        if (Array.isArray(res.trash)) {
          trashItems = res.trash;
          updateTrashBadge(trashItems.length);
        }
        applyRemovedKeysLocally(res.trashedKeys || [], res.variants, res.state, res.version, res.parentKey ? [res.parentKey] : []);
        if (trashDrawerOpen) renderTrashDrawer();
        showToast(`已将「${pv.label}」合并回「${parentLabel}」，并归档 ${res.trashedKeys ? res.trashedKeys.length : 1} 张碎片卡（备份：${res.backup || '.bak'}）`, 4200);
      } catch (err) {
        showToast('合并失败：' + err.message, 3800);
      }
    }
    function autoArrange(fitAfter = false) {
      const gap = 64;
      const patchByParent = {};
      const fullList = [];
      variants.forEach((v, idx) => {
        if (isPatchVariant(v) && findVariantIdxByKey(v.patch.parentKey) >= 0) {
          const pk = v.patch.parentKey;
          if (!patchByParent[pk]) patchByParent[pk] = [];
          patchByParent[pk].push(idx);
        } else {
          fullList.push(idx);
        }
      });
      let cursorX = 0;
      fullList.forEach(idx => {
        const v = variants[idx];
        artboardPos[idx] = { x: cursorX, y: 0 };
        const el = document.getElementById('artboard-' + idx);
        if (el) el.style.transform = `translate(${artboardPos[idx].x}px, ${artboardPos[idx].y}px)`;
        if (SERVER_CFG.enabled && getMeta(v.key).pos) persistMetaPatch(v.key, { pos: null });
        cursorX += currentVp + gap;
        const patches = patchByParent[v.key] || [];
        if (patches.length) {
          let py = 0;
          patches.forEach(pIdx => {
            const pv = variants[pIdx];
            artboardPos[pIdx] = { x: cursorX, y: py };
            const pEl = document.getElementById('artboard-' + pIdx);
            if (pEl) pEl.style.transform = `translate(${artboardPos[pIdx].x}px, ${artboardPos[pIdx].y}px)`;
            if (SERVER_CFG.enabled && getMeta(pv.key).pos) persistMetaPatch(pv.key, { pos: null });
            py += Math.max(220, (pEl ? pEl.offsetHeight : 240) + 28);
          });
          cursorX += currentVp + gap;
        }
      });
      renderLineageEdges();
      syncOverlapUI();
      layoutMinimap();
      if (fitAfter) fitAll();
      else applyCamera(true);
    }
    function fitAll(animate = true) {
      const boxes = getVisibleArtboardBoxes();
      if (!boxes.length) return;
      let minX = Infinity, minY = Infinity, maxX = -Infinity, maxY = -Infinity;
      boxes.forEach(b => {
        minX = Math.min(minX, b.x);
        minY = Math.min(minY, b.y);
        maxX = Math.max(maxX, b.x + b.w);
        maxY = Math.max(maxY, b.y + b.h);
      });
      const ins = getSafeInsets();
      const pad = 36;
      const aw = Math.max(200, window.innerWidth - ins.left - ins.right);
      const ah = Math.max(200, window.innerHeight - ins.top - ins.bottom);
      const bw = Math.max(1, maxX - minX);
      const bh = Math.max(1, maxY - minY);
      const scale = clampScale(Math.min((aw - pad * 2) / bw, (ah - pad * 2) / bh, 1));
      const target = {
        scale,
        x: ins.left + aw / 2 - (minX + bw / 2) * scale,
        y: ins.top + ah / 2 - (minY + bh / 2) * scale
      };
      if (animate && document.getElementById('artboard-0')) flyToCamera(target);
      else { stopCamAnim(); cam = target; _rawLogZ = Math.log(scale); applyCamera(true); }
    }
    function focusArtboard(idx, targetYPct = null) {
      if (idx < 0 || idx >= variants.length) return;
      selectArtboard(idx);
      const p = artboardPos[idx] || { x: 0, y: 0 };
      const el = document.getElementById('artboard-' + idx);
      const w = el ? el.offsetWidth : currentVp;
      const phone = document.getElementById('phone-' + idx);
      const phoneH = phone ? phone.offsetHeight : 600;
      const headH = el ? el.offsetHeight - phoneH : 44;
      const ins = getSafeInsets();
      const aw = Math.max(200, window.innerWidth - ins.left - ins.right);
      const ah = Math.max(200, window.innerHeight - ins.top - ins.bottom);
      const targetScale = clampScale(targetYPct !== null ? Math.max(0.9, Math.min(cam.scale, 1.3)) : Math.min((aw - 72) / Math.max(1, w), (ah - 64) / Math.max(1, Math.min(phoneH + headH, 860)), 1.0));
      const worldX = p.x + w / 2;
      const worldY = p.y + (targetYPct !== null ? headH + (phoneH * targetYPct / 100) : Math.min(340, (phoneH + headH) / 2));
      flyToCamera({
        scale: targetScale,
        x: ins.left + aw / 2 - worldX * targetScale,
        y: ins.top + ah / 2 - worldY * targetScale
      });
    }
    function selectArtboard(idx) {
      const changed = selectedVariantIdx !== idx;
      selectedVariantIdx = idx;
      if (changed || !document.querySelector('.artboard.selected')) {
        document.querySelectorAll('.artboard').forEach((el, i) => el.classList.toggle('selected', i === idx));
        document.querySelectorAll('.nav-item').forEach(btn => btn.classList.toggle('active', Number(btn.dataset.idx) === idx));
        if (typeof syncMinimapSelection === 'function') syncMinimapSelection();
        else if (typeof drawMinimap === 'function') drawMinimap();
      }
      if (changed) syncArtboardSmil();
    }

    /* ---------- Device Presets / Chrome / Fold Guide / Real-Device Modal ---------- */
    const DEVICE_PRESETS = [
      { id: '320x568', short: '320·SE1', label: 'SE1 320×568', w: 320, h: 568, statusH: 20, navH: 44, actH: 50, homeH: 0, cutout: 'none', classic: true },
      { id: '375x667', short: '375·SE2', label: 'SE2/3 375×667', w: 375, h: 667, statusH: 20, navH: 44, actH: 50, homeH: 0, cutout: 'none', classic: true },
      { id: '375x812', short: '375·X', label: 'X/mini 375×812', w: 375, h: 812, statusH: 44, navH: 44, actH: 50, homeH: 34, cutout: 'notch', classic: false },
      { id: '390x844', short: '390·14', label: '12/13/14 390×844', w: 390, h: 844, statusH: 47, navH: 44, actH: 50, homeH: 34, cutout: 'notch', classic: false },
      { id: '430x932', short: '430·Max', label: 'Pro Max 430×932', w: 430, h: 932, statusH: 59, navH: 44, actH: 50, homeH: 34, cutout: 'island', classic: false },
      { id: '677', short: '677·PC', label: 'PC/Mac 微信 677', w: 677, h: 0, statusH: 0, navH: 0, actH: 0, homeH: 0, cutout: 'none', classic: false }
    ];
    function getDevicePreset(id) {
      return DEVICE_PRESETS.find(p => p.id === id) || DEVICE_PRESETS[2];
    }
    function getPresetUsableH(p) {
      if (!p || !p.h) return 0;
      return Math.max(0, p.h - p.statusH - p.navH - p.actH - p.homeH);
    }
    function saveDevicePrefs() {
      const prefs = loadJson(PREFS_KEY, {});
      saveJson(PREFS_KEY, {
        ...prefs,
        viewport: currentVp,
        devicePreset: devicePresetId,
        focusChromeOn,
        articlePadMode,
        showFoldGuide,
        focusFitScale,
        focusGrabMode
      });
    }
    function isFocusGrabActive() {
      if (focusGrabMode === 'on') return true;
      if (focusGrabMode === 'off') return false;
      return getDevicePreset(devicePresetId).h > 0;
    }
    function applyArticlePadUI() {
      const pad = articlePadMode === 0 ? 0 : 16;
      articlePadMode = pad;
      document.documentElement.style.setProperty('--article-pad-x', pad + 'px');
      const mBtn = document.getElementById('article-pad-btn');
      if (mBtn) mBtn.textContent = pad === 0 ? '左右留白: 通栏 0px' : '左右留白: 16px';
      const fBtn = document.getElementById('focus-pad-btn');
      if (fBtn) {
        fBtn.textContent = pad === 0 ? '留白: 0px' : '留白: 16px';
        fBtn.classList.toggle('is-on', pad === 16);
      }
    }
    function renderFocusPresetStrip() {
      const seg = document.getElementById('focus-preset-seg');
      if (!seg) return;
      seg.innerHTML = DEVICE_PRESETS.map(p =>
        `<button type="button" data-preset="${p.id}" class="${p.id === devicePresetId ? 'active' : ''}" onclick="setDevicePreset('${p.id}')" title="${escapeHtml(p.label)}">${escapeHtml(p.short)}</button>`
      ).join('');
    }
    function syncFocusChromeUI() {
      const p = getDevicePreset(devicePresetId);
      const phone = document.getElementById('focus-phone');
      const wrap = document.getElementById('focus-phone-wrap');
      const shell = document.getElementById('focus-scale-shell');
      const statusBar = document.getElementById('wx-status-bar');
      const cutout = document.getElementById('wx-cutout');
      const homeBar = document.getElementById('wx-home-bar');
      const homePill = document.getElementById('wx-home-pill');
      const chromeBtn = document.getElementById('focus-chrome-btn');
      const foldBtn = document.getElementById('focus-fold-btn');
      const fitBtn = document.getElementById('focus-fit-btn');
      const mFoldBtn = document.getElementById('fold-guide-btn');
      const metrics = document.getElementById('focus-metrics');
      const scrollArea = document.getElementById('focus-scroll-area');
      const hasMobileH = p.h > 0;
      const useChrome = hasMobileH && focusChromeOn;
      const usableH = getPresetUsableH(p);
      const innerW = Math.max(0, p.w - (articlePadMode === 0 ? 0 : 32));
      if (phone) {
        phone.classList.toggle('has-wx-chrome', useChrome);
        phone.classList.toggle('is-classic-se', useChrome && p.classic);
        phone.style.height = useChrome ? (p.h + 'px') : '';
      }
      if (statusBar) statusBar.style.height = (useChrome ? p.statusH : 0) + 'px';
      if (cutout) {
        cutout.className = 'wx-cutout';
        if (useChrome && (p.cutout === 'notch' || p.cutout === 'island')) {
          cutout.classList.add(p.cutout);
          cutout.style.display = 'block';
        } else {
          cutout.style.display = 'none';
        }
      }
      if (homeBar) homeBar.style.height = (useChrome ? p.homeH : 0) + 'px';
      if (homePill) homePill.style.display = (useChrome && p.homeH > 0) ? 'block' : 'none';
      if (chromeBtn) {
        chromeBtn.disabled = !hasMobileH;
        chromeBtn.textContent = hasMobileH ? (focusChromeOn ? '上下栏: 开' : '上下栏: 关') : '上下栏: PC无';
        chromeBtn.classList.toggle('is-on', useChrome);
      }
      if (foldBtn) {
        foldBtn.textContent = showFoldGuide ? '参考线: 开' : '参考线: 关';
        foldBtn.classList.toggle('is-on', showFoldGuide);
      }
      if (mFoldBtn) mFoldBtn.textContent = showFoldGuide ? '一屏参考线: 开 (G)' : '一屏参考线: 关 (G)';
      if (fitBtn) {
        fitBtn.disabled = !useChrome;
        fitBtn.textContent = focusFitScale ? '适屏: 开' : '适屏: 关';
        fitBtn.classList.toggle('is-on', useChrome && focusFitScale);
      }
      const grabBtn = document.getElementById('focus-grab-btn');
      const grabOn = isFocusGrabActive();
      if (grabBtn) {
        grabBtn.textContent = grabOn ? '抓手: 开' : '抓手: 关';
        grabBtn.classList.toggle('is-on', grabOn);
        grabBtn.title = focusGrabMode === 'auto'
          ? (grabOn ? '手机预设默认开启抓手滑屏（按住 Alt 可临时选字）' : 'PC 宽度默认关闭抓手以方便选字（点击可开启）')
          : (grabOn ? '已手动开启抓手滑屏（按住 Alt 可临时选字）' : '已关闭抓手，恢复鼠标划选文字');
      }
      if (scrollArea) {
        scrollArea.classList.toggle('is-grab-ready', grabOn);
      }
      if (typeof updateFocusVBar === 'function') updateFocusVBar(false);
      if (metrics) {
        if (hasMobileH) {
          const pct = ((usableH / p.h) * 100).toFixed(1);
          const topTotal = p.statusH + p.navH;
          const botTotal = p.actH + p.homeH;
          metrics.innerHTML = `<span>屏幕 ${p.w}×${p.h} · 正文宽 ${innerW}px · 可视 ${p.w}×${usableH} (${pct}%) · 上${topTotal}/下${botTotal}</span><span class="est-tag">参考估算值</span>`;
        } else {
          metrics.innerHTML = `<span>PC/Mac 微信 · 宽 ${p.w}px · 正文宽 ${innerW}px · 无上下栏占位</span>`;
        }
      }
      renderFocusPresetStrip();
      applyFocusFitScale();
      if (scrollArea && !useChrome) {
        const navTitle = document.getElementById('wx-nav-title');
        if (navTitle) navTitle.classList.remove('show');
      }
      syncFocusNavTitle();
      renderFoldGuides();
    }
    function applyFocusFitScale() {
      const wrap = document.getElementById('focus-phone-wrap');
      const shell = document.getElementById('focus-scale-shell');
      const body = document.getElementById('focus-body');
      const p = getDevicePreset(devicePresetId);
      if (!wrap || !shell || !body) return;
      if (focusIdx < 0 || !focusFitScale || !focusChromeOn || !p.h) {
        wrap.classList.remove('is-fit-scale');
        wrap.style.transform = '';
        wrap.dataset.fitScale = '1';
        shell.style.height = '';
        return;
      }
      const availH = Math.max(240, body.clientHeight - 48);
      const availW = Math.max(200, body.clientWidth - 48);
      const scale = Math.min(1, availH / (p.h + 16), availW / (p.w + 16));
      if (scale < 0.995) {
        wrap.classList.add('is-fit-scale');
        wrap.style.transform = `scale(${scale.toFixed(4)})`;
        wrap.dataset.fitScale = String(scale);
        shell.style.height = Math.ceil((p.h + 16) * scale) + 'px';
      } else {
        wrap.classList.remove('is-fit-scale');
        wrap.style.transform = '';
        wrap.dataset.fitScale = '1';
        shell.style.height = '';
      }
    }
    function syncFocusNavTitle() {
      const navTitle = document.getElementById('wx-nav-title');
      const scroller = document.getElementById('focus-scroll-area');
      const head = document.getElementById('focus-wechat-head');
      const p = getDevicePreset(devicePresetId);
      if (!navTitle || !scroller || !head || !p.h || !focusChromeOn) {
        if (navTitle) navTitle.classList.remove('show');
        return;
      }
      navTitle.textContent = TITLE;
      navTitle.classList.toggle('show', scroller.scrollTop > Math.max(24, head.offsetHeight - 16));
    }
    function renderFoldGuides() {
      const p = getDevicePreset(devicePresetId);
      const usableH = getPresetUsableH(p);
      const show = showFoldGuide && usableH > 0;
      document.querySelectorAll('.wx-fold-layer').forEach(layer => {
        if (!show) {
          layer.innerHTML = '';
          return;
        }
        const isFocus = layer.id === 'focus-fold-layer';
        const labelPrefix = isFocus && focusChromeOn ? '一屏可视线' : '首屏参考线';
        const tag = `${labelPrefix} · ${p.w}×${usableH}px（估算）`;
        layer.innerHTML = `<div class="wx-fold-line" style="top:${usableH}px;"><span class="wx-fold-tag">${escapeHtml(tag)}</span></div>`;
      });
      if (!show) hideRatioBadge();
    }
    function hideRatioBadge() {
      const hl = document.getElementById('wx-ratio-hl');
      const bd = document.getElementById('wx-ratio-badge');
      if (hl) hl.classList.remove('show', 'is-over');
      if (bd) bd.classList.remove('show', 'is-over');
    }
    function findRatioModule(target) {
      if (!target || !target.closest) return null;
      const stage = target.closest('.stage-host');
      if (!stage) return null;
      let kids = Array.from(stage.children).filter(el => {
        const tn = el.tagName;
        return (tn === 'SECTION' || tn === 'SVG' || tn === 'svg') && el.getBoundingClientRect().height > 12;
      });
      if (kids.length === 1 && kids[0].tagName === 'SECTION') {
        const inner = Array.from(kids[0].children).filter(el => {
          const tn = el.tagName;
          return (tn === 'SECTION' || tn === 'SVG' || tn === 'svg') && el.getBoundingClientRect().height > 12;
        });
        if (inner.length > 1) kids = inner;
      }
      let el = target;
      while (el && el !== stage) {
        if (kids.includes(el)) return el;
        el = el.parentElement;
      }
      return null;
    }
    function updateRatioBadgeForEvent(ev) {
      if (_hScrollDrag && _hScrollDrag.moved) { hideRatioBadge(); return; }
      const p = getDevicePreset(devicePresetId);
      const usableH = getPresetUsableH(p);
      if (!showFoldGuide || !usableH) { hideRatioBadge(); return; }
      if (ev.target && ev.target.closest && ev.target.closest('#mobile-modal, .topbar, .nav-panel, .minimap, .popover')) {
        hideRatioBadge();
        return;
      }
      const mod = findRatioModule(ev.target);
      if (!mod) { hideRatioBadge(); return; }
      const rect = mod.getBoundingClientRect();
      if (rect.width < 8 || rect.height < 8) { hideRatioBadge(); return; }
      const inFocus = !!mod.closest('#focus-overlay');
      let scale = 1;
      if (inFocus) {
        const wrap = document.getElementById('focus-phone-wrap');
        scale = Number(wrap?.dataset?.fitScale || 1) || 1;
      } else {
        scale = cam.scale || 1;
      }
      const realW = Math.round(rect.width / scale);
      const realH = Math.round(rect.height / scale);
      const pct = (realH / usableH) * 100;
      const isOver = pct > 100.5;
      const hl = document.getElementById('wx-ratio-hl');
      const bd = document.getElementById('wx-ratio-badge');
      if (!hl || !bd) return;
      const clipEl = inFocus ? document.getElementById('focus-scroll-area') : null;
      const clipRect = clipEl ? clipEl.getBoundingClientRect() : null;
      const visTop = clipRect ? Math.max(rect.top, clipRect.top) : rect.top;
      const visBot = clipRect ? Math.min(rect.bottom, clipRect.bottom) : rect.bottom;
      if (visBot - visTop < 6) { hideRatioBadge(); return; }
      hl.style.left = Math.round(rect.left) + 'px';
      hl.style.top = Math.round(visTop) + 'px';
      hl.style.width = Math.round(rect.width) + 'px';
      hl.style.height = Math.round(visBot - visTop) + 'px';
      hl.classList.toggle('is-over', isOver);
      hl.classList.add('show');
      bd.textContent = `${realW}×${realH}px · 占一屏 ${pct.toFixed(0)}%${isOver ? '（超一屏）' : ''}`;
      bd.classList.toggle('is-over', isOver);
      bd.classList.add('show');
      const bw = bd.offsetWidth || 160;
      const minTop = clipRect ? Math.max(8, clipRect.top + 6) : 8;
      const left = Math.max(8, Math.min(window.innerWidth - bw - 8, rect.right - bw));
      const top = Math.max(minTop, visTop >= minTop + 28 ? visTop - 26 : visTop + 6);
      bd.style.left = Math.round(left) + 'px';
      bd.style.top = Math.round(top) + 'px';
    }
    function reflowArtboardsForWidth(oldVp, newVp) {
      if (!oldVp || !newVp || oldVp === newVp || !autoAvoidOverlap) return false;
      const items = [];
      variants.forEach((v, idx) => {
        const el = document.getElementById('artboard-' + idx);
        if (!el || el.classList.contains('hidden-by-filter')) return;
        const p = artboardPos[idx] || { x: 0, y: 0 };
        items.push({ idx, el, x: p.x, y: p.y, h: el.offsetHeight || 480 });
      });
      if (items.length < 2) return false;
      items.sort((a, b) => a.x - b.x || a.y - b.y);
      const cols = [];
      items.forEach(it => {
        const last = cols[cols.length - 1];
        if (last && Math.abs(it.x - last.anchorX) <= 24) {
          last.items.push(it);
        } else {
          cols.push({ anchorX: it.x, newX: it.x, items: [it] });
        }
      });
      if (cols.length < 2) return false;
      let moved = false;
      for (let i = 1; i < cols.length; i++) {
        const prev = cols[i - 1];
        const col = cols[i];
        const gap = col.anchorX - (prev.anchorX + oldVp);
        const yOverlap = col.items.some(a => prev.items.some(b => a.y < b.y + b.h + 12 && a.y + a.h + 12 > b.y));
        const targetGap = gap < -12 ? (yOverlap ? 64 : gap) : gap;
        const nextX = Math.round(prev.newX + newVp + targetGap);
        col.newX = nextX;
        const shiftX = nextX - col.anchorX;
        if (Math.abs(shiftX) < 0.5) continue;
        col.items.forEach(it => {
          const nx = Math.round(it.x + shiftX);
          if (nx !== artboardPos[it.idx].x) {
            artboardPos[it.idx] = { x: nx, y: it.y };
            it.el.style.transform = `translate(${nx}px, ${it.y}px)`;
            moved = true;
          }
        });
      }
      return moved;
    }
    function setDevicePreset(id) {
      const p = getDevicePreset(id);
      const prevVp = currentVp;
      devicePresetId = p.id;
      currentVp = p.w;
      document.documentElement.style.setProperty('--vp-width', currentVp + 'px');
      document.querySelectorAll('.seg button[data-vp]').forEach(b => {
        b.classList.toggle('active', Number(b.dataset.vp) === currentVp);
      });
      applyArticlePadUI();
      syncFocusChromeUI();
      saveDevicePrefs();
      if (document.getElementById('artboard-0')) {
        const moved = reflowArtboardsForWidth(prevVp, currentVp);
        if (moved) scheduleSaveLayout();
        requestAnimationFrame(() => {
          syncOverlapUI();
          renderLineageEdges();
          renderPins();
          layoutMinimap();
          const boxes = getVisibleArtboardBoxes();
          if (boxes.length) {
            const vw = window.innerWidth, vh = window.innerHeight;
            const anyInView = boxes.some(b => {
              const sx = b.x * cam.scale + cam.x, sy = b.y * cam.scale + cam.y;
              return sx + b.w * cam.scale > 40 && sx < vw - 40 && sy + b.h * cam.scale > 60 && sy < vh - 40;
            });
            if (!anyInView) fitAll();
          }
        });
      }
    }
    function setViewport(px) {
      const n = Number(px);
      if (n === 320) return setDevicePreset('320x568');
      if (n === 375) {
        return setDevicePreset(devicePresetId === '375x667' ? '375x667' : '375x812');
      }
      if (n === 390 || n === 393) return setDevicePreset('390x844');
      if (n === 430) return setDevicePreset('430x932');
      if (n === 677) return setDevicePreset('677');
      return setDevicePreset('375x812');
    }
    function toggleFocusChrome() {
      focusChromeOn = !focusChromeOn;
      syncFocusChromeUI();
      saveDevicePrefs();
    }
    function toggleArticlePad() {
      articlePadMode = articlePadMode === 0 ? 16 : 0;
      applyArticlePadUI();
      syncFocusChromeUI();
      saveDevicePrefs();
      if (document.getElementById('artboard-0')) {
        requestAnimationFrame(() => {
          renderLineageEdges();
          renderPins();
          scheduleLayoutMinimap();
        });
      }
    }
    function toggleFoldGuide() {
      showFoldGuide = !showFoldGuide;
      syncFocusChromeUI();
      saveDevicePrefs();
      showToast(showFoldGuide ? '已开启一屏参考线与模块占比（悬停模块查看）' : '已关闭一屏参考线', 1800);
    }
    function toggleFocusFitScale() {
      focusFitScale = !focusFitScale;
      syncFocusChromeUI();
      saveDevicePrefs();
    }
    function toggleFocusGrab() {
      const next = !isFocusGrabActive();
      focusGrabMode = next ? 'on' : 'off';
      if (!next && typeof stopFocusVMomentum === 'function') stopFocusVMomentum();
      syncFocusChromeUI();
      saveDevicePrefs();
      showToast(next ? '抓手已开启：按住拖动滑屏，按住 Alt 临时选字' : '抓手已关闭：可正常划选复制文字', 1900);
    }

    /* ---------- Real-Device LAN Preview Modal ---------- */
    function renderMobileModalState(data) {
      const qrBox = document.getElementById('mobile-qr-box');
      const ipSel = document.getElementById('mobile-ip-select');
      const urlInput = document.getElementById('mobile-url-input');
      const devBox = document.getElementById('mobile-device-box');
      const stopBtn = document.getElementById('mobile-stop-btn');
      if (!qrBox || !ipSel || !urlInput || !devBox) return;
      if (!data || !data.running) {
        qrBox.innerHTML = '<span style="font-size:12px;color:#666;text-align:center;">已停止共享<br/>点击「重新开启」再扫码</span>';
        urlInput.value = '';
        devBox.classList.remove('connected');
        devBox.innerHTML = '<span class="status-dot"></span>临时局域网服务未运行';
        if (stopBtn) stopBtn.textContent = '重新开启';
        return;
      }
      if (data.qrSvg) qrBox.innerHTML = data.qrSvg;
      else qrBox.innerHTML = '<span style="font-size:12px;color:#C53030;">URL 过长无法生成二维码</span>';
      const ips = Array.isArray(data.ips) ? data.ips : [];
      ipSel.innerHTML = ips.length
        ? ips.map(ip => `<option value="${escapeHtml(ip)}"${ip === data.selectedIp ? ' selected' : ''}>${escapeHtml(ip)}</option>`).join('')
        : '<option value="127.0.0.1">未检测到局域网 IP（仅本机）</option>';
      urlInput.value = data.url || '';
      if (stopBtn) stopBtn.textContent = '停止共享';
      const d = data.lastDevice;
      if (d && d.vw && d.vh) {
        const wxTag = d.isWeChat ? '微信内置浏览器' : '系统浏览器';
        const dprTxt = d.dpr ? ` · DPR ${d.dpr}` : '';
        const safeTxt = `安全区 上${d.top || 0} / 下${d.bot || 0}`;
        const t = d.updatedAt ? new Date(d.updatedAt).toLocaleTimeString() : '';
        devBox.classList.add('connected');
        devBox.innerHTML = `<span class="status-dot"></span><strong>已收到真机读数</strong>（${escapeHtml(wxTag)}）<br/>可视区 <strong>${d.vw}×${d.vh}px</strong>${dprTxt} · ${safeTxt}${t ? ' · ' + escapeHtml(t) : ''}`;
      } else {
        devBox.classList.remove('connected');
        devBox.innerHTML = '<span class="status-dot"></span>等待手机扫码访问…（手机与电脑需在同一 Wi-Fi）';
      }
    }
    async function startOrRefreshMobile(ipOverride) {
      if (!SERVER_CFG || !SERVER_CFG.enabled) {
        showToast('离线单文件模式不支持启动局域网服务，请使用 --serve 启动', 2800);
        return;
      }
      const idx = focusIdx >= 0 ? focusIdx : selectedVariantIdx;
      const payload = { idx, pad: articlePadMode };
      if (ipOverride) payload.ip = ipOverride;
      try {
        const resp = await fetch('/api/mobile/start', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify(payload)
        });
        const data = await resp.json();
        if (data.ok) renderMobileModalState(data);
        else showToast('启动真机预览失败: ' + (data.error || resp.status), 2600);
      } catch (err) {
        showToast('启动真机预览失败', 2400);
      }
    }
    async function pollMobileStatus() {
      if (!_mobileModalOpen || !SERVER_CFG || !SERVER_CFG.enabled) return;
      try {
        const idx = focusIdx >= 0 ? focusIdx : selectedVariantIdx;
        const resp = await fetch(`/api/mobile/status?idx=${idx}&pad=${articlePadMode}`, { cache: 'no-store' });
        const data = await resp.json();
        if (data.ok && _mobileModalOpen) renderMobileModalState(data);
      } catch (err) {}
    }
    function openMobileModal() {
      if (!SERVER_CFG || !SERVER_CFG.enabled) {
        showToast('离线单文件模式不支持真机扫码，请先用 --serve 启动预览服务', 2800);
        return;
      }
      const modal = document.getElementById('mobile-modal');
      if (!modal) return;
      _mobileModalOpen = true;
      modal.classList.add('open');
      startOrRefreshMobile();
      if (_mobilePollTimer) clearInterval(_mobilePollTimer);
      _mobilePollTimer = setInterval(pollMobileStatus, 2000);
    }
    function closeMobileModal() {
      _mobileModalOpen = false;
      const modal = document.getElementById('mobile-modal');
      if (modal) modal.classList.remove('open');
      if (_mobilePollTimer) { clearInterval(_mobilePollTimer); _mobilePollTimer = 0; }
    }
    async function stopMobilePreview() {
      const stopBtn = document.getElementById('mobile-stop-btn');
      if (stopBtn && stopBtn.textContent === '重新开启') {
        startOrRefreshMobile();
        return;
      }
      try {
        const resp = await fetch('/api/mobile/stop', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: '{}' });
        const data = await resp.json();
        renderMobileModalState(data);
        showToast('已停止局域网临时共享', 1800);
      } catch (err) {
        showToast('停止失败', 2000);
      }
    }
    function switchMobileIp(ip) {
      if (!ip) return;
      startOrRefreshMobile(ip);
    }
    async function copyMobileUrl() {
      const inp = document.getElementById('mobile-url-input');
      if (!inp || !inp.value) return;
      try {
        await navigator.clipboard.writeText(inp.value);
        showToast('已复制手机访问地址', 1600);
      } catch (err) {
        inp.select();
        document.execCommand('copy');
        showToast('已复制手机访问地址', 1600);
      }
    }
    function applyDark(dark) {
      document.body.classList.toggle('dark', Boolean(dark));
      const db = document.getElementById('dark-btn');
      if (db) db.textContent = dark ? '切换浅色模式' : '切换深色模式';
    }
    function toggleDark() {
      const next = !document.body.classList.contains('dark');
      applyDark(next);
      const prefs = loadJson(PREFS_KEY, {});
      saveJson(PREFS_KEY, { ...prefs, dark: next });
    }
    function showModeHint(text, ms = 2600) {
      const hp = document.getElementById('hint-pill');
      if (!hp || !text) return;
      hp.textContent = text;
      hp.classList.add('show');
      if (_hintTimer) clearTimeout(_hintTimer);
      _hintTimer = setTimeout(() => hp.classList.remove('show'), ms);
    }
    let filterDecision = '';
    let filterGroup = '';
    let openMoreAccordion = '';
    const DECISION_FILTER_OPTIONS = [
      { value: '', label: '全部状态' },
      { value: 'hide_reject', label: '隐藏已弃用' },
      { value: 'adopt', label: '已采纳' },
      { value: 'keep', label: '保留' },
      { value: 'reject', label: '已弃用' },
      { value: 'undecided', label: '未决定' }
    ];
    const MORE_CHECK_SVG = '<svg class="ab-parent-check" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M3.2 8.4l3 3 6.6-6.6"/></svg>';
    function positionMoreFilterList(trig, list) {
      if (!trig || !list) return;
      const r = trig.getBoundingClientRect();
      const gap = 4;
      const pad = 8;
      const maxH = 240;
      const availBelow = window.innerHeight - r.bottom - gap - pad;
      const availAbove = r.top - gap - pad;
      const openUp = availBelow < 140 && availAbove > availBelow;
      const limitH = Math.max(96, Math.min(maxH, openUp ? availAbove : availBelow));
      list.style.width = Math.round(r.width) + 'px';
      list.style.left = Math.round(Math.max(pad, Math.min(r.left, window.innerWidth - r.width - pad))) + 'px';
      list.style.maxHeight = Math.round(limitH) + 'px';
      if (openUp) {
        list.style.top = 'auto';
        list.style.bottom = Math.round(window.innerHeight - r.top + gap) + 'px';
      } else {
        list.style.bottom = 'auto';
        list.style.top = Math.round(r.bottom + gap) + 'px';
      }
    }
    function syncMoreAccordionUI() {
      const decTrig = document.getElementById('filter-decision-trigger');
      const decList = document.getElementById('filter-decision-list');
      const grpTrig = document.getElementById('filter-group-trigger');
      const grpList = document.getElementById('filter-group-list');
      const decOpen = openMoreAccordion === 'decision';
      const grpOpen = openMoreAccordion === 'group';
      if (decTrig) {
        decTrig.classList.toggle('expanded', decOpen);
        decTrig.setAttribute('aria-expanded', decOpen ? 'true' : 'false');
      }
      if (decList) {
        decList.classList.toggle('open', decOpen);
        if (decOpen) positionMoreFilterList(decTrig, decList);
      }
      if (grpTrig) {
        grpTrig.classList.toggle('expanded', grpOpen);
        grpTrig.setAttribute('aria-expanded', grpOpen ? 'true' : 'false');
      }
      if (grpList) {
        grpList.classList.toggle('open', grpOpen);
        if (grpOpen) positionMoreFilterList(grpTrig, grpList);
      }
    }
    document.getElementById('more-menu')?.addEventListener('scroll', () => {
      if (openMoreAccordion) {
        openMoreAccordion = '';
        syncMoreAccordionUI();
      }
    });
    window.addEventListener('resize', () => {
      if (openMoreAccordion) syncMoreAccordionUI();
    });
    function toggleMoreAccordion(which, ev) {
      if (ev) ev.stopPropagation();
      openMoreAccordion = openMoreAccordion === which ? '' : which;
      syncMoreAccordionUI();
    }
    function renderDecisionFilterUI() {
      const lbl = document.getElementById('filter-decision-label');
      const list = document.getElementById('filter-decision-list');
      const cur = DECISION_FILTER_OPTIONS.find(o => o.value === filterDecision) || DECISION_FILTER_OPTIONS[0];
      if (lbl) lbl.textContent = cur.label;
      if (list) {
        list.innerHTML = DECISION_FILTER_OPTIONS.map(o => {
          const active = o.value === filterDecision;
          return `<button type="button" class="ab-parent-opt${active ? ' active' : ''}" role="option" aria-selected="${active ? 'true' : 'false'}" onclick="selectDecisionFilter('${o.value}', event)"><span class="ab-parent-opt-text"><span class="ab-parent-opt-title">${escapeHtml(o.label)}</span></span>${active ? MORE_CHECK_SVG : ''}</button>`;
        }).join('');
      }
    }
    function selectDecisionFilter(val, ev) {
      if (ev) ev.stopPropagation();
      filterDecision = val || '';
      renderDecisionFilterUI();
      openMoreAccordion = '';
      syncMoreAccordionUI();
      applyFilters();
    }
    function selectGroupFilter(groupIdx, ev) {
      if (ev) ev.stopPropagation();
      const groups = Array.from(new Set(variants.map(v => v.group || '').filter(Boolean))).sort();
      filterGroup = groupIdx >= 0 ? (groups[groupIdx] || '') : '';
      syncGroupFilterOptions();
      openMoreAccordion = '';
      syncMoreAccordionUI();
      applyFilters();
    }
    function toggleMoreMenu(ev) {
      if (ev) ev.stopPropagation();
      const mm = document.getElementById('more-menu');
      const btn = document.getElementById('more-btn');
      if (!mm) return;
      const willOpen = !mm.classList.contains('open');
      if (willOpen && typeof closeAbMenu === 'function') closeAbMenu();
      if (!willOpen) {
        openMoreAccordion = '';
        syncMoreAccordionUI();
      } else {
        renderDecisionFilterUI();
      }
      mm.classList.toggle('open', willOpen);
      if (btn) btn.setAttribute('aria-expanded', willOpen ? 'true' : 'false');
    }
    function closeMoreMenu() {
      const mm = document.getElementById('more-menu');
      const btn = document.getElementById('more-btn');
      if (mm) mm.classList.remove('open');
      if (btn) btn.setAttribute('aria-expanded', 'false');
      if (openMoreAccordion) {
        openMoreAccordion = '';
        syncMoreAccordionUI();
      }
    }
    function canTriggerNavPeek() {
      if (navOpen) return false;
      if (Date.now() < _navPeekCooldownUntil) return false;
      if (dragState || boxDrag || spaceDown || focusIdx >= 0 || _isZooming) return false;
      if (document.body.classList.contains('is-zooming')) return false;
      return true;
    }
    function setNavPeek(next) {
      const show = Boolean(next) && !navOpen;
      if (navPeek === show) return;
      navPeek = show;
      applyNavPanelUI(false);
    }
    function clearNavPeek(closeNow = false) {
      if (_navPeekOpenTimer) { clearTimeout(_navPeekOpenTimer); _navPeekOpenTimer = 0; }
      if (_navPeekCloseTimer) { clearTimeout(_navPeekCloseTimer); _navPeekCloseTimer = 0; }
      if (closeNow && navPeek) setNavPeek(false);
    }
    function scheduleNavPeekOpen() {
      if (_navPeekCloseTimer) { clearTimeout(_navPeekCloseTimer); _navPeekCloseTimer = 0; }
      if (navOpen || navPeek || _navPeekOpenTimer || !canTriggerNavPeek()) return;
      _navPeekOpenTimer = setTimeout(() => {
        _navPeekOpenTimer = 0;
        if (canTriggerNavPeek()) setNavPeek(true);
      }, 160);
    }
    function scheduleNavPeekClose() {
      if (_navPeekOpenTimer) { clearTimeout(_navPeekOpenTimer); _navPeekOpenTimer = 0; }
      if (!navPeek || _navPeekCloseTimer) return;
      _navPeekCloseTimer = setTimeout(() => {
        _navPeekCloseTimer = 0;
        if (!navOpen && navPeek) setNavPeek(false);
      }, 260);
    }
    function applyNavPanelUI(savePref = false) {
      const panel = document.getElementById('nav-panel');
      const btn = document.getElementById('nav-toggle-btn');
      const edge = document.getElementById('nav-edge-zone');
      const pinBtn = document.getElementById('nav-pin-btn');
      if (navOpen && navPeek) navPeek = false;
      const showing = navOpen || navPeek;
      if (panel) {
        panel.classList.toggle('open', navOpen);
        panel.classList.toggle('peek', !navOpen && navPeek);
      }
      if (edge) edge.classList.toggle('peeking', !navOpen && navPeek);
      if (btn) btn.classList.toggle('active', navOpen);
      if (pinBtn) {
        const isPeek = !navOpen && navPeek;
        pinBtn.textContent = isPeek ? '固定' : '收起';
        pinBtn.title = isPeek ? '固定大纲在左侧' : '收起大纲';
      }
      document.body.classList.toggle('has-nav-panel', navOpen);
      if (savePref) {
        const prefs = loadJson(PREFS_KEY, {});
        saveJson(PREFS_KEY, { ...prefs, navOpen });
      }
      if (showing) renderNavPanel();
    }
    function toggleNavPanel(force) {
      clearNavPeek(true);
      navOpen = typeof force === 'boolean' ? force : !navOpen;
      if (!navOpen) _navPeekCooldownUntil = Date.now() + 400;
      applyNavPanelUI(true);
    }
    function onNavPinBtnClick() {
      if (!navOpen && navPeek) {
        toggleNavPanel(true);
        return;
      }
      toggleNavPanel(false);
    }
    function bindNavEdgePeek() {
      const edge = document.getElementById('nav-edge-zone');
      const panel = document.getElementById('nav-panel');
      if (!edge || !panel) return;
      const fineHover = window.matchMedia && window.matchMedia('(hover: hover) and (pointer: fine)').matches;
      edge.addEventListener('click', (e) => {
        e.preventDefault();
        e.stopPropagation();
        toggleNavPanel(true);
      });
      if (!fineHover) return;
      edge.addEventListener('pointerenter', (e) => {
        if (e.pointerType && e.pointerType !== 'mouse') return;
        scheduleNavPeekOpen();
      });
      edge.addEventListener('pointerleave', (e) => {
        if (e.pointerType && e.pointerType !== 'mouse') return;
        scheduleNavPeekClose();
      });
      panel.addEventListener('pointerenter', (e) => {
        if (e.pointerType && e.pointerType !== 'mouse') return;
        if (_navPeekCloseTimer) { clearTimeout(_navPeekCloseTimer); _navPeekCloseTimer = 0; }
      });
      panel.addEventListener('pointerleave', (e) => {
        if (e.pointerType && e.pointerType !== 'mouse') return;
        if (navPeek) scheduleNavPeekClose();
      });
    }
    function syncMinimapFitBtn() {
      const btn = document.getElementById('minimap-fit-btn');
      if (!btn) return;
      const tip = minimapAutoFit
        ? '当前：自适应比例（点此固定 172×106）'
        : '当前：固定 172×106（点此自适应比例）';
      btn.classList.toggle('active', minimapAutoFit);
      btn.setAttribute('aria-pressed', minimapAutoFit ? 'true' : 'false');
      btn.removeAttribute('title');
      btn.setAttribute('data-tip', tip);
      btn.setAttribute('aria-label', tip);
    }
    function toggleMinimapAutoFit(e) {
      if (e) { e.preventDefault(); e.stopPropagation(); }
      minimapAutoFit = !minimapAutoFit;
      const prefs = loadJson(PREFS_KEY, {});
      saveJson(PREFS_KEY, { ...prefs, minimapAutoFit });
      syncMinimapFitBtn();
      layoutMinimap();
      const tipEl = document.getElementById('wx-tip');
      if (tipEl && tipEl.classList.contains('show')) {
        tipEl.textContent = minimapAutoFit
          ? '当前：自适应比例（点此固定 172×106）'
          : '当前：固定 172×106（点此自适应比例）';
      }
    }
    function applyMinimapUI(savePref = false) {
      const mm = document.getElementById('minimap');
      const btn = document.getElementById('minimap-btn');
      if (mm) mm.classList.toggle('collapsed', !minimapOpen);
      if (btn) btn.classList.toggle('active', minimapOpen);
      syncMinimapFitBtn();
      if (savePref) {
        const prefs = loadJson(PREFS_KEY, {});
        saveJson(PREFS_KEY, { ...prefs, minimapOpen });
      }
      if (minimapOpen) layoutMinimap();
    }
    function toggleMinimap(force) {
      minimapOpen = typeof force === 'boolean' ? force : !minimapOpen;
      applyMinimapUI(true);
    }
    function renderNavPanel() {
      const list = document.getElementById('nav-list');
      const title = document.getElementById('nav-count-title');
      if (!list) return;
      if (title) title.textContent = `画板大纲 (${variants.length})`;
      if (!variants.length) {
        list.innerHTML = '<div style="padding:14px 8px;color:var(--muted);font-size:11.5px;text-align:center;">暂无画板</div>';
        return;
      }
      const patchByParent = {};
      const topList = [];
      variants.forEach((v, idx) => {
        if (isPatchVariant(v) && findVariantIdxByKey(v.patch.parentKey) >= 0) {
          const pk = v.patch.parentKey;
          if (!patchByParent[pk]) patchByParent[pk] = [];
          patchByParent[pk].push(idx);
        } else {
          topList.push(idx);
        }
      });
      const makeItem = (idx) => {
        const v = variants[idx];
        const m = getMeta(v.key);
        const dec = m.decision || '';
        const isPatch = isPatchVariant(v);
        const el = document.getElementById('artboard-' + idx);
        const isHidden = el ? el.classList.contains('hidden-by-filter') : false;
        const errCount = (v.report && v.report.error_count) || 0;
        const vComments = comments.filter(c => c.status !== 'resolved' && resolveCommentVariantIdx(c) === idx);
        const qCount = vComments.filter(isCommentQueued).length;
        const pCount = vComments.length;
        const dotCls = isPatch && !dec ? 'patch' : dec;
        let pills = '';
        if (isPatch) pills += '<span class="nav-pill patch">局部</span>';
        if (errCount > 0) pills += `<span class="nav-pill err">${errCount}</span>`;
        if (qCount > 0) pills += `<span class="nav-pill queued" title="${qCount} 条待发批注">${qCount}</span>`;
        else if (pCount > 0) pills += `<span class="nav-pill pin" title="${pCount} 条处理中批注">${pCount}</span>`;
        const activeCls = idx === selectedVariantIdx ? ' active' : '';
        const isCmp = compareKeys.includes(v.key);
        return `<div class="nav-row">`
          + `<button type="button" class="nav-item${isPatch ? ' is-patch' : ''}${isHidden ? ' is-hidden' : ''}${activeCls}" data-idx="${idx}" onclick="focusArtboard(${idx})" title="${escapeHtml(v.label)}">`
          + `<span class="nav-dot ${dotCls}"></span>`
          + `<span class="nav-name">${escapeHtml(v.label)}</span>`
          + (pills ? `<span class="nav-meta">${pills}</span>` : '')
          + `</button>`
          + `<button type="button" class="nav-cmp-btn${isCmp ? ' checked' : ''}" onclick="toggleCompareKey(${idx}, event)" title="${isCmp ? '移出同步对比' : '加入同步对比'}" aria-label="${isCmp ? '移出同步对比' : '加入同步对比'}" aria-pressed="${isCmp ? 'true' : 'false'}">比</button>`
          + `</div>`;
      };
      const html = [];
      topList.forEach(idx => {
        html.push(makeItem(idx));
        const kids = patchByParent[variants[idx].key] || [];
        kids.forEach(kIdx => html.push(makeItem(kIdx)));
      });
      list.innerHTML = html.join('');
    }
    let _mmState = null;
    let _mmLayoutTimer = null;
    let _mmLayoutLastAt = 0;
    let _mmLayoutPending = false;
    let _abResizeObserver = null;
    const _abLastSizes = new WeakMap();
    function scheduleLayoutMinimap(delay = 150) {
      if (!minimapOpen) return;
      const now = performance.now();
      const wait = Math.max(0, delay - (now - _mmLayoutLastAt));
      if (wait === 0 && !_mmLayoutTimer) {
        _mmLayoutLastAt = now;
        _mmLayoutPending = false;
        requestAnimationFrame(() => layoutMinimap());
        return;
      }
      _mmLayoutPending = true;
      if (_mmLayoutTimer) return;
      _mmLayoutTimer = setTimeout(() => {
        _mmLayoutTimer = null;
        if (!_mmLayoutPending) return;
        _mmLayoutPending = false;
        _mmLayoutLastAt = performance.now();
        layoutMinimap();
      }, wait || delay);
    }
    let _geomSyncRaf = 0;
    function scheduleGeometrySync() {
      if (_geomSyncRaf) return;
      _geomSyncRaf = requestAnimationFrame(() => {
        _geomSyncRaf = 0;
        renderLineageEdges();
        renderPins();
        syncOverlapUI();
        scheduleLayoutMinimap(150);
      });
    }
    function syncArtboardResizeObserver() {
      if (!window.ResizeObserver) return;
      if (!_abResizeObserver) {
        _abResizeObserver = new ResizeObserver((entries) => {
          let changed = false;
          for (const entry of entries) {
            const el = entry.target;
            const sig = Math.round(el.offsetWidth) + 'x' + Math.round(el.offsetHeight);
            if (_abLastSizes.get(el) !== sig) {
              _abLastSizes.set(el, sig);
              changed = true;
            }
          }
          if (changed) scheduleGeometrySync();
        });
      } else {
        _abResizeObserver.disconnect();
      }
      document.querySelectorAll('.artboard').forEach(el => {
        _abLastSizes.set(el, Math.round(el.offsetWidth) + 'x' + Math.round(el.offsetHeight));
        _abResizeObserver.observe(el);
      });
    }
    function layoutMinimap() {
      const mm = document.getElementById('minimap');
      if (!mm || !minimapOpen) return;
      _mmLayoutPending = false;
      _mmLayoutLastAt = performance.now();
      if (_mmLayoutTimer) { clearTimeout(_mmLayoutTimer); _mmLayoutTimer = null; }
      const boxes = getVisibleArtboardBoxes(false);
      const svg = document.getElementById('minimap-svg');
      if (!svg) return;
      if (!boxes.length) { svg.innerHTML = ''; _mmState = null; return; }
      let minX = Infinity, minY = Infinity, maxX = -Infinity, maxY = -Infinity;
      boxes.forEach(b => {
        minX = Math.min(minX, b.x); minY = Math.min(minY, b.y);
        maxX = Math.max(maxX, b.x + b.w); maxY = Math.max(maxY, b.y + b.h);
      });
      const padFrac = 0.06;
      const bw = Math.max(100, maxX - minX), bh = Math.max(100, maxY - minY);
      const pb = { x: minX - bw * padFrac, y: minY - bh * padFrac, width: bw * (1 + 2 * padFrac), height: bh * (1 + 2 * padFrac) };
      let boxW = 172, boxH = 106;
      if (minimapAutoFit) {
        // Match minimap aspect ratio to content so tall layouts don't leave empty sides.
        const ratio = pb.width / pb.height;
        const minW = 96, maxW = 192, minH = 92, maxH = 176;
        boxW = Math.round(Math.sqrt(172 * 106 * ratio));
        boxH = Math.round(boxW / ratio);
        if (boxW < minW) { boxW = minW; boxH = Math.round(boxW / ratio); }
        if (boxW > maxW) { boxW = maxW; boxH = Math.round(boxW / ratio); }
        if (boxH < minH) { boxH = minH; boxW = Math.round(boxH * ratio); }
        if (boxH > maxH) { boxH = maxH; boxW = Math.round(boxH * ratio); }
        boxW = _clamp(boxW, minW, maxW);
        boxH = _clamp(boxH, minH, maxH);
      }
      const w = boxW - 2, h = boxH - 2; // exclude 1px border (border-box)
      if (mm.style.width !== boxW + 'px') mm.style.width = boxW + 'px';
      if (mm.style.height !== boxH + 'px') mm.style.height = boxH + 'px';
      const k = Math.min(w / pb.width, h / pb.height);
      const map = { x: pb.x - (w / k - pb.width) / 2, y: pb.y - (h / k - pb.height) / 2, w, h, k };
      const rects = boxes.map(b => {
        const v = variants[b.idx];
        const dec = v ? (getMeta(v.key).decision || '') : '';
        const cls = ['minimap-item'];
        if (v && isPatchVariant(v)) cls.push('is-patch');
        if (b.idx === selectedVariantIdx) cls.push('is-selected');
        if (dec) cls.push(dec);
        const rx = ((b.x - map.x) * k).toFixed(1), ry = ((b.y - map.y) * k).toFixed(1);
        const rw = Math.max(3, b.w * k).toFixed(1), rh = Math.max(3, b.h * k).toFixed(1);
        return `<rect class="${cls.join(' ')}" data-idx="${b.idx}" x="${rx}" y="${ry}" width="${rw}" height="${rh}" rx="2" />`;
      }).join('');
      svg.setAttribute('viewBox', `0 0 ${w} ${h}`);
      svg.setAttribute('width', String(w));
      svg.setAttribute('height', String(h));
      svg.innerHTML = `${rects}<rect class="minimap-view" id="minimap-view" x="3" y="3" width="12" height="12" rx="7" />`;
      _mmState = map;
      syncMinimapSelection();
      drawMinimap();
    }
    function syncMinimapSelection() {
      const svg = document.getElementById('minimap-svg');
      if (!svg) return;
      let activeRect = null;
      svg.querySelectorAll('.minimap-item').forEach(el => {
        const hit = Number(el.dataset.idx) === selectedVariantIdx;
        el.classList.toggle('is-selected', hit);
        if (hit) activeRect = el;
      });
      const view = document.getElementById('minimap-view');
      // Raise selected rect above siblings (below viewport frame) so its outline is never clipped.
      if (activeRect && view && activeRect.nextElementSibling !== view) {
        svg.insertBefore(activeRect, view);
      }
    }
    function drawMinimap() {
      if (!_mmState || !minimapOpen) return;
      const view = document.getElementById('minimap-view');
      if (!view) return;
      const { x, y, w, h, k } = _mmState;
      const vx = -cam.x / cam.scale, vy = -cam.y / cam.scale;
      const vw = window.innerWidth / cam.scale, vh = window.innerHeight / cam.scale;
      const inset = 3, minSize = 12;
      let x0 = _clamp((vx - x) * k, inset, w - inset - minSize);
      let y0 = _clamp((vy - y) * k, inset, h - inset - minSize);
      let x1 = _clamp((vx + vw - x) * k, x0 + minSize, w - inset);
      let y1 = _clamp((vy + vh - y) * k, y0 + minSize, h - inset);
      view.setAttribute('x', x0.toFixed(1));
      view.setAttribute('y', y0.toFixed(1));
      view.setAttribute('width', (x1 - x0).toFixed(1));
      view.setAttribute('height', (y1 - y0).toFixed(1));
    }
    function bindMinimapEvents() {
      const mm = document.getElementById('minimap');
      if (!mm || mm.dataset.bound === '1') return;
      mm.dataset.bound = '1';
      let dragging = null;
      const toWorld = (e) => {
        const r = mm.getBoundingClientRect();
        return [(e.clientX - r.left - mm.clientLeft) / _mmState.k + _mmState.x, (e.clientY - r.top - mm.clientTop) / _mmState.k + _mmState.y];
      };
      const hitMinimapIdx = (p) => {
        if (!_mmState) return -1;
        const boxes = getVisibleArtboardBoxes(false);
        const pad = 2 / _mmState.k;
        for (let i = boxes.length - 1; i >= 0; i--) {
          const b = boxes[i];
          if (p[0] >= b.x - pad && p[0] <= b.x + b.w + pad && p[1] >= b.y - pad && p[1] <= b.y + b.h + pad) {
            return b.idx;
          }
        }
        return -1;
      };
      mm.addEventListener('pointerdown', (e) => {
        if (!_mmState) return;
        if (e.target && e.target.closest && e.target.closest('#minimap-fit-btn')) { e.stopPropagation(); return; }
        e.preventDefault(); e.stopPropagation();
        stopCamAnim();
        try { mm.setPointerCapture(e.pointerId); } catch {}
        const p = toWorld(e);
        const hitIdx = hitMinimapIdx(p);
        const vx = -cam.x / cam.scale, vy = -cam.y / cam.scale;
        const vw = window.innerWidth / cam.scale, vh = window.innerHeight / cam.scale;
        const inside = p[0] >= vx && p[0] <= vx + vw && p[1] >= vy && p[1] <= vy + vh;
        if (hitIdx < 0 && !inside) {
          flyToCamera({ x: window.innerWidth / 2 - p[0] * cam.scale, y: window.innerHeight / 2 - p[1] * cam.scale, scale: cam.scale }, 220);
        }
        dragging = { p, sx: e.clientX, sy: e.clientY, hitIdx, moved: false, id: e.pointerId };
      });
      mm.addEventListener('pointermove', (e) => {
        if (!dragging || !_mmState || e.pointerId !== dragging.id) return;
        if (!dragging.moved && Math.hypot(e.clientX - dragging.sx, e.clientY - dragging.sy) >= 4) {
          dragging.moved = true;
        }
        stopCamAnim();
        const p = toWorld(e);
        cam.x -= (p[0] - dragging.p[0]) * cam.scale;
        cam.y -= (p[1] - dragging.p[1]) * cam.scale;
        dragging.p = p;
        scheduleCamera();
      });
      const up = (e) => {
        if (!dragging || e.pointerId !== dragging.id) return;
        const d = dragging;
        dragging = null;
        if (e.type === 'pointerup' && !d.moved && d.hitIdx >= 0) {
          focusArtboard(d.hitIdx);
        }
      };
      mm.addEventListener('pointerup', up);
      mm.addEventListener('pointercancel', up);
    }
    function setTool(mode) {
      const prevMode = toolMode;
      const wasReady = viewportEl.dataset.toolReady === '1';
      if (wasReady && mode === prevMode) return;
      viewportEl.dataset.toolReady = '1';
      toolMode = mode;
      document.querySelectorAll('.tool-dock button[data-tool], .seg button[data-tool]').forEach(b => {
        b.classList.toggle('active', b.dataset.tool === mode);
      });
      viewportEl.classList.remove('mode-browse', 'mode-edit', 'mode-sort', 'mode-comment');
      viewportEl.classList.add('mode-' + mode);
      document.body.classList.toggle('pins-show-num', mode === 'comment');
      const hints = {
        browse: '浏览：拖空白平移 · 滚轮/双指平移 · 捏合缩放 · Shift+1 适应',
        edit: '编辑模式：双击文字改字 · 拖本地图片替换预览（Esc 退出）',
        sort: '排序模式：拖拽或点上/下移动顶层模块，不破坏 SVG 内部 ID 链',
        comment: SERVER_CFG.enabled
          ? '批注模式：点击下钉 · 拖拽框选区域 · Tab 切换叠压图层'
          : '批注模式：点击下钉 · 拖拽框选区域 · Enter 保存'
      };
      if (wasReady) showModeHint(hints[mode] || '');
      if (mode !== 'comment') {
        closeCommentPopover();
        if (typeof hideCommentHover === 'function') hideCommentHover();
      }
      if (mode !== 'edit') closeTextPopover();
      if (typeof stopHScrollMomentum === 'function') stopHScrollMomentum();
      if (wasReady && (prevMode === 'sort' || mode === 'sort')) {
        variants.forEach((_, idx) => mountVariant(idx));
      } else if (mode === 'edit') {
        document.querySelectorAll('.stage-host').forEach(stage => {
          if (stage.dataset.editHintsReady !== '1') attachEditVisualHints(stage);
        });
      }
    }
    function toggleScrubber() {
      document.getElementById('scrubber-row').classList.toggle('open');
    }
    function toggleDrawer(force) {
      drawerOpen = typeof force === 'boolean' ? force : !drawerOpen;
      if (drawerOpen) {
        trashDrawerOpen = false;
        const td = document.getElementById('trash-drawer');
        if (td) td.classList.remove('open');
      }
      document.getElementById('comment-drawer').classList.toggle('open', drawerOpen);
      document.body.classList.toggle('has-right-drawer', drawerOpen || trashDrawerOpen);
      renderComments();
    }
    async function toggleTrashDrawer(force) {
      trashDrawerOpen = typeof force === 'boolean' ? force : !trashDrawerOpen;
      if (trashDrawerOpen) {
        drawerOpen = false;
        const cd = document.getElementById('comment-drawer');
        if (cd) cd.classList.remove('open');
      }
      const td = document.getElementById('trash-drawer');
      if (td) td.classList.toggle('open', trashDrawerOpen);
      document.body.classList.toggle('has-right-drawer', drawerOpen || trashDrawerOpen);
      if (trashDrawerOpen && SERVER_CFG.enabled) await fetchTrashItems();
      renderTrashDrawer();
    }

    /* ---------- SMIL Timeline, Compare Sync & Power Management ---------- */
    function getAllSvgs() { return Array.from(document.querySelectorAll('.stage-host svg')); }
    function isArtboardHidden(idx) {
      const el = document.getElementById('artboard-' + idx);
      return !el || el.classList.contains('hidden-by-filter');
    }
    function isStageInViewport(idx) {
      const el = document.getElementById('artboard-' + idx);
      if (!el || el.classList.contains('hidden-by-filter')) return false;
      const p = artboardPos[idx] || { x: 0, y: 0 };
      const w = el.offsetWidth || currentVp;
      const h = el.offsetHeight || 600;
      const margin = 80;
      const sx1 = cam.x + p.x * cam.scale;
      const sy1 = cam.y + p.y * cam.scale;
      const sx2 = sx1 + w * cam.scale;
      const sy2 = sy1 + h * cam.scale;
      const inView = sx2 >= -margin && sx1 <= window.innerWidth + margin && sy2 >= -margin && sy1 <= window.innerHeight + margin;
      el.dataset.inView = inView ? '1' : '0';
      return inView;
    }
    function pruneCompareKeys() {
      const valid = new Set(variants.map(v => v.key));
      compareKeys = compareKeys.filter(k => valid.has(k));
    }
    function getCompareIndices() {
      pruneCompareKeys();
      const picked = compareKeys
        .map(k => findVariantIdxByKey(k))
        .filter(i => i >= 0 && !isArtboardHidden(i));
      if (picked.length >= 2) return picked;
      return variants.map((_, i) => i).filter(i => !isArtboardHidden(i) && isStageInViewport(i));
    }
    function getScrubTargetSvgs() {
      if (!compareSync) return getAllSvgs();
      const svgs = [];
      getCompareIndices().forEach(idx => {
        const st = document.getElementById('stage-' + idx);
        if (st) st.querySelectorAll('svg').forEach(s => svgs.push(s));
      });
      return svgs;
    }
    function persistComparePrefs() {
      const prefs = loadJson(PREFS_KEY, {});
      saveJson(PREFS_KEY, { ...prefs, compareSync, compareKeys });
    }
    function syncCompareUI(rebuildNav = true) {
      pruneCompareKeys();
      const activeSet = compareSync ? new Set(getCompareIndices()) : new Set();
      variants.forEach((v, idx) => {
        const el = document.getElementById('artboard-' + idx);
        if (el) el.classList.toggle('is-comparing', activeSet.has(idx));
      });
      const pill = document.getElementById('compare-pill');
      const pillLabel = document.getElementById('compare-pill-label');
      if (pill) {
        pill.hidden = !compareSync;
        if (pillLabel && compareSync) {
          const pickedCount = compareKeys.filter(k => findVariantIdxByKey(k) >= 0).length;
          pillLabel.textContent = pickedCount >= 2 ? `对比 ${pickedCount} 张` : `视口对比 ${activeSet.size}`;
        }
      }
      const modeBtn = document.getElementById('compare-mode-btn');
      if (modeBtn) modeBtn.textContent = compareSync ? '同步对比: 开 (M)' : '同步对比: 关 (M)';
      const navBtn = document.getElementById('nav-cmp-toggle');
      if (navBtn) navBtn.classList.toggle('active', compareSync);
      if (rebuildNav && typeof renderNavPanel === 'function') renderNavPanel();
    }
    function toggleCompareSync(force) {
      const next = typeof force === 'boolean' ? force : !compareSync;
      if (next === compareSync) { syncCompareUI(); return; }
      compareSync = next;
      persistComparePrefs();
      syncCompareUI();
      if (compareSync) {
        alignCompareClock(0, true);
        const n = getCompareIndices().length;
        showToast(n >= 2 ? `已开启同步对比（${n} 张）：时间轴与点击交互同步` : '已开启同步对比（请至少保留 2 张可见画板）');
      } else {
        syncArtboardSmil(true);
        showToast('已关闭同步对比');
      }
    }
    function toggleCompareKey(idx, e) {
      if (e) e.stopPropagation();
      const v = variants[idx];
      if (!v) return;
      const pos = compareKeys.indexOf(v.key);
      if (pos >= 0) {
        compareKeys.splice(pos, 1);
      } else {
        compareKeys.push(v.key);
        if (compareKeys.length >= 2 && !compareSync) compareSync = true;
      }
      persistComparePrefs();
      syncCompareUI();
      renderArtboardBar(idx);
      if (compareSync) {
        alignCompareClock(0, true);
        showToast(pos >= 0 ? `已移出对比：${v.label}` : `已加入对比：${v.label}（共 ${compareKeys.length} 张）`);
      } else {
        showToast(pos >= 0 ? `已取消勾选：${v.label}` : `已勾选「${v.label}」，再选 1 张自动开启同步对比`);
        syncArtboardSmil(true);
      }
    }
    function alignCompareClock(sec = 0, play = true) {
      const targets = getCompareIndices();
      targets.forEach(idx => {
        const st = document.getElementById('stage-' + idx);
        if (!st) return;
        st.querySelectorAll('svg').forEach(svg => {
          if (typeof svg.setCurrentTime === 'function') {
            try { svg.setCurrentTime(sec); } catch (err) {}
          }
        });
      });
      const tr = document.getElementById('time-range');
      const tro = document.getElementById('time-readout');
      if (tr) tr.value = sec;
      if (tro) tro.textContent = Number(sec).toFixed(1) + 's / ' + MAX_DUR.toFixed(1) + 's';
      isPlaying = play;
      const pb = document.getElementById('play-btn');
      if (pb) pb.textContent = isPlaying ? '暂停' : '继续';
      syncArtboardSmil(true);
    }
    function replayCompare() {
      const targets = getCompareIndices();
      if (!targets.length) { showToast('当前没有可对比的可见画板'); return; }
      targets.forEach(idx => mountVariant(idx));
      alignCompareClock(0, true);
      showToast(`已重置并同步重播 ${targets.length} 张画板`);
    }
    function fitCompareView() {
      const targets = getCompareIndices();
      if (!targets.length) return;
      let minX = Infinity, minY = Infinity, maxX = -Infinity, maxY = -Infinity;
      targets.forEach(idx => {
        const el = document.getElementById('artboard-' + idx);
        const p = artboardPos[idx] || { x: 0, y: 0 };
        const w = (el && el.offsetWidth) || currentVp;
        const h = (el && el.offsetHeight) || 600;
        minX = Math.min(minX, p.x);
        minY = Math.min(minY, p.y);
        maxX = Math.max(maxX, p.x + w);
        maxY = Math.max(maxY, p.y + h);
      });
      const ins = getSafeInsets();
      const pad = 32;
      const aw = Math.max(200, window.innerWidth - ins.left - ins.right);
      const ah = Math.max(200, window.innerHeight - ins.top - ins.bottom);
      const bw = Math.max(1, maxX - minX);
      const bh = Math.max(1, maxY - minY);
      const scale = clampScale(Math.min((aw - pad * 2) / bw, (ah - pad * 2) / bh, 1));
      flyToCamera({
        scale,
        x: ins.left + aw / 2 - (minX + bw / 2) * scale,
        y: ins.top + ah / 2 - (minY + bh / 2) * scale
      });
    }
    function spawnMirrorRipple(x, y) {
      if (!Number.isFinite(x) || !Number.isFinite(y)) return;
      const dot = document.createElement('div');
      dot.className = 'mirror-ripple';
      dot.style.left = x + 'px';
      dot.style.top = y + 'px';
      document.body.appendChild(dot);
      setTimeout(() => dot.remove(), 500);
    }
    function scheduleSmilViewportSync() {
      if (_smilCullTimer) clearTimeout(_smilCullTimer);
      _smilCullTimer = setTimeout(() => {
        _smilCullTimer = 0;
        if (compareSync) syncCompareUI(false);
        syncArtboardSmil();
      }, 120);
    }
    function shouldPlayStage(idx) {
      if (!isPlaying || _isZooming || document.hidden) return false;
      const overlay = document.getElementById('focus-overlay');
      const focusOpen = overlay && overlay.classList.contains('open');
      if (focusOpen) return idx === 'focus';
      if (idx === 'focus') return false;
      if (!isStageInViewport(idx)) return false;
      if (compareSync) return getCompareIndices().includes(idx);
      return smilPlayAll || idx === selectedVariantIdx || idx === hoveredVariantIdx;
    }
    function applyStageSmil(stage, play, force = false) {
      if (!stage) return;
      const next = play ? 'play' : 'pause';
      if (!force && stage.dataset.smilState === next) return;
      stage.dataset.smilState = next;
      stage.querySelectorAll('svg').forEach(svg => {
        if (play && typeof svg.unpauseAnimations === 'function') svg.unpauseAnimations();
        if (!play && typeof svg.pauseAnimations === 'function') svg.pauseAnimations();
      });
    }
    function syncArtboardSmil(force = false) {
      variants.forEach((_, idx) => {
        applyStageSmil(document.getElementById('stage-' + idx), shouldPlayStage(idx), force);
      });
      applyStageSmil(document.getElementById('focus-stage'), shouldPlayStage('focus'), force);
    }
    function syncSmilModeUI() {
      const btn = document.getElementById('smil-mode-btn');
      if (btn) btn.textContent = smilPlayAll ? '动画: 全部画板播放' : '动画: 仅选中/悬停 (省电)';
    }
    function toggleSmilPlayAll() {
      smilPlayAll = !smilPlayAll;
      syncSmilModeUI();
      const prefs = loadJson(PREFS_KEY, {});
      saveJson(PREFS_KEY, { ...prefs, smilPlayAll });
      syncArtboardSmil();
      showToast(smilPlayAll ? '已开启全部画板同时播放' : '已切回省电模式：仅选中或悬停的画板播放');
    }
    function setHoveredVariant(idx) {
      if (hoveredVariantIdx === idx) return;
      hoveredVariantIdx = idx;
      if (!smilPlayAll) syncArtboardSmil();
    }
    function clearHoveredVariant(idx) {
      if (hoveredVariantIdx !== idx) return;
      hoveredVariantIdx = -1;
      if (!smilPlayAll) syncArtboardSmil();
    }
    function scrubTime(val) {
      const t = Number(val);
      isPlaying = false;
      document.getElementById('play-btn').textContent = '继续';
      document.getElementById('time-readout').textContent = t.toFixed(1) + 's / ' + MAX_DUR.toFixed(1) + 's';
      getScrubTargetSvgs().forEach(svg => {
        if (typeof svg.pauseAnimations === 'function') svg.pauseAnimations();
        if (typeof svg.setCurrentTime === 'function') svg.setCurrentTime(t);
      });
      syncArtboardSmil(true);
    }
    function togglePlay() {
      isPlaying = !isPlaying;
      document.getElementById('play-btn').textContent = isPlaying ? '暂停' : '继续';
      syncArtboardSmil(true);
    }
    function replayVariant(idx) {
      mountVariant(idx);
      showToast('已重置「' + variants[idx].label + '」');
    }
    function replayAll() {
      variants.forEach((_, idx) => mountVariant(idx));
      document.getElementById('time-range').value = 0;
      document.getElementById('time-readout').textContent = '0.0s / ' + MAX_DUR.toFixed(1) + 's';
      isPlaying = true;
      document.getElementById('play-btn').textContent = '暂停';
      syncArtboardSmil(true);
      showToast('已重播全部方案');
    }

    /* ---------- Metadata / Decisions / Lineage ---------- */
    function getMeta(key) {
      if (!variantMeta[key]) variantMeta[key] = { decision: '', parent: '', group: '', note: '', pos: null };
      return variantMeta[key];
    }
    function syncGroupFilterOptions() {
      const row = document.getElementById('filter-group-row');
      const lbl = document.getElementById('filter-group-label');
      const list = document.getElementById('filter-group-list');
      const groups = Array.from(new Set(variants.map(v => v.group || '').filter(Boolean))).sort();
      if (!groups.length) {
        if (row) row.style.display = 'none';
        filterGroup = '';
        if (openMoreAccordion === 'group') {
          openMoreAccordion = '';
          syncMoreAccordionUI();
        }
        return;
      }
      if (!groups.includes(filterGroup)) filterGroup = '';
      if (row) row.style.display = '';
      if (lbl) lbl.textContent = filterGroup || '全部目录';
      if (list) {
        const allActive = !filterGroup;
        const allHtml = `<button type="button" class="ab-parent-opt${allActive ? ' active' : ''}" role="option" aria-selected="${allActive ? 'true' : 'false'}" onclick="selectGroupFilter(-1, event)"><span class="ab-parent-opt-text"><span class="ab-parent-opt-title">全部目录</span></span>${allActive ? MORE_CHECK_SVG : ''}</button>`;
        const grpHtml = groups.map((g, i) => {
          const active = filterGroup === g;
          return `<button type="button" class="ab-parent-opt${active ? ' active' : ''}" role="option" aria-selected="${active ? 'true' : 'false'}" onclick="selectGroupFilter(${i}, event)"><span class="ab-parent-opt-text"><span class="ab-parent-opt-title">${escapeHtml(g)}</span></span>${active ? MORE_CHECK_SVG : ''}</button>`;
        }).join('');
        list.innerHTML = allHtml + grpHtml;
      }
    }
    function applyFilters() {
      const decFilter = filterDecision || '';
      const grpFilter = filterGroup || '';
      variants.forEach((v, idx) => {
        const el = document.getElementById('artboard-' + idx);
        if (!el) return;
        const m = getMeta(v.key);
        const dec = m.decision || '';
        let matchDec = true;
        if (decFilter === 'hide_reject') matchDec = dec !== 'reject';
        else if (decFilter === 'undecided') matchDec = !dec;
        else if (decFilter) matchDec = dec === decFilter;
        const matchGrp = !grpFilter || (v.group || '') === grpFilter;
        const notHidden = SERVER_CFG.enabled || !hiddenKeys.includes(v.key);
        el.classList.toggle('hidden-by-filter', !(matchDec && matchGrp && notHidden));
      });
      renderLineageEdges();
      syncOverlapUI();
      if (typeof syncCompareUI === 'function') syncCompareUI();
      if (typeof layoutMinimap === 'function') layoutMinimap();
      if (trashDrawerOpen) renderTrashDrawer();
    }
    function applyDecisionClass(idx) {
      const el = document.getElementById('artboard-' + idx);
      if (!el) return;
      const dec = getMeta(variants[idx].key).decision || '';
      el.classList.remove('decision-adopt', 'decision-keep', 'decision-reject');
      if (dec) el.classList.add('decision-' + dec);
    }
    let _metaQueue = Promise.resolve();
    function persistMetaPatch(fileKey, patch) {
      const cur = getMeta(fileKey);
      Object.assign(cur, patch);
      if (!SERVER_CFG.enabled) {
        saveJson(META_KEY, variantMeta);
        return Promise.resolve(true);
      }
      const run = async () => {
        try {
          const resp = await fetch('/api/meta', {
            method: 'PATCH',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ key: fileKey, patch, expectedRevision: stateRevision })
          });
          const res = await resp.json();
          if (resp.status === 409) {
            applyServerSnapshot(res.state, res.revision);
            showToast('检测到另一窗口已更新状态，已自动同步最新版本', 3200);
            return false;
          }
          if (resp.ok && res.ok) {
            if (res.meta) variantMeta = res.meta;
            if (typeof res.revision === 'number') stateRevision = res.revision;
            if (res.version) serverVersion = res.version;
            return true;
          }
        } catch (err) {
          showToast('同步元数据失败，已暂存本地：' + err.message);
        }
        saveJson(META_KEY, variantMeta);
        return true;
      };
      const job = _metaQueue.then(run, run);
      _metaQueue = job.catch(() => {});
      return job;
    }
    async function setVariantDecision(idx, dec, e) {
      if (e) e.stopPropagation();
      const v = variants[idx];
      if (!v) return;
      const cur = getMeta(v.key).decision || '';
      const next = cur === dec ? '' : dec;
      await persistMetaPatch(v.key, { decision: next });
      applyDecisionClass(idx);
      renderArtboardBar(idx);
      applyFilters();
      if (focusIdx === idx) renderFocusHeader();
      const labels = { adopt: '已采纳', keep: '已保留', reject: '已弃用', '': '已清除状态' };
      showToast(`${v.label}：${labels[next] || ''}`);
    }
    let openAbMenuIdx = -1;
    let abParentListOpen = false;
    function splitVariantLabel(label) {
      const s = String(label || '').trim();
      const m = s.match(/^(.+?)\s*\(([^()]+)\)$/);
      if (m) return { title: m[1].trim(), sub: m[2].trim() };
      return { title: s, sub: '' };
    }
    function closeAbMenu() {
      if (openAbMenuIdx < 0) {
        document.querySelectorAll('.ab-menu.open').forEach(el => el.classList.remove('open'));
        document.querySelectorAll('.artboard.ab-menu-open').forEach(el => el.classList.remove('ab-menu-open'));
        document.querySelectorAll('.ab-more-trigger.active').forEach(el => el.classList.remove('active'));
        abParentListOpen = false;
        return;
      }
      const prevIdx = openAbMenuIdx;
      openAbMenuIdx = -1;
      abParentListOpen = false;
      const ab = document.getElementById('artboard-' + prevIdx);
      const menu = document.getElementById('ab-menu-' + prevIdx);
      const btn = document.getElementById('ab-more-btn-' + prevIdx);
      const trig = document.getElementById('ab-parent-trigger-' + prevIdx);
      const plist = document.getElementById('ab-parent-list-' + prevIdx);
      if (ab) ab.classList.remove('ab-menu-open');
      if (menu) menu.classList.remove('open');
      if (btn) { btn.classList.remove('active'); btn.setAttribute('aria-expanded', 'false'); }
      if (trig) { trig.classList.remove('expanded'); trig.setAttribute('aria-expanded', 'false'); }
      if (plist) plist.classList.remove('open');
    }
    function toggleAbMenu(idx, e) {
      if (e) e.stopPropagation();
      const willOpen = openAbMenuIdx !== idx;
      closeAbMenu();
      closeMoreMenu();
      closePinClusterMenu();
      if (!willOpen) return;
      openAbMenuIdx = idx;
      abParentListOpen = false;
      const ab = document.getElementById('artboard-' + idx);
      const menu = document.getElementById('ab-menu-' + idx);
      const btn = document.getElementById('ab-more-btn-' + idx);
      if (ab) ab.classList.add('ab-menu-open');
      if (menu) menu.classList.add('open');
      if (btn) { btn.classList.add('active'); btn.setAttribute('aria-expanded', 'true'); }
    }
    function toggleAbParentList(idx, e) {
      if (e) e.stopPropagation();
      abParentListOpen = !abParentListOpen;
      const trig = document.getElementById('ab-parent-trigger-' + idx);
      const plist = document.getElementById('ab-parent-list-' + idx);
      if (trig) { trig.classList.toggle('expanded', abParentListOpen); trig.setAttribute('aria-expanded', abParentListOpen ? 'true' : 'false'); }
      if (plist) plist.classList.toggle('open', abParentListOpen);
    }
    async function selectAbParent(idx, parentIdx, e) {
      if (e) e.stopPropagation();
      closeAbMenu();
      const parentKey = parentIdx >= 0 && variants[parentIdx] ? variants[parentIdx].key : '';
      await setVariantParent(idx, parentKey);
    }
    async function setVariantParent(idx, parentKey) {
      const v = variants[idx];
      if (!v) return;
      if (parentKey === v.key) parentKey = '';
      await persistMetaPatch(v.key, { parent: parentKey });
      renderLineageEdges();
      renderArtboardBar(idx);
      showToast(parentKey ? '已更新血缘连线' : '已清除血缘连线');
    }
    function renderLineageEdges() {
      let svg = document.getElementById('lineage-svg');
      if (!svg) {
        svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
        svg.setAttribute('id', 'lineage-svg');
        svg.innerHTML = [
          '<defs>',
          '<marker id="wx-arrow" markerWidth="10" markerHeight="10" refX="7.5" refY="5" orient="auto" markerUnits="userSpaceOnUse">',
          '<path d="M2,1.5 L7.5,5 L2,8.5" fill="none" stroke="var(--lineage-main)" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" />',
          '</marker>',
          '<marker id="wx-arrow-patch" markerWidth="10" markerHeight="10" refX="7.5" refY="5" orient="auto" markerUnits="userSpaceOnUse">',
          '<path d="M2,1.5 L7.5,5 L2,8.5" fill="none" stroke="var(--lineage-patch)" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" />',
          '</marker>',
          '</defs>',
          '<g id="lineage-group"></g>',
        ].join('');
        worldEl.insertBefore(svg, worldEl.firstChild);
      }
      const g = svg.querySelector('#lineage-group');
      if (!g) return;
      g.innerHTML = '';
      const SVG_NS = 'http://www.w3.org/2000/svg';
      const haloFrag = document.createDocumentFragment();
      const edgeFrag = document.createDocumentFragment();
      const dotFrag = document.createDocumentFragment();
      const keyToIdx = {};
      variants.forEach((v, i) => { keyToIdx[v.key] = i; });
      const START_GAP = 4;
      const END_GAP = 5;
      const clamp = (val, lo, hi) => Math.max(lo, Math.min(hi, val));
      let arcLane = 0;
      const getHeadCenterY = (el, baseY) => {
        const head = el.querySelector('.artboard-head');
        const hh = head ? head.offsetHeight : 60;
        return baseY + clamp(Math.round(hh / 2), 20, 44);
      };
      variants.forEach((v, childIdx) => {
        const parentKey = getEffectiveParentKey(v);
        if (!parentKey || !(parentKey in keyToIdx)) return;
        const parentIdx = keyToIdx[parentKey];
        if (parentIdx === childIdx) return;
        const pEl = document.getElementById('artboard-' + parentIdx);
        const cEl = document.getElementById('artboard-' + childIdx);
        if (!pEl || !cEl || pEl.classList.contains('hidden-by-filter') || cEl.classList.contains('hidden-by-filter')) return;
        const pp = artboardPos[parentIdx] || { x: 0, y: 0 };
        const cp = artboardPos[childIdx] || { x: 0, y: 0 };
        const pw = pEl.offsetWidth || currentVp;
        const cw = cEl.offsetWidth || currentVp;
        const ph = pEl.offsetHeight || 480;
        const ch = cEl.offsetHeight || 480;
        const pHead = pEl.querySelector('.artboard-head');
        const pHeadH = pHead ? pHead.offsetHeight : 60;
        const py1 = getHeadCenterY(pEl, pp.y);
        const cy2 = getHeadCenterY(cEl, cp.y);

        const gapRight = cp.x - (pp.x + pw);
        const gapLeft = pp.x - (cp.x + cw);
        const gapDown = cp.y - (pp.y + ph);
        const gapUp = pp.y - (cp.y + ch);

        let sx = 0, sy = 0, d = '';
        if (gapDown >= -12) {
          // Child sits below parent: clean bottom-center -> top-center curve.
          sx = pp.x + pw / 2;
          sy = pp.y + ph + START_GAP;
          const ex = cp.x + cw / 2;
          const ey = cp.y - END_GAP;
          const dy = clamp(Math.abs(ey - sy) * 0.48, 22, 120);
          d = `M ${sx} ${sy} C ${sx} ${sy + dy}, ${ex} ${ey - dy}, ${ex} ${ey}`;
        } else if (gapUp >= -12) {
          // Child sits above parent: top-center -> bottom-center curve.
          sx = pp.x + pw / 2;
          sy = pp.y - START_GAP;
          const ex = cp.x + cw / 2;
          const ey = cp.y + ch + END_GAP;
          const dy = clamp(Math.abs(ey - sy) * 0.48, 22, 120);
          d = `M ${sx} ${sy} C ${sx} ${sy - dy}, ${ex} ${ey + dy}, ${ex} ${ey}`;
        } else if (gapRight >= 0 || gapLeft >= 0) {
          const rightFlow = gapRight >= 0;
          const hGap = rightFlow ? gapRight : gapLeft;
          const spanMinX = rightFlow ? pp.x + pw : cp.x + cw;
          const spanMaxX = rightFlow ? cp.x : pp.x;
          const spanMinY = Math.min(py1, cy2) - 24;
          const spanMaxY = Math.max(py1, cy2) + 24;
          const blockers = [];
          variants.forEach((_, midIdx) => {
            if (midIdx === parentIdx || midIdx === childIdx) return;
            const mEl = document.getElementById('artboard-' + midIdx);
            if (!mEl || mEl.classList.contains('hidden-by-filter')) return;
            const mp = artboardPos[midIdx] || { x: 0, y: 0 };
            const mw = mEl.offsetWidth || currentVp;
            const mh = Math.min(mEl.offsetHeight || 600, 900);
            if (mp.x < spanMaxX && mp.x + mw > spanMinX && mp.y < spanMaxY && mp.y + mh > spanMinY) {
              blockers.push(mp);
            }
          });
          if (blockers.length) {
            // Route non-adjacent links cleanly over intervening artboards.
            const topY = Math.min(pp.y, cp.y, ...blockers.map(b => b.y));
            const apexY = topY - 38 - (arcLane++) * 26;
            sx = pp.x + pw / 2;
            sy = pp.y - START_GAP;
            const ex = cp.x + cw / 2;
            const ey = cp.y - END_GAP;
            const archY = (apexY - 0.125 * (sy + ey)) / 0.75;
            d = `M ${sx} ${sy} C ${sx} ${archY}, ${ex} ${archY}, ${ex} ${ey}`;
          } else if (cp.y > pp.y + pHeadH + 80 && hGap < 150) {
            // Diagonal downward layout near parent: exit side header, enter child top-center smoothly.
            sx = rightFlow ? pp.x + pw + START_GAP : pp.x - START_GAP;
            sy = py1;
            const ex = cp.x + cw / 2;
            const ey = cp.y - END_GAP;
            const dx = clamp(Math.abs(ex - sx) * 0.55, 28, 120);
            const dy = clamp(Math.abs(ey - sy) * 0.45, 28, 120);
            const c1x = rightFlow ? sx + dx : sx - dx;
            d = `M ${sx} ${sy} C ${c1x} ${sy}, ${ex} ${ey - dy}, ${ex} ${ey}`;
          } else {
            // Side-by-side layout: connect header vertical midpoints with elastic handles.
            sx = rightFlow ? pp.x + pw + START_GAP : pp.x - START_GAP;
            sy = py1;
            const ex = rightFlow ? cp.x - END_GAP : cp.x + cw + END_GAP;
            const ey = cy2;
            const dx = clamp(Math.abs(ex - sx) * 0.48, 18, 140);
            const c1x = rightFlow ? sx + dx : sx - dx;
            const c2x = rightFlow ? ex - dx : ex + dx;
            d = `M ${sx} ${sy} C ${c1x} ${sy}, ${c2x} ${ey}, ${ex} ${ey}`;
          }
        } else {
          // Cards overlap on both axes: arch gracefully above both headers instead of stabbing corners.
          const topY = Math.min(pp.y, cp.y);
          const apexY = topY - 38 - (arcLane++) * 26;
          sx = pp.x + pw / 2;
          sy = pp.y - START_GAP;
          const ex = cp.x + cw / 2;
          const ey = cp.y - END_GAP;
          const archY = (apexY - 0.125 * (sy + ey)) / 0.75;
          d = `M ${sx} ${sy} C ${sx} ${archY}, ${ex} ${archY}, ${ex} ${ey}`;
        }

        const isPatch = isPatchVariant(v);
        const halo = document.createElementNS(SVG_NS, 'path');
        halo.setAttribute('class', 'lineage-edge-halo');
        halo.setAttribute('d', d);
        haloFrag.appendChild(halo);

        const path = document.createElementNS(SVG_NS, 'path');
        path.setAttribute('class', isPatch ? 'lineage-edge patch' : 'lineage-edge');
        path.setAttribute('marker-end', isPatch ? 'url(#wx-arrow-patch)' : 'url(#wx-arrow)');
        path.setAttribute('d', d);
        edgeFrag.appendChild(path);

        const dotHalo = document.createElementNS(SVG_NS, 'circle');
        dotHalo.setAttribute('class', 'lineage-dot-halo');
        dotHalo.setAttribute('cx', sx);
        dotHalo.setAttribute('cy', sy);
        dotHalo.setAttribute('r', '5.2');
        dotFrag.appendChild(dotHalo);

        const dot = document.createElementNS(SVG_NS, 'circle');
        dot.setAttribute('class', isPatch ? 'lineage-dot patch' : 'lineage-dot');
        dot.setAttribute('cx', sx);
        dot.setAttribute('cy', sy);
        dot.setAttribute('r', '3.5');
        dotFrag.appendChild(dot);
      });
      g.appendChild(haloFrag);
      g.appendChild(edgeFrag);
      g.appendChild(dotFrag);
    }

    /* ---------- Focus View ("逐张看") ---------- */
    function renderFocusHeader() {
      const v = variants[focusIdx];
      if (!v) return;
      document.getElementById('focus-title').textContent = v.label;
      document.getElementById('focus-counter').textContent = `${focusIdx + 1} / ${variants.length}`;
      document.getElementById('focus-article-title').textContent = TITLE;
      document.getElementById('focus-article-sub').textContent = `${v.label}${v.group ? ' · ' + v.group : ''} · 逐张专注预览`;
      const dec = getMeta(v.key).decision || '';
      document.getElementById('focus-decisions').innerHTML = [
        ['adopt', '采纳'],
        ['keep', '保留'],
        ['reject', '弃用']
      ].map(([k, txt]) => `<button type="button" class="dec-btn ${k}${dec === k ? ' active' : ''}" onclick="setVariantDecision(${focusIdx}, '${k}', event)">${txt}</button>`).join('');
    }
    function openFocusOverlay(idx) {
      if (idx < 0 || idx >= variants.length) return;
      focusIdx = idx;
      selectArtboard(idx);
      document.getElementById('focus-overlay').classList.add('open');
      renderFocusHeader();
      syncFocusChromeUI();
      const scroller = document.getElementById('focus-scroll-area');
      if (scroller) scroller.scrollTop = 0;
      if (typeof stopFocusVMomentum === 'function') stopFocusVMomentum();
      syncFocusNavTitle();
      replayFocus();
      syncArtboardSmil();
      requestAnimationFrame(() => {
        applyFocusFitScale();
        if (typeof updateFocusVBar === 'function') updateFocusVBar(false);
      });
    }
    function closeFocusOverlay() {
      document.getElementById('focus-overlay').classList.remove('open');
      const stage = document.getElementById('focus-stage');
      if (stage) stage.innerHTML = '';
      if (typeof stopHScrollMomentum === 'function') stopHScrollMomentum();
      if (typeof stopFocusVMomentum === 'function') stopFocusVMomentum();
      const vbar = document.getElementById('focus-vbar');
      if (vbar) vbar.classList.remove('is-scrolling');
      focusIdx = -1;
      hideRatioBadge();
      applyFocusFitScale();
      syncArtboardSmil();
    }
    function stepFocus(delta) {
      if (!variants.length) return;
      const next = (focusIdx + delta + variants.length) % variants.length;
      openFocusOverlay(next);
    }
    function replayFocus() {
      const v = variants[focusIdx];
      const stage = document.getElementById('focus-stage');
      if (!v || !stage) return;
      stage.innerHTML = '';
      requestAnimationFrame(() => {
        stage.innerHTML = v.snippet;
        markHScrollContainers(stage);
        applyStageSmil(stage, shouldPlayStage('focus'), true);
        if (typeof updateFocusVBar === 'function') updateFocusVBar(false);
      });
    }

    /* ---------- Offline Feedback Copy ---------- */
    function saveFeedbackCopy() {
      const payload = {
        schema: 1,
        title: TITLE,
        exportedAt: new Date().toISOString(),
        revision: stateRevision,
        comments,
        meta: variantMeta,
        variants: variants.map(v => ({ key: v.key, label: v.label, file: v.file, group: v.group }))
      };
      const safeJson = JSON.stringify(payload).replace(/<\//g, '<\\/');
      let htmlDoc = '<!DOCTYPE html>\n' + document.documentElement.outerHTML;
      const markerRe = /<script\s+type="application\/json"\s+id="wxsvg-feedback-data">[\s\S]*?<\/script>/i;
      const replacement = `<script type="application/json" id="wxsvg-feedback-data">${safeJson}<\/script>`;
      if (markerRe.test(htmlDoc)) htmlDoc = htmlDoc.replace(markerRe, () => replacement);
      const blob = new Blob([htmlDoc], { type: 'text/html;charset=utf-8' });
      const a = document.createElement('a');
      a.href = URL.createObjectURL(blob);
      const stamp = new Date().toISOString().slice(0, 16).replace(/[:T]/g, '-');
      a.download = `wxsvg-feedback-${stamp}.html`;
      a.click();
      URL.revokeObjectURL(a.href);
      showToast('已导出带批注与采纳状态的副本 HTML，可发给他人继续批注或回传给 Agent');
    }

    /* ---------- Pan / Zoom / Artboard Drag ---------- */
    let dragState = null;
    let suppressNextContextMenu = false;
    function canConsumeHorizontalWheel(target, phone, dx) {
      if (!dx) return false;
      let el = target && target.nodeType === 1 ? target : target?.parentElement;
      while (el && el !== phone) {
        if (el.scrollWidth > el.clientWidth + 1) {
          const ox = getComputedStyle(el).overflowX;
          if (ox === 'auto' || ox === 'scroll') {
            const atLeft = el.scrollLeft <= 0.5;
            const atRight = el.scrollLeft + el.clientWidth >= el.scrollWidth - 0.5;
            if ((dx < 0 && !atLeft) || (dx > 0 && !atRight)) return true;
          }
        }
        el = el.parentElement;
      }
      return false;
    }
    function resetTransientInteraction(commit) {
      if (!commit) {
        spaceDown = false;
        viewportEl.classList.remove('space-ready');
        if (typeof boxDrag !== 'undefined' && boxDrag) {
          boxDrag = null;
          if (typeof hideCommentHover === 'function') hideCommentHover();
        }
      }
      if (!dragState) return;
      const d = dragState;
      dragState = null;
      viewportEl.classList.remove('panning');
      if (d.type === 'pan') {
        if (commit && d.button === 2 && d.moved) {
          suppressNextContextMenu = true;
          setTimeout(() => { suppressNextContextMenu = false; }, 120);
        }
        if (commit) {
          const [vx, vy] = computeReleaseVelocity(d.samples || [], performance.now());
          startMomentum(vx, vy);
        }
      } else if (d.type === 'artboard') {
        const el = document.getElementById('artboard-' + d.idx);
        if (el) el.classList.remove('dragging');
        if (commit) {
          const v = variants[d.idx];
          const nudged = autoAvoidOverlap ? resolveOverlapFor(d.idx) : false;
          const p = artboardPos[d.idx];
          if (nudged) {
            renderLineageEdges();
            scheduleSaveLayout();
            showToast('已自动避开重叠画板（可在右上「⋯」切为自由叠放）', 2000);
          }
          syncOverlapUI();
          layoutMinimap();
          if (v && p && SERVER_CFG.enabled) {
            persistMetaPatch(v.key, { pos: { x: Math.round(p.x), y: Math.round(p.y) } });
          }
        }
      }
    }
    viewportEl.addEventListener('pointerdown', (e) => {
      const isBlank = e.target === viewportEl || e.target === worldEl;
      const middleOrRight = e.button === 1 || e.button === 2;
      if (middleOrRight || spaceDown || isBlank) {
        clearNavPeek(true);
        if (e.button === 2) e.preventDefault();
        stopCamAnim();
        const now = performance.now();
        dragState = {
          type: 'pan',
          button: e.button,
          moved: false,
          startX: e.clientX,
          startY: e.clientY,
          origX: cam.x,
          origY: cam.y,
          samples: [[now, e.clientX, e.clientY]]
        };
        viewportEl.classList.add('panning');
        viewportEl.setPointerCapture(e.pointerId);
      }
    });
    viewportEl.addEventListener('contextmenu', (e) => {
      if (suppressNextContextMenu || e.target === viewportEl || e.target === worldEl) {
        suppressNextContextMenu = false;
        e.preventDefault();
      }
    });
    window.addEventListener('pointermove', (e) => {
      if (!dragState) return;
      if (dragState.type === 'pan') {
        if (!dragState.moved && Math.hypot(e.clientX - dragState.startX, e.clientY - dragState.startY) >= 4) {
          dragState.moved = true;
        }
        cam.x = dragState.origX + (e.clientX - dragState.startX);
        cam.y = dragState.origY + (e.clientY - dragState.startY);
        const now = performance.now();
        dragState.samples.push([now, e.clientX, e.clientY]);
        if (dragState.samples.length > 16) dragState.samples.shift();
        scheduleCamera();
      } else if (dragState.type === 'artboard') {
        const dx = (e.clientX - dragState.startX) / cam.scale;
        const dy = (e.clientY - dragState.startY) / cam.scale;
        const p = { x: dragState.origX + dx, y: dragState.origY + dy };
        artboardPos[dragState.idx] = p;
        const el = document.getElementById('artboard-' + dragState.idx);
        if (el) el.style.transform = `translate(${p.x}px, ${p.y}px)`;
        renderLineageEdges();
        layoutMinimap();
        scheduleSaveLayout();
      }
    });
    window.addEventListener('pointerup', () => resetTransientInteraction(true));
    window.addEventListener('pointercancel', () => resetTransientInteraction(false));
    window.addEventListener('blur', () => resetTransientInteraction(false));
    document.addEventListener('visibilitychange', () => {
      if (document.hidden) resetTransientInteraction(false);
    });
    viewportEl.addEventListener('wheel', (e) => {
      const { dx, dy, pinch } = normalizeWheel(e);
      if (!pinch && e.target.closest && e.target.closest('.ab-parent-list, .more-menu')) return;
      const insidePhone = e.target.closest && e.target.closest('.phone');
      if (insidePhone && !pinch && !e.shiftKey && Math.abs(dx) > Math.abs(dy) && canConsumeHorizontalWheel(e.target, insidePhone, dx)) return;
      e.preventDefault();
      stopCamAnim();
      if (pinch) {
        const factor = Math.exp(-_clamp(dy, -30, 30) * 0.01);
        zoomAt(e.clientX, e.clientY, factor, true);
      } else {
        cam.x -= dx;
        cam.y -= dy;
        scheduleCamera();
      }
    }, { passive: false });
    viewportEl.addEventListener('gesturestart', (e) => {
      e.preventDefault();
      stopCamAnim();
      _gestureActive = true;
      _gestureBaseZ = cam.scale;
    }, { passive: false });
    viewportEl.addEventListener('gesturechange', (e) => {
      e.preventDefault();
      if (!_gestureActive) return;
      const target = _gestureBaseZ * e.scale;
      zoomAt(e.clientX, e.clientY, rubberScale(target) / cam.scale, true);
    }, { passive: false });
    viewportEl.addEventListener('gestureend', (e) => {
      e.preventDefault();
      _gestureActive = false;
      settleZoomLimits(e.clientX, e.clientY);
    }, { passive: false });

    window.addEventListener('keydown', (e) => {
      const activeEl = document.activeElement;
      const tag = activeEl?.tagName;
      const inInput = ['INPUT', 'TEXTAREA', 'SELECT'].includes(tag) || !!activeEl?.isContentEditable;
      if (inInput) return;
      if (e.key === '0' && (e.metaKey || e.ctrlKey)) { e.preventDefault(); fitAll(true); return; }
      if (e.metaKey || e.ctrlKey || e.altKey) return;
      if (toolMode === 'comment' && e.key === 'Tab' && cycleCommentLayer(e.shiftKey ? -1 : 1)) {
        e.preventDefault();
        return;
      }
      if (e.code === 'Space') {
        if (!['BUTTON', 'A', 'SUMMARY'].includes(tag)) e.preventDefault();
        spaceDown = true;
        viewportEl.classList.add('space-ready');
        return;
      }
      if (e.key === 'c' || e.key === 'C') setTool(toolMode === 'comment' ? 'browse' : 'comment');
      if (e.key === 'e' || e.key === 'E') setTool(toolMode === 'edit' ? 'browse' : 'edit');
      if (e.key === 's' || e.key === 'S') setTool(toolMode === 'sort' ? 'browse' : 'sort');
      if (e.key === 'h' || e.key === 'H') { e.preventDefault(); togglePinsVisible(); return; }
      if (e.key === 'm' || e.key === 'M') { e.preventDefault(); toggleCompareSync(); return; }
      if (e.key === 'g' || e.key === 'G') { e.preventDefault(); toggleFoldGuide(); return; }
      if (_mobileModalOpen && e.key === 'Escape') { e.preventDefault(); closeMobileModal(); return; }
      if (focusIdx >= 0) {
        if (e.key === 'Escape') { closeFocusOverlay(); return; }
        if (e.key === 'ArrowLeft') { stepFocus(-1); return; }
        if (e.key === 'ArrowRight') { stepFocus(1); return; }
        return;
      }
      if (e.key === 'v' || e.key === 'V' || e.key === 'Escape') {
        closeCommentPopover();
        closeTextPopover();
        closePinClusterMenu();
        closeAbMenu();
        closeMoreMenu();
        if (e.key === 'Escape' && trashDrawerOpen) toggleTrashDrawer(false);
        if (e.key === 'Escape' && navPeek) clearNavPeek(true);
        setTool('browse');
      }
      if (e.key === '+' || e.key === '=') { e.preventDefault(); zoomStep(1); return; }
      if (e.key === '-' || e.key === '_') { e.preventDefault(); zoomStep(-1); return; }
      if (e.shiftKey && (e.code === 'Digit0' || e.key === ')')) { e.preventDefault(); zoomToPreset(1); return; }
      if (e.shiftKey && (e.code === 'Digit1' || e.key === '!')) { e.preventDefault(); fitAll(true); return; }
      if (e.shiftKey && (e.code === 'Digit2' || e.key === '@')) { e.preventDefault(); focusArtboard(selectedVariantIdx); return; }
    });
    window.addEventListener('keyup', (e) => {
      if (e.code === 'Space') { spaceDown = false; viewportEl.classList.remove('space-ready'); }
    });

    function startArtboardDrag(e, idx) {
      if (e.target.closest('.ab-hover-bar, .ab-menu, button, details, summary, input, select')) return;
      e.stopPropagation();
      selectArtboard(idx);
      const p = artboardPos[idx] || { x: 0, y: 0 };
      const el = document.getElementById('artboard-' + idx);
      if (el) el.classList.add('dragging');
      dragState = { type: 'artboard', idx, startX: e.clientX, startY: e.clientY, origX: p.x, origY: p.y };
    }

    /* ---------- Variant Rendering & Clean Serialization ---------- */
    function renderArtboardBar(idx) {
      const v = variants[idx];
      const isPatch = isPatchVariant(v);
      const r = v.report || { ok: true, error_count: 0, warning_count: 0, size_kb: 0, errors: [], warnings: [] };
      const headEl = document.getElementById('ab-head-' + idx);
      if (!headEl) return;
      let lampClass = 'ok';
      let lampText = '0 errors';
      if (r.error_count > 0) {
        lampClass = 'err';
        lampText = r.error_count + ' 禁区';
      } else if (r.warning_count > 0) {
        lampClass = 'warn';
        lampText = '0 err · ' + r.warning_count + ' 提醒';
      }
      const allItems = [
        ...(r.errors || []).map(x => '<li><strong>ERROR L' + x.line + ' [' + x.code + ']</strong>: ' + escapeHtml(x.message) + '</li>'),
        ...(r.warnings || []).map(x => '<li><strong>WARN L' + x.line + ' [' + x.code + ']</strong>: ' + escapeHtml(x.message) + '</li>')
      ];
      const issuesHtml = allItems.length
        ? '<details class="issues"' + (r.error_count > 0 ? ' open' : '') + '><summary>校验明细（' + allItems.length + '）</summary><ul>' + allItems.join('') + '</ul></details>'
        : '';
      const dataImgBadge = v.localDataImages > 0
        ? '<div class="ab-notice">含 ' + v.localDataImages + ' 张本地预览图（data: URL 会被公众号过滤，发布前请替换为图床 / 素材库 URL）</div>'
        : '';
      const serverSyncBadge = v.pendingServerSnippet !== null
        ? '<div class="ab-notice sync"><span>磁盘源文件已更新</span><button type="button" class="ab-btn save" onclick="acceptServerUpdate(' + idx + ')">加载最新</button></div>'
        : '';
      const activePv = getActivePreviewForParent(v.key);
      const previewBanner = activePv
        ? `<div class="ab-notice preview"><span>正在预览局部方案「${escapeHtml(activePv.patchLabel)}」（未写盘）</span><span class="pv-btns"><button type="button" class="ab-btn" onclick="clearPatchPreview('${escapeHtml(v.key)}')">退出预览</button>${SERVER_CFG.enabled ? `<button type="button" class="ab-btn merge" onclick="mergePatchVariant(${activePv.patchIdx})">采纳并合并</button>` : ''}</span></div>`
        : '';
      const copyClass = isPatch ? 'ab-menu-item muted' : (r.error_count > 0 ? 'ab-act-btn primary blocked' : 'ab-act-btn primary');
      const copyShortLabel = r.error_count > 0 ? '复制!' : '复制';
      const copyTitle = r.error_count > 0 ? '含报错项，点击仍可复制公众号富文本' : '复制公众号富文本';
      const dirtyRowHtml = v.dirty
        ? `<div class="ab-dirty-row"><span class="ab-dirty-label">● 已改 ${v.editCount} 处</span><span class="ab-dirty-btns">${SERVER_CFG.enabled ? '<button type="button" class="ab-btn save" onclick="saveVariantToDisk(' + idx + ')">写回源文件</button>' : ''}<button type="button" class="ab-btn" onclick="resetVariant(' + idx + ')">还原</button></span></div>`
        : '';
      const dirtyTag = v.dirty ? ' <span style="color:var(--accent);">● 已改' + v.editCount + '</span>' : '';
      const patchBadge = isPatch
        ? `<span class="patch-badge" title="局部碎片：仅替换原稿对应模块">局部 · ${escapeHtml(v.patch.targetLabel || ('模块 ' + (Number(v.patch.targetIndex || 0) + 1)))}</span>`
        : '';
      const m = getMeta(v.key);
      const dec = m.decision || '';
      const segBtns = [
        ['adopt', '采纳'],
        ['keep', '保留'],
        ['reject', '弃用']
      ].map(([k, txt]) => `<button type="button" class="ab-seg-btn ${k}${dec === k ? ' active' : ''}" onclick="setVariantDecision(${idx}, '${k}', event)" aria-pressed="${dec === k ? 'true' : 'false'}">${dec === k ? '<span class="ab-seg-dot"></span>' : ''}${txt}</button>`).join('');
      const effParent = getEffectiveParentKey(v);
      const parentObj = effParent ? variants.find(ov => ov.key === effParent) : null;
      const parentParsed = parentObj ? splitVariantLabel(parentObj.label) : { title: '无上游', sub: '独立根方案' };
      const checkSvg = '<svg class="ab-parent-check" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"><polyline points="20 6 9 17 4 12"/></svg>';
      const parentSectionHtml = variants.length > 1
        ? `<div class="ab-menu-section">上游来源（血缘连线）</div>
           <button type="button" class="ab-parent-trigger" id="ab-parent-trigger-${idx}" aria-expanded="false" onclick="toggleAbParentList(${idx}, event)">
             <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round" style="color:var(--muted);flex-shrink:0;"><path d="M9 14 4 9l5-5"/><path d="M4 9h10.5a5.5 5.5 0 0 1 0 11H11"/></svg>
             <span class="ab-parent-trigger-body">
               <span class="ab-parent-trigger-title">${escapeHtml(parentParsed.title)}</span>
               ${parentParsed.sub ? `<span class="ab-parent-trigger-sub">${escapeHtml(parentParsed.sub)}</span>` : ''}
             </span>
             <svg class="ab-parent-chev" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><polyline points="6 9 12 15 18 9"/></svg>
           </button>
           <div class="ab-parent-list" id="ab-parent-list-${idx}" role="listbox">
             <button type="button" class="ab-parent-opt${!effParent ? ' active' : ''}" role="option" aria-selected="${!effParent ? 'true' : 'false'}" onclick="selectAbParent(${idx}, -1, event)">
               <span class="ab-parent-opt-text">
                 <span class="ab-parent-opt-title">无上游</span>
                 <span class="ab-parent-opt-sub">独立根方案</span>
               </span>
               ${!effParent ? checkSvg : ''}
             </button>
             <div class="ab-menu-sep"></div>
             ${variants.map((ov, j) => {
               if (j === idx) return '';
               const p = splitVariantLabel(ov.label);
               const isSel = effParent === ov.key;
               return `<button type="button" class="ab-parent-opt${isSel ? ' active' : ''}" role="option" aria-selected="${isSel ? 'true' : 'false'}" onclick="selectAbParent(${idx}, ${j}, event)">
                 <span class="ab-parent-opt-text">
                   <span class="ab-parent-opt-title">${escapeHtml(p.title)}</span>
                   ${p.sub ? `<span class="ab-parent-opt-sub">${escapeHtml(p.sub)}</span>` : ''}
                 </span>
                 ${isSel ? checkSvg : ''}
               </button>`;
             }).join('')}
           </div>
           <div class="ab-menu-sep"></div>`
        : '';
      const isPreviewingSelf = isPatch && activePatchPreviews[v.patch.parentKey] && activePatchPreviews[v.patch.parentKey].patchKey === v.key;
      const primaryActionHtml = isPatch
        ? `<button type="button" class="ab-act-btn soft-teal${isPreviewingSelf ? ' active' : ''}" onclick="togglePatchPreview(${idx})" title="临时替换到原稿对应模块预览，不写盘">${isPreviewingSelf ? '还原' : '套用'}</button>`
          + (SERVER_CFG.enabled ? `<button type="button" class="ab-act-btn merge" onclick="mergePatchVariant(${idx})" title="替换原稿对应模块并归档同组碎片（自动备份 .bak）">合并</button>` : '')
        : `<button type="button" class="${copyClass}" onclick="copyVariant(${idx})" title="${copyTitle}">${copyShortLabel}</button>`;
      const branchBtnHtml = isPatch
        ? ''
        : `<button type="button" class="ab-icon-btn branch" onclick="openBranchComposer(${idx}, this, event)" title="衍生对比方案" aria-label="衍生对比方案"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round"><line x1="6" y1="3" x2="6" y2="15"/><circle cx="18" cy="6" r="3"/><circle cx="6" cy="18" r="3"/><path d="M18 9a9 9 0 0 1-9 9"/></svg></button>`;
      const patchCopyMenuHtml = isPatch
        ? `<button type="button" class="ab-menu-item muted" onclick="closeAbMenu();copyVariant(${idx})"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round"><rect x="9" y="9" width="13" height="13" rx="2"/><path d="M5 15H4a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v1"/></svg><span>复制（请先合并）</span></button>`
        : '';
      const groupMetaHtml = v.group
        ? `<div class="ab-menu-meta"><span>分组</span><span class="ab-menu-meta-val" title="${escapeHtml(v.group)}">${escapeHtml(v.group)}</span></div>`
        : '';
      const trashLabel = SERVER_CFG.enabled ? '移入回收站' : '隐藏此方案';
      const isInCompare = compareKeys.includes(v.key);
      const compareMenuHtml = `<button type="button" class="ab-menu-item" onclick="closeAbMenu();toggleCompareKey(${idx})"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round"><rect x="3" y="4" width="7" height="16" rx="1.5"/><rect x="14" y="4" width="7" height="16" rx="1.5"/></svg><span>${isInCompare ? '移出同步对比' : '加入同步对比'}</span></button>`;
      const menuOpen = openAbMenuIdx === idx;
      headEl.innerHTML = `
        <div class="ab-top" title="拖曳摆位 · 双击逐张看" ondblclick="openFocusOverlay(${idx})">
          <span class="ab-title"><span class="drag-grip">::</span><span class="ab-title-text">${escapeHtml(v.label)}</span>${patchBadge}${dirtyTag}<span class="ab-size">${r.size_kb || (new Blob([v.snippet]).size / 1024).toFixed(1)}KB</span></span>
          <span class="lamp ${lampClass}">${lampText}</span>
        </div>
        ${previewBanner}
        ${serverSyncBadge}
        ${dataImgBadge}
        ${issuesHtml}
        <div class="ab-hover-bar">
          <div class="ab-hover-inner">
            <div class="ab-bar-row">
              <div class="ab-seg" role="group" aria-label="方案决策">${segBtns}</div>
              <div class="ab-bar-right">
                ${primaryActionHtml}
                <button type="button" class="ab-icon-btn" onclick="openFocusOverlay(${idx})" title="逐张看" aria-label="逐张看"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round"><polyline points="15 3 21 3 21 9"/><polyline points="9 21 3 21 3 15"/><line x1="21" y1="3" x2="14" y2="10"/><line x1="3" y1="21" x2="10" y2="14"/></svg></button>
                ${branchBtnHtml}
                <div class="ab-more-wrap">
                  <button type="button" class="ab-icon-btn ab-more-trigger${menuOpen ? ' active' : ''}" id="ab-more-btn-${idx}" aria-haspopup="menu" aria-expanded="${menuOpen ? 'true' : 'false'}" onclick="toggleAbMenu(${idx}, event)" title="更多操作" aria-label="更多操作"><svg viewBox="0 0 24 24" fill="currentColor"><circle cx="5" cy="12" r="1.8"/><circle cx="12" cy="12" r="1.8"/><circle cx="19" cy="12" r="1.8"/></svg></button>
                  <div class="ab-menu${menuOpen ? ' open' : ''}" id="ab-menu-${idx}" role="menu" onclick="event.stopPropagation()">
                    ${parentSectionHtml}
                    ${patchCopyMenuHtml}
                    <button type="button" class="ab-menu-item${isPatch ? ' muted' : ''}" onclick="closeAbMenu();downloadVariant(${idx})"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round"><path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"/><polyline points="7 10 12 15 17 10"/><line x1="12" y1="15" x2="12" y2="3"/></svg><span>${isPatch ? '导出 HTML（需先合并）' : '导出 HTML'}</span></button>
                    <button type="button" class="ab-menu-item" onclick="closeAbMenu();replayVariant(${idx})"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round"><path d="M3 12a9 9 0 1 0 3-6.7L3 8"/><path d="M3 3v5h5"/></svg><span>重播动画</span></button>
                    ${compareMenuHtml}
                    ${groupMetaHtml}
                    <div class="ab-menu-sep"></div>
                    <button type="button" class="ab-menu-item danger" onclick="closeAbMenu();trashVariant(${idx})"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round"><polyline points="3 6 5 6 21 6"/><path d="M19 6l-1 14a2 2 0 0 1-2 2H8a2 2 0 0 1-2-2L5 6"/><path d="M10 11v6"/><path d="M14 11v6"/><path d="M9 6V4a1 1 0 0 1 1-1h4a1 1 0 0 1 1 1v2"/></svg><span>${trashLabel}</span></button>
                  </div>
                </div>
              </div>
            </div>
            ${dirtyRowHtml}
          </div>
        </div>
      `;
      applyDecisionClass(idx);
    }

    function renderAllArtboards() {
      worldEl.innerHTML = variants.map((v, idx) => {
        const metaPos = getMeta(v.key).pos;
        const p = artboardPos[idx] || (metaPos && typeof metaPos.x === 'number' ? metaPos : { x: idx * (currentVp + 64), y: 0 });
        artboardPos[idx] = p;
        const isPatch = isPatchVariant(v);
        const parentIdx = isPatch ? findVariantIdxByKey(v.patch.parentKey) : -1;
        const parentName = parentIdx >= 0 ? variants[parentIdx].label : (isPatch ? (v.patch.parent || '原稿') : '');
        const topProse = (FULL_ARTICLE || isPatch) ? '' : '<p class="prose muted">（上方正文上下文占位：确认模块与正文的留白与节奏。）</p>';
        const botProse = (FULL_ARTICLE || isPatch) ? '' : '<p class="prose muted" style="margin-top:12px;">（下方正文上下文占位：核心文字建议保留真实 HTML。）</p>';
        const phoneHead = isPatch
          ? `<div class="patch-strip"><span><strong>局部片段</strong> · ${escapeHtml(v.patch.targetLabel || ('模块 ' + (Number(v.patch.targetIndex || 0) + 1)))}</span><span>← ${escapeHtml(parentName)}</span></div>`
          : `<header class="wechat-head">
                <h1 class="wechat-title">${escapeHtml(TITLE)}</h1>
                <div class="wechat-sub">${escapeHtml(v.label)}${v.group ? ' · ' + escapeHtml(v.group) : ''} · 公众号草稿模拟</div>
              </header>`;
        return `
          <section class="artboard${isPatch ? ' is-patch' : ''}" id="artboard-${idx}" data-idx="${idx}" data-key="${escapeHtml(v.key)}" style="transform:translate(${p.x}px, ${p.y}px);" onpointerenter="setHoveredVariant(${idx})" onpointerleave="clearHoveredVariant(${idx})">
            <div class="artboard-head" id="ab-head-${idx}" onpointerdown="startArtboardDrag(event, ${idx})"></div>
            <div class="phone-wrap">
              <main class="phone" id="phone-${idx}" data-idx="${idx}" onpointerdown="selectArtboard(${idx})">
                ${phoneHead}
                <article class="article-body" style="${isPatch ? 'padding:8px;' : ''}">
                  ${topProse}
                  <div id="stage-${idx}" class="stage-host" data-idx="${idx}"></div>
                  ${botProse}
                </article>
                <div class="pin-layer" id="pin-layer-${idx}"></div>
                ${isPatch ? '' : `<div class="wx-fold-layer" id="fold-layer-${idx}"></div>`}
              </main>
              <div class="pin-rail" id="pin-rail-${idx}"></div>
            </div>
          </section>
        `;
      }).join('');
      variants.forEach((_, idx) => {
        renderArtboardBar(idx);
        mountVariant(idx);
      });
      syncGroupFilterOptions();
      applyFilters();
      renderPins();
      renderLineageEdges();
      renderFoldGuides();
      syncArtboardResizeObserver();
    }

    function getCleanSectionContainer(doc) {
      const topSections = Array.from(doc.body.children).filter(el => el.tagName === 'SECTION');
      if (topSections.length > 1) return { container: doc.body, sections: topSections };
      if (topSections.length === 1) {
        const inner = Array.from(topSections[0].children).filter(el => el.tagName === 'SECTION');
        if (inner.length > 1) return { container: topSections[0], sections: inner };
      }
      return { container: doc.body, sections: topSections };
    }

    function mountVariant(idx) {
      const stage = document.getElementById('stage-' + idx);
      if (!stage) return;
      delete stage.dataset.editHintsReady;
      if (toolMode === 'sort') {
        const frag = document.createDocumentFragment();
        const parser = new DOMParser();
        const doc = parser.parseFromString(variants[idx].snippet, 'text/html');
        const { sections } = getCleanSectionContainer(doc);
        if (sections.length <= 1) {
          stage.innerHTML = variants[idx].snippet;
          const note = document.createElement('div');
          note.className = 'ab-notice';
          note.style.marginTop = '8px';
          note.textContent = '当前仅识别到 ' + sections.length + ' 个顶层 <section> 模块，无需排序（不拆 SVG 内部节点，防止破坏 SMIL ID 引用）。';
          stage.appendChild(note);
          applyStageSmil(stage, shouldPlayStage(idx), true);
          return;
        }
        sections.forEach((sec, sIdx) => {
          const wrap = document.createElement('div');
          wrap.className = 'sort-block';
          wrap.draggable = true;
          wrap.dataset.vidx = String(idx);
          wrap.dataset.sidx = String(sIdx);
          const bar = document.createElement('div');
          bar.className = 'sort-bar';
          const titleText = (sec.textContent || '').replace(/\s+/g, ' ').trim().slice(0, 18) || (sec.querySelector('svg') ? 'SVG 互动模块' : '内容块');
          bar.innerHTML = `<span>#${sIdx + 1} · ${escapeHtml(titleText)}</span>`
            + `<span class="sort-bar-btns">`
            + `<button type="button" ${sIdx === 0 ? 'disabled' : ''} onclick="moveTopSection(${idx}, ${sIdx}, -1)">上移</button>`
            + `<button type="button" ${sIdx === sections.length - 1 ? 'disabled' : ''} onclick="moveTopSection(${idx}, ${sIdx}, 1)">下移</button>`
            + `</span>`;
          wrap.appendChild(bar);
          const bodyClone = document.createElement('div');
          bodyClone.innerHTML = sec.outerHTML;
          wrap.appendChild(bodyClone);
          wrap.addEventListener('dragstart', (e) => {
            e.dataTransfer.setData('text/plain', JSON.stringify({ vidx: idx, from: sIdx }));
          });
          wrap.addEventListener('dragover', (e) => {
            e.preventDefault();
            wrap.classList.add('drag-over');
          });
          wrap.addEventListener('dragleave', () => wrap.classList.remove('drag-over'));
          wrap.addEventListener('drop', (e) => {
            e.preventDefault();
            wrap.classList.remove('drag-over');
            try {
              const payload = JSON.parse(e.dataTransfer.getData('text/plain') || '{}');
              if (payload.vidx === idx && typeof payload.from === 'number' && payload.from !== sIdx) {
                reorderTopSection(idx, payload.from, sIdx);
              }
            } catch (err) {}
          });
          frag.appendChild(wrap);
        });
        stage.replaceChildren(frag);
        applyStageSmil(stage, shouldPlayStage(idx), true);
        return;
      }
      const v = variants[idx];
      let htmlToMount = v.snippet;
      const activePv = getActivePreviewForParent(v.key);
      if (activePv && variants[activePv.patchIdx]) {
        const doc = new DOMParser().parseFromString(v.snippet, 'text/html');
        const modules = getPatchModuleList(doc.body);
        const tIdx = Number(activePv.targetIndex || 0);
        if (modules[tIdx]) {
          const pDoc = new DOMParser().parseFromString(stripPatchComment(variants[activePv.patchIdx].snippet), 'text/html');
          const pNodes = Array.from(pDoc.body.children);
          if (pNodes.length === 1) modules[tIdx].replaceWith(pNodes[0]);
          else if (pNodes.length > 1) modules[tIdx].replaceWith(...pNodes);
          htmlToMount = doc.body.innerHTML;
        }
      }
      stage.innerHTML = htmlToMount;
      markHScrollContainers(stage);
      if (toolMode === 'edit') attachEditVisualHints(stage);
      applyStageSmil(stage, shouldPlayStage(idx), true);
    }

    function attachEditVisualHints(stage) {
      stage.querySelectorAll('h1,h2,h3,h4,p,span,div,text,tspan,a,li,strong').forEach(el => {
        const hasOwnText = Array.from(el.childNodes).some(n => n.nodeType === 3 && n.textContent.trim().length > 0);
        if (hasOwnText) el.setAttribute('data-editable-hover', '1');
      });
      stage.dataset.editHintsReady = '1';
    }

    function markVariantDirty(idx, newSnippet, msg) {
      const v = variants[idx];
      v.snippet = newSnippet;
      v.dirty = true;
      v.editCount += 1;
      v.localDataImages = countDataImages(newSnippet);
      renderArtboardBar(idx);
      mountVariant(idx);
      if (msg) showToast(msg);
    }

    function moveTopSection(idx, sIdx, delta) {
      reorderTopSection(idx, sIdx, sIdx + delta);
    }
    function reorderTopSection(idx, from, to) {
      const doc = new DOMParser().parseFromString(variants[idx].snippet, 'text/html');
      const { container, sections } = getCleanSectionContainer(doc);
      if (from < 0 || to < 0 || from >= sections.length || to >= sections.length || from === to) return;
      const moved = sections[from];
      const target = sections[to];
      if (from < to) container.insertBefore(moved, target.nextSibling);
      else container.insertBefore(moved, target);
      markVariantDirty(idx, doc.body.innerHTML, '已调整顶层模块顺序');
    }

    function resetVariant(idx) {
      const v = variants[idx];
      v.snippet = v.origSnippet;
      v.dirty = false;
      v.editCount = 0;
      v.pendingServerSnippet = null;
      v.localDataImages = countDataImages(v.snippet);
      renderArtboardBar(idx);
      mountVariant(idx);
      showToast('已还原「' + v.label + '」');
    }
    function acceptServerUpdate(idx) {
      const v = variants[idx];
      if (v.pendingServerSnippet === null) return;
      v.snippet = v.pendingServerSnippet;
      v.origSnippet = v.pendingServerSnippet;
      v.pendingServerSnippet = null;
      v.dirty = false;
      v.editCount = 0;
      v.localDataImages = countDataImages(v.snippet);
      renderArtboardBar(idx);
      mountVariant(idx);
      showToast('已加载磁盘最新版本');
    }

    /* ---------- Inline Text Edit (DOM path mapped to clean snippet) ---------- */
    function getElementPath(root, target) {
      const path = [];
      let cur = target;
      while (cur && cur !== root) {
        const parent = cur.parentNode;
        if (!parent) return null;
        const index = Array.from(parent.children).indexOf(cur);
        if (index < 0) return null;
        path.unshift(index);
        cur = parent;
      }
      return cur === root ? path : null;
    }
    function resolveElementPath(root, path) {
      let cur = root;
      for (const i of path) {
        if (!cur || !cur.children || !cur.children[i]) return null;
        cur = cur.children[i];
      }
      return cur;
    }

    /* ---------- Swipe Drag-to-Scroll (Horizontal + Focus Vertical Grab, Axis Lock & Inertia) ---------- */
    let _hScrollDrag = null;
    let _hScrollAnimId = 0;
    let _vScrollAnimId = 0;
    let _vBarHideTimer = 0;
    let _suppressHScrollClickUntil = 0;
    let _syncingHScroll = false;

    function getFocusFitScale() {
      const wrap = document.getElementById('focus-phone-wrap');
      const s = Number(wrap?.dataset?.fitScale || 1);
      return s > 0.05 ? s : 1;
    }
    function hideFocusVBarSoon(ms = 700) {
      if (_vBarHideTimer) clearTimeout(_vBarHideTimer);
      _vBarHideTimer = setTimeout(() => {
        _vBarHideTimer = 0;
        const bar = document.getElementById('focus-vbar');
        if (bar && !(_hScrollDrag && _hScrollDrag.axis === 'v') && !_vScrollAnimId) {
          bar.classList.remove('is-scrolling');
        }
      }, ms);
    }
    function updateFocusVBar(show = true) {
      const scroller = document.getElementById('focus-scroll-area');
      const bar = document.getElementById('focus-vbar');
      const thumb = document.getElementById('focus-vbar-thumb');
      const phone = document.getElementById('focus-phone');
      if (!scroller || !bar || !thumb || !phone) return;
      if (!phone.classList.contains('has-wx-chrome')) {
        bar.classList.remove('is-scrolling');
        return;
      }
      const ch = scroller.clientHeight;
      const sh = scroller.scrollHeight;
      const maxScroll = sh - ch;
      if (maxScroll <= 2 || ch <= 0) {
        bar.classList.remove('is-scrolling');
        return;
      }
      const trackH = Math.max(0, bar.clientHeight || (ch - 8));
      const thumbH = Math.max(24, Math.round((ch / sh) * trackH));
      const travel = Math.max(0, trackH - thumbH);
      const y = travel * Math.max(0, Math.min(1, scroller.scrollTop / maxScroll));
      thumb.style.height = thumbH + 'px';
      thumb.style.transform = `translateY(${y.toFixed(1)}px)`;
      if (show) {
        bar.classList.add('is-scrolling');
        hideFocusVBarSoon(700);
      }
    }
    function stopFocusVMomentum() {
      if (_vScrollAnimId) {
        cancelAnimationFrame(_vScrollAnimId);
        _vScrollAnimId = 0;
      }
    }
    function startFocusVMomentum(el, vyScroll) {
      stopFocusVMomentum();
      const speed = Math.abs(vyScroll);
      if (speed < 0.08 || _reducedMotion()) {
        hideFocusVBarSoon(550);
        return;
      }
      const maxScroll = el.scrollHeight - el.clientHeight;
      if (maxScroll <= 0) return;
      const tau = -1 / Math.log(CAM_RATE);
      const duration = Math.min(1800, tau * Math.log(speed / 0.015));
      const startTop = el.scrollTop;
      const t0 = performance.now();
      const tick = (now) => {
        if (!el.isConnected || focusIdx < 0) {
          _vScrollAnimId = 0;
          hideFocusVBarSoon(400);
          return;
        }
        const elapsed = Math.max(0, now - t0);
        const k = tau * (1 - Math.exp(-Math.min(elapsed, duration) / tau));
        const nextTop = Math.max(0, Math.min(maxScroll, startTop + vyScroll * k));
        el.scrollTop = nextTop;
        updateFocusVBar(true);
        if (elapsed >= duration || nextTop === 0 || nextTop === maxScroll) {
          _vScrollAnimId = 0;
          hideFocusVBarSoon(700);
          return;
        }
        _vScrollAnimId = requestAnimationFrame(tick);
      };
      _vScrollAnimId = requestAnimationFrame(tick);
    }

    function isHScrollable(el) {
      if (!el || el.nodeType !== 1) return false;
      const ov = getComputedStyle(el).overflowX;
      if (ov !== 'auto' && ov !== 'scroll' && ov !== 'overlay') return false;
      return el.scrollWidth > el.clientWidth + 1;
    }
    function markHScrollContainers(stage) {
      if (!stage) return;
      stage.querySelectorAll('[data-hscroll]').forEach(el => el.removeAttribute('data-hscroll'));
      stage.querySelectorAll('*').forEach(el => {
        if (isHScrollable(el)) el.setAttribute('data-hscroll', '1');
      });
    }
    function findHScrollTarget(el, stage) {
      let cur = el;
      while (cur && cur !== stage) {
        if (isHScrollable(cur)) {
          cur.setAttribute('data-hscroll', '1');
          return cur;
        }
        cur = cur.parentElement;
      }
      return null;
    }
    function stopHScrollMomentum() {
      if (_hScrollAnimId) {
        cancelAnimationFrame(_hScrollAnimId);
        _hScrollAnimId = 0;
      }
    }
    function resolvePeerHScroll(srcStage, srcEl, dstStage) {
      const srcPath = getElementPath(srcStage, srcEl);
      if (srcPath) {
        const candidate = resolveElementPath(dstStage, srcPath);
        if (candidate && isHScrollable(candidate)) return candidate;
      }
      const srcAll = Array.from(srcStage.querySelectorAll('[data-hscroll="1"]'));
      const ordinal = srcAll.indexOf(srcEl);
      if (ordinal >= 0) {
        const dstAll = Array.from(dstStage.querySelectorAll('[data-hscroll="1"]'));
        if (dstAll[ordinal] && isHScrollable(dstAll[ordinal])) return dstAll[ordinal];
      }
      return null;
    }
    function syncHScrollToPeers(srcStage, srcEl) {
      if (!compareSync || _syncingHScroll || !srcStage || srcStage.id === 'focus-stage') return;
      const srcIdx = Number(srcStage.dataset.idx);
      const targets = getCompareIndices();
      if (!targets.includes(srcIdx) || targets.length < 2) return;
      const srcMax = srcEl.scrollWidth - srcEl.clientWidth;
      if (srcMax <= 0) return;
      const ratio = srcEl.scrollLeft / srcMax;
      _syncingHScroll = true;
      try {
        targets.forEach(dstIdx => {
          if (dstIdx === srcIdx) return;
          const dstStage = document.getElementById('stage-' + dstIdx);
          if (!dstStage) return;
          const dstEl = resolvePeerHScroll(srcStage, srcEl, dstStage);
          if (!dstEl) return;
          const dstMax = dstEl.scrollWidth - dstEl.clientWidth;
          if (dstMax <= 0) return;
          dstEl.scrollLeft = ratio * dstMax;
        });
      } finally {
        _syncingHScroll = false;
      }
    }
    function startHScrollMomentum(el, stage, vxScroll) {
      stopHScrollMomentum();
      const speed = Math.abs(vxScroll);
      if (speed < 0.08 || _reducedMotion()) return;
      const maxScroll = el.scrollWidth - el.clientWidth;
      if (maxScroll <= 0) return;
      const tau = -1 / Math.log(CAM_RATE);
      const duration = Math.min(1800, tau * Math.log(speed / 0.015));
      const startLeft = el.scrollLeft;
      const t0 = performance.now();
      const tick = (now) => {
        if (!el.isConnected) { _hScrollAnimId = 0; return; }
        const elapsed = Math.max(0, now - t0);
        const k = tau * (1 - Math.exp(-Math.min(elapsed, duration) / tau));
        const nextLeft = Math.max(0, Math.min(maxScroll, startLeft + vxScroll * k));
        el.scrollLeft = nextLeft;
        syncHScrollToPeers(stage, el);
        if (elapsed >= duration || nextLeft === 0 || nextLeft === maxScroll) {
          _hScrollAnimId = 0;
          return;
        }
        _hScrollAnimId = requestAnimationFrame(tick);
      };
      _hScrollAnimId = requestAnimationFrame(tick);
    }
    function finishHScrollDrag(commit) {
      if (!_hScrollDrag) return;
      const d = _hScrollDrag;
      _hScrollDrag = null;
      if (d.el) d.el.classList.remove('is-hdragging');
      if (d.vEl) d.vEl.classList.remove('is-vdragging');
      if (d.moved) {
        _suppressHScrollClickUntil = performance.now() + 260;
        if (commit) {
          const [vx, vy] = computeReleaseVelocity(d.samples, performance.now());
          if (d.axis === 'v' && d.vEl) {
            startFocusVMomentum(d.vEl, -vy / d.scale);
          } else if (d.axis === 'h' && d.el) {
            startHScrollMomentum(d.el, d.stage, -vx / d.scale);
          }
        } else if (d.axis === 'v') {
          hideFocusVBarSoon(550);
        }
      }
    }
    document.addEventListener('pointerdown', (e) => {
      if (e.button !== 0 || spaceDown || e.altKey) return;
      if (e.target.closest && e.target.closest('.ab-hover-bar, .ab-menu, button, input, textarea, select, a, summary, .pin, .pin-region, .pin-cluster, .sort-bar, .wx-sim-top, .wx-sim-bottom')) return;
      const focusArea = e.target.closest && e.target.closest('#focus-scroll-area');
      const stage = e.target.closest && e.target.closest('.stage-host');
      if (focusArea) {
        stopHScrollMomentum();
        stopFocusVMomentum();
        const hEl = (stage && stage.id === 'focus-stage') ? findHScrollTarget(e.target, stage) : null;
        const vEl = isFocusGrabActive() ? focusArea : null;
        if (!hEl && !vEl) return;
        const now = performance.now();
        _hScrollDrag = {
          isFocus: true,
          el: hEl,
          vEl,
          stage: hEl ? stage : null,
          axis: null,
          scale: getFocusFitScale(),
          pointerId: e.pointerId,
          startX: e.clientX,
          startY: e.clientY,
          startLeft: hEl ? hEl.scrollLeft : 0,
          startTop: vEl ? vEl.scrollTop : 0,
          moved: false,
          samples: [[now, e.clientX, e.clientY]]
        };
        return;
      }
      if (!stage || toolMode !== 'browse') return;
      const scroller = findHScrollTarget(e.target, stage);
      if (!scroller) return;
      stopHScrollMomentum();
      const now = performance.now();
      _hScrollDrag = {
        isFocus: false,
        el: scroller,
        vEl: null,
        stage,
        axis: 'h',
        scale: cam.scale || 1,
        pointerId: e.pointerId,
        startX: e.clientX,
        startY: e.clientY,
        startLeft: scroller.scrollLeft,
        startTop: 0,
        moved: false,
        samples: [[now, e.clientX, e.clientY]]
      };
    });
    window.addEventListener('pointermove', (e) => {
      if (!_hScrollDrag || e.pointerId !== _hScrollDrag.pointerId) return;
      const d = _hScrollDrag;
      const dx = e.clientX - d.startX;
      const dy = e.clientY - d.startY;
      if (!d.moved) {
        if (!d.isFocus) {
          if (Math.abs(dx) < 5) return;
          d.axis = 'h';
        } else {
          if (Math.hypot(dx, dy) < 5) return;
          if (d.el && d.vEl) {
            d.axis = Math.abs(dy) > Math.abs(dx) * 1.1 ? 'v' : 'h';
          } else {
            d.axis = d.vEl ? 'v' : 'h';
          }
        }
        d.moved = true;
        if (d.axis === 'v' && d.vEl) {
          d.vEl.classList.add('is-vdragging');
          hideRatioBadge();
        } else if (d.axis === 'h' && d.el) {
          d.el.classList.add('is-hdragging');
        }
        const sel = window.getSelection && window.getSelection();
        if (sel && sel.removeAllRanges) sel.removeAllRanges();
      }
      if (d.axis === 'v' && d.vEl) {
        d.vEl.scrollTop = d.startTop - dy / d.scale;
        updateFocusVBar(true);
      } else if (d.axis === 'h' && d.el) {
        d.el.scrollLeft = d.startLeft - dx / d.scale;
        syncHScrollToPeers(d.stage, d.el);
      }
      const now = performance.now();
      d.samples.push([now, e.clientX, e.clientY]);
      if (d.samples.length > 16) d.samples.shift();
    });
    window.addEventListener('pointerup', (e) => {
      if (_hScrollDrag && e.pointerId === _hScrollDrag.pointerId) finishHScrollDrag(true);
    });
    window.addEventListener('pointercancel', (e) => {
      if (_hScrollDrag && e.pointerId === _hScrollDrag.pointerId) finishHScrollDrag(false);
    });
    window.addEventListener('blur', () => finishHScrollDrag(false));
    document.addEventListener('dragstart', (e) => {
      if (e.target.closest && (e.target.closest('[data-hscroll="1"]') || (isFocusGrabActive() && e.target.closest('#focus-scroll-area')))) {
        e.preventDefault();
      }
    });
    document.addEventListener('wheel', () => {
      if (_hScrollAnimId) stopHScrollMomentum();
      if (_vScrollAnimId) stopFocusVMomentum();
    }, { passive: true, capture: true });
    document.addEventListener('scroll', (e) => {
      if (!compareSync || _syncingHScroll || _hScrollDrag) return;
      const el = e.target;
      if (!el || el.nodeType !== 1 || !el.closest) return;
      const stage = el.closest('.stage-host');
      if (!stage || stage.id === 'focus-stage') return;
      if (isHScrollable(el)) syncHScrollToPeers(stage, el);
    }, { passive: true, capture: true });
    document.addEventListener('click', (e) => {
      if (e.isTrusted && performance.now() < _suppressHScrollClickUntil) {
        _suppressHScrollClickUntil = 0;
        e.preventDefault();
        e.stopPropagation();
      }
    }, true);

    document.addEventListener('click', (e) => {
      if (!e.isTrusted || !compareSync || toolMode !== 'browse' || _mirroringClick) return;
      if (e.target.closest && e.target.closest('.ab-hover-bar, .ab-menu, button, input, select, a, .pin, .pin-region, .pin-cluster, .topbar, .drawer, .nav-panel, .tool-dock, .zoom-dock, .minimap')) return;
      const srcStage = e.target.closest && e.target.closest('.stage-host');
      if (!srcStage || srcStage.id === 'focus-stage') return;
      const srcIdx = Number(srcStage.dataset.idx);
      const targets = getCompareIndices();
      if (!targets.includes(srcIdx) || targets.length < 2) return;
      const srcRect = srcStage.getBoundingClientRect();
      if (srcRect.width < 1 || srcRect.height < 1) return;
      const nx = Math.max(0, Math.min(1, (e.clientX - srcRect.left) / srcRect.width));
      const ny = Math.max(0, Math.min(1, (e.clientY - srcRect.top) / srcRect.height));
      const srcPath = getElementPath(srcStage, e.target);
      const srcTag = e.target.tagName ? e.target.tagName.toUpperCase() : '';
      _mirroringClick = true;
      try {
        targets.forEach(dstIdx => {
          if (dstIdx === srcIdx) return;
          const dstStage = document.getElementById('stage-' + dstIdx);
          if (!dstStage) return;
          const dstRect = dstStage.getBoundingClientRect();
          const tx = dstRect.left + nx * dstRect.width;
          const ty = dstRect.top + ny * dstRect.height;
          let targetEl = null;
          if (srcPath) {
            const candidate = resolveElementPath(dstStage, srcPath);
            if (candidate && candidate.tagName && candidate.tagName.toUpperCase() === srcTag) {
              targetEl = candidate;
            }
          }
          if (!targetEl && tx >= 0 && tx <= window.innerWidth && ty >= 0 && ty <= window.innerHeight) {
            const hit = document.elementFromPoint(tx, ty);
            if (hit && dstStage.contains(hit)) targetEl = hit;
          }
          if (!targetEl) return;
          targetEl.dispatchEvent(new MouseEvent('click', {
            bubbles: true,
            cancelable: true,
            view: window,
            clientX: tx,
            clientY: ty
          }));
          if (tx >= 0 && tx <= window.innerWidth && ty >= 0 && ty <= window.innerHeight) {
            spawnMirrorRipple(tx, ty);
          }
        });
      } finally {
        _mirroringClick = false;
      }
    }, true);

    document.addEventListener('dblclick', (e) => {
      if (toolMode !== 'edit') return;
      const stage = e.target.closest && e.target.closest('.stage-host');
      if (!stage) return;
      const idx = Number(stage.dataset.idx);
      const target = e.target;
      const hasDirectText = Array.from(target.childNodes).some(n => n.nodeType === 3 && n.textContent.trim().length > 0);
      if (!hasDirectText && !['TEXT', 'TSPAN'].includes(target.tagName.toUpperCase())) return;
      e.preventDefault();
      e.stopPropagation();
      const path = getElementPath(stage, target);
      if (!path) return;
      const origText = target.textContent;
      textEditDraft = { idx, path, origText, tag: target.tagName.toLowerCase() };
      const pop = document.getElementById('text-popover');
      document.getElementById('tp-target').textContent = `${variants[idx].label} · <${textEditDraft.tag}>`;
      const input = document.getElementById('tp-input');
      input.value = origText;
      pop.style.left = Math.min(window.innerWidth - 336, Math.max(12, e.clientX + 10)) + 'px';
      pop.style.top = Math.min(window.innerHeight - 190, Math.max(72, e.clientY - 10)) + 'px';
      pop.classList.add('open');
      setTimeout(() => input.focus(), 20);
    }, true);

    function closeTextPopover() {
      document.getElementById('text-popover').classList.remove('open');
      textEditDraft = null;
    }
    function applyTextEdit() {
      if (!textEditDraft) return;
      const nextText = document.getElementById('tp-input').value;
      const { idx, path } = textEditDraft;
      const doc = new DOMParser().parseFromString(variants[idx].snippet, 'text/html');
      const node = resolveElementPath(doc.body, path);
      if (!node) {
        showToast('未匹配到源码节点，建议通过批注让 AI 修改');
        closeTextPopover();
        return;
      }
      // Update first non-empty text node if nested children exist, otherwise textContent
      if (node.children && node.children.length > 0) {
        const tn = Array.from(node.childNodes).find(n => n.nodeType === 3 && n.textContent.trim().length > 0);
        if (tn) tn.textContent = nextText;
        else node.textContent = nextText;
      } else {
        node.textContent = nextText;
      }
      markVariantDirty(idx, doc.body.innerHTML, '已更新文字（纯净源码同步更新）');
      closeTextPopover();
    }
    document.getElementById('tp-input').addEventListener('keydown', (e) => {
      if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); applyTextEdit(); }
      if (e.key === 'Escape') closeTextPopover();
    });

    /* ---------- Local Image Drag-and-Drop Replacement (Preview Only) ---------- */
    let activeDropEl = null;
    document.addEventListener('dragover', (e) => {
      const stage = e.target.closest && e.target.closest('.stage-host');
      if (!stage) return;
      const hasFile = e.dataTransfer && Array.from(e.dataTransfer.types || []).includes('Files');
      if (!hasFile) return;
      e.preventDefault();
      const img = e.target.closest('img, image');
      if (activeDropEl && activeDropEl !== img) activeDropEl.classList.remove('drop-target-active');
      if (img) { img.classList.add('drop-target-active'); activeDropEl = img; }
    });
    document.addEventListener('dragleave', (e) => {
      if (activeDropEl && e.target === activeDropEl) {
        activeDropEl.classList.remove('drop-target-active');
        activeDropEl = null;
      }
    });
    document.addEventListener('drop', async (e) => {
      const stage = e.target.closest && e.target.closest('.stage-host');
      if (!stage) return;
      const file = e.dataTransfer && e.dataTransfer.files && e.dataTransfer.files[0];
      if (!file || !file.type.startsWith('image/')) return;
      e.preventDefault();
      if (activeDropEl) { activeDropEl.classList.remove('drop-target-active'); activeDropEl = null; }
      const img = e.target.closest('img, image');
      if (!img) {
        showToast('请把图片直接拖到目标 <img> 或 SVG <image> 上');
        return;
      }
      const idx = Number(stage.dataset.idx);
      const path = getElementPath(stage, img);
      if (!path) return;
      const dataUrl = await new Promise((resolve, reject) => {
        const reader = new FileReader();
        reader.onload = () => resolve(reader.result);
        reader.onerror = reject;
        reader.readAsDataURL(file);
      });
      const doc = new DOMParser().parseFromString(variants[idx].snippet, 'text/html');
      const targetNode = resolveElementPath(doc.body, path);
      if (!targetNode) {
        showToast('未匹配到源码中的图片节点');
        return;
      }
      if (targetNode.tagName.toLowerCase() === 'img') targetNode.setAttribute('src', String(dataUrl));
      else {
        targetNode.setAttribute('href', String(dataUrl));
        targetNode.removeAttribute('xlink:href');
      }
      let extraMsg = '';
      if (SERVER_CFG.enabled) {
        try {
          const resp = await fetch('/api/upload-asset', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ filename: file.name, dataUrl })
          });
          const saved = await resp.json();
          if (saved && saved.ok) extraMsg = '（原图已存至 ' + saved.savedPath + '）';
        } catch (err) {}
      }
      markVariantDirty(idx, doc.body.innerHTML, '已替换预览图' + extraMsg + '；发布前请替换为图床/素材库 URL');
    });

    /* ---------- Copy / Download / Save Back ---------- */
    async function copyVariant(idx) {
      const v = variants[idx];
      if (isPatchVariant(v)) {
        showToast('局部碎片不可直接当作整篇文章复制，请先点「采纳并合并」回原稿', 3200);
        return;
      }
      if ((v.report && v.report.error_count > 0)) {
        if (!window.confirm('当前方案有 ' + v.report.error_count + ' 项微信白名单错误，仍要复制吗？')) return;
      }
      if (v.localDataImages > 0) {
        if (!window.confirm('检测到 ' + v.localDataImages + ' 张本地 data: 预览图（公众号草稿箱会过滤）。仍要复制吗？')) return;
      }
      const raw = v.snippet;
      try {
        if (navigator.clipboard && window.ClipboardItem) {
          await navigator.clipboard.write([new ClipboardItem({
            'text/html': new Blob([raw], { type: 'text/html' }),
            'text/plain': new Blob([raw], { type: 'text/plain' })
          })]);
          showToast('已复制「' + v.label + '」纯净富文本');
          return;
        }
      } catch (e) {}
      const tmp = document.createElement('div');
      tmp.style.position = 'fixed'; tmp.style.left = '-9999px'; tmp.innerHTML = raw;
      document.body.appendChild(tmp);
      const range = document.createRange(); range.selectNodeContents(tmp);
      const sel = window.getSelection(); sel.removeAllRanges(); sel.addRange(range);
      document.execCommand('copy'); sel.removeAllRanges(); document.body.removeChild(tmp);
      showToast('已复制「' + v.label + '」纯净富文本（兼容模式）');
    }
    function downloadVariant(idx) {
      const v = variants[idx];
      if (isPatchVariant(v)) {
        showToast('局部碎片不可直接当作整篇文章导出，请先点「采纳并合并」回原稿', 3200);
        return;
      }
      const blob = new Blob([v.snippet], { type: 'text/html;charset=utf-8' });
      const a = document.createElement('a');
      a.href = URL.createObjectURL(blob);
      const base = (v.file.split('/').pop() || ('variant-' + (idx + 1))).replace(/\.[^.]+$/, '');
      a.download = base + (v.dirty ? '-edited' : '') + '.html';
      a.click();
      URL.revokeObjectURL(a.href);
      showToast('已导出纯净 HTML');
    }
    async function saveVariantToDisk(idx) {
      if (!SERVER_CFG.enabled) return;
      const v = variants[idx];
      if (!window.confirm('将当前修改写回源文件（自动生成 .bak 备份）？\n' + v.file)) return;
      try {
        const resp = await fetch('/api/save-variant', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ file: v.file, snippet: v.snippet, expectedSha: v.sha || '' })
        });
        const res = await resp.json();
        if (resp.status === 409) {
          v.pendingServerSnippet = res.snippet || null;
          if (res.diskSha) v.sha = res.diskSha;
          if (res.report) v.report = res.report;
          renderArtboardBar(idx);
          showToast('冲突拦截：磁盘文件已被外部修改，请点「加载最新」或核对后再保存', 4200);
          return;
        }
        if (!resp.ok || !res.ok) throw new Error(res.error || '写回失败');
        v.origSnippet = v.snippet;
        v.dirty = false;
        v.editCount = 0;
        v.report = res.report;
        if (res.sha) v.sha = res.sha;
        if (res.version) serverVersion = res.version;
        renderArtboardBar(idx);
        showToast('已写回源文件（备份：' + (res.backup || '已创建') + '）');
      } catch (err) {
        showToast('写回失败：' + err.message);
      }
    }

    /* ---------- Annotations (Local + Live Wake Bridge) ---------- */
    const commentHoverBoxEl = document.getElementById('comment-hover-box');
    const commentHoverLabelEl = document.getElementById('comment-hover-label');

    function hideCommentHover() {
      if (commentHoverBoxEl) {
        commentHoverBoxEl.style.display = 'none';
        commentHoverBoxEl.classList.remove('is-region');
      }
      if (commentHoverLabelEl) commentHoverLabelEl.style.display = 'none';
    }

    function showCommentHoverBox(rect, label, isRegion = false, anchorX = null, anchorY = null) {
      if (!commentHoverBoxEl || !commentHoverLabelEl || !rect) return;
      const w = Math.max(2, rect.width);
      const h = Math.max(2, rect.height);
      commentHoverBoxEl.style.left = rect.left + 'px';
      commentHoverBoxEl.style.top = rect.top + 'px';
      commentHoverBoxEl.style.width = w + 'px';
      commentHoverBoxEl.style.height = h + 'px';
      commentHoverBoxEl.classList.toggle('is-region', isRegion);
      commentHoverBoxEl.style.display = 'block';
      if (label) {
        commentHoverLabelEl.textContent = label;
        commentHoverLabelEl.style.display = 'block';
        const lw = Math.min(360, commentHoverLabelEl.offsetWidth || 200);
        const lh = commentHoverLabelEl.offsetHeight || 24;
        const baseX = anchorX !== null ? anchorX + 12 : rect.left;
        const baseY = anchorY !== null ? anchorY - lh - 10 : rect.top - lh - 6;
        const left = Math.min(window.innerWidth - lw - 10, Math.max(10, baseX));
        const top = baseY < 56 ? Math.min(window.innerHeight - lh - 10, (anchorY !== null ? anchorY + 16 : rect.bottom + 6)) : baseY;
        commentHoverLabelEl.style.left = left + 'px';
        commentHoverLabelEl.style.top = top + 'px';
      } else {
        commentHoverLabelEl.style.display = 'none';
      }
    }

    function extractFileName(rawUrl) {
      if (!rawUrl) return '';
      if (/^data:image\//i.test(rawUrl)) return '内嵌图';
      const clean = rawUrl.split('?')[0].split('#')[0];
      const parts = clean.split('/').filter(Boolean);
      return parts.length ? parts[parts.length - 1].slice(0, 28) : clean.slice(0, 28);
    }

    function isOverlayMaskEl(el) {
      if (!el || el.nodeType !== 1) return false;
      const cs = window.getComputedStyle(el);
      const op = parseFloat(cs.opacity);
      if (!Number.isNaN(op) && op === 0) return true;
      const tag = (el.tagName || '').toLowerCase();
      if (['rect', 'path', 'circle', 'ellipse', 'polygon'].includes(tag)) {
        const fo = parseFloat(el.getAttribute('fill-opacity') ?? cs.fillOpacity ?? '1');
        const fill = (el.getAttribute('fill') || cs.fill || '').trim().toLowerCase();
        const stroke = (el.getAttribute('stroke') || cs.stroke || 'none').trim().toLowerCase();
        const zeroFill = fo === 0 || fill === 'none' || fill === 'transparent' || /rgba?\([^)]*,\s*0(?:\.0+)?\s*\)/.test(fill);
        const zeroStroke = stroke === 'none' || stroke === 'transparent' || parseFloat(cs.strokeWidth || '0') === 0;
        if (zeroFill && zeroStroke) return true;
      }
      return false;
    }

    function getModuleLabel(el, phone) {
      if (!el || !phone) return '';
      const head = el.closest && el.closest('.wechat-head');
      if (head && phone.contains(head)) return '页头';
      const stage = phone.querySelector('.stage-host');
      if (!stage || !stage.contains(el)) return '正文上下文';
      const topSections = Array.from(stage.children).filter(n => n.tagName === 'SECTION');
      let list = topSections;
      if (topSections.length === 1) {
        const inner = Array.from(topSections[0].children).filter(n => n.tagName === 'SECTION');
        if (inner.length > 1) list = inner;
      }
      if (!list.length) list = Array.from(stage.children);
      for (let i = 0; i < list.length; i++) {
        if (list[i] === el || list[i].contains(el)) return `第 ${i + 1} 模块`;
      }
      return '';
    }

    function describeTarget(el, phone) {
      if (!el || !phone) return '画板区域';
      const tag = (el.tagName || '').toLowerCase();
      const mod = getModuleLabel(el, phone);
      const idPart = el.id && !/^((stage|phone|pin-layer)-)/.test(el.id) ? ` #${el.id}` : '';
      let core = '';
      if (tag === 'img' || tag === 'image') {
        const src = el.getAttribute('src') || el.getAttribute('href') || el.getAttributeNS('http://www.w3.org/1999/xlink', 'href') || '';
        const fn = extractFileName(src);
        core = `图片${fn ? ' ' + fn : ''}${idPart}`;
      } else if (isOverlayMaskEl(el)) {
        core = `透明热区 <${tag}>${idPart}`;
      } else if (tag === 'text' || tag === 'tspan') {
        const txt = (el.textContent || '').replace(/\s+/g, ' ').trim().slice(0, 20);
        core = `文字${txt ? ' "' + txt + '"' : ''}${idPart}`;
      } else if (el.closest && el.closest('svg')) {
        const txt = tag === 'svg' ? '' : (el.textContent || '').replace(/\s+/g, ' ').trim().slice(0, 18);
        core = (tag === 'svg' ? 'SVG 画幅' : `图形 <${tag}>`) + (txt ? ` "${txt}"` : '') + idPart;
      } else {
        const txt = (el.textContent || '').replace(/\s+/g, ' ').trim().slice(0, 20);
        const tagMap = { h1: '标题', h2: '标题', h3: '标题', p: '段落', span: '文字', a: '链接', section: '区块', div: '区块' };
        core = (tagMap[tag] || `<${tag}>`) + (txt ? ` "${txt}"` : '') + idPart;
      }
      return mod ? `${mod} · ${core}` : core;
    }

    function getLayerStack(clientX, clientY, phone) {
      const raw = document.elementsFromPoint(clientX, clientY);
      const out = [];
      const seen = new Set();
      for (const el of raw) {
        if (!el || el.nodeType !== 1 || seen.has(el)) continue;
        if (el === phone || !phone.contains(el)) continue;
        if (el.closest('.pin-layer')) continue;
        const tag = (el.tagName || '').toLowerCase();
        if (tag === 'defs' || tag === 'animate' || tag === 'animatetransform' || tag === 'set') continue;
        seen.add(el);
        out.push(el);
      }
      const visible = [];
      const masks = [];
      const wrappers = [];
      for (const el of out) {
        const tag = (el.tagName || '').toLowerCase();
        if (isOverlayMaskEl(el)) masks.push(el);
        else if (['g', 'svg', 'section', 'article', 'div'].includes(tag) && !el.id) wrappers.push(el);
        else visible.push(el);
      }
      return [...visible, ...wrappers, ...masks];
    }

    function formatLayerLabel(el, phone, idx, total, showHint = true) {
      const base = describeTarget(el, phone);
      if (total <= 1) return base;
      return showHint ? `${base} · 层 ${idx + 1}/${total} (Tab 切换)` : `${base} · 层 ${idx + 1}/${total}`;
    }

    function cycleCommentLayer(delta = 1) {
      if (pendingPinDraft && Array.isArray(pendingPinDraft._layers) && pendingPinDraft._layers.length > 1) {
        const total = pendingPinDraft._layers.length;
        pendingPinDraft._layerIdx = (pendingPinDraft._layerIdx + delta + total) % total;
        const el = pendingPinDraft._layers[pendingPinDraft._layerIdx];
        pendingPinDraft._el = el;
        pendingPinDraft.targetSummary = describeTarget(el, pendingPinDraft._phone);
        const cpTarget = document.getElementById('cp-target');
        const nextLabel = `${formatLayerLabel(el, pendingPinDraft._phone, pendingPinDraft._layerIdx, total, false)} (${pendingPinDraft.xPct}%, ${pendingPinDraft.yPct}%)`;
        cpTarget.textContent = nextLabel;
        cpTarget.title = nextLabel;
        syncDraftHoverBox();
        return true;
      }
      if (!pendingPinDraft && hoverPhone && hoverLayers.length > 1) {
        hoverLayerIdx = (hoverLayerIdx + delta + hoverLayers.length) % hoverLayers.length;
        const el = hoverLayers[hoverLayerIdx];
        showCommentHoverBox(
          el.getBoundingClientRect(),
          formatLayerLabel(el, hoverPhone, hoverLayerIdx, hoverLayers.length),
          false,
          hoverPt.x,
          hoverPt.y
        );
        return true;
      }
      return false;
    }

    function clearDraftVisuals() {
      document.querySelectorAll('.pin-layer .draft-pin, .pin-layer .pin-region.draft').forEach(n => n.remove());
    }

    function renderDraftVisuals() {
      clearDraftVisuals();
      if (!pendingPinDraft) return;
      const layer = document.getElementById('pin-layer-' + pendingPinDraft.variantIndex);
      if (!layer) return;
      if (pendingPinDraft.region && pendingPinDraft.region.wPct > 0 && pendingPinDraft.region.hPct > 0) {
        const r = pendingPinDraft.region;
        const box = document.createElement('div');
        box.className = 'pin-region draft';
        box.style.left = r.xPct + '%';
        box.style.top = r.yPct + '%';
        box.style.width = r.wPct + '%';
        box.style.height = r.hPct + '%';
        layer.appendChild(box);
      }
      const dot = document.createElement('div');
      dot.className = 'draft-pin';
      dot.style.left = pendingPinDraft.xPct + '%';
      dot.style.top = pendingPinDraft.yPct + '%';
      layer.appendChild(dot);
    }

    function syncDraftHoverBox() {
      if (!pendingPinDraft || pendingPinDraft.region) {
        if (pendingPinDraft && pendingPinDraft.region) hideCommentHover();
        return;
      }
      if (pendingPinDraft._el && document.contains(pendingPinDraft._el)) {
        const total = pendingPinDraft._layers ? pendingPinDraft._layers.length : 1;
        const lIdx = pendingPinDraft._layerIdx || 0;
        showCommentHoverBox(
          pendingPinDraft._el.getBoundingClientRect(),
          total > 1 ? formatLayerLabel(pendingPinDraft._el, pendingPinDraft._phone, lIdx, total) : pendingPinDraft.targetSummary,
          false
        );
      }
    }

    function describeRegionContents(phone, boxRect) {
      const boxArea = Math.max(1, (boxRect.right - boxRect.left) * (boxRect.bottom - boxRect.top));
      const matched = [];
      const seen = new Set();
      const shapeTags = new Set(['circle', 'ellipse', 'rect', 'path', 'polygon']);
      const candidates = phone.querySelectorAll('img, image, text, h1, h2, h3, p, circle, ellipse, rect, path, polygon');
      for (const el of candidates) {
        if (isOverlayMaskEl(el)) continue;
        const er = el.getBoundingClientRect();
        if (er.width < 2 || er.height < 2) continue;
        const overlaps = er.left < boxRect.right && er.right > boxRect.left && er.top < boxRect.bottom && er.bottom > boxRect.top;
        if (!overlaps) continue;
        const tag = (el.tagName || '').toLowerCase();
        const erArea = er.width * er.height;
        const isShape = shapeTags.has(tag);
        if (isShape) {
          const svg = el.closest('svg');
          if (svg) {
            const sr = svg.getBoundingClientRect();
            if (sr.width > 0 && sr.height > 0 && erArea >= sr.width * sr.height * 0.8) continue;
          }
          if (erArea > boxArea * 6) continue;
        }
        const idPart = el.id && !/^((stage|phone|pin-layer)-)/.test(el.id) ? ` #${el.id}` : '';
        let brief = '';
        if (tag === 'img' || tag === 'image') {
          const src = el.getAttribute('src') || el.getAttribute('href') || el.getAttributeNS('http://www.w3.org/1999/xlink', 'href') || '';
          brief = '图 ' + (extractFileName(src) || 'image');
        } else if (isShape) {
          const cs = window.getComputedStyle(el);
          const fo = parseFloat(el.getAttribute('fill-opacity') ?? cs.fillOpacity ?? '1');
          const fill = (el.getAttribute('fill') || cs.fill || '').trim().toLowerCase();
          const hasFill = fo > 0 && fill !== 'none' && fill !== 'transparent' && !/rgba?\([^)]*,\s*0(?:\.0+)?\s*\)/.test(fill);
          const name = (tag === 'circle' || tag === 'ellipse')
            ? (hasFill ? '圆点' : '圆环')
            : '图形';
          brief = `${name} <${tag}>${idPart}`;
        } else {
          const txt = (el.textContent || '').replace(/\s+/g, ' ').trim().slice(0, 12);
          if (txt) brief = `"${txt}"`;
        }
        if (!brief || seen.has(brief)) continue;
        seen.add(brief);
        const contained = er.left >= boxRect.left - 2 && er.right <= boxRect.right + 2 && er.top >= boxRect.top - 2 && er.bottom <= boxRect.bottom + 2;
        const score = contained ? 0 : (isShape ? 2 : 1);
        matched.push({ brief, score, area: erArea });
      }
      matched.sort((a, b) => a.score - b.score || a.area - b.area);
      const hits = matched.slice(0, 3).map(m => m.brief);
      const centerEl = document.elementFromPoint((boxRect.left + boxRect.right) / 2, (boxRect.top + boxRect.bottom) / 2);
      const mod = (centerEl && phone.contains(centerEl)) ? getModuleLabel(centerEl, phone) : '';
      return `区域框选${mod ? ' · ' + mod : ''}${hits.length ? '（含: ' + hits.join('、') + '）' : ''}`;
    }

    let cpMode = 'edit';
    let cpBranchCount = 3;
    let cpBranchScope = 'patch';
    const SEND_NOW_KEY = 'wxsvg_send_now_pref';
    let cpSendNow = loadJson(SEND_NOW_KEY, false) === true;

    function isCommentQueued(c) {
      return c && c.status !== 'resolved' && c.delivery !== 'sent';
    }

    function setSendNowPref(checked) {
      cpSendNow = Boolean(checked);
      saveJson(SEND_NOW_KEY, cpSendNow);
      syncCommentModeUI();
      const input = document.getElementById('cp-input');
      if (input) input.focus();
    }

    function syncCommentModeUI() {
      const isBranch = cpMode === 'branch';
      const isPatchScope = cpBranchScope === 'patch';
      const sendNow = SERVER_CFG.enabled && cpSendNow;
      document.querySelectorAll('#cp-mode-row [data-mode]').forEach(btn => {
        const active = btn.dataset.mode === cpMode;
        btn.classList.toggle('active', active);
        btn.setAttribute('aria-pressed', active ? 'true' : 'false');
      });
      const scopeSeg = document.getElementById('cp-scope-seg');
      if (scopeSeg) scopeSeg.style.display = isBranch ? 'inline-flex' : 'none';
      document.querySelectorAll('#cp-scope-seg [data-scope]').forEach(btn => {
        const active = btn.dataset.scope === cpBranchScope;
        btn.classList.toggle('active', active);
        btn.setAttribute('aria-pressed', active ? 'true' : 'false');
      });
      const countSeg = document.getElementById('cp-count-seg');
      if (countSeg) countSeg.style.display = isBranch ? 'inline-flex' : 'none';
      document.querySelectorAll('#cp-count-seg [data-count]').forEach(btn => {
        const active = Number(btn.dataset.count) === cpBranchCount;
        btn.classList.toggle('active', active);
        btn.setAttribute('aria-pressed', active ? 'true' : 'false');
      });
      const sendWrap = document.getElementById('cp-send-now-wrap');
      const sendCb = document.getElementById('cp-send-now');
      if (sendWrap) sendWrap.style.display = SERVER_CFG.enabled ? 'inline-flex' : 'none';
      if (sendCb) sendCb.checked = cpSendNow;
      const input = document.getElementById('cp-input');
      const hint = document.getElementById('cp-hint');
      const submit = document.getElementById('cp-submit');
      const hasLayers = pendingPinDraft && pendingPinDraft._layers && pendingPinDraft._layers.length > 1;
      const layerPrefix = hasLayers ? 'Tab 换层 · ' : '';
      if (input) {
        input.placeholder = isBranch
          ? (isPatchScope
              ? '描述局部修改方向（Shift+Enter 换行）'
              : '描述整版对比方向（Shift+Enter 换行）')
          : '输入修改意见（Shift+Enter 换行）';
      }
      if (hint) {
        if (isBranch) {
          hint.textContent = SERVER_CFG.enabled
            ? `${layerPrefix}${isPatchScope ? `生成 ${cpBranchCount} 张局部碎片（可预览合并）` : `保留原稿，生成 ${cpBranchCount} 整版并连血缘`}`
            : `标记衍生 ${cpBranchCount} 版${isPatchScope ? '（局部碎片）' : '（整版）'}`;
        } else {
          hint.textContent = SERVER_CFG.enabled
            ? (sendNow ? `${layerPrefix}Enter 直发并唤醒 AI` : `${layerPrefix}Enter 暂存，攒完在抽屉点「发给 AI」`)
            : `${layerPrefix}Enter 保存到本地（可复制 Markdown）`;
        }
      }
      if (submit) {
        submit.textContent = isBranch
          ? (SERVER_CFG.enabled ? (sendNow ? '衍生发送' : '暂存衍生') : '保存衍生')
          : (SERVER_CFG.enabled ? (sendNow ? '发给 AI' : '暂存批注') : '保存');
      }
      clampCommentPopover();
    }

    function clampCommentPopover() {
      const pop = document.getElementById('comment-popover');
      if (!pop || !pop.classList.contains('open')) return;
      const pw = pop.offsetWidth || 380;
      const ph = pop.offsetHeight || 260;
      const curLeft = parseFloat(pop.style.left);
      const curTop = parseFloat(pop.style.top);
      const maxLeft = Math.max(12, window.innerWidth - pw - 12);
      const maxTop = Math.max(72, window.innerHeight - ph - 12);
      if (Number.isFinite(curLeft)) pop.style.left = Math.min(maxLeft, Math.max(12, curLeft)) + 'px';
      if (Number.isFinite(curTop)) pop.style.top = Math.min(maxTop, Math.max(72, curTop)) + 'px';
    }

    function setCommentMode(mode) {
      cpMode = mode === 'branch' ? 'branch' : 'edit';
      syncCommentModeUI();
      const input = document.getElementById('cp-input');
      if (input) input.focus();
    }

    function setBranchScope(scope) {
      cpBranchScope = scope === 'full' ? 'full' : 'patch';
      syncCommentModeUI();
      const input = document.getElementById('cp-input');
      if (input) input.focus();
    }

    function setBranchCount(n) {
      cpBranchCount = Number(n) === 2 ? 2 : 3;
      syncCommentModeUI();
      const input = document.getElementById('cp-input');
      if (input) input.focus();
    }

    function openBranchComposer(idx, btnEl, ev) {
      if (ev) ev.stopPropagation();
      const phone = document.querySelector(`.phone[data-idx="${idx}"]`);
      if (!phone || !variants[idx]) return;
      const rect = btnEl ? btnEl.getBoundingClientRect() : phone.getBoundingClientRect();
      openCommentComposer(idx, phone, 92, 6, '整张画板', rect.left, rect.bottom + 8, {
        mode: 'branch',
        branchCount: 3,
        branchScope: 'full',
        wholeCard: true
      });
    }

    function openCommentComposer(idx, phone, xPct, yPct, targetSummary, clientX, clientY, extras = {}) {
      pendingPinDraft = {
        variantIndex: idx,
        variantLabel: variants[idx].label,
        sourceFile: variants[idx].file,
        xPct: Math.min(99, Math.max(1, xPct)),
        yPct: Math.min(99, Math.max(1, yPct)),
        targetSummary,
        region: extras.region || null,
        wholeCard: Boolean(extras.wholeCard),
        _el: extras.el || null,
        _phone: phone,
        _layers: extras.layers || [],
        _layerIdx: extras.layerIdx || 0
      };
      cpMode = extras.mode === 'branch' ? 'branch' : 'edit';
      cpBranchCount = Number(extras.branchCount) === 2 ? 2 : 3;
      cpBranchScope = extras.branchScope === 'full' ? 'full' : (extras.wholeCard ? 'full' : 'patch');
      const pop = document.getElementById('comment-popover');
      const cpTitleEl = document.getElementById('cp-title');
      const titleLabel = extras.wholeCard
        ? `衍生新方案 · ${variants[idx].label}`
        : `${extras.region ? '区域批注' : '新增批注'} · ${variants[idx].label}`;
      cpTitleEl.textContent = titleLabel;
      cpTitleEl.title = titleLabel;
      const subLabel = extras.wholeCard
        ? '整张画板 · 保留原稿并衍生对比稿（自动连血缘）'
        : (extras.region
            ? `${targetSummary} (${extras.region.wPct}%×${extras.region.hPct}%)`
            : (pendingPinDraft._layers.length > 1
                ? `${formatLayerLabel(pendingPinDraft._el, phone, pendingPinDraft._layerIdx, pendingPinDraft._layers.length, false)} (${pendingPinDraft.xPct}%, ${pendingPinDraft.yPct}%)`
                : `${targetSummary} (${pendingPinDraft.xPct}%, ${pendingPinDraft.yPct}%)`));
      const cpTargetEl = document.getElementById('cp-target');
      cpTargetEl.textContent = subLabel;
      cpTargetEl.title = subLabel;
      syncCommentModeUI();
      const input = document.getElementById('cp-input');
      input.value = '';
      pop.style.left = (clientX + 14) + 'px';
      pop.style.top = (clientY - 12) + 'px';
      pop.classList.add('open');
      clampCommentPopover();
      renderDraftVisuals();
      if (extras.region || extras.wholeCard) hideCommentHover();
      else syncDraftHoverBox();
      setTimeout(() => input.focus(), 20);
    }

    window.addEventListener('pointermove', (e) => {
      if (toolMode !== 'comment') return;
      if (boxDrag) {
        const dx = e.clientX - boxDrag.startX;
        const dy = e.clientY - boxDrag.startY;
        boxDrag.curX = e.clientX;
        boxDrag.curY = e.clientY;
        if (!boxDrag.moved && Math.hypot(dx, dy) >= 6) boxDrag.moved = true;
        if (boxDrag.moved) {
          const r = boxDrag.rect;
          const x1 = Math.max(r.left, Math.min(r.right, Math.min(boxDrag.startX, boxDrag.curX)));
          const y1 = Math.max(r.top, Math.min(r.bottom, Math.min(boxDrag.startY, boxDrag.curY)));
          const x2 = Math.max(r.left, Math.min(r.right, Math.max(boxDrag.startX, boxDrag.curX)));
          const y2 = Math.max(r.top, Math.min(r.bottom, Math.max(boxDrag.startY, boxDrag.curY)));
          showCommentHoverBox(
            { left: x1, top: y1, width: x2 - x1, height: y2 - y1, right: x2, bottom: y2 },
            `框选区域 · ${Math.round(x2 - x1)}×${Math.round(y2 - y1)} px · 松开写批注`,
            true,
            x2,
            y2
          );
        }
        return;
      }
      if (pendingPinDraft || spaceDown) return;
      const inChrome = e.target.closest && e.target.closest('.topbar, .drawer, .popover, .zoom-dock, .tool-dock, .nav-panel, .nav-edge-zone, .minimap, .more-menu, .ab-hover-bar, .ab-menu, .pin');
      const phone = !inChrome && e.target.closest && e.target.closest('.phone');
      if (!phone) {
        hoverPhone = null;
        hoverLayers = [];
        hideCommentHover();
        return;
      }
      const movedFar = Math.hypot(e.clientX - hoverPt.x, e.clientY - hoverPt.y) > 4;
      hoverPt = { x: e.clientX, y: e.clientY };
      if (phone !== hoverPhone || movedFar) {
        hoverPhone = phone;
        hoverLayers = getLayerStack(e.clientX, e.clientY, phone);
        hoverLayerIdx = 0;
      }
      const el = hoverLayers[hoverLayerIdx];
      if (!el) {
        hideCommentHover();
        return;
      }
      showCommentHoverBox(
        el.getBoundingClientRect(),
        formatLayerLabel(el, phone, hoverLayerIdx, hoverLayers.length),
        false,
        e.clientX,
        e.clientY
      );
    }, true);

    document.addEventListener('pointerdown', (e) => {
      if (toolMode !== 'comment' || e.button !== 0 || spaceDown) return;
      if (e.target.closest && e.target.closest('.topbar, .drawer, .popover, .zoom-dock, .tool-dock, .nav-panel, .nav-edge-zone, .minimap, .more-menu, .ab-hover-bar, .ab-menu, .pin')) return;
      const phone = e.target.closest && e.target.closest('.phone');
      if (!phone) return;
      e.preventDefault();
      e.stopPropagation();
      const layers = getLayerStack(e.clientX, e.clientY, phone);
      const useIdx = (phone === hoverPhone && hoverLayers.length === layers.length && hoverLayerIdx < layers.length)
        ? hoverLayerIdx : 0;
      boxDrag = {
        phone,
        idx: Number(phone.dataset.idx),
        rect: phone.getBoundingClientRect(),
        startX: e.clientX,
        startY: e.clientY,
        curX: e.clientX,
        curY: e.clientY,
        moved: false,
        layers,
        layerIdx: useIdx
      };
    }, true);

    window.addEventListener('pointerup', (e) => {
      if (!boxDrag) return;
      const d = boxDrag;
      boxDrag = null;
      suppressNextCommentClick = true;
      setTimeout(() => { suppressNextCommentClick = false; }, 0);
      const r = d.rect;
      if (d.moved) {
        const x1 = Math.max(r.left, Math.min(r.right, Math.min(d.startX, d.curX)));
        const y1 = Math.max(r.top, Math.min(r.bottom, Math.min(d.startY, d.curY)));
        const x2 = Math.max(r.left, Math.min(r.right, Math.max(d.startX, d.curX)));
        const y2 = Math.max(r.top, Math.min(r.bottom, Math.max(d.startY, d.curY)));
        if (x2 - x1 >= 6 && y2 - y1 >= 6) {
          const region = {
            xPct: Number((((x1 - r.left) / Math.max(1, r.width)) * 100).toFixed(2)),
            yPct: Number((((y1 - r.top) / Math.max(1, r.height)) * 100).toFixed(2)),
            wPct: Number((((x2 - x1) / Math.max(1, r.width)) * 100).toFixed(2)),
            hPct: Number((((y2 - y1) / Math.max(1, r.height)) * 100).toFixed(2))
          };
          const summary = describeRegionContents(d.phone, { left: x1, top: y1, right: x2, bottom: y2 });
          openCommentComposer(d.idx, d.phone, region.xPct, region.yPct, summary, x2, y1, { region });
          return;
        }
      }
      const xPct = Number((((d.startX - r.left) / Math.max(1, r.width)) * 100).toFixed(2));
      const yPct = Number((((d.startY - r.top) / Math.max(1, r.height)) * 100).toFixed(2));
      const targetEl = d.layers[d.layerIdx] || d.phone;
      const summary = describeTarget(targetEl, d.phone);
      openCommentComposer(d.idx, d.phone, xPct, yPct, summary, d.startX, d.startY, {
        el: targetEl,
        layers: d.layers,
        layerIdx: d.layerIdx
      });
    }, true);

    document.addEventListener('click', (e) => {
      const moreMenu = document.getElementById('more-menu');
      if (moreMenu && moreMenu.classList.contains('open')) {
        if (!(e.target.closest && e.target.closest('.more-wrap'))) {
          closeMoreMenu();
        } else if (openMoreAccordion && !(e.target.closest && e.target.closest('.more-filter-wrap'))) {
          openMoreAccordion = '';
          syncMoreAccordionUI();
        }
      }
      if (openAbMenuIdx >= 0 && !(e.target.closest && e.target.closest('.ab-more-wrap'))) {
        closeAbMenu();
      }
      const menu = document.getElementById('pin-cluster-menu');
      if (menu && menu.classList.contains('open') && !(e.target.closest && e.target.closest('#pin-cluster-menu, .pin-cluster'))) {
        closePinClusterMenu();
      }
      if (toolMode !== 'comment') return;
      if (e.target.closest && e.target.closest('.pin, .pin-cluster, .pin-rail-dot, #pin-cluster-menu, .popover, .drawer, .topbar, .zoom-dock, .tool-dock, .nav-panel, .nav-edge-zone, .minimap, .more-menu, .ab-hover-bar, .ab-menu')) return;
      const phone = e.target.closest && e.target.closest('.phone');
      if (!phone) return;
      e.preventDefault();
      e.stopPropagation();
      if (suppressNextCommentClick) return;
    }, true);

    function closeCommentPopover() {
      document.getElementById('comment-popover').classList.remove('open');
      pendingPinDraft = null;
      clearDraftVisuals();
      hideCommentHover();
    }
    document.getElementById('cp-input').addEventListener('keydown', (e) => {
      if (e.key === 'Tab' && cycleCommentLayer(e.shiftKey ? -1 : 1)) { e.preventDefault(); return; }
      if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); submitComment(); }
      if (e.key === 'Escape') closeCommentPopover();
    });

    async function submitComment() {
      if (!pendingPinDraft) return;
      const text = document.getElementById('cp-input').value.trim();
      if (!text) return;
      const mode = cpMode;
      const branchCount = cpBranchCount;
      const branchScope = cpBranchScope;
      const sendNow = SERVER_CFG.enabled ? cpSendNow : false;
      const payload = {
        variantIndex: pendingPinDraft.variantIndex,
        variantLabel: pendingPinDraft.variantLabel,
        sourceFile: pendingPinDraft.sourceFile,
        xPct: pendingPinDraft.xPct,
        yPct: pendingPinDraft.yPct,
        targetSummary: pendingPinDraft.targetSummary,
        mode,
        sendNow,
        expectedRevision: stateRevision,
        text,
        createdAt: new Date().toISOString(),
        status: 'pending'
      };
      if (mode === 'branch') {
        payload.branchCount = branchCount;
        payload.branchScope = branchScope;
      }
      if (pendingPinDraft.wholeCard) payload.wholeCard = true;
      if (pendingPinDraft.region) payload.region = pendingPinDraft.region;
      closeCommentPopover();
      if (SERVER_CFG.enabled) {
        try {
          const resp = await fetch('/api/comments', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(payload)
          });
          const res = await resp.json();
          if (resp.status === 409) {
            applyServerSnapshot(res.state, res.revision);
            showToast('检测到另一窗口刚改动批注，已同步最新列表，请重新提交', 3500);
            return;
          }
          if (!resp.ok || !res.ok) throw new Error(res.error || '发送失败');
          comments = res.comments || comments;
          if (typeof res.revision === 'number') stateRevision = res.revision;
          if (res.version) serverVersion = res.version;
          renderPins();
          renderComments();
          toggleDrawer(true);
          const queuedCount = comments.filter(isCommentQueued).length;
          if (!sendNow) {
            showToast(
              mode === 'branch'
                ? `已暂存衍生批注 #${comments.length}（待发 ${queuedCount} 条，攒完点「发给 AI」）`
                : `已暂存批注 #${comments.length}（待发 ${queuedCount} 条，攒完点「发给 AI」）`
            );
          } else {
            showToast(
              res.notify && res.notify.ok
                ? (mode === 'branch'
                  ? `已直推衍生批注（${branchCount} 版） #${comments.length} 给 AI`
                  : `已直推批注 #${comments.length} 给 AI 处理`)
                : (mode === 'branch'
                  ? `已标为待处理 #${comments.length}（未启用直推，可用 --wait-comment 或喊 AI 读取）`
                  : `已标为待处理 #${comments.length}（未启用直推，可用 --wait-comment 或喊 AI 读取）`)
            );
          }
          return;
        } catch (err) {
          showToast('发送到本地服务失败，已改存浏览器：' + err.message);
        }
      }
      payload.id = 'c_' + Date.now() + '_' + Math.random().toString(36).slice(2, 6);
      payload.delivery = 'draft';
      comments.push(payload);
      saveJson(COMMENTS_KEY, comments);
      renderPins();
      renderComments();
      toggleDrawer(true);
      showToast('已保存批注，可在抽屉点「复制 Markdown」贴给 AI');
    }

    let sendInFlight = false;
    const sendingIds = new Set();

    async function sendQueuedComments(ids = null, ev = null) {
      if (ev) ev.stopPropagation();
      if (!SERVER_CFG.enabled) {
        copyCommentsMarkdown();
        return;
      }
      if (sendInFlight) return;
      const isSingleAction = Array.isArray(ids) && ids.length === 1;
      const targets = Array.isArray(ids) && ids.length
        ? comments.filter(c => ids.includes(c.id) && c.status !== 'resolved')
        : comments.filter(isCommentQueued);
      if (!targets.length) {
        showToast('没有待发批注');
        return;
      }
      const isResend = isSingleAction && targets[0].delivery === 'sent';
      sendInFlight = true;
      targets.forEach(c => sendingIds.add(c.id));
      renderPins();
      renderComments();
      try {
        const resp = await fetch('/api/comments/send', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ ids: targets.map(c => c.id), expectedRevision: stateRevision })
        });
        const res = await resp.json();
        if (resp.status === 409) {
          applyServerSnapshot(res.state, res.revision);
          showToast('检测到另一窗口刚改动批注，已同步最新状态，请重试', 3200);
          return;
        }
        if (!resp.ok || !res.ok) throw new Error(res.error || '发送失败');
        comments = res.comments || comments;
        if (typeof res.revision === 'number') stateRevision = res.revision;
        if (res.version) serverVersion = res.version;
        const cnt = Number(res.sentCount) || targets.length;
        if (res.notify && res.notify.ok) {
          showToast(isResend ? '已重推批注给 AI 处理' : (cnt === 1 ? '已发送 1 条批注给 AI 处理' : `已打包发送 ${cnt} 条批注给 AI 处理`));
        } else if (res.notify && res.notify.skipped) {
          showToast(`已提交 ${cnt} 条批注（未启用直推，可用 --wait-comment 或喊 AI 读取）`);
        } else {
          showToast(`推送失败，${cnt} 条仍保留待发：${(res.notify && res.notify.error) || '未知错误'}`, 4000);
        }
      } catch (err) {
        showToast('批量发送失败：' + err.message, 3600);
      } finally {
        sendInFlight = false;
        sendingIds.clear();
        renderPins();
        renderComments();
      }
    }

    async function toggleCommentResolved(id, e) {
      e.stopPropagation();
      const item = comments.find(c => c.id === id);
      if (!item) return;
      const nextStatus = item.status === 'resolved' ? 'pending' : 'resolved';
      if (SERVER_CFG.enabled) {
        try {
          const resp = await fetch('/api/comments/' + encodeURIComponent(id), {
            method: 'PATCH',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ status: nextStatus, expectedRevision: stateRevision })
          });
          const res = await resp.json();
          if (resp.status === 409) {
            applyServerSnapshot(res.state, res.revision);
            showToast('检测到另一窗口刚改动批注，已同步最新状态', 3200);
            return;
          }
          if (res.ok) {
            comments = res.comments;
            if (typeof res.revision === 'number') stateRevision = res.revision;
            if (res.version) serverVersion = res.version;
            renderPins(); renderComments();
            return;
          }
        } catch (err) {}
      }
      item.status = nextStatus;
      saveJson(COMMENTS_KEY, comments);
      renderPins(); renderComments();
    }

    async function deleteComment(id, e) {
      e.stopPropagation();
      if (SERVER_CFG.enabled) {
        try {
          const resp = await fetch('/api/comments/' + encodeURIComponent(id) + '?expectedRevision=' + encodeURIComponent(stateRevision), { method: 'DELETE' });
          const res = await resp.json();
          if (resp.status === 409) {
            applyServerSnapshot(res.state, res.revision);
            showToast('检测到另一窗口刚改动批注，已同步最新状态', 3200);
            return;
          }
          if (res.ok) {
            comments = res.comments;
            if (typeof res.revision === 'number') stateRevision = res.revision;
            if (res.version) serverVersion = res.version;
            renderPins(); renderComments();
            return;
          }
        } catch (err) {}
      }
      comments = comments.filter(c => c.id !== id);
      saveJson(COMMENTS_KEY, comments);
      renderPins(); renderComments();
    }

    async function clearResolvedComments() {
      const resolvedCount = comments.filter(c => c.status === 'resolved').length;
      if (!resolvedCount) {
        showToast('暂无已完成批注');
        return;
      }
      if (!window.confirm(`确定清理全部 ${resolvedCount} 条已完成批注？\n此操作不可恢复。`)) return;
      if (SERVER_CFG.enabled) {
        try {
          const resp = await fetch('/api/comments/clear-resolved', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ expectedRevision: stateRevision })
          });
          const res = await resp.json();
          if (resp.status === 409) {
            applyServerSnapshot(res.state, res.revision);
            showToast('检测到另一窗口刚改动批注，已同步最新状态，请重试', 3200);
            return;
          }
          if (!resp.ok || !res.ok) throw new Error(res.error || '清理失败');
          comments = res.comments || comments;
          if (typeof res.revision === 'number') stateRevision = res.revision;
          if (res.version) serverVersion = res.version;
          renderPins(); renderComments();
          showToast(`已清理 ${Number(res.removedCount) || resolvedCount} 条已完成批注`);
          return;
        } catch (err) {
          showToast('清理已完成批注失败：' + err.message, 3600);
          return;
        }
      }
      comments = comments.filter(c => c.status !== 'resolved');
      saveJson(COMMENTS_KEY, comments);
      renderPins(); renderComments();
      showToast(`已清理 ${resolvedCount} 条已完成批注`);
    }

    function resolveCommentVariantIdx(c) {
      if (c && c.sourceFile) {
        const found = variants.findIndex(v => v.file === c.sourceFile || v.key === c.sourceFile);
        if (found >= 0) return found;
      }
      return (typeof c.variantIndex === 'number' && variants[c.variantIndex]) ? c.variantIndex : -1;
    }

    function savePinPrefs() {
      const prefs = loadJson(PREFS_KEY, {});
      saveJson(PREFS_KEY, { ...prefs, pinsVisible, showResolvedPins, pinLayout });
    }
    function syncPinPrefsUI() {
      document.body.classList.toggle('pins-hidden', !pinsVisible);
      document.body.classList.toggle('pins-rail', pinLayout === 'rail');
      const vb = document.getElementById('pins-vis-btn');
      if (vb) {
        vb.textContent = pinsVisible ? '隐藏画板图钉 (H)' : '显示画板图钉 (H)';
        vb.classList.toggle('pins-off', !pinsVisible);
        vb.title = pinsVisible ? '隐藏画板上的图钉 (H)' : '显示画板上的图钉 (H)';
      }
      const rb = document.getElementById('pin-resolved-btn');
      if (rb) rb.textContent = `已完成钉: ${showResolvedPins ? '显' : '隐'}`;
      const lb = document.getElementById('pin-layout-btn');
      if (lb) lb.textContent = `位置: ${pinLayout === 'rail' ? '轨道' : '原位'}`;
    }
    function togglePinsVisible(force) {
      pinsVisible = typeof force === 'boolean' ? force : !pinsVisible;
      closePinClusterMenu();
      syncPinPrefsUI();
      savePinPrefs();
      showToast(pinsVisible ? '已显示画板图钉' : '已隐藏画板图钉（按 H 恢复）', 1800);
    }
    function toggleShowResolvedPins() {
      showResolvedPins = !showResolvedPins;
      closePinClusterMenu();
      syncPinPrefsUI();
      savePinPrefs();
      renderPins();
    }
    function togglePinLayout() {
      pinLayout = pinLayout === 'rail' ? 'dots' : 'rail';
      closePinClusterMenu();
      syncPinPrefsUI();
      savePinPrefs();
      renderPins();
      showToast(pinLayout === 'rail' ? '图钉已移至画板右侧轨道（不挡正文）' : '图钉已切回原位圆点（近距自动聚合）', 2000);
    }
    function closePinClusterMenu() {
      const menu = document.getElementById('pin-cluster-menu');
      if (menu) menu.classList.remove('open');
    }
    function setCommentHoverHighlight(id, on) {
      if (!id) return;
      const esc = CSS.escape(id);
      document.querySelectorAll(`[data-cid="${esc}"]`).forEach(el => el.classList.toggle('is-hover', on));
      document.querySelectorAll(`.pin-cluster`).forEach(cl => {
        const ids = (cl.dataset.cids || '').split(',');
        if (ids.includes(id)) cl.classList.toggle('is-hover', on);
      });
    }
    function openPinClusterMenu(anchorEl, group) {
      const menu = document.getElementById('pin-cluster-menu');
      if (!menu) return;
      menu.innerHTML = group.map(item => {
        const { c, num, stateCls, stateTag } = item;
        return `<button type="button" class="pcm-item" data-cid="${escapeHtml(c.id)}">
          <span class="pcm-dot${stateCls}">${num}</span>
          <span class="pcm-text">${escapeHtml(c.text || '')}</span>
          <span class="pcm-state">${stateTag}</span>
        </button>`;
      }).join('');
      menu.querySelectorAll('.pcm-item').forEach(btn => {
        const cid = btn.dataset.cid;
        btn.addEventListener('mouseenter', () => setCommentHoverHighlight(cid, true));
        btn.addEventListener('mouseleave', () => setCommentHoverHighlight(cid, false));
        btn.addEventListener('click', (e) => {
          e.stopPropagation();
          setCommentHoverHighlight(cid, false);
          closePinClusterMenu();
          toggleDrawer(true);
          jumpToComment(cid);
        });
      });
      menu.classList.add('open');
      const rect = anchorEl.getBoundingClientRect();
      const mw = Math.min(260, menu.offsetWidth || 210);
      const mh = Math.min(240, menu.offsetHeight || 120);
      let left = rect.right + 6;
      if (left + mw > window.innerWidth - 10) left = Math.max(10, rect.left - mw - 6);
      let top = rect.top - 4;
      if (top + mh > window.innerHeight - 10) top = Math.max(10, window.innerHeight - mh - 10);
      menu.style.left = left + 'px';
      menu.style.top = top + 'px';
    }
    function buildPinClusters(items, wPx, hPx, thresholdPx = 24) {
      const visited = new Set();
      const groups = [];
      for (let i = 0; i < items.length; i++) {
        if (visited.has(i)) continue;
        visited.add(i);
        const seed = items[i];
        if (seed.c.id === tempRevealId) {
          groups.push([seed]);
          continue;
        }
        const group = [seed];
        const queue = [seed];
        while (queue.length) {
          const cur = queue.shift();
          const cx = (Number(cur.c.xPct) || 0) / 100 * wPx;
          const cy = (Number(cur.c.yPct) || 0) / 100 * hPx;
          for (let j = 0; j < items.length; j++) {
            if (visited.has(j) || items[j].c.id === tempRevealId) continue;
            const nx = (Number(items[j].c.xPct) || 0) / 100 * wPx;
            const ny = (Number(items[j].c.yPct) || 0) / 100 * hPx;
            if (Math.hypot(cx - nx, cy - ny) < thresholdPx) {
              visited.add(j);
              group.push(items[j]);
              queue.push(items[j]);
            }
          }
        }
        groups.push(group);
      }
      return groups;
    }

    function jumpToComment(id) {
      const idx = comments.findIndex(c => c.id === id);
      if (idx < 0) return;
      const c = comments[idx];
      if (!pinsVisible) {
        pinsVisible = true;
        syncPinPrefsUI();
        savePinPrefs();
      }
      tempRevealId = id;
      if (_tempRevealTimer) clearTimeout(_tempRevealTimer);
      renderPins();
      const vIdx = resolveCommentVariantIdx(c);
      if (vIdx >= 0) focusArtboard(vIdx, c.yPct);
      const esc = CSS.escape(id);
      document.querySelectorAll(`.pin[data-cid="${esc}"], .pin-rail-dot[data-cid="${esc}"], .pin-rail-anchor[data-cid="${esc}"], .pin-rail-line[data-cid="${esc}"], .pin-region[data-cid="${esc}"]`).forEach(el => {
        el.classList.remove('pulse');
        void el.offsetWidth;
        el.classList.add('pulse');
        if (el.classList.contains('pin-region')) el.classList.add('temp-reveal');
      });
      _tempRevealTimer = setTimeout(() => {
        _tempRevealTimer = 0;
        if (tempRevealId === id) {
          tempRevealId = '';
          renderPins();
        }
      }, 3200);
    }

    function renderPins() {
      const byVariant = new Map();
      variants.forEach((_, vIdx) => {
        const layer = document.getElementById('pin-layer-' + vIdx);
        if (layer) layer.innerHTML = '';
        const rail = document.getElementById('pin-rail-' + vIdx);
        if (rail) rail.innerHTML = '';
      });
      comments.forEach((c, i) => {
        const vIdx = resolveCommentVariantIdx(c);
        if (vIdx < 0) return;
        const queued = isCommentQueued(c);
        const stateCls = c.status === 'resolved' ? ' resolved' : (queued ? ' queued' : '');
        const stateTag = c.status === 'resolved' ? '已完成' : (queued ? '待发' : '已发');
        const visibleOnBoard = (c.status !== 'resolved') || showResolvedPins || c.id === tempRevealId;
        if (!visibleOnBoard) return;
        if (!byVariant.has(vIdx)) byVariant.set(vIdx, []);
        byVariant.get(vIdx).push({ c, num: i + 1, queued, stateCls, stateTag });
      });

      byVariant.forEach((items, vIdx) => {
        const layer = document.getElementById('pin-layer-' + vIdx);
        const rail = document.getElementById('pin-rail-' + vIdx);
        const phone = document.getElementById('phone-' + vIdx);
        if (!layer) return;
        const wPx = (phone && phone.offsetWidth) || currentVp || 375;
        const hPx = (phone && phone.offsetHeight) || 680;

        items.forEach(({ c, stateCls }) => {
          if (c.region && Number(c.region.wPct) > 0 && Number(c.region.hPct) > 0) {
            const reg = document.createElement('div');
            reg.className = 'pin-region' + stateCls + (c.id === tempRevealId ? ' temp-reveal' : '');
            reg.dataset.cid = c.id;
            reg.style.left = c.region.xPct + '%';
            reg.style.top = c.region.yPct + '%';
            reg.style.width = c.region.wPct + '%';
            reg.style.height = c.region.hPct + '%';
            layer.appendChild(reg);
          }
          if (pinLayout === 'rail' && rail) {
            const line = document.createElement('div');
            line.className = 'pin-rail-line' + stateCls;
            line.dataset.cid = c.id;
            line.style.left = c.xPct + '%';
            line.style.right = '0';
            line.style.top = c.yPct + '%';
            layer.appendChild(line);
            const anchor = document.createElement('div');
            anchor.className = 'pin-rail-anchor' + stateCls;
            anchor.dataset.cid = c.id;
            anchor.style.left = c.xPct + '%';
            anchor.style.top = c.yPct + '%';
            layer.appendChild(anchor);
          }
        });

        const groups = buildPinClusters(items, wPx, hPx, 24);
        groups.forEach(group => {
          if (group.length === 1) {
            const { c, num, stateCls, stateTag } = group[0];
            const pin = document.createElement('button');
            pin.type = 'button';
            pin.className = 'pin' + stateCls;
            pin.dataset.cid = c.id;
            pin.style.left = c.xPct + '%';
            pin.style.top = c.yPct + '%';
            pin.title = `#${num} [${stateTag}] ${c.text}`;
            pin.innerHTML = `<span>${num}</span>`;
            pin.onmouseenter = () => setCommentHoverHighlight(c.id, true);
            pin.onmouseleave = () => setCommentHoverHighlight(c.id, false);
            pin.onclick = (e) => {
              e.stopPropagation();
              closePinClusterMenu();
              toggleDrawer(true);
              jumpToComment(c.id);
            };
            layer.appendChild(pin);
          } else {
            const avgX = group.reduce((s, it) => s + (Number(it.c.xPct) || 0), 0) / group.length;
            const avgY = group.reduce((s, it) => s + (Number(it.c.yPct) || 0), 0) / group.length;
            const hasQueued = group.some(it => it.queued);
            const allResolved = group.every(it => it.c.status === 'resolved');
            const clStateCls = allResolved ? ' resolved' : (hasQueued ? ' queued' : '');
            const cl = document.createElement('button');
            cl.type = 'button';
            cl.className = 'pin-cluster' + clStateCls;
            cl.dataset.cids = group.map(it => it.c.id).join(',');
            cl.style.left = avgX.toFixed(2) + '%';
            cl.style.top = avgY.toFixed(2) + '%';
            cl.title = `${group.length} 条批注聚合（点击选择）：` + group.map(it => `#${it.num}`).join('、');
            cl.textContent = String(group.length);
            cl.onmouseenter = () => group.forEach(it => setCommentHoverHighlight(it.c.id, true));
            cl.onmouseleave = () => group.forEach(it => setCommentHoverHighlight(it.c.id, false));
            cl.onclick = (e) => {
              e.stopPropagation();
              openPinClusterMenu(cl, group);
            };
            layer.appendChild(cl);
          }
        });

        if (rail && pinLayout === 'rail') {
          const sorted = items.slice().sort((a, b) => (Number(a.c.yPct) || 0) - (Number(b.c.yPct) || 0));
          let lastY = -999;
          sorted.forEach(it => {
            const desiredY = (Number(it.c.yPct) || 0) / 100 * hPx;
            const placedY = Math.max(12, Math.min(hPx - 12, Math.max(desiredY, lastY + 24)));
            lastY = placedY;
            const dot = document.createElement('button');
            dot.type = 'button';
            dot.className = 'pin-rail-dot' + it.stateCls;
            dot.dataset.cid = it.c.id;
            dot.style.top = placedY.toFixed(1) + 'px';
            dot.title = `#${it.num} [${it.stateTag}] ${it.c.text}`;
            dot.textContent = String(it.num);
            dot.onmouseenter = () => setCommentHoverHighlight(it.c.id, true);
            dot.onmouseleave = () => setCommentHoverHighlight(it.c.id, false);
            dot.onclick = (e) => {
              e.stopPropagation();
              toggleDrawer(true);
              jumpToComment(it.c.id);
            };
            rail.appendChild(dot);
          });
        }
      });

      renderDraftVisuals();
      const pendingCount = comments.filter(c => c.status !== 'resolved').length;
      const queuedCount = comments.filter(isCommentQueued).length;
      const resolvedCount = comments.length - pendingCount;
      const badge = document.getElementById('pending-badge');
      badge.textContent = String(pendingCount);
      badge.classList.toggle('zero', pendingCount === 0);
      const batchBtn = document.getElementById('send-batch-btn');
      if (batchBtn) {
        batchBtn.style.display = SERVER_CFG.enabled ? '' : 'none';
        batchBtn.disabled = sendInFlight || queuedCount === 0;
        batchBtn.textContent = sendInFlight ? '发送中…' : `发给 AI (${queuedCount})`;
        batchBtn.title = sendInFlight
          ? '正在推送批注，请稍候'
          : (queuedCount > 0 ? `打包发送全部 ${queuedCount} 条待发批注给 AI` : '暂无待发批注');
      }
      if (typeof renderNavPanel === 'function') renderNavPanel();
      const cleanBtn = document.getElementById('clean-resolved-btn');
      if (cleanBtn) {
        cleanBtn.disabled = resolvedCount === 0;
        cleanBtn.textContent = `清理已完成 (${resolvedCount})`;
        cleanBtn.title = resolvedCount > 0 ? `一键删除全部 ${resolvedCount} 条已完成批注` : '暂无已完成批注';
      }
    }

    function toggleCommentFilter() {
      onlyPending = !onlyPending;
      document.getElementById('filter-btn').textContent = onlyPending ? '显示全部' : '只看待处理';
      renderComments();
    }
    function renderComments() {
      const listEl = document.getElementById('comment-list');
      const indexed = comments.map((c, i) => ({ c, num: i + 1 }))
        .filter(x => !onlyPending || x.c.status !== 'resolved');
      if (!indexed.length) {
        listEl.innerHTML = `<div class="c-empty">暂无${onlyPending ? '待处理' : ''}批注。<br/>按 <strong>C</strong> 或点顶部「钉批注」，在画板任意位置点击即可标注。</div>`;
        return;
      }
      listEl.innerHTML = indexed.map(({ c, num }) => {
        const queued = isCommentQueued(c);
        const stateCls = c.status === 'resolved' ? 'resolved' : (queued ? 'queued' : 'sent');
        const stateLabel = c.status === 'resolved' ? '已完成' : (queued ? '待发' : '已发送');
        const isSending = sendInFlight && sendingIds.has(c.id);
        const sendBtn = (SERVER_CFG.enabled && c.status !== 'resolved')
          ? `<button type="button" class="ab-btn${queued ? ' copy' : ''}"${sendInFlight ? ' disabled' : ''} onclick="sendQueuedComments(['${escapeHtml(c.id)}'], event)">${isSending ? '发送中…' : (queued ? '发送' : '重推')}</button>`
          : '';
        return `
        <div class="c-card ${stateCls}" onclick="jumpToComment('${escapeHtml(c.id)}')" onmouseenter="setCommentHoverHighlight('${escapeHtml(c.id)}', true)" onmouseleave="setCommentHoverHighlight('${escapeHtml(c.id)}', false)">
          <div class="c-meta">
            <span title="${escapeHtml(c.variantLabel)}"><span class="c-num">${num}</span> ${escapeHtml(c.variantLabel)}${c.mode === 'branch' ? `<span class="c-mode-badge">${c.branchScope === 'patch' ? '局部衍生' : '衍生'} ${Number(c.branchCount) || 3} 版</span>` : ''}</span>
            <span class="c-status ${stateCls}">${stateLabel}</span>
          </div>
          <div class="c-target">${escapeHtml(c.targetSummary || '')} · (${c.xPct}%, ${c.yPct}%)${c.region ? ` · 框选 ${c.region.wPct}%×${c.region.hPct}%` : ''}</div>
          <div class="c-text">${escapeHtml(c.text)}</div>
          ${c.reply ? `<div class="c-reply">AI: ${escapeHtml(c.reply)}</div>` : ''}
          <div class="c-actions">
            ${sendBtn}
            <button type="button" class="ab-btn" onclick="toggleCommentResolved('${escapeHtml(c.id)}', event)">${c.status === 'resolved' ? '重开' : '标为完成'}</button>
            <button type="button" class="ab-btn" onclick="deleteComment('${escapeHtml(c.id)}', event)">删除</button>
          </div>
        </div>
      `;
      }).join('');
    }

    function commentsToMarkdown() {
      const items = comments.map((c, i) => ({ c, num: i + 1 }))
        .filter(x => !onlyPending || x.c.status !== 'resolved');
      if (!items.length) return '';
      const lines = [`## 画布批注（${TITLE}）`, ''];
      items.forEach(({ c, num }) => {
        const status = c.status === 'resolved' ? '[已完成]' : (isCommentQueued(c) ? '[待发]' : '[已发]');
        const modeTag = c.mode === 'branch' ? ` [${c.branchScope === 'patch' ? '局部衍生' : '衍生'} ${Number(c.branchCount) || 3} 版]` : '';
        const regNote = c.region ? ` · 区域 (${c.region.xPct}%, ${c.region.yPct}%, ${c.region.wPct}%×${c.region.hPct}%)` : '';
        lines.push(`${num}. ${status}${modeTag} **${c.variantLabel}** (\`${c.sourceFile}\`) @ (${c.xPct}%, ${c.yPct}%)${regNote} · \`${c.targetSummary}\``);
        lines.push(`   - 意见：${c.text.replace(/\n/g, '\n   ')}`);
        if (c.reply) lines.push(`   - 回复：${c.reply}`);
      });
      return lines.join('\n');
    }
    async function copyCommentsMarkdown() {
      const md = commentsToMarkdown();
      if (!md) { showToast('没有可复制的批注'); return; }
      try {
        await navigator.clipboard.writeText(md);
        showToast('已复制批注 Markdown，可直接粘贴给 AI');
      } catch (e) {
        const ta = document.createElement('textarea'); ta.value = md;
        document.body.appendChild(ta); ta.select(); document.execCommand('copy'); document.body.removeChild(ta);
        showToast('已复制批注 Markdown');
      }
    }
    function exportCommentsJson() {
      const blob = new Blob([JSON.stringify(comments, null, 2)], { type: 'application/json' });
      const a = document.createElement('a');
      a.href = URL.createObjectURL(blob);
      a.download = 'wxsvg-comments.json';
      a.click();
      URL.revokeObjectURL(a.href);
    }
    function triggerImportComments() {
      document.getElementById('import-comments-input').click();
    }
    function handleImportComments(e) {
      const f = e.target.files && e.target.files[0];
      if (!f) return;
      const reader = new FileReader();
      reader.onload = () => {
        try {
          const arr = JSON.parse(String(reader.result || '[]'));
          if (!Array.isArray(arr)) throw new Error('格式须为 JSON 数组');
          comments = arr;
          saveJson(COMMENTS_KEY, comments);
          renderPins(); renderComments();
          showToast('已导入 ' + comments.length + ' 条批注');
        } catch (err) {
          showToast('导入失败：' + err.message);
        }
      };
      reader.readAsText(f);
      e.target.value = '';
    }

    /* ---------- Trash & Cleanup ---------- */
    function getDownstreamLabels(targetKey) {
      return variants
        .filter(ov => ov.key !== targetKey && getMeta(ov.key).parent === targetKey)
        .map(ov => ov.label);
    }
    function updateTrashBadge(count) {
      const btn = document.getElementById('trash-btn');
      const badge = document.getElementById('trash-badge');
      const n = Number(count || 0);
      if (badge) {
        badge.textContent = String(n);
        badge.classList.toggle('zero', n === 0);
      }
      if (btn) {
        const label = SERVER_CFG.enabled ? '回收站' : '已隐藏';
        btn.childNodes[0].nodeValue = label + ' ';
      }
    }
    async function fetchTrashItems() {
      if (!SERVER_CFG.enabled) return;
      try {
        const res = await fetch('/api/trash?t=' + Date.now()).then(r => r.json());
        if (res && res.ok && Array.isArray(res.items)) {
          trashItems = res.items;
          updateTrashBadge(trashItems.length);
        }
      } catch (e) {}
    }
    function renderTrashDrawer() {
      const listEl = document.getElementById('trash-list');
      const titleEl = document.getElementById('trash-drawer-title');
      const cleanBtn = document.getElementById('clean-rejected-btn');
      const emptyBtn = document.getElementById('empty-trash-btn');
      if (!listEl) return;
      const rejectedCount = variants.filter(v => {
        const dec = getMeta(v.key).decision || '';
        const visible = SERVER_CFG.enabled || !hiddenKeys.includes(v.key);
        return dec === 'reject' && visible;
      }).length;
      if (cleanBtn) {
        cleanBtn.textContent = `清理已弃用 (${rejectedCount})`;
        cleanBtn.disabled = rejectedCount === 0;
        cleanBtn.style.opacity = rejectedCount === 0 ? '0.5' : '1';
      }
      if (!SERVER_CFG.enabled) {
        if (titleEl) titleEl.textContent = '已隐藏方案';
        if (emptyBtn) emptyBtn.style.display = 'none';
        updateTrashBadge(hiddenKeys.length);
        const items = hiddenKeys.map(k => variants.find(v => v.key === k)).filter(Boolean);
        if (!items.length) {
          listEl.innerHTML = '<div class="c-empty">离线单文件模式无法删除磁盘文件；使用 <code>--serve</code> 启动可移入回收站并彻底清理。</div>';
          return;
        }
        listEl.innerHTML = items.map(v => `
          <div class="c-card">
            <div class="c-meta"><span><strong>${escapeHtml(v.label)}</strong></span><span>已隐藏</span></div>
            <div class="c-target">${escapeHtml(v.file)}</div>
            <div class="c-actions">
              <button type="button" class="ab-btn save" onclick="restoreHiddenVariant('${escapeHtml(v.key)}')">显示</button>
            </div>
          </div>
        `).join('');
        return;
      }
      if (titleEl) titleEl.textContent = '回收站';
      if (emptyBtn) {
        emptyBtn.style.display = '';
        emptyBtn.disabled = trashItems.length === 0;
        emptyBtn.style.opacity = trashItems.length === 0 ? '0.5' : '1';
      }
      updateTrashBadge(trashItems.length);
      if (!trashItems.length) {
        listEl.innerHTML = '<div class="c-empty">回收站为空。<br/>移入的方案会暂存在 <code>.wxsvg_trash/</code>，可随时还原，或在这里彻底删除文件与 .bak 备份（不会影响共享图片）。</div>';
        return;
      }
      const decNames = { adopt: '已采纳', keep: '保留', reject: '已弃用', '': '未决定' };
      listEl.innerHTML = trashItems.map(it => {
        const ts = it.trashedAt ? it.trashedAt.replace('T', ' ').slice(0, 19) : '';
        const bakTag = it.hasBak ? ' · 含 .bak' : '';
        return `
          <div class="c-card">
            <div class="c-meta">
              <span><strong>${escapeHtml(it.label || it.origName || '')}</strong>${it.group ? ' · ' + escapeHtml(it.group) : ''}</span>
              <span>${escapeHtml(decNames[it.decision || ''] || '')}</span>
            </div>
            <div class="c-target" title="${escapeHtml(it.origPath || '')}">${escapeHtml(it.origPath || '')}</div>
            <div class="c-meta"><span>${escapeHtml(String(it.sizeKb || 0))}KB${bakTag}</span><span>${escapeHtml(ts)}</span></div>
            <div class="c-actions">
              <button type="button" class="ab-btn save" onclick="restoreTrashItem('${escapeHtml(it.id)}')">还原</button>
              <button type="button" class="ab-btn danger" onclick="purgeTrashItem('${escapeHtml(it.id)}', '${escapeHtml(it.label || it.origName || '')}')">彻底删除</button>
            </div>
          </div>
        `;
      }).join('');
    }
    function applyRemovedKeysLocally(removedKeys, nextVariants, nextState, nextVersion, updatedKeys = []) {
      if (focusIdx >= 0 && variants[focusIdx] && removedKeys.includes(variants[focusIdx].key)) {
        closeFocusOverlay();
      }
      if (nextState) applyServerSnapshot(nextState, nextState.revision);
      if (nextVersion) serverVersion = nextVersion;
      if (Array.isArray(nextVariants)) {
        const oldByKey = {};
        const oldPosByKey = {};
        variants.forEach((v, i) => {
          oldByKey[v.key] = v;
          oldPosByKey[v.key] = artboardPos[i];
        });
        Object.keys(activePatchPreviews).forEach(pk => {
          if (removedKeys.includes(pk) || removedKeys.includes(activePatchPreviews[pk].patchKey)) {
            delete activePatchPreviews[pk];
          }
        });
        const forceRefresh = new Set(updatedKeys || []);
        const newPos = {};
        variants = nextVariants.map((sv, idx) => {
          const key = sv.key || sv.file;
          const prev = oldByKey[key];
          newPos[idx] = oldPosByKey[key] || getMeta(key).pos || { x: idx * (currentVp + 64), y: 0 };
          if (prev) {
            const shouldRefresh = sv.snippet !== undefined && (forceRefresh.has(key) || (!prev.dirty && sv.sha && prev.sha !== sv.sha));
            if (shouldRefresh) {
              return {
                ...prev, idx, snippet: sv.snippet, origSnippet: sv.snippet,
                dirty: false, editCount: 0, pendingServerSnippet: null,
                localDataImages: countDataImages(sv.snippet),
                report: sv.report, sha: sv.sha || '', group: sv.group || '',
                patch: sv.patch !== undefined ? sv.patch : prev.patch
              };
            }
            return { ...prev, idx, report: sv.report, sha: sv.sha || '', group: sv.group || '' };
          }
          return {
            ...sv, idx, key, group: sv.group || '', sha: sv.sha || '',
            origSnippet: sv.snippet, dirty: false, editCount: 0,
            pendingServerSnippet: null, localDataImages: countDataImages(sv.snippet)
          };
        });
        artboardPos = newPos;
        renderAllArtboards();
      }
    }
    async function moveKeysToTrash(targetVariants) {
      if (!targetVariants.length) return;
      if (!SERVER_CFG.enabled) {
        targetVariants.forEach(v => { if (!hiddenKeys.includes(v.key)) hiddenKeys.push(v.key); });
        saveJson(HIDDEN_KEY, hiddenKeys);
        applyFilters();
        updateTrashBadge(hiddenKeys.length);
        showToast(`已在离线视图隐藏 ${targetVariants.length} 个方案`);
        return;
      }
      const warnings = [];
      targetVariants.forEach(v => {
        if ((getMeta(v.key).decision || '') === 'adopt') warnings.push(`• 「${v.label}」当前为【已采纳】方案`);
        const kids = getDownstreamLabels(v.key);
        if (kids.length) warnings.push(`• 「${v.label}」被 ${kids.join('、')} 引用为上游（将自动清除连线）`);
      });
      const names = targetVariants.slice(0, 5).map(v => v.label).join('、') + (targetVariants.length > 5 ? ` 等 ${targetVariants.length} 个` : '');
      let msg = `将以下方案及对应 .bak 备份移入 .wxsvg_trash 回收站？\n${names}\n`;
      if (warnings.length) msg += `\n注意：\n${warnings.join('\n')}\n`;
      msg += '\n移入后可在右上角「回收站」还原或彻底删除。共享图片不会被删除。';
      if (!window.confirm(msg)) return;
      try {
        const resp = await fetch('/api/trash', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ keys: targetVariants.map(v => v.key), expectedRevision: stateRevision })
        });
        const res = await resp.json();
        if (resp.status === 409) {
          applyServerSnapshot(res.state, res.revision);
          showToast('状态已被其他窗口更新，请重试', 3200);
          return;
        }
        if (!resp.ok || !res.ok) throw new Error(res.error || '移入回收站失败');
        trashItems = Array.isArray(res.trash) ? res.trash : trashItems;
        updateTrashBadge(trashItems.length);
        applyRemovedKeysLocally(res.trashedKeys || targetVariants.map(v => v.key), res.variants, res.state, res.version);
        if (trashDrawerOpen) renderTrashDrawer();
        showToast(`已移入回收站：${names}（可在「回收站」还原或彻底删除）`, 3600);
      } catch (err) {
        showToast('移入回收站失败：' + err.message);
      }
    }
    function trashVariant(idx) {
      const v = variants[idx];
      if (!v) return;
      moveKeysToTrash([v]);
    }
    function cleanRejectedVariants() {
      const targets = variants.filter(v => {
        const dec = getMeta(v.key).decision || '';
        const visible = SERVER_CFG.enabled || !hiddenKeys.includes(v.key);
        return dec === 'reject' && visible;
      });
      if (!targets.length) { showToast('当前没有已弃用方案'); return; }
      moveKeysToTrash(targets);
    }
    function restoreHiddenVariant(key) {
      hiddenKeys = hiddenKeys.filter(k => k !== key);
      saveJson(HIDDEN_KEY, hiddenKeys);
      applyFilters();
      updateTrashBadge(hiddenKeys.length);
      renderTrashDrawer();
      showToast('已恢复显示');
    }
    async function restoreTrashItem(id) {
      if (!SERVER_CFG.enabled) return;
      try {
        const resp = await fetch('/api/trash/restore', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ id })
        });
        const res = await resp.json();
        if (!resp.ok || !res.ok) throw new Error(res.error || '还原失败');
        trashItems = Array.isArray(res.trash) ? res.trash : [];
        updateTrashBadge(trashItems.length);
        if (res.state) applyServerSnapshot(res.state, res.state.revision);
        if (res.version) serverVersion = res.version;
        if (Array.isArray(res.variants)) {
          applyRemovedKeysLocally([], res.variants, res.state, res.version);
        }
        renderTrashDrawer();
        showToast('已从回收站还原：' + (res.restoredLabel || ''));
      } catch (err) {
        showToast('还原失败：' + err.message, 3800);
      }
    }
    async function purgeTrashItem(id, label) {
      if (!SERVER_CFG.enabled) return;
      if (!window.confirm(`彻底删除「${label}」及其 .bak 备份？\n此操作不可恢复，共享图片（.wxsvg_assets/）不会被删除。`)) return;
      try {
        const resp = await fetch('/api/trash/' + encodeURIComponent(id), { method: 'DELETE' });
        const res = await resp.json();
        if (!resp.ok || !res.ok) throw new Error(res.error || '删除失败');
        trashItems = Array.isArray(res.trash) ? res.trash : [];
        updateTrashBadge(trashItems.length);
        if (res.version) serverVersion = res.version;
        renderTrashDrawer();
        showToast(`已彻底删除：${label}`);
      } catch (err) {
        showToast('彻底删除失败：' + err.message);
      }
    }
    async function emptyTrash() {
      if (!SERVER_CFG.enabled) return;
      if (!trashItems.length) { showToast('回收站已为空'); return; }
      if (!window.confirm(`彻底清空回收站中的全部 ${trashItems.length} 个方案及其 .bak 备份？\n此操作不可恢复，共享图片（.wxsvg_assets/）不会被删除。`)) return;
      try {
        const resp = await fetch('/api/trash/empty', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: '{}' });
        const res = await resp.json();
        if (!resp.ok || !res.ok) throw new Error(res.error || '清空失败');
        const n = res.purged || 0;
        trashItems = [];
        updateTrashBadge(0);
        if (res.version) serverVersion = res.version;
        renderTrashDrawer();
        showToast(`已彻底清空 ${n} 个方案`);
      } catch (err) {
        showToast('清空失败：' + err.message);
      }
    }

    /* ---------- Server Live Poll ---------- */
    function applyServerSnapshot(st, rev) {
      if (!st) return;
      if (typeof rev === 'number') stateRevision = rev;
      else if (typeof st.revision === 'number') stateRevision = st.revision;
      if (Array.isArray(st.comments)) {
        comments = st.comments;
        renderPins(); renderComments();
      }
      if (st.meta && typeof st.meta === 'object') {
        const prevMeta = variantMeta || {};
        variantMeta = st.meta;
        let anyMetaChanged = false;
        let anyBarMetaChanged = false;
        variants.forEach((v, idx) => {
          const pm = prevMeta[v.key] || null;
          const nm = variantMeta[v.key] || null;
          if (JSON.stringify(pm) !== JSON.stringify(nm)) {
            anyMetaChanged = true;
            const barChanged = !pm || !nm || pm.decision !== nm.decision || pm.parent !== nm.parent || pm.group !== nm.group || pm.note !== nm.note;
            if (barChanged) {
              anyBarMetaChanged = true;
              applyDecisionClass(idx);
              renderArtboardBar(idx);
            }
          }
        });
        if (anyMetaChanged || Object.keys(prevMeta).length !== Object.keys(variantMeta).length) {
          if (anyBarMetaChanged) applyFilters();
          renderLineageEdges();
        }
      }
    }

    async function initServerAndPoll() {
      const pill = document.getElementById('mode-pill');
      const pillText = document.getElementById('mode-pill-text');
      if (!SERVER_CFG.enabled) {
        comments = EMBEDDED_FB.comments.length ? EMBEDDED_FB.comments : loadJson(COMMENTS_KEY, []);
        variantMeta = Object.keys(EMBEDDED_FB.meta).length ? EMBEDDED_FB.meta : loadJson(META_KEY, {});
        hiddenKeys = loadJson(HIDDEN_KEY, []);
        updateTrashBadge(hiddenKeys.length);
        variants.forEach((_, idx) => { applyDecisionClass(idx); renderArtboardBar(idx); });
        applyFilters();
        renderPins(); renderComments();
        renderLineageEdges();
        return;
      }
      pill.classList.remove('offline');
      pill.classList.add('live');
      pillText.textContent = '实时协作 · 目录热发现';
      try {
        const st0 = await fetch('/api/state?t=' + Date.now()).then(r => r.json());
        if (st0 && st0.ok) {
          applyServerSnapshot(st0, st0.revision);
          if (typeof st0.trashCount === 'number') updateTrashBadge(st0.trashCount);
          if (st0.version) serverVersion = st0.version;
        }
      } catch (e) {}

      setInterval(async () => {
        try {
          const st = await fetch('/api/state?since=' + encodeURIComponent(serverVersion) + '&t=' + Date.now()).then(r => r.json());
          if (!st || st.unchanged || !st.version || st.version === serverVersion) return;
          serverVersion = st.version;
          applyServerSnapshot(st, st.revision);
          if (typeof st.trashCount === 'number') updateTrashBadge(st.trashCount);
          if (trashDrawerOpen) await fetchTrashItems().then(() => renderTrashDrawer());
          if (Array.isArray(st.variants)) {
            const oldKeys = variants.map(v => v.key);
            const newKeys = st.variants.map(v => v.key || v.file);
            const membershipChanged = oldKeys.length !== newKeys.length || oldKeys.some((k, i) => k !== newKeys[i]);
            if (membershipChanged) {
              const oldByKey = {};
              const oldPosByKey = {};
              variants.forEach((v, i) => {
                oldByKey[v.key] = v;
                oldPosByKey[v.key] = artboardPos[i];
              });
              let maxX = -Infinity;
              Object.values(oldPosByKey).forEach(p => { if (p && p.x > maxX) maxX = p.x; });
              let nextX = Number.isFinite(maxX) ? maxX + currentVp + 64 : 0;
              const added = [];
              const addedByParent = {};
              const oldVariants = variants;
              variants = st.variants.map((sv, idx) => {
                const key = sv.key || sv.file;
                const prev = oldByKey[key];
                if (prev) {
                  const pos = oldPosByKey[key] || getMeta(key).pos || { x: idx * (currentVp + 64), y: 0 };
                  artboardPos[idx] = pos;
                  if (sv.snippet !== prev.origSnippet) {
                    if (prev.dirty) return { ...prev, idx, report: sv.report, sha: sv.sha || '', group: sv.group || '', pendingServerSnippet: sv.snippet };
                    return { ...prev, idx, snippet: sv.snippet, origSnippet: sv.snippet, report: sv.report, sha: sv.sha || '', group: sv.group || '', localDataImages: countDataImages(sv.snippet) };
                  }
                  return { ...prev, idx, report: sv.report, sha: sv.sha || '', group: sv.group || '' };
                }
                added.push(sv.label);
                const svIsPatch = sv.patch && typeof sv.patch === 'object';
                if (getMeta(key).pos) {
                  artboardPos[idx] = getMeta(key).pos;
                } else if (svIsPatch && sv.patch.parentKey) {
                  const pp = oldPosByKey[sv.patch.parentKey] || null;
                  if (pp) {
                    const prevCount = oldVariants.filter(ov => isPatchVariant(ov) && ov.patch.parentKey === sv.patch.parentKey).length;
                    const addIdx = addedByParent[sv.patch.parentKey] || 0;
                    addedByParent[sv.patch.parentKey] = addIdx + 1;
                    artboardPos[idx] = { x: pp.x + currentVp + 64, y: pp.y + (prevCount + addIdx) * 260 };
                  } else {
                    artboardPos[idx] = { x: nextX, y: 0 };
                    nextX += currentVp + 64;
                  }
                } else {
                  artboardPos[idx] = { x: nextX, y: 0 };
                  nextX += currentVp + 64;
                }
                return {
                  ...sv, idx, key, group: sv.group || '', sha: sv.sha || '',
                  origSnippet: sv.snippet, dirty: false, editCount: 0,
                  pendingServerSnippet: null, localDataImages: countDataImages(sv.snippet)
                };
              });
              renderAllArtboards();
              if (autoAvoidOverlap && hasArtboardOverlap()) autoArrange(false);
              showToast(added.length ? `已自动发现新方案：${added.join('、')}` : '目录方案列表已同步');
            } else {
              let anyUpdated = false;
              st.variants.forEach((sv, idx) => {
                if (!variants[idx]) return;
                const prevReportJson = JSON.stringify(variants[idx].report || null);
                const prevGroup = variants[idx].group || '';
                variants[idx].report = sv.report;
                variants[idx].sha = sv.sha || '';
                variants[idx].group = sv.group || '';
                if (sv.snippet !== variants[idx].origSnippet) {
                  if (variants[idx].dirty) {
                    variants[idx].pendingServerSnippet = sv.snippet;
                    renderArtboardBar(idx);
                  } else {
                    variants[idx].snippet = sv.snippet;
                    variants[idx].origSnippet = sv.snippet;
                    variants[idx].localDataImages = countDataImages(sv.snippet);
                    renderArtboardBar(idx);
                    mountVariant(idx);
                    if (focusIdx === idx) replayFocus();
                    anyUpdated = true;
                  }
                } else if (prevReportJson !== JSON.stringify(sv.report || null) || prevGroup !== (sv.group || '')) {
                  renderArtboardBar(idx);
                }
              });
              if (anyUpdated) showToast('检测到源文件更新，画布已热重载');
            }
            if (st.maxDuration && st.maxDuration !== MAX_DUR) {
              MAX_DUR = st.maxDuration;
              document.getElementById('time-range').max = String(MAX_DUR);
            }
          }
        } catch (err) {
          pill.classList.remove('live');
          pill.classList.add('offline');
          pillText.textContent = '服务已断开';
        }
      }, 1200);
    }

    /* ---------- Custom Tooltip ---------- */
    function bindTooltips() {
      const tipEl = document.getElementById('wx-tip');
      if (!tipEl) return;
      let activeEl = null;
      let showTimer = 0;
      let lastHideAt = 0;

      function promoteTitle(el) {
        if (!el || el.nodeType !== 1 || el.tagName.toUpperCase() === 'TITLE') return '';
        if (el.hasAttribute('title')) {
          const t = (el.getAttribute('title') || '').trim();
          el.removeAttribute('title');
          if (t) {
            el.setAttribute('data-tip', t);
            if (!el.hasAttribute('aria-label')) el.setAttribute('aria-label', t);
          } else {
            el.removeAttribute('data-tip');
          }
          return t;
        }
        return (el.getAttribute('data-tip') || '').trim();
      }

      function findTipTarget(node) {
        let cur = node && node.nodeType === 1 ? node : (node ? node.parentElement : null);
        while (cur && cur !== document.body && cur !== document.documentElement) {
          if (cur.tagName && cur.tagName.toUpperCase() !== 'TITLE' && (cur.hasAttribute('title') || cur.hasAttribute('data-tip'))) {
            const txt = promoteTitle(cur);
            if (txt) return cur;
          }
          cur = cur.parentElement;
        }
        return null;
      }

      function positionTip(el) {
        const rect = el.getBoundingClientRect();
        if (!rect.width && !rect.height) return false;
        const vw = window.innerWidth;
        const vh = window.innerHeight;
        const gap = 8;
        const tw = tipEl.offsetWidth;
        const th = tipEl.offsetHeight;
        let x = rect.left + (rect.width - tw) / 2;
        x = Math.max(8, Math.min(vw - tw - 8, x));
        let y = rect.top - th - gap;
        if (y < 8) {
          y = rect.bottom + gap;
          if (y + th > vh - 8) y = Math.max(8, vh - th - 8);
        }
        tipEl.style.transform = `translate3d(${Math.round(x)}px, ${Math.round(y)}px, 0)`;
        return true;
      }

      function showTip(el) {
        if (!el || !el.isConnected || document.body.classList.contains('is-zooming')) return;
        const text = promoteTitle(el);
        if (!text) return;
        tipEl.textContent = text;
        tipEl.setAttribute('aria-hidden', 'false');
        tipEl.style.transform = 'translate3d(-9999px, -9999px, 0)';
        if (!positionTip(el)) return;
        tipEl.classList.add('show');
      }

      function hideTip(immediate) {
        if (showTimer) { clearTimeout(showTimer); showTimer = 0; }
        if (tipEl.classList.contains('show')) lastHideAt = Date.now();
        activeEl = null;
        tipEl.classList.remove('show');
        tipEl.setAttribute('aria-hidden', 'true');
        if (immediate) tipEl.style.transform = 'translate3d(-9999px, -9999px, 0)';
      }

      document.addEventListener('pointerover', e => {
        if (e.pointerType && e.pointerType !== 'mouse' && e.pointerType !== 'pen') return;
        const target = findTipTarget(e.target);
        if (!target) {
          if (activeEl) hideTip(false);
          return;
        }
        if (target === activeEl) return;
        if (showTimer) { clearTimeout(showTimer); showTimer = 0; }
        activeEl = target;
        const delay = (tipEl.classList.contains('show') || (Date.now() - lastHideAt < 500)) ? 60 : 260;
        showTimer = setTimeout(() => {
          showTimer = 0;
          if (activeEl === target) showTip(target);
        }, delay);
      }, { passive: true });

      document.addEventListener('pointerout', e => {
        if (!activeEl) return;
        if (e.relatedTarget && activeEl.contains(e.relatedTarget)) return;
        const next = findTipTarget(e.relatedTarget);
        if (next === activeEl) return;
        hideTip(false);
      }, { passive: true });

      document.addEventListener('pointerdown', () => hideTip(true), { passive: true });
      document.addEventListener('wheel', () => hideTip(true), { passive: true });
      document.addEventListener('scroll', () => hideTip(true), { passive: true, capture: true });
      document.addEventListener('keydown', () => hideTip(true), { passive: true });
      window.addEventListener('blur', () => hideTip(true));
      window.addEventListener('resize', () => hideTip(true));
    }

    /* ---------- Boot ---------- */
    const prefs = loadJson(PREFS_KEY, {});
    autoAvoidOverlap = prefs.autoAvoidOverlap !== false;
    pinsVisible = prefs.pinsVisible !== false;
    showResolvedPins = prefs.showResolvedPins === true;
    smilPlayAll = prefs.smilPlayAll === true;
    compareSync = prefs.compareSync === true;
    compareKeys = Array.isArray(prefs.compareKeys) ? prefs.compareKeys.filter(k => typeof k === 'string') : [];
    pinLayout = prefs.pinLayout === 'rail' ? 'rail' : 'dots';
    syncPinPrefsUI();
    syncSmilModeUI();
    if (typeof prefs.navOpen === 'boolean') navOpen = prefs.navOpen;
    if (typeof prefs.minimapOpen === 'boolean') minimapOpen = prefs.minimapOpen;
    if (typeof prefs.minimapAutoFit === 'boolean') minimapAutoFit = prefs.minimapAutoFit;
    if (typeof prefs.focusChromeOn === 'boolean') focusChromeOn = prefs.focusChromeOn;
    if (prefs.articlePadMode === 0 || prefs.articlePadMode === 16) articlePadMode = prefs.articlePadMode;
    if (typeof prefs.showFoldGuide === 'boolean') showFoldGuide = prefs.showFoldGuide;
    if (typeof prefs.focusFitScale === 'boolean') focusFitScale = prefs.focusFitScale;
    if (['auto', 'on', 'off'].includes(prefs.focusGrabMode)) focusGrabMode = prefs.focusGrabMode;
    applyNavPanelUI(false);
    bindNavEdgePeek();
    applyMinimapUI(false);
    bindMinimapEvents();
    if (typeof prefs.devicePreset === 'string' && DEVICE_PRESETS.some(p => p.id === prefs.devicePreset)) {
      setDevicePreset(prefs.devicePreset);
    } else {
      setViewport(prefs.viewport || 375);
    }
    const focusScrollerEl = document.getElementById('focus-scroll-area');
    if (focusScrollerEl) focusScrollerEl.addEventListener('scroll', () => {
      syncFocusNavTitle();
      if (typeof updateFocusVBar === 'function') updateFocusVBar(true);
    }, { passive: true });
    document.addEventListener('pointermove', updateRatioBadgeForEvent, { passive: true });
    document.addEventListener('wheel', () => hideRatioBadge(), { passive: true });
    document.addEventListener('scroll', () => hideRatioBadge(), { passive: true, capture: true });
    applyDark(Boolean(prefs.dark));
    applyAvoidOverlap(autoAvoidOverlap, false);
    if (EMBEDDED_FB.meta && Object.keys(EMBEDDED_FB.meta).length) variantMeta = EMBEDDED_FB.meta;
    const savedLayout = loadJson(LAYOUT_KEY, null);
    if (savedLayout && savedLayout.artboardPos && Object.keys(savedLayout.artboardPos).length) {
      artboardPos = savedLayout.artboardPos;
      if (savedLayout.cam) cam = savedLayout.cam;
    } else {
      variants.forEach((v, idx) => {
        const mp = getMeta(v.key).pos;
        artboardPos[idx] = (mp && typeof mp.x === 'number') ? mp : { x: idx * ((prefs.viewport || 375) + 64), y: 0 };
      });
    }
    function syncTopbarOffset() {
      const tb = document.getElementById('topbar');
      if (!tb) return;
      const bottom = Math.ceil(tb.getBoundingClientRect().bottom + 10);
      document.documentElement.style.setProperty('--topbar-bottom', bottom + 'px');
    }
    syncTopbarOffset();
    if (window.ResizeObserver) {
      new ResizeObserver(syncTopbarOffset).observe(document.getElementById('topbar'));
    } else {
      window.addEventListener('resize', syncTopbarOffset);
    }
    setTool('browse');
    renderAllArtboards();
    if (autoAvoidOverlap && hasArtboardOverlap()) {
      autoArrange(true);
    } else if (savedLayout && savedLayout.cam) {
      applyCamera();
    } else {
      if (variants.some(v => isPatchVariant(v))) autoArrange(true);
      else fitAll(false);
    }
    syncOverlapUI();
    syncCompareUI();
    renderNavPanel();
    layoutMinimap();
    bindTooltips();
    document.addEventListener('visibilitychange', () => syncArtboardSmil());
    window.addEventListener('resize', () => { drawMinimap(); scheduleSmilViewportSync(); applyFocusFitScale(); hideRatioBadge(); });
    initServerAndPoll();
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


def _workspace_key(input_paths: list[Path], title: str) -> str:
    joined = "|".join(str(p.resolve()) for p in input_paths) + "|" + title
    return hashlib.sha1(joined.encode("utf-8")).hexdigest()[:12]


def _atomic_write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.{uuid.uuid4().hex[:6]}.tmp")
    with tmp.open("w", encoding="utf-8") as fh:
        fh.write(text)
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp, path)


def _sha1_text(text: str) -> str:
    return hashlib.sha1(text.encode("utf-8")).hexdigest()[:12]


_PATCH_COMMENT_RE = re.compile(r"^\s*<!--\s*wxsvg-patch:\s*(\{[\s\S]*?\})\s*-->\s*", re.I)
_TAG_TOKEN_RE = re.compile(
    r'<!--[\s\S]*?-->|</?(?:section|svg)\b(?:[^"\'>]|"[^"]*"|\'[^\']*\')*>',
    re.I,
)


def _sha1_norm(text: str) -> str:
    norm = re.sub(r"\s+", " ", text).strip()
    return _sha1_text(norm)


def _strip_patch_comment(raw: str) -> str:
    return _PATCH_COMMENT_RE.sub("", raw, count=1).strip()


def _scan_direct_blocks(text: str, offset: int = 0) -> list[tuple[int, int, str]]:
    stack: list[tuple[str, int]] = []
    blocks: list[tuple[int, int, str]] = []
    for m in _TAG_TOKEN_RE.finditer(text):
        tok = m.group(0)
        if tok.startswith("<!--"):
            continue
        is_close = tok.startswith("</")
        tm = re.match(r"</?(section|svg)\b", tok, re.I)
        if not tm:
            continue
        tag = tm.group(1).lower()
        if is_close:
            for i in range(len(stack) - 1, -1, -1):
                if stack[i][0] == tag:
                    _, start_pos = stack[i]
                    del stack[i:]
                    if not stack:
                        blocks.append((offset + start_pos, offset + m.end(), tag))
                    break
        elif tok.rstrip().endswith("/>"):
            if not stack:
                blocks.append((offset + m.start(), offset + m.end(), tag))
        else:
            stack.append((tag, m.start()))
    return blocks


def _find_module_spans(raw: str) -> tuple[str, list[tuple[int, int, str]]]:
    top = _scan_direct_blocks(raw, 0)
    if len(top) == 1 and top[0][2] == "section":
        s, e, _ = top[0]
        open_end = raw.find(">", s)
        close_start = raw.rfind("</", s, e)
        if open_end >= 0 and close_start > open_end:
            inner = _scan_direct_blocks(raw[open_end + 1 : close_start], open_end + 1)
            if len(inner) >= 2:
                return "inner", inner
    return "root", top


def _resolve_patch_parent(raw_parent: str, patch_path: Path, all_paths: list[Path]) -> str:
    if not raw_parent:
        return ""
    p = Path(raw_parent)
    all_resolved = {str(ap.resolve()): ap.resolve() for ap in all_paths}
    if p.is_absolute():
        rp = str(p.resolve())
        return rp if rp in all_resolved else ""
    rel_cand = str((patch_path.parent / p).resolve())
    if rel_cand in all_resolved:
        return rel_cand
    by_name = [k for k, ap in all_resolved.items() if ap.name == p.name]
    return by_name[0] if len(by_name) == 1 else ""


def _parse_patch_meta(raw: str, patch_path: Path, all_paths: list[Path]) -> dict | None:
    m = _PATCH_COMMENT_RE.match(raw)
    if not m:
        return None
    try:
        data = json.loads(m.group(1))
    except Exception:
        return None
    if not isinstance(data, dict):
        return None
    raw_parent = str(data.get("parent") or "").strip()
    parent_key = _resolve_patch_parent(raw_parent, patch_path, all_paths)
    try:
        t_idx = max(0, int(data.get("targetIndex") or 0))
    except (TypeError, ValueError):
        t_idx = 0
    return {
        "parent": raw_parent,
        "parentKey": parent_key,
        "targetIndex": t_idx,
        "targetKind": str(data.get("targetKind") or "auto"),
        "targetLabel": str(data.get("targetLabel") or f"模块 {t_idx + 1}"),
        "targetSha": str(data.get("targetSha") or ""),
    }


def _default_state() -> dict:
    return {"schema": 1, "revision": 0, "comments": [], "meta": {}}


def _load_comments(comments_path: Path) -> list[dict]:
    if not comments_path.is_file():
        return []
    try:
        data = json.loads(comments_path.read_text(encoding="utf-8"))
        return data if isinstance(data, list) else []
    except Exception:
        return []


def _save_comments(comments_path: Path, comments: list[dict]) -> None:
    _atomic_write_text(comments_path, json.dumps(comments, ensure_ascii=False, indent=2))


def _load_state(state_path: Path, comments_path: Path | None = None) -> dict:
    if state_path.is_file():
        try:
            data = json.loads(state_path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return {
                    "schema": int(data.get("schema") or 1),
                    "revision": int(data.get("revision") or 0),
                    "comments": data.get("comments") if isinstance(data.get("comments"), list) else [],
                    "meta": data.get("meta") if isinstance(data.get("meta"), dict) else {},
                }
        except Exception:
            pass
    state = _default_state()
    if comments_path is not None:
        legacy = _load_comments(comments_path)
        if legacy:
            state["comments"] = legacy
            state["revision"] = 1
    return state


def _save_state(state_path: Path, state: dict, comments_path: Path | None = None) -> None:
    _atomic_write_text(state_path, json.dumps(state, ensure_ascii=False, indent=2))
    if comments_path is not None:
        _save_comments(comments_path, state.get("comments", []))


def _is_generated_canvas_file(path: Path) -> bool:
    try:
        head = path.read_text(encoding="utf-8", errors="ignore")[:65536]
        return (
            'name="wxsvg-canvas"' in head
            or 'id="wxsvg-feedback-data"' in head
            or "id='canvas-viewport'" in head
            or 'id="canvas-viewport"' in head
        )
    except OSError:
        return True


def _discover_inputs(
    explicit_inputs: list[Path],
    watch_dirs: list[Path] | None = None,
    exclude_paths: set[Path] | None = None,
) -> tuple[list[Path], dict[str, str]]:
    excluded = {p.resolve() for p in (exclude_paths or set())}
    groups: dict[str, str] = {}
    found: dict[str, Path] = {}

    def add_file(p: Path, group: str = "") -> None:
        rp = p.resolve()
        key = str(rp)
        if rp in excluded or key in found:
            return
        found[key] = rp
        if group:
            groups[key] = group

    for item in explicit_inputs:
        rp = item.resolve()
        if rp.is_dir():
            for child in sorted(rp.rglob("*")):
                if not child.is_file() or child.suffix.lower() not in SUPPORTED_EXTS:
                    continue
                if any(part.startswith(".") or part in SKIP_DIRS for part in child.relative_to(rp).parts):
                    continue
                if child.resolve() in excluded or _is_generated_canvas_file(child):
                    continue
                rel_parent = child.relative_to(rp).parent
                grp = "" if str(rel_parent) == "." else rel_parent.as_posix()
                add_file(child, grp)
        elif rp.is_file():
            add_file(rp, "")

    for wdir in watch_dirs or []:
        rp = wdir.resolve()
        if not rp.is_dir():
            continue
        for child in sorted(rp.rglob("*")):
            if not child.is_file() or child.suffix.lower() not in SUPPORTED_EXTS:
                continue
            if any(part.startswith(".") or part in SKIP_DIRS for part in child.relative_to(rp).parts):
                continue
            if child.resolve() in excluded or _is_generated_canvas_file(child):
                continue
            rel_parent = child.relative_to(rp).parent
            grp = "" if str(rel_parent) == "." else rel_parent.as_posix()
            add_file(child, grp)

    ordered = sorted(found.values(), key=lambda p: (groups.get(str(p), ""), p.name.lower(), str(p)))
    return ordered, groups


def _load_trash_manifest(trash_dir: Path) -> list[dict]:
    manifest_path = trash_dir / "manifest.json"
    if not manifest_path.is_file():
        return []
    try:
        data = json.loads(manifest_path.read_text(encoding="utf-8"))
        if not isinstance(data, list):
            return []
        trash_resolved = trash_dir.resolve()
        valid: list[dict] = []
        for entry in data:
            if not isinstance(entry, dict):
                continue
            tname = str(entry.get("trashName") or "")
            if not tname or "/" in tname or "\\" in tname or tname in (".", ".."):
                continue
            tpath = (trash_dir / tname).resolve()
            if tpath.parent == trash_resolved and tpath.is_file():
                valid.append(entry)
        return valid
    except Exception:
        return []


def _save_trash_manifest(trash_dir: Path, items: list[dict]) -> None:
    trash_dir.mkdir(parents=True, exist_ok=True)
    _atomic_write_text(trash_dir / "manifest.json", json.dumps(items, ensure_ascii=False, indent=2))


def _public_trash_items(items: list[dict], trash_dir: Path) -> list[dict]:
    out: list[dict] = []
    for entry in sorted(items, key=lambda x: x.get("trashedAt") or "", reverse=True):
        bname = str(entry.get("bakTrashName") or "")
        has_bak = bool(bname and (trash_dir / bname).is_file())
        out.append(
            {
                "id": entry.get("id", ""),
                "origPath": entry.get("origPath", ""),
                "origName": Path(str(entry.get("origPath") or "")).name,
                "label": entry.get("label", ""),
                "group": entry.get("group", ""),
                "sizeKb": entry.get("sizeKb", 0),
                "decision": entry.get("decision", ""),
                "hasBak": has_bak,
                "trashedAt": entry.get("trashedAt", ""),
            }
        )
    return out


def _is_within_roots(target: Path, roots: list[Path]) -> bool:
    rt = target.resolve()
    for root in roots:
        try:
            rt.relative_to(root.resolve())
            return True
        except ValueError:
            continue
    return False


def _unlink_in_trash(trash_dir: Path, name: str) -> bool:
    if not name or "/" in name or "\\" in name or name in (".", ".."):
        return False
    trash_resolved = trash_dir.resolve()
    cand = trash_dir / name
    if cand.is_symlink():
        return False
    resolved = cand.resolve()
    if resolved.parent != trash_resolved or not resolved.is_file():
        return False
    resolved.unlink()
    return True


def _compute_version(
    input_paths: list[Path],
    comments_path: Path | None,
    state_path: Path | None = None,
    trash_dir: Path | None = None,
) -> str:
    h = hashlib.sha1()
    for p in input_paths:
        try:
            st = p.stat()
            h.update(f"{p.resolve()}:{st.st_mtime_ns}:{st.st_size};".encode("utf-8"))
        except OSError:
            h.update(f"{p}:missing;".encode("utf-8"))
    if comments_path is not None:
        try:
            st = comments_path.stat()
            h.update(f"C:{st.st_mtime_ns}:{st.st_size};".encode("utf-8"))
        except OSError:
            h.update(b"C:missing;")
    if state_path is not None:
        try:
            st = state_path.stat()
            h.update(f"S:{st.st_mtime_ns}:{st.st_size};".encode("utf-8"))
        except OSError:
            h.update(b"S:missing;")
    if trash_dir is not None:
        mp = trash_dir / "manifest.json"
        try:
            st = mp.stat()
            h.update(f"T:{st.st_mtime_ns}:{st.st_size}".encode("utf-8"))
        except OSError:
            h.update(b"T:missing")
    return h.hexdigest()[:12]


def _collect_variants(
    input_paths: list[Path],
    labels: list[str] | None = None,
    groups: dict[str, str] | None = None,
) -> tuple[list[dict], list[str]]:
    variants: list[dict] = []
    snippets: list[str] = []
    for idx, src in enumerate(input_paths):
        resolved = src.resolve()
        raw = resolved.read_text(encoding="utf-8")
        snippet = _normalize_snippet(raw)
        snippets.append(snippet)
        report = validate_file(resolved)
        if labels and idx < len(labels) and labels[idx].strip():
            label = labels[idx].strip()
        elif len(input_paths) == 1:
            label = "主方案"
        else:
            prefix = chr(65 + idx) if idx < 26 else str(idx + 1)
            label = f"方案 {prefix} ({resolved.stem})"
        key = str(resolved)
        patch_meta = _parse_patch_meta(raw, resolved, input_paths)
        variants.append(
            {
                "key": key,
                "label": label,
                "file": key,
                "group": (groups or {}).get(key, ""),
                "sha": _sha1_text(raw),
                "snippet": snippet,
                "patch": patch_meta,
                "report": report,
            }
        )
    return variants, snippets


def _render_html(
    input_paths: list[Path],
    title: str,
    labels: list[str] | None = None,
    full_article: bool = False,
    duration: float | None = None,
    server_enabled: bool = False,
    server_version: str = "",
    groups: dict[str, str] | None = None,
    initial_state: dict | None = None,
) -> tuple[str, dict]:
    variants, snippets = _collect_variants(input_paths, labels=labels, groups=groups)
    max_dur = round(duration, 1) if duration is not None else _detect_duration(snippets)
    state_obj = initial_state or _default_state()
    variants_json = json.dumps(variants, ensure_ascii=False).replace("</", "<\\/")
    feedback_json = json.dumps(
        {
            "schema": 1,
            "title": title,
            "revision": int(state_obj.get("revision") or 0),
            "comments": state_obj.get("comments") or [],
            "meta": state_obj.get("meta") or {},
        },
        ensure_ascii=False,
    ).replace("</", "<\\/")
    server_cfg = {
        "enabled": server_enabled,
        "version": server_version,
        "revision": int(state_obj.get("revision") or 0),
    }
    page = (
        HTML_TEMPLATE.replace("__TITLE__", html.escape(title))
        .replace("__TITLE_JSON__", json.dumps(title, ensure_ascii=False).replace("</", "<\\/"))
        .replace("__MAX_DUR__", str(max_dur))
        .replace("__VARIANTS_JSON__", variants_json)
        .replace("__FEEDBACK_JSON__", feedback_json)
        .replace("__FULL_ARTICLE_JSON__", "true" if full_article else "false")
        .replace("__WORKSPACE_KEY_JSON__", json.dumps(_workspace_key(input_paths, title)))
        .replace("__SERVER_CFG_JSON__", json.dumps(server_cfg))
    )
    summary = {
        "ok": all(v["report"]["ok"] for v in variants),
        "variant_count": len(variants),
        "full_article": full_article,
        "max_duration": max_dur,
        "variants": [
            {
                "label": v["label"],
                "file": v["file"],
                "group": v["group"],
                "size_kb": v["report"]["size_kb"],
                "error_count": v["report"]["error_count"],
                "warning_count": v["report"]["warning_count"],
                "local_data_images": len(DATA_IMG_RE.findall(v["snippet"])),
            }
            for v in variants
        ],
    }
    return page, summary


def build_preview(
    input_paths: list[Path],
    output_path: Path,
    title: str,
    labels: list[str] | None = None,
    full_article: bool = False,
    duration: float | None = None,
    groups: dict[str, str] | None = None,
    initial_state: dict | None = None,
) -> dict:
    page, summary = _render_html(
        input_paths,
        title=title,
        labels=labels,
        full_article=full_article,
        duration=duration,
        server_enabled=False,
        groups=groups,
        initial_state=initial_state,
    )
    _atomic_write_text(output_path, page)
    summary["output"] = str(output_path.resolve())
    return summary


def _pick_free_port(preferred: int) -> int:
    for port in range(preferred, preferred + 30):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            try:
                s.bind(("127.0.0.1", port))
                return port
            except OSError:
                continue
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _detect_lan_ips() -> list[str]:
    """Detect local IPv4 addresses suitable for same-LAN phone scanning."""
    seen: list[str] = []

    def _add(ip: str) -> None:
        ip = ip.strip()
        if not re.match(r"^\d{1,3}(?:\.\d{1,3}){3}$", ip):
            return
        if ip.startswith("127.") or ip.startswith("169.254.") or ip.startswith("0.") or ip == "255.255.255.255":
            return
        if ip not in seen:
            seen.append(ip)

    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.settimeout(0.2)
            s.connect(("8.8.8.8", 80))
            _add(s.getsockname()[0])
    except OSError:
        pass

    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            if info and info[4]:
                _add(str(info[4][0]))
    except OSError:
        pass

    if sys.platform == "darwin" or sys.platform.startswith("linux"):
        try:
            proc = subprocess.run(
                ["ifconfig"] if sys.platform == "darwin" else ["ip", "-4", "addr", "show"],
                capture_output=True,
                text=True,
                timeout=1.0,
                check=False,
            )
            if proc.returncode == 0 and proc.stdout:
                for m in re.finditer(r"\binet\s+(\d{1,3}(?:\.\d{1,3}){3})\b", proc.stdout):
                    _add(m.group(1))
        except Exception:
            pass

    def _rank(ip: str) -> int:
        if ip.startswith("192.168."):
            return 0
        if ip.startswith("10."):
            return 1
        parts = ip.split(".")
        if parts[0] == "172" and parts[1].isdigit() and 16 <= int(parts[1]) <= 31:
            return 2
        return 3

    seen.sort(key=_rank)
    return seen


# ---------- Pure-Python QR Code SVG (ISO/IEC 18004, Byte Mode, ECC L, V1-V6) ----------
_QR_SPECS = {
    # version: (size, total_data, ec_per_block, block_data_sizes, align_centers, rem_bits)
    1: (21, 19, 7, (19,), (), 0),
    2: (25, 34, 10, (34,), (6, 18), 7),
    3: (29, 55, 15, (55,), (6, 22), 7),
    4: (33, 80, 20, (80,), (6, 26), 7),
    5: (37, 108, 26, (108,), (6, 30), 7),
    6: (41, 136, 18, (68, 68), (6, 34), 7),
}


def _gf_mul(a: int, b: int) -> int:
    res = 0
    while b:
        if b & 1:
            res ^= a
        a <<= 1
        if a & 0x100:
            a ^= 0x11D
        b >>= 1
    return res


def _rs_ec_codewords(data: list[int], ec_len: int) -> list[int]:
    gen = [1]
    exp_val = 1
    for _ in range(ec_len):
        nxt = [0] * (len(gen) + 1)
        for j, coef in enumerate(gen):
            nxt[j] ^= coef
            nxt[j + 1] ^= _gf_mul(coef, exp_val)
        gen = nxt
        exp_val = _gf_mul(exp_val, 2)
    rem = [0] * ec_len
    for byte in data:
        factor = byte ^ rem[0]
        rem = rem[1:] + [0]
        for j in range(ec_len):
            rem[j] ^= _gf_mul(gen[j + 1], factor)
    return rem


def _qr_format_bits(mask: int) -> int:
    # ECC L indicator = 01
    data = (0b01 << 3) | (mask & 0x7)
    d = data << 10
    for i in range(4, -1, -1):
        if d & (1 << (i + 10)):
            d ^= 0x537 << i
    return ((data << 10) | d) ^ 0x5412


def _qr_mask_cond(mask: int, r: int, c: int) -> bool:
    if mask == 0:
        return (r + c) % 2 == 0
    if mask == 1:
        return r % 2 == 0
    if mask == 2:
        return c % 3 == 0
    if mask == 3:
        return (r + c) % 3 == 0
    if mask == 4:
        return (r // 2 + c // 3) % 2 == 0
    if mask == 5:
        return ((r * c) % 2 + (r * c) % 3) == 0
    if mask == 6:
        return ((r * c) % 2 + (r * c) % 3) % 2 == 0
    return ((r + c) % 2 + (r * c) % 3) % 2 == 0


def _qr_penalty(mat: list[list[int]]) -> int:
    n = len(mat)
    score = 0
    for i in range(n):
        run_r = 1
        run_c = 1
        for j in range(1, n):
            if mat[i][j] == mat[i][j - 1]:
                run_r += 1
            else:
                if run_r >= 5:
                    score += run_r - 2
                run_r = 1
            if mat[j][i] == mat[j - 1][i]:
                run_c += 1
            else:
                if run_c >= 5:
                    score += run_c - 2
                run_c = 1
        if run_r >= 5:
            score += run_r - 2
        if run_c >= 5:
            score += run_c - 2
    for r in range(n - 1):
        for c in range(n - 1):
            v = mat[r][c]
            if v == mat[r][c + 1] == mat[r + 1][c] == mat[r + 1][c + 1]:
                score += 3
    pat1 = (1, 0, 1, 1, 1, 0, 1, 0, 0, 0, 0)
    pat2 = (0, 0, 0, 0, 1, 0, 1, 1, 1, 0, 1)
    for r in range(n):
        row = mat[r]
        for c in range(n - 10):
            seg = tuple(row[c : c + 11])
            if seg == pat1 or seg == pat2:
                score += 40
    for c in range(n):
        col = [mat[r][c] for r in range(n)]
        for r in range(n - 10):
            seg = tuple(col[r : r + 11])
            if seg == pat1 or seg == pat2:
                score += 40
    dark = sum(sum(row) for row in mat)
    pct = (dark * 100) / (n * n)
    score += int(abs(pct - 50) // 5) * 10
    return score


def _qr_matrix(text: str) -> list[list[int]] | None:
    raw = text.encode("utf-8")
    ver = 0
    for v in range(1, 7):
        _, total_data, _, _, _, _ = _QR_SPECS[v]
        if len(raw) + 2 <= total_data:
            ver = v
            break
    if not ver:
        return None
    size, total_data, ec_len, block_sizes, align_centers, rem_bits = _QR_SPECS[ver]
    bits: list[int] = []

    def _push(val: int, width: int) -> None:
        for i in range(width - 1, -1, -1):
            bits.append((val >> i) & 1)

    _push(0b0100, 4)  # byte mode
    _push(len(raw), 8)
    for b in raw:
        _push(b, 8)
    max_bits = total_data * 8
    _push(0, min(4, max_bits - len(bits)))
    while len(bits) % 8 != 0:
        bits.append(0)
    data_cw: list[int] = []
    for i in range(0, len(bits), 8):
        byte = 0
        for bit in bits[i : i + 8]:
            byte = (byte << 1) | bit
        data_cw.append(byte)
    pad_toggle = 0
    while len(data_cw) < total_data:
        data_cw.append(0xEC if pad_toggle % 2 == 0 else 0x11)
        pad_toggle += 1

    blocks: list[list[int]] = []
    ec_blocks: list[list[int]] = []
    off = 0
    for bs in block_sizes:
        blk = data_cw[off : off + bs]
        off += bs
        blocks.append(blk)
        ec_blocks.append(_rs_ec_codewords(blk, ec_len))
    stream_cw: list[int] = []
    for i in range(max(block_sizes)):
        for blk in blocks:
            if i < len(blk):
                stream_cw.append(blk[i])
    for i in range(ec_len):
        for eb in ec_blocks:
            stream_cw.append(eb[i])

    stream_bits: list[int] = []
    for b in stream_cw:
        for i in range(7, -1, -1):
            stream_bits.append((b >> i) & 1)
    stream_bits.extend([0] * rem_bits)

    base: list[list[int]] = [[-1] * size for _ in range(size)]
    reserved: list[list[bool]] = [[False] * size for _ in range(size)]

    def _set_func(r: int, c: int, val: int) -> None:
        if 0 <= r < size and 0 <= c < size:
            base[r][c] = val
            reserved[r][c] = True

    def _place_finder(r0: int, c0: int) -> None:
        for dr in range(-1, 8):
            for dc in range(-1, 8):
                r, c = r0 + dr, c0 + dc
                if not (0 <= r < size and 0 <= c < size):
                    continue
                if 0 <= dr <= 6 and 0 <= dc <= 6:
                    on_border = dr in (0, 6) or dc in (0, 6)
                    in_center = 2 <= dr <= 4 and 2 <= dc <= 4
                    _set_func(r, c, 1 if (on_border or in_center) else 0)
                else:
                    _set_func(r, c, 0)

    _place_finder(0, 0)
    _place_finder(0, size - 7)
    _place_finder(size - 7, 0)

    for i in range(8, size - 8):
        val = 1 if i % 2 == 0 else 0
        if not reserved[6][i]:
            _set_func(6, i, val)
        if not reserved[i][6]:
            _set_func(i, 6, val)

    for ar in align_centers:
        for ac in align_centers:
            if (ar == 6 and ac == 6) or (ar == 6 and ac == align_centers[-1]) or (ar == align_centers[-1] and ac == 6):
                continue
            for dr in range(-2, 3):
                for dc in range(-2, 3):
                    is_dark = max(abs(dr), abs(dc)) != 1
                    _set_func(ar + dr, ac + dc, 1 if is_dark else 0)

    # Dark module
    _set_func(4 * ver + 9, 8, 1)

    # Reserve format info modules
    for i in range(9):
        if i != 6:
            reserved[8][i] = True
            reserved[i][8] = True
    for i in range(8):
        reserved[8][size - 1 - i] = True
    for i in range(7):
        reserved[size - 1 - i][8] = True

    # Place data bits
    bit_idx = 0
    upward = True
    col = size - 1
    while col > 0:
        if col == 6:
            col -= 1
        rows = range(size - 1, -1, -1) if upward else range(size)
        for r in rows:
            for dc in (0, -1):
                c = col + dc
                if not reserved[r][c]:
                    base[r][c] = stream_bits[bit_idx] if bit_idx < len(stream_bits) else 0
                    bit_idx += 1
        upward = not upward
        col -= 2

    best_mat: list[list[int]] | None = None
    best_score = 10**9
    for mask in range(8):
        mat = [row[:] for row in base]
        for r in range(size):
            for c in range(size):
                if not reserved[r][c] and _qr_mask_cond(mask, r, c):
                    mat[r][c] ^= 1
        fmt = _qr_format_bits(mask)
        # Copy 1 around top-left finder (bit 14 -> (8,0)..(8,5),(8,7),(8,8),(7,8),(5,8)..(0,8))
        tl_coords = [
            (8, 0), (8, 1), (8, 2), (8, 3), (8, 4), (8, 5), (8, 7), (8, 8),
            (7, 8), (5, 8), (4, 8), (3, 8), (2, 8), (1, 8), (0, 8),
        ]
        # Copy 2 split bottom-left & top-right (bit 14 -> (size-1,8)..(size-7,8),(8,size-8)..(8,size-1))
        other_coords = [
            (size - 1, 8), (size - 2, 8), (size - 3, 8), (size - 4, 8),
            (size - 5, 8), (size - 6, 8), (size - 7, 8),
            (8, size - 8), (8, size - 7), (8, size - 6), (8, size - 5),
            (8, size - 4), (8, size - 3), (8, size - 2), (8, size - 1),
        ]
        for i in range(15):
            bit = (fmt >> (14 - i)) & 1
            r1, c1 = tl_coords[i]
            mat[r1][c1] = bit
            r2, c2 = other_coords[i]
            mat[r2][c2] = bit
        sc = _qr_penalty(mat)
        if sc < best_score:
            best_score = sc
            best_mat = mat
    return best_mat


def _qr_svg(text: str, module_px: int = 6, border: int = 4) -> str:
    mat = _qr_matrix(text)
    if not mat:
        return ""
    n = len(mat)
    dim = (n + border * 2) * module_px
    parts: list[str] = []
    for r, row in enumerate(mat):
        c = 0
        while c < n:
            if row[c]:
                start = c
                while c < n and row[c]:
                    c += 1
                x = (start + border) * module_px
                y = (r + border) * module_px
                w = (c - start) * module_px
                parts.append(f"M{x} {y}h{w}v{module_px}h-{w}z")
            else:
                c += 1
    d = "".join(parts)
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {dim} {dim}" '
        f'width="{dim}" height="{dim}" shape-rendering="crispEdges" role="img" aria-label="真机扫码二维码">'
        f'<rect width="{dim}" height="{dim}" fill="#FFFFFF"/>'
        f'<path d="{d}" fill="#111111"/></svg>'
    )


def _render_mobile_html(
    title: str,
    variant: dict,
    all_variants: list[dict],
    idx: int,
    token: str,
    pad_px: int,
    version: str,
    show_bar: bool = False,
) -> str:
    safe_title = html.escape(title)
    safe_label = html.escape(str(variant.get("label") or f"方案 {idx + 1}"))
    safe_ver = html.escape(version)
    pad = 0 if int(pad_px) == 0 else 16
    nav_opts = "".join(
        f'<option value="{i}"{" selected" if i == idx else ""}>{html.escape(str(v.get("label") or f"方案 {i + 1}"))}</option>'
        for i, v in enumerate(all_variants)
    )
    snippet = str(variant.get("snippet") or "")
    return f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8" />
<meta name="viewport" content="width=device-width, initial-scale=1.0, viewport-fit=cover" />
<base href="/m/{token}/" />
<title>{safe_label} · {safe_title}</title>
<style>
  :root {{
    --bg: #FFFFFF;
    --fg: #222222;
    --muted: #7F7F7F;
    --border: rgba(0, 0, 0, 0.08);
    --pad-x: {pad}px;
    --safe-top: env(safe-area-inset-top, 0px);
    --safe-bot: env(safe-area-inset-bottom, 0px);
  }}
  @media (prefers-color-scheme: dark) {{
    :root:not([data-theme="light"]) {{
      --bg: #191919;
      --fg: #E5E5E5;
      --muted: #8E8E93;
      --border: rgba(255, 255, 255, 0.12);
    }}
  }}
  :root[data-theme="dark"] {{
    --bg: #191919;
    --fg: #E5E5E5;
    --muted: #8E8E93;
    --border: rgba(255, 255, 255, 0.12);
  }}
  * {{ box-sizing: border-box; }}
  html, body {{
    margin: 0;
    padding: 0;
    background: var(--bg);
    color: var(--fg);
    font-family: -apple-system, BlinkMacSystemFont, 'PingFang SC', 'Noto Sans CJK SC', sans-serif;
    -webkit-text-size-adjust: 100%;
  }}
  .safe-probe {{
    position: fixed;
    top: 0; left: 0;
    width: 0; height: 0;
    padding-top: env(safe-area-inset-top, 0px);
    padding-bottom: env(safe-area-inset-bottom, 0px);
    visibility: hidden;
    pointer-events: none;
  }}
  .m-head {{
    padding: calc(16px + env(safe-area-inset-top, 0px)) 16px 10px;
    border-bottom: 1px solid var(--border);
  }}
  .m-title {{
    margin: 0 0 6px;
    font-size: 20px;
    line-height: 1.38;
    font-weight: 700;
  }}
  .m-sub {{
    font-size: 12px;
    color: var(--muted);
  }}
  .m-article {{
    padding: 14px var(--pad-x) calc(84px + env(safe-area-inset-bottom, 0px));
    overflow-x: hidden;
  }}
  .m-article section::-webkit-scrollbar {{ display: none; }}
  .m-banner {{
    display: none;
    position: fixed;
    top: calc(8px + env(safe-area-inset-top, 0px));
    left: 12px;
    right: 12px;
    z-index: 60;
    padding: 8px 12px;
    border-radius: 10px;
    background: #D4532A;
    color: #FFF;
    font-size: 12px;
    align-items: center;
    justify-content: space-between;
    gap: 8px;
    box-shadow: 0 8px 24px rgba(0,0,0,0.28);
  }}
  .m-banner.show {{ display: flex; }}
  .m-banner button {{
    border: none;
    background: rgba(255,255,255,0.22);
    color: #FFF;
    border-radius: 6px;
    padding: 4px 10px;
    font-size: 12px;
    font-weight: 600;
  }}
  .m-pill {{
    position: fixed;
    right: 10px;
    bottom: calc(10px + env(safe-area-inset-bottom, 0px));
    z-index: 50;
    background: rgba(20, 20, 19, 0.92);
    color: #F5F1E8;
    border: 1px solid rgba(255, 255, 255, 0.16);
    border-radius: 12px;
    padding: 8px 10px;
    font-size: 11px;
    line-height: 1.45;
    max-width: calc(100vw - 20px);
    box-shadow: 0 10px 28px rgba(0,0,0,0.32);
    font-variant-numeric: tabular-nums;
  }}
  .m-pill.collapsed .m-pill-body {{ display: none; }}
  .m-pill-head {{
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 8px;
    font-weight: 600;
  }}
  .m-pill-tools {{
    display: flex;
    flex-wrap: wrap;
    gap: 5px;
    margin-top: 6px;
  }}
  .m-pill button, .m-pill select {{
    border: 1px solid rgba(255,255,255,0.2);
    background: rgba(255,255,255,0.1);
    color: #F5F1E8;
    border-radius: 6px;
    padding: 3px 7px;
    font-size: 11px;
    font-family: inherit;
  }}
  .m-wx-bottom {{
    display: none;
    position: fixed;
    left: 0;
    right: 0;
    bottom: 0;
    z-index: 40;
    flex-direction: column;
    background: var(--bg);
    color: var(--fg);
    border-top: 1px solid var(--border);
    padding-bottom: env(safe-area-inset-bottom, 0px);
    user-select: none;
  }}
  body.show-wx-bar .m-wx-bottom {{ display: flex; }}
  body.show-wx-bar .m-pill {{
    bottom: calc(60px + env(safe-area-inset-bottom, 0px));
  }}
  body.show-wx-bar .m-article {{
    padding-bottom: calc(134px + env(safe-area-inset-bottom, 0px));
  }}
  .m-wx-bar {{
    height: 50px;
    display: flex;
    align-items: center;
    justify-content: space-between;
    padding: 0 14px;
    gap: 10px;
  }}
  .m-wx-comment {{
    flex: 1;
    min-width: 0;
    height: 32px;
    border-radius: 999px;
    background: rgba(127,127,127,0.12);
    color: var(--muted);
    font-size: 12.5px;
    display: flex;
    align-items: center;
    padding: 0 12px;
  }}
  .m-wx-icons {{
    display: flex;
    align-items: center;
    gap: 14px;
    color: var(--fg);
    opacity: 0.78;
    flex-shrink: 0;
  }}
  .m-wx-icon {{
    display: inline-flex;
    align-items: center;
    gap: 3px;
    font-size: 11px;
  }}
</style>
</head>
<body class="{"show-wx-bar" if show_bar else ""}">
  <div class="safe-probe" id="safe-probe"></div>
  <div class="m-banner" id="m-banner">
    <span>电脑端已更新内容</span>
    <button type="button" onclick="location.reload()">刷新</button>
  </div>
  <header class="m-head">
    <h1 class="m-title">{safe_title}</h1>
    <div class="m-sub">{safe_label} · 局域网真机实测（仅测尺寸与动效，发布前仍需草稿箱手机预览）</div>
  </header>
  <main class="m-article" id="m-article">
    {snippet}
  </main>
  <div class="m-wx-bottom" id="m-wx-bottom" aria-hidden="true">
    <div class="m-wx-bar">
      <div class="m-wx-comment">写留言…</div>
      <div class="m-wx-icons">
        <span class="m-wx-icon" title="赞"><svg viewBox="0 0 16 16" width="16" height="16" fill="none" stroke="currentColor" stroke-width="1.4"><path d="M5 7l2-4.5c.8 0 1.5.7 1.5 1.5V6h3.8c.8 0 1.4.7 1.2 1.5l-.8 4.2c-.1.7-.7 1.3-1.5 1.3H5V7z"/><path d="M2.5 7H5v6H2.5z"/></svg></span>
        <span class="m-wx-icon" title="在看/喜欢"><svg viewBox="0 0 16 16" width="16" height="16" fill="none" stroke="currentColor" stroke-width="1.4"><path d="M8 13.5S2.5 9.8 2.5 6.2A3 3 0 0 1 8 4.6a3 3 0 0 1 5.5 1.6c0 3.6-5.5 7.3-5.5 7.3z"/></svg></span>
        <span class="m-wx-icon" title="转发"><svg viewBox="0 0 16 16" width="16" height="16" fill="none" stroke="currentColor" stroke-width="1.4"><path d="M9.5 3.5L13.5 7.5 9.5 11.5"/><path d="M13 7.5H6.5a4 4 0 0 0-4 4v1.5"/></svg></span>
      </div>
    </div>
  </div>
  <aside class="m-pill" id="m-pill">
    <div class="m-pill-head">
      <span id="m-readout">读取视口中…</span>
      <button type="button" onclick="togglePill()" id="m-pill-toggle">收起</button>
    </div>
    <div class="m-pill-body">
      <div id="m-detail" style="color:#CFC8BC;margin-top:2px;"></div>
      <div class="m-pill-tools">
        <select aria-label="切换方案" onchange="location.href='/m/{token}/' + this.value + '?pad=' + curPad + (curBar ? '&bar=1' : '')">{nav_opts}</select>
        <button type="button" onclick="togglePad()" id="m-pad-btn">留白 {pad}px</button>
        <button type="button" onclick="toggleWxBar()" id="m-bar-btn">底栏: {"开" if show_bar else "关"}</button>
        <button type="button" onclick="toggleTheme()">深/浅</button>
        <button type="button" onclick="location.reload()">重播</button>
      </div>
    </div>
  </aside>
<script>
  const TOKEN = {json.dumps(token)};
  const CUR_IDX = {idx};
  const INIT_VER = {json.dumps(safe_ver)};
  let curPad = {pad};
  let curBar = {1 if show_bar else 0};
  const WX_BAR_H = 50;
  try {{
    const savedBar = localStorage.getItem('wxsvg_mobile_bar');
    if (!location.search.includes('bar=') && savedBar !== null) {{
      curBar = savedBar === '1' ? 1 : 0;
      document.body.classList.toggle('show-wx-bar', !!curBar);
      document.getElementById('m-bar-btn').textContent = '底栏: ' + (curBar ? '开' : '关');
    }}
  }} catch (e) {{}}
  function measure() {{
    const probe = document.getElementById('safe-probe');
    const cs = probe ? getComputedStyle(probe) : null;
    const top = Math.round(parseFloat(cs ? cs.paddingTop : 0) || 0);
    const bot = Math.round(parseFloat(cs ? cs.paddingBottom : 0) || 0);
    const vw = Math.round(window.innerWidth || 0);
    const vh = Math.round(window.innerHeight || 0);
    const dpr = Number((window.devicePixelRatio || 1).toFixed(2));
    const isWx = /MicroMessenger/i.test(navigator.userAgent || '') ? 1 : 0;
    const bodyW = Math.round(document.getElementById('m-article').clientWidth - curPad * 2);
    const usableH = Math.max(0, vh - top - bot - (curBar ? WX_BAR_H : 0));
    document.getElementById('m-readout').textContent = vw + '×' + vh + 'px · ' + (isWx ? '微信' : '浏览器');
    document.getElementById('m-detail').textContent =
      '正文宽 ' + bodyW + 'px' + (curBar ? (' · 文章可视约 ' + usableH + 'px(含底栏50估算)') : '') +
      ' · 安全区 上' + top + '/下' + bot + ' · DPR ' + dpr;
    return {{ vw, vh, top, bot, dpr, wx: isWx }};
  }}
  function togglePill() {{
    const p = document.getElementById('m-pill');
    const collapsed = p.classList.toggle('collapsed');
    document.getElementById('m-pill-toggle').textContent = collapsed ? '展开' : '收起';
  }}
  function togglePad() {{
    curPad = curPad === 0 ? 16 : 0;
    document.documentElement.style.setProperty('--pad-x', curPad + 'px');
    document.getElementById('m-pad-btn').textContent = '留白 ' + curPad + 'px';
    measure();
  }}
  function toggleWxBar() {{
    curBar = curBar ? 0 : 1;
    document.body.classList.toggle('show-wx-bar', !!curBar);
    document.getElementById('m-bar-btn').textContent = '底栏: ' + (curBar ? '开' : '关');
    try {{ localStorage.setItem('wxsvg_mobile_bar', String(curBar)); }} catch (e) {{}}
    measure();
  }}
  function toggleTheme() {{
    const r = document.documentElement;
    const isDark = r.getAttribute('data-theme') === 'dark' || (!r.getAttribute('data-theme') && matchMedia('(prefers-color-scheme: dark)').matches);
    r.setAttribute('data-theme', isDark ? 'light' : 'dark');
  }}
  async function ping() {{
    const m = measure();
    try {{
      const qs = new URLSearchParams({{ vw: m.vw, vh: m.vh, top: m.top, bot: m.bot, dpr: m.dpr, wx: m.wx, idx: CUR_IDX }});
      const r = await fetch('/m/' + TOKEN + '/ver?' + qs.toString(), {{ cache: 'no-store' }});
      const d = await r.json();
      if (d && d.version && d.version !== INIT_VER) {{
        document.getElementById('m-banner').classList.add('show');
      }}
    }} catch (e) {{}}
  }}
  window.addEventListener('resize', measure);
  ping();
  setInterval(ping, 2000);
</script>
</body>
</html>"""


class _MobilePreviewManager:
    IDLE_SECONDS = 1800  # 30 minutes

    def __init__(
        self,
        title: str,
        get_snapshot,
        static_roots: list[Path],
        static_exts: set[str],
    ) -> None:
        self._title = title
        self._get_snapshot = get_snapshot
        self._static_roots = static_roots
        self._static_exts = static_exts
        self._lock = threading.Lock()
        self._server: ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None
        self._port = 0
        self._token = ""
        self._selected_ip = ""
        self._last_seen = 0.0
        self._last_device: dict | None = None

    def _expire_if_idle_locked(self) -> None:
        if self._server and self._last_seen and (time.monotonic() - self._last_seen > self.IDLE_SECONDS):
            self._stop_locked()

    def _stop_locked(self) -> None:
        srv = self._server
        self._server = None
        self._thread = None
        self._port = 0
        self._token = ""
        self._last_device = None
        if srv is not None:
            threading.Thread(target=self._shutdown_srv, args=(srv,), daemon=True).start()

    @staticmethod
    def _shutdown_srv(srv: ThreadingHTTPServer) -> None:
        try:
            srv.shutdown()
        except Exception:
            pass
        try:
            srv.server_close()
        except Exception:
            pass

    def _build_handler(self, token: str):
        mgr = self
        prefix = f"/m/{token}/"

        class MobileHandler(BaseHTTPRequestHandler):
            def log_message(self, fmt: str, *args) -> None:
                return

            def do_POST(self) -> None:
                self.send_response(405)
                self.end_headers()

            def do_PUT(self) -> None:
                self.send_response(405)
                self.end_headers()

            def do_DELETE(self) -> None:
                self.send_response(405)
                self.end_headers()

            def do_GET(self) -> None:
                with mgr._lock:
                    if not mgr._server or mgr._token != token:
                        self.send_response(404)
                        self.end_headers()
                        return
                    mgr._last_seen = time.monotonic()
                parsed = urllib.parse.urlparse(self.path)
                if not parsed.path.startswith(prefix):
                    self.send_response(404)
                    self.end_headers()
                    return
                tail = urllib.parse.unquote(parsed.path[len(prefix):])
                if tail == "ver":
                    qs = urllib.parse.parse_qs(parsed.query)
                    def _clamped_int(key: str, lo: int, hi: int) -> int:
                        try:
                            return max(lo, min(hi, int(float((qs.get(key) or ["0"])[0]))))
                        except (TypeError, ValueError):
                            return 0
                    vw = _clamped_int("vw", 0, 4000)
                    vh = _clamped_int("vh", 0, 4000)
                    top = _clamped_int("top", 0, 300)
                    bot = _clamped_int("bot", 0, 300)
                    idx = _clamped_int("idx", 0, 999)
                    try:
                        dpr = max(0.5, min(6.0, round(float((qs.get("dpr") or ["1"])[0]), 2)))
                    except (TypeError, ValueError):
                        dpr = 1.0
                    is_wx = (qs.get("wx") or ["0"])[0] == "1"
                    if vw > 0 and vh > 0:
                        with mgr._lock:
                            mgr._last_device = {
                                "vw": vw,
                                "vh": vh,
                                "top": top,
                                "bot": bot,
                                "dpr": dpr,
                                "isWeChat": is_wx,
                                "idx": idx,
                                "updatedAt": datetime.now(timezone.utc).isoformat(),
                            }
                    _, ver = mgr._get_snapshot()
                    body = json.dumps({"ok": True, "version": ver}).encode("utf-8")
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json; charset=utf-8")
                    self.send_header("Cache-Control", "no-store")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                    return

                if tail == "" or tail.isdigit():
                    variants, ver = mgr._get_snapshot()
                    if not variants:
                        self.send_response(404)
                        self.end_headers()
                        return
                    idx = int(tail) if tail.isdigit() else 0
                    if idx < 0 or idx >= len(variants):
                        idx = 0
                    qs = urllib.parse.parse_qs(parsed.query)
                    pad = 0 if (qs.get("pad") or ["16"])[0] == "0" else 16
                    show_bar = (qs.get("bar") or ["0"])[0] == "1"
                    page = _render_mobile_html(mgr._title, variants[idx], variants, idx, token, pad, ver, show_bar=show_bar)
                    body = page.encode("utf-8")
                    self.send_response(200)
                    self.send_header("Content-Type", "text/html; charset=utf-8")
                    self.send_header("Cache-Control", "no-store")
                    self.send_header("X-Content-Type-Options", "nosniff")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                    return

                if "\\" not in tail and "\x00" not in tail:
                    rel_parts = [p for p in tail.split("/") if p not in ("", ".")]
                    if rel_parts and ".." not in rel_parts:
                        suffix = Path(rel_parts[-1]).suffix.lower()
                        if suffix in mgr._static_exts:
                            for root in mgr._static_roots:
                                try:
                                    root_res = root.resolve()
                                    first = root / rel_parts[0]
                                    if first.is_symlink() and len(rel_parts) > 1:
                                        allowed_root = first.resolve()
                                        if not allowed_root.is_dir():
                                            continue
                                    else:
                                        allowed_root = root_res
                                    cand = root.joinpath(*rel_parts).resolve()
                                    cand.relative_to(allowed_root)
                                except (OSError, ValueError):
                                    continue
                                if cand.is_file():
                                    try:
                                        data = cand.read_bytes()
                                    except OSError:
                                        continue
                                    mime = mimetypes.guess_type(cand.name)[0] or "application/octet-stream"
                                    self.send_response(200)
                                    self.send_header("Content-Type", mime)
                                    self.send_header("Cache-Control", "max-age=60")
                                    self.send_header("X-Content-Type-Options", "nosniff")
                                    self.send_header("Content-Length", str(len(data)))
                                    self.end_headers()
                                    self.wfile.write(data)
                                    return

                self.send_response(404)
                self.end_headers()

        return MobileHandler

    def start(self, ip: str | None = None, idx: int = 0, pad: int = 16) -> dict:
        ips = _detect_lan_ips()
        with self._lock:
            self._expire_if_idle_locked()
            if ip and (ip in ips or ip == "127.0.0.1"):
                self._selected_ip = ip
            elif not self._selected_ip or (ips and self._selected_ip not in ips):
                self._selected_ip = ips[0] if ips else "127.0.0.1"
            if self._server is None:
                token = secrets.token_hex(8)
                handler = self._build_handler(token)
                srv = ThreadingHTTPServer(("0.0.0.0", 0), handler)
                port = int(srv.server_address[1])
                thr = threading.Thread(target=srv.serve_forever, daemon=True)
                thr.start()
                self._server = srv
                self._thread = thr
                self._port = port
                self._token = token
                self._last_device = None
            self._last_seen = time.monotonic()
            return self._status_locked(ips, idx, pad)

    def stop(self) -> dict:
        with self._lock:
            self._stop_locked()
        return {"ok": True, "running": False, "ips": _detect_lan_ips(), "url": "", "qrSvg": "", "lastDevice": None}

    def status(self, idx: int = 0, pad: int = 16) -> dict:
        ips = _detect_lan_ips()
        with self._lock:
            self._expire_if_idle_locked()
            return self._status_locked(ips, idx, pad)

    def _status_locked(self, ips: list[str], idx: int, pad: int) -> dict:
        if not self._server or not self._token:
            return {"ok": True, "running": False, "ips": ips, "selectedIp": self._selected_ip, "url": "", "qrSvg": "", "lastDevice": None}
        host = self._selected_ip or (ips[0] if ips else "127.0.0.1")
        safe_idx = max(0, int(idx))
        pad_q = "?pad=0" if int(pad) == 0 else ""
        url = f"http://{host}:{self._port}/m/{self._token}/{safe_idx}{pad_q}"
        return {
            "ok": True,
            "running": True,
            "port": self._port,
            "ips": ips,
            "selectedIp": host,
            "url": url,
            "qrSvg": _qr_svg(url, module_px=6, border=4),
            "lastDevice": dict(self._last_device) if self._last_device else None,
        }


def serve_canvas(
    raw_inputs: list[Path],
    output_path: Path | None,
    title: str,
    labels: list[str] | None,
    full_article: bool,
    duration: float | None,
    comments_path: Path,
    state_path: Path,
    assets_dir: Path,
    watch_dirs: list[Path],
    port: int,
    open_browser: bool,
    trash_dir: Path | None = None,
) -> int:
    excluded = {output_path.resolve()} if output_path is not None else set()
    trash_root = trash_dir if trash_dir is not None else (state_path.parent / DEFAULT_TRASH_DIR)
    allowed_restore_roots: list[Path] = []
    for cand_r in list(watch_dirs) + [(p if p.is_dir() else p.parent) for p in raw_inputs] + [state_path.parent]:
        rr = cand_r.resolve()
        if rr not in allowed_restore_roots:
            allowed_restore_roots.append(rr)
    lock = threading.Lock()
    bound_port = _pick_free_port(port)
    url = f"http://127.0.0.1:{bound_port}/"

    def scan_now() -> tuple[list[Path], dict[str, str]]:
        return _discover_inputs(raw_inputs, watch_dirs=watch_dirs, exclude_paths=excluded)

    def rebuild_snapshot_locked(paths_now: list[Path], groups_now: dict[str, str], st: dict) -> None:
        if output_path is not None:
            build_preview(
                paths_now,
                output_path,
                title,
                labels,
                full_article,
                duration,
                groups=groups_now,
                initial_state=st,
            )

    resolved_inputs, groups_map = scan_now()
    init_state = _load_state(state_path, comments_path)
    if not state_path.is_file():
        _save_state(state_path, init_state, comments_path)

    if output_path is not None:
        build_preview(
            resolved_inputs,
            output_path,
            title,
            labels,
            full_article,
            duration,
            groups=groups_map,
            initial_state=init_state,
        )

    state_cache: dict = {"version": "", "variants": [], "max_dur": 12.0}
    notify_cfg = _detect_antigravity_notify()

    def get_cached_state(paths_now: list[Path], groups_now: dict[str, str], ver: str) -> tuple[list[dict], float]:
        if state_cache["version"] != ver:
            variants, snippets = _collect_variants(paths_now, labels=labels, groups=groups_now)
            max_dur = round(duration, 1) if duration is not None else _detect_duration(snippets)
            state_cache["version"] = ver
            state_cache["variants"] = variants
            state_cache["max_dur"] = max_dur
        return state_cache["variants"], state_cache["max_dur"]

    static_exts = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".svg", ".avif", ".ico", ".bmp", ".woff", ".woff2"}
    static_roots: list[Path] = []
    for cand_root in ([output_path.parent] if output_path is not None else []) + list(watch_dirs) + [
        (p if p.is_dir() else p.parent) for p in raw_inputs
    ]:
        rp = cand_root.absolute()
        if rp not in static_roots:
            static_roots.append(rp)

    def _get_mobile_snapshot() -> tuple[list[dict], str]:
        with lock:
            paths_now, groups_now = scan_now()
            ver = _compute_version(paths_now, comments_path, state_path, trash_root)
            variants_now, _ = get_cached_state(paths_now, groups_now, ver)
            return variants_now, ver

    mobile_mgr = _MobilePreviewManager(
        title=title,
        get_snapshot=_get_mobile_snapshot,
        static_roots=static_roots,
        static_exts=static_exts,
    )

    def _move_files_to_trash_locked(
        targets: list[Path],
        paths_now: list[Path],
        groups_now: dict[str, str],
        st: dict,
    ) -> tuple[list[str], list[dict]]:
        cur_ver = _compute_version(paths_now, comments_path, state_path, trash_root)
        variants_now, _ = get_cached_state(paths_now, groups_now, cur_ver)
        v_by_key = {v["key"]: v for v in variants_now}
        manifest = _load_trash_manifest(trash_root)
        trash_root.mkdir(parents=True, exist_ok=True)
        trashed_keys: list[str] = []
        now_iso = datetime.now(timezone.utc).isoformat()
        for target in targets:
            tk = str(target)
            if not target.is_file():
                continue
            tid = f"tr_{int(time.time() * 1000)}_{uuid.uuid4().hex[:6]}"
            trash_name = f"{tid}__{target.name}"
            bak_path = target.with_suffix(target.suffix + ".bak")
            bak_trash_name = ""
            size_kb = round(target.stat().st_size / 1024.0, 1)
            shutil.move(str(target), str(trash_root / trash_name))
            if bak_path.is_file():
                bak_trash_name = f"{tid}__{bak_path.name}"
                shutil.move(str(bak_path), str(trash_root / bak_trash_name))
            saved_meta = st["meta"].pop(tk, None)
            for mv in st["meta"].values():
                if isinstance(mv, dict) and mv.get("parent") == tk:
                    mv["parent"] = ""
            kept_comments: list[dict] = []
            removed_comments: list[dict] = []
            for c in st["comments"]:
                sf = str(c.get("sourceFile") or "")
                same = False
                if sf:
                    try:
                        same = Path(sf).resolve() == target.resolve()
                    except OSError:
                        same = sf == tk
                if same:
                    removed_comments.append(c)
                else:
                    kept_comments.append(c)
            st["comments"] = kept_comments
            vinfo = v_by_key.get(tk, {})
            manifest.append(
                {
                    "id": tid,
                    "origPath": tk,
                    "trashName": trash_name,
                    "bakTrashName": bak_trash_name,
                    "label": vinfo.get("label") or target.stem,
                    "group": vinfo.get("group") or groups_now.get(tk, ""),
                    "sizeKb": size_kb,
                    "decision": (saved_meta or {}).get("decision", "") if isinstance(saved_meta, dict) else "",
                    "savedMeta": saved_meta,
                    "savedComments": removed_comments,
                    "trashedAt": now_iso,
                }
            )
            trashed_keys.append(tk)
        _save_trash_manifest(trash_root, manifest)
        return trashed_keys, manifest

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, fmt: str, *args) -> None:
            return

        def _send_json(self, payload: dict, status: int = 200) -> None:
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _read_json(self) -> dict:
            length = int(self.headers.get("Content-Length") or "0")
            if length <= 0:
                return {}
            return json.loads(self.rfile.read(length).decode("utf-8"))

        def _check_revision(self, state: dict, expected) -> bool:
            if expected is None or expected == "":
                return True
            try:
                return int(expected) == int(state.get("revision") or 0)
            except (TypeError, ValueError):
                return True

        def do_GET(self) -> None:
            parsed = urllib.parse.urlparse(self.path)
            if parsed.path == "/" or parsed.path == "/index.html":
                with lock:
                    paths_now, groups_now = scan_now()
                    st = _load_state(state_path, comments_path)
                    ver = _compute_version(paths_now, comments_path, state_path, trash_root)
                    page, _ = _render_html(
                        paths_now,
                        title=title,
                        labels=labels,
                        full_article=full_article,
                        duration=duration,
                        server_enabled=True,
                        server_version=ver,
                        groups=groups_now,
                        initial_state=st,
                    )
                body = page.encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Cache-Control", "no-store")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return

            if parsed.path == "/api/comments":
                with lock:
                    st = _load_state(state_path, comments_path)
                self._send_json({"ok": True, "comments": st["comments"], "revision": st["revision"]})
                return

            if parsed.path == "/api/trash":
                with lock:
                    items = _load_trash_manifest(trash_root)
                self._send_json({"ok": True, "items": _public_trash_items(items, trash_root)})
                return

            if parsed.path == "/api/mobile/status":
                qs = urllib.parse.parse_qs(parsed.query)
                try:
                    m_idx = int((qs.get("idx") or ["0"])[0])
                except (TypeError, ValueError):
                    m_idx = 0
                m_pad = 0 if (qs.get("pad") or ["16"])[0] == "0" else 16
                self._send_json(mobile_mgr.status(idx=m_idx, pad=m_pad))
                return

            if parsed.path == "/api/state":
                qs = urllib.parse.parse_qs(parsed.query)
                since = (qs.get("since") or [""])[0]
                with lock:
                    paths_now, groups_now = scan_now()
                    ver = _compute_version(paths_now, comments_path, state_path, trash_root)
                    if since and since == ver:
                        self._send_json({"ok": True, "unchanged": True, "version": ver})
                        return
                    st = _load_state(state_path, comments_path)
                    trash_items = _load_trash_manifest(trash_root)
                    variants, max_dur = get_cached_state(paths_now, groups_now, ver)
                self._send_json(
                    {
                        "ok": True,
                        "version": ver,
                        "revision": st["revision"],
                        "comments": st["comments"],
                        "meta": st["meta"],
                        "variants": variants,
                        "maxDuration": max_dur,
                        "trashCount": len(trash_items),
                    }
                )
                return

            rel_raw = urllib.parse.unquote(parsed.path).lstrip("/")
            if rel_raw and "\\" not in rel_raw and "\x00" not in rel_raw:
                rel_parts = [p for p in rel_raw.split("/") if p not in ("", ".")]
                if rel_parts and ".." not in rel_parts:
                    suffix = Path(rel_parts[-1]).suffix.lower()
                    if suffix in static_exts:
                        for root in static_roots:
                            cand = root.joinpath(*rel_parts)
                            if cand.is_file():
                                try:
                                    data = cand.read_bytes()
                                except OSError:
                                    continue
                                mime = mimetypes.guess_type(cand.name)[0] or "application/octet-stream"
                                self.send_response(200)
                                self.send_header("Content-Type", mime)
                                self.send_header("Cache-Control", "max-age=300")
                                self.send_header("Content-Length", str(len(data)))
                                self.end_headers()
                                self.wfile.write(data)
                                return

            self._send_json({"ok": False, "error": "not found"}, 404)

        def do_POST(self) -> None:
            parsed = urllib.parse.urlparse(self.path)
            try:
                data = self._read_json()
            except Exception as exc:
                self._send_json({"ok": False, "error": f"invalid json: {exc}"}, 400)
                return

            if parsed.path == "/api/mobile/start":
                req_ip = str(data.get("ip") or "").strip() or None
                try:
                    m_idx = int(data.get("idx") or 0)
                except (TypeError, ValueError):
                    m_idx = 0
                m_pad = 0 if int(data.get("pad") if data.get("pad") is not None else 16) == 0 else 16
                try:
                    res = mobile_mgr.start(ip=req_ip, idx=m_idx, pad=m_pad)
                except Exception as exc:
                    self._send_json({"ok": False, "error": str(exc)}, 500)
                    return
                self._send_json(res)
                return

            if parsed.path == "/api/mobile/stop":
                self._send_json(mobile_mgr.stop())
                return

            if parsed.path == "/api/comments":
                text = str(data.get("text") or "").strip()
                if not text:
                    self._send_json({"ok": False, "error": "empty comment"}, 400)
                    return
                send_now = bool(data.get("sendNow", True))
                with lock:
                    paths_now, _ = scan_now()
                    st = _load_state(state_path, comments_path)
                    if not self._check_revision(st, data.get("expectedRevision")):
                        self._send_json(
                            {"ok": False, "error": "conflict", "revision": st["revision"], "state": st},
                            409,
                        )
                        return
                    item = {
                        "id": f"c_{uuid.uuid4().hex[:10]}",
                        "variantIndex": int(data.get("variantIndex") or 0),
                        "variantLabel": str(data.get("variantLabel") or ""),
                        "sourceFile": str(data.get("sourceFile") or ""),
                        "xPct": float(data.get("xPct") or 0),
                        "yPct": float(data.get("yPct") or 0),
                        "targetSummary": str(data.get("targetSummary") or ""),
                        "mode": "branch" if str(data.get("mode") or "").strip().lower() == "branch" else "edit",
                        "text": text,
                        "status": "pending",
                        "delivery": "draft",
                        "reply": "",
                        "createdAt": datetime.now(timezone.utc).isoformat(),
                    }
                    if item["mode"] == "branch":
                        try:
                            item["branchCount"] = max(2, min(5, int(data.get("branchCount") or 3)))
                        except (TypeError, ValueError):
                            item["branchCount"] = 3
                        bscope = str(data.get("branchScope") or "").strip().lower()
                        item["branchScope"] = "full" if bscope == "full" else "patch"
                    if bool(data.get("wholeCard")):
                        item["wholeCard"] = True
                    raw_region = data.get("region")
                    if isinstance(raw_region, dict):
                        try:
                            rw = float(raw_region.get("wPct") or 0)
                            rh = float(raw_region.get("hPct") or 0)
                            if rw > 0 and rh > 0:
                                item["region"] = {
                                    "xPct": round(max(0.0, min(100.0, float(raw_region.get("xPct") or 0))), 2),
                                    "yPct": round(max(0.0, min(100.0, float(raw_region.get("yPct") or 0))), 2),
                                    "wPct": round(max(0.1, min(100.0, rw)), 2),
                                    "hPct": round(max(0.1, min(100.0, rh)), 2),
                                }
                        except (TypeError, ValueError):
                            pass
                    st["comments"].append(item)
                    st["revision"] = int(st.get("revision") or 0) + 1
                    _save_state(state_path, st, comments_path)
                    ver = _compute_version(paths_now, comments_path, state_path, trash_root)
                if not send_now:
                    self._send_json(
                        {
                            "ok": True,
                            "comment": item,
                            "comments": st["comments"],
                            "revision": st["revision"],
                            "version": ver,
                            "notify": {"mode": "draft", "ok": False, "queued": True},
                        }
                    )
                    return
                notify = (
                    _push_comment_via_agentapi(notify_cfg, item, comments_path, state_path)
                    if notify_cfg["enabled"]
                    else {"mode": "file", "ok": False, "skipped": True}
                )
                if notify.get("ok") or notify.get("skipped"):
                    with lock:
                        paths_now, _ = scan_now()
                        st = _load_state(state_path, comments_path)
                        now_iso = datetime.now(timezone.utc).isoformat()
                        cur = next((c for c in st["comments"] if c.get("id") == item["id"]), None)
                        if cur is not None:
                            cur["delivery"] = "sent"
                            cur["sentAt"] = now_iso
                            item = cur
                            st["revision"] = int(st.get("revision") or 0) + 1
                            _save_state(state_path, st, comments_path)
                        ver = _compute_version(paths_now, comments_path, state_path, trash_root)
                self._send_json(
                    {
                        "ok": True,
                        "comment": item,
                        "comments": st["comments"],
                        "revision": st["revision"],
                        "version": ver,
                        "notify": notify,
                    }
                )
                return

            if parsed.path == "/api/comments/send":
                req_ids = data.get("ids")
                id_set = {str(x) for x in req_ids if x} if isinstance(req_ids, list) else None
                with lock:
                    paths_now, _ = scan_now()
                    st = _load_state(state_path, comments_path)
                    if not self._check_revision(st, data.get("expectedRevision")):
                        self._send_json(
                            {"ok": False, "error": "conflict", "revision": st["revision"], "state": st},
                            409,
                        )
                        return
                    targets = [
                        c
                        for c in st["comments"]
                        if c.get("status") != "resolved"
                        and (c.get("id") in id_set if id_set is not None else c.get("delivery") != "sent")
                    ]
                    if not targets:
                        self._send_json({"ok": False, "error": "no queued comments"}, 400)
                        return
                    targets_snap = [dict(c) for c in targets]
                    target_ids = [str(c.get("id")) for c in targets_snap if c.get("id")]
                notify = (
                    _push_comments_batch_via_agentapi(notify_cfg, targets_snap, comments_path, state_path)
                    if notify_cfg["enabled"]
                    else {"mode": "file", "ok": False, "skipped": True}
                )
                if notify.get("ok") or notify.get("skipped"):
                    with lock:
                        paths_now, _ = scan_now()
                        st = _load_state(state_path, comments_path)
                        now_iso = datetime.now(timezone.utc).isoformat()
                        changed = False
                        for c in st["comments"]:
                            if str(c.get("id")) in target_ids and c.get("status") != "resolved":
                                c["delivery"] = "sent"
                                c["sentAt"] = now_iso
                                changed = True
                        if changed:
                            st["revision"] = int(st.get("revision") or 0) + 1
                            _save_state(state_path, st, comments_path)
                        ver = _compute_version(paths_now, comments_path, state_path, trash_root)
                else:
                    with lock:
                        paths_now, _ = scan_now()
                        st = _load_state(state_path, comments_path)
                        ver = _compute_version(paths_now, comments_path, state_path, trash_root)
                self._send_json(
                    {
                        "ok": True,
                        "sentIds": target_ids,
                        "sentCount": len(target_ids),
                        "comments": st["comments"],
                        "revision": st["revision"],
                        "version": ver,
                        "notify": notify,
                    }
                )
                return

            if parsed.path == "/api/comments/clear-resolved":
                with lock:
                    paths_now, _ = scan_now()
                    st = _load_state(state_path, comments_path)
                    if not self._check_revision(st, data.get("expectedRevision")):
                        self._send_json(
                            {"ok": False, "error": "conflict", "revision": st["revision"], "state": st},
                            409,
                        )
                        return
                    before = len(st["comments"])
                    st["comments"] = [c for c in st["comments"] if c.get("status") != "resolved"]
                    removed = before - len(st["comments"])
                    if removed:
                        st["revision"] = int(st.get("revision") or 0) + 1
                        _save_state(state_path, st, comments_path)
                    ver = _compute_version(paths_now, comments_path, state_path, trash_root)
                self._send_json(
                    {
                        "ok": True,
                        "removedCount": removed,
                        "comments": st["comments"],
                        "revision": st["revision"],
                        "version": ver,
                    }
                )
                return

            if parsed.path == "/api/trash":
                req_keys = data.get("keys")
                if not isinstance(req_keys, list) or not req_keys:
                    self._send_json({"ok": False, "error": "keys list required"}, 400)
                    return
                with lock:
                    paths_now, groups_now = scan_now()
                    allowed_now = {str(p): p for p in paths_now}
                    targets: list[Path] = []
                    for rk in req_keys:
                        ks = str(rk or "")
                        if ks not in allowed_now:
                            self._send_json({"ok": False, "error": f"file not in allowlist: {ks}"}, 403)
                            return
                        targets.append(allowed_now[ks])
                    st = _load_state(state_path, comments_path)
                    if not self._check_revision(st, data.get("expectedRevision")):
                        self._send_json(
                            {"ok": False, "error": "conflict", "revision": st["revision"], "state": st},
                            409,
                        )
                        return
                    trashed_keys, manifest = _move_files_to_trash_locked(targets, paths_now, groups_now, st)
                    st["revision"] = int(st.get("revision") or 0) + 1
                    _save_state(state_path, st, comments_path)
                    paths_after, groups_after = scan_now()
                    rebuild_snapshot_locked(paths_after, groups_after, st)
                    ver = _compute_version(paths_after, comments_path, state_path, trash_root)
                    variants_after, _ = get_cached_state(paths_after, groups_after, ver)
                self._send_json(
                    {
                        "ok": True,
                        "trashedKeys": trashed_keys,
                        "trash": _public_trash_items(manifest, trash_root),
                        "state": st,
                        "variants": variants_after,
                        "version": ver,
                    }
                )
                return

            if parsed.path == "/api/merge-patch":
                patch_key = str(data.get("key") or "")
                trash_siblings = bool(data.get("trashSiblings", True))
                force = bool(data.get("force", False))
                if not patch_key:
                    self._send_json({"ok": False, "error": "key required"}, 400)
                    return
                with lock:
                    paths_now, groups_now = scan_now()
                    allowed_now = {str(p): p for p in paths_now}
                    if patch_key not in allowed_now:
                        self._send_json({"ok": False, "error": "patch file not in allowlist"}, 403)
                        return
                    st = _load_state(state_path, comments_path)
                    if not self._check_revision(st, data.get("expectedRevision")):
                        self._send_json(
                            {"ok": False, "error": "conflict", "revision": st["revision"], "state": st},
                            409,
                        )
                        return
                    patch_path = allowed_now[patch_key]
                    patch_raw = patch_path.read_text(encoding="utf-8")
                    pmeta = _parse_patch_meta(patch_raw, patch_path, paths_now)
                    if not pmeta:
                        self._send_json({"ok": False, "error": "not a valid wxsvg-patch file"}, 400)
                        return
                    parent_key = pmeta.get("parentKey") or ""
                    if not parent_key or parent_key not in allowed_now:
                        self._send_json({"ok": False, "error": "parent file not found in workspace"}, 404)
                        return
                    parent_path = allowed_now[parent_key]
                    parent_raw = parent_path.read_text(encoding="utf-8")
                    _, spans = _find_module_spans(parent_raw)
                    t_idx = int(pmeta.get("targetIndex") or 0)
                    if t_idx < 0 or t_idx >= len(spans):
                        self._send_json(
                            {"ok": False, "error": f"target module index {t_idx} out of range (0..{max(0, len(spans) - 1)})"},
                            400,
                        )
                        return
                    start, end, _ = spans[t_idx]
                    old_block = parent_raw[start:end]
                    expected_sha = str(pmeta.get("targetSha") or "")
                    if expected_sha and not force and _sha1_norm(old_block) != expected_sha:
                        self._send_json(
                            {
                                "ok": False,
                                "error": "target_conflict",
                                "message": f"原稿 {parent_path.name} 的「{pmeta.get('targetLabel')}」自衍生后已被修改",
                            },
                            409,
                        )
                        return
                    clean_patch = _strip_patch_comment(patch_raw)
                    bak = parent_path.with_suffix(parent_path.suffix + ".bak")
                    shutil.copy2(parent_path, bak)
                    merged_raw = parent_raw[:start] + clean_patch + parent_raw[end:]
                    _atomic_write_text(parent_path, merged_raw)
                    report = validate_file(parent_path)
                    trashed_keys: list[str] = []
                    manifest = _load_trash_manifest(trash_root)
                    if trash_siblings:
                        to_trash: list[Path] = []
                        for ap in paths_now:
                            if ap == parent_path:
                                continue
                            if ap == patch_path:
                                to_trash.append(ap)
                                continue
                            try:
                                ap_raw = ap.read_text(encoding="utf-8")
                            except OSError:
                                continue
                            am = _parse_patch_meta(ap_raw, ap, paths_now)
                            if am and am.get("parentKey") == parent_key and int(am.get("targetIndex") or 0) == t_idx:
                                to_trash.append(ap)
                        if to_trash:
                            trashed_keys, manifest = _move_files_to_trash_locked(to_trash, paths_now, groups_now, st)
                    st["revision"] = int(st.get("revision") or 0) + 1
                    _save_state(state_path, st, comments_path)
                    paths_after, groups_after = scan_now()
                    rebuild_snapshot_locked(paths_after, groups_after, st)
                    ver = _compute_version(paths_after, comments_path, state_path, trash_root)
                    variants_after, _ = get_cached_state(paths_after, groups_after, ver)
                self._send_json(
                    {
                        "ok": True,
                        "parentKey": parent_key,
                        "backup": str(bak.name),
                        "report": report,
                        "trashedKeys": trashed_keys,
                        "trash": _public_trash_items(manifest, trash_root),
                        "state": st,
                        "variants": variants_after,
                        "version": ver,
                    }
                )
                return

            if parsed.path == "/api/trash/restore":
                tid = str(data.get("id") or "")
                if not tid:
                    self._send_json({"ok": False, "error": "id required"}, 400)
                    return
                with lock:
                    manifest = _load_trash_manifest(trash_root)
                    entry = next((x for x in manifest if x.get("id") == tid), None)
                    if not entry:
                        self._send_json({"ok": False, "error": "trash item not found"}, 404)
                        return
                    orig_path = Path(str(entry.get("origPath") or ""))
                    if not _is_within_roots(orig_path, allowed_restore_roots):
                        self._send_json({"ok": False, "error": "restore path outside workspace"}, 403)
                        return
                    if orig_path.exists():
                        self._send_json({"ok": False, "error": f"原路径已存在同名文件：{orig_path.name}"}, 409)
                        return
                    src_trash = (trash_root / str(entry.get("trashName") or "")).resolve()
                    if src_trash.parent != trash_root.resolve() or not src_trash.is_file():
                        self._send_json({"ok": False, "error": "trashed file missing"}, 404)
                        return
                    orig_path.parent.mkdir(parents=True, exist_ok=True)
                    shutil.move(str(src_trash), str(orig_path))
                    bname = str(entry.get("bakTrashName") or "")
                    if bname:
                        bak_src = (trash_root / bname).resolve()
                        bak_dst = orig_path.with_suffix(orig_path.suffix + ".bak")
                        if bak_src.parent == trash_root.resolve() and bak_src.is_file() and not bak_dst.exists():
                            shutil.move(str(bak_src), str(bak_dst))
                    st = _load_state(state_path, comments_path)
                    orig_key = str(orig_path.resolve())
                    if isinstance(entry.get("savedMeta"), dict) and orig_key not in st["meta"]:
                        st["meta"][orig_key] = entry["savedMeta"]
                    saved_comments = entry.get("savedComments")
                    if isinstance(saved_comments, list) and saved_comments:
                        existing_ids = {c.get("id") for c in st["comments"]}
                        for c in saved_comments:
                            if isinstance(c, dict) and c.get("id") not in existing_ids:
                                st["comments"].append(c)
                    st["revision"] = int(st.get("revision") or 0) + 1
                    manifest = [x for x in manifest if x.get("id") != tid]
                    _save_trash_manifest(trash_root, manifest)
                    _save_state(state_path, st, comments_path)
                    paths_after, groups_after = scan_now()
                    rebuild_snapshot_locked(paths_after, groups_after, st)
                    ver = _compute_version(paths_after, comments_path, state_path, trash_root)
                    variants_after, _ = get_cached_state(paths_after, groups_after, ver)
                self._send_json(
                    {
                        "ok": True,
                        "restoredLabel": entry.get("label") or orig_path.stem,
                        "trash": _public_trash_items(manifest, trash_root),
                        "state": st,
                        "variants": variants_after,
                        "version": ver,
                    }
                )
                return

            if parsed.path == "/api/trash/empty":
                with lock:
                    manifest = _load_trash_manifest(trash_root)
                    purged = 0
                    for entry in manifest:
                        if _unlink_in_trash(trash_root, str(entry.get("trashName") or "")):
                            purged += 1
                        _unlink_in_trash(trash_root, str(entry.get("bakTrashName") or ""))
                    _save_trash_manifest(trash_root, [])
                    paths_now, _ = scan_now()
                    ver = _compute_version(paths_now, comments_path, state_path, trash_root)
                self._send_json({"ok": True, "purged": purged, "trash": [], "version": ver})
                return

            if parsed.path == "/api/save-variant":
                file_key = str(data.get("file") or "")
                snippet = data.get("snippet")
                expected_sha = str(data.get("expectedSha") or "")
                if not isinstance(snippet, str):
                    self._send_json({"ok": False, "error": "invalid snippet"}, 400)
                    return
                with lock:
                    paths_now, groups_now = scan_now()
                    allowed_now = {str(p): p for p in paths_now}
                    if file_key not in allowed_now:
                        self._send_json({"ok": False, "error": "file not in allowlist"}, 403)
                        return
                    target = allowed_now[file_key]
                    current_raw = target.read_text(encoding="utf-8")
                    current_sha = _sha1_text(current_raw)
                    if expected_sha and expected_sha != current_sha:
                        self._send_json(
                            {
                                "ok": False,
                                "error": "file_conflict",
                                "diskSha": current_sha,
                                "snippet": _normalize_snippet(current_raw),
                                "report": validate_file(target),
                            },
                            409,
                        )
                        return
                    bak = target.with_suffix(target.suffix + ".bak")
                    shutil.copy2(target, bak)
                    _atomic_write_text(target, snippet)
                    new_sha = _sha1_text(snippet)
                    report = validate_file(target)
                    if output_path is not None:
                        st = _load_state(state_path, comments_path)
                        build_preview(
                            paths_now,
                            output_path,
                            title,
                            labels,
                            full_article,
                            duration,
                            groups=groups_now,
                            initial_state=st,
                        )
                    ver = _compute_version(paths_now, comments_path, state_path, trash_root)
                self._send_json(
                    {"ok": True, "backup": str(bak.name), "sha": new_sha, "report": report, "version": ver}
                )
                return

            if parsed.path == "/api/upload-asset":
                raw_name = Path(str(data.get("filename") or "image.png")).name
                safe_name = re.sub(r"[^A-Za-z0-9._-]", "_", raw_name) or "image.png"
                data_url = str(data.get("dataUrl") or "")
                m = re.match(r"^data:([^;]+);base64,(.+)$", data_url, re.S)
                if not m:
                    self._send_json({"ok": False, "error": "invalid dataUrl"}, 400)
                    return
                mime, b64 = m.group(1), m.group(2)
                if "." not in safe_name:
                    ext = mimetypes.guess_extension(mime) or ".png"
                    safe_name += ext
                assets_dir.mkdir(parents=True, exist_ok=True)
                dest = assets_dir / f"{int(time.time())}_{safe_name}"
                dest.write_bytes(base64.b64decode(b64))
                self._send_json({"ok": True, "savedPath": str(dest)})
                return

            self._send_json({"ok": False, "error": "not found"}, 404)

        def do_PATCH(self) -> None:
            parsed = urllib.parse.urlparse(self.path)
            try:
                data = self._read_json()
            except Exception as exc:
                self._send_json({"ok": False, "error": f"invalid json: {exc}"}, 400)
                return

            if parsed.path == "/api/meta":
                key = str(data.get("key") or "")
                patch = data.get("patch")
                if not key or not isinstance(patch, dict):
                    self._send_json({"ok": False, "error": "key and patch object required"}, 400)
                    return
                with lock:
                    paths_now, _ = scan_now()
                    st = _load_state(state_path, comments_path)
                    if not self._check_revision(st, data.get("expectedRevision")):
                        self._send_json(
                            {"ok": False, "error": "conflict", "revision": st["revision"], "state": st},
                            409,
                        )
                        return
                    entry = st["meta"].get(key)
                    if not isinstance(entry, dict):
                        entry = {"decision": "", "parent": "", "group": "", "note": "", "pos": None}
                    if "decision" in patch:
                        dec = str(patch["decision"] or "")
                        entry["decision"] = dec if dec in VALID_DECISIONS else ""
                    if "parent" in patch:
                        entry["parent"] = str(patch["parent"] or "")
                    if "group" in patch:
                        entry["group"] = str(patch["group"] or "")
                    if "note" in patch:
                        entry["note"] = str(patch["note"] or "")
                    if "pos" in patch:
                        if patch["pos"] is None:
                            entry["pos"] = None
                        elif isinstance(patch["pos"], dict):
                            entry["pos"] = {"x": float(patch["pos"].get("x") or 0), "y": float(patch["pos"].get("y") or 0)}
                    st["meta"][key] = entry
                    st["revision"] = int(st.get("revision") or 0) + 1
                    _save_state(state_path, st, comments_path)
                    ver = _compute_version(paths_now, comments_path, state_path, trash_root)
                self._send_json({"ok": True, "meta": st["meta"], "revision": st["revision"], "version": ver})
                return

            if not parsed.path.startswith("/api/comments/"):
                self._send_json({"ok": False, "error": "not found"}, 404)
                return
            cid = urllib.parse.unquote(parsed.path.split("/api/comments/", 1)[1])
            with lock:
                paths_now, _ = scan_now()
                st = _load_state(state_path, comments_path)
                if not self._check_revision(st, data.get("expectedRevision")):
                    self._send_json(
                        {"ok": False, "error": "conflict", "revision": st["revision"], "state": st},
                        409,
                    )
                    return
                found = next((c for c in st["comments"] if c.get("id") == cid), None)
                if not found:
                    self._send_json({"ok": False, "error": "comment not found"}, 404)
                    return
                if "status" in data:
                    found["status"] = "resolved" if data["status"] == "resolved" else "pending"
                if "reply" in data:
                    found["reply"] = str(data["reply"] or "")
                if "text" in data:
                    found["text"] = str(data["text"] or "")
                found["updatedAt"] = datetime.now(timezone.utc).isoformat()
                st["revision"] = int(st.get("revision") or 0) + 1
                _save_state(state_path, st, comments_path)
                ver = _compute_version(paths_now, comments_path, state_path, trash_root)
            self._send_json(
                {
                    "ok": True,
                    "comment": found,
                    "comments": st["comments"],
                    "revision": st["revision"],
                    "version": ver,
                }
            )

        def do_DELETE(self) -> None:
            parsed = urllib.parse.urlparse(self.path)
            if parsed.path.startswith("/api/trash/"):
                tid = urllib.parse.unquote(parsed.path.split("/api/trash/", 1)[1])
                with lock:
                    manifest = _load_trash_manifest(trash_root)
                    entry = next((x for x in manifest if x.get("id") == tid), None)
                    if not entry:
                        self._send_json({"ok": False, "error": "trash item not found"}, 404)
                        return
                    _unlink_in_trash(trash_root, str(entry.get("trashName") or ""))
                    _unlink_in_trash(trash_root, str(entry.get("bakTrashName") or ""))
                    manifest = [x for x in manifest if x.get("id") != tid]
                    _save_trash_manifest(trash_root, manifest)
                    paths_now, _ = scan_now()
                    ver = _compute_version(paths_now, comments_path, state_path, trash_root)
                self._send_json({"ok": True, "trash": _public_trash_items(manifest, trash_root), "version": ver})
                return
            if not parsed.path.startswith("/api/comments/"):
                self._send_json({"ok": False, "error": "not found"}, 404)
                return
            cid = urllib.parse.unquote(parsed.path.split("/api/comments/", 1)[1])
            qs = urllib.parse.parse_qs(parsed.query)
            expected_rev = qs.get("expectedRevision", [None])[0]
            with lock:
                paths_now, _ = scan_now()
                st = _load_state(state_path, comments_path)
                if not self._check_revision(st, expected_rev):
                    self._send_json(
                        {"ok": False, "error": "conflict", "revision": st["revision"], "state": st},
                        409,
                    )
                    return
                st["comments"] = [c for c in st["comments"] if c.get("id") != cid]
                st["revision"] = int(st.get("revision") or 0) + 1
                _save_state(state_path, st, comments_path)
                ver = _compute_version(paths_now, comments_path, state_path, trash_root)
            self._send_json({"ok": True, "comments": st["comments"], "revision": st["revision"], "version": ver})

    server = ThreadingHTTPServer(("127.0.0.1", bound_port), Handler)
    info = {
        "ok": True,
        "url": url,
        "port": bound_port,
        "state_file": str(state_path.resolve()),
        "comments_file": str(comments_path.resolve()),
        "assets_dir": str(assets_dir.resolve()),
        "trash_dir": str(trash_root.resolve()),
        "watch_dirs": [str(p.resolve()) for p in watch_dirs],
        "snapshot": str(output_path.resolve()) if output_path else None,
        "files": [str(p) for p in resolved_inputs],
        "notify_mode": notify_cfg["mode"],
        "notify_target": notify_cfg["conversation_id"] if notify_cfg["enabled"] else "",
        "wait_command": f'python3 "{Path(__file__).resolve()}" --wait-comment --comments-file "{comments_path.resolve()}"',
    }
    print(json.dumps(info, ensure_ascii=False, indent=2), flush=True)
    if open_browser:
        webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        mobile_mgr.stop()
        server.server_close()
    return 0


def _detect_antigravity_notify() -> dict:
    conv_id = os.environ.get("ANTIGRAVITY_CONVERSATION_ID", "").strip()
    if not conv_id:
        return {"enabled": False, "mode": "file", "cmd": [], "exe": "", "conversation_id": ""}
    env_exe = os.environ.get("ANTIGRAVITY_AGENTAPI_EXE", "").strip()
    if env_exe and Path(env_exe).is_file() and os.access(env_exe, os.X_OK):
        # Antigravity exports the language_server binary here; it requires the `agentapi` subcommand.
        needs_subcmd = Path(env_exe).stem.lower() == "language_server"
        cmd = [env_exe, "agentapi"] if needs_subcmd else [env_exe]
        return {"enabled": True, "mode": "agentapi", "cmd": cmd, "exe": env_exe, "conversation_id": conv_id}
    candidates = [
        shutil.which("agentapi") or "",
        str(Path.home() / ".gemini" / "antigravity" / "bin" / "agentapi"),
    ]
    exe = next((p for p in candidates if p and Path(p).is_file() and os.access(p, os.X_OK)), "")
    if not exe:
        return {"enabled": False, "mode": "file", "cmd": [], "exe": "", "conversation_id": conv_id}
    return {"enabled": True, "mode": "agentapi", "cmd": [exe], "exe": exe, "conversation_id": conv_id}


def _format_comment_header(item: dict) -> str:
    if item.get("mode") == "branch":
        scope = "整篇重设计" if item.get("branchScope") == "full" else "保留其余局部衍生"
        return f"衍生 {item.get('branchCount', 3)} 版 · {scope}"
    return "原地改"


def _format_comment_block(item: dict, comments_path: Path, state_path: Path, idx: int | None = None) -> list[str]:
    header = _format_comment_header(item)
    label = item.get("variantLabel") or Path(item.get("sourceFile") or "").name or "画布"
    prefix = f"--- 批注 #{idx}（{header}） ---" if idx is not None else f"[wxsvg-canvas] 新批注到达（{header}）"
    resolve_cmd = (
        f'python3 "{Path(__file__).resolve()}" --resolve "{item["id"]}" '
        f'--comments-file "{comments_path.resolve()}" --state-file "{state_path.resolve()}" --reply "..."'
    )
    lines = [
        prefix,
        f"ID: {item['id']}",
        f"方案: {label}",
        f"文件: {item.get('sourceFile', '')}",
        f"位置: {item.get('targetSummary', '')} (x={item.get('xPct', 0)}%, y={item.get('yPct', 0)}%)",
    ]
    if item.get("region"):
        r = item["region"]
        lines.append(f"框选: x={r['xPct']}%, y={r['yPct']}%, w={r['wPct']}%, h={r['hPct']}%")
    lines += [
        f"内容: {item.get('text', '')}",
        f"处理完请执行: {resolve_cmd}",
    ]
    return lines


def _push_comments_batch_via_agentapi(cfg: dict, items: list[dict], comments_path: Path, state_path: Path) -> dict:
    if not items:
        return {"mode": "agentapi", "ok": False, "error": "empty batch"}
    if len(items) == 1:
        item = items[0]
        header = _format_comment_header(item)
        label = item.get("variantLabel") or Path(item.get("sourceFile") or "").name or "画布"
        title = f"画布批注：{header} ({label})"
        body = "\n".join(_format_comment_block(item, comments_path, state_path))
    else:
        title = f"画布批量批注：共 {len(items)} 条"
        lines = [f"[wxsvg-canvas] 批量批注到达（共 {len(items)} 条，请逐条处理并各自 resolve）", ""]
        for i, it in enumerate(items, 1):
            lines.extend(_format_comment_block(it, comments_path, state_path, idx=i))
            lines.append("")
        body = "\n".join(lines).rstrip()
    try:
        cmd = list(cfg.get("cmd") or [cfg["exe"]])
        proc = subprocess.run(
            [*cmd, "send-message", f"--title={title}", cfg["conversation_id"], body],
            capture_output=True,
            text=True,
            timeout=5,
        )
        if proc.returncode == 0:
            return {"mode": "agentapi", "ok": True, "count": len(items)}
        err = (proc.stderr or proc.stdout or "").strip().splitlines()
        return {"mode": "agentapi", "ok": False, "error": err[0] if err else f"exit {proc.returncode}"}
    except subprocess.TimeoutExpired:
        return {"mode": "agentapi", "ok": False, "error": "timeout"}
    except OSError as exc:
        return {"mode": "agentapi", "ok": False, "error": str(exc)}


def _push_comment_via_agentapi(cfg: dict, item: dict, comments_path: Path, state_path: Path) -> dict:
    return _push_comments_batch_via_agentapi(cfg, [item], comments_path, state_path)


def wait_for_comment(comments_path: Path, new_only: bool, timeout: float) -> int:
    seen_ids: set[str] = set()
    if new_only:
        for c in _load_comments(comments_path):
            if c.get("id") and c.get("delivery") != "draft":
                seen_ids.add(str(c["id"]))
    start = time.monotonic()
    while True:
        comments = _load_comments(comments_path)
        pending = [
            c
            for c in comments
            if c.get("status", "pending") == "pending"
            and c.get("delivery") != "draft"
            and str(c.get("id") or "") not in seen_ids
        ]
        if pending:
            print(
                json.dumps(
                    {
                        "ok": True,
                        "event": "comment_received",
                        "comments_file": str(comments_path.resolve()),
                        "pending_count": len(pending),
                        "pending": pending,
                    },
                    ensure_ascii=False,
                    indent=2,
                ),
                flush=True,
            )
            return 0
        if timeout > 0 and (time.monotonic() - start) >= timeout:
            print(json.dumps({"ok": False, "event": "timeout"}, ensure_ascii=False), flush=True)
            return 124
        time.sleep(0.4)


def resolve_comment(comments_path: Path, cid: str, reply: str, state_path: Path | None = None) -> int:
    comments = _load_comments(comments_path)
    target = next((c for c in comments if str(c.get("id")) == cid), None)
    if not target:
        print(json.dumps({"ok": False, "error": f"comment not found: {cid}"}, ensure_ascii=False), file=sys.stderr)
        return 2
    target["status"] = "resolved"
    if reply:
        target["reply"] = reply
    target["updatedAt"] = datetime.now(timezone.utc).isoformat()
    _save_comments(comments_path, comments)
    if state_path is not None and state_path.is_file():
        st = _load_state(state_path, comments_path)
        st["comments"] = comments
        st["revision"] = int(st.get("revision") or 0) + 1
        _save_state(state_path, st, comments_path)
    print(json.dumps({"ok": True, "resolved": target}, ensure_ascii=False, indent=2))
    return 0


def read_feedback_file(feedback_path: Path) -> int:
    if not feedback_path.is_file():
        print(json.dumps({"ok": False, "error": f"file not found: {feedback_path}"}, ensure_ascii=False), file=sys.stderr)
        return 2
    raw = feedback_path.read_text(encoding="utf-8")
    if feedback_path.suffix.lower() == ".json":
        data = json.loads(raw)
        if isinstance(data, list):
            payload = {"schema": 1, "comments": data, "meta": {}, "revision": 0}
        else:
            payload = data
    else:
        m = FEEDBACK_BLOCK_RE.search(raw)
        if not m:
            print(
                json.dumps({"ok": False, "error": "no embedded wxsvg-feedback-data block found"}, ensure_ascii=False),
                file=sys.stderr,
            )
            return 2
        payload = json.loads(m.group(1))
    comments = payload.get("comments") if isinstance(payload.get("comments"), list) else []
    meta = payload.get("meta") if isinstance(payload.get("meta"), dict) else {}
    decisions = {"adopt": [], "keep": [], "reject": []}
    lineage = []
    for key, entry in meta.items():
        if not isinstance(entry, dict):
            continue
        dec = entry.get("decision")
        if dec in decisions:
            decisions[dec].append(key)
        if entry.get("parent"):
            lineage.append({"child": key, "parent": entry["parent"]})
    pending = [c for c in comments if c.get("status", "pending") != "resolved"]
    out = {
        "ok": True,
        "source": str(feedback_path.resolve()),
        "title": payload.get("title", ""),
        "exportedAt": payload.get("exportedAt", ""),
        "revision": int(payload.get("revision") or 0),
        "summary": {
            "total_comments": len(comments),
            "pending_comments": len(pending),
            "adopted": len(decisions["adopt"]),
            "kept": len(decisions["keep"]),
            "rejected": len(decisions["reject"]),
            "lineage_edges": len(lineage),
        },
        "decisions": decisions,
        "lineage": lineage,
        "pending": pending,
        "comments": comments,
        "meta": meta,
    }
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(
        description="Build or serve a zero-dependency WeChat SVG/HTML free-canvas workbench."
    )
    ap.add_argument("input_files", nargs="*", help="One or more WeChat HTML/SVG snippet files or directories")
    ap.add_argument("-o", "--output", help="Output standalone HTML path (optional when using --serve)")
    ap.add_argument("--title", default="公众号交互排版预览", help="Preview article title")
    ap.add_argument("--labels", default="", help="Comma-separated labels for variants")
    ap.add_argument("--full-article", action="store_true", help="Hide placeholder prose for full-article previews")
    ap.add_argument("--duration", type=float, default=None, help="Override SMIL timeline scrubber max seconds")
    ap.add_argument("--watch-dir", action="append", default=[], help="Directory to recursively watch for new HTML/SVG variants")
    ap.add_argument("--serve", action="store_true", help="Run local live-reload server with Enter-to-wake comments")
    ap.add_argument("--port", type=int, default=4318, help="Preferred localhost port for --serve (default 4318)")
    ap.add_argument("--open", dest="open_browser", action="store_true", help="Open browser automatically with --serve")
    ap.add_argument("--comments-file", default="", help="Legacy JSON path for persisted comments")
    ap.add_argument("--state-file", default="", help="Unified state JSON path (default <out_dir>/.wxsvg_state.json)")
    ap.add_argument("--wait-comment", action="store_true", help="Block until a pending comment appears, print JSON, exit 0")
    ap.add_argument("--new-only", action="store_true", help="With --wait-comment, ignore already-existing pending comments")
    ap.add_argument("--timeout", type=float, default=0, help="Timeout seconds for --wait-comment (0 = wait forever)")
    ap.add_argument("--resolve", default="", help="Mark a comment ID as resolved")
    ap.add_argument("--reply", default="", help="Optional reply text used with --resolve")
    ap.add_argument("--read-feedback", default="", help="Extract embedded decisions, lineage, and comments from a returned HTML copy or state JSON")
    args = ap.parse_args()

    if args.read_feedback:
        return read_feedback_file(Path(args.read_feedback))

    if args.wait_comment:
        cpath = Path(args.comments_file) if args.comments_file else Path(DEFAULT_COMMENTS_NAME)
        return wait_for_comment(cpath, new_only=args.new_only, timeout=args.timeout)

    if args.resolve:
        cpath = Path(args.comments_file) if args.comments_file else Path(DEFAULT_COMMENTS_NAME)
        spath = Path(args.state_file) if args.state_file else (cpath.parent / DEFAULT_STATE_NAME)
        return resolve_comment(cpath, args.resolve, args.reply, state_path=spath)

    raw_paths: list[Path] = []
    for raw_p in args.input_files:
        p = Path(raw_p)
        if not p.exists():
            print(f"Error: path not found: {p}", file=sys.stderr)
            return 2
        raw_paths.append(p)

    watch_dirs: list[Path] = []
    for raw_d in args.watch_dir:
        d = Path(raw_d)
        if not d.is_dir():
            print(f"Error: watch directory not found: {d}", file=sys.stderr)
            return 2
        watch_dirs.append(d)

    if not raw_paths and not watch_dirs:
        ap.error("input_files or --watch-dir required unless using --wait-comment, --resolve, or --read-feedback")

    out_path = Path(args.output) if args.output else None
    excluded = {out_path.resolve()} if out_path is not None else set()
    discovered_files, groups_map = _discover_inputs(raw_paths, watch_dirs=watch_dirs, exclude_paths=excluded)
    if not discovered_files and not args.serve:
        print("Error: no .html/.htm/.svg files found in inputs", file=sys.stderr)
        return 2

    label_list = [s.strip() for s in args.labels.split(",")] if args.labels else None
    if out_path:
        base_dir = out_path.parent
    elif watch_dirs:
        base_dir = watch_dirs[0]
    elif raw_paths:
        base_dir = raw_paths[0] if raw_paths[0].is_dir() else raw_paths[0].parent
    else:
        base_dir = Path(".")
    comments_path = Path(args.comments_file) if args.comments_file else (base_dir / DEFAULT_COMMENTS_NAME)
    state_path = Path(args.state_file) if args.state_file else (base_dir / DEFAULT_STATE_NAME)
    assets_dir = base_dir / DEFAULT_ASSETS_DIR
    trash_dir = base_dir / DEFAULT_TRASH_DIR

    if args.serve:
        return serve_canvas(
            raw_paths,
            out_path,
            title=args.title,
            labels=label_list,
            full_article=args.full_article,
            duration=args.duration,
            comments_path=comments_path,
            state_path=state_path,
            assets_dir=assets_dir,
            watch_dirs=watch_dirs,
            port=args.port,
            open_browser=args.open_browser,
            trash_dir=trash_dir,
        )

    if not out_path:
        ap.error("-o/--output is required when not using --serve")

    init_state = _load_state(state_path, comments_path)
    res = build_preview(
        discovered_files,
        out_path,
        title=args.title,
        labels=label_list,
        full_article=args.full_article,
        duration=args.duration,
        groups=groups_map,
        initial_state=init_state,
    )
    print(json.dumps(res, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
