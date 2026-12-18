/**
 * Pure client-side chromatogram parser, color generator, and SVG renderer.
 * Mirrors plot_chrom_ui.py so exported SVGs and list.txt files stay identical.
 */

const SPLIT_RE = /[\t ,]+/;
const HEX_COLOR_RE = /^#(?:[0-9a-fA-F]{3}|[0-9a-fA-F]{6})$/;
const NAMED_COLORS = new Set([
  "black", "white", "red", "green", "blue", "orange", "purple", "brown",
  "pink", "gray", "grey", "olive", "cyan", "magenta", "teal", "navy",
  "maroon", "gold", "crimson", "indigo", "coral", "darkgreen", "darkblue",
  "darkred", "royalblue", "steelblue", "forestgreen", "darkorange",
]);

export function stemOf(filename) {
  const base = String(filename || "").split(/[\\/]/).pop() || "";
  const idx = base.lastIndexOf(".");
  return idx > 0 ? base.slice(0, idx) : base;
}

export function sanitizeOutname(raw) {
  let name = String(raw || "").trim() || "chromatogram-sum";
  if (name.toLowerCase().endsWith(".svg")) {
    name = name.slice(0, -4);
  } else if (name.toLowerCase().endsWith("-list.txt")) {
    name = name.slice(0, -9);
  } else if (name.toLowerCase().endsWith(".txt")) {
    name = name.slice(0, -4);
  }
  return name.replace(/[<>:"/\\|?*]+/g, "_").trim() || "chromatogram-sum";
}

export function isValidColor(color) {
  const c = String(color || "").trim();
  return HEX_COLOR_RE.test(c) || NAMED_COLORS.has(c.toLowerCase());
}

export function escapeXml(text) {
  return String(text)
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&apos;");
}

function cleanColName(name) {
  return String(name || "").trim().toLowerCase();
}

function isTimeCol(name) {
  return name === "time" || name === "retention time" || name === "rt" || name.includes("retention");
}

function isMassChargeCol(name) {
  const compact = name.replace(/[ _\-/]/g, "");
  return name === "mass/charge" || name === "m/z" || name === "mz" || (compact.includes("mass") && compact.includes("charge"));
}

function inferXLabel(xKind, columnName) {
  if (xKind === "time") return "Retention time (min)";
  if (xKind === "mass_charge") return "Mass/Charge (m/z)";
  return String(columnName || "").trim() || "X";
}

function splitRow(line) {
  if (line.includes("\t")) {
    const parts = line.split("\t").map((p) => p.trim()).filter((p) => p !== "");
    if (parts.length >= 2) return parts;
  }
  return line.trim().split(SPLIT_RE).filter(Boolean);
}

/**
 * Parse a 2-column chromatogram/spectrum text string.
 * @param {string} rawText
 * @returns {{ x: number[], y: number[], x_kind: string, x_label: string }}
 */
export function parseChromatogramText(rawText) {
  const text = String(rawText || "").replace(/^\uFEFF/, "");
  const lines = text.split(/\r?\n/);

  let xIdx = 0;
  let yIdx = 1;
  let xKind = "other";
  let xColName = "X";
  let headerChecked = false;
  let xs = [];
  let ys = [];

  for (const raw of lines) {
    const line = raw.trim();
    if (!line || line.startsWith("#")) continue;
    const parts = splitRow(line);
    if (parts.length < 2) continue;

    if (!headerChecked) {
      headerChecked = true;
      const p0 = Number(parts[0]);
      const p1 = Number(parts[1]);
      if (!Number.isFinite(p0) || !Number.isFinite(p1)) {
        const colsLower = parts.map(cleanColName);
        xColName = parts[0];
        for (let i = 0; i < colsLower.length; i++) {
          if (isTimeCol(colsLower[i])) {
            xIdx = i;
            xColName = parts[i];
            xKind = "time";
            break;
          }
        }
        if (xKind === "other") {
          for (let i = 0; i < colsLower.length; i++) {
            if (isMassChargeCol(colsLower[i])) {
              xIdx = i;
              xColName = parts[i];
              xKind = "mass_charge";
              break;
            }
          }
        }
        const intenIdx = colsLower.indexOf("intensity");
        if (intenIdx >= 0) yIdx = intenIdx;
        continue;
      }
    }

    if (Math.max(xIdx, yIdx) >= parts.length) continue;
    const xv = Number(parts[xIdx]);
    const yv = Number(parts[yIdx]);
    if (Number.isFinite(xv) && Number.isFinite(yv)) {
      xs.push(xv);
      ys.push(yv);
    }
  }

  let needsSort = false;
  for (let i = 0; i < xs.length - 1; i++) {
    if (xs[i] > xs[i + 1]) {
      needsSort = true;
      break;
    }
  }
  if (needsSort) {
    const pairs = xs.map((x, i) => [x, ys[i]]).sort((a, b) => a[0] - b[0]);
    xs = pairs.map((p) => p[0]);
    ys = pairs.map((p) => p[1]);
  }

  return {
    x: xs,
    y: ys,
    x_kind: xKind,
    x_label: inferXLabel(xKind, xColName),
  };
}

/**
 * Parse a list.txt file (file<TAB>label<TAB>color).
 * @param {string} rawText
 * @returns {Array<{ file: string, label: string, color: string }>}
 */
export function parseListText(rawText) {
  const text = String(rawText || "").replace(/^\uFEFF/, "");
  const entries = [];
  for (const raw of text.split(/\r?\n/)) {
    const line = raw.trim();
    if (!line || line.startsWith("#")) continue;
    const fields = raw.split("\t").slice(0, 3).map((p) => p.trim());
    const filePart = fields[0] || "";
    const labelPart = fields[1] || "";
    const colorPart = fields[2] || "";
    const baseName = filePart.split(/[\\/]/).pop() || filePart;
    if (!baseName) continue;
    entries.push({
      file: baseName,
      label: labelPart,
      color: colorPart && isValidColor(colorPart) ? colorPart : "",
    });
  }
  return entries;
}

export function buildItemsWithEntries(fileNames, existingEntries) {
  const sortedNames = [...fileNames].sort((a, b) =>
    a.toLowerCase().localeCompare(b.toLowerCase())
  );
  const lowerMap = new Map(sortedNames.map((name) => [name.toLowerCase(), name]));
  const ordered = [];
  const seen = new Set();

  for (const entry of existingEntries || []) {
    const matched = lowerMap.get(entry.file.toLowerCase());
    if (matched && !seen.has(matched)) {
      seen.add(matched);
      ordered.push({
        file: matched,
        selected: true,
        label: entry.label || stemOf(matched),
        color: entry.color || "",
      });
    }
  }

  const hasEntries = Boolean(existingEntries && existingEntries.length > 0);
  for (const name of sortedNames) {
    if (!seen.has(name)) {
      ordered.push({
        file: name,
        selected: !hasEntries,
        label: stemOf(name),
        color: "",
      });
    }
  }
  return ordered;
}

export function normalizeTrace(xs, ys, mode) {
  if (mode === "none" || !ys.length) return ys.slice();
  if (mode === "max") {
    let m = -Infinity;
    for (const v of ys) if (v > m) m = v;
    return Number.isFinite(m) && m !== 0 ? ys.map((v) => v / m) : ys.slice();
  }
  if (mode === "area") {
    if (xs.length < 2) return ys.slice();
    let area = 0;
    for (let i = 0; i < xs.length - 1; i++) {
      area += 0.5 * (ys[i] + ys[i + 1]) * (xs[i + 1] - xs[i]);
    }
    return Number.isFinite(area) && area !== 0 ? ys.map((v) => v / area) : ys.slice();
  }
  throw new Error(`Unknown normalize mode: ${mode}`);
}

function mulberry32(seed) {
  let a = (Number(seed) || 1) >>> 0;
  return function rng() {
    a = (a + 0x6d2b79f5) >>> 0;
    let t = Math.imul(a ^ (a >>> 15), 1 | a);
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

function hlsToRgb(h, l, s) {
  if (s === 0) return [l, l, l];
  const q = l < 0.5 ? l * (1 + s) : l + s - l * s;
  const p = 2 * l - q;
  const hue2rgb = (t) => {
    let tt = t;
    if (tt < 0) tt += 1;
    if (tt > 1) tt -= 1;
    if (tt < 1 / 6) return p + (q - p) * 6 * tt;
    if (tt < 1 / 2) return q;
    if (tt < 2 / 3) return p + (q - p) * (2 / 3 - tt) * 6;
    return p;
  };
  return [hue2rgb(h + 1 / 3), hue2rgb(h), hue2rgb(h - 1 / 3)];
}

export function generateDistinctColors(count, usedColors = new Set(), seed = null) {
  if (count <= 0) return [];
  const avoid = new Set([...usedColors].map((c) => String(c || "").trim().toLowerCase()).filter(Boolean));
  const rng = seed !== null && seed !== undefined ? mulberry32(seed) : Math.random;
  let hue = rng();
  const goldenRatio = 0.618033988749895;
  const colors = [];
  let attempts = 0;
  const maxAttempts = count * 20 + 50;

  while (colors.length < count && attempts < maxAttempts) {
    attempts++;
    hue = (hue + goldenRatio) % 1.0;
    const sat = 0.64 + rng() * 0.22;
    const light = 0.35 + rng() * 0.15;
    const [r, g, b] = hlsToRgb(hue, light, sat);
    const toHex = (v) => Math.round(v * 255).toString(16).padStart(2, "0");
    const hex = `#${toHex(r)}${toHex(g)}${toHex(b)}`;
    if (!avoid.has(hex)) {
      avoid.add(hex);
      colors.push(hex);
    }
  }
  return colors;
}

export function niceTicks(vmin, vmax, targetCount = 6) {
  const span = vmax - vmin;
  if (!(span > 0) || !Number.isFinite(span)) return [vmin];
  const rawStep = span / Math.max(2, targetCount);
  const exp = Math.floor(Math.log10(rawStep));
  const mag = 10 ** exp;
  const frac = rawStep / mag;
  let niceFrac;
  if (frac <= 1.0) niceFrac = 1.0;
  else if (frac <= 2.0) niceFrac = 2.0;
  else if (frac <= 2.5) niceFrac = 2.5;
  else if (frac <= 5.0) niceFrac = 5.0;
  else niceFrac = 10.0;
  const step = niceFrac * mag;

  const start = Math.ceil((vmin - 1e-12 * span) / step) * step;
  const ticks = [];
  let val = start;
  let guard = 0;
  while (val <= vmax + 1e-12 * span && guard < 100) {
    ticks.push(Math.abs(val) < 1e-12 * step ? 0.0 : val);
    val += step;
    guard++;
  }
  return ticks.length ? ticks : [vmin, vmax];
}

export function formatTick(val) {
  if (Math.abs(val) < 1e-12) return "0";
  if (Math.abs(val - Math.round(val)) < 1e-9) return String(Math.round(val));
  return Number(val.toPrecision(6)).toString();
}

export function formatYTick(val, maxVal) {
  const v = Math.abs(val) < 1e-12 ? 0.0 : val;
  if (maxVal >= 1000.0) {
    const expStr = v.toExponential(1).toUpperCase();
    const [mantissa, exp] = expStr.split("E");
    const sign = exp.startsWith("-") ? "-" : "+";
    const digits = exp.replace(/^[+-]/, "").padStart(2, "0");
    return `${mantissa}E ${sign}${digits}`;
  }
  return formatTick(v);
}

export function buildListContent(options, resolvedColors = {}) {
  const selected = (options.items || []).filter((i) => i.selected);
  if (!selected.length) {
    throw new Error("list.txt に書き出すファイルが選択されていません。");
  }
  const overlayMode = options.overlay_mode || "group";
  const allOverlayLabel = String(options.all_overlay_label || "").trim() || "Overlay";
  const lines = [];

  for (const item of selected) {
    const fname = String(item.file || "").trim();
    const label = overlayMode === "all"
      ? allOverlayLabel
      : (String(item.label || "").trim() || stemOf(fname));
    const color = String(item.color || "").trim() || String(resolvedColors[fname] || "").trim();
    if (color) {
      lines.push(`${fname}\t${label}\t${color}`);
    } else if (label !== stemOf(fname)) {
      lines.push(`${fname}\t${label}`);
    } else {
      lines.push(fname);
    }
  }
  return { content: `${lines.join("\r\n")}\r\n`, count: lines.length };
}

/**
 * Render an editable SVG + hover metadata from parsed chromatograms in memory.
 * @param {object} options
 * @param {Map<string, {x:number[], y:number[], x_kind:string, x_label:string}>} chromMap
 */
export function renderChromatogramSvg(options, chromMap) {
  const selected = (options.items || []).filter((i) => i.selected);
  if (!selected.length) {
    throw new Error("描画するファイルが 1 つも選択されていません。");
  }

  const overlayMode = String(options.overlay_mode || "group");
  if (!["none", "all", "group"].includes(overlayMode)) {
    throw new Error(`Invalid overlay_mode: ${overlayMode}`);
  }

  const singleTraceBlack = Boolean(options.single_trace_black);
  const showLegend = options.show_legend !== false;
  const showYaxis = options.show_yaxis !== false;
  const normalize = String(options.normalize || "none");
  const linewidth = Math.max(0.2, Number(options.linewidth) || 2.0);
  const decimate = Math.max(1, parseInt(options.decimate, 10) || 1);
  const figWidthIn = Math.max(3.0, Math.min(30.0, Number(options.figwidth) || 9.0));
  const rowHeightIn = Math.max(0.5, Math.min(10.0, Number(options.rowheight) || 1.2));
  const xlabelOverride = String(options.xlabel || "").trim() || null;
  const ylabelOverride = String(options.ylabel || "").trim() || null;
  const allOverlayLabel = String(options.all_overlay_label || "").trim() || "Overlay";

  const parseOptFloat = (val) => {
    if (val === null || val === undefined || String(val).trim() === "") return null;
    const n = Number(val);
    if (!Number.isFinite(n)) throw new Error(`無効な数値です: ${val}`);
    return n;
  };
  const xmin = parseOptFloat(options.xmin);
  const xmax = parseOptFloat(options.xmax);
  const ymaxOverride = parseOptFloat(options.ymax);
  if (ymaxOverride !== null && ymaxOverride <= 0) {
    throw new Error("Intensity 上限 (ymax) は 0 より大きい値を指定してください。");
  }
  const colorSeed = options.color_seed !== undefined && options.color_seed !== null
    ? Number(options.color_seed)
    : null;

  const loaded = [];
  const xKinds = [];
  const xLabels = [];
  let dataXmin = null;
  let dataXmax = null;

  for (const item of selected) {
    const fname = String(item.file || "").trim();
    const chrom = chromMap.get(fname);
    if (!chrom) throw new Error(`ファイルデータが見つかりません: ${fname}`);
    loaded.push({ item, chrom });
    if (chrom.x_kind !== "other") {
      xKinds.push(chrom.x_kind);
      xLabels.push(chrom.x_label);
    }
    if (chrom.x.length) {
      const lo = chrom.x[0];
      const hi = chrom.x[chrom.x.length - 1];
      dataXmin = dataXmin === null ? lo : Math.min(dataXmin, lo);
      dataXmax = dataXmax === null ? hi : Math.max(dataXmax, hi);
    }
  }

  const knownKinds = [...new Set(xKinds)].sort();
  if (knownKinds.includes("time") && knownKinds.includes("mass_charge")) {
    throw new Error("Time 列のファイルと Mass/Charge 列のファイルは混在できません。");
  }
  if (dataXmin === null || dataXmax === null) {
    throw new Error("数値データが見つかりませんでした。");
  }

  const xKind = knownKinds[0] || "other";
  const plotXmin = xmin !== null ? xmin : (xKind === "time" ? 0.0 : dataXmin);
  const plotXmax = xmax !== null ? xmax : (xKind === "time" ? 10.0 : dataXmax);
  if (plotXmax <= plotXmin) {
    throw new Error(`X 範囲が不正です: ${plotXmin} ～ ${plotXmax}`);
  }
  const xlabel = xlabelOverride || (xLabels[0] || "X");

  // Group traces preserving first-seen order
  const groups = new Map();
  const groupDisplayLabels = new Map();

  if (overlayMode === "none") {
    loaded.forEach((entry, idx) => {
      const key = `__row_${idx}`;
      const label = String(entry.item.label || "").trim() || stemOf(entry.item.file);
      groups.set(key, [entry]);
      groupDisplayLabels.set(key, label);
    });
  } else if (overlayMode === "all") {
    groups.set("__all", loaded.slice());
    groupDisplayLabels.set("__all", allOverlayLabel);
  } else {
    for (const entry of loaded) {
      const label = String(entry.item.label || "").trim() || stemOf(entry.item.file);
      if (!groups.has(label)) groups.set(label, []);
      groups.get(label).push(entry);
      groupDisplayLabels.set(label, label);
    }
  }

  // Resolve colors
  const usedColors = new Set();
  let missingSlots = 0;
  for (const [, traces] of groups) {
    for (const { item } of traces) {
      const explicit = String(item.color || "").trim();
      if (explicit) {
        if (!isValidColor(explicit)) {
          throw new Error(`無効な色指定です: ${explicit} (${item.file})`);
        }
        usedColors.add(explicit.toLowerCase());
      } else if (!(singleTraceBlack && traces.length === 1)) {
        missingSlots++;
      }
    }
  }
  const autoPalette = generateDistinctColors(missingSlots, usedColors, colorSeed);
  let autoIdx = 0;

  const resolvedColors = {};
  const processed = new Map();
  let globalYmin = 0.0;
  let globalYmax = 0.0;
  let anyPoints = false;

  for (const [key, traces] of groups) {
    const rowData = [];
    for (const { item, chrom } of traces) {
      const explicit = String(item.color || "").trim();
      let color;
      if (explicit) color = explicit;
      else if (singleTraceBlack && traces.length === 1) color = "#000000";
      else color = autoPalette[autoIdx++] || "#2563eb";

      const fname = String(item.file);
      resolvedColors[fname] = color;

      let xs = [];
      let rawYs = [];
      for (let i = 0; i < chrom.x.length; i++) {
        const xv = chrom.x[i];
        if (xv >= plotXmin && xv <= plotXmax) {
          xs.push(xv);
          rawYs.push(chrom.y[i]);
        }
      }
      if (decimate > 1) {
        const dxs = [];
        const dys = [];
        for (let i = 0; i < xs.length; i += decimate) {
          dxs.push(xs[i]);
          dys.push(rawYs[i]);
        }
        xs = dxs;
        rawYs = dys;
      }
      const ys = normalizeTrace(xs, rawYs, normalize);
      if (ys.length) {
        anyPoints = true;
        for (const v of ys) {
          if (Number.isFinite(v)) {
            if (v < globalYmin) globalYmin = v;
            if (v > globalYmax) globalYmax = v;
          }
        }
      }
      rowData.push({
        traceName: stemOf(fname),
        fname,
        color,
        xs,
        ys,
        rawYs,
      });
    }
    processed.set(key, rowData);
  }

  if (!anyPoints) {
    throw new Error(`指定範囲 (${plotXmin} ～ ${plotXmax}) にデータ点がありません。`);
  }

  const ymin = globalYmin < 0 ? globalYmin * 1.02 : 0.0;
  let ymax = ymaxOverride !== null ? ymaxOverride : (globalYmax > 0 ? globalYmax * 1.02 : 1.0);
  if (!Number.isFinite(ymax) || ymax <= ymin) ymax = ymin + 1.0;

  // Layout geometry (1 pt = 1/72 in)
  const pxPerIn = 72.0;
  const plotW = figWidthIn * pxPerIn;
  const rowH = rowHeightIn * pxPerIn;
  const gapRatio = 0.15;
  const rowGap = rowH * gapRatio;

  const groupKeys = [...groups.keys()];
  const nRows = groupKeys.length;
  const ySpan = ymax - ymin;
  const rowStepY = ySpan * (1.0 + gapRatio);
  const totalYmin = ymin;
  const totalYmax = (nRows - 1) * rowStepY + ymax;
  const totalYSpan = totalYmax - totalYmin;

  const ylabel = ylabelOverride || (
    normalize === "none" ? "Intensity (cps)" : `Normalized intensity (${normalize})`
  );

  let maxLabelChars = 1;
  for (const lbl of groupDisplayLabels.values()) {
    if (lbl.length > maxLabelChars) maxLabelChars = lbl.length;
  }
  const padLeft = showYaxis ? 108.0 : 18.0;
  const padTop = 18.0;
  const padRight = Math.max(120.0, Math.min(320.0, maxLabelChars * 10.5 + 32.0));
  const axisOffset = showYaxis ? 0.0 : 6.0;
  const padBottom = 66.0;

  const totalPlotH = nRows * rowH + Math.max(0, nRows - 1) * rowGap;
  const totalW = padLeft + plotW + padRight;
  const totalH = padTop + totalPlotH + padBottom;
  const xSpan = plotXmax - plotXmin;

  const mapX = (xv) => padLeft + ((xv - plotXmin) / xSpan) * plotW;
  const mapYGlobal = (yStacked) => {
    const clamped = Math.max(totalYmin, Math.min(totalYmax, yStacked));
    return padTop + totalPlotH - ((clamped - totalYmin) / totalYSpan) * totalPlotH;
  };

  const svgParts = [
    '<?xml version="1.0" encoding="UTF-8"?>',
    `<svg xmlns="http://www.w3.org/2000/svg" width="${totalW.toFixed(2)}pt" height="${totalH.toFixed(2)}pt" viewBox="0 0 ${totalW.toFixed(2)} ${totalH.toFixed(2)}">`,
    "  <defs>",
    "    <style>",
    '      .chrom-label { font-family: "DejaVu Sans", "Segoe UI", Arial, sans-serif; font-size: 16px; fill: #000000; }',
    '      .axis-tick { font-family: "DejaVu Sans", "Segoe UI", Arial, sans-serif; font-size: 14px; fill: #000000; }',
    '      .axis-title { font-family: "DejaVu Sans", "Segoe UI", Arial, sans-serif; font-size: 17px; fill: #000000; }',
    '      .legend-text { font-family: "DejaVu Sans", "Segoe UI", Arial, sans-serif; font-size: 11px; fill: #222222; }',
    "    </style>",
    "  </defs>",
  ];

  const hoverRows = [];

  groupKeys.forEach((key, rowIdx) => {
    const yOffset = (nRows - 1 - rowIdx) * rowStepY;
    const rowBottom = mapYGlobal(yOffset + ymin);
    const rowTop = mapYGlobal(yOffset + ymax);
    const displayLabel = groupDisplayLabels.get(key);
    const traces = processed.get(key);

    const mapY = (yv) => {
      const clamped = Math.max(ymin, Math.min(ymax, yv));
      return mapYGlobal(yOffset + clamped);
    };

    svgParts.push(`  <g id="row-${rowIdx + 1}" data-label="${escapeXml(displayLabel)}">`);

    const hoverTraces = [];
    for (const tr of traces) {
      if (!tr.xs.length) continue;
      const pts = [];
      for (let i = 0; i < tr.xs.length; i++) {
        pts.push(`${mapX(tr.xs[i]).toFixed(2)},${mapY(tr.ys[i]).toFixed(2)}`);
      }
      svgParts.push(
        `    <polyline fill="none" stroke="${escapeXml(tr.color)}" stroke-width="${linewidth}" stroke-linejoin="round" stroke-linecap="round" points="${pts.join(" ")}" data-trace="${escapeXml(tr.traceName)}" />`
      );
      hoverTraces.push({
        name: tr.traceName,
        file: tr.fname,
        color: tr.color,
        x: tr.xs,
        y: tr.ys,
        raw_y: tr.rawYs,
      });
    }

    hoverRows.push({
      label: displayLabel,
      top: Number(rowTop.toFixed(3)),
      bottom: Number(rowBottom.toFixed(3)),
      y_offset: yOffset,
      traces: hoverTraces,
    });

    const labelX = padLeft + plotW + 8.0;
    const labelY = mapY(ymin + 0.02 * ySpan);
    svgParts.push(
      `    <text class="chrom-label" x="${labelX.toFixed(2)}" y="${labelY.toFixed(2)}" text-anchor="start" dominant-baseline="auto">${escapeXml(displayLabel)}</text>`
    );

    if (showLegend && traces.length > 1) {
      const legX = padLeft + plotW - 6.0;
      traces.forEach((tr, tIdx) => {
        const ly = rowTop + 12.0 + tIdx * 14.0;
        if (ly > rowBottom - 4.0) return;
        svgParts.push(
          `    <line x1="${(legX - 22.0).toFixed(2)}" y1="${(ly - 3.5).toFixed(2)}" x2="${(legX - 6.0).toFixed(2)}" y2="${(ly - 3.5).toFixed(2)}" stroke="${escapeXml(tr.color)}" stroke-width="${Math.max(1.8, linewidth)}" stroke-linecap="round" />`
        );
        svgParts.push(
          `    <text class="legend-text" x="${(legX - 26.0).toFixed(2)}" y="${ly.toFixed(2)}" text-anchor="end">${escapeXml(tr.traceName)}</text>`
        );
      });
    }

    svgParts.push("  </g>");
  });

  // Continuous left Y-axis
  if (showYaxis) {
    svgParts.push('  <g id="y-axis">');
    svgParts.push(
      `    <line x1="${padLeft.toFixed(2)}" y1="${padTop.toFixed(2)}" x2="${padLeft.toFixed(2)}" y2="${(padTop + totalPlotH).toFixed(2)}" stroke="#000000" stroke-width="1.2" />`
    );
    const yTicks = niceTicks(totalYmin, totalYmax, Math.max(4, Math.min(8, nRows + 2)));
    for (const tick of yTicks) {
      const ty = mapYGlobal(tick);
      svgParts.push(
        `    <line x1="${(padLeft - 5.0).toFixed(2)}" y1="${ty.toFixed(2)}" x2="${padLeft.toFixed(2)}" y2="${ty.toFixed(2)}" stroke="#000000" stroke-width="1.2" />`
      );
      svgParts.push(
        `    <text class="axis-tick" x="${(padLeft - 8.0).toFixed(2)}" y="${(ty + 4.5).toFixed(2)}" text-anchor="end">${escapeXml(formatYTick(tick, totalYmax))}</text>`
      );
    }
    if (yTicks.length >= 2) {
      const step = yTicks[1] - yTicks[0];
      let minor = yTicks[0] - 0.5 * step;
      let guard = 0;
      while (minor <= totalYmax + 1e-12 * totalYSpan && guard < 200) {
        if (minor >= totalYmin - 1e-12 * totalYSpan && minor <= totalYmax + 1e-12 * totalYSpan) {
          const my = mapYGlobal(minor);
          svgParts.push(
            `    <line x1="${(padLeft - 3.0).toFixed(2)}" y1="${my.toFixed(2)}" x2="${padLeft.toFixed(2)}" y2="${my.toFixed(2)}" stroke="#000000" stroke-width="1.0" />`
          );
        }
        minor += step;
        guard++;
      }
    }
    const yMid = padTop + totalPlotH / 2.0;
    svgParts.push(
      `    <text class="axis-title" x="20.00" y="${yMid.toFixed(2)}" text-anchor="middle" transform="rotate(-90 20.00 ${yMid.toFixed(2)})">${escapeXml(ylabel)}</text>`
    );
    svgParts.push("  </g>");
  }

  // Bottom X-axis
  const axisY = padTop + totalPlotH + axisOffset;
  svgParts.push('  <g id="x-axis">');
  svgParts.push(
    `    <line x1="${padLeft.toFixed(2)}" y1="${axisY.toFixed(2)}" x2="${(padLeft + plotW).toFixed(2)}" y2="${axisY.toFixed(2)}" stroke="#000000" stroke-width="1.2" />`
  );
  for (const tick of niceTicks(plotXmin, plotXmax)) {
    const tx = mapX(tick);
    svgParts.push(
      `    <line x1="${tx.toFixed(2)}" y1="${axisY.toFixed(2)}" x2="${tx.toFixed(2)}" y2="${(axisY + 5.0).toFixed(2)}" stroke="#000000" stroke-width="1.2" />`
    );
    svgParts.push(
      `    <text class="axis-tick" x="${tx.toFixed(2)}" y="${(axisY + 23.0).toFixed(2)}" text-anchor="middle">${escapeXml(formatTick(tick))}</text>`
    );
  }
  svgParts.push(
    `    <text class="axis-title" x="${(padLeft + plotW / 2.0).toFixed(2)}" y="${(axisY + 50.0).toFixed(2)}" text-anchor="middle">${escapeXml(xlabel)}</text>`
  );
  svgParts.push("  </g>");
  svgParts.push("</svg>\n");

  return {
    svg: svgParts.join("\n"),
    resolved_colors: resolvedColors,
    row_count: nRows,
    trace_count: loaded.length,
    xmin: plotXmin,
    xmax: plotXmax,
    ymax,
    xlabel,
    hover_meta: {
      pad_left: padLeft,
      plot_w: plotW,
      pad_top: padTop,
      row_h: rowH,
      row_gap: rowGap,
      total_w: totalW,
      total_h: totalH,
      xmin: plotXmin,
      xmax: plotXmax,
      ymin,
      ymax,
      x_kind: xKind,
      xlabel,
      normalize,
      rows: hoverRows,
    },
  };
}
