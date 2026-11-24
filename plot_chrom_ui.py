#!/usr/bin/env python3
"""Local web UI for selecting chromatogram .txt files, previewing, and saving SVGs.

Uses only the Python standard library (no numpy/pandas/matplotlib required).
Launch with:
    py plot_chrom_ui.py
    py plot_chrom_ui.py "D:\\LCMS\\261023"
"""

from __future__ import annotations

import argparse
import colorsys
from dataclasses import dataclass
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import math
import os
from pathlib import Path
import random
import re
import sys
import tempfile
import threading
from typing import Any
from urllib.parse import urlparse
import webbrowser
from xml.sax.saxutils import escape


SCRIPT_DIR = Path(__file__).resolve().parent
HTML_PATH = SCRIPT_DIR / "plot_chrom_ui.html"
SPLIT_RE = re.compile(r"[\t ,]+")
HEX_COLOR_RE = re.compile(r"^#(?:[0-9a-fA-F]{3}|[0-9a-fA-F]{6})$")
NAMED_COLORS = {
    "black", "white", "red", "green", "blue", "orange", "purple", "brown",
    "pink", "gray", "grey", "olive", "cyan", "magenta", "teal", "navy",
    "maroon", "gold", "crimson", "indigo", "coral", "darkgreen", "darkblue",
    "darkred", "royalblue", "steelblue", "forestgreen", "darkorange",
}

_DATA_CACHE: dict[tuple[str, int, int], "ChromatogramData"] = {}
_CACHE_LOCK = threading.Lock()


@dataclass(frozen=True)
class ChromatogramData:
    x: list[float]
    y: list[float]
    x_kind: str
    x_label: str


def _clean_col_name(name: str) -> str:
    return name.strip().lower()


def _is_time_col(name: str) -> bool:
    return name in {"time", "retention time", "rt"} or "retention" in name


def _is_mass_charge_col(name: str) -> bool:
    compact = name.replace(" ", "").replace("_", "").replace("-", "").replace("/", "")
    return (
        name in {"mass/charge", "m/z", "mz"}
        or ("mass" in compact and "charge" in compact)
    )


def _infer_x_label(x_kind: str, column_name: str) -> str:
    if x_kind == "time":
        return "Retention time (min)"
    if x_kind == "mass_charge":
        return "Mass/Charge (m/z)"
    return column_name.strip() or "X"


def _split_row(line: str) -> list[str]:
    if "\t" in line:
        parts = [p.strip() for p in line.split("\t") if p.strip() != ""]
        if len(parts) >= 2:
            return parts
    return [p for p in SPLIT_RE.split(line.strip()) if p]


def read_chromatogram(path: Path) -> ChromatogramData:
    if not path.is_file():
        raise FileNotFoundError(f"File not found: {path}")

    stat = path.stat()
    key = (str(path.resolve()), stat.st_mtime_ns, stat.st_size)
    with _CACHE_LOCK:
        cached = _DATA_CACHE.get(key)
    if cached is not None:
        return cached

    try:
        raw_text = path.read_text(encoding="utf-8-sig")
    except UnicodeDecodeError:
        raw_text = path.read_text(encoding="cp932", errors="replace")

    x_idx = 0
    y_idx = 1
    x_kind = "other"
    x_col_name = "X"
    header_checked = False
    xs: list[float] = []
    ys: list[float] = []

    for raw in raw_text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        parts = _split_row(line)
        if len(parts) < 2:
            continue

        if not header_checked:
            header_checked = True
            try:
                float(parts[0])
                float(parts[1])
            except ValueError:
                cols_lower = [_clean_col_name(c) for c in parts]
                x_col_name = parts[0]
                for i, col in enumerate(cols_lower):
                    if _is_time_col(col):
                        x_idx = i
                        x_col_name = parts[i]
                        x_kind = "time"
                        break
                if x_kind == "other":
                    for i, col in enumerate(cols_lower):
                        if _is_mass_charge_col(col):
                            x_idx = i
                            x_col_name = parts[i]
                            x_kind = "mass_charge"
                            break
                if "intensity" in cols_lower:
                    y_idx = cols_lower.index("intensity")
                continue

        if max(x_idx, y_idx) >= len(parts):
            continue
        try:
            xv = float(parts[x_idx])
            yv = float(parts[y_idx])
        except ValueError:
            continue
        if math.isfinite(xv) and math.isfinite(yv):
            xs.append(xv)
            ys.append(yv)

    if len(xs) >= 2 and any(xs[i] > xs[i + 1] for i in range(len(xs) - 1)):
        pairs = sorted(zip(xs, ys), key=lambda p: p[0])
        xs = [p[0] for p in pairs]
        ys = [p[1] for p in pairs]

    data = ChromatogramData(
        x=xs,
        y=ys,
        x_kind=x_kind,
        x_label=_infer_x_label(x_kind, x_col_name),
    )
    with _CACHE_LOCK:
        if len(_DATA_CACHE) > 256:
            _DATA_CACHE.clear()
        _DATA_CACHE[key] = data
    return data


def normalize_trace(xs: list[float], ys: list[float], mode: str) -> list[float]:
    if mode == "none" or not ys:
        return ys
    if mode == "max":
        m = max(ys)
        return [v / m for v in ys] if math.isfinite(m) and m != 0.0 else ys
    if mode == "area":
        if len(xs) < 2:
            return ys
        area = sum(
            0.5 * (ys[i] + ys[i + 1]) * (xs[i + 1] - xs[i])
            for i in range(len(xs) - 1)
        )
        return [v / area for v in ys] if math.isfinite(area) and area != 0.0 else ys
    raise ValueError(f"Unknown normalize mode: {mode}")


def is_valid_color(color: str) -> bool:
    c = color.strip()
    if HEX_COLOR_RE.match(c):
        return True
    return c.lower() in NAMED_COLORS


def generate_distinct_colors(
    count: int,
    used_colors: set[str] | None = None,
    seed: int | None = None,
) -> list[str]:
    """Generate visually distinct random hex colors avoiding used_colors."""
    if count <= 0:
        return []
    avoid = {c.strip().lower() for c in (used_colors or set()) if c}
    rng = random.Random(seed)
    hue = rng.random()
    golden_ratio = 0.618033988749895
    colors: list[str] = []
    attempts = 0
    while len(colors) < count and attempts < count * 20 + 50:
        attempts += 1
        hue = (hue + golden_ratio) % 1.0
        sat = rng.uniform(0.64, 0.86)
        light = rng.uniform(0.35, 0.50)
        r, g, b = colorsys.hls_to_rgb(hue, light, sat)
        hex_color = f"#{int(round(r * 255)):02x}{int(round(g * 255)):02x}{int(round(b * 255)):02x}"
        if hex_color not in avoid:
            avoid.add(hex_color)
            colors.append(hex_color)
    return colors


def nice_ticks(vmin: float, vmax: float, target_count: int = 6) -> list[float]:
    span = vmax - vmin
    if span <= 0 or not math.isfinite(span):
        return [vmin]
    raw_step = span / max(2, target_count)
    exp = math.floor(math.log10(raw_step))
    mag = 10.0 ** exp
    frac = raw_step / mag
    if frac <= 1.0:
        nice_frac = 1.0
    elif frac <= 2.0:
        nice_frac = 2.0
    elif frac <= 2.5:
        nice_frac = 2.5
    elif frac <= 5.0:
        nice_frac = 5.0
    else:
        nice_frac = 10.0
    step = nice_frac * mag

    start = math.ceil((vmin - 1e-12 * span) / step) * step
    ticks: list[float] = []
    val = start
    guard = 0
    while val <= vmax + 1e-12 * span and guard < 100:
        if abs(val) < 1e-12 * step:
            val = 0.0
        ticks.append(val)
        val += step
        guard += 1
    return ticks or [vmin, vmax]


def format_tick(val: float) -> str:
    if abs(val) < 1e-12:
        return "0"
    if abs(val - round(val)) < 1e-9:
        return str(int(round(val)))
    return f"{val:.6g}"


def _is_trace_txt(path: Path) -> bool:
    name_cf = path.name.casefold()
    return (
        path.is_file()
        and name_cf != "list.txt"
        and not name_cf.endswith("-peak.txt")
    )


def resolve_folder_paths(raw_folder: str) -> tuple[Path, Path]:
    """Return (data_dir, default_svg_dir) from an experiment or data folder path."""
    if not raw_folder.strip():
        raise ValueError("フォルダパスを入力してください。")
    folder = Path(raw_folder.strip()).expanduser().resolve()
    if not folder.exists():
        raise FileNotFoundError(f"フォルダが見つかりません: {folder}")
    if folder.is_file():
        folder = folder.parent

    if folder.name.casefold() == "data":
        data_dir = folder
        svg_dir = folder.parent / "svg"
    elif (folder / "data").is_dir() and not any(
        _is_trace_txt(p) for p in folder.glob("*.txt")
    ):
        data_dir = folder / "data"
        svg_dir = folder / "svg"
    elif (folder / "data").is_dir() and any(
        _is_trace_txt(p) for p in (folder / "data").glob("*.txt")
    ):
        data_dir = folder / "data"
        svg_dir = folder / "svg"
    else:
        data_dir = folder
        svg_dir = folder / "svg"
    return data_dir, svg_dir


def parse_existing_list(list_path: Path) -> list[dict[str, str]]:
    if not list_path.is_file():
        return []
    try:
        text = list_path.read_text(encoding="utf-8-sig")
    except UnicodeDecodeError:
        text = list_path.read_text(encoding="cp932", errors="replace")

    entries: list[dict[str, str]] = []
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        fields = [part.strip() for part in raw.split("\t", 2)]
        file_part = fields[0]
        label_part = fields[1] if len(fields) > 1 else ""
        color_part = fields[2] if len(fields) > 2 else ""
        entries.append(
            {
                "file": Path(file_part).name,
                "label": label_part,
                "color": color_part if color_part and is_valid_color(color_part) else "",
            }
        )
    return entries


def scan_folder(raw_folder: str) -> dict[str, Any]:
    data_dir, svg_dir = resolve_folder_paths(raw_folder)
    txt_files = sorted(
        (p for p in data_dir.glob("*.txt") if _is_trace_txt(p)),
        key=lambda p: p.name.casefold(),
    )
    list_path = data_dir / "list.txt"
    existing_entries = parse_existing_list(list_path)

    file_names = {p.name for p in txt_files}
    file_names_lower = {p.name.casefold(): p.name for p in txt_files}
    ordered_items: list[dict[str, Any]] = []
    seen: set[str] = set()

    for entry in existing_entries:
        matched = file_names_lower.get(entry["file"].casefold())
        if matched and matched not in seen:
            seen.add(matched)
            stem = Path(matched).stem
            ordered_items.append(
                {
                    "file": matched,
                    "selected": True,
                    "label": entry["label"] or stem,
                    "color": entry["color"],
                }
            )

    for p in txt_files:
        if p.name not in seen:
            ordered_items.append(
                {
                    "file": p.name,
                    "selected": not bool(existing_entries),
                    "label": p.stem,
                    "color": "",
                }
            )

    return {
        "data_dir": str(data_dir),
        "svg_dir": str(svg_dir),
        "has_list_txt": list_path.is_file(),
        "file_count": len(file_names),
        "items": ordered_items,
    }


def render_svg(payload: dict[str, Any]) -> dict[str, Any]:
    data_dir_raw = str(payload.get("data_dir", "")).strip()
    if not data_dir_raw:
        raise ValueError("data フォルダが指定されていません。")
    data_dir = Path(data_dir_raw).expanduser().resolve()
    if not data_dir.is_dir():
        raise FileNotFoundError(f"フォルダが見つかりません: {data_dir}")

    raw_items = payload.get("items") or []
    selected = [item for item in raw_items if item.get("selected")]
    if not selected:
        raise ValueError("描画するファイルが 1 つも選択されていません。")

    overlay_mode = str(payload.get("overlay_mode", "group"))
    if overlay_mode not in {"none", "all", "group"}:
        raise ValueError(f"Invalid overlay_mode: {overlay_mode}")

    single_trace_black = bool(payload.get("single_trace_black", False))
    show_legend = bool(payload.get("show_legend", True))
    normalize = str(payload.get("normalize", "none"))
    linewidth = float(payload.get("linewidth", 2.0))
    decimate = max(1, int(payload.get("decimate", 1)))
    fig_width_in = max(3.0, min(30.0, float(payload.get("figwidth", 9.0))))
    row_height_in = max(0.5, min(10.0, float(payload.get("rowheight", 1.2))))
    xlabel_override = str(payload.get("xlabel") or "").strip() or None
    all_overlay_label = str(payload.get("all_overlay_label") or "").strip() or "Overlay"

    def parse_opt_float(key: str) -> float | None:
        val = payload.get(key)
        if val is None or str(val).strip() == "":
            return None
        return float(val)

    xmin = parse_opt_float("xmin")
    xmax = parse_opt_float("xmax")
    color_seed_raw = payload.get("color_seed")
    color_seed = int(color_seed_raw) if color_seed_raw is not None else None

    loaded: list[tuple[dict[str, Any], ChromatogramData]] = []
    x_kinds: list[str] = []
    x_labels: list[str] = []
    data_xmin: float | None = None
    data_xmax: float | None = None

    for item in selected:
        fname = str(item.get("file", "")).strip()
        if not fname:
            continue
        p = Path(fname)
        if not p.is_absolute():
            p = data_dir / p
        chrom = read_chromatogram(p)
        loaded.append((item, chrom))
        if chrom.x_kind != "other":
            x_kinds.append(chrom.x_kind)
            x_labels.append(chrom.x_label)
        if chrom.x:
            lo, hi = chrom.x[0], chrom.x[-1]
            data_xmin = lo if data_xmin is None else min(data_xmin, lo)
            data_xmax = hi if data_xmax is None else max(data_xmax, hi)

    if not loaded:
        raise ValueError("有効なファイルがありません。")

    known_kinds = sorted(set(x_kinds))
    if "time" in known_kinds and "mass_charge" in known_kinds:
        raise ValueError("Time 列のファイルと Mass/Charge 列のファイルは混在できません。")
    if data_xmin is None or data_xmax is None:
        raise ValueError("数値データが見つかりませんでした。")

    x_kind = known_kinds[0] if known_kinds else "other"
    plot_xmin = xmin if xmin is not None else (0.0 if x_kind == "time" else data_xmin)
    plot_xmax = xmax if xmax is not None else (10.0 if x_kind == "time" else data_xmax)
    if plot_xmax <= plot_xmin:
        raise ValueError(f"X 範囲が不正です: {plot_xmin:g} ～ {plot_xmax:g}")

    xlabel = xlabel_override or (x_labels[0] if x_labels else "X")

    # Group traces according to overlay_mode while preserving list order.
    groups: dict[str, list[tuple[dict[str, Any], ChromatogramData]]] = {}
    group_display_labels: dict[str, str] = {}

    if overlay_mode == "none":
        for idx, (item, chrom) in enumerate(loaded):
            key = f"__row_{idx}"
            label = str(item.get("label") or "").strip() or Path(item["file"]).stem
            groups[key] = [(item, chrom)]
            group_display_labels[key] = label
    elif overlay_mode == "all":
        groups["__all"] = list(loaded)
        group_display_labels["__all"] = all_overlay_label
    else:  # group by label
        for item, chrom in loaded:
            label = str(item.get("label") or "").strip() or Path(item["file"]).stem
            groups.setdefault(label, []).append((item, chrom))
            group_display_labels[label] = label

    # Resolve colors: keep explicit colors, assign random distinct colors to unspecified ones.
    used_colors: set[str] = set()
    missing_slots = 0
    for key, traces in groups.items():
        for item, _ in traces:
            explicit = str(item.get("color") or "").strip()
            if explicit:
                if not is_valid_color(explicit):
                    raise ValueError(f"無効な色指定です: {explicit} ({item.get('file')})")
                used_colors.add(explicit.lower())
            elif not (single_trace_black and len(traces) == 1):
                missing_slots += 1

    auto_palette = iter(
        generate_distinct_colors(missing_slots, used_colors=used_colors, seed=color_seed)
    )

    resolved_colors: dict[str, str] = {}
    processed: dict[str, list[tuple[str, str, list[float], list[float]]]] = {}
    global_ymin = 0.0
    global_ymax = 0.0
    any_points = False

    for key, traces in groups.items():
        row_data = []
        for item, chrom in traces:
            explicit = str(item.get("color") or "").strip()
            if explicit:
                color = explicit
            elif single_trace_black and len(traces) == 1:
                color = "#000000"
            else:
                color = next(auto_palette)
            fname = str(item["file"])
            resolved_colors[fname] = color

            xs: list[float] = []
            ys: list[float] = []
            for x_val, y_val in zip(chrom.x, chrom.y):
                if plot_xmin <= x_val <= plot_xmax:
                    xs.append(x_val)
                    ys.append(y_val)
            if decimate > 1:
                xs = xs[::decimate]
                ys = ys[::decimate]
            ys = normalize_trace(xs, ys, normalize)
            if ys:
                any_points = True
                ymin_t = min(ys)
                ymax_t = max(ys)
                if math.isfinite(ymin_t):
                    global_ymin = min(global_ymin, ymin_t)
                if math.isfinite(ymax_t):
                    global_ymax = max(global_ymax, ymax_t)
            trace_name = Path(fname).stem
            row_data.append((trace_name, color, xs, ys))
        processed[key] = row_data

    if not any_points:
        raise ValueError(
            f"指定範囲 ({plot_xmin:g} ～ {plot_xmax:g}) にデータ点がありません。"
        )

    ymin = global_ymin * 1.02 if global_ymin < 0 else 0.0
    ymax = global_ymax * 1.02 if global_ymax > 0 else 1.0
    if not math.isfinite(ymax) or ymax <= ymin:
        ymax = ymin + 1.0

    # --- Build clean, editable SVG matching plot_chrom-sum.py styling ---
    px_per_in = 72.0  # 1 pt = 1/72 in (standard editable vector scale)
    plot_w = fig_width_in * px_per_in
    row_h = row_height_in * px_per_in
    row_gap = row_h * 0.15

    n_rows = len(groups)
    max_label_chars = max(len(lbl) for lbl in group_display_labels.values())
    pad_left = 18.0
    pad_top = 16.0
    pad_right = max(120.0, min(320.0, max_label_chars * 10.5 + 32.0))
    axis_offset = 6.0
    pad_bottom = 66.0

    total_plot_h = n_rows * row_h + max(0, n_rows - 1) * row_gap
    total_w = pad_left + plot_w + pad_right
    total_h = pad_top + total_plot_h + pad_bottom

    x_span = plot_xmax - plot_xmin
    y_span = ymax - ymin

    def map_x(xv: float) -> float:
        return pad_left + ((xv - plot_xmin) / x_span) * plot_w

    svg_parts: list[str] = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        (
            f'<svg xmlns="http://www.w3.org/2000/svg" '
            f'width="{total_w:.2f}pt" height="{total_h:.2f}pt" '
            f'viewBox="0 0 {total_w:.2f} {total_h:.2f}">'
        ),
        "  <defs>",
        "    <style>",
        '      .chrom-label { font-family: "DejaVu Sans", "Segoe UI", Arial, sans-serif; font-size: 16px; fill: #000000; }',
        '      .axis-tick { font-family: "DejaVu Sans", "Segoe UI", Arial, sans-serif; font-size: 16px; fill: #000000; }',
        '      .axis-title { font-family: "DejaVu Sans", "Segoe UI", Arial, sans-serif; font-size: 18px; fill: #000000; }',
        '      .legend-text { font-family: "DejaVu Sans", "Segoe UI", Arial, sans-serif; font-size: 11px; fill: #222222; }',
        "    </style>",
        "  </defs>",
    ]

    group_keys = list(groups.keys())
    for row_idx, key in enumerate(group_keys):
        row_top = pad_top + row_idx * (row_h + row_gap)
        row_bottom = row_top + row_h
        display_label = group_display_labels[key]
        traces = processed[key]

        def map_y(yv: float, top: float = row_top, bottom: float = row_bottom) -> float:
            clamped = max(ymin, min(ymax, yv))
            return bottom - ((clamped - ymin) / y_span) * (bottom - top)

        svg_parts.append(f'  <g id="row-{row_idx + 1}" data-label="{escape(display_label)}">')

        for trace_name, color, xs, ys in traces:
            if not xs:
                continue
            pts = " ".join(f"{map_x(xv):.2f},{map_y(yv):.2f}" for xv, yv in zip(xs, ys))
            svg_parts.append(
                f'    <polyline fill="none" stroke="{escape(color)}" '
                f'stroke-width="{linewidth:g}" stroke-linejoin="round" '
                f'stroke-linecap="round" points="{pts}" data-trace="{escape(trace_name)}" />'
            )

        # Label near baseline on the right (matching plot_chrom-sum.py)
        label_x = pad_left + plot_w + 8.0
        label_y = map_y(ymin + 0.02 * y_span)
        svg_parts.append(
            f'    <text class="chrom-label" x="{label_x:.2f}" y="{label_y:.2f}" '
            f'text-anchor="start" dominant-baseline="auto">{escape(display_label)}</text>'
        )

        # Compact inline legend for overlaid rows
        if show_legend and len(traces) > 1:
            leg_x = pad_left + plot_w - 6.0
            for t_idx, (trace_name, color, _, _) in enumerate(traces):
                ly = row_top + 12.0 + t_idx * 14.0
                if ly > row_bottom - 4.0:
                    break
                svg_parts.append(
                    f'    <line x1="{leg_x - 22.0:.2f}" y1="{ly - 3.5:.2f}" '
                    f'x2="{leg_x - 6.0:.2f}" y2="{ly - 3.5:.2f}" '
                    f'stroke="{escape(color)}" stroke-width="{max(1.8, linewidth):g}" '
                    f'stroke-linecap="round" />'
                )
                svg_parts.append(
                    f'    <text class="legend-text" x="{leg_x - 26.0:.2f}" y="{ly:.2f}" '
                    f'text-anchor="end">{escape(trace_name)}</text>'
                )

        svg_parts.append("  </g>")

    # Bottom X-axis (outward offset by 6pt, matching plot_chrom-sum.py)
    axis_y = pad_top + total_plot_h + axis_offset
    svg_parts.append('  <g id="x-axis">')
    svg_parts.append(
        f'    <line x1="{pad_left:.2f}" y1="{axis_y:.2f}" '
        f'x2="{pad_left + plot_w:.2f}" y2="{axis_y:.2f}" '
        f'stroke="#000000" stroke-width="1.2" />'
    )
    for tick in nice_ticks(plot_xmin, plot_xmax):
        tx = map_x(tick)
        svg_parts.append(
            f'    <line x1="{tx:.2f}" y1="{axis_y:.2f}" '
            f'x2="{tx:.2f}" y2="{axis_y + 5.0:.2f}" '
            f'stroke="#000000" stroke-width="1.2" />'
        )
        svg_parts.append(
            f'    <text class="axis-tick" x="{tx:.2f}" y="{axis_y + 23.0:.2f}" '
            f'text-anchor="middle">{escape(format_tick(tick))}</text>'
        )
    svg_parts.append(
        f'    <text class="axis-title" x="{pad_left + plot_w / 2.0:.2f}" '
        f'y="{axis_y + 50.0:.2f}" text-anchor="middle">{escape(xlabel)}</text>'
    )
    svg_parts.append("  </g>")
    svg_parts.append("</svg>\n")

    return {
        "svg": "\n".join(svg_parts),
        "resolved_colors": resolved_colors,
        "row_count": n_rows,
        "trace_count": len(loaded),
        "xmin": plot_xmin,
        "xmax": plot_xmax,
        "xlabel": xlabel,
    }


def save_svg_file(payload: dict[str, Any]) -> dict[str, Any]:
    rendered = render_svg(payload)
    svg_dir_raw = str(payload.get("svg_dir", "")).strip()
    if not svg_dir_raw:
        _, default_svg = resolve_folder_paths(str(payload.get("data_dir", "")))
        svg_dir = default_svg
    else:
        svg_dir = Path(svg_dir_raw).expanduser().resolve()

    outname = str(payload.get("outname", "")).strip() or "chromatogram-sum"
    if outname.lower().endswith(".svg"):
        outname = outname[:-4]
    outname = re.sub(r'[<>:"/\\|?*]+', "_", outname).strip() or "chromatogram-sum"

    svg_dir.mkdir(parents=True, exist_ok=True)
    out_path = svg_dir / f"{outname}.svg"
    with tempfile.NamedTemporaryFile(
        mode="w",
        encoding="utf-8",
        newline="\n",
        dir=svg_dir,
        prefix=out_path.name + ".",
        suffix=".tmp",
        delete=False,
    ) as handle:
        temp_path = Path(handle.name)
        handle.write(rendered["svg"])
    os.replace(temp_path, out_path)

    return {
        "saved_path": str(out_path),
        "resolved_colors": rendered["resolved_colors"],
    }


def save_list_txt(payload: dict[str, Any]) -> dict[str, Any]:
    data_dir = Path(str(payload.get("data_dir", "")).strip()).expanduser().resolve()
    if not data_dir.is_dir():
        raise FileNotFoundError(f"フォルダが見つかりません: {data_dir}")

    raw_items = payload.get("items") or []
    selected = [item for item in raw_items if item.get("selected")]
    if not selected:
        raise ValueError("list.txt に書き出すファイルが選択されていません。")

    resolved_colors = payload.get("resolved_colors") or {}
    list_name = str(payload.get("list_name", "")).strip() or "list.txt"
    if not list_name.lower().endswith(".txt"):
        list_name += ".txt"
    list_name = re.sub(r'[<>:"/\\|?*]+', "_", list_name)
    out_path = data_dir / list_name

    overlay_mode = str(payload.get("overlay_mode", "group"))
    all_overlay_label = str(payload.get("all_overlay_label") or "").strip() or "Overlay"

    lines: list[str] = []
    for item in selected:
        fname = str(item["file"]).strip()
        if overlay_mode == "all":
            label = all_overlay_label
        else:
            label = str(item.get("label") or "").strip() or Path(fname).stem
        color = str(item.get("color") or "").strip() or str(resolved_colors.get(fname, "")).strip()
        if color:
            lines.append(f"{fname}\t{label}\t{color}")
        elif label != Path(fname).stem:
            lines.append(f"{fname}\t{label}")
        else:
            lines.append(fname)

    with tempfile.NamedTemporaryFile(
        mode="w",
        encoding="utf-8",
        newline="\r\n",
        dir=data_dir,
        prefix=out_path.name + ".",
        suffix=".tmp",
        delete=False,
    ) as handle:
        temp_path = Path(handle.name)
        for line in lines:
            handle.write(f"{line}\n")
    os.replace(temp_path, out_path)
    return {"saved_path": str(out_path), "count": len(lines)}


def pick_folder_dialog(initial_dir: str = "") -> str:
    """Open native Windows folder picker dialog."""
    import tkinter as tk
    from tkinter import filedialog

    root = tk.Tk()
    root.withdraw()
    try:
        root.attributes("-topmost", True)
    except Exception:
        pass
    init = initial_dir if initial_dir and Path(initial_dir).is_dir() else None
    chosen = filedialog.askdirectory(
        title="実験フォルダまたは data フォルダを選択",
        initialdir=init,
    )
    root.destroy()
    return chosen or ""


def make_handler(initial_folder: str) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:
            # Keep terminal output quiet unless needed.
            return

        def _send_json(self, data: dict[str, Any], status: int = HTTPStatus.OK) -> None:
            body = json.dumps(data, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def _read_json(self) -> dict[str, Any]:
            length = int(self.headers.get("Content-Length", "0"))
            raw = self.rfile.read(length) if length > 0 else b"{}"
            return json.loads(raw.decode("utf-8"))

        def do_GET(self) -> None:
            parsed = urlparse(self.path)
            if parsed.path in {"/", "/index.html"}:
                if not HTML_PATH.is_file():
                    self._send_json({"error": f"UI file missing: {HTML_PATH}"}, 500)
                    return
                body = HTML_PATH.read_bytes()
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(body)
                return

            if parsed.path == "/api/config":
                self._send_json({"initial_folder": initial_folder})
                return

            self._send_json({"error": "Not found"}, HTTPStatus.NOT_FOUND)

        def do_POST(self) -> None:
            parsed = urlparse(self.path)
            try:
                payload = self._read_json()
                if parsed.path == "/api/scan":
                    result = scan_folder(str(payload.get("folder", "")))
                elif parsed.path == "/api/browse":
                    folder = pick_folder_dialog(str(payload.get("initial_dir", "")))
                    result = {"folder": folder}
                elif parsed.path == "/api/preview":
                    result = render_svg(payload)
                elif parsed.path == "/api/save-svg":
                    result = save_svg_file(payload)
                elif parsed.path == "/api/save-list":
                    result = save_list_txt(payload)
                else:
                    self._send_json({"error": "Not found"}, HTTPStatus.NOT_FOUND)
                    return
                self._send_json(result)
            except (FileNotFoundError, ValueError) as exc:
                self._send_json({"error": str(exc)}, HTTPStatus.BAD_REQUEST)
            except Exception as exc:
                self._send_json({"error": f"Internal error: {exc}"}, HTTPStatus.INTERNAL_SERVER_ERROR)

    return Handler


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Start local web UI for chromatogram selection, preview, and SVG export."
    )
    parser.add_argument(
        "folder",
        nargs="?",
        default="",
        help="Optional initial experiment or data folder to load on startup",
    )
    parser.add_argument("--host", default="127.0.0.1", help="Bind host (default: 127.0.0.1)")
    parser.add_argument("--port", type=int, default=0, help="Port number (default: auto free port)")
    parser.add_argument("--no-browser", action="store_true", help="Do not open browser automatically")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    initial_folder = ""
    if args.folder:
        initial_folder = str(Path(args.folder).expanduser().resolve())

    server = ThreadingHTTPServer((args.host, args.port), make_handler(initial_folder))
    host, port = server.server_address
    url = f"http://{host}:{port}/"
    print(f"Chromatogram UI running at: {url}", flush=True)
    print("Press Ctrl+C to stop.", flush=True)
    if not args.no_browser:
        threading.Timer(0.3, lambda: webbrowser.open(url)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopped.")
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
