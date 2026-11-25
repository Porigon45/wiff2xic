#!/usr/bin/env python3
"""Run WIFF2 XIC extraction and grouped chromatogram plotting in one command.

Wraps:
  1. wiff2_xic.py      (<folder> -> <folder>\\data\\*.txt + list.txt)
  2. plot_chrom-sum.py (<folder>\\data\\list.txt -> <folder>\\svg\\*.svg)
"""

from __future__ import annotations

import argparse
from pathlib import Path
import subprocess
import sys

from wiff2_xic import parse_peak_threshold


SCRIPT_DIR = Path(__file__).resolve().parent
WIFF2_XIC_SCRIPT = SCRIPT_DIR / "wiff2_xic.py"
PLOT_SCRIPT = SCRIPT_DIR / "plot_chrom-sum.py"


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Extract XIC traces from .wiff2 files and plot them with "
            "plot_chrom-sum.py in one step."
        )
    )
    parser.add_argument(
        "folder",
        type=Path,
        help="Experiment folder containing .wiff2 files",
    )
    parser.add_argument(
        "--data-dir",
        type=Path,
        default=None,
        help=r"Folder for extracted XIC .txt files (default: <folder>\data)",
    )
    parser.add_argument(
        "--peak-dir",
        type=Path,
        default=None,
        help=r"Folder for extracted -peak.txt files (default: <folder>\peak)",
    )
    parser.add_argument(
        "--svg-dir",
        type=Path,
        default=None,
        help=r"Folder for output SVG/PNG files (default: <folder>\svg)",
    )
    parser.add_argument(
        "--skip-xic",
        action="store_true",
        help="Skip wiff2_xic.py and run plot_chrom-sum.py only",
    )
    parser.add_argument(
        "--continue-on-xic-error",
        action="store_true",
        help="Run plot_chrom-sum.py even if some .wiff2 files fail (when list.txt exists)",
    )

    xic = parser.add_argument_group("wiff2_xic.py options")
    xic.add_argument(
        "--targets",
        nargs="+",
        default=None,
        help="Target m/z values (default: wiff2_xic.py default)",
    )
    tol = xic.add_mutually_exclusive_group()
    tol.add_argument(
        "--tolerance-da",
        type=float,
        default=None,
        help="Half-width around each target in Da",
    )
    tol.add_argument(
        "--tolerance-ppm",
        type=float,
        default=None,
        help="Half-width around each target in ppm",
    )
    xic.add_argument(
        "--msconvert",
        default=None,
        help="Full path to msconvert.exe (auto-detected when omitted)",
    )
    xic.add_argument(
        "--centroid",
        action="store_true",
        help="Apply vendor peak picking before XIC extraction",
    )
    xic.add_argument(
        "--recursive",
        action="store_true",
        help="Search for .wiff2 files in subfolders too",
    )
    xic.add_argument(
        "--overwrite",
        action="store_true",
        help="Replace existing XIC .txt files and any requested peak lists",
    )
    xic.add_argument(
        "--workers",
        type=int,
        default=None,
        help="Number of parallel msconvert workers",
    )
    xic.add_argument(
        "--peak-baseline",
        choices=("none", "linear"),
        default=None,
        help="Peak area baseline: none (default) or a line between endpoints",
    )
    xic.add_argument(
        "-threshold",
        "--threshold",
        "--peak-min-height",
        dest="threshold",
        type=parse_peak_threshold,
        metavar="N|auto",
        help="Write peak lists with minimum height N, or 5%% of the sample's maximum XIC intensity",
    )
    xic.add_argument(
        "--peak-min-area",
        type=float,
        default=None,
        help="Minimum baseline-subtracted area in counts*s for peak detection",
    )
    xic.add_argument(
        "--peak-min-points",
        type=int,
        default=None,
        help="Minimum positive scans per peak for -peak.txt",
    )

    plot = parser.add_argument_group("plot_chrom-sum.py options")
    plot.add_argument(
        "--list",
        default=None,
        help=r"List file path (default: <data-dir>\list.txt)",
    )
    plot.add_argument(
        "--tmin",
        "--xmin",
        dest="xmin",
        type=float,
        default=None,
        help="X-axis minimum",
    )
    plot.add_argument(
        "--tmax",
        "--xmax",
        dest="xmax",
        type=float,
        default=None,
        help="X-axis maximum",
    )
    plot.add_argument(
        "--normalize",
        choices=["none", "max", "area"],
        default=None,
        help="Per-trace normalization mode",
    )
    plot.add_argument("--linewidth", type=float, default=None, help="Line width")
    plot.add_argument("--decimate", type=int, default=None, help="Plot every N-th point")
    plot.add_argument("--figwidth", type=float, default=None, help="Figure width (inch)")
    plot.add_argument("--rowheight", type=float, default=None, help="Height per row (inch)")
    plot.add_argument("--xlabel", default=None, help="X-axis label")
    plot.add_argument(
        "--outname",
        default=None,
        help="Output base name without extension (default: chromatogram-sum)",
    )
    plot.add_argument("--png", action="store_true", help="Also save PNG")

    return parser


def build_xic_command(
    args: argparse.Namespace,
    folder: Path,
    data_dir: Path,
    peak_dir: Path | None = None,
) -> list[str]:
    cmd = [sys.executable, str(WIFF2_XIC_SCRIPT), str(folder), "--output-dir", str(data_dir)]
    if peak_dir is not None:
        cmd += ["--peak-dir", str(peak_dir)]
    if args.targets:
        cmd += ["--targets", *args.targets]
    if args.tolerance_da is not None:
        cmd += ["--tolerance-da", str(args.tolerance_da)]
    elif args.tolerance_ppm is not None:
        cmd += ["--tolerance-ppm", str(args.tolerance_ppm)]
    if args.msconvert:
        cmd += ["--msconvert", args.msconvert]
    if args.centroid:
        cmd.append("--centroid")
    if args.recursive:
        cmd.append("--recursive")
    if args.overwrite:
        cmd.append("--overwrite")
    if args.workers is not None:
        cmd += ["--workers", str(args.workers)]
    if args.peak_baseline is not None:
        cmd += ["--peak-baseline", args.peak_baseline]
    if args.threshold is not None:
        cmd += ["-threshold", str(args.threshold)]
    if args.peak_min_area is not None:
        cmd += ["--peak-min-area", str(args.peak_min_area)]
    if args.peak_min_points is not None:
        cmd += ["--peak-min-points", str(args.peak_min_points)]
    return cmd


def build_plot_command(
    args: argparse.Namespace,
    data_dir: Path,
    svg_dir: Path,
) -> list[str]:
    cmd = [sys.executable, str(PLOT_SCRIPT), str(data_dir), "--output-dir", str(svg_dir)]
    if args.list:
        cmd += ["--list", args.list]
    if args.xmin is not None:
        cmd += ["--xmin", str(args.xmin)]
    if args.xmax is not None:
        cmd += ["--xmax", str(args.xmax)]
    if args.normalize is not None:
        cmd += ["--normalize", args.normalize]
    if args.linewidth is not None:
        cmd += ["--linewidth", str(args.linewidth)]
    if args.decimate is not None:
        cmd += ["--decimate", str(args.decimate)]
    if args.figwidth is not None:
        cmd += ["--figwidth", str(args.figwidth)]
    if args.rowheight is not None:
        cmd += ["--rowheight", str(args.rowheight)]
    if args.xlabel is not None:
        cmd += ["--xlabel", args.xlabel]
    if args.outname is not None:
        cmd += ["--outname", args.outname]
    if args.png:
        cmd.append("--png")
    return cmd


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    folder = args.folder.expanduser().resolve()
    if not folder.is_dir():
        print(f"ERROR: Folder not found: {folder}", file=sys.stderr)
        return 2

    data_dir = args.data_dir.expanduser().resolve() if args.data_dir else (folder / "data")
    peak_dir = args.peak_dir.expanduser().resolve() if args.peak_dir else None
    svg_dir = args.svg_dir.expanduser().resolve() if args.svg_dir else (folder / "svg")

    xic_exit = 0
    if not args.skip_xic:
        print("=== [1/2] Extracting XIC traces (wiff2_xic.py) ===", flush=True)
        xic_cmd = build_xic_command(args, folder, data_dir, peak_dir)
        xic_exit = subprocess.run(xic_cmd, check=False).returncode
        if xic_exit != 0:
            has_plot_input = False
            if args.list:
                list_path = Path(args.list).expanduser()
                if not list_path.is_absolute():
                    config_dir = (
                        data_dir.parent / "config"
                        if data_dir.name.casefold() == "data"
                        else data_dir / "config"
                    )
                    list_path = (
                        config_dir / list_path
                        if (config_dir / list_path).is_file()
                        else data_dir / list_path
                    )
                has_plot_input = list_path.is_file()
            else:
                has_plot_input = any(
                    p.is_file() and p.name.casefold() != "list.txt"
                    for p in data_dir.glob("*.txt")
                )
            if args.continue_on_xic_error and has_plot_input:
                print(
                    "WARNING: wiff2_xic.py finished with errors; continuing to plot "
                    f"using files in {data_dir}.",
                    file=sys.stderr,
                    flush=True,
                )
            else:
                if has_plot_input:
                    print(
                        "HINT: Partial outputs exist. Pass --continue-on-xic-error or "
                        "--skip-xic to plot them anyway.",
                        file=sys.stderr,
                    )
                return xic_exit

    step_label = "[1/1]" if args.skip_xic else "[2/2]"
    print(f"=== {step_label} Plotting chromatograms (plot_chrom-sum.py) ===", flush=True)
    plot_cmd = build_plot_command(args, data_dir, svg_dir)
    plot_exit = subprocess.run(plot_cmd, check=False).returncode
    if plot_exit != 0:
        return plot_exit

    return xic_exit


if __name__ == "__main__":
    raise SystemExit(main())
