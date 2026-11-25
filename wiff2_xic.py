#!/usr/bin/env python3
"""Batch-extract XIC traces from SCIEX WIFF2 files on Windows.

WIFF2 is read through ProteoWizard's msconvert.  The generated mzML is
temporary; this script then writes tab-delimited Time/Intensity text files.
Only the Python standard library is required.
"""

from __future__ import annotations

import argparse
import base64
import bisect
from concurrent.futures import ThreadPoolExecutor, as_completed
import csv
import math
import os
from pathlib import Path
import shutil
import struct
import subprocess
import sys
import tempfile
import threading
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Literal
import xml.etree.ElementTree as ET
import zlib


DEFAULT_TARGETS = ("330.060", "348.0704")
DEFAULT_TOLERANCE_DA = 0.005
LIST_FILENAME = "list.txt"
PEAK_SUFFIX = "-peak.txt"
DEFAULT_WORKERS = min(4, os.cpu_count() or 1)
DEFAULT_PEAK_BASELINE = "none"
DEFAULT_PEAK_MIN_HEIGHT = 50.0
DEFAULT_PEAK_MIN_AREA = 100.0
DEFAULT_PEAK_MIN_POINTS = 3
AUTO_PEAK_THRESHOLD_FRACTION = 0.05


@dataclass(frozen=True)
class Target:
    mz: float
    label: str
    display: str


@dataclass(frozen=True)
class Peak:
    time: float
    area: float
    height: float
    start_time: float
    end_time: float


def local_name(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def parse_target(text: str) -> Target:
    """Parse a decimal m/z or the compact labels used by this experiment."""
    raw = text.strip()
    known = {
        "330060": (330.060, "330060", "330.060"),
        "3480704": (348.0704, "3480704", "348.0704"),
    }
    if raw in known:
        mz, label, display = known[raw]
        return Target(mz, label, display)

    try:
        value = Decimal(raw)
    except InvalidOperation as exc:
        raise argparse.ArgumentTypeError(f"Invalid target m/z: {text!r}") from exc

    if "." not in raw:
        raise argparse.ArgumentTypeError(
            f"Ambiguous target {raw!r}; use a decimal m/z such as 330.060"
        )
    if value <= 0:
        raise argparse.ArgumentTypeError("Target m/z must be positive")

    label = raw.replace(".", "").replace("+", "")
    return Target(float(value), label, raw)


def parse_peak_threshold(text: str) -> float | Literal["auto"]:
    if text.casefold() == "auto":
        return "auto"
    try:
        value = float(text)
    except ValueError as exc:
        raise argparse.ArgumentTypeError("expected a non-negative number or 'auto'") from exc
    if not math.isfinite(value) or value < 0:
        raise argparse.ArgumentTypeError("expected a finite non-negative number")
    return value


def find_msconvert(explicit: str | None) -> Path:
    if explicit:
        path = Path(explicit).expanduser()
        if path.is_file():
            return path.resolve()
        raise FileNotFoundError(f"msconvert.exe was not found: {path}")

    env_path = os.environ.get("MSCONVERT_EXE")
    if env_path and Path(env_path).is_file():
        return Path(env_path).resolve()

    on_path = shutil.which("msconvert") or shutil.which("msconvert.exe")
    if on_path:
        return Path(on_path).resolve()

    roots: list[Path] = []
    for name in ("LOCALAPPDATA", "ProgramFiles", "ProgramFiles(x86)"):
        value = os.environ.get(name)
        if value:
            roots.append(Path(value))

    candidates: list[Path] = []
    for root in roots:
        candidates.extend(root.glob("Programs/ProteoWizard*/msconvert.exe"))
        candidates.extend(root.glob("Programs/ProteoWizard/*/msconvert.exe"))
        candidates.extend(root.glob("Apps/ProteoWizard*/msconvert.exe"))
        candidates.extend(root.glob("Apps/ProteoWizard/*/msconvert.exe"))
        candidates.extend(root.glob("ProteoWizard*/msconvert.exe"))
        candidates.extend(root.glob("ProteoWizard/*/msconvert.exe"))
    candidates = [p for p in candidates if p.is_file()]
    if candidates:
        return max(candidates, key=lambda p: p.stat().st_mtime)

    raise FileNotFoundError(
        "msconvert.exe was not found. Install 64-bit ProteoWizard or pass "
        "--msconvert \"C:\\...\\msconvert.exe\"."
    )


def compute_mz_window(
    targets: list[Target],
    tolerance_da: float | None,
    tolerance_ppm: float | None,
    margin_da: float = 0.05,
) -> tuple[float, float]:
    lows: list[float] = []
    highs: list[float] = []
    for target in targets:
        tol = (
            target.mz * tolerance_ppm * 1e-6
            if tolerance_ppm is not None
            else float(tolerance_da)
        )
        lows.append(max(0.0, target.mz - tol - margin_da))
        highs.append(target.mz + tol + margin_da)
    return min(lows), max(highs)


def run_msconvert(
    exe: Path,
    source: Path,
    outdir: Path,
    centroid: bool,
    mz_window: tuple[float, float] | None = None,
    log: list[str] | None = None,
) -> list[Path]:
    before = {p.resolve() for p in outdir.glob("*.mzML")}
    command = [str(exe), str(source), "--mzML", "--64", "--zlib=off", "--noindex"]
    # Keep the reader's framing zeros: the first bin inside a window edge
    # can be a zero next to a nonzero bin outside the window.
    if centroid:
        # Vendor peak picking must precede other spectrum-list filters.
        command += ["--filter", "peakPicking true 1"]
    command += ["--filter", "msLevel 1"]
    if mz_window is not None:
        lo, hi = mz_window
        command += ["--filter", f"mzWindow [{lo:.6f},{hi:.6f}]"]
    command += [
        "--singleThreaded",
        "--outdir",
        str(outdir),
    ]

    msg = f"  Converting with msconvert: {source.name}"
    if log is not None:
        log.append(msg)
    else:
        print(msg, flush=True)
    result = subprocess.run(
        command,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        errors="replace",
        check=False,
    )
    if result.returncode != 0:
        raise RuntimeError(
            f"msconvert failed for {source.name} (exit {result.returncode})\n"
            f"Command: {subprocess.list2cmdline(command)}\n{result.stdout}"
        )

    after = {p.resolve() for p in outdir.glob("*.mzML")}
    created = sorted(after - before)
    if not created:
        # Some versions overwrite an existing file in the temporary directory.
        created = sorted(after)
    if not created:
        raise RuntimeError(
            f"msconvert reported success but produced no mzML for {source.name}.\n"
            f"{result.stdout}"
        )
    return created


def cv_params(element: ET.Element, groups: dict[str, list[dict[str, str]]]):
    params: list[dict[str, str]] = []
    for child in element.iter():
        name = local_name(child.tag)
        if name == "cvParam":
            params.append(child.attrib)
        elif name == "referenceableParamGroupRef":
            params.extend(groups.get(child.attrib.get("ref", ""), ()))
    return params


def scan_time_minutes(
    spectrum: ET.Element, groups: dict[str, list[dict[str, str]]]
) -> float | None:
    for node in spectrum.iter():
        if local_name(node.tag) != "scan":
            continue
        for param in cv_params(node, groups):
            if param.get("accession") != "MS:1000016":
                continue
            value = float(param["value"])
            unit_accession = param.get("unitAccession", "")
            unit_name = param.get("unitName", "").lower()
            if unit_accession == "UO:0000010" or unit_name in {"second", "seconds"}:
                return value / 60.0
            if unit_accession == "UO:0000028" or unit_name in {
                "millisecond",
                "milliseconds",
            }:
                return value / 60000.0
            if unit_accession == "UO:0000032" or unit_name in {"hour", "hours"}:
                return value * 60.0
            # mzML normally uses UO:0000031 (minute).
            return value
    return None


def decode_binary_array(
    array: ET.Element, groups: dict[str, list[dict[str, str]]]
) -> tuple[str | None, tuple[float, ...]]:
    params = cv_params(array, groups)
    accessions = {p.get("accession") for p in params}

    if "MS:1000514" in accessions:
        kind = "mz"
    elif "MS:1000515" in accessions:
        kind = "intensity"
    else:
        return None, ()

    numpress = {"MS:1002312", "MS:1002313", "MS:1002314"}
    if accessions & numpress:
        raise RuntimeError(
            "Numpress-compressed mzML is unsupported. Remove Numpress options "
            "from the msconvert command."
        )

    binary_text = ""
    for child in array:
        if local_name(child.tag) == "binary":
            binary_text = child.text or ""
            break
    if not binary_text.strip():
        return kind, ()

    payload = base64.b64decode(binary_text)
    if "MS:1000574" in accessions:  # zlib compression
        payload = zlib.decompress(payload)

    if "MS:1000521" in accessions:  # 32-bit float
        code, width = "f", 4
    else:  # MS:1000523, 64-bit float (forced by this script)
        code, width = "d", 8
    endian = ">" if "MS:1000140" in accessions else "<"
    if len(payload) % width:
        raise RuntimeError(
            f"Invalid {kind} binary-array length: {len(payload)} bytes"
        )
    count = len(payload) // width
    return kind, struct.unpack(f"{endian}{count}{code}", payload)


def profile_edge_intensity(
    mz_values: tuple[float, ...],
    intensities: tuple[float, ...],
    outside: int,
    inside: int,
    edge: float,
) -> float:
    """Return the fraction of the adjacent outside bin up to the window edge."""
    if not (0 <= outside < len(mz_values) and 0 <= inside < len(mz_values)):
        return 0.0
    signal = intensities[outside]
    if signal == 0.0:
        return 0.0

    tof_inside = math.sqrt(mz_values[inside])
    tof_outside = math.sqrt(mz_values[outside])
    if tof_inside == tof_outside:
        return 0.0
    fraction = (tof_inside - math.sqrt(edge)) / (tof_inside - tof_outside)
    return signal * fraction


def read_xics(
    mzml: Path,
    targets: list[Target],
    tolerance_da: float | None,
    tolerance_ppm: float | None,
) -> dict[Target, list[tuple[float, float]]]:
    groups: dict[str, list[dict[str, str]]] = {}
    traces = {target: [] for target in targets}
    windows = {}
    for target in targets:
        tol = (
            target.mz * tolerance_ppm * 1e-6
            if tolerance_ppm is not None
            else float(tolerance_da)
        )
        windows[target] = (max(0.0, target.mz - tol), target.mz + tol)

    for _, element in ET.iterparse(mzml, events=("end",)):
        name = local_name(element.tag)
        if name == "referenceableParamGroup":
            group_id = element.attrib.get("id")
            if group_id:
                groups[group_id] = [
                    dict(node.attrib)
                    for node in element
                    if local_name(node.tag) == "cvParam"
                ]
            element.clear()
            continue
        if name != "spectrum":
            continue

        params = cv_params(element, groups)
        ms_level = next(
            (
                int(float(p.get("value", "0")))
                for p in params
                if p.get("accession") == "MS:1000511"
            ),
            None,
        )
        if ms_level != 1:
            element.clear()
            continue

        time_min = scan_time_minutes(element, groups)
        if time_min is None:
            element.clear()
            continue

        mz_values: tuple[float, ...] = ()
        intensities: tuple[float, ...] = ()
        for node in element.iter():
            if local_name(node.tag) != "binaryDataArray":
                continue
            kind, values = decode_binary_array(node, groups)
            if kind == "mz":
                mz_values = values
            elif kind == "intensity":
                intensities = values

        if len(mz_values) != len(intensities):
            raise RuntimeError(
                f"m/z and intensity array lengths differ in {mzml.name}"
            )

        is_profile = any(p.get("accession") == "MS:1000128" for p in params)
        for target, (low, high) in windows.items():
            left = bisect.bisect_left(mz_values, low)
            right = bisect.bisect_right(mz_values, high)
            intensity = sum(intensities[left:right])
            if is_profile:
                intensity += profile_edge_intensity(
                    mz_values, intensities, left - 1, left, low
                )
                intensity += profile_edge_intensity(
                    mz_values, intensities, right, right - 1, high
                )
            traces[target].append((time_min, intensity))

        element.clear()

    for rows in traces.values():
        rows.sort(key=lambda row: row[0])
    return traces


def number_text(value: float) -> str:
    if value == 0.0:
        return "0"
    return format(value, ".15g")


def write_trace(
    path: Path,
    rows: list[tuple[float, float]],
    overwrite: bool,
    log: list[str] | None = None,
) -> bool:
    if path.exists() and not overwrite:
        msg = f"  Exists, skipped: {path.name}"
        if log is not None:
            log.append(msg)
        else:
            print(msg)
        return False
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(
        mode="w",
        encoding="ascii",
        newline="",
        dir=path.parent,
        prefix=path.name + ".",
        suffix=".tmp",
        delete=False,
    ) as handle:
        temporary = Path(handle.name)
        writer = csv.writer(handle, delimiter="\t", lineterminator="\r\n")
        writer.writerow(("Time", "Intensity"))
        for time_min, intensity in rows:
            writer.writerow((number_text(time_min), number_text(intensity)))
    os.replace(temporary, path)
    msg = f"  Wrote {len(rows)} points: {path.name}"
    if log is not None:
        log.append(msg)
    else:
        print(msg)
    return True


def read_trace(path: Path) -> list[tuple[float, float]]:
    rows: list[tuple[float, float]] = []
    with path.open("r", encoding="ascii", errors="replace") as handle:
        reader = csv.reader(handle, delimiter="\t")
        for idx, parts in enumerate(reader):
            if idx == 0 or len(parts) < 2:
                continue
            try:
                rows.append((float(parts[0]), float(parts[1])))
            except ValueError:
                continue
    rows.sort(key=lambda row: row[0])
    return rows


def trapezoid_area_seconds(times: list[float], heights: list[float]) -> float:
    return sum(
        0.5 * (h0 + h1) * (t1 - t0) * 60.0
        for t0, t1, h0, h1 in zip(times, times[1:], heights, heights[1:])
    )


def detect_peaks(
    rows: list[tuple[float, float]],
    min_height: float = DEFAULT_PEAK_MIN_HEIGHT,
    min_area: float = DEFAULT_PEAK_MIN_AREA,
    min_points: int = DEFAULT_PEAK_MIN_POINTS,
    *,
    baseline: str = DEFAULT_PEAK_BASELINE,
) -> list[Peak]:
    """Detect chromatographic peaks and integrate their areas in counts*s."""
    n = len(rows)
    if n < 3:
        return []
    ts = [row[0] for row in rows]
    ys = [row[1] for row in rows]
    sm = (
        [ys[0]]
        + [0.25 * ys[i - 1] + 0.5 * ys[i] + 0.25 * ys[i + 1] for i in range(1, n - 1)]
        + [ys[-1]]
    )

    maxima: list[int] = []
    i = 1
    while i < n - 1:
        if sm[i] > sm[i - 1] and sm[i] >= sm[i + 1]:
            j = i
            while j + 1 < n - 1 and sm[j + 1] == sm[i]:
                j += 1
            if sm[j] > sm[j + 1]:
                apex = max(range(i, j + 1), key=lambda k: ys[k])
                maxima.append(apex)
            i = j + 1
        else:
            i += 1

    peaks: list[Peak] = []
    seen_apices: set[int] = set()
    for apex in maxima:
        raw_apex = max(
            range(max(0, apex - 1), min(n - 1, apex + 1) + 1),
            key=lambda k: ys[k],
        )
        if raw_apex in seen_apices or ys[raw_apex] < min_height:
            continue

        left = raw_apex
        while left > 0 and ys[left] > 0.0:
            if left < raw_apex and sm[left - 1] > sm[left] and ys[left - 1] >= ys[left]:
                break
            left -= 1

        right = raw_apex
        while right < n - 1 and ys[right] > 0.0:
            if right > raw_apex and sm[right + 1] > sm[right] and ys[right + 1] >= ys[right]:
                break
            right += 1

        pos_points = sum(1 for k in range(left, right + 1) if ys[k] > 0.0)
        if pos_points < min_points:
            continue

        t_l, y_l = ts[left], ys[left]
        t_r, y_r = ts[right], ys[right]
        span = t_r - t_l
        if span <= 0.0:
            continue

        times = ts[left : right + 1]
        heights = ys[left : right + 1]
        # Apply the existing peak acceptance threshold to the signal above the
        # local baseline so background does not qualify as additional peak area.
        corrected = [
            max(0.0, y - (y_l + (y_r - y_l) * ((t - t_l) / span)))
            for t, y in zip(times, heights)
        ]
        area_sec = trapezoid_area_seconds(times, corrected)
        if area_sec < min_area:
            continue
        if baseline == "none":
            area_sec = trapezoid_area_seconds(times, heights)

        apex_time = ts[raw_apex]
        if 0 < raw_apex < n - 1:
            y0, y1, y2 = ys[raw_apex - 1], ys[raw_apex], ys[raw_apex + 1]
            denom = y0 - 2.0 * y1 + y2
            if denom < 0.0:
                delta = 0.5 * (y0 - y2) / denom
                if -0.5 <= delta <= 0.5:
                    dt_l = ts[raw_apex] - ts[raw_apex - 1]
                    dt_r = ts[raw_apex + 1] - ts[raw_apex]
                    apex_time = ts[raw_apex] + delta * (dt_r if delta >= 0.0 else dt_l)

        seen_apices.add(raw_apex)
        peaks.append(
            Peak(
                time=apex_time,
                area=area_sec,
                height=ys[raw_apex],
                start_time=t_l,
                end_time=t_r,
            )
        )

    peaks.sort(key=lambda pk: pk.time)
    return peaks


def write_peaks(
    path: Path,
    peaks: list[Peak],
    overwrite: bool,
    log: list[str] | None = None,
) -> bool:
    if path.exists() and not overwrite:
        msg = f"  Exists, skipped: {path.name}"
        if log is not None:
            log.append(msg)
        else:
            print(msg)
        return False
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(
        mode="w",
        encoding="ascii",
        newline="",
        dir=path.parent,
        prefix=path.name + ".",
        suffix=".tmp",
        delete=False,
    ) as handle:
        temporary = Path(handle.name)
        writer = csv.writer(handle, delimiter="\t", lineterminator="\r\n")
        writer.writerow(("Time", "Area", "Height", "StartTime", "EndTime"))
        for pk in peaks:
            writer.writerow(
                (
                    number_text(pk.time),
                    number_text(pk.area),
                    number_text(pk.height),
                    number_text(pk.start_time),
                    number_text(pk.end_time),
                )
            )
    os.replace(temporary, path)
    msg = f"  Wrote {len(peaks)} peak(s): {path.name}"
    if log is not None:
        log.append(msg)
    else:
        print(msg)
    return True


def write_list_file(
    output_dir: Path,
    overwrite: bool,
    filename: str = LIST_FILENAME,
) -> bool:
    list_path = output_dir / filename
    if list_path.exists() and not overwrite:
        print(f"Exists, skipped: {list_path.name}")
        return False

    txt_files = sorted(
        (
            p.name
            for p in output_dir.glob("*.txt")
            if p.is_file()
            and p.name.casefold() != list_path.name.casefold()
            and not p.name.casefold().endswith(PEAK_SUFFIX)
        ),
        key=str.casefold,
    )
    if not txt_files:
        return False

    output_dir.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(
        mode="w",
        encoding="utf-8",
        newline="\r\n",
        dir=output_dir,
        prefix=list_path.name + ".",
        suffix=".tmp",
        delete=False,
    ) as handle:
        temporary = Path(handle.name)
        for name in txt_files:
            handle.write(f"{name}\n")
    os.replace(temporary, list_path)
    print(f"Wrote {len(txt_files)} entries: {list_path.name}")
    return True


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Extract MS1 XIC traces from all SCIEX .wiff2 files in a folder. "
            "Output is tab-delimited Time/Intensity text."
        )
    )
    parser.add_argument("folder", type=Path, help="Folder containing .wiff2 files")
    parser.add_argument(
        "--targets",
        nargs="+",
        type=parse_target,
        default=[parse_target(x) for x in DEFAULT_TARGETS],
        help="Target m/z values (default: 330.060 348.0704)",
    )
    tolerance = parser.add_mutually_exclusive_group()
    tolerance.add_argument(
        "--tolerance-da",
        type=float,
        default=DEFAULT_TOLERANCE_DA,
        help=f"Half-width around each target in Da (default: {DEFAULT_TOLERANCE_DA:g})",
    )
    tolerance.add_argument(
        "--tolerance-ppm",
        type=float,
        help="Half-width around each target in ppm instead of Da",
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        help="Output folder for XIC .txt files (default: FOLDER\\data)",
    )
    parser.add_argument(
        "--peak-dir",
        type=Path,
        help="Output folder for -peak.txt files (default: FOLDER\\peak)",
    )
    parser.add_argument(
        "--msconvert",
        help="Full path to msconvert.exe (auto-detected when omitted)",
    )
    parser.add_argument(
        "--centroid",
        action="store_true",
        help="Apply vendor peak picking before XIC extraction",
    )
    parser.add_argument(
        "--recursive",
        action="store_true",
        help="Search for .wiff2 files in subfolders too",
    )
    parser.add_argument(
        "--overwrite",
        action="store_true",
        help="Replace existing XIC and peak text files",
    )
    parser.add_argument(
        "--workers",
        type=int,
        default=DEFAULT_WORKERS,
        help=f"Number of parallel msconvert workers (default: {DEFAULT_WORKERS})",
    )
    parser.add_argument(
        "--peak-baseline",
        choices=("none", "linear"),
        default=DEFAULT_PEAK_BASELINE,
        help="Peak area baseline: none (default) or a line between endpoints",
    )
    parser.add_argument(
        "-threshold",
        "--threshold",
        "--peak-min-height",
        dest="threshold",
        type=parse_peak_threshold,
        metavar="N|auto",
        help="Write peak lists with minimum height N, or 5%% of the sample's maximum XIC intensity",
    )
    parser.add_argument(
        "--peak-min-area",
        type=float,
        default=DEFAULT_PEAK_MIN_AREA,
        help=f"Minimum baseline-subtracted area in counts*s for detection (default: {DEFAULT_PEAK_MIN_AREA:g})",
    )
    parser.add_argument(
        "--peak-min-points",
        type=int,
        default=DEFAULT_PEAK_MIN_POINTS,
        help=f"Minimum positive scans per peak for -peak.txt (default: {DEFAULT_PEAK_MIN_POINTS})",
    )
    return parser


def default_peak_dir(output_dir: Path) -> Path:
    if output_dir.name.casefold() == "data":
        return output_dir.parent / "peak"
    return output_dir / "peak"


def process_wiff2(
    source: Path,
    output_dir: Path,
    msconvert: Path,
    targets: list[Target],
    tolerance_da: float | None,
    tolerance_ppm: float | None,
    mz_window: tuple[float, float],
    centroid: bool,
    overwrite: bool,
    buffer_logs: bool,
    peak_threshold: float | Literal["auto"] | None = None,
    peak_min_area: float = DEFAULT_PEAK_MIN_AREA,
    peak_min_points: int = DEFAULT_PEAK_MIN_POINTS,
    peak_baseline: str = DEFAULT_PEAK_BASELINE,
    peak_dir: Path | None = None,
) -> tuple[int, str | None, list[str]]:
    logs: list[str] | None = [] if buffer_logs else None
    xic_paths = {t: output_dir / f"{source.stem}-{t.label}.txt" for t in targets}
    pending_xics = {
        target: path for target, path in xic_paths.items() if overwrite or not path.exists()
    }
    pending_peaks: dict[Target, Path] = {}
    if peak_threshold is not None:
        resolved_peak_dir = peak_dir if peak_dir is not None else default_peak_dir(output_dir)
        for target in targets:
            path = resolved_peak_dir / f"{source.stem}-{target.label}{PEAK_SUFFIX}"
            if overwrite or not path.exists():
                pending_peaks[target] = path

    if not pending_xics and not pending_peaks:
        msg = "  All requested outputs already exist, skipped"
        if logs is not None:
            logs.append(msg)
        else:
            print(msg)
        return 0, None, logs or []

    written = 0
    traces: dict[Target, list[tuple[float, float]]] = {}
    try:
        if pending_xics:
            with tempfile.TemporaryDirectory(prefix="wiff2_xic_") as temp_name:
                mzml_files = run_msconvert(
                    msconvert, source, Path(temp_name), centroid, mz_window=mz_window, log=logs
                )
                if len(mzml_files) != 1:
                    raise RuntimeError(
                        f"Expected one mzML from {source.name}, got {len(mzml_files)}: "
                        + ", ".join(p.name for p in mzml_files)
                    )
                converted = read_xics(
                    mzml_files[0], list(pending_xics), tolerance_da, tolerance_ppm
                )
            for target, xic_path in pending_xics.items():
                rows = converted[target]
                if not rows:
                    raise RuntimeError(
                        f"No MS1 spectra with retention times found in {source.name}"
                    )
                written += int(write_trace(xic_path, rows, overwrite, log=logs))
                traces[target] = rows

        if peak_threshold is not None and pending_peaks:
            # Use the XICs being delivered, including any already saved for this sample.
            required_targets = xic_paths if peak_threshold == "auto" else pending_peaks
            for target in required_targets:
                if target not in traces:
                    traces[target] = read_trace(xic_paths[target])

            if peak_threshold == "auto":
                maximum = max((y for trace in traces.values() for _, y in trace), default=0.0)
                min_height = max(0.0, maximum) * AUTO_PEAK_THRESHOLD_FRACTION
                msg = f"  Peak threshold (auto): {min_height:.8g}"
                if logs is not None:
                    logs.append(msg)
                else:
                    print(msg, flush=True)
            else:
                min_height = peak_threshold

            for target, peak_path in pending_peaks.items():
                peaks = detect_peaks(
                    traces[target],
                    min_height=min_height,
                    min_area=peak_min_area,
                    min_points=peak_min_points,
                    baseline=peak_baseline,
                )
                written += int(
                    write_peaks(peak_path, peaks, overwrite, log=logs)
                )
    except Exception as exc:  # Continue the batch and report all failures.
        return written, str(exc), logs or []
    return written, None, logs or []


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    folder = args.folder.expanduser().resolve()
    if not folder.is_dir():
        print(f"ERROR: Folder not found: {folder}", file=sys.stderr)
        return 2
    if args.tolerance_ppm is not None and args.tolerance_ppm <= 0:
        print("ERROR: --tolerance-ppm must be positive", file=sys.stderr)
        return 2
    if args.tolerance_da is not None and args.tolerance_da <= 0:
        print("ERROR: --tolerance-da must be positive", file=sys.stderr)
        return 2
    if args.workers < 1:
        print("ERROR: --workers must be at least 1", file=sys.stderr)
        return 2
    if args.peak_min_area < 0:
        print("ERROR: --peak-min-area must be non-negative", file=sys.stderr)
        return 2
    if args.peak_min_points < 1:
        print("ERROR: --peak-min-points must be at least 1", file=sys.stderr)
        return 2

    output_dir = (
        args.output_dir.expanduser().resolve()
        if args.output_dir
        else folder / "data"
    )
    peak_dir = (
        args.peak_dir.expanduser().resolve()
        if args.peak_dir
        else default_peak_dir(output_dir)
    )
    output_dir.mkdir(parents=True, exist_ok=True)

    pattern = "**/*.wiff2" if args.recursive else "*.wiff2"
    files = sorted(
        (p for p in folder.glob(pattern) if p.is_file()),
        key=lambda p: p.name.casefold(),
    )
    if not files:
        print(f"ERROR: No .wiff2 files found in {folder}", file=sys.stderr)
        return 1

    try:
        msconvert = find_msconvert(args.msconvert)
    except FileNotFoundError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2

    mz_window = compute_mz_window(
        args.targets, args.tolerance_da, args.tolerance_ppm
    )
    workers = min(args.workers, len(files))

    print(f"Input:      {folder}")
    print(f"Output:     {output_dir}")
    if args.threshold is not None:
        print(f"Peaks:      {peak_dir}")
        print(f"Threshold:  {args.threshold}")
    print(f"msconvert:  {msconvert}")
    print("Targets:    " + ", ".join(t.display for t in args.targets))
    if args.tolerance_ppm is not None:
        print(f"Tolerance:  +/-{args.tolerance_ppm:g} ppm")
    else:
        print(f"Tolerance:  +/-{args.tolerance_da:g} Da")
    print(f"m/z window: {mz_window[0]:.4f} - {mz_window[1]:.4f}")
    print(f"Workers:    {workers}")
    print(f"WIFF2 files: {len(files)}")

    failures = 0
    written = 0
    if workers == 1:
        for index, source in enumerate(files, start=1):
            print(f"[{index}/{len(files)}] {source.name}", flush=True)
            file_written, error, _ = process_wiff2(
                source=source,
                output_dir=output_dir,
                msconvert=msconvert,
                targets=args.targets,
                tolerance_da=args.tolerance_da,
                tolerance_ppm=args.tolerance_ppm,
                mz_window=mz_window,
                centroid=args.centroid,
                overwrite=args.overwrite,
                buffer_logs=False,
                peak_threshold=args.threshold,
                peak_min_area=args.peak_min_area,
                peak_min_points=args.peak_min_points,
                peak_baseline=args.peak_baseline,
                peak_dir=peak_dir,
            )
            written += file_written
            if error is not None:
                failures += 1
                print(f"  ERROR: {error}", file=sys.stderr, flush=True)
    else:
        print_lock = threading.Lock()
        completed = 0
        with ThreadPoolExecutor(max_workers=workers) as executor:
            future_map = {
                executor.submit(
                    process_wiff2,
                    source=source,
                    output_dir=output_dir,
                    msconvert=msconvert,
                    targets=args.targets,
                    tolerance_da=args.tolerance_da,
                    tolerance_ppm=args.tolerance_ppm,
                    mz_window=mz_window,
                    centroid=args.centroid,
                    overwrite=args.overwrite,
                    buffer_logs=True,
                    peak_threshold=args.threshold,
                    peak_min_area=args.peak_min_area,
                    peak_min_points=args.peak_min_points,
                    peak_baseline=args.peak_baseline,
                    peak_dir=peak_dir,
                ): source
                for source in files
            }
            for future in as_completed(future_map):
                source = future_map[future]
                file_written, error, logs = future.result()
                written += file_written
                completed += 1
                with print_lock:
                    print(f"[{completed}/{len(files)}] {source.name}", flush=True)
                    for line in logs:
                        print(line, flush=True)
                    if error is not None:
                        failures += 1
                        print(f"  ERROR: {error}", file=sys.stderr, flush=True)

    print(f"Finished: {written} file(s) written, {failures} WIFF2 failure(s)")
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
