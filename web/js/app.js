import {
  buildItemsWithEntries,
  buildListContent,
  renderChromatogramSvg,
  sanitizeOutname,
  stemOf,
} from "./chrom.js";
import {
  loadFromFileList,
  openFolderWithPicker,
  saveFilesDirectly,
  saveListDirectly,
  supportsDirectoryPicker,
  triggerDownload,
} from "./fs.js";

const SVG_NS = "http://www.w3.org/2000/svg";

const state = {
  folderLabel: "",
  chromMap: new Map(),     // file -> { x, y, x_kind, x_label }
  configLists: new Map(),  // listFilename -> entries[]
  baseHandle: null,        // FileSystemDirectoryHandle (Chrome/Edge)
  canDirectSave: false,
  items: [],               // { file, selected, label, color }
  visibleIndices: [],
  lastAnchorFile: null,
  resolvedColors: {},
  hoverMeta: null,
  colorSeed: Math.floor(Math.random() * 1e9),
  lastSvg: "",
  previewTimer: null,
  dragIndex: null,
};

const $ = (id) => document.getElementById(id);

function setStatus(text, kind = "") {
  const el = $("statusText");
  el.textContent = text;
  el.className = kind === "error" ? "status-error" : kind === "ok" ? "status-ok" : "";
}

function escapeHtml(text) {
  return String(text)
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

function formatNumber(val, decimals = 4) {
  if (!Number.isFinite(val)) return "-";
  if (Math.abs(val) >= 1000) {
    return val.toLocaleString("en-US", { maximumFractionDigits: 2 });
  }
  if (Math.abs(val) < 1e-12) return "0";
  if (Math.abs(val) < 0.01) return val.toExponential(2);
  return Number(val.toFixed(decimals)).toString();
}

function nearestIndex(arr, target) {
  let lo = 0;
  let hi = arr.length - 1;
  if (hi <= 0) return 0;
  if (target <= arr[0]) return 0;
  if (target >= arr[hi]) return hi;
  while (lo < hi) {
    const mid = (lo + hi) >> 1;
    if (arr[mid] < target) lo = mid + 1;
    else hi = mid;
  }
  return Math.abs(arr[lo] - target) < Math.abs(arr[lo - 1] - target) ? lo : lo - 1;
}

function getOverlayMode() {
  const checked = document.querySelector('input[name="overlayMode"]:checked');
  return checked ? checked.value : "group";
}

function buildPlotOptions() {
  return {
    outname: sanitizeOutname($("outnameInput").value),
    overlay_mode: getOverlayMode(),
    all_overlay_label: $("allOverlayLabel").value.trim() || "Overlay",
    single_trace_black: $("singleBlackCheck").checked,
    show_legend: $("showLegendCheck").checked,
    show_yaxis: $("showYaxisCheck").checked,
    xmin: $("xminInput").value,
    xmax: $("xmaxInput").value,
    ymax: $("ymaxInput").value,
    normalize: $("normalizeSelect").value,
    linewidth: parseFloat($("linewidthInput").value || "2.0"),
    figwidth: parseFloat($("figwidthInput").value || "9.0"),
    rowheight: parseFloat($("rowheightInput").value || "1.2"),
    decimate: parseInt($("decimateInput").value || "1", 10),
    xlabel: $("xlabelInput").value.trim(),
    ylabel: $("ylabelInput").value.trim(),
    color_seed: state.colorSeed,
    items: state.items,
  };
}

function clearHoverDisplay() {
  const layer = document.getElementById("hover-overlay-layer");
  if (layer) layer.innerHTML = "";
  const tip = $("hoverTooltip");
  if (tip) tip.style.display = "none";
}

function bindPreviewHover() {
  clearHoverDisplay();
  const meta = state.hoverMeta;
  const svgEl = $("previewContainer").querySelector("svg");
  const tip = $("hoverTooltip");
  if (!meta || !svgEl || !tip) return;

  let layer = svgEl.querySelector("#hover-overlay-layer");
  if (!layer) {
    layer = document.createElementNS(SVG_NS, "g");
    layer.setAttribute("id", "hover-overlay-layer");
    layer.setAttribute("pointer-events", "none");
    svgEl.appendChild(layer);
  }

  const xSpan = meta.xmax - meta.xmin;
  const ySpan = meta.ymax - meta.ymin;
  if (!(xSpan > 0) || !(ySpan > 0)) return;

  const mapX = (xv) => meta.pad_left + ((xv - meta.xmin) / xSpan) * meta.plot_w;
  const mapY = (yv, row) => {
    const clamped = Math.max(meta.ymin, Math.min(meta.ymax, yv));
    return row.bottom - ((clamped - meta.ymin) / ySpan) * (row.bottom - row.top);
  };

  const clientToSvg = (clientX, clientY) => {
    const ctm = svgEl.getScreenCTM();
    if (ctm) {
      const pt = svgEl.createSVGPoint();
      pt.x = clientX;
      pt.y = clientY;
      const svgPt = pt.matrixTransform(ctm.inverse());
      return { vx: svgPt.x, vy: svgPt.y };
    }
    const rect = svgEl.getBoundingClientRect();
    return {
      vx: ((clientX - rect.left) / rect.width) * meta.total_w,
      vy: ((clientY - rect.top) / rect.height) * meta.total_h,
    };
  };

  svgEl.addEventListener("mouseleave", clearHoverDisplay);
  svgEl.addEventListener("mousemove", (e) => {
    const { vx, vy } = clientToSvg(e.clientX, e.clientY);

    if (vx < meta.pad_left || vx > meta.pad_left + meta.plot_w) {
      clearHoverDisplay();
      return;
    }
    const row = meta.rows.find((r) => vy >= r.top - 6 && vy <= r.bottom + 6);
    if (!row || !row.traces.length) {
      clearHoverDisplay();
      return;
    }

    const dataX = meta.xmin + ((vx - meta.pad_left) / meta.plot_w) * xSpan;
    const hits = [];
    let nearestIdx = 0;
    let bestDist = Infinity;

    row.traces.forEach((tr) => {
      if (!tr.x || !tr.x.length) return;
      const k = nearestIndex(tr.x, dataX);
      const xv = tr.x[k];
      const yv = tr.y[k];
      const rawYv = tr.raw_y ? tr.raw_y[k] : yv;
      const sx = mapX(xv);
      const sy = mapY(yv, row);
      const dist = Math.abs(sy - vy);
      if (dist < bestDist) {
        bestDist = dist;
        nearestIdx = hits.length;
      }
      hits.push({ name: tr.name, color: tr.color, x: xv, y: yv, rawY: rawYv, sx, sy });
    });

    if (!hits.length) {
      clearHoverDisplay();
      return;
    }

    layer.innerHTML = "";
    const lineX = hits[nearestIdx].sx;
    const line = document.createElementNS(SVG_NS, "line");
    line.setAttribute("x1", lineX.toFixed(2));
    line.setAttribute("y1", row.top.toFixed(2));
    line.setAttribute("x2", lineX.toFixed(2));
    line.setAttribute("y2", row.bottom.toFixed(2));
    line.setAttribute("stroke", "#2563eb");
    line.setAttribute("stroke-width", "1");
    line.setAttribute("stroke-dasharray", "3,3");
    line.setAttribute("opacity", "0.85");
    layer.appendChild(line);

    hits.forEach((h, i) => {
      const circle = document.createElementNS(SVG_NS, "circle");
      circle.setAttribute("cx", h.sx.toFixed(2));
      circle.setAttribute("cy", h.sy.toFixed(2));
      circle.setAttribute("r", i === nearestIdx ? "4.2" : "3.0");
      circle.setAttribute("fill", h.color);
      circle.setAttribute("stroke", "#ffffff");
      circle.setAttribute("stroke-width", "1.3");
      layer.appendChild(circle);
    });

    const xName = meta.x_kind === "time" ? "Time" : meta.x_kind === "mass_charge" ? "m/z" : "X";
    const xUnit = meta.x_kind === "time" ? " min" : "";
    const refX = hits[nearestIdx].x;

    let html = `<div class="tt-header"><span>${escapeHtml(row.label)}</span><span>${xName}: ${formatNumber(refX, 4)}${xUnit}</span></div>`;
    hits.forEach((h, i) => {
      const valText =
        meta.normalize && meta.normalize !== "none"
          ? `${formatNumber(h.y, 4)} (raw: ${formatNumber(h.rawY, 2)})`
          : formatNumber(h.y, 2);
      html +=
        `<div class="tt-row${i === nearestIdx ? " nearest" : ""}">` +
        `<span class="tt-name"><span class="tt-dot" style="background:${escapeHtml(h.color)};"></span>${escapeHtml(h.name)}</span>` +
        `<span class="tt-val">Intensity: ${valText}</span>` +
        `</div>`;
    });
    tip.innerHTML = html;
    tip.style.display = "block";

    const pad = 14;
    const tw = tip.offsetWidth || 220;
    const th = tip.offsetHeight || 60;
    let left = e.clientX + pad;
    let top = e.clientY + pad;
    if (left + tw > window.innerWidth - 8) left = Math.max(8, e.clientX - tw - pad);
    if (top + th > window.innerHeight - 8) top = Math.max(8, e.clientY - th - pad);
    tip.style.left = `${left}px`;
    tip.style.top = `${top}px`;
  });
}

function updateColorSwatches() {
  document.querySelectorAll("tr[data-idx]").forEach((tr) => {
    const idx = Number(tr.dataset.idx);
    const item = state.items[idx];
    if (!item) return;
    const swatch = tr.querySelector(".color-swatch");
    const badge = tr.querySelector(".auto-badge");
    const clearBtn = tr.querySelector(".clear-color-btn");
    const effective = item.color || state.resolvedColors[item.file] || "#333333";
    if (swatch) swatch.value = effective.startsWith("#") && effective.length === 7 ? effective : "#333333";
    if (badge) badge.style.display = item.color ? "none" : "inline-block";
    if (clearBtn) clearBtn.style.display = item.color ? "inline-block" : "none";
  });
}

function updateConfigPresetUI() {
  const row = $("configPresetRow");
  const sel = $("configListSelect");
  const names = [...state.configLists.keys()].sort((a, b) =>
    a.toLowerCase().localeCompare(b.toLowerCase())
  );
  if (!names.length) {
    row.style.display = "none";
    sel.innerHTML = "";
    return;
  }
  row.style.display = "flex";
  const prev = sel.value;
  sel.innerHTML = "";
  for (const name of names) {
    const opt = document.createElement("option");
    opt.value = name;
    opt.textContent = name;
    sel.appendChild(opt);
  }
  if (prev && names.includes(prev)) sel.value = prev;
}

function schedulePreview(delay = 120) {
  if (state.previewTimer) clearTimeout(state.previewTimer);
  state.previewTimer = setTimeout(updatePreview, delay);
}

function updatePreview() {
  if (!state.chromMap.size) return;
  const selectedCount = state.items.filter((i) => i.selected).length;
  if (selectedCount === 0) {
    state.lastSvg = "";
    state.hoverMeta = null;
    clearHoverDisplay();
    $("previewContainer").innerHTML = '<div class="placeholder">描画するファイルを選択してください。</div>';
    $("metaText").textContent = "選択: 0 ファイル";
    setStatus("ファイルが未選択です");
    return;
  }

  const t0 = performance.now();
  try {
    const res = renderChromatogramSvg(buildPlotOptions(), state.chromMap);
    state.lastSvg = res.svg;
    state.resolvedColors = res.resolved_colors || {};
    state.hoverMeta = res.hover_meta || null;
    $("previewContainer").innerHTML = res.svg;
    bindPreviewHover();
    updateColorSwatches();
    const ms = Math.round(performance.now() - t0);
    $("metaText").textContent =
      `選択: ${res.trace_count} トレース / ${res.row_count} 段 / X: ${res.xmin}～${res.xmax} / Y上限: ${formatNumber(res.ymax, 2)} (${ms} ms)`;
    setStatus("プレビュー更新完了", "ok");
  } catch (err) {
    setStatus(err.message, "error");
  }
}

function syncMasterCheck() {
  const total = state.items.length;
  const checked = state.items.filter((i) => i.selected).length;
  const master = $("masterCheck");
  master.checked = total > 0 && checked === total;
  master.indeterminate = checked > 0 && checked < total;
}

function syncRowSelectionDom() {
  document.querySelectorAll("tr[data-idx]").forEach((tr) => {
    const idx = Number(tr.dataset.idx);
    const item = state.items[idx];
    if (!item) return;
    const cb = tr.querySelector(".row-check");
    if (cb) cb.checked = item.selected;
    tr.classList.toggle("unselected", !item.selected);
  });
  syncMasterCheck();
}

function toggleItemRange(idx, targetChecked, shiftKey) {
  if (shiftKey && state.lastAnchorFile !== null) {
    const anchorPos = state.visibleIndices.findIndex(
      (i) => state.items[i] && state.items[i].file === state.lastAnchorFile
    );
    const curPos = state.visibleIndices.indexOf(idx);
    if (anchorPos >= 0 && curPos >= 0) {
      const start = Math.min(anchorPos, curPos);
      const end = Math.max(anchorPos, curPos);
      for (let pos = start; pos <= end; pos++) {
        state.items[state.visibleIndices[pos]].selected = targetChecked;
      }
    } else {
      state.items[idx].selected = targetChecked;
    }
  } else {
    state.items[idx].selected = targetChecked;
  }
  state.lastAnchorFile = state.items[idx].file;
  syncRowSelectionDom();
  schedulePreview(60);
}

function renderFileTable() {
  const tbody = $("fileTableBody");
  const filter = $("filterInput").value.trim().toLowerCase();
  state.visibleIndices = [];
  if (!state.items.length) {
    tbody.innerHTML = '<tr><td colspan="6" class="placeholder">フォルダ内に .txt ファイルが見つかりませんでした。</td></tr>';
    syncMasterCheck();
    return;
  }

  tbody.innerHTML = "";
  let visibleCount = 0;

  state.items.forEach((item, idx) => {
    if (filter && !item.file.toLowerCase().includes(filter) && !item.label.toLowerCase().includes(filter)) {
      return;
    }
    state.visibleIndices.push(idx);
    visibleCount++;

    const tr = document.createElement("tr");
    tr.dataset.idx = String(idx);
    tr.draggable = true;
    if (!item.selected) tr.classList.add("unselected");

    tr.addEventListener("dragstart", () => {
      state.dragIndex = idx;
      tr.classList.add("dragging");
    });
    tr.addEventListener("dragend", () => {
      tr.classList.remove("dragging");
      document.querySelectorAll(".drag-over").forEach((el) => el.classList.remove("drag-over"));
    });
    tr.addEventListener("dragover", (e) => {
      e.preventDefault();
      tr.classList.add("drag-over");
    });
    tr.addEventListener("dragleave", () => tr.classList.remove("drag-over"));
    tr.addEventListener("drop", (e) => {
      e.preventDefault();
      tr.classList.remove("drag-over");
      if (state.dragIndex === null || state.dragIndex === idx) return;
      const [moved] = state.items.splice(state.dragIndex, 1);
      state.items.splice(idx, 0, moved);
      state.dragIndex = null;
      renderFileTable();
      schedulePreview(60);
    });

    const tdHandle = document.createElement("td");
    tdHandle.innerHTML = '<span class="drag-handle" title="ドラッグして並び替え">⋮⋮</span>';

    const tdCheck = document.createElement("td");
    const cb = document.createElement("input");
    cb.type = "checkbox";
    cb.className = "row-check";
    cb.checked = item.selected;
    cb.addEventListener("click", (e) => {
      toggleItemRange(idx, cb.checked, e.shiftKey);
    });
    tdCheck.appendChild(cb);

    const tdName = document.createElement("td");
    tdName.className = "fname";
    tdName.textContent = item.file;
    tdName.title = "クリックでON/OFF、Shift+クリックで範囲一括ON/OFF";
    tdName.addEventListener("click", (e) => {
      if (e.shiftKey) e.preventDefault();
      toggleItemRange(idx, !item.selected, e.shiftKey);
    });

    const tdLabel = document.createElement("td");
    const labelInput = document.createElement("input");
    labelInput.type = "text";
    labelInput.className = "label-input";
    labelInput.value = item.label;
    labelInput.addEventListener("input", () => {
      item.label = labelInput.value;
      schedulePreview(160);
    });
    tdLabel.appendChild(labelInput);

    const tdColor = document.createElement("td");
    const colorWrap = document.createElement("div");
    colorWrap.className = "color-cell";

    const colorPicker = document.createElement("input");
    colorPicker.type = "color";
    colorPicker.className = "color-swatch";
    const effective = item.color || state.resolvedColors[item.file] || "#333333";
    colorPicker.value = effective.startsWith("#") && effective.length === 7 ? effective : "#333333";
    colorPicker.title = "クリックして色を手動指定";
    colorPicker.addEventListener("input", () => {
      item.color = colorPicker.value;
      updateColorSwatches();
      schedulePreview(80);
    });

    const autoBadge = document.createElement("span");
    autoBadge.className = "auto-badge";
    autoBadge.textContent = "自動";
    autoBadge.style.display = item.color ? "none" : "inline-block";

    const clearBtn = document.createElement("button");
    clearBtn.type = "button";
    clearBtn.className = "small clear-color-btn";
    clearBtn.textContent = "×";
    clearBtn.title = "自動色に戻す";
    clearBtn.style.display = item.color ? "inline-block" : "none";
    clearBtn.addEventListener("click", () => {
      item.color = "";
      updateColorSwatches();
      schedulePreview(60);
    });

    colorWrap.append(colorPicker, autoBadge, clearBtn);
    tdColor.appendChild(colorWrap);

    const tdOrder = document.createElement("td");
    tdOrder.style.whiteSpace = "nowrap";
    const upBtn = document.createElement("button");
    upBtn.type = "button";
    upBtn.className = "small";
    upBtn.textContent = "↑";
    upBtn.disabled = idx === 0;
    upBtn.addEventListener("click", () => {
      if (idx === 0) return;
      [state.items[idx - 1], state.items[idx]] = [state.items[idx], state.items[idx - 1]];
      renderFileTable();
      schedulePreview(60);
    });
    const downBtn = document.createElement("button");
    downBtn.type = "button";
    downBtn.className = "small";
    downBtn.textContent = "↓";
    downBtn.disabled = idx === state.items.length - 1;
    downBtn.addEventListener("click", () => {
      if (idx >= state.items.length - 1) return;
      [state.items[idx], state.items[idx + 1]] = [state.items[idx + 1], state.items[idx]];
      renderFileTable();
      schedulePreview(60);
    });
    tdOrder.append(upBtn, downBtn);

    tr.append(tdHandle, tdCheck, tdName, tdLabel, tdColor, tdOrder);
    tbody.appendChild(tr);
  });

  if (visibleCount === 0) {
    tbody.innerHTML = '<tr><td colspan="6" class="placeholder">絞り込み条件に一致するファイルがありません。</td></tr>';
  }
  syncMasterCheck();
}

function applyLoadedDataset(loaded) {
  state.folderLabel = loaded.folderLabel;
  state.chromMap = loaded.chromMap;
  state.configLists = loaded.configLists;
  state.baseHandle = loaded.baseHandle;
  state.canDirectSave = loaded.canDirectSave;
  state.items = buildItemsWithEntries(loaded.fileNames, loaded.legacyListEntries);
  state.lastAnchorFile = null;
  state.resolvedColors = {};

  $("folderDisplay").textContent = loaded.folderLabel;
  $("folderSummary").textContent =
    `${loaded.fileNames.length} 件の .txt` +
    (loaded.configLists.size ? ` / config: ${loaded.configLists.size} 件` : "");
  $("saveModeNote").textContent = loaded.canDirectSave
    ? "保存モード: svg\\ & config\\ へ直接保存"
    : "保存モード: ブラウザダウンロード";

  updateConfigPresetUI();
  renderFileTable();
  updatePreview();
}

function confirmOverwrite(existingPaths) {
  const listText = existingPaths.map((p) => `・${p}`).join("\n");
  return window.confirm(`以下のファイルは既に存在します。上書き保存しますか？\n\n${listText}`);
}

// --- Event wiring ---
if (!supportsDirectoryPicker()) {
  $("openPickerBtn").style.display = "none";
}

$("openPickerBtn").addEventListener("click", async () => {
  try {
    setStatus("フォルダを読み込み中...");
    const loaded = await openFolderWithPicker();
    applyLoadedDataset(loaded);
  } catch (err) {
    if (err && err.name === "AbortError") {
      setStatus("フォルダ選択をキャンセルしました");
      return;
    }
    setStatus(err.message || String(err), "error");
  }
});

$("openFallbackBtn").addEventListener("click", () => {
  $("dirFallbackInput").value = "";
  $("dirFallbackInput").click();
});

$("openFilesBtn").addEventListener("click", () => {
  $("filesFallbackInput").value = "";
  $("filesFallbackInput").click();
});

$("dirFallbackInput").addEventListener("change", async (e) => {
  if (!e.target.files || !e.target.files.length) return;
  try {
    setStatus("フォルダを読み込み中...");
    const loaded = await loadFromFileList(e.target.files);
    applyLoadedDataset(loaded);
  } catch (err) {
    setStatus(err.message || String(err), "error");
  }
});

$("filesFallbackInput").addEventListener("change", async (e) => {
  if (!e.target.files || !e.target.files.length) return;
  try {
    setStatus("ファイルを読み込み中...");
    const loaded = await loadFromFileList(e.target.files);
    applyLoadedDataset(loaded);
  } catch (err) {
    setStatus(err.message || String(err), "error");
  }
});

// Drag & drop files onto left panel
const leftPanel = $("leftPanel");
leftPanel.addEventListener("dragover", (e) => {
  if (e.dataTransfer && e.dataTransfer.types.includes("Files")) {
    e.preventDefault();
    leftPanel.classList.add("drop-active");
  }
});
leftPanel.addEventListener("dragleave", () => leftPanel.classList.remove("drop-active"));
leftPanel.addEventListener("drop", async (e) => {
  leftPanel.classList.remove("drop-active");
  if (!e.dataTransfer || !e.dataTransfer.files || !e.dataTransfer.files.length) return;
  e.preventDefault();
  try {
    setStatus("ドロップされたファイルを読み込み中...");
    const loaded = await loadFromFileList(e.dataTransfer.files);
    applyLoadedDataset(loaded);
  } catch (err) {
    setStatus(err.message || String(err), "error");
  }
});

document.querySelectorAll('input[name="overlayMode"]').forEach((radio) => {
  radio.addEventListener("change", () => {
    document.querySelectorAll("#overlayModeGroup label").forEach((lbl) => {
      lbl.classList.toggle("active", lbl.querySelector("input").checked);
    });
    $("allOverlayLabel").style.display = getOverlayMode() === "all" ? "inline-block" : "none";
    schedulePreview(60);
  });
});

$("allOverlayLabel").addEventListener("input", () => schedulePreview(160));
$("filterInput").addEventListener("input", renderFileTable);

$("masterCheck").addEventListener("change", () => {
  const val = $("masterCheck").checked;
  state.items.forEach((i) => { i.selected = val; });
  syncRowSelectionDom();
  schedulePreview(60);
});

$("selectVisibleBtn").addEventListener("click", () => {
  state.visibleIndices.forEach((idx) => { state.items[idx].selected = true; });
  syncRowSelectionDom();
  schedulePreview(60);
});

$("deselectVisibleBtn").addEventListener("click", () => {
  state.visibleIndices.forEach((idx) => { state.items[idx].selected = false; });
  syncRowSelectionDom();
  schedulePreview(60);
});

$("clearVisibleBtn").addEventListener("click", () => {
  state.items.forEach((i) => { i.selected = false; });
  syncRowSelectionDom();
  schedulePreview(60);
});

$("groupSampleBtn").addEventListener("click", () => {
  state.items.forEach((item) => {
    const stem = stemOf(item.file);
    const idx = stem.lastIndexOf("-");
    item.label = idx > 0 ? stem.slice(0, idx) : stem;
  });
  renderFileTable();
  schedulePreview(60);
});

$("groupMzBtn").addEventListener("click", () => {
  state.items.forEach((item) => {
    const stem = stemOf(item.file);
    const idx = stem.lastIndexOf("-");
    item.label = idx > 0 ? stem.slice(idx + 1) : stem;
  });
  renderFileTable();
  schedulePreview(60);
});

$("resetLabelsBtn").addEventListener("click", () => {
  state.items.forEach((item) => { item.label = stemOf(item.file); });
  renderFileTable();
  schedulePreview(60);
});

$("shuffleColorsBtn").addEventListener("click", () => {
  state.colorSeed = Math.floor(Math.random() * 1e9);
  schedulePreview(30);
});

$("clearColorsBtn").addEventListener("click", () => {
  state.items.forEach((item) => { item.color = ""; });
  updateColorSwatches();
  schedulePreview(30);
});

$("loadConfigListBtn").addEventListener("click", () => {
  const listName = $("configListSelect").value;
  if (!listName || !state.configLists.has(listName)) return;
  const entries = state.configLists.get(listName);
  state.items = buildItemsWithEntries([...state.chromMap.keys()], entries);
  state.lastAnchorFile = null;
  $("outnameInput").value = sanitizeOutname(listName);
  renderFileTable();
  updatePreview();
  setStatus(`config リストを反映しました: ${listName}`, "ok");
});

[
  "singleBlackCheck", "showLegendCheck", "showYaxisCheck", "xminInput", "xmaxInput", "ymaxInput",
  "normalizeSelect", "linewidthInput", "figwidthInput", "rowheightInput",
  "decimateInput", "xlabelInput", "ylabelInput",
].forEach((id) => {
  const el = $(id);
  el.addEventListener(
    el.tagName === "INPUT" && el.type !== "checkbox" ? "input" : "change",
    () => schedulePreview(120)
  );
});

$("checkerBgCheck").addEventListener("change", () => {
  $("previewStage").classList.toggle("checker", $("checkerBgCheck").checked);
});

$("refreshPreviewBtn").addEventListener("click", updatePreview);

$("saveSvgBtn").addEventListener("click", async () => {
  if (!state.chromMap.size) {
    setStatus("先にフォルダを読み込んでください", "error");
    return;
  }
  try {
    const opts = buildPlotOptions();
    const res = renderChromatogramSvg(opts, state.chromMap);
    state.lastSvg = res.svg;
    state.resolvedColors = res.resolved_colors;
    const { content: listContent } = buildListContent(opts, res.resolved_colors);

    if (state.canDirectSave && state.baseHandle) {
      const saved = await saveFilesDirectly(
        state.baseHandle,
        opts.outname,
        res.svg,
        listContent,
        confirmOverwrite
      );
      if (saved.cancelled) {
        setStatus("上書きをキャンセルしました");
        return;
      }
      // Refresh cached config list entry
      state.configLists.set(
        saved.listFileName,
        state.items
          .filter((i) => i.selected)
          .map((i) => ({
            file: i.file,
            label: opts.overlay_mode === "all" ? opts.all_overlay_label : i.label,
            color: i.color || res.resolved_colors[i.file] || "",
          }))
      );
      updateConfigPresetUI();
      setStatus(`保存しました: ${saved.svgPath} / ${saved.listPath}`, "ok");
    } else {
      triggerDownload(`${opts.outname}.svg`, res.svg, "image/svg+xml;charset=utf-8");
      setTimeout(() => {
        triggerDownload(`${opts.outname}-list.txt`, listContent, "text/plain;charset=utf-8");
      }, 150);
      setStatus(
        `ダウンロードしました: ${opts.outname}.svg / ${opts.outname}-list.txt`,
        "ok"
      );
    }
  } catch (err) {
    setStatus(err.message || String(err), "error");
  }
});

$("downloadSvgBtn").addEventListener("click", () => {
  if (!state.lastSvg) {
    setStatus("プレビューがありません", "error");
    return;
  }
  const outname = sanitizeOutname($("outnameInput").value);
  triggerDownload(`${outname}.svg`, state.lastSvg, "image/svg+xml;charset=utf-8");
  setStatus(`SVG をダウンロードしました: ${outname}.svg`, "ok");
});

$("saveListBtn").addEventListener("click", async () => {
  if (!state.chromMap.size) {
    setStatus("先にフォルダを読み込んでください", "error");
    return;
  }
  try {
    const opts = buildPlotOptions();
    const { content: listContent, count } = buildListContent(opts, state.resolvedColors);
    if (state.canDirectSave && state.baseHandle) {
      const saved = await saveListDirectly(
        state.baseHandle,
        opts.outname,
        listContent,
        confirmOverwrite
      );
      if (saved.cancelled) {
        setStatus("上書きをキャンセルしました");
        return;
      }
      state.configLists.set(
        saved.listFileName,
        state.items
          .filter((i) => i.selected)
          .map((i) => ({
            file: i.file,
            label: opts.overlay_mode === "all" ? opts.all_overlay_label : i.label,
            color: i.color || state.resolvedColors[i.file] || "",
          }))
      );
      updateConfigPresetUI();
      setStatus(`config リストを保存しました (${count} 行): ${saved.listPath}`, "ok");
    } else {
      triggerDownload(`${opts.outname}-list.txt`, listContent, "text/plain;charset=utf-8");
      setStatus(`リストをダウンロードしました (${count} 行): ${opts.outname}-list.txt`, "ok");
    }
  } catch (err) {
    setStatus(err.message || String(err), "error");
  }
});
