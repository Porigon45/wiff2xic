/**
 * Browser-side folder loading & saving helpers.
 * Supports:
 *   1. File System Access API (showDirectoryPicker on Chrome/Edge) -> direct read + direct save to svg/ and config/
 *   2. <input type="file" webkitdirectory> & Drag-and-Drop -> universal fallback + browser downloads
 */

import { parseChromatogramText, parseListText } from "./chrom.js";

export function supportsDirectoryPicker() {
  return typeof window !== "undefined" && typeof window.showDirectoryPicker === "function";
}

function isTraceTxtName(name) {
  const lower = name.toLowerCase();
  return lower.endsWith(".txt") && lower !== "list.txt";
}

function isConfigListName(name) {
  return name.toLowerCase().endsWith("-list.txt");
}

async function readTextWithFallback(file) {
  const buf = await file.arrayBuffer();
  try {
    return new TextDecoder("utf-8", { fatal: true }).decode(buf);
  } catch {
    try {
      return new TextDecoder("shift_jis").decode(buf);
    } catch {
      return new TextDecoder("utf-8").decode(buf);
    }
  }
}

async function getSubdirIfExists(parentHandle, targetLower) {
  for await (const [name, handle] of parentHandle.entries()) {
    if (handle.kind === "directory" && name.toLowerCase() === targetLower) {
      return handle;
    }
  }
  return null;
}

async function listTxtFilesInHandle(dirHandle) {
  const files = [];
  for await (const [name, handle] of dirHandle.entries()) {
    if (handle.kind === "file" && isTraceTxtName(name)) {
      files.push({ name, handle });
    }
  }
  files.sort((a, b) => a.name.toLowerCase().localeCompare(b.name.toLowerCase()));
  return files;
}

/**
 * Open a folder via File System Access API (Chrome/Edge).
 * Accepts either an experiment folder (containing data/) or a data folder directly.
 */
export async function openFolderWithPicker() {
  const rootHandle = await window.showDirectoryPicker({ mode: "readwrite" });
  const rootName = rootHandle.name;

  let dataHandle = rootHandle;
  let baseHandle = rootHandle;
  let folderDisplay = rootName;
  let directSaveBase = rootHandle;

  const dataSub = await getSubdirIfExists(rootHandle, "data");
  if (rootName.toLowerCase() === "data") {
    dataHandle = rootHandle;
    baseHandle = rootHandle;
    directSaveBase = rootHandle;
    folderDisplay = `${rootName} (dataフォルダ直接選択)`;
  } else if (dataSub) {
    const subFiles = await listTxtFilesInHandle(dataSub);
    const rootFiles = await listTxtFilesInHandle(rootHandle);
    if (subFiles.length > 0 || rootFiles.length === 0) {
      dataHandle = dataSub;
      baseHandle = rootHandle;
      directSaveBase = rootHandle;
      folderDisplay = `${rootName}\\data`;
    }
  }

  const txtEntries = await listTxtFilesInHandle(dataHandle);
  const chromMap = new Map();
  const fileNames = [];
  for (const { name, handle } of txtEntries) {
    const file = await handle.getFile();
    const text = await readTextWithFallback(file);
    chromMap.set(name, parseChromatogramText(text));
    fileNames.push(name);
  }

  // Optional legacy data/list.txt (read-only)
  let legacyListEntries = [];
  for await (const [name, handle] of dataHandle.entries()) {
    if (handle.kind === "file" && name.toLowerCase() === "list.txt") {
      const text = await readTextWithFallback(await handle.getFile());
      legacyListEntries = parseListText(text);
      break;
    }
  }

  // Scan config/*-list.txt if present
  const configLists = new Map();
  const configSub = await getSubdirIfExists(baseHandle, "config");
  if (configSub) {
    for await (const [name, handle] of configSub.entries()) {
      if (handle.kind === "file" && isConfigListName(name)) {
        const text = await readTextWithFallback(await handle.getFile());
        configLists.set(name, parseListText(text));
      }
    }
  }

  return {
    folderLabel: folderDisplay,
    fileNames,
    chromMap,
    legacyListEntries,
    configLists,
    baseHandle: directSaveBase,
    canDirectSave: true,
  };
}

/**
 * Load files from <input type="file" webkitdirectory> or drag-and-drop FileList.
 * @param {FileList | File[]} fileList
 */
export async function loadFromFileList(fileList) {
  const allFiles = Array.from(fileList || []);
  if (!allFiles.length) {
    throw new Error("ファイルが選択されていません。");
  }

  // Normalize relative paths
  const items = allFiles.map((file) => {
    const rel = (file.webkitRelativePath || file.name).replace(/\\/g, "/");
    const parts = rel.split("/").filter(Boolean);
    return { file, parts, name: parts[parts.length - 1] };
  });

  const rootName = items[0].parts.length > 1 ? items[0].parts[0] : "選択ファイル";

  // Check if selected folder contains a data/ subdirectory with .txt files
  const dataSubItems = items.filter(
    (it) => it.parts.length === 3 && it.parts[1].toLowerCase() === "data" && isTraceTxtName(it.name)
  );
  const directItems = items.filter(
    (it) => it.parts.length <= 2 && isTraceTxtName(it.name)
  );

  const traceItems = dataSubItems.length > 0 ? dataSubItems : directItems;
  traceItems.sort((a, b) => a.name.toLowerCase().localeCompare(b.name.toLowerCase()));

  const chromMap = new Map();
  const fileNames = [];
  for (const it of traceItems) {
    if (chromMap.has(it.name)) continue;
    const text = await readTextWithFallback(it.file);
    chromMap.set(it.name, parseChromatogramText(text));
    fileNames.push(it.name);
  }

  // Optional legacy list.txt
  let legacyListEntries = [];
  const listTargetDepth = dataSubItems.length > 0 ? 3 : 2;
  const legacyFile = items.find((it) => {
    if (it.name.toLowerCase() !== "list.txt") return false;
    if (dataSubItems.length > 0) {
      return it.parts.length === listTargetDepth && it.parts[1].toLowerCase() === "data";
    }
    return it.parts.length <= 2;
  });
  if (legacyFile) {
    legacyListEntries = parseListText(await readTextWithFallback(legacyFile.file));
  }

  // Optional config/*-list.txt
  const configLists = new Map();
  const configFiles = items.filter(
    (it) =>
      isConfigListName(it.name) &&
      ((it.parts.length === 3 && it.parts[1].toLowerCase() === "config") ||
        (it.parts.length === 2 && it.parts[0].toLowerCase() === "config"))
  );
  for (const cf of configFiles) {
    configLists.set(cf.name, parseListText(await readTextWithFallback(cf.file)));
  }

  return {
    folderLabel: dataSubItems.length > 0 ? `${rootName}\\data` : rootName,
    fileNames,
    chromMap,
    legacyListEntries,
    configLists,
    baseHandle: null,
    canDirectSave: false,
  };
}

async function fileExistsInDir(dirHandle, filename) {
  try {
    await dirHandle.getFileHandle(filename, { create: false });
    return true;
  } catch {
    return false;
  }
}

async function writeTextToDir(dirHandle, filename, text) {
  const fileHandle = await dirHandle.getFileHandle(filename, { create: true });
  const writable = await fileHandle.createWritable();
  await writable.write(text);
  await writable.close();
}

/**
 * Save SVG and config/<outname>-list.txt directly into baseHandle/svg and baseHandle/config.
 * Checks for existing files first and asks via confirmFn before overwriting.
 */
export async function saveFilesDirectly(baseHandle, outname, svgText, listText, confirmFn) {
  const svgFileName = `${outname}.svg`;
  const listFileName = `${outname}-list.txt`;

  const existing = [];
  const existingSvgDir = await getSubdirIfExists(baseHandle, "svg");
  if (existingSvgDir && (await fileExistsInDir(existingSvgDir, svgFileName))) {
    existing.push(`svg\\${svgFileName}`);
  }
  const existingConfigDir = await getSubdirIfExists(baseHandle, "config");
  if (existingConfigDir && (await fileExistsInDir(existingConfigDir, listFileName))) {
    existing.push(`config\\${listFileName}`);
  }

  if (existing.length > 0) {
    const approved = confirmFn(existing);
    if (!approved) return { cancelled: true };
  }

  const svgDir = await baseHandle.getDirectoryHandle("svg", { create: true });
  const configDir = await baseHandle.getDirectoryHandle("config", { create: true });
  await writeTextToDir(svgDir, svgFileName, svgText);
  await writeTextToDir(configDir, listFileName, listText);

  return {
    cancelled: false,
    svgPath: `${baseHandle.name}\\svg\\${svgFileName}`,
    listPath: `${baseHandle.name}\\config\\${listFileName}`,
    listFileName,
  };
}

/**
 * Save only config/<outname>-list.txt directly into baseHandle/config.
 */
export async function saveListDirectly(baseHandle, outname, listText, confirmFn) {
  const listFileName = `${outname}-list.txt`;
  const existingConfigDir = await getSubdirIfExists(baseHandle, "config");
  if (existingConfigDir && (await fileExistsInDir(existingConfigDir, listFileName))) {
    const approved = confirmFn([`config\\${listFileName}`]);
    if (!approved) return { cancelled: true };
  }
  const configDir = await baseHandle.getDirectoryHandle("config", { create: true });
  await writeTextToDir(configDir, listFileName, listText);
  return {
    cancelled: false,
    listPath: `${baseHandle.name}\\config\\${listFileName}`,
    listFileName,
  };
}

export function triggerDownload(filename, content, mimeType) {
  const blob = new Blob([content], { type: mimeType });
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = filename;
  document.body.appendChild(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}
