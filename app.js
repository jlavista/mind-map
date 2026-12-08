import { COLORS, newMap, validateMap, childrenOf, rootOf, descendants, addIdea, addIndependentIdea, moveBranch, removeBranch, resetPositions, positionBranch, layoutMap } from "./map-model.js?v=2026.12.08.1";
import { createLibraryZip, readLibraryZip } from "./library-archive.js?v=2026.12.08.1";

const APP_VERSION = "2026.12.08.1";
const STORAGE_KEY = "justtools-mind-map.library.v1";
const LEGACY_STORAGE_KEY = "justtools-mind-map.workspace.v1";
const PRESET_COLORS = new Map([
  [COLORS[0], "Green"], [COLORS[1], "Blue"], [COLORS[2], "Amber"],
  [COLORS[3], "Purple"], [COLORS[4], "Rose"], [COLORS[5], "Teal"],
  ["#b84f4f", "Red"], ["#b96b28", "Orange"], ["#405579", "Navy"], ["#64748b", "Slate"],
]);
const $ = id => document.getElementById(id);
const NS = "http://www.w3.org/2000/svg";
const textContext = document.createElement("canvas").getContext("2d");
textContext.font = '700 14px "Segoe UI", system-ui, sans-serif';
const state = { map: newMap(true), selected: "root", undo: [], redo: [], busy: false };
let savedDocument = JSON.stringify(state.map);
let storageReady = false;
let storageBlocked = false;
let lastStoredWorkspace = null;
let lastStoredContent = null;
let saveTimer;
let layout;
let view = { x: 0, y: 0, scale: 1 };
let gesture;
let pendingReplacement;
let menuScroll;
let menuPoint = null;
let inlineEditor;
let customColors = [];
let maps = [];
let activeMapId;
let libraryChanged = false;
let pendingDeleteId;
let mapNameEditor;
let pendingLibraryImport;
const activeMap = () => maps.find(map => map.id === activeMapId);
const selected = () => state.map.nodes.find(node => node.id === state.selected);
const isMainBranch = node => state.map.nodes.some(parent => parent.id === node.parent && parent.parent === null);
const siblingsOf = node => childrenOf(state.map, node.parent).filter(item => !isMainBranch(node) || item.side === node.side);
const serialized = () => JSON.stringify(state.map);
const dirty = () => serialized() !== savedDocument || $("label").value !== selected().text;

function svgElement(name, attributes = {}, text) {
  const element = document.createElementNS(NS, name);
  for (const [key, value] of Object.entries(attributes)) element.setAttribute(key, value);
  if (text !== undefined) element.textContent = text;
  return element;
}

function status(message) { $("status").textContent = message; }
function clearError() { $("error").hidden = true; $("error").textContent = ""; }
function showError(error) {
  $("error").textContent = error.message || String(error);
  $("error").hidden = false;
  status("That change could not be completed. Your map has been kept.");
}

function updateSaveState() {
  const saved = browserSaved();
  $("save-state").textContent = !$("storage-warning").hidden ? "BROWSER SAVE UNAVAILABLE" :
    saved ? "SAVED IN THIS BROWSER" : "SAVING...";
  $("save-state").classList.toggle("unsaved", !saved);
  $("save-state").title = "Browser autosave keeps your map library on this device. Save all maps as ZIP, or one map as JSON, for a separate backup.";
}

function workspaceContent() {
  return JSON.stringify({ map: state.map, label: $("label").value, customColors });
}

function browserSaved() {
  return !storageBlocked && !libraryChanged && $("storage-warning").hidden && lastStoredContent === workspaceContent();
}

function showStorageWarning(message) {
  $("storage-warning").textContent = message;
  $("storage-warning").hidden = false;
}

function storageConflict() {
  storageBlocked = true;
  showStorageWarning("Another tab changed the saved library. Automatic saving is paused in this tab to protect both copies. Save all maps as ZIP, or each changed map as JSON, before reloading the browser's saved library.");
  updateSaveState();
}

function validateWorkspace(snapshot) {
  if (!snapshot || snapshot.version !== 1 || typeof snapshot.label !== "string" || snapshot.label.length > 160 ||
        !snapshot.view || !Number.isFinite(snapshot.view.x) || !Number.isFinite(snapshot.view.y) ||
        !Number.isFinite(snapshot.view.scale) || snapshot.view.scale < .001 || snapshot.view.scale > 4 ||
        !snapshot.canvas || !Number.isFinite(snapshot.canvas.width) || snapshot.canvas.width <= 0 ||
        !Number.isFinite(snapshot.canvas.height) || snapshot.canvas.height <= 0) {
    throw new Error("The browser workspace has invalid saved settings.");
  }
  const map = validateMap(snapshot.map);
  const exported = snapshot.savedDocument === null ? null : JSON.stringify(validateMap(JSON.parse(snapshot.savedDocument)));
  if (!layoutMap(map).nodes.some(node => node.id === snapshot.selected)) {
    throw new Error("The browser workspace has an invalid selected idea.");
  }
  return {
    version: 1, map, selected: snapshot.selected, label: snapshot.label, savedDocument: exported,
    view: { x: snapshot.view.x, y: snapshot.view.y, scale: snapshot.view.scale },
    canvas: { width: snapshot.canvas.width, height: snapshot.canvas.height },
  };
}

function validateCustomColors(colors = []) {
  if (!Array.isArray(colors) || colors.some(color => typeof color !== "string" || !/^#[a-fA-F0-9]{6}$/.test(color))) {
    throw new Error("The browser workspace has invalid custom colors.");
  }
  return [...new Set(colors.map(color => color.toLowerCase()))].filter(color => !PRESET_COLORS.has(color));
}

function validateLibrary(library) {
  if (!library || library.version !== 1 || !Array.isArray(library.maps) || !library.maps.length) {
    throw new Error("The library has invalid saved settings.");
  }
  const ids = new Set();
  const entries = library.maps.map(entry => {
    if (!entry || typeof entry.id !== "string" || !/^[a-zA-Z0-9_-]{1,80}$/.test(entry.id) || ids.has(entry.id) ||
        typeof entry.name !== "string" || !entry.name.trim() || entry.name.length > 100) {
      throw new Error("The library has an invalid map name or ID.");
    }
    ids.add(entry.id);
    return { id: entry.id, name: entry.name.trim(), workspace: validateWorkspace(entry.workspace) };
  });
  if (!ids.has(library.activeId)) throw new Error("The library has an invalid current map.");
  return {
    version: 1, activeId: library.activeId, maps: entries,
    customColors: validateCustomColors(library.customColors),
  };
}

function applyWorkspace(snapshot) {
  const canvas = $("map").getBoundingClientRect();
  state.map = snapshot.map;
  state.selected = snapshot.selected;
  state.undo = []; state.redo = [];
  savedDocument = snapshot.savedDocument;
  view = {
    x: snapshot.view.x + (canvas.width - snapshot.canvas.width) / 2,
    y: snapshot.view.y + (canvas.height - snapshot.canvas.height) / 2,
    scale: snapshot.view.scale,
  };
}

function restoreWorkspace() {
  try {
    const raw = localStorage.getItem(STORAGE_KEY);
    let library;
    if (raw === null) {
      const legacy = localStorage.getItem(LEGACY_STORAGE_KEY);
      if (legacy === null) return null;
      const snapshot = JSON.parse(legacy);
      const workspace = validateWorkspace(snapshot);
      const id = crypto.randomUUID();
      library = {
        version: 1, activeId: id, customColors: snapshot.customColors,
        maps: [{ id, name: rootOf(workspace.map).text.slice(0, 100), workspace }],
      };
    } else library = JSON.parse(raw);
    library = validateLibrary(library);
    maps = library.maps;
    activeMapId = library.activeId;
    customColors = library.customColors;
    applyWorkspace(activeMap().workspace);
    lastStoredWorkspace = raw;
    libraryChanged = raw === null;
    return activeMap().workspace;
  } catch (error) {
    storageBlocked = true;
    showStorageWarning(`Could not restore the browser save: ${error.message} Existing stored data has not been overwritten. You can still edit and download JSON, but automatic saving is paused.`);
    return null;
  }
}

function captureWorkspace() {
  const canvas = $("map").getBoundingClientRect();
  return {
    version: 1, map: state.map, selected: state.selected, label: $("label").value,
    view: { ...view }, canvas: { width: canvas.width, height: canvas.height }, savedDocument,
  };
}

function syncActiveMap() {
  activeMap().workspace = captureWorkspace();
}

function saveWorkspace() {
  clearTimeout(saveTimer);
  if (!storageReady || storageBlocked || gesture) return;
  syncActiveMap();
  const content = workspaceContent();
  const snapshot = JSON.stringify({
    version: 1, activeId: activeMapId, maps, customColors,
  });
  try {
    if (localStorage.getItem(STORAGE_KEY) !== lastStoredWorkspace) {
      storageConflict();
      return;
    }
    if (snapshot !== lastStoredWorkspace) localStorage.setItem(STORAGE_KEY, snapshot);
    lastStoredWorkspace = snapshot;
    lastStoredContent = content;
    libraryChanged = false;
    $("storage-warning").hidden = true;
    $("storage-warning").textContent = "";
  } catch (error) {
    showStorageWarning(`Automatic saving failed: ${error.message} Save all maps as ZIP, or each changed map as JSON, to keep your work. Browser storage may be full or disabled.`);
  }
  updateSaveState();
}

function scheduleSave() {
  if (!storageReady) return;
  clearTimeout(saveTimer);
  saveTimer = setTimeout(saveWorkspace, 250);
}

function mutate(map, id, message, revealSelection = true) {
  const next = validateMap(map);
  if (JSON.stringify(next) !== serialized()) {
    state.undo.push({ map: state.map, selected: state.selected });
    if (state.undo.length > 30) state.undo.shift();
    state.redo = [];
    state.map = next;
  }
  state.selected = id;
  render(true, revealSelection);
  status(message);
}

function commitDraft() {
  const node = selected();
  if ($("label").value === node.text) return;
  const text = $("label").value.trim();
  if (!text) {
    (inlineEditor?.input ?? $("label")).focus({ preventScroll: true });
    throw new Error("Give your idea a label before continuing.");
  }
  mutate({ ...state.map, nodes: state.map.nodes.map(item => item.id === node.id ? { ...item, text } : item) }, node.id, "Idea updated.");
}

function perform(action, applyDraft = true) {
  if (state.busy || gesture) return;
  try { clearError(); commitMapNameDraft(); if (applyDraft) commitDraft(); action(); saveWorkspace(); }
  catch (error) { showError(error); }
}

async function task(message, action, applyDraft = true) {
  if (state.busy || gesture) return;
  try { clearError(); commitMapNameDraft(); if (applyDraft) commitDraft(); } catch (error) { showError(error); return; }
  state.busy = true; updateControls(); status(message);
  try { await action(); } catch (error) { showError(error); }
  finally { state.busy = false; updateControls(); saveWorkspace(); }
}

function updateControls() {
  const locked = state.busy || Boolean(gesture);
  const node = selected();
  const siblings = siblingsOf(node);
  const central = node.id === rootOf(state.map).id;
  const index = siblings.findIndex(item => item.id === node.id);
  document.querySelectorAll("[data-lock]").forEach(element => { element.disabled = locked; });
  $("undo").disabled = locked || !state.undo.length;
  $("redo").disabled = locked || !state.redo.length;
  $("add-sibling").disabled = locked || node.parent === null;
  $("remove").disabled = locked || central;
  $("flip").disabled = locked || !isMainBranch(node);
  $("collapse").disabled = locked || !childrenOf(state.map, node.id).length;
  $("collapse").textContent = node.collapsed ? "Expand branch" : "Collapse branch";
  $("move-up").disabled = locked || node.parent === null || index <= 0;
  $("move-down").disabled = locked || node.parent === null || index < 0 || index === siblings.length - 1;
  $("parent").disabled = locked || central;
  $("move").disabled = locked || central || !$("parent").value || $("parent").value === node.parent;
  $("expand-all").disabled = locked || !state.map.nodes.some(item => item.collapsed);
  $("auto-layout").disabled = locked || !state.map.nodes.some(item => item.position);
  $("node-menu").querySelectorAll("[data-menu-action]").forEach(button => {
    const action = button.dataset.menuAction;
    button.disabled = action === "edit" || action === "new-idea" ? locked : $(action).disabled;
    if (action === "collapse") button.textContent = $("collapse").textContent;
  });
}

function renderColorPalette() {
  const palette = $("color-palette");
  const focusedColor = palette.contains(document.activeElement) ? document.activeElement.dataset.color : null;
  palette.replaceChildren();
  for (const [color, name] of [...PRESET_COLORS, ...customColors.map(color => [color, "Custom color"])]) {
    const button = document.createElement("button");
    button.type = "button";
    button.className = "color-swatch";
    button.dataset.color = color;
    button.dataset.lock = "";
    button.style.backgroundColor = color;
    button.title = `${name} (${color})`;
    button.setAttribute("aria-label", button.title);
    button.setAttribute("aria-pressed", String(selected().color.toLowerCase() === color));
    palette.append(button);
  }
  if (focusedColor) palette.querySelector(`[data-color="${focusedColor}"]`)?.focus({ preventScroll: true });
}

function renderLibrary() {
  const list = $("map-list");
  const buttons = new Map([...list.querySelectorAll("[data-map-id]")].map(button => [button.dataset.mapId, button]));
  for (const entry of maps) {
    let button = buttons.get(entry.id);
    buttons.delete(entry.id);
    if (!button) {
      const item = document.createElement("li");
      button = document.createElement("button");
      button.type = "button";
      button.className = "map-entry";
      button.dataset.mapId = entry.id;
      button.dataset.lock = "";
      const icon = svgElement("svg", {
        viewBox: "0 0 24 24", fill: "none", stroke: "currentColor", "stroke-width": 1.7, "aria-hidden": "true",
      });
      icon.append(svgElement("path", { d: "M3 7V5a1 1 0 0 1 1-1h6l2 3h8a1 1 0 0 1 1 1v11H3Z" }));
      const name = document.createElement("span");
      name.className = "map-entry-name";
      button.append(icon, name); item.append(button); list.append(item);
    }
    button.setAttribute("aria-current", String(entry.id === activeMapId));
    button.title = `${entry.name} (double-click to rename)`;
    button.querySelector(".map-entry-name").textContent = entry.name;
  }
  for (const button of buttons.values()) button.parentElement.remove();
  $("library-count").textContent = `${maps.length} mind map${maps.length === 1 ? "" : "s"}`;
  $("map-title").textContent = activeMap().name;
}

function loadLibraryMap(entry, reveal = true) {
  $("map-name-form").hidden = true;
  activeMapId = entry.id;
  applyWorkspace(entry.workspace);
  render(true, false);
  $("label").value = entry.workspace.label;
  libraryChanged = true;
  updateSaveState();
  if (reveal) $("canvas-frame").scrollIntoView({ block: "nearest" });
  status(`"${entry.name}" is open. Your other mind maps are kept in this browser.`);
}

function switchMap(id) {
  if (id === activeMapId) return;
  const entry = maps.find(map => map.id === id);
  if (!entry) throw new Error("That mind map is no longer available.");
  syncActiveMap();
  // Keep the entry under the pointer for a possible double-click.
  loadLibraryMap(entry, false);
}

function uniqueMapName(name, used = new Set(maps.map(entry => entry.name))) {
  let candidate = name;
  for (let number = 2; used.has(candidate); number++) {
    const suffix = ` ${number}`;
    candidate = `${name.slice(0, 100 - suffix.length).replace(/[\uD800-\uDBFF]$/, "").trimEnd()}${suffix}`;
  }
  return candidate;
}

function newLibraryEntry() {
  const name = uniqueMapName("New mind map");
  const map = newMap();
  const canvas = $("map").getBoundingClientRect();
  return {
    id: crypto.randomUUID(), name,
    workspace: {
      version: 1, map, selected: rootOf(map).id, label: rootOf(map).text, savedDocument: null,
      view: { x: 0, y: 0, scale: 1 }, canvas: { width: canvas.width, height: canvas.height },
    },
  };
}

function renameMap(id, value, input) {
  const name = value.trim();
  if (!name || name.length > 100) {
    input.focus();
    throw new Error("Give your mind map a name of 1 to 100 characters.");
  }
  const entry = maps.find(map => map.id === id);
  if (!entry) throw new Error("That mind map is no longer available.");
  if (entry.name !== name) {
    entry.name = name;
    libraryChanged = true;
  }
  renderLibrary();
  status("Mind map renamed. Its ideas and branches are unchanged.");
}

function closeMapNameEditor() {
  if (!mapNameEditor) return;
  const editor = mapNameEditor;
  mapNameEditor = null;
  editor.trigger.hidden = false;
  editor.element.remove();
}

function commitMapNameDraft() {
  if (!mapNameEditor) return;
  const { id, input } = mapNameEditor;
  renameMap(id, input.value, input);
  closeMapNameEditor();
}

function editMapName(trigger) {
  $("map-name-form").hidden = true;
  const input = document.createElement("input");
  input.type = "text";
  input.className = "map-name-inline";
  input.dataset.mapNameEditor = activeMapId;
  input.dataset.lock = "";
  input.setAttribute("aria-label", "Mind map name");
  input.maxLength = 100;
  input.autocomplete = "off";
  input.value = activeMap().name;
  let element = input;
  if (trigger.dataset.mapId) {
    element = document.createElement("div");
    element.className = "map-entry";
    element.setAttribute("aria-current", "true");
    element.append(trigger.querySelector("svg").cloneNode(true), input);
  } else {
    const box = trigger.getBoundingClientRect();
    input.style.width = `${Math.max(160, box.width)}px`;
    input.style.height = `${Math.max(34, box.height)}px`;
  }
  input.addEventListener("input", clearError);
  input.addEventListener("blur", () => {
    if (mapNameEditor?.input === input) perform(() => {}, false);
  });
  input.addEventListener("keydown", event => {
    event.stopPropagation();
    if (event.isComposing) return;
    if (event.key === "Escape") {
      event.preventDefault();
      closeMapNameEditor();
      clearError();
      trigger.focus({ preventScroll: true });
    } else if (event.key === "Enter") {
      event.preventDefault();
      perform(() => trigger.focus({ preventScroll: true }), false);
    }
  });
  for (const type of ["pointerdown", "dblclick", "contextmenu"]) {
    input.addEventListener(type, event => event.stopPropagation());
  }
  mapNameEditor = { id: activeMapId, trigger, input, element };
  trigger.hidden = true;
  trigger.after(element);
  input.focus({ preventScroll: true }); input.select();
  status("Edit the map name here. Enter or clicking elsewhere applies it; Escape cancels.");
}

function startMapRename() {
  $("map-name-form").hidden = false;
  $("map-name").value = activeMap().name;
  $("map-name").focus(); $("map-name").select();
}

function createMap() {
  syncActiveMap();
  const entry = newLibraryEntry();
  maps.push(entry);
  loadLibraryMap(entry);
  fitMap();
  startMapRename();
  status("New mind map added. Rename its folder-like entry on the right.");
}

function deleteMap(id) {
  const index = maps.findIndex(map => map.id === id);
  if (index < 0) throw new Error("That mind map is no longer available.");
  maps.splice(index, 1);
  const lastMap = !maps.length;
  if (lastMap) maps.push(newLibraryEntry());
  loadLibraryMap(maps[Math.min(index, maps.length - 1)]);
  if (lastMap) fitMap();
  status("Mind map deleted. Other maps are unchanged.");
}

function changeColor(color, remember = false) {
  color = color.toLowerCase();
  perform(() => {
    mutate({ ...state.map, nodes: state.map.nodes.map(node => node.id === state.selected ? { ...node, color } : node) }, state.selected, "Idea color updated.");
    if (remember && !PRESET_COLORS.has(color) && !customColors.includes(color)) {
      customColors.push(color);
      renderColorPalette(); updateControls();
    }
  });
}

function closeInlineEditor() {
  if (!inlineEditor) return;
  const editor = inlineEditor;
  inlineEditor = null;
  editor.element.remove();
}

function finishInlineEdit(cancel = false, focus = false) {
  if (!inlineEditor) return;
  if (cancel) {
    closeInlineEditor();
    $("label").value = selected().text;
    clearError(); updateSaveState(); saveWorkspace();
    if (focus) focusSelected();
  } else {
    perform(() => { closeInlineEditor(); if (focus) focusSelected(); });
  }
}

function editSelected() {
  closeInlineEditor();
  const node = layout.nodes.find(item => item.id === state.selected);
  const element = svgElement("foreignObject", {
    x: -node.width / 2 + 8, y: -node.height / 2 + 8, width: node.width - 16, height: node.height - 16,
  });
  const input = document.createElement("input");
  input.type = "text";
  input.className = "inline-editor";
  input.dataset.inlineEditor = node.id;
  input.setAttribute("aria-label", "Name this idea");
  input.maxLength = 160;
  input.autocomplete = "off";
  input.value = $("label").value;
  element.append(input);
  inlineEditor = { element, input };
  input.addEventListener("input", () => {
    $("label").value = input.value;
    clearError(); updateSaveState(); scheduleSave();
  });
  input.addEventListener("blur", () => {
    if (inlineEditor?.input === input) finishInlineEdit();
  });
  input.addEventListener("keydown", event => {
    event.stopPropagation();
    if (event.isComposing) return;
    if (["Enter", "Tab", "Escape"].includes(event.key)) {
      event.preventDefault();
      finishInlineEdit(event.key === "Escape", true);
    }
  });
  for (const type of ["pointerdown", "dblclick", "contextmenu"]) {
    input.addEventListener(type, event => event.stopPropagation());
  }
  $("viewport").querySelector(`[data-node="${node.id}"]`).append(element);
  keepSelectionVisible(); updateTransform();
  $("canvas-frame").scrollIntoView({ block: "nearest" });
  input.focus({ preventScroll: true }); input.select();
  status("Type the idea's name in its bubble. Enter or Tab applies it; Escape cancels the edit.");
}

function closeContextMenu(restoreFocus = false) {
  if ($("node-menu").hidden) return;
  $("node-menu").hidden = true;
  const background = menuPoint !== null;
  menuPoint = null;
  if (restoreFocus) {
    if (background) $("map").focus({ preventScroll: true });
    else focusSelected();
  }
}

function openContextMenu(id, x, y) {
  perform(() => {
    if (id) selectNode(id, false, false);
    menuPoint = id ? null : new DOMPoint(x, y).matrixTransform($("viewport").getScreenCTM().inverse());
    const menu = $("node-menu");
    $("menu-title").textContent = id ? selected().text : "Thinking space";
    menu.setAttribute("aria-label", id ? `Actions for ${selected().text}` : "Thinking space actions");
    menu.querySelectorAll("[data-menu-action]").forEach(button => {
      button.hidden = (button.dataset.menuAction === "new-idea") === Boolean(id);
    });
    menu.querySelectorAll('[role="separator"]').forEach(separator => { separator.hidden = !id; });
    menuScroll = { x: scrollX, y: scrollY };
    menu.hidden = false;
    const bounds = menu.getBoundingClientRect();
    menu.style.left = `${Math.max(8, Math.min(x, innerWidth - bounds.width - 8))}px`;
    menu.style.top = `${Math.max(8, Math.min(y, innerHeight - bounds.height - 8))}px`;
    menu.querySelector("button:not(:disabled):not([hidden])").focus({ preventScroll: true });
  });
}

function connectionPath(parent, child) {
  const dx = child.x - parent.x;
  const dy = child.y - parent.y;
  if (Math.abs(dx) >= (parent.width + child.width) / 2 || Math.abs(dy) < (parent.height + child.height) / 2) {
    const direction = dx < 0 ? -1 : 1;
    const start = parent.x + direction * parent.width / 2;
    const end = child.x - direction * child.width / 2;
    const middle = (start + end) / 2;
    return `M ${start} ${parent.y} C ${middle} ${parent.y}, ${middle} ${child.y}, ${end} ${child.y}`;
  }
  const direction = dy < 0 ? -1 : 1;
  const start = parent.y + direction * parent.height / 2;
  const end = child.y - direction * child.height / 2;
  const middle = (start + end) / 2;
  return `M ${parent.x} ${start} C ${parent.x} ${middle}, ${child.x} ${middle}, ${child.x} ${end}`;
}

function drawGraph(target, graph, interactive = false) {
  const byId = new Map(graph.nodes.map(node => [node.id, node]));
  for (const edge of graph.edges) {
    const parent = byId.get(edge.parent);
    const child = byId.get(edge.child);
    target.append(svgElement("path", {
      d: connectionPath(parent, child),
      fill: "none", stroke: edge.color, "stroke-width": 2, opacity: ".65",
      ...(interactive ? { "data-edge-child": edge.child } : {}),
    }));
  }
  for (const node of graph.nodes) {
    const root = node.parent === null;
    const group = svgElement("g", {
      transform: `translate(${node.x},${node.y})`,
      ...(interactive ? {
        "data-node": node.id, class: `node${node.id === state.selected ? " selected" : ""}`,
        role: "treeitem", tabindex: node.id === state.selected ? 0 : -1,
        "aria-label": node.text, "aria-level": node.depth + 1,
        "aria-haspopup": "menu", "aria-controls": "node-menu",
        "aria-selected": String(node.id === state.selected),
      } : {}),
    });
    const kids = childrenOf(state.map, node.id);
    if (interactive && kids.length) group.setAttribute("aria-expanded", String(!node.collapsed));
    group.append(svgElement("rect", {
      class: "node-box", x: -node.width / 2, y: -node.height / 2, width: node.width, height: node.height,
      rx: 12, fill: root ? node.color : "#ffffff", stroke: node.color, "stroke-width": 1.8,
    }));
    const text = svgElement("text", {
      "font-family": "Segoe UI, system-ui, sans-serif", "font-size": 14, "font-weight": root ? 700 : 550,
      fill: root ? "#ffffff" : "#19263d", "text-anchor": "middle",
    });
    node.lines.forEach((line, index) => {
      text.append(svgElement("tspan", { x: 0, y: -(node.lines.length - 1) * 9.5 + 5 + index * 19 }, line));
    });
    group.append(text);
    if (node.collapsed && kids.length) {
      const badge = svgElement("circle", {
        cx: node.width / 2 - 3, cy: -node.height / 2 + 3, r: 12, fill: node.color, stroke: "#ffffff", "stroke-width": 2,
        ...(interactive ? { "data-expand": node.id, class: "expand-badge" } : {}),
      });
      if (interactive) badge.append(svgElement("title", {}, "Expand branch"));
      group.append(badge);
      group.append(svgElement("text", {
        x: node.width / 2 - 3, y: -node.height / 2 + 7, fill: "#ffffff", "text-anchor": "middle",
        "font-family": "Segoe UI, system-ui, sans-serif", "font-size": 10, "font-weight": 700,
      }, `+${kids.length}`));
    }
    target.append(group);
  }
}

function render(redraw = true, revealSelection = true) {
  closeInlineEditor();
  closeContextMenu();
  const focusedMap = document.activeElement === $("map") || $("viewport").contains(document.activeElement);
  if (redraw) {
    layout = layoutMap(state.map, text => textContext.measureText(text).width);
    $("viewport").replaceChildren();
    drawGraph($("viewport"), layout, true);
  }
  const node = selected();
  $("viewport").querySelectorAll("[data-node]").forEach(element => {
    const active = element.dataset.node === node.id;
    element.classList.toggle("selected", active);
    element.setAttribute("aria-selected", String(active));
    element.setAttribute("tabindex", active ? "0" : "-1");
  });
  $("label").value = node.text;
  $("color").value = node.color;
  renderColorPalette();
  renderLibrary();
  $("outline").replaceChildren();
  for (const item of layout.nodes) {
    const option = document.createElement("option");
    option.value = item.id; option.textContent = `${"\u00b7 ".repeat(item.depth)}${item.text}`;
    $("outline").append(option);
  }
  $("outline").value = node.id;
  const excluded = descendants(state.map, node.id);
  excluded.add(node.id);
  $("parent").replaceChildren();
  for (const item of state.map.nodes) {
    if (excluded.has(item.id)) continue;
    const option = document.createElement("option"); option.value = item.id; option.textContent = item.text;
    $("parent").append(option);
  }
  if (node.parent) $("parent").value = node.parent;
  $("count").textContent = `${state.map.nodes.length} ideas / ${layout.nodes.length} visible`;
  updateSaveState(); updateControls();
  if (revealSelection) keepSelectionVisible();
  updateTransform();
  if (focusedMap) focusSelected();
}

function focusSelected(reveal = false) {
  $("viewport").querySelector(`[data-node="${state.selected}"]`)?.focus({ preventScroll: true });
  if (reveal) $("canvas-frame").scrollIntoView({ block: "nearest" });
}

function selectNode(id, focus = true, reveal = true) {
  state.selected = id; render(false, reveal);
  if (focus) focusSelected();
}

function updateTransform() {
  $("viewport").setAttribute("transform", `translate(${view.x},${view.y}) scale(${view.scale})`);
  $("zoom").value = `${Math.round(view.scale * 1000) / 10}%`;
  scheduleSave();
}

function keepSelectionVisible() {
  const node = layout.nodes.find(item => item.id === state.selected);
  const box = $("map").getBoundingClientRect();
  const left = view.x + (node.x - node.width / 2) * view.scale;
  const right = view.x + (node.x + node.width / 2) * view.scale;
  const top = view.y + (node.y - node.height / 2) * view.scale;
  const bottom = view.y + (node.y + node.height / 2) * view.scale;
  if (right - left > box.width - 32) view.x += box.width / 2 - (left + right) / 2;
  else if (left < 16) view.x += 16 - left;
  else if (right > box.width - 16) view.x -= right - box.width + 16;
  if (bottom - top > box.height - 32) view.y += box.height / 2 - (top + bottom) / 2;
  else if (top < 16) view.y += 16 - top;
  else if (bottom > box.height - 16) view.y -= bottom - box.height + 16;
}

function fitMap() {
  const box = $("map").getBoundingClientRect();
  const bounds = layout.bounds;
  view.scale = Math.min(1.25, (box.width - 24) / bounds.width, (box.height - 24) / bounds.height);
  view.x = box.width / 2 - (bounds.x + bounds.width / 2) * view.scale;
  view.y = box.height / 2 - (bounds.y + bounds.height / 2) * view.scale;
  updateTransform();
}

function zoom(factor, point) {
  const box = $("map").getBoundingClientRect();
  const x = point ? point.x - box.left : box.width / 2;
  const y = point ? point.y - box.top : box.height / 2;
  const next = Math.max(.001, Math.min(4, view.scale * factor));
  view.x = x - (x - view.x) * next / view.scale;
  view.y = y - (y - view.y) * next / view.scale;
  view.scale = next; updateTransform();
}

function addBranch(sibling = false) {
  const node = selected();
  const parent = sibling && node.parent !== null ? node.parent : node.id;
  const id = crypto.randomUUID();
  let map = addIdea(state.map, parent, id);
  if (sibling && node.parent !== null) {
    const addition = map.nodes.pop();
    if (isMainBranch(node)) addition.side = node.side;
    map.nodes.splice(map.nodes.findIndex(item => item.id === node.id) + 1, 0, addition);
  }
  mutate(map, id, "Branch added. Give it a name.");
  editSelected();
}

function addIndependent(position) {
  const id = crypto.randomUUID();
  mutate(addIndependentIdea(state.map, id, { x: position.x, y: position.y }), id, "Independent idea added. Give it a name.", false);
  editSelected();
}

function deleteSelected() {
  const node = selected();
  mutate(removeBranch(state.map, node.id), node.parent ?? rootOf(state.map).id, "Branch deleted. Undo restores it.");
}

function toggleCollapse() {
  const node = selected();
  if (!childrenOf(state.map, node.id).length) return;
  mutate({ ...state.map, nodes: state.map.nodes.map(item => item.id === node.id ? { ...item, collapsed: !item.collapsed } : item) }, node.id, node.collapsed ? "Branch expanded." : "Branch collapsed. All child ideas are still saved in JSON.");
}

function reorder(direction) {
  const node = selected();
  const siblings = siblingsOf(node);
  const index = siblings.findIndex(item => item.id === node.id);
  const neighbor = siblings[index + direction];
  if (!neighbor) return;
  const nodes = [...state.map.nodes];
  const a = nodes.findIndex(item => item.id === node.id);
  const b = nodes.findIndex(item => item.id === neighbor.id);
  [nodes[a], nodes[b]] = [nodes[b], nodes[a]];
  const branches = new Set([node.id, neighbor.id, ...descendants(state.map, node.id), ...descendants(state.map, neighbor.id)]);
  mutate(resetPositions({ ...state.map, nodes }, branches), node.id, "Branch order updated. Affected branches returned to automatic placement.");
}

function history(from, to) {
  if (!state[from].length) return;
  state[to].push({ map: state.map, selected: state.selected });
  const previous = state[from].pop();
  state.map = previous.map; state.selected = previous.selected;
  render(); status(from === "undo" ? "Change undone." : "Change reapplied.");
}

function requestReplacement(action) {
  if (!dirty()) { action(); return; }
  pendingReplacement = action;
  $("replace-dialog").showModal();
}

function install(map, opened = false) {
  mutate(map, rootOf(map).id, opened ? "Saved map opened locally." : "New map started. Add a branch to begin.");
  if (opened) { savedDocument = serialized(); updateSaveState(); }
  fitMap();
}

function filename(extension) {
  const name = activeMap().name.replace(/[<>:"/\\|?*\u0000-\u001f]/g, "-").trim() || "my-mind-map";
  return `${name}.${extension}`;
}

function download(blob, extension, name = filename(extension)) {
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url; link.download = name; document.body.append(link); link.click(); link.remove();
  setTimeout(() => URL.revokeObjectURL(url), 30000);
}

async function exportLibrary() {
  syncActiveMap();
  const backup = validateLibrary({
    version: 1, activeId: activeMapId, customColors,
    maps: maps.map(entry => ({
      ...entry, workspace: { ...entry.workspace, savedDocument: JSON.stringify(entry.workspace.map) },
    })),
  });
  const blob = await createLibraryZip(backup);
  download(blob, "zip", "mind-map-library.zip");
  for (const entry of maps) entry.workspace.savedDocument = JSON.stringify(entry.workspace.map);
  savedDocument = serialized();
  updateSaveState();
  status(`ZIP backup created with all ${maps.length} mind map${maps.length === 1 ? "" : "s"}, folder names, and saved settings.`);
}

function importLibrary(library, replace) {
  let importedActiveId = library.activeId;
  const usedNames = new Set(maps.map(entry => entry.name));
  const incoming = replace ? library.maps : library.maps.map(entry => {
    const id = crypto.randomUUID();
    const name = uniqueMapName(entry.name, usedNames);
    usedNames.add(name);
    if (entry.id === library.activeId) importedActiveId = id;
    return { ...entry, id, name };
  });
  syncActiveMap();
  maps = replace ? incoming : [...maps, ...incoming];
  customColors = replace ? library.customColors : [...new Set([...customColors, ...library.customColors])];
  loadLibraryMap(maps.find(entry => entry.id === importedActiveId));
  status(replace ? `Library replaced with ${incoming.length} mind map${incoming.length === 1 ? "" : "s"} from the ZIP.` :
    `Added ${incoming.length} mind map${incoming.length === 1 ? "" : "s"} from the ZIP. Your previous maps were kept.`);
}

function exportSvg() {
  const bounds = layout.bounds;
  const svg = svgElement("svg", {
    xmlns: NS, width: Math.ceil(bounds.width), height: Math.ceil(bounds.height),
    viewBox: `${bounds.x} ${bounds.y} ${bounds.width} ${bounds.height}`,
    role: "img", "aria-label": rootOf(state.map).text,
  });
  svg.append(svgElement("title", {}, rootOf(state.map).text));
  svg.append(svgElement("rect", { x: bounds.x, y: bounds.y, width: bounds.width, height: bounds.height, fill: "#ffffff" }));
  drawGraph(svg, layout);
  return new Blob([new XMLSerializer().serializeToString(svg)], { type: "image/svg+xml;charset=utf-8" });
}

async function renderPng() {
  const bounds = layout.bounds;
  const scale = Math.min(2, 8192 / bounds.width, 8192 / bounds.height, Math.sqrt(16000000 / (bounds.width * bounds.height)));
  const canvas = document.createElement("canvas");
  canvas.width = Math.max(1, Math.floor(bounds.width * scale));
  canvas.height = Math.max(1, Math.floor(bounds.height * scale));
  const context = canvas.getContext("2d");
  if (!context) throw new Error("Your browser could not allocate an image canvas. Download SVG instead.");
  const url = URL.createObjectURL(exportSvg());
  try {
    const image = new Image();
    image.src = url;
    await image.decode();
    context.drawImage(image, 0, 0, canvas.width, canvas.height);
    const blob = await new Promise(resolve => canvas.toBlob(resolve, "image/png"));
    if (!blob) throw new Error("The browser could not create a PNG. Download SVG instead.");
    return blob;
  } finally { URL.revokeObjectURL(url); canvas.width = canvas.height = 0; }
}

async function exportPng() {
  download(await renderPng(), "png");
  status("PNG image created. Save JSON as well if you want to edit the map later.");
}

async function exportPdf() {
  await import("./vendor/pdf-lib.min.js?v=1.17.1");
  const png = await renderPng();
  const doc = await window.PDFLib.PDFDocument.create();
  doc.setTitle(activeMap().name);
  doc.setCreator("JustTools / Mind Map");
  const image = await doc.embedPng(await png.arrayBuffer());
  const [short, long] = window.PDFLib.PageSizes.A4;
  const page = doc.addPage(image.width >= image.height ? [long, short] : [short, long]);
  const { width, height } = page.getSize();
  const margin = 24;
  const scale = Math.min((width - 2 * margin) / image.width, (height - 2 * margin) / image.height);
  const imageWidth = image.width * scale, imageHeight = image.height * scale;
  page.drawImage(image, { x: (width - imageWidth) / 2, y: (height - imageHeight) / 2, width: imageWidth, height: imageHeight });
  download(new Blob([await doc.save()], { type: "application/pdf" }), "pdf");
  status("PDF created on one page. Save JSON or ZIP as well to keep an editable backup.");
}

$("label").addEventListener("input", () => { updateSaveState(); scheduleSave(); });
$("label").addEventListener("change", () => perform(() => {}, true));
$("label").addEventListener("keydown", event => {
  if (event.key === "Enter") { event.preventDefault(); perform(() => { $("label").blur(); focusSelected(true); }); }
  if (event.key === "Escape") { $("label").value = selected().text; updateSaveState(); saveWorkspace(); focusSelected(true); }
});
$("outline").addEventListener("change", event => {
  const id = event.target.value;
  perform(() => { selectNode(id, false); });
});
$("add-child").addEventListener("click", () => perform(() => addBranch()));
$("add-sibling").addEventListener("click", () => perform(() => addBranch(true)));
$("color-palette").addEventListener("click", event => {
  const button = event.target.closest("[data-color]");
  if (button && !button.disabled) changeColor(button.dataset.color);
});
$("color").addEventListener("change", event => changeColor(event.target.value, true));
$("collapse").addEventListener("click", () => perform(toggleCollapse));
$("expand-all").addEventListener("click", () => perform(() => mutate({ ...state.map, nodes: state.map.nodes.map(node => ({ ...node, collapsed: false })) }, state.selected, "All branches expanded.")));
$("remove").addEventListener("click", () => perform(deleteSelected));
$("flip").addEventListener("click", () => perform(() => {
  const node = selected();
  const map = { ...state.map, nodes: state.map.nodes.map(item => item.id === node.id ? { ...item, side: item.side === "left" ? "right" : "left" } : item) };
  mutate(resetPositions(map, new Set([node.id, ...descendants(map, node.id)])), node.id, "Main branch moved to the other side.");
}));
$("auto-layout").addEventListener("click", () => perform(() => {
  mutate(resetPositions(state.map), state.selected, "Automatic layout restored. Undo brings back your manual positions.");
  fitMap();
}));
for (const [id, direction] of [["move-up", -1], ["move-down", 1]]) $(id).addEventListener("click", () => perform(() => reorder(direction)));
$("parent").addEventListener("change", updateControls);
$("move").addEventListener("click", () => {
  const parent = $("parent").value;
  perform(() => mutate(moveBranch(state.map, state.selected, parent), state.selected, "Branch moved under its new parent."));
});
$("undo").addEventListener("click", () => perform(() => history("undo", "redo")));
$("redo").addEventListener("click", () => perform(() => history("redo", "undo")));
$("fit").addEventListener("click", () => perform(fitMap));
$("zoom-in").addEventListener("click", () => perform(() => zoom(1.25)));
$("zoom-out").addEventListener("click", () => perform(() => zoom(.8)));
$("new").addEventListener("click", () => perform(createMap, false));
$("library-new").addEventListener("click", () => perform(createMap, false));
$("map-list").addEventListener("click", event => {
  const button = event.target.closest("[data-map-id]");
  if (button && !button.disabled) perform(() => switchMap(button.dataset.mapId), false);
});
$("map-list").addEventListener("dblclick", event => {
  const button = event.target.closest("[data-map-id]");
  if (button && !button.disabled) {
    event.preventDefault();
    perform(() => { switchMap(button.dataset.mapId); editMapName(button); }, false);
  }
});
$("map-title").addEventListener("click", () => perform(() => editMapName($("map-title")), false));
$("library-rename").addEventListener("click", () => perform(startMapRename, false));
$("map-name-form").addEventListener("submit", event => {
  event.preventDefault();
  perform(() => {
    renameMap(activeMapId, $("map-name").value, $("map-name"));
    $("map-name-form").hidden = true;
    $("library-rename").focus({ preventScroll: true });
  }, false);
});
function cancelMapRename() {
  $("map-name-form").hidden = true;
  clearError();
  $("library-rename").focus({ preventScroll: true });
}
$("map-name-cancel").addEventListener("click", cancelMapRename);
$("map-name").addEventListener("keydown", event => {
  if (event.key === "Escape") { event.preventDefault(); cancelMapRename(); }
});
$("library-save").addEventListener("click", () => $("save").click());
$("library-save-all").addEventListener("click", () => task("Creating a library ZIP on your device...", exportLibrary, false));
$("library-open-zip").addEventListener("click", () => perform(() => $("library-zip-file").click(), false));
$("library-zip-file").addEventListener("change", () => {
  const file = $("library-zip-file").files[0];
  $("library-zip-file").value = "";
  if (!file) return;
  void task("Reading the library ZIP locally...", async () => {
    const library = validateLibrary(await readLibraryZip(file));
    pendingLibraryImport = library;
    $("library-import-summary").textContent = `"${file.name}" contains ${library.maps.length} mind map${library.maps.length === 1 ? "" : "s"}. Your current library has ${maps.length}.`;
    $("library-import-dialog").showModal();
    status("Choose whether to add the ZIP's maps or replace the current library.");
  }, false);
});
$("library-import-cancel").addEventListener("click", () => $("library-import-dialog").close());
for (const [id, replace] of [["library-import-add", false], ["library-import-replace", true]]) {
  $(id).addEventListener("click", () => {
    const library = pendingLibraryImport;
    if (library) perform(() => { importLibrary(library, replace); $("library-import-dialog").close(); }, false);
  });
}
$("library-import-dialog").addEventListener("close", () => { pendingLibraryImport = null; });
$("library-remove").addEventListener("click", () => perform(() => {
  pendingDeleteId = activeMapId;
  $("delete-map-message").textContent = `Delete "${activeMap().name}" from this browser? Download its JSON first if you need a backup. This cannot be undone. If it is the last map, an empty map will be created.`;
  $("delete-map-dialog").showModal();
}, false));
$("delete-map-cancel").addEventListener("click", () => $("delete-map-dialog").close());
$("delete-map-confirm").addEventListener("click", () => {
  const id = pendingDeleteId;
  $("delete-map-dialog").close();
  if (id) perform(() => deleteMap(id), false);
});
$("delete-map-dialog").addEventListener("close", () => { pendingDeleteId = null; });
$("keep").addEventListener("click", () => $("replace-dialog").close());
$("replace").addEventListener("click", () => {
  const action = pendingReplacement;
  $("replace-dialog").close();
  if (action) perform(action);
});
$("replace-dialog").addEventListener("close", () => { pendingReplacement = null; });
$("save").addEventListener("click", () => perform(() => {
  download(new Blob([JSON.stringify(state.map, null, 2)], { type: "application/json;charset=utf-8" }), "json");
  savedDocument = serialized(); updateSaveState();
  status("Editable JSON created. Keep this file and open it here to continue later.");
}));
$("svg-export").addEventListener("click", () => perform(() => {
  download(exportSvg(), "svg"); status("SVG image created. JSON is needed to reopen an editable map.");
}));
$("png-export").addEventListener("click", () => task("Creating a PNG on your device...", exportPng));
$("pdf-export").addEventListener("click", () => task("Creating a PDF on your device...", exportPdf));
$("open").addEventListener("click", () => perform(() => $("file").click()));
$("file").addEventListener("change", () => {
  const file = $("file").files[0];
  $("file").value = "";
  if (!file) return;
  void task("Reading the saved map locally...", async () => {
    if (file.size > 2 * 1024 * 1024) throw new Error("Choose a map smaller than 2 MB.");
    let data;
    try { data = JSON.parse(await file.text()); } catch (error) {
      if (error instanceof SyntaxError) throw new Error("The file is not valid JSON. Choose a map saved by this tool.");
      throw error;
    }
    const map = validateMap(data);
    requestReplacement(() => install(map, true));
    if (pendingReplacement) status("Choose whether to replace the current map.");
  });
});

$("map").addEventListener("wheel", event => {
  event.preventDefault();
  if (!state.busy && !gesture) zoom(Math.exp(-Math.max(-100, Math.min(100, event.deltaY)) * .002), { x: event.clientX, y: event.clientY });
}, { passive: false });
$("map").addEventListener("pointerdown", event => {
  if (state.busy || event.button !== 0 || gesture || event.target.closest("[data-expand]")) return;
  const id = event.target.closest("[data-node]")?.dataset.node;
  perform(() => {
    if (id) selectNode(id, true, false);
    else $("map").focus({ preventScroll: true });
    gesture = {
      id, pointerId: event.pointerId, x: event.clientX, y: event.clientY,
      panX: view.x, panY: view.y, scale: view.scale, dragging: false, graph: layout, dx: 0, dy: 0,
      branch: id ? new Set([id, ...descendants(state.map, id)]) : null,
      elements: new Map([...$("viewport").querySelectorAll("[data-node]")].map(element => [element.dataset.node, element])),
      links: new Map([...$("viewport").querySelectorAll("[data-edge-child]")].map(element => [element.dataset.edgeChild, element])),
    };
    $("map").setPointerCapture(event.pointerId);
    updateControls();
  });
});
function previewDrag(drag, dx, dy) {
  const positions = new Map(drag.graph.nodes.map(node => [
    node.id, drag.branch.has(node.id) ? { ...node, x: node.x + dx, y: node.y + dy } : node,
  ]));
  for (const id of drag.branch) {
    const node = positions.get(id);
    if (node) drag.elements.get(id).setAttribute("transform", `translate(${node.x},${node.y})`);
  }
  for (const edge of drag.graph.edges) {
    drag.links.get(edge.child).setAttribute("d", connectionPath(positions.get(edge.parent), positions.get(edge.child)));
  }
}
$("map").addEventListener("pointermove", event => {
  if (!gesture || gesture.pointerId !== event.pointerId || state.busy) return;
  const dx = event.clientX - gesture.x;
  const dy = event.clientY - gesture.y;
  if (!gesture.id) {
    view.x = gesture.panX + dx; view.y = gesture.panY + dy;
    $("map").classList.add("panning"); updateTransform();
  } else if (gesture.dragging || Math.hypot(dx, dy) > 6) {
    if (!gesture.dragging) status("Moving the idea and its children. Release to place them; Escape cancels.");
    gesture.dragging = true;
    gesture.dx = dx / gesture.scale; gesture.dy = dy / gesture.scale;
    gesture.elements.get(gesture.id).classList.add("dragging");
    $("map").classList.add("moving");
    previewDrag(gesture, gesture.dx, gesture.dy);
  }
});
function endGesture(event) {
  if (!gesture || gesture.pointerId !== event.pointerId) return;
  const finished = gesture; gesture = null;
  $("map").classList.remove("panning", "moving");
  finished.elements.get(finished.id)?.classList.remove("dragging");
  if ($("map").hasPointerCapture(event.pointerId)) $("map").releasePointerCapture(event.pointerId);
  updateControls();
  if (event.type === "pointercancel" || event.type === "lostpointercapture") {
    if (finished.id) previewDrag(finished, 0, 0);
    else { view.x = finished.panX; view.y = finished.panY; updateTransform(); }
    status("Move cancelled. Your map is unchanged.");
    saveWorkspace();
    return;
  }
  if (finished.dragging) {
    previewDrag(finished, 0, 0);
    if (Math.abs(finished.dx) + Math.abs(finished.dy) > .001) {
      const node = finished.graph.nodes.find(item => item.id === finished.id);
      perform(() => mutate(positionBranch(state.map, finished.id, node.x + finished.dx, node.y + finished.dy, finished.graph),
        finished.id, "Idea positioned. Its connections are unchanged; Undo is available.", false));
    }
  }
  saveWorkspace();
}
for (const event of ["pointerup", "pointercancel", "lostpointercapture"]) $("map").addEventListener(event, endGesture);
$("map").addEventListener("click", event => {
  const id = event.target.closest("[data-expand]")?.dataset.expand;
  if (id) perform(() => { selectNode(id, true, false); toggleCollapse(); });
});
$("map").addEventListener("dblclick", event => {
  const target = document.elementFromPoint(event.clientX, event.clientY)?.closest("[data-node]");
  const id = event.target.closest("[data-node]")?.dataset.node ?? target?.dataset.node;
  if (id) perform(() => {
    selectNode(id, true, false);
    if (!childrenOf(state.map, id).length) editSelected();
    else if (!selected().collapsed) toggleCollapse();
  });
});
$("map").addEventListener("contextmenu", event => {
  if (state.busy || gesture) { event.preventDefault(); return; }
  const id = event.target.closest("[data-node]")?.dataset.node;
  event.preventDefault();
  openContextMenu(id, event.clientX, event.clientY);
});
$("node-menu").addEventListener("click", event => {
  const button = event.target.closest("[data-menu-action]");
  if (!button || button.disabled) return;
  const action = button.dataset.menuAction;
  const position = menuPoint;
  closeContextMenu(true);
  if (action === "new-idea") perform(() => addIndependent(position));
  else if (action === "edit") perform(editSelected);
  else $(action).click();
});
$("node-menu").addEventListener("keydown", event => {
  const items = [...$("node-menu").querySelectorAll("button:not(:disabled):not([hidden])")];
  const index = items.indexOf(document.activeElement);
  let next;
  switch (event.key) {
    case "ArrowDown": next = (index + 1) % items.length; break;
    case "ArrowUp": next = (index - 1 + items.length) % items.length; break;
    case "Home": next = 0; break;
    case "End": next = items.length - 1; break;
    case "Escape":
    case "Tab": event.preventDefault(); closeContextMenu(true); return;
    default: return;
  }
  event.preventDefault();
  items[next].focus({ preventScroll: true });
});
document.addEventListener("pointerdown", event => {
  if (!$("node-menu").contains(event.target)) closeContextMenu();
}, true);
document.addEventListener("scroll", event => {
  if ($("node-menu").hidden || $("node-menu").contains(event.target)) return;
  if (event.target === document && scrollX === menuScroll.x && scrollY === menuScroll.y) return;
  closeContextMenu();
}, true);
window.addEventListener("resize", () => closeContextMenu());
window.addEventListener("blur", () => closeContextMenu());
$("map").addEventListener("keydown", event => {
  if (gesture) {
    if (event.key === "Escape") { event.preventDefault(); endGesture({ type: "pointercancel", pointerId: gesture.pointerId }); }
    return;
  }
  if (state.busy || event.ctrlKey || event.metaKey || event.altKey) return;
  if (event.key === "ContextMenu" || (event.shiftKey && event.key === "F10")) {
    event.preventDefault();
    const background = document.activeElement === $("map");
    const target = background ? $("map") : $("viewport").querySelector(`[data-node="${state.selected}"]`);
    const bounds = target.getBoundingClientRect();
    openContextMenu(background ? null : state.selected, bounds.left + bounds.width / 2, bounds.top + bounds.height / 2);
    return;
  }
  const index = layout.nodes.findIndex(node => node.id === state.selected);
  let action;
  switch (event.key) {
    case "Tab": if (!event.shiftKey) action = () => addBranch(); break;
    case "Enter": action = () => addBranch(true); break;
    case "F2": action = editSelected; break;
    case "Delete":
    case "Backspace": if (selected().id !== rootOf(state.map).id) action = deleteSelected; break;
    case " ": action = toggleCollapse; break;
    case "ArrowUp": action = () => selectNode(layout.nodes[Math.max(0, index - 1)].id); break;
    case "ArrowDown": action = () => selectNode(layout.nodes[Math.min(layout.nodes.length - 1, index + 1)].id); break;
    case "ArrowLeft": action = () => { if (selected().parent) selectNode(selected().parent); }; break;
    case "ArrowRight": action = () => { if (selected().collapsed) toggleCollapse(); else if (childrenOf(state.map, state.selected).length) selectNode(childrenOf(state.map, state.selected)[0].id); }; break;
    case "Home": action = () => selectNode(rootOf(state.map).id); break;
    case "End": action = () => selectNode(layout.nodes.at(-1).id); break;
  }
  if (action) { event.preventDefault(); perform(action); }
});
document.addEventListener("keydown", event => {
  if (gesture) return;
  if (event.target.closest("input,textarea,select") || $("replace-dialog").open || $("delete-map-dialog").open || $("library-import-dialog").open) return;
  if ((event.ctrlKey || event.metaKey) && (event.key.toLowerCase() === "z" || event.key.toLowerCase() === "y")) {
    event.preventDefault();
    const redo = event.shiftKey || event.key.toLowerCase() === "y";
    perform(() => history(redo ? "redo" : "undo", redo ? "undo" : "redo"));
  }
});
window.addEventListener("beforeunload", event => {
  saveWorkspace();
  if ((dirty() || libraryChanged) && !browserSaved()) { event.preventDefault(); event.returnValue = ""; }
});
window.addEventListener("pagehide", saveWorkspace);
document.addEventListener("visibilitychange", () => { if (document.hidden) saveWorkspace(); });
window.addEventListener("storage", event => {
  if ((event.key === STORAGE_KEY || event.key === null) && event.newValue !== lastStoredWorkspace) storageConflict();
});
let previousSize;
new ResizeObserver(() => {
  const { width, height } = $("map").getBoundingClientRect();
  if (previousSize) { view.x += (width - previousSize.width) / 2; view.y += (height - previousSize.height) / 2; }
  previousSize = { width, height };
  $("map").setAttribute("viewBox", `0 0 ${Math.max(1, width)} ${Math.max(1, height)}`);
  updateTransform();
}).observe($("canvas-frame"));

const restoredWorkspace = restoreWorkspace();
if (!restoredWorkspace) {
  const id = crypto.randomUUID();
  maps = [{ id, name: rootOf(state.map).text.slice(0, 100), workspace: captureWorkspace() }];
  activeMapId = id;
  libraryChanged = true;
}
render(true, !restoredWorkspace);
if (restoredWorkspace) {
  $("label").value = restoredWorkspace.label;
  lastStoredContent = workspaceContent();
} else fitMap();
storageReady = true;
saveWorkspace();
status(!$("storage-warning").hidden ? "Ready to edit, but browser saving is unavailable. See the warning and download JSON to keep your work." :
  restoredWorkspace ? "Your browser's saved map is open. Changes are saved automatically on this device." :
    "Ready. Start with the central idea, or select a branch. Changes are saved in this browser; download JSON for a backup.");
$("app-version").textContent = `v${APP_VERSION} (ready)`;
