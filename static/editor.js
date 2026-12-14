"use strict";

const projectId = window.location.pathname.split("/").filter(Boolean).slice(-2, -1)[0];
const video = document.querySelector("#video");
const subtitleLayer = document.querySelector("#subtitle-layer");
const cueList = document.querySelector("#cue-list");
const cueSearch = document.querySelector("#cue-search");
const kindFilter = document.querySelector("#kind-filter");
const editorError = document.querySelector("#editor-error");
const saveStatus = document.querySelector("#save-status");
const timelineCanvas = document.querySelector("#timeline-canvas");
const timelineRuler = document.querySelector("#timeline-ruler");
const timelineTracks = document.querySelector("#timeline-tracks");
const playhead = document.querySelector("#timeline-playhead");
const emotionWrap = document.querySelector("#emotion-wrap");
const emotionSvg = document.querySelector("#emotion-svg");
const timeReadout = document.querySelector("#time-readout");

let project = null;
let data = null;
let themes = {};
let emotionPoints = [];
let chapters = [];
let lexicon = [];
let selectedId = null;
let bulkSampleVisible = false;
let activeKind = "all";
let pxPerSecond = 90;
let saveTimer = null;
let dragState = null;

const kindLabels = { speech: "对白", sound: "音效", music: "音乐", singing: "唱歌" };
const EVENT_DISPLAY_MS = 4000;
const EVENT_LONG_MS = 8000;
const TWO_LINE_BREAKS = new Set("，。！？；：、,.!?;:".split(""));

function speechStarts() {
  return (data?.cues || [])
    .filter(cue => cue.type === "speech" && cue.visible !== false)
    .map(cue => Number(cue.start_ms))
    .sort((a, b) => a - b);
}

function cueDisplayWindows(cue, starts) {
  const start = Number(cue.start_ms);
  const end = Number(cue.end_ms);
  if (end <= start) return [];
  return [[start, end]];
}

function wrapTwoLines(text) {
  const value = String(text || "").trim();
  if (!value) return "";
  if (value.includes("\n")) return value.split("\n").slice(0, 2).join("\n");
  if (value.length <= 18) return value;
  const middle = value.length / 2;
  const punct = [];
  for (let index = 0; index < value.length; index += 1) {
    if (TWO_LINE_BREAKS.has(value[index]) && index + 1 >= 2 && index + 1 <= value.length - 2) {
      punct.push(index + 1);
    }
  }
  const spaces = [];
  for (let index = 0; index < value.length; index += 1) {
    if (value[index] === " " && index >= 2 && index <= value.length - 2) spaces.push(index);
  }
  const nearest = list => list.reduce((best, item) => (
    Math.abs(item - middle) < Math.abs(best - middle) ? item : best
  ));
  if (spaces.length && (!punct.length || Math.abs(nearest(spaces) - middle) < Math.abs(nearest(punct) - middle))) {
    const cut = nearest(spaces);
    return `${value.slice(0, cut).trim()}\n${value.slice(cut + 1).trim()}`;
  }
  let cut = punct.length ? nearest(punct) : Math.round(middle);
  cut = Math.max(2, Math.min(value.length - 2, cut));
  return `${value.slice(0, cut).trim()}\n${value.slice(cut).trim()}`;
}

function syncRangeOutputs() {
  const bindings = [
    ["bg-opacity", "bg-opacity-value", value => `${Math.round(Number(value) * 100)}%`],
    ["pos-x", "pos-x-value", value => `${Math.round(Number(value) * 100)}%`],
    ["pos-y", "pos-y-value", value => `${Math.round(Number(value) * 100)}%`],
    ["max-width", "max-width-value", value => `${Math.round(Number(value) * 100)}%`]
  ];
  for (const [inputId, outputId, format] of bindings) {
    const input = document.querySelector(`#${inputId}`);
    const output = document.querySelector(`#${outputId}`);
    if (input && output) output.textContent = format(input.value);
  }
}

function showError(message) {
  editorError.textContent = message;
  editorError.classList.remove("hidden");
}
function clearError() {
  editorError.textContent = "";
  editorError.classList.add("hidden");
}
function formatTime(ms) {
  const total = Math.max(0, Math.round(ms));
  const minutes = Math.floor(total / 60000);
  const seconds = Math.floor((total % 60000) / 1000);
  const millis = total % 1000;
  return `${String(minutes).padStart(2, "0")}:${String(seconds).padStart(2, "0")}.${String(millis).padStart(3, "0")}`;
}
function durationMs() {
  return Math.max(1, (project.duration_seconds || 0) * 1000);
}
function selectedCue() {
  return (data.cues || []).find(cue => cue.id === selectedId) || null;
}
function effectiveStyle(cue) {
  const style = Object.assign({}, data.default_style || {});
  Object.assign(style, (data.kind_styles || {})[cue.kind] || {});
  Object.assign(style, cue.style || {});
  return style;
}
const SPEAKER_COLORS = ["#4FC3F7", "#FF8A65", "#81C784", "#BA68C8", "#FFD54F", "#F06292", "#A1887F", "#90A4AE"];
const VERTICAL_FONT_FACTOR = 14 / 26;
function isPortraitCanvas() {
  const w = Number(data?.canvas?.width) || video.videoWidth || 1920;
  const h = Number(data?.canvas?.height) || video.videoHeight || 1080;
  return h > w;
}
function speakerShouldShow() {
  if (!data) return false;
  const mode = data.speaker_display || "auto";
  if (mode === "on") return true;
  if (mode === "off") return false;
  const ids = new Set();
  for (const c of data.cues || []) {
    if (c.type === "event" || c.visible === false || c.speaker == null) continue;
    ids.add(c.speaker);
  }
  return ids.size >= 2;
}
function speakerInfo(cue) {
  if (!data || !cue || cue.type === "event" || cue.speaker == null) return null;
  if (!speakerShouldShow()) return null;
  const s = (data.speakers || []).find(x => x.id === cue.speaker);
  if (s) return { label: s.label || `说话人${cue.speaker + 1}`, color: s.color || "#FFFFFF" };
  return { label: `说话人${cue.speaker + 1}`, color: "#FFFFFF" };
}
function speakerColorOf(cue) {
  if (!cue || cue.speaker == null) return null;
  const s = (data.speakers || []).find(x => x.id === cue.speaker);
  return s ? (s.color || "#FFFFFF") : null;
}
function nextSpeakerId() {
  const ids = (data.speakers || []).map(s => s.id);
  let id = 0;
  while (ids.includes(id)) id += 1;
  return id;
}
function renderSpeakerList() {
  const container = document.querySelector("#speaker-list");
  if (!container) return;
  container.replaceChildren();
  for (const s of data.speakers || []) {
    const row = document.createElement("div");
    row.className = "speaker-row";
    const color = document.createElement("input");
    color.type = "color";
    color.value = s.color || "#FFFFFF";
    color.addEventListener("input", () => {
      s.color = color.value;
      markDirty();
      renderCueList();
      renderPreview();
      renderTimeline();
    });
    const name = document.createElement("input");
    name.className = "editor-input";
    name.value = s.label || `说话人${s.id + 1}`;
    name.placeholder = `说话人${s.id + 1}`;
    name.addEventListener("input", () => {
      s.label = name.value;
      markDirty();
      renderCueList();
      renderPreview();
    });
    const del = document.createElement("button");
    del.className = "secondary-button";
    del.type = "button";
    del.textContent = "删除";
    del.addEventListener("click", () => {
      data.speakers = (data.speakers || []).filter(x => x.id !== s.id);
      for (const c of data.cues || []) {
        if (c.speaker === s.id) c.speaker = null;
      }
      markDirty();
      renderInspector();
      renderCueList();
      renderPreview();
      renderTimeline();
    });
    row.append(color, name, del);
    container.append(row);
  }
}
function hexToRgba(hex, opacity) {
  const text = (hex || "#000000").replace("#", "");
  const full = text.length === 3 ? text.split("").map(char => char + char).join("") : text;
  const red = parseInt(full.slice(0, 2), 16);
  const green = parseInt(full.slice(2, 4), 16);
  const blue = parseInt(full.slice(4, 6), 16);
  return `rgba(${red},${green},${blue},${opacity})`;
}
// —— WPS 风格撤销/重做：状态列表 + 指针 + 历史下拉 ——
let historyStates = [];
let historyIndex = -1;
let historyTimer = null;
let historyRestoring = false;

function snapshotData() {
  try {
    return JSON.stringify(data);
  } catch (error) {
    return null;
  }
}
function historyLabel() {
  const cue = selectedCue();
  const time = new Date().toLocaleTimeString("zh-CN");
  if (cue) return `编辑「${String(cue.text || "").slice(0, 10)}」 · ${time}`;
  return `编辑 · ${time}`;
}
function recordHistory() {
  const snap = snapshotData();
  if (snap === null) return;
  if (historyIndex >= 0 && historyStates[historyIndex] && historyStates[historyIndex].snap === snap) {
    return;
  }
  if (historyIndex < historyStates.length - 1) {
    historyStates = historyStates.slice(0, historyIndex + 1);
  }
  historyStates.push({ snap, label: historyLabel(), cueId: selectedId });
  if (historyStates.length > 101) historyStates.shift();
  historyIndex = historyStates.length - 1;
  updateHistoryUI();
}
function scheduleHistory() {
  // 立即记录一步：每次修改都单独成步，保证「上一步/下一步」逐步回退
  if (historyRestoring) return;
  recordHistory();
}
function flushHistory() {
  if (historyTimer) {
    window.clearTimeout(historyTimer);
    historyTimer = null;
  }
  recordHistory();
}
function resetHistory() {
  historyStates = [{ snap: snapshotData(), label: "初始状态", cueId: null }];
  historyIndex = 0;
  historyTimer = null;
  updateHistoryUI();
}
function refreshEditors() {
  if (!data) return;
  if (selectedId && !(data.cues || []).some(cue => cue.id === selectedId)) selectedId = null;
  renderCueList();
  renderInspector();
  renderPreview();
  renderTimeline();
  renderEmotion();
  updateHistoryUI();
}
function persistAfterHistory() {
  historyRestoring = true;
  markDirty();
  historyRestoring = false;
}
function firstChangedCueId(beforeSnap, afterSnap) {
  try {
    const before = JSON.parse(beforeSnap || "{}");
    const after = JSON.parse(afterSnap || "{}");
    const beforeMap = new Map((before.cues || []).map(cue => [cue.id, cue]));
    const afterMap = new Map((after.cues || []).map(cue => [cue.id, cue]));
    for (const [id, cue] of afterMap) {
      const prev = beforeMap.get(id);
      if (!prev || JSON.stringify(prev) !== JSON.stringify(cue)) return id;
    }
    for (const id of beforeMap.keys()) {
      if (!afterMap.has(id)) return id;
    }
  } catch (error) {
    return null;
  }
  return null;
}
function fillBulkControls(style) {
  const setValue = (id, value) => {
    const el = document.querySelector(id);
    if (el) el.value = value;
  };
  setValue("#bulk-font-size", Math.round(Number(style.font_size || 26)));
  setValue("#bulk-font-family", style.font_family || "");
  setValue("#bulk-color", style.color || "#ffffff");
  setValue("#bulk-outline-color", style.outline_color || "#000000");
  setValue("#bulk-outline-width", Number(style.outline_width || 0));
  setValue("#bulk-bg-color", style.background_color || "#000000");
  setValue("#bulk-bg-opacity", Number(style.background_opacity || 0));
  setValue("#bulk-align", style.align || "center");
  setValue("#bulk-pos-x", Number(style.x ?? 0.5));
  setValue("#bulk-pos-y", Number(style.y ?? 0.87));
  const bold = document.querySelector("#bulk-bold");
  if (bold) bold.checked = Boolean(Number(style.bold || 0));
}
function applyHistoryIndex(index) {
  flushHistory();
  const target = Math.max(0, Math.min(index, historyStates.length - 1));
  if (target === historyIndex) return;
  const beforeSnap = snapshotData();
  const bulkPanel = document.querySelector("#bulk-panel");
  const wasBulk = Boolean(bulkPanel && bulkPanel.open);
  historyIndex = target;
  const state = historyStates[historyIndex];
  data = JSON.parse(state.snap);
  let focusId = state.cueId;
  if (!focusId || !(data.cues || []).some(cue => cue.id === focusId)) {
    focusId = firstChangedCueId(beforeSnap, state.snap);
  }
  if (focusId && (data.cues || []).some(cue => cue.id === focusId)) {
    selectedId = focusId;
  }
  bulkSampleVisible = false;
  if (wasBulk) {
    // 处于批量编辑：保持面板展开，并把控件回显为恢复后的状态
    if (bulkPanel) bulkPanel.open = true;
    const focusCue = selectedCue();
    if (focusCue) fillBulkControls(effectiveStyle(focusCue));
    refreshEditors();
  } else {
    if (bulkPanel) bulkPanel.open = false;
    if (focusId && (data.cues || []).some(cue => cue.id === focusId)) {
      selectCue(focusId);
    } else {
      refreshEditors();
    }
  }
  updateHistoryUI();
  persistAfterHistory();
}
function undo() {
  flushHistory();
  if (historyIndex <= 0) return;
  applyHistoryIndex(historyIndex - 1);
}
function redo() {
  flushHistory();
  if (historyIndex >= historyStates.length - 1) return;
  applyHistoryIndex(historyIndex + 1);
}
function renderHistoryMenu() {
  const menu = document.querySelector("#history-menu");
  if (!menu) return;
  if (!historyStates.length) {
    menu.innerHTML = "";
    return;
  }
  menu.innerHTML = historyStates
    .map((state, index) => {
      const active = index === historyIndex ? " active" : "";
      return `<button type="button" class="history-item${active}" data-index="${index}">${state.label}</button>`;
    })
    .reverse()
    .join("");
}
function updateHistoryUI() {
  const undoBtn = document.querySelector("#undo-button");
  if (undoBtn) undoBtn.disabled = historyIndex <= 0;
  const redoBtn = document.querySelector("#redo-button");
  if (redoBtn) redoBtn.disabled = historyIndex >= historyStates.length - 1;
  renderHistoryMenu();
}
function toggleHistoryMenu() {
  const menu = document.querySelector("#history-menu");
  if (!menu) return;
  menu.classList.toggle("open");
  if (menu.classList.contains("open")) renderHistoryMenu();
}
function markDirty() {
  scheduleHistory();
  saveStatus.textContent = "未保存";
  window.clearTimeout(saveTimer);
  saveTimer = window.setTimeout(saveProject, 900);
}
async function saveProject() {
  if (!data) return;
  saveStatus.textContent = "保存中…";
  try {
    const response = await fetch(`/api/projects/${projectId}/subtitle-project`, {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ data })
    });
    const result = await response.json();
    if (!response.ok) throw new Error(result.detail || "保存失败");
    data = result.data;
    if (historyIndex >= 0 && historyStates[historyIndex]) {
      historyStates[historyIndex].snap = snapshotData();
    }
    updateHistoryUI();
    saveStatus.textContent = `已保存 ${new Date().toLocaleTimeString("zh-CN")}`;
    loadChapters();
  } catch (error) {
    saveStatus.textContent = "保存失败";
    showError(error.message);
  }
}

function renderCueList() {
  const query = cueSearch.value.trim().toLowerCase();
  cueList.replaceChildren();
  const items = (data.cues || []).filter(cue => {
    if (activeKind !== "all" && cue.kind !== activeKind) return false;
    return !query || String(cue.text).toLowerCase().includes(query);
  });
  document.querySelector("#cue-count").textContent = `${items.length} 条`;
  for (const cue of items) {
    const item = document.createElement("div");
    item.className = "cue-item" + (cue.id === selectedId ? " active" : "");
    const dot = speakerColorOf(cue);
    const dotHtml = dot ? `<span class="speaker-dot" style="background:${dot}"></span>` : "";
    item.innerHTML = `${dotHtml}<span class="badge ${cue.kind}">${kindLabels[cue.kind] || cue.kind}</span><span class="time">${formatTime(cue.start_ms)}</span>${cue.text}`;
    item.addEventListener("click", () => selectCue(cue.id));
    cueList.appendChild(item);
  }
}
function selectCue(cueId) {
  const bulkPanel = document.querySelector("#bulk-panel");
  if (bulkPanel) bulkPanel.open = false;
  bulkSampleVisible = false;
  selectedId = cueId;
  const cue = selectedCue();
  if (cue) {
    const timeMs = video.currentTime * 1000;
    if (timeMs < cue.start_ms || timeMs > cue.end_ms) video.currentTime = cue.start_ms / 1000;
  }
  renderCueList();
  renderPreview();
  renderInspector();
  renderTimeline();
}
function renderInspector() {
  const cue = selectedCue();
  const style = cue ? effectiveStyle(cue) : (data.default_style || {});
  document.querySelector("#font-family").value = style.font_family || "Microsoft YaHei";
  const sizeFactor = isPortraitCanvas() ? VERTICAL_FONT_FACTOR : 1;
  document.querySelector("#font-size").value = Math.round(Number(style.font_size || 26) * sizeFactor);
  document.querySelector("#text-color").value = style.color || "#FFFFFF";
  document.querySelector("#outline-color").value = style.outline_color || "#000000";
  document.querySelector("#outline-width").value = Number(style.outline_width || 0);
  document.querySelector("#bg-color").value = style.background_color || "#000000";
  document.querySelector("#bg-opacity").value = Number(style.background_opacity || 0);
  document.querySelector("#align").value = style.align || "center";
  document.querySelector("#pos-x").value = Number(style.x || 0.5);
  document.querySelector("#pos-y").value = Number(style.y || 0.87);
  document.querySelector("#max-width").value = Number(style.max_width || 0.8);
  document.querySelector("#bold").checked = Boolean(Number(style.bold || 0));
  document.querySelector("#start-ms").value = cue ? cue.start_ms : "";
  document.querySelector("#end-ms").value = cue ? cue.end_ms : "";
  document.querySelector("#start-ms").disabled = !cue;
  document.querySelector("#end-ms").disabled = !cue;
  const textInput = document.querySelector("#cue-text");
  textInput.value = cue ? cue.text : "";
  textInput.disabled = !cue;
  const fps = Number(data.canvas?.fps || 30);
  document.querySelector("#frame-info").textContent = cue
    ? `起始帧 ${Math.round(cue.start_ms / 1000 * fps)} · 结束帧 ${Math.round(cue.end_ms / 1000 * fps)} · ${fps.toFixed(2)} fps`
    : "未选择字幕";
  syncRangeOutputs();
  const speakerSelect = document.querySelector("#speaker-select");
  if (speakerSelect) {
    speakerSelect.innerHTML = '<option value="">未分配</option>' +
      (data.speakers || []).map(s => `<option value="${s.id}">${s.label || `说话人${s.id + 1}`}</option>`).join("");
    speakerSelect.value = cue && cue.speaker != null ? String(cue.speaker) : "";
  }
  const speakerDisplay = document.querySelector("#speaker-display");
  if (speakerDisplay) speakerDisplay.value = data.speaker_display || "auto";
  const bulkSpeaker = document.querySelector("#bulk-speaker");
  if (bulkSpeaker) {
    bulkSpeaker.innerHTML = '<option value="keep">保持</option><option value="none">清除</option>' +
      (data.speakers || []).map(s => `<option value="${s.id}">${s.label || `说话人${s.id + 1}`}</option>`).join("");
  }
  renderSpeakerList();
}
function styleValue(key, value) {
  const cue = selectedCue();
  if (cue) {
    cue.style = Object.assign({}, cue.style || {}, { [key]: value });
  } else {
    data.default_style[key] = value;
  }
markDirty();
  syncRangeOutputs();
  renderPreview();
  renderTimeline();
}
function videoContentRect() {
  const boxW = video.clientWidth || subtitleLayer.clientWidth || 1;
  const boxH = video.clientHeight || subtitleLayer.clientHeight || 1;
  const canvasWidth = Number(data?.canvas?.width) || video.videoWidth || 1920;
  const canvasHeight = Number(data?.canvas?.height) || video.videoHeight || 1080;
  const ratio = Math.min(boxW / canvasWidth, boxH / canvasHeight) || boxW / canvasWidth;
  const width = canvasWidth * ratio;
  const height = canvasHeight * ratio;
  return { left: (boxW - width) / 2, top: (boxH - height) / 2, width, height, canvasWidth };
}
function createSubtitleBox(cue, selected) {
  const style = effectiveStyle(cue);
  const rect = videoContentRect();
  const box = document.createElement("div");
  box.className = "subtitle-box" + (selected ? " selected" : "");
  if (cue.type === "event") {
    box.textContent = cue.text;
  } else {
    const sp = speakerInfo(cue);
    const bodyText = wrapTwoLines(cue.text);
    if (sp) {
      const prefix = document.createElement("span");
      prefix.className = "speaker-prefix";
      prefix.style.color = sp.color;
      prefix.textContent = `${sp.label}：`;
      box.textContent = bodyText;
      box.prepend(prefix);
    } else {
      box.textContent = bodyText;
    }
  }
  box.style.left = `${rect.left + Number(style.x ?? 0.5) * rect.width}px`;
  box.style.top = `${rect.top + Number(style.y ?? 0.87) * rect.height}px`;
  const rawMaxWidth = Number(style.max_width || 0.8);
  box.style.maxWidth = `${Math.min(1, Math.max(0.3, rawMaxWidth)) * rect.width}px`;
  const scale = rect.height / 480;
  const baseFont = Number(style.font_size || 26);
  const isPortrait = rect.height > rect.width;
  let fontSize;
  if (isPortrait) {
    fontSize = Math.max(10, baseFont * scale * VERTICAL_FONT_FACTOR);
  } else {
    const fontBoost = selected ? 1.35 : 1.25;
    fontSize = Math.max(selected ? 22 : 20, baseFont * scale * fontBoost);
  }
  box.style.fontSize = `${fontSize}px`;
  box.style.fontFamily = style.font_family || "Microsoft YaHei";
  box.style.color = style.color || "#fff";
  box.style.fontWeight = Number(style.bold || 0) ? "800" : "600";
  box.style.background = Number(style.background_opacity || 0) > 0
    ? hexToRgba(style.background_color || "#000", Number(style.background_opacity)) : "transparent";
  const outline = Number(style.outline_width || 0);
  box.style.textShadow = outline > 0
    ? `0 0 ${outline * 2}px ${style.outline_color || "#000"}, 1px 1px 2px ${style.outline_color || "#000"}` : "none";
  if (cue.__sample) {
    // 批量预览示例：不绑定任何交互
  } else if (selected) {
    const handle = document.createElement("span");
    handle.className = "resize-handle";
    handle.addEventListener("pointerdown", event => startResize(event, cue));
    box.appendChild(handle);
    const widthHandle = document.createElement("span");
    widthHandle.className = "width-handle";
    widthHandle.addEventListener("pointerdown", event => startResizeWidth(event, cue));
    box.appendChild(widthHandle);
    box.addEventListener("pointerdown", event => startMove(event, cue, box));
    box.addEventListener("click", event => event.stopPropagation());
  } else {
    box.addEventListener("click", event => {
      event.stopPropagation();
      selectCue(cue.id);
    });
  }
  return box;
}

function createEventLabel(cue, solo) {
  const style = effectiveStyle(cue);
  const rect = videoContentRect();
  const box = document.createElement("div");
  box.className = `event-label ${cue.kind}` + (solo ? " solo" : "");
  if (cue.kind === "music") {
    box.classList.add("music-notes");
    const track = document.createElement("div");
    track.className = "music-track";
    const notes = "♩♪♫♬♪♫♩♬".repeat(2);
    for (let index = 0; index < notes.length; index += 1) {
      const span = document.createElement("span");
      span.textContent = notes[index];
      track.appendChild(span);
    }
    box.appendChild(track);
    box.style.color = style.color || "#FFFFFF";
    applyMusicFrame(box);
  } else {
    box.textContent = cue.text;
  }
  const x = Number(style.x ?? 0.5);
  const y = Math.max(0.05, Number(style.y ?? 0.87) - 0.085);
  box.style.left = `${rect.left + x * rect.width}px`;
  box.style.top = `${rect.top + y * rect.height}px`;
  const scale = rect.height / 480;
  const size = Math.max(14, Number(style.font_size || 26) * scale * (solo ? 1 : 0.78));
  box.style.fontSize = `${size}px`;
  box.style.maxWidth = `${Math.min(1, Math.max(0.3, Number(style.max_width || 0.8))) * rect.width}px`;
  if (!cue.__sample) {
    box.addEventListener("click", event => {
      event.stopPropagation();
      selectCue(cue.id);
    });
  }
  return box;
}

function renderPreview() {
  if (!data) return;
  const bulkPanel = document.querySelector("#bulk-panel");
  const probeMs = video.currentTime * 1000;
  if (bulkPanel && bulkPanel.open) {
    const probeStarts = speechStarts();
    const scopeTargets = bulkTargets();
    const hasRealCue = scopeTargets.some(item => {
      if (item.visible === false) return false;
      return cueDisplayWindows(item, probeStarts).some(
        ([start, end]) => probeMs >= start && probeMs <= end
      );
    });
    if (!hasRealCue) {
      // 作用范围内当前时刻没有真实字幕，才用示例字幕展示批量样式效果（仅预览）
      renderBulkSample();
      return;
    }
    bulkSampleVisible = false;
  }
  subtitleLayer.replaceChildren();
  const timeMs = video.currentTime * 1000;
  const cue = selectedCue();
  if (cue) {
    subtitleLayer.appendChild(createSubtitleBox(cue, true));
    return;
  }
  const starts = speechStarts();
  const active = (data.cues || []).filter(item => {
    if (item.visible === false) return false;
    return cueDisplayWindows(item, starts).some(([start, end]) => timeMs >= start && timeMs <= end);
  });
  const speech = active.filter(item => item.type !== "event");
  const events = active.filter(item => item.type === "event");
  if (speech.length) {
    const primary = speech[0];
    const merged = speech.length === 1
      ? primary
      : Object.assign({}, primary, { text: speech.map(item => item.text).join(" ") });
    subtitleLayer.appendChild(createSubtitleBox(merged, false));
    for (const event of events) subtitleLayer.appendChild(createEventLabel(event, false));
    return;
  }
  for (const event of events) subtitleLayer.appendChild(createEventLabel(event, true));
}
function bulkSampleCue(kind, text) {
  const cues = (data && data.cues) || [];
  let pool = cues;
  try {
    const scoped = bulkTargets();
    if (scoped.length) pool = scoped;
  } catch (error) {
    pool = cues;
  }
  const source = pool.find(cue => cue.kind === kind);
  const base = Object.assign({}, (source && source.style) || {});
  let live = {};
  try {
    live = bulkStyleFromControls();
  } catch (error) {
    live = {};
  }
  return {
    id: `__sample_${kind}`,
    type: kind === "speech" ? "speech" : "event",
    kind,
    text,
    style: Object.assign(base, live),
    __sample: true,
  };
}
function renderBulkSample() {
  if (!data) return;
  subtitleLayer.replaceChildren();
  subtitleLayer.appendChild(createSubtitleBox(bulkSampleCue("speech", "示例字幕（宽度可调）"), false));
  subtitleLayer.appendChild(createEventLabel(bulkSampleCue("sound", "（示例音效）"), true));
}
function startMove(event, cue, box) {
  event.preventDefault();
  event.stopPropagation();
  const rect = videoContentRect();
  const startX = event.clientX;
  const startY = event.clientY;
  const style = effectiveStyle(cue);
  const originX = Number(style.x ?? 0.5);
  const originY = Number(style.y ?? 0.87);
  dragState = { type: "move", cue, originX, originY };
  const move = moveEvent => {
    const x = Math.max(0.02, Math.min(0.98, originX + (moveEvent.clientX - startX) / Math.max(1, rect.width)));
    const y = Math.max(0.02, Math.min(0.98, originY + (moveEvent.clientY - startY) / Math.max(1, rect.height)));
    cue.style = Object.assign({}, cue.style || {}, { x: Number(x.toFixed(3)), y: Number(y.toFixed(3)) });
    box.style.left = `${rect.left + x * rect.width}px`;
    box.style.top = `${rect.top + y * rect.height}px`;
    document.querySelector("#pos-x").value = x.toFixed(3);
    document.querySelector("#pos-y").value = y.toFixed(3);
    syncRangeOutputs();
  };
  const up = () => {
    window.removeEventListener("pointermove", move);
    window.removeEventListener("pointerup", up);
    dragState = null;
    markDirty();
    renderTimeline();
  };
  window.addEventListener("pointermove", move);
  window.addEventListener("pointerup", up);
}
function startResize(event, cue) {
  event.preventDefault();
  event.stopPropagation();
  const startY = event.clientY;
  const style = effectiveStyle(cue);
  const origin = Number(style.font_size || 26);
  const move = moveEvent => {
    const value = Math.max(8, Math.min(200, origin + (moveEvent.clientY - startY) * 0.6));
    cue.style = Object.assign({}, cue.style || {}, { font_size: Math.round(value) });
    renderPreview();
    document.querySelector("#font-size").value = Math.round(value);
  };
  const up = () => {
    window.removeEventListener("pointermove", move);
    window.removeEventListener("pointerup", up);
    markDirty();
  };
  window.addEventListener("pointermove", move);
  window.addEventListener("pointerup", up);
}

function startResizeWidth(event, cue) {
  event.preventDefault();
  event.stopPropagation();
  const rect = videoContentRect();
  const startX = event.clientX;
  const style = effectiveStyle(cue);
  const origin = Number(style.max_width || 0.8);
  const move = moveEvent => {
    const delta = (moveEvent.clientX - startX) / Math.max(1, rect.width);
    const value = Math.max(0.3, Math.min(1, origin + delta));
    const rounded = Math.round(value * 100) / 100;
    cue.style = Object.assign({}, cue.style || {}, { max_width: rounded });
    renderPreview();
    const input = document.querySelector("#max-width");
    if (input) input.value = String(rounded);
    syncRangeOutputs();
  };
  const up = () => {
    window.removeEventListener("pointermove", move);
    window.removeEventListener("pointerup", up);
    markDirty();
  };
  window.addEventListener("pointermove", move);
  window.addEventListener("pointerup", up);
}

function renderTimeline() {
  if (!data) return;
  const duration = durationMs();
  const pxPerMs = pxPerSecond / 1000;
  const width = Math.max(900, duration * pxPerMs);
  timelineCanvas.style.width = `${width}px`;
  timelineRuler.replaceChildren();
  const tickInterval = pxPerSecond >= 120 ? 1000 : pxPerSecond >= 60 ? 2000 : pxPerSecond >= 30 ? 5000 : 10000;
  for (let ms = 0; ms <= duration; ms += tickInterval) {
    const tick = document.createElement("div");
    tick.className = "ruler-tick";
    tick.style.left = `${ms * pxPerMs}px`;
    tick.textContent = formatTime(ms).slice(0, 5);
    timelineRuler.appendChild(tick);
  }
  timelineTracks.replaceChildren();
  const rows = { speech: 0, singing: 0, sound: 1, music: 2 };
  for (let index = 0; index < 3; index += 1) {
    const track = document.createElement("div");
    track.className = "track";
    track.style.top = `${index * 46}px`;
    timelineTracks.appendChild(track);
  }
  for (const cue of data.cues || []) {
    if (activeKind !== "all" && cue.kind !== activeKind) continue;
    const block = document.createElement("div");
    block.className = `block ${cue.kind}` + (cue.id === selectedId ? " active" : "");
    block.style.left = `${cue.start_ms * pxPerMs}px`;
    block.style.width = `${Math.max(8, (cue.end_ms - cue.start_ms) * pxPerMs)}px`;
    block.style.top = `${(rows[cue.kind] ?? 0) * 46 + 8}px`;
    block.title = `${formatTime(cue.start_ms)} → ${formatTime(cue.end_ms)}`;
    block.textContent = String(cue.text).replace(/[♪\[\]（）]/g, "").slice(0, 18);
    const leftHandle = document.createElement("span");
    leftHandle.className = "handle left";
    const rightHandle = document.createElement("span");
    rightHandle.className = "handle right";
    block.append(leftHandle, rightHandle);
    block.addEventListener("pointerdown", event => startBlockDrag(event, cue, block, "move"));
    leftHandle.addEventListener("pointerdown", event => startBlockDrag(event, cue, block, "left"));
    rightHandle.addEventListener("pointerdown", event => startBlockDrag(event, cue, block, "right"));
    block.addEventListener("click", event => { event.stopPropagation(); selectCue(cue.id); });
    timelineTracks.appendChild(block);
  }
  document.querySelectorAll(".chapter-mark").forEach(node => node.remove());
  for (const chapter of chapters) {
    const mark = document.createElement("div");
    mark.className = "chapter-mark";
    mark.style.left = `${chapter.start_ms * pxPerMs}px`;
    mark.innerHTML = `<span>${chapter.title}</span>`;
    timelineCanvas.appendChild(mark);
  }
  updatePlayhead();
}
function startBlockDrag(event, cue, block, mode) {
  event.preventDefault();
  event.stopPropagation();
  const startX = event.clientX;
  const originStart = cue.start_ms;
  const originEnd = cue.end_ms;
  const pxPerMs = pxPerSecond / 1000;
  const move = moveEvent => {
    const deltaMs = (moveEvent.clientX - startX) / pxPerMs;
    if (mode === "move") {
      const shift = Math.max(-originStart, Math.min(durationMs() - originEnd, deltaMs));
      cue.start_ms = Math.round(originStart + shift);
      cue.end_ms = Math.round(originEnd + shift);
    } else if (mode === "left") {
      cue.start_ms = Math.max(0, Math.min(originEnd - 100, Math.round(originStart + deltaMs)));
    } else {
      cue.end_ms = Math.min(durationMs(), Math.max(originStart + 100, Math.round(originEnd + deltaMs)));
    }
    block.style.left = `${cue.start_ms * pxPerMs}px`;
    block.style.width = `${Math.max(8, (cue.end_ms - cue.start_ms) * pxPerMs)}px`;
    renderInspector();
  };
  const up = () => {
    window.removeEventListener("pointermove", move);
    window.removeEventListener("pointerup", up);
    markDirty();
    renderPreview();
  };
  window.addEventListener("pointermove", move);
  window.addEventListener("pointerup", up);
}
function updatePlayhead() {
  const timeMs = video.currentTime * 1000;
  playhead.style.left = `${timeMs * (pxPerSecond / 1000)}px`;
  timeReadout.textContent = formatTime(timeMs);
  if (!video.paused) {
    const x = timeMs * (pxPerSecond / 1000);
    const margin = 60;
    const view = document.querySelector("#timeline-scroll");
    if (view) {
      if (x < view.scrollLeft + margin) {
        view.scrollLeft = Math.max(0, x - margin);
      } else if (x > view.scrollLeft + view.clientWidth - margin) {
        view.scrollLeft = x - view.clientWidth + margin;
      }
    }
  }
  renderPreview();
  renderEmotionOrb();
}
function renderEmotion() {
  if (!data) return;
  const config = data.emotion || {};
  const visible = false;
  emotionWrap.classList.toggle("visible", visible);
  emotionWrap.classList.toggle("top", config.position === "top");
  emotionWrap.style.setProperty("--emotion-height", `${config.height || 60}px`);
  if (!visible) { emotionSvg.innerHTML = ""; renderEmotionOrb(); return; }
  const width = 1000, height = 100;
  const duration = durationMs();
  let path = `M0 ${height}`;
  for (const point of emotionPoints) {
    const x = Math.min(width, point.t_ms / duration * width);
    const y = height - Math.max(0, Math.min(1, point.value)) * (height - 8);
    path += ` L${x.toFixed(1)} ${y.toFixed(1)}`;
  }
  path += ` L${width} ${height} Z`;
  emotionSvg.setAttribute("viewBox", `0 0 ${width} ${height}`);
  emotionSvg.innerHTML = `<path d="${path}" fill="${config.color || "#2F80ED"}" opacity="0.35"></path>`;
  renderEmotionOrb();
}
function emotionValueAt(ms) {
  if (!emotionPoints.length) return 0;
  const first = emotionPoints[0];
  if (ms <= first.t_ms) return Number(first.value) || 0;
  const last = emotionPoints[emotionPoints.length - 1];
  if (ms >= last.t_ms) return Number(last.value) || 0;
  let lo = 0;
  let hi = emotionPoints.length - 1;
  while (lo + 1 < hi) {
    const mid = (lo + hi) >> 1;
    if (emotionPoints[mid].t_ms <= ms) lo = mid;
    else hi = mid;
  }
  const a = emotionPoints[lo];
  const b = emotionPoints[hi];
  const span = (b.t_ms - a.t_ms) || 1;
  const ratio = (ms - a.t_ms) / span;
  const va = Number(a.value) || 0;
  const vb = Number(b.value) || 0;
  return va + (vb - va) * ratio;
}
function emotionColorAt(value) {
  if (value >= 0.8) return "#ff4136";
  if (value >= 0.62) return "#b06bff";
  if (value >= 0.45) return "#38bdf8";
  return "rgba(255,255,255,.28)";
}
const ORB_TICKS = 60;
let orbDialReady = false;
function initOrbDial() {
  const ticks = document.querySelector("#orb-ticks");
  const wave = document.querySelector("#orb-wave");
  if (!ticks || !wave || orbDialReady) return;
  const lines = [];
  for (let i = 0; i < ORB_TICKS; i += 1) {
    const angle = (i / ORB_TICKS) * Math.PI * 2 - Math.PI / 2;
    const x1 = (60 + Math.cos(angle) * 44).toFixed(1);
    const y1 = (60 + Math.sin(angle) * 44).toFixed(1);
    const x2 = (60 + Math.cos(angle) * 51).toFixed(1);
    const y2 = (60 + Math.sin(angle) * 51).toFixed(1);
    lines.push(
      `<line x1="${x1}" y1="${y1}" x2="${x2}" y2="${y2}" ` +
        `stroke="rgba(255,255,255,.22)" stroke-width="3" stroke-linecap="round"></line>`
    );
  }
  ticks.innerHTML = lines.join("");
  const bars = [];
  for (let i = 0; i < 13; i += 1) {
    bars.push(
      `<rect x="${42 + i * 3}" y="84" width="2" height="4" rx="1" ` +
        `fill="rgba(255,255,255,.55)"></rect>`
    );
  }
  wave.innerHTML = bars.join("");
  orbDialReady = true;
}
function emotionMoodAt(value) {
  if (value >= 0.8) return "激动";
  if (value >= 0.62) return "紧张";
  if (value >= 0.45) return "活跃";
  return "平静";
}
function renderEmotionOrb() {
  const orb = document.querySelector("#emotion-orb");
  if (!orb || !data) return;
  const enabled = false;
  orb.style.display = enabled ? "grid" : "none";
  if (!enabled) return;
  initOrbDial();
  const value = Math.max(0, Math.min(1, emotionValueAt(video.currentTime * 1000)));
  const color = emotionColorAt(value);
  const neutral = color === "rgba(255,255,255,.28)";
  const lit = Math.round(value * ORB_TICKS);
  document.querySelectorAll("#orb-ticks line").forEach((line, index) => {
    line.setAttribute("stroke", index < lit ? color : "rgba(255,255,255,.22)");
  });
  const mood = document.querySelector("#orb-mood");
  if (mood) {
    mood.textContent = emotionMoodAt(value);
    mood.style.color = neutral ? "#ffffff" : color;
  }
  const valueEl = document.querySelector("#orb-value");
  if (valueEl) valueEl.textContent = `${Math.round(value * 100)}%`;
  const phase = video.currentTime * 6;
  document.querySelectorAll("#orb-wave rect").forEach((bar, index) => {
    const amp = 3 + Math.abs(Math.sin(phase + index * 0.7)) * value * 12;
    bar.setAttribute("height", amp.toFixed(1));
    bar.setAttribute("y", (88 - amp).toFixed(1));
    bar.setAttribute("fill", neutral ? "rgba(255,255,255,.55)" : color);
  });
}
function renderChapters() {
  const box = document.querySelector("#chapter-list");
  box.replaceChildren();
  for (const chapter of chapters) {
    const item = document.createElement("div");
    item.className = "item";
    item.textContent = `${formatTime(chapter.start_ms)} · ${chapter.title}`;
    item.addEventListener("click", () => { video.currentTime = chapter.start_ms / 1000; });
    box.appendChild(item);
  }
  renderTimeline();
}
async function loadChapters() {
  try {
    const response = await fetch(`/api/projects/${projectId}/chapters`, { cache: "no-store" });
    const result = await response.json();
    if (response.ok) { chapters = result.items; renderChapters(); }
  } catch (error) { /* ignore */ }
}
function renderLexicon() {
  const box = document.querySelector("#lexicon-list");
  box.replaceChildren();
  for (const item of lexicon) {
    const row = document.createElement("div");
    row.className = "item";
    row.innerHTML = `<span>${item.label} → ${item.replacement}</span>`;
    const button = document.createElement("button");
    button.className = "chip";
    button.textContent = "删除";
    button.addEventListener("click", async () => {
      await fetch(`/api/lexicon/${item.id}`, { method: "DELETE" });
      lexicon = lexicon.filter(entry => entry.id !== item.id);
      renderLexicon();
    });
    row.appendChild(button);
    box.appendChild(row);
  }
}
async function addLexicon() {
  const label = document.querySelector("#lexicon-label").value.trim();
  const replacement = document.querySelector("#lexicon-replacement").value.trim();
  if (!label || !replacement) { showError("词典的标签和替换文本都不能为空。"); return; }
  const response = await fetch("/api/lexicon", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ label, replacement })
  });
  if (response.ok) {
    document.querySelector("#lexicon-label").value = "";
    document.querySelector("#lexicon-replacement").value = "";
    await loadLexicon();
  }
}
async function loadLexicon() {
  const response = await fetch("/api/lexicon", { cache: "no-store" });
  const result = await response.json();
  lexicon = result.items || [];
  renderLexicon();
}
function applyLexicon() {
  const map = Object.fromEntries(lexicon.map(item => [item.label, item.replacement]));
  for (const cue of data.cues || []) {
    if (cue.type !== "event") continue;
    const label = cue.label || String(cue.text).replace(/[（）[\]♪]/g, "");
    const replacement = map[label];
    if (!replacement) continue;
    cue.text = cue.kind === "music" ? `[♪${replacement}♪]` : `（${replacement}）`;
  }
  markDirty();
  renderCueList();
  renderPreview();
  renderTimeline();
}

function renderExportStatus(exports) {
  const statusBox = document.querySelector("#export-status");
  const linksBox = document.querySelector("#download-links");
  statusBox.textContent = "";
  linksBox.replaceChildren();
  for (const [variant, info] of Object.entries(exports || {})) {
    const task = info.latest_task;
    const status = task ? (task.status === "succeeded" ? "已完成" : task.status === "failed" ? "失败" : "处理中") : "未导出";
    statusBox.textContent += `${info.label}：${status}  `;
    if (info.available && info.url) {
      const link = document.createElement("a");
      link.href = info.url;
      link.textContent = `下载${info.label}`;
      linksBox.appendChild(link);
    }
  }
}
async function exportVariant(variant) {
  clearError();
  const response = await fetch(`/api/projects/${projectId}/export/${variant}`, { method: "POST" });
  const result = await response.json();
  if (!response.ok) { showError(result.detail || "导出任务提交失败"); return; }
  document.querySelector("#export-status").textContent = "导出任务已排队，正在生成…";
  pollExports();
}
async function pollExports() {
  for (let index = 0; index < 120; index += 1) {
    await new Promise(resolve => window.setTimeout(resolve, 1500));
    const response = await fetch(`/api/projects/${projectId}`, { cache: "no-store" });
    const result = await response.json();
    if (!response.ok) return;
    renderExportStatus(result.exports || {});
    const tasks = Object.values(result.exports || {}).map(info => info.latest_task?.status);
    if (tasks.some(status => status === "queued" || status === "running")) continue;
    const anyAvailable = Object.values(result.exports || {}).some(info => info.available);
    if (anyAvailable) return;
  }
}
function addCue() {
  const timeMs = Math.round(video.currentTime * 1000);
  const cue = {
    id: `cue-${Date.now()}`,
    source_id: null,
    type: "speech",
    kind: "speech",
    text: "新字幕",
    start_ms: timeMs,
    end_ms: Math.min(durationMs(), timeMs + 2000),
    visible: true,
    style: {}
  };
  data.cues.push(cue);
  selectedId = cue.id;
  markDirty();
  renderCueList();
  renderInspector();
  renderPreview();
  renderTimeline();
}
function deleteCue() {
  if (!selectedId) return;
  data.cues = data.cues.filter(cue => cue.id !== selectedId);
  selectedId = null;
  markDirty();
  renderCueList();
  renderInspector();
  renderPreview();
  renderTimeline();
}
function duplicateCue() {
  const cue = selectedCue();
  if (!cue) return;
  const copy = JSON.parse(JSON.stringify(cue));
  copy.id = `cue-${Date.now()}`;
  copy.start_ms = Math.min(durationMs(), cue.end_ms);
  copy.end_ms = Math.min(durationMs(), copy.start_ms + (cue.end_ms - cue.start_ms));
  data.cues.push(copy);
  selectedId = copy.id;
  markDirty();
  renderCueList();
  renderInspector();
  renderPreview();
  renderTimeline();
}
function downloadFile(name, content, type) {
  const blob = new Blob([content], { type });
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = name;
  link.click();
  URL.revokeObjectURL(url);
}

async function init() {
  try {
    const response = await fetch(`/api/projects/${projectId}`, { cache: "no-store" });
    const result = await response.json();
    if (!response.ok) throw new Error(result.detail || "项目读取失败");
    project = result;
    document.querySelector("#project-title").textContent = project.original_filename;
    video.src = project.video_url;
    document.querySelector("#back-link").href = "/";

    const [projectResponse, themeResponse] = await Promise.all([
      fetch(`/api/projects/${projectId}/subtitle-project`, { cache: "no-store" }),
      fetch("/api/themes", { cache: "no-store" })
    ]);
    const projectPayload = await projectResponse.json();
    const themePayload = await themeResponse.json();
    if (!projectResponse.ok) throw new Error(projectPayload.detail || "字幕工程读取失败");
    data = projectPayload.data;
    if (!data.default_style) data.default_style = {};
    data.default_style.font_size = 26;
    themes = themePayload.items || {};
    document.querySelector("#theme-select").innerHTML = Object.entries(themes)
      .map(([key, theme]) => `<option value="${key}">${theme.label || key}</option>`).join("");
    document.querySelector("#theme-select").value = data.theme || "cinema";
    const emotionResponse = await fetch(`/api/projects/${projectId}/emotion`, { cache: "no-store" });
    if (emotionResponse.ok) {
      const emotionData = await emotionResponse.json();
      emotionPoints = emotionData.points || [];
    }
    await loadLexicon();
    await loadChapters();
    const emotionConfig = data.emotion || {};
    document.querySelector("#emotion-visible").checked = emotionConfig.visible === true;
    document.querySelector("#emotion-color").value = emotionConfig.color || "#2F80ED";
    document.querySelector("#emotion-height").value = emotionConfig.height || 60;
    document.querySelector("#emotion-position").value = emotionConfig.position || "bottom";
    renderCueList();
    renderInspector();
    renderEmotion();
    renderTimeline();
    renderPreview();
    resetHistory();
  } catch (error) {
    showError(error.message);
  }
}

function bindStyleInput(id, key, transform) {
  document.querySelector(id).addEventListener("input", event => {
    const raw = event.target.type === "checkbox" ? event.target.checked : event.target.value;
    const value = transform ? transform(raw, event.target) : raw;
    styleValue(key, value);
  });
}
bindStyleInput("#font-family", "font_family");
document.querySelector("#font-size").addEventListener("input", event => {
  const factor = isPortraitCanvas() ? VERTICAL_FONT_FACTOR : 1;
  const actual = Math.round(Number(event.target.value) / factor);
  styleValue("font_size", actual);
});
bindStyleInput("#text-color", "color");
bindStyleInput("#outline-color", "outline_color");
bindStyleInput("#outline-width", "outline_width", value => Number(value));
bindStyleInput("#bg-color", "background_color");
bindStyleInput("#bg-opacity", "background_opacity", value => Number(value));
bindStyleInput("#align", "align");
bindStyleInput("#pos-x", "x", value => Number(value));
bindStyleInput("#pos-y", "y", value => Number(value));
bindStyleInput("#max-width", "max_width", value => Number(value));
bindStyleInput("#bold", "bold", value => (value ? 1 : 0));
document.querySelector("#cue-text").addEventListener("input", event => {
  const cue = selectedCue();
  if (!cue) return;
  cue.text = event.target.value;
  markDirty();
  renderCueList();
  renderPreview();
  renderTimeline();
});
document.querySelector("#start-ms").addEventListener("input", event => {
  const cue = selectedCue();
  if (!cue) return;
  cue.start_ms = Math.max(0, Math.min(cue.end_ms - 100, Number(event.target.value) || 0));
  markDirty();
  renderPreview();
  renderTimeline();
  renderInspector();
});
document.querySelector("#end-ms").addEventListener("input", event => {
  const cue = selectedCue();
  if (!cue) return;
  cue.end_ms = Math.max(cue.start_ms + 100, Number(event.target.value) || 0);
  markDirty();
  renderPreview();
  renderTimeline();
  renderInspector();
});
document.querySelector("#apply-theme").addEventListener("click", () => {
  const themeName = document.querySelector("#theme-select").value;
  const theme = themes[themeName];
  if (!theme) return;
  data.theme = themeName;
  data.default_style = JSON.parse(JSON.stringify(theme.default_style));
  data.kind_styles = JSON.parse(JSON.stringify(theme.kind_styles || {}));
  // 清掉每条字幕单独覆盖的样式键，让主题真正应用到全部字幕（只保留拖动位置 x/y）
  for (const cue of data.cues || []) {
    if (!cue.style) continue;
    const keep = {};
    if (cue.style.x !== undefined) keep.x = cue.style.x;
    if (cue.style.y !== undefined) keep.y = cue.style.y;
    cue.style = keep;
  }
  markDirty();
  renderCueList();
  renderInspector();
  renderPreview();
  renderTimeline();
});
document.querySelector("#emotion-visible").addEventListener("change", event => {
  data.emotion = Object.assign({}, data.emotion || {}, { visible: event.target.checked });
  markDirty();
  renderEmotion();
});
document.querySelector("#emotion-color").addEventListener("input", event => {
  data.emotion = Object.assign({}, data.emotion || {}, { color: event.target.value });
  markDirty(); renderEmotion();
});
document.querySelector("#emotion-height").addEventListener("input", event => {
  data.emotion = Object.assign({}, data.emotion || {}, { height: Number(event.target.value) });
  markDirty(); renderEmotion();
});
document.querySelector("#emotion-position").addEventListener("change", event => {
  data.emotion = Object.assign({}, data.emotion || {}, { position: event.target.value });
  markDirty(); renderEmotion();
});
document.querySelector("#add-cue").addEventListener("click", addCue);
document.querySelector("#add-at-playhead").addEventListener("click", addCue);
document.querySelector("#delete-cue").addEventListener("click", deleteCue);
document.querySelector("#duplicate-cue").addEventListener("click", duplicateCue);
document.querySelector("#save-button").addEventListener("click", saveProject);
document.querySelector("#undo-button").addEventListener("click", undo);
document.querySelector("#redo-button").addEventListener("click", redo);
document.querySelector("#history-toggle").addEventListener("click", event => {
  event.stopPropagation();
  toggleHistoryMenu();
});
document.querySelector("#history-menu").addEventListener("click", event => {
  const item = event.target.closest("[data-index]");
  if (!item) return;
  applyHistoryIndex(Number(item.dataset.index));
  document.querySelector("#history-menu").classList.remove("open");
});
document.addEventListener("click", event => {
  const menu = document.querySelector("#history-menu");
  if (menu && menu.classList.contains("open") && !event.target.closest(".history-wrap")) {
    menu.classList.remove("open");
  }
});
document.addEventListener("keydown", event => {
  const tag = (event.target.tagName || "").toLowerCase();
  if (tag === "input" || tag === "textarea") return;
  if (!(event.ctrlKey || event.metaKey)) return;
  const key = event.key.toLowerCase();
  if (key === "z") {
    event.preventDefault();
    if (event.shiftKey) redo();
    else undo();
  } else if (key === "y") {
    event.preventDefault();
    redo();
  }
});
document.querySelector("#cue-search").addEventListener("input", renderCueList);
kindFilter.addEventListener("click", event => {
  const button = event.target.closest("[data-kind]");
  if (!button) return;
  activeKind = button.dataset.kind;
  kindFilter.querySelectorAll(".chip").forEach(chip => chip.classList.toggle("active", chip === button));
  renderCueList();
  renderTimeline();
});
document.querySelector("#export-cinema").addEventListener("click", () => exportVariant("cinema"));
document.querySelector("#export-vertical").addEventListener("click", () => exportVariant("vertical"));
document.querySelector("#export-subtitle-only").addEventListener("click", () => exportVariant("subtitle_only"));
document.querySelector("#export-package").addEventListener("click", () => exportVariant("package"));
document.querySelector("#lexicon-add").addEventListener("click", addLexicon);
document.querySelector("#apply-lexicon").addEventListener("click", applyLexicon);
document.querySelector("#export-json").addEventListener("click", () => {
  downloadFile(`shengjian-${projectId.slice(0, 8)}-events.json`, JSON.stringify(data.cues, null, 2), "application/json");
});
document.querySelector("#export-csv").addEventListener("click", () => {
  const rows = [["start_ms", "end_ms", "kind", "text"]];
  for (const cue of data.cues || []) rows.push([cue.start_ms, cue.end_ms, cue.kind, cue.text]);
  const csv = rows.map(row => row.map(value => `"${String(value).replace(/"/g, '""')}"`).join(",")).join("\n");
  downloadFile(`shengjian-${projectId.slice(0, 8)}-events.csv`, "\ufeff" + csv, "text/csv");
});
const timelineScroll = document.querySelector("#timeline-scroll");
function zoomTimeline(factor) {
  const focusMs = video.currentTime * 1000;
  pxPerSecond = Math.max(20, Math.min(400, pxPerSecond * factor));
  renderTimeline();
  renderEmotion();
  const x = focusMs * (pxPerSecond / 1000);
  timelineScroll.scrollLeft = Math.max(0, x - timelineScroll.clientWidth / 2);
}
timelineScroll.addEventListener("wheel", event => {
  if (event.shiftKey) {
    timelineScroll.scrollLeft += event.deltaY;
    event.preventDefault();
    return;
  }
  event.preventDefault();
  const factor = Math.exp(-event.deltaY * 0.0015);
  zoomTimeline(factor);
}, { passive: false });
let timelinePan = null;
timelineScroll.addEventListener("pointerdown", event => {
  if (event.button !== 0) return;
  if (event.target.closest(".timeline-block, .resize-handle, button")) return;
  timelinePan = { x: event.clientX, scroll: timelineScroll.scrollLeft };
  timelineScroll.classList.add("panning");
});
window.addEventListener("pointermove", event => {
  if (!timelinePan) return;
  timelineScroll.scrollLeft = timelinePan.scroll - (event.clientX - timelinePan.x);
});
window.addEventListener("pointerup", () => {
  if (!timelinePan) return;
  timelineScroll.classList.remove("panning");
  timelinePan = null;
});
document.querySelector("#timeline-zoom-in").addEventListener("click", () => zoomTimeline(1.25));
document.querySelector("#timeline-zoom-out").addEventListener("click", () => zoomTimeline(0.8));
video.addEventListener("timeupdate", updatePlayhead);
video.addEventListener("seeked", updatePlayhead);
video.addEventListener("loadedmetadata", () => { renderPreview(); renderTimeline(); renderEmotion(); });
video.addEventListener("play", () => {
  if (selectedId) selectCue(null);
});
window.addEventListener("resize", renderPreview);
const previewStageEl = document.querySelector(".preview-stage");
if (previewStageEl) {
  previewStageEl.addEventListener("click", () => {
    if (selectedId) selectCue(null);
  });
}
const bulkPanelEl = document.querySelector("#bulk-panel");
const bulkCloseBtn = document.querySelector("#bulk-close");
if (bulkCloseBtn) {
  bulkCloseBtn.addEventListener("click", () => {
    const panel = document.querySelector("#bulk-panel");
    if (panel) panel.open = false;
    bulkSampleVisible = false;
    renderPreview();
    renderInspector();
  });
}
if (bulkPanelEl) {
  bulkPanelEl.addEventListener("toggle", () => {
    if (bulkPanelEl.open) {
      bulkSampleVisible = true;
      if (selectedId) selectedId = null;
    }
    renderPreview();
  });
}
window.addEventListener("keydown", event => {
  if (["INPUT", "TEXTAREA", "SELECT"].includes(event.target.tagName)) return;
  if (event.code === "Space") { event.preventDefault(); video.paused ? video.play() : video.pause(); }
  if (event.code === "Escape") { event.preventDefault(); selectCue(null); }
  if (event.code === "Delete" || event.code === "Backspace") { event.preventDefault(); deleteCue(); }
  const arrowCue = selectedCue();
  const dx = event.code === "ArrowLeft" ? -1 : event.code === "ArrowRight" ? 1 : 0;
  const dy = event.code === "ArrowUp" ? -1 : event.code === "ArrowDown" ? 1 : 0;
  if (arrowCue && (dx || dy)) {
    event.preventDefault();
    const step = event.shiftKey ? 0.002 : 0.01;
    const style = effectiveStyle(arrowCue);
    arrowCue.style = Object.assign({}, arrowCue.style || {});
    if (dx) arrowCue.style.x = Math.max(0, Math.min(1, Number(style.x || 0.5) + dx * step));
    if (dy) arrowCue.style.y = Math.max(0, Math.min(1, Number(style.y || 0.87) + dy * step));
    markDirty();
    renderInspector();
    renderPreview();
    renderTimeline();
  } else if (dx) {
    event.preventDefault();
    const step = dx / (data.canvas?.fps || 30);
    video.currentTime = Math.max(0, Math.min(video.duration || 0, video.currentTime + step));
  }
});
// ⚠️ 临时：验证声音事件映射效果用，项目完成前删除本函数与下方绑定。
async function refreshEvents() {
  const button = document.querySelector("#refresh-events");
  if (button) button.disabled = true;
  saveStatus.textContent = "正在重新识别声音事件…";
  try {
    const response = await fetch(`/api/projects/${projectId}/refresh-events`, { method: "POST" });
    const result = await response.json();
    if (!response.ok) throw new Error(result.detail || "重新识别失败");
    data = result.data;
    selectedId = null;
    saveStatus.textContent = `已重新识别 · ${result.event_count} 条`;
    renderCueList();
    renderInspector();
    renderPreview();
    renderTimeline();
    renderEmotion();
  } catch (error) {
    saveStatus.textContent = "重新识别失败";
    showError(error.message);
  } finally {
    if (button) button.disabled = false;
  }
}
document.querySelector("#refresh-events").addEventListener("click", refreshEvents);

// 分享：在线观看链接 + 二维码（SVG），他人扫码即可观赏放映。
async function openShare() {
  const panel = document.querySelector("#share-panel");
  const qr = document.querySelector("#share-qr");
  const link = document.querySelector("#share-link");
  const visit = document.querySelector("#share-visit");
  panel.classList.remove("hidden");
  qr.innerHTML = "<span class='share-hint'>正在生成…</span>";
  try {
    const response = await fetch(`/api/projects/${projectId}/share`);
    const result = await response.json();
    if (!response.ok) throw new Error(result.detail || "分享链接生成失败");
    link.value = result.url;
    visit.href = result.url;
    if (result.qr_svg) {
      qr.innerHTML = result.qr_svg;
    } else {
      qr.innerHTML = "<span class='share-hint'>二维码组件未安装（pip install qrcode），可直接复制链接分享。</span>";
    }
  } catch (error) {
    qr.innerHTML = `<span class='share-hint'>${error.message}</span>`;
  }
}
function closeShare() {
  document.querySelector("#share-panel").classList.add("hidden");
}
document.querySelector("#share-open").addEventListener("click", openShare);
document.querySelector("#share-close").addEventListener("click", closeShare);
document.querySelector("#share-panel").addEventListener("click", event => {
  if (event.target === event.currentTarget) closeShare();
});
document.querySelector("#share-copy").addEventListener("click", async () => {
  const link = document.querySelector("#share-link");
  try {
    await navigator.clipboard.writeText(link.value);
    saveStatus.textContent = "链接已复制";
  } catch (error) {
    link.select();
    saveStatus.textContent = "请手动复制链接";
  }
});

function bulkEl(id) {
  return document.querySelector(id);
}
function bulkLabelMatch(cue, label) {
  if (!label) return false;
  return (cue.label || "") === label || (cue.text || "").includes(label);
}
function bulkTargets() {
  if (!data || !Array.isArray(data.cues)) return [];
  const scope = bulkEl("#bulk-scope").value;
  if (scope === "all") return data.cues.slice();
  if (scope === "label") {
    const label = (bulkEl("#bulk-label").value || "").trim();
    return data.cues.filter(cue => bulkLabelMatch(cue, label));
  }
  if (scope.startsWith("kind:")) {
    const kind = scope.slice(5);
    return data.cues.filter(cue => cue.kind === kind);
  }
  return data.cues.slice();
}
function bulkFinished(targets) {
  markDirty();
  renderCueList();
  renderInspector();
  renderPreview();
  renderTimeline();
  saveStatus.textContent = `已修改 ${targets.length} 条（未保存）`;
}
function bulkApply(apply) {
  const targets = bulkTargets();
  if (!targets.length) {
    saveStatus.textContent = "该范围内没有字幕";
    return;
  }
  targets.forEach(cue => {
    cue.style = Object.assign({}, cue.style || {});
    apply(cue);
  });
  bulkFinished(targets);
}
function bulkStyle(updates) {
  bulkApply(cue => Object.assign(cue.style, updates));
}
function clampValue(value, min, max) {
  return Math.max(min, Math.min(max, value));
}
function bulkStyleFromControls() {
  const raw = id => document.querySelector(id).value;
  const num = (id, fallback) => {
    const parsed = Number(raw(id));
    return Number.isNaN(parsed) ? fallback : parsed;
  };
  const updates = {
    font_size: clampValue(num("#bulk-font-size", 26), 8, 200),
    color: raw("#bulk-color"),
    outline_color: raw("#bulk-outline-color"),
    outline_width: clampValue(num("#bulk-outline-width", 0), 0, 20),
    background_color: raw("#bulk-bg-color"),
    background_opacity: clampValue(num("#bulk-bg-opacity", 0), 0, 1),
    align: raw("#bulk-align"),
    bold: document.querySelector("#bulk-bold").checked ? 1 : 0,
    x: clampValue(num("#bulk-pos-x", 0.5), 0, 1),
    y: clampValue(num("#bulk-pos-y", 0.87), 0, 1),
  };
  const family = (raw("#bulk-font-family") || "").trim();
  if (family) updates.font_family = family;
  return updates;
}
function applyBulkAll() {
  const targets = bulkTargets();
  if (!targets.length) {
    saveStatus.textContent = "该范围内没有字幕";
    return;
  }
  const styleUpdates = bulkStyleFromControls();
  const visibility = bulkEl("#bulk-visibility").value;
  const speakerVal = bulkEl("#bulk-speaker").value;
  const prefix = bulkEl("#bulk-text-prefix").value || "";
  const suffix = bulkEl("#bulk-text-suffix").value || "";
  const offset = Number(bulkEl("#bulk-time-offset").value) || 0;
  const scale = Number(bulkEl("#bulk-time-scale").value) || 1;
  targets.forEach(cue => {
    cue.style = Object.assign({}, cue.style || {}, styleUpdates);
    if (visibility === "show") cue.visible = true;
    if (visibility === "hide") cue.visible = false;
    if (speakerVal === "none") cue.speaker = null;
    else if (speakerVal !== "keep") cue.speaker = Number(speakerVal);
    if (prefix || suffix) cue.text = `${prefix}${cue.text || ""}${suffix}`;
    if (offset || scale !== 1) {
      const start = Math.max(0, Math.round((cue.start_ms || 0) * scale + offset));
      const end = Math.round((cue.end_ms || 0) * scale + offset);
      cue.start_ms = start;
      cue.end_ms = Math.max(start + 1, end);
    }
  });
  bulkSampleVisible = false;
  bulkFinished(targets);
}
bulkEl("#bulk-apply-all").addEventListener("click", applyBulkAll);
bulkEl("#bulk-apply-kind-color").addEventListener("click", () => {
  const palette = { speech: "#ffffff", sound: "#ffd166", music: "#b06bff", singing: "#38bdf8" };
  bulkSampleVisible = false;
  bulkApply(cue => {
    cue.style.color = palette[cue.kind] || "#ffffff";
  });
});
bulkEl("#bulk-apply-label-color").addEventListener("click", () => {
  if (!data || !Array.isArray(data.cues)) return;
  const label = (bulkEl("#bulk-label").value || "").trim();
  if (!label) {
    saveStatus.textContent = "请先填写标签";
    return;
  }
  const color = bulkEl("#bulk-label-color").value;
  const targets = data.cues.filter(cue => bulkLabelMatch(cue, label));
  if (!targets.length) {
    saveStatus.textContent = "没有匹配该标签的字幕";
    return;
  }
  targets.forEach(cue => {
    cue.style = Object.assign({}, cue.style || {});
    cue.style.color = color;
  });
  bulkSampleVisible = false;
  bulkFinished(targets);
});
const bulkFieldMap = {
  "#bulk-font-size": el => ({ font_size: clampValue(Number(el.value) || 26, 8, 200) }),
  "#bulk-font-family": el => (el.value.trim() ? { font_family: el.value.trim() } : {}),
  "#bulk-color": el => ({ color: el.value }),
  "#bulk-outline-color": el => ({ outline_color: el.value }),
  "#bulk-outline-width": el => ({ outline_width: clampValue(Number(el.value) || 0, 0, 20) }),
  "#bulk-bg-color": el => ({ background_color: el.value }),
  "#bulk-bg-opacity": el => ({ background_opacity: clampValue(Number(el.value) || 0, 0, 1) }),
  "#bulk-align": el => ({ align: el.value }),
  "#bulk-bold": el => ({ bold: el.checked ? 1 : 0 }),
  "#bulk-pos-x": el => ({ x: clampValue(Number(el.value) || 0.5, 0, 1) }),
  "#bulk-pos-y": el => ({ y: clampValue(Number(el.value) || 0.87, 0, 1) }),
};
let bulkLiveTimer = null;
const bulkLiveIds = [
  "#bulk-font-size", "#bulk-font-family", "#bulk-color", "#bulk-outline-color",
  "#bulk-outline-width", "#bulk-bg-color", "#bulk-bg-opacity", "#bulk-align",
  "#bulk-bold", "#bulk-pos-x", "#bulk-pos-y", "#bulk-scope", "#bulk-label",
];
function applyBulkLive(id, el) {
  const build = bulkFieldMap[id];
  if (!build || !data) {
    // 范围/标签这类控件只做示例预览，不改真实字幕
    bulkSampleVisible = true;
    renderPreview();
    return;
  }
  const updates = build(el);
  if (!Object.keys(updates).length) return;
  const targets = bulkTargets();
  if (!targets.length) return;
  targets.forEach(cue => {
    cue.style = Object.assign({}, cue.style || {}, updates);
  });
  bulkSampleVisible = false;
  markDirty();
  renderCueList();
  renderPreview();
  renderTimeline();
  saveStatus.textContent = `批量修改 ${targets.length} 条（可撤销）`;
}
bulkLiveIds.forEach(id => {
  const el = document.querySelector(id);
  if (!el) return;
  el.addEventListener("input", () => {
    if (bulkLiveTimer) window.clearTimeout(bulkLiveTimer);
    bulkLiveTimer = window.setTimeout(() => {
      bulkLiveTimer = null;
      applyBulkLive(id, el);
    }, 160);
  });
});
document.querySelector("#play-all").addEventListener("click", () => {
  window.open(`/watch/${projectId}`, "_blank", "noopener");
});

const STYLE_PRESETS = {
  cinema: { font_family: "Microsoft YaHei", font_size: 24, color: "#FFFFFF", outline_color: "#000000", outline_width: 4, background_color: "#000000", background_opacity: 0, bold: 1 },
  night: { font_family: "Microsoft YaHei", font_size: 24, color: "#FFD166", outline_color: "#222222", outline_width: 3, background_color: "#000000", background_opacity: 0, bold: 1 },
  a11y: { font_family: "Arial", font_size: 32, color: "#FFFFFF", outline_color: "#000000", outline_width: 6, background_color: "#000000", background_opacity: 0.65, bold: 1 },
  warm: { font_family: "SimHei", font_size: 26, color: "#FF9F43", outline_color: "#000000", outline_width: 3, background_color: "#000000", background_opacity: 0, bold: 1 },
  minimal: { font_family: "Noto Sans SC", font_size: 20, color: "#E7EEFB", outline_color: "#000000", outline_width: 0, background_color: "#000000", background_opacity: 0, bold: 0 },
};
function applyPresetStyle(preset, label) {
  if (!data || !preset) return;
  const targets = selectedCue() ? [selectedCue()] : data.cues.slice();
  if (!targets.length) {
    saveStatus.textContent = "没有可应用的字幕";
    return;
  }
  targets.forEach(cue => {
    cue.style = Object.assign({}, cue.style || {}, preset);
  });
  markDirty();
  renderCueList();
  renderInspector();
  renderPreview();
  renderTimeline();
  saveStatus.textContent = `已应用预设「${label}」到 ${targets.length} 条`;
}
document.querySelector("#preset-row").addEventListener("click", event => {
  const button = event.target.closest("[data-preset]");
  if (!button) return;
  applyPresetStyle(STYLE_PRESETS[button.dataset.preset], button.textContent);
});
const CUSTOM_PRESETS_KEY = "shengjian:customPresets";
function loadCustomPresets() {
  try {
    const list = JSON.parse(localStorage.getItem(CUSTOM_PRESETS_KEY) || "[]");
    return Array.isArray(list) ? list : [];
  } catch (error) {
    return [];
  }
}
function saveCustomPresets(list) {
  try {
    localStorage.setItem(CUSTOM_PRESETS_KEY, JSON.stringify(list));
  } catch (error) {
    saveStatus.textContent = "本地存储不可用，预设未保存";
  }
}
function renderCustomPresets() {
  const row = document.querySelector("#custom-preset-row");
  if (!row) return;
  const presets = loadCustomPresets();
  row.replaceChildren();
  presets.forEach((item, index) => {
    const wrap = document.createElement("span");
    wrap.className = "preset-wrap";
    const btn = document.createElement("button");
    btn.className = "preset-btn";
    btn.type = "button";
    btn.dataset.customPreset = String(index);
    btn.textContent = item.name;
    const del = document.createElement("button");
    del.className = "preset-del";
    del.type = "button";
    del.dataset.presetDelete = String(index);
    del.textContent = "×";
    wrap.appendChild(btn);
    wrap.appendChild(del);
    row.appendChild(wrap);
  });
}
function currentStyleSnapshot() {
  const cue = selectedCue();
  const style = cue ? effectiveStyle(cue) : (data.default_style || {});
  const keys = ["font_family", "font_size", "color", "outline_color", "outline_width",
    "background_color", "background_opacity", "align", "bold", "x", "y", "max_width"];
  const snapshot = {};
  keys.forEach(key => {
    if (style[key] !== undefined) snapshot[key] = style[key];
  });
  return snapshot;
}
document.querySelector("#custom-preset-row").addEventListener("click", event => {
  const del = event.target.closest("[data-preset-delete]");
  if (del) {
    const list = loadCustomPresets();
    list.splice(Number(del.dataset.presetDelete), 1);
    saveCustomPresets(list);
    renderCustomPresets();
    return;
  }
  const btn = event.target.closest("[data-custom-preset]");
  if (!btn) return;
  const item = loadCustomPresets()[Number(btn.dataset.customPreset)];
  if (item) applyPresetStyle(item.style, item.name);
});
document.querySelector("#preset-save").addEventListener("click", () => {
  const name = (document.querySelector("#preset-name").value || "").trim();
  if (!name) {
    saveStatus.textContent = "请填写预设名";
    return;
  }
  const list = loadCustomPresets();
  list.push({ name, style: currentStyleSnapshot() });
  saveCustomPresets(list);
  renderCustomPresets();
  document.querySelector("#preset-name").value = "";
  saveStatus.textContent = `已保存预设「${name}」`;
});
renderCustomPresets();
document.querySelectorAll("[data-pos-x],[data-pos-y]").forEach(button => {
  button.addEventListener("click", () => {
    const cue = selectedCue();
    if (!cue) {
      saveStatus.textContent = "请先选中字幕后调整位置";
      return;
    }
    cue.style = Object.assign({}, cue.style || {});
    if (button.dataset.posX !== undefined) cue.style.x = Number(button.dataset.posX);
    if (button.dataset.posY !== undefined) cue.style.y = Number(button.dataset.posY);
    markDirty();
    renderInspector();
    renderPreview();
    renderTimeline();
    saveStatus.textContent = "已调整位置";
  });
});

document.querySelector("#open-bulk").addEventListener("click", () => {
  const panel = document.querySelector("#bulk-panel");
  if (!panel) return;
  panel.open = true;
  bulkSampleVisible = true;
  panel.scrollIntoView({ behavior: "smooth", block: "start" });
  renderPreview();
});

init();

// 让全屏作用于整个预览容器（视频 + 字幕叠加层），避免原生 video 全屏后字幕消失
(function setupPreviewFullscreen() {
  const stage = document.querySelector("#preview-stage");
  const btn = document.querySelector("#stage-fullscreen");
  if (!stage || !btn) return;
  const toggle = () => {
    if (document.fullscreenElement === stage) {
      document.exitFullscreen?.();
    } else {
      stage.requestFullscreen?.();
    }
  };
  btn.addEventListener("click", event => {
    event.stopPropagation();
    toggle();
  });
  document.addEventListener("fullscreenchange", () => {
    const el = document.fullscreenElement;
    // 拦截 video 原生全屏 → 转 stage 全屏（字幕跟随显示）
    if (el && el.tagName === "VIDEO" && stage && stage.requestFullscreen) {
      document.exitFullscreen?.().then(() => stage.requestFullscreen?.()).catch(() => {});
      return;
    }
    const active = document.fullscreenElement === stage;
    btn.textContent = active ? "✕" : "⛶";
    btn.title = active ? "退出全屏" : "全屏";
    renderPreview();
  });
})();

// 按视频时间直接计算音乐音符的位置（不依赖 CSS 动画，DOM 重建后也不会跳变/卡顿）
function applyMusicFrame(el) {
  const now = video.currentTime;
  const energy = Math.max(0, Math.min(1, emotionValueAt(now * 1000)));
  const phase = now * 5;
  const track = el.querySelector(".music-track");
  if (track) {
    const offset = (now * 6.25) % 50;
    track.style.transform = `translateX(-${offset.toFixed(2)}%)`;
  }
  el.querySelectorAll("span").forEach((span, index) => {
    const bob = (0.35 + 0.65 * Math.abs(Math.sin(phase + index * 0.7))) * energy;
    span.style.transform = `translateY(${(-bob * 16).toFixed(1)}px) scale(${(
      0.82 + 0.6 * energy
    ).toFixed(2)})`;
    span.style.opacity = (0.5 + 0.5 * energy).toFixed(2);
  });
}

// 持续刷新当前显示的音乐音符（时间驱动，避免动画重启抖动）
function animateMusicNotes() {
  const el = document.querySelector(".event-label.music-notes");
  if (el) applyMusicFrame(el);
requestAnimationFrame(animateMusicNotes);

document.querySelector("#speaker-select").addEventListener("change", event => {
  const cue = selectedCue();
  if (!cue) return;
  cue.speaker = event.target.value === "" ? null : Number(event.target.value);
  markDirty();
  renderCueList();
  renderPreview();
  renderTimeline();
});
document.querySelector("#speaker-display").addEventListener("change", event => {
  data.speaker_display = event.target.value;
  markDirty();
  renderPreview();
  renderCueList();
  renderTimeline();
});
document.querySelector("#speaker-add").addEventListener("click", () => {
  if (!data.speakers) data.speakers = [];
  const id = nextSpeakerId();
  data.speakers.push({
    id,
    label: `说话人${id + 1}`,
    color: SPEAKER_COLORS[id % SPEAKER_COLORS.length],
  });
  markDirty();
  renderInspector();
  renderCueList();
  renderPreview();
  renderTimeline();
});
document.querySelector("#speaker-diarize").addEventListener("click", async (event) => {
  if (!data) return;
  const btn = event.currentTarget;
  if (btn.disabled) return;
  btn.disabled = true;
  saveStatus.textContent = "识别说话人中…";
  try {
    const response = await fetch(`/api/projects/${projectId}/diarize-speakers`, { method: "POST" });
    const result = await response.json();
    if (!response.ok) throw new Error(result.detail || "识别失败");
    data = result.data;
    saveStatus.textContent = `说话人识别完成 ${new Date().toLocaleTimeString("zh-CN")}`;
    renderCueList();
    renderInspector();
    renderPreview();
    renderTimeline();
  } catch (error) {
    saveStatus.textContent = "识别失败";
    showError(error.message);
  } finally {
    btn.disabled = false;
  }
});
}
requestAnimationFrame(animateMusicNotes);