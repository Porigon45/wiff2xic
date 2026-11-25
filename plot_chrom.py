#!/usr/bin/env python
r"""
plot_chrom.py

Read multiple LC(-MS) chromatogram text files (Time/Intensity or
Mass/Charge/Intensity columns) and create a stacked figure (one trace per row),
with labels on the right.
Outputs SVG (editable) by default.

Designed for experiment folders laid out as:
  <experiment>\data\   (input *.txt and list.txt)
  <experiment>\svg\    (output *.svg / *.png)

Examples:
  py plot_chrom.py "D:\LCMS\261023" --tmin 0 --tmax 10
  py plot_chrom.py "D:\LCMS\261023\data\list.txt" --tmin 0 --tmax 10

Legacy layout (--user / --run) is also supported:
  py plot_chrom.py --user noguchi --run A1_hetexp --list data/noguchi/A1_hetexp/list.txt --tmin 3 --tmax 25

List file format (one per line):
  A1_albus_WT.txt
  A1_albus_neo.txt
  A1_albus_bre.txt

Optional label override:
  A1_albus_WT.txt<TAB>WT
Lines starting with # are ignored.
"""

from __future__ import annotations

import argparse
import os
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import List, Optional, Tuple

import numpy as np
import pandas as pd
import matplotlib.pyplot as plt
from matplotlib.ticker import AutoMinorLocator, FuncFormatter


@dataclass(frozen=True)
class TraceSpec:
    path: Path
    label: str


@dataclass(frozen=True)
class TraceData:
    spec: TraceSpec
    x: np.ndarray
    y: np.ndarray
    x_kind: str
    x_label: str


def project_root(script_path: Path) -> Path:
    # script/plot_chrom.py -> project root is parent of "script"
    return script_path.resolve().parent.parent


def _default_svg_dir(data_dir: Path) -> Path:
    if data_dir.name.casefold() == "data":
        return data_dir.parent / "svg"
    return data_dir / "svg"


def default_config_dir(data_dir: Path) -> Path:
    if data_dir.name.casefold() == "data":
        return data_dir.parent / "config"
    return data_dir / "config"


def _resolve_data_dir_from_list(list_path: Path) -> Path:
    parent = list_path.parent
    if parent.name.casefold() == "config" and (parent.parent / "data").is_dir():
        return parent.parent / "data"
    return parent


def discover_trace_specs(data_dir: Path) -> List[TraceSpec]:
    if not data_dir.is_dir():
        raise FileNotFoundError(f"Data directory not found: {data_dir}")
    txt_files = sorted(
        (
            p
            for p in data_dir.glob("*.txt")
            if p.is_file() and p.name.casefold() != "list.txt"
        ),
        key=lambda p: p.name.casefold(),
    )
    if not txt_files:
        raise FileNotFoundError(f"No .txt files found in: {data_dir}")
    return [TraceSpec(path=p, label=p.stem) for p in txt_files]


def write_config_list(
    config_dir: Path,
    outname: str,
    entries: List[Tuple[Path, str, Optional[str]]],
) -> Path:
    config_dir.mkdir(parents=True, exist_ok=True)
    list_path = config_dir / f"{outname}-list.txt"
    with tempfile.NamedTemporaryFile(
        mode="w",
        encoding="utf-8",
        newline="\r\n",
        dir=config_dir,
        prefix=list_path.name + ".",
        suffix=".tmp",
        delete=False,
    ) as handle:
        temp_path = Path(handle.name)
        for path, label, color in entries:
            fname = path.name
            if color:
                handle.write(f"{fname}\t{label}\t{color}\n")
            elif label != path.stem:
                handle.write(f"{fname}\t{label}\n")
            else:
                handle.write(f"{fname}\n")
    os.replace(temp_path, list_path)
    return list_path


def resolve_io_paths(
    target: Optional[Path],
    list_arg: Optional[str],
    output_dir: Optional[Path],
    root_arg: Optional[str],
    user: Optional[str],
    run: Optional[str],
    script_path: Path,
    default_user: Optional[str] = None,
    outname: Optional[str] = None,
) -> Tuple[Path, Optional[Path], Path]:
    """Resolve (data_dir, list_path, out_dir) from CLI arguments."""
    explicit_out = output_dir.expanduser().resolve() if output_dir else None

    if target is not None:
        resolved = target.expanduser().resolve()
        if not resolved.exists():
            raise FileNotFoundError(f"Path not found: {resolved}")

        if resolved.is_file():
            if list_arg:
                raise ValueError("Cannot specify --list when target is already a list file.")
            list_path = resolved
            data_dir = _resolve_data_dir_from_list(list_path)
            out_dir = explicit_out or _default_svg_dir(data_dir)
            return data_dir, list_path, out_dir

        if (resolved / "list.txt").is_file() or resolved.name.casefold() == "data":
            data_dir = resolved
        elif (resolved / "data").is_dir():
            data_dir = resolved / "data"
        else:
            data_dir = resolved

        config_dir = default_config_dir(data_dir)
        if list_arg:
            candidate = Path(list_arg).expanduser()
            if candidate.is_absolute():
                list_path: Optional[Path] = candidate.resolve()
            elif (config_dir / candidate).is_file():
                list_path = (config_dir / candidate).resolve()
            elif (data_dir / candidate).is_file():
                list_path = (data_dir / candidate).resolve()
            elif (resolved / candidate).is_file():
                list_path = (resolved / candidate).resolve()
            elif candidate.is_file():
                list_path = candidate.resolve()
            else:
                list_path = (config_dir / candidate).resolve()
        else:
            config_candidate = (config_dir / f"{outname}-list.txt") if outname else None
            legacy_candidate = data_dir / "list.txt"
            if config_candidate is not None and config_candidate.is_file():
                list_path = config_candidate
            elif legacy_candidate.is_file():
                list_path = legacy_candidate
            else:
                list_path = None

        out_dir = explicit_out or _default_svg_dir(data_dir)
        return data_dir, list_path, out_dir

    if run:
        resolved_user = user or default_user
        if not resolved_user:
            raise ValueError("--user is required when using --run.")
        root = Path(root_arg).expanduser().resolve() if root_arg else project_root(script_path)
        data_dir = root / "data" / resolved_user / run
        out_dir = explicit_out or (root / "result" / resolved_user / run)
        if list_arg:
            candidate = Path(list_arg).expanduser()
            list_path = candidate.resolve() if candidate.is_absolute() else (root / candidate).resolve()
        else:
            list_path = data_dir / "list.txt"
        return data_dir, list_path, out_dir

    if list_arg:
        list_path = Path(list_arg).expanduser().resolve()
        data_dir = _resolve_data_dir_from_list(list_path)
        out_dir = explicit_out or _default_svg_dir(data_dir)
        return data_dir, list_path, out_dir

    raise ValueError("Specify an experiment folder, data folder, or list.txt path.")


def read_list_file(list_path: Path, data_dir: Path) -> List[TraceSpec]:
    if not list_path.exists():
        raise FileNotFoundError(f"List file not found: {list_path}")

    specs: List[TraceSpec] = []

    # Windows だと list.txt が cp932 のこともあるので、UTF-8 → cp932 の順で試す
    try:
        text = list_path.read_text(encoding="utf-8-sig")
    except UnicodeDecodeError:
        text = list_path.read_text(encoding="cp932")

    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue

        # "file<TAB>label" を許可
        if "\t" in line:
            file_part, label_part = line.split("\t", 1)
            file_part = file_part.strip()
            label_part = label_part.strip()
        else:
            file_part, label_part = line, ""

        p = Path(file_part)
        if not p.is_absolute():
            p = data_dir / p

        label = label_part if label_part else p.stem
        specs.append(TraceSpec(path=p, label=label))

    if not specs:
        raise SystemExit(f"No entries found in list file: {list_path}")
    return specs


def _clean_col_name(name: object) -> str:
    return str(name).strip().lower()


def _is_time_col(name: str) -> bool:
    return name in {"time", "retention time", "rt"} or "retention" in name


def _is_mass_charge_col(name: str) -> bool:
    compact = name.replace(" ", "").replace("_", "").replace("-", "").replace("/", "")
    return (
        name in {"mass/charge", "m/z", "mz"}
        or ("mass" in compact and "charge" in compact)
    )


def _infer_x_label(x_kind: str, column_name: object) -> str:
    if x_kind == "time":
        return "Retention time (min)"
    if x_kind == "mass_charge":
        return "Mass/Charge (m/z)"
    return str(column_name).strip() or "X"


def read_chromatogram(path: Path) -> Tuple[np.ndarray, np.ndarray, str, str]:
    """
    Robust reader for 2-column chromatogram/spectrum text.
    Accepts Time/Intensity or Mass/Charge/Intensity columns with tab/space/CSV-like
    separators and a header row.
    """
    if not path.exists():
        raise FileNotFoundError(f"File not found: {path}")

    # Try flexible whitespace/tab/comma parsing.
    df = pd.read_csv(
        path,
        sep=r"[\t ,]+",
        engine="python",
        comment="#",
    )

    if df.shape[1] < 2:
        # Fallback: sometimes there are stray separators; try tab only.
        df = pd.read_csv(path, sep="\t", engine="python", comment="#")

    cols_lower = [_clean_col_name(c) for c in df.columns]
    x_col = df.columns[0]
    inten_col = df.columns[1]
    x_kind = "other"

    for i, col in enumerate(cols_lower):
        if _is_time_col(col):
            x_col = df.columns[i]
            x_kind = "time"
            break

    if x_kind == "other":
        for i, col in enumerate(cols_lower):
            if _is_mass_charge_col(col):
                x_col = df.columns[i]
                x_kind = "mass_charge"
                break

    if "intensity" in cols_lower:
        inten_col = df.columns[cols_lower.index("intensity")]

    x_label = _infer_x_label(x_kind, x_col)

    t = pd.to_numeric(df[x_col], errors="coerce").to_numpy()
    y = pd.to_numeric(df[inten_col], errors="coerce").to_numpy()

    mask = np.isfinite(t) & np.isfinite(y)
    t = t[mask]
    y = y[mask]

    # Ensure increasing x values for plotting
    if t.size >= 2 and np.any(np.diff(t) < 0):
        order = np.argsort(t)
        t = t[order]
        y = y[order]

    return t, y, x_kind, x_label


def normalize_trace(t: np.ndarray, y: np.ndarray, mode: str) -> np.ndarray:
    if mode == "none":
        return y
    if y.size == 0:
        return y

    if mode == "max":
        m = np.nanmax(y)
        return y / m if np.isfinite(m) and m != 0 else y
    if mode == "area":
        area = np.trapz(y, t) if t.size >= 2 else np.nan
        return y / area if np.isfinite(area) and area != 0 else y

    raise ValueError(f"Unknown normalize mode: {mode}")


def format_y_tick(val: float, max_val: float) -> str:
    if abs(val) < 1e-12:
        val = 0.0
    if max_val >= 1000.0:
        mantissa, exp = f"{val:.1E}".split("E")
        return f"{mantissa}E {exp}"
    if abs(val - round(val)) < 1e-9:
        return str(int(round(val)))
    return f"{val:.6g}"


def plot_stacked(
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
    ylabel: Optional[str] = None,
    show_yaxis: bool = True,
) -> None:
    # --- 1st pass: load all traces and decide x-axis kind/range ---
    loaded: List[TraceData] = []
    x_kinds: List[str] = []
    x_labels: List[str] = []
    data_xmin: Optional[float] = None
    data_xmax: Optional[float] = None

    for spec in specs:
        x, y, x_kind, x_label = read_chromatogram(spec.path)
        loaded.append(TraceData(spec=spec, x=x, y=y, x_kind=x_kind, x_label=x_label))

        if x_kind != "other":
            x_kinds.append(x_kind)
            x_labels.append(x_label)

        finite_x = x[np.isfinite(x)]
        if finite_x.size:
            file_xmin = float(np.nanmin(finite_x))
            file_xmax = float(np.nanmax(finite_x))
            data_xmin = file_xmin if data_xmin is None else min(data_xmin, file_xmin)
            data_xmax = file_xmax if data_xmax is None else max(data_xmax, file_xmax)

    known_x_kinds = sorted(set(x_kinds))
    if "time" in known_x_kinds and "mass_charge" in known_x_kinds:
        raise ValueError("Cannot mix Time and Mass/Charge files in one plot.")

    x_kind = known_x_kinds[0] if known_x_kinds else "other"
    if data_xmin is None or data_xmax is None:
        raise ValueError("No numeric x values found in the input files.")

    plot_xmin = xmin
    plot_xmax = xmax
    if plot_xmin is None:
        plot_xmin = 0.0 if x_kind == "time" else data_xmin
    if plot_xmax is None:
        plot_xmax = 10.0 if x_kind == "time" else data_xmax
    if plot_xmax <= plot_xmin:
        raise ValueError(f"xmax must be greater than xmin: xmin={plot_xmin}, xmax={plot_xmax}")

    if xlabel is None:
        if x_labels:
            xlabel = x_labels[0]
        else:
            xlabel = "X"

    # --- 2nd pass: preprocess all traces and compute global Y range ---
    processed: List[Tuple[TraceSpec, np.ndarray, np.ndarray]] = []
    global_ymax = 0.0
    global_ymin = 0.0
    has_points_in_range = False

    for trace in loaded:
        t = trace.x
        y = trace.y

        mask = (t >= plot_xmin) & (t <= plot_xmax)
        t = t[mask]
        y = y[mask]

        if decimate and decimate > 1:
            t = t[::decimate]
            y = y[::decimate]

        y = normalize_trace(t, y, normalize)

        if y.size:
            has_points_in_range = True
            y_max = float(np.nanmax(y))
            y_min = float(np.nanmin(y))
            if np.isfinite(y_max):
                global_ymax = max(global_ymax, y_max)
            if np.isfinite(y_min):
                global_ymin = min(global_ymin, y_min)

        processed.append((trace.spec, t, y))

    if not has_points_in_range:
        hint = " For Mass/Charge files, omit the range or use --xmin/--xmax."
        raise ValueError(
            f"No data points found in x range {plot_xmin:g} to {plot_xmax:g}.{hint}"
        )

    # Set common Y scale for all chromatograms based on global max intensity
    # (baseline is typically 0; if there are negatives, keep them visible)
    ymin = 0.0 if global_ymin >= 0 else global_ymin * 1.02
    ymax = global_ymax * 1.02 if global_ymax > 0 else 1.0
    if not np.isfinite(ymin):
        ymin = 0.0
    if not np.isfinite(ymax) or ymax <= ymin:
        ymax = ymin + 1.0

    # label position near baseline (data coordinates)
    label_y = ymin + 0.02 * (ymax - ymin)

    # --- 3rd pass: create figure with continuous stacked Y-axis ---
    n = len(specs)
    fig_height = max(1.8, n * row_height_in)
    y_span = ymax - ymin
    row_step_y = y_span * 1.15
    total_ymin = ymin
    total_ymax = (n - 1) * row_step_y + ymax
    y_title = ylabel or (
        "Intensity (cps)" if normalize == "none" else f"Normalized intensity ({normalize})"
    )

    fig, ax = plt.subplots(
        nrows=1,
        ncols=1,
        figsize=(fig_width_in, fig_height),
        constrained_layout=False,
    )

    for i, (spec, t, y) in enumerate(processed):
        offset = (n - 1 - i) * row_step_y
        ax.plot(t, y + offset, linewidth=linewidth, color="black")
        ax.text(
            1.01,
            offset + label_y,
            spec.label,
            transform=ax.get_yaxis_transform(),
            va="bottom",
            ha="left",
            fontsize=16,
        )

    ax.set_ylim(total_ymin, total_ymax)
    ax.set_xlim(plot_xmin, plot_xmax)
    ax.spines["right"].set_visible(False)
    ax.spines["top"].set_visible(False)

    if show_yaxis:
        ax.spines["left"].set_visible(True)
        ax.yaxis.set_major_formatter(FuncFormatter(lambda v, _: format_y_tick(v, total_ymax)))
        ax.yaxis.set_minor_locator(AutoMinorLocator(2))
        ax.tick_params(axis="y", which="major", labelsize=14, length=5)
        ax.tick_params(axis="y", which="minor", length=3)
        ax.set_ylabel(y_title, fontsize=17)
        ax.tick_params(axis="x", which="both", bottom=True, labelbottom=True, labelsize=14, pad=4)
    else:
        ax.set_yticks([])
        ax.spines["left"].set_visible(False)
        ax.tick_params(axis="x", which="both", bottom=True, labelbottom=True, labelsize=16, pad=6)
        ax.spines["bottom"].set_position(("outward", 6))

    ax.set_xlabel(xlabel, fontsize=17)

    # 背景を完全透過にする
    fig.patch.set_facecolor("none")
    fig.patch.set_alpha(0)
    ax.set_facecolor("none")
    ax.patch.set_alpha(0)

    out_path_svg.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(out_path_svg, format="svg", bbox_inches="tight")
    if out_path_png is not None:
        fig.savefig(out_path_png, format="png", dpi=dpi, bbox_inches="tight")

    plt.close(fig)


def main() -> None:
    ap = argparse.ArgumentParser(
        description="Plot stacked Time/Intensity chromatograms or Mass/Charge/Intensity spectra."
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
        help=r"Output folder (default: <experiment>\svg)",
    )
    ap.add_argument(
        "--list",
        default=None,
        help=r"List file path (default: <data_dir>\list.txt)",
    )
    ap.add_argument("--root", default=None, help="Legacy project root for --user/--run")
    ap.add_argument("--user", default=None, help="Legacy user name for data/{user}/{run}")
    ap.add_argument("--run", default=None, help="Legacy run folder name for data/{user}/{run}")
    ap.add_argument(
        "--tmin",
        "--xmin",
        dest="xmin",
        type=float,
        default=None,
        help="X-axis minimum. --tmin is kept for existing chromatogram commands.",
    )
    ap.add_argument(
        "--tmax",
        "--xmax",
        dest="xmax",
        type=float,
        default=None,
        help="X-axis maximum. --tmax is kept for existing chromatogram commands.",
    )
    ap.add_argument("--normalize", choices=["none", "max", "area"], default="none", help="Per-trace normalization mode")
    ap.add_argument("--linewidth", type=float, default=2.0, help="Line width")
    ap.add_argument("--decimate", type=int, default=1, help="Plot every N-th point to keep SVG light (1=no decimation)")
    ap.add_argument("--figwidth", type=float, default=9.0, help="Figure width (inch)")
    ap.add_argument("--rowheight", type=float, default=1.2, help="Height per trace row (inch)")
    ap.add_argument("--xlabel", default=None, help="X-axis label (default: auto-detected)")
    ap.add_argument("--ylabel", default=None, help="Y-axis label (default: Intensity (cps))")
    ap.add_argument("--no-yaxis", action="store_true", help="Hide the continuous left Y-axis")
    ap.add_argument("--outname", default="chromatogram", help="Output base name without extension")
    ap.add_argument("--png", action="store_true", help="Also save PNG for quick viewing")

    args = ap.parse_args()

    try:
        data_dir, list_path, out_dir = resolve_io_paths(
            target=args.target,
            list_arg=args.list,
            output_dir=args.output_dir,
            root_arg=args.root,
            user=args.user,
            run=args.run,
            script_path=Path(__file__),
            outname=args.outname,
        )
        specs = (
            read_list_file(list_path, data_dir=data_dir)
            if list_path is not None
            else discover_trace_specs(data_dir)
        )

        out_svg = out_dir / f"{args.outname}.svg"
        out_png = out_dir / f"{args.outname}.png" if args.png else None

        plot_stacked(
            specs=specs,
            xmin=args.xmin,
            xmax=args.xmax,
            normalize=args.normalize,
            linewidth=args.linewidth,
            decimate=args.decimate,
            fig_width_in=args.figwidth,
            row_height_in=args.rowheight,
            xlabel=args.xlabel,
            out_path_svg=out_svg,
            out_path_png=out_png,
            ylabel=args.ylabel,
            show_yaxis=not args.no_yaxis,
        )
        config_dir = default_config_dir(data_dir)
        out_list = write_config_list(
            config_dir,
            args.outname,
            [(s.path, s.label, None) for s in specs],
        )
    except (FileNotFoundError, ValueError) as exc:
        raise SystemExit(f"Error: {exc}") from None

    print(f"Saved: {out_svg}")
    if out_png:
        print(f"Saved: {out_png}")
    print(f"Saved: {out_list}")


if __name__ == "__main__":
    main()
