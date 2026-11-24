#!/usr/bin/env python
"""Plot chromatograms grouped by their labels, overlaying traces per label."""

from __future__ import annotations

import argparse
import colorsys
import importlib.util
import random
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import List, Optional, Tuple

import matplotlib.pyplot as plt
from matplotlib.colors import is_color_like, to_hex
import numpy as np


BASE_SCRIPT = Path(__file__).resolve().parent / "plot_chrom.py"
_spec = importlib.util.spec_from_file_location("plot_chrom_base", BASE_SCRIPT)
if _spec is None or _spec.loader is None:
    raise RuntimeError(f"Could not load shared plotting code: {BASE_SCRIPT}")
base = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = base
_spec.loader.exec_module(base)


@dataclass(frozen=True)
class TraceSpec:
    path: Path
    label: str
    color: Optional[str] = None


def read_list_file(list_path: Path, data_dir: Path) -> List[TraceSpec]:
    if not list_path.exists():
        raise FileNotFoundError(f"List file not found: {list_path}")

    try:
        text = list_path.read_text(encoding="utf-8-sig")
    except UnicodeDecodeError:
        text = list_path.read_text(encoding="cp932")

    specs: List[TraceSpec] = []
    for line_number, raw in enumerate(text.splitlines(), start=1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        fields = [part.strip() for part in raw.split("\t", 2)]
        file_part = fields[0]
        label_part = fields[1] if len(fields) > 1 else ""
        color = fields[2] if len(fields) > 2 and fields[2] else None

        path = Path(file_part)
        if not path.is_absolute():
            path = data_dir / path
        label = label_part or path.stem

        if color is not None and not is_color_like(color):
            raise ValueError(
                f"Invalid color code on list.txt line {line_number}: {color}"
            )
        specs.append(TraceSpec(path=path, label=label, color=color))

    if not specs:
        raise SystemExit(f"No entries found in list file: {list_path}")
    return specs


def generate_distinct_colors(count: int, used_colors: set[str] | None = None) -> List[str]:
    """Generate visually distinct random hex colors avoiding used_colors."""
    if count <= 0:
        return []
    avoid = {c.lower() for c in (used_colors or set())}
    rng = random.Random()
    hue = rng.random()
    golden_ratio = 0.618033988749895
    colors: List[str] = []
    attempts = 0
    while len(colors) < count and attempts < count * 20 + 50:
        attempts += 1
        hue = (hue + golden_ratio) % 1.0
        sat = rng.uniform(0.62, 0.85)
        light = rng.uniform(0.36, 0.52)
        r, g, b = colorsys.hls_to_rgb(hue, light, sat)
        hex_color = f"#{int(round(r * 255)):02x}{int(round(g * 255)):02x}{int(round(b * 255)):02x}"
        if hex_color not in avoid:
            avoid.add(hex_color)
            colors.append(hex_color)
    return colors


def plot_grouped(
    specs: List[TraceSpec],
    xmin: Optional[float],
    xmax: Optional[float],
    normalize: str,
    linewidth: float,
    decimate: int,
    fig_width_in: float,
    row_height_in: float,
    xlabel: Optional[str],
    out_path_svg: Path,
    out_path_png: Optional[Path] = None,
    dpi: int = 300,
) -> None:
    loaded = []
    x_kinds = []
    x_labels = []
    data_xmin = data_xmax = None

    for item in specs:
        x, y, x_kind, x_label = base.read_chromatogram(item.path)
        loaded.append((item, x, y))
        if x_kind != "other":
            x_kinds.append(x_kind)
            x_labels.append(x_label)
        finite_x = x[np.isfinite(x)]
        if finite_x.size:
            lo, hi = float(np.min(finite_x)), float(np.max(finite_x))
            data_xmin = lo if data_xmin is None else min(data_xmin, lo)
            data_xmax = hi if data_xmax is None else max(data_xmax, hi)

    known_kinds = sorted(set(x_kinds))
    if "time" in known_kinds and "mass_charge" in known_kinds:
        raise ValueError("Cannot mix Time and Mass/Charge files in one plot.")
    if data_xmin is None or data_xmax is None:
        raise ValueError("No numeric x values found in the input files.")

    x_kind = known_kinds[0] if known_kinds else "other"
    plot_xmin = xmin if xmin is not None else (0.0 if x_kind == "time" else data_xmin)
    plot_xmax = xmax if xmax is not None else (10.0 if x_kind == "time" else data_xmax)
    if plot_xmax <= plot_xmin:
        raise ValueError(f"xmax must be greater than xmin: {plot_xmin} to {plot_xmax}")
    if xlabel is None:
        xlabel = x_labels[0] if x_labels else "X"

    # Preserve the first-seen order of labels in list.txt.
    groups = {}
    for item, x, y in loaded:
        groups.setdefault(item.label, []).append((item, x, y))

    # Assign random distinct colors for any traces without an explicit color.
    used_colors: set[str] = set()
    missing_count = 0
    for traces in groups.values():
        for item, _, _ in traces:
            if item.color is not None:
                used_colors.add(to_hex(item.color).lower())
            else:
                missing_count += 1
    auto_colors = iter(generate_distinct_colors(missing_count, used_colors))
    for label, traces in groups.items():
        resolved_traces = []
        for item, x, y in traces:
            color = item.color if item.color is not None else next(auto_colors)
            resolved_traces.append((TraceSpec(path=item.path, label=item.label, color=color), x, y))
        groups[label] = resolved_traces

    processed = {}
    global_ymin = 0.0
    global_ymax = 0.0
    any_points = False
    for label, traces in groups.items():
        group_data = []
        for item, x, y in traces:
            mask = (x >= plot_xmin) & (x <= plot_xmax)
            x, y = x[mask], y[mask]
            if decimate > 1:
                x, y = x[::decimate], y[::decimate]
            y = base.normalize_trace(x, y, normalize)
            if y.size:
                any_points = True
                ymin, ymax = float(np.nanmin(y)), float(np.nanmax(y))
                if np.isfinite(ymin):
                    global_ymin = min(global_ymin, ymin)
                if np.isfinite(ymax):
                    global_ymax = max(global_ymax, ymax)
            group_data.append((item, x, y))
        processed[label] = group_data

    if not any_points:
        raise ValueError(f"No data points found in x range {plot_xmin:g} to {plot_xmax:g}.")

    ymin = global_ymin * 1.02 if global_ymin < 0 else 0.0
    ymax = global_ymax * 1.02 if global_ymax > 0 else 1.0
    if not np.isfinite(ymax) or ymax <= ymin:
        ymax = ymin + 1.0
    label_y = ymin + 0.02 * (ymax - ymin)

    labels = list(groups)
    fig, axes = plt.subplots(
        nrows=len(labels), ncols=1, sharex=True,
        figsize=(fig_width_in, max(1.5, len(labels) * row_height_in)),
        constrained_layout=False,
    )
    if len(labels) == 1:
        axes = [axes]

    for row, label in enumerate(labels):
        ax = axes[row]
        for item, x, y in processed[label]:
            ax.plot(x, y, linewidth=linewidth, color=item.color or "black")
        ax.set_ylim(ymin, ymax)
        ax.set_xlim(plot_xmin, plot_xmax)
        ax.set_yticks([])
        for side in ("left", "right", "top"):
            ax.spines[side].set_visible(False)
        ax.text(
            1.01, label_y, label, transform=ax.get_yaxis_transform(),
            va="bottom", ha="left", fontsize=16,
        )
        if row < len(labels) - 1:
            ax.tick_params(axis="x", which="both", bottom=False, labelbottom=False, labelsize=16)
            ax.spines["bottom"].set_visible(False)
        else:
            ax.tick_params(axis="x", which="both", bottom=True, labelbottom=True, labelsize=16, pad=6)
            ax.spines["bottom"].set_position(("outward", 6))

    axes[-1].set_xlabel(xlabel, fontsize=18)
    fig.subplots_adjust(hspace=0.15)
    fig.patch.set_facecolor("none")
    fig.patch.set_alpha(0)
    for ax in axes:
        ax.set_facecolor("none")
        ax.patch.set_alpha(0)

    out_path_svg.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(out_path_svg, format="svg", bbox_inches="tight")
    if out_path_png is not None:
        fig.savefig(out_path_png, format="png", dpi=dpi, bbox_inches="tight")
    plt.close(fig)


def main() -> None:
    ap = argparse.ArgumentParser(
        description="Plot chromatograms with traces grouped and overlaid by list label."
    )
    ap.add_argument(
        "target",
        nargs="?",
        type=Path,
        default=None,
        help="Experiment folder, data folder, or list.txt path",
    )
    ap.add_argument(
        "--output-dir",
        "-o",
        type=Path,
        default=None,
        help="Output folder (default: <experiment>\\svg)",
    )
    ap.add_argument("--list", default=None, help="List file path (default: <data_dir>\\list.txt)")
    ap.add_argument("--root", default=None, help="Legacy project root for --user/--run")
    ap.add_argument("--user", default=None, help="Legacy user name under data/ and result/ (default: hori)")
    ap.add_argument("--run", default=None, help="Legacy run folder name under data/{user}/ and result/{user}/")
    ap.add_argument("--tmin", "--xmin", dest="xmin", type=float, default=None, help="X-axis minimum")
    ap.add_argument("--tmax", "--xmax", dest="xmax", type=float, default=None, help="X-axis maximum")
    ap.add_argument("--normalize", choices=["none", "max", "area"], default="none")
    ap.add_argument("--linewidth", type=float, default=2.0)
    ap.add_argument("--decimate", type=int, default=1)
    ap.add_argument("--figwidth", type=float, default=9.0)
    ap.add_argument("--rowheight", type=float, default=1.2)
    ap.add_argument("--xlabel", default=None)
    ap.add_argument("--outname", default="chromatogram-sum")
    ap.add_argument("--png", action="store_true", help="Also save PNG for quick viewing")
    args = ap.parse_args()

    try:
        data_dir, list_path, out_dir = base.resolve_io_paths(
            target=args.target,
            list_arg=args.list,
            output_dir=args.output_dir,
            root_arg=args.root,
            user=args.user,
            run=args.run,
            script_path=Path(__file__),
            default_user="hori",
        )
        out_svg = out_dir / f"{args.outname}.svg"
        out_png = out_dir / f"{args.outname}.png" if args.png else None

        specs = read_list_file(list_path, data_dir)
        plot_grouped(
            specs, args.xmin, args.xmax, args.normalize, args.linewidth,
            args.decimate, args.figwidth, args.rowheight, args.xlabel,
            out_svg, out_png,
        )
    except (FileNotFoundError, ValueError) as exc:
        raise SystemExit(f"Error: {exc}") from None
    print(f"Saved: {out_svg}")
    if out_png:
        print(f"Saved: {out_png}")


if __name__ == "__main__":
    main()
