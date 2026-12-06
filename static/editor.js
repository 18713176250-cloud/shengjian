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
const zoomInput = document.querySelector("#zoom");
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
let activeKind = "all";
let pxPerSecond = 90;
let saveTimer = null;
let dragState = null;

const kindLabels = { speech: "对白", sound: "音效", music: "音乐", singing: "唱歌" };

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
function hexToRgba(hex, opacity) {
  const text = (hex || "#000000").replace("#", "");
  const full = text.length === 3 ? text.split("").map(char => char + char).join("") : text;
  const red = parseInt(full.slice(0, 2), 16);
  const green = parseInt(full.slice(2, 4), 16);
  const blue = parseInt(full.slice(4, 6), 16);
  return `rgba(${red},${green},${blue},${opacity})`;
}
function markDirty() {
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
    item.innerHTML = `<span class="badge ${cue.kind}">${kindLabels[cue.kind] || cue.kind}</span><span class="time">${formatTime(cue.start_ms)}</span>${cue.text}`;
    item.addEventListener("click", () => selectCue(cue.id));
    cueList.appendChild(item);
  }
}
function selectCue(cueId) {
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
  document.querySelector("#font-size").value = Math.round(Number(style.font_size || 44));
  document.querySelector("#text-color").value = style.color || "#FFFFFF";
  document.querySelector("#outline-color").value = style.outline_color || "#000000";
  document.querySelector("#outline-width").value = Number(style.outline_width || 0);
  document.querySelector("#bg-color").value = style.background_color || "#000000";
  document.querySelector("#bg-opacity").value = Number(style.background_opacity || 0);
  document.querySelector("#align").value = style.align || "center";
  document.querySelector("#pos-x").value = Number(style.x || 0.5);
  document.querySelector("#pos-y").value = Number(style.y || 0.87);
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
}
function styleValue(key, value) {
  const cue = selectedCue();
  if (cue) {
    cue.style = Object.assign({}, cue.style || {}, { [key]: value });
  } else {
    data.default_style[key] = value;
  }
  markDirty();
  renderPreview();
  renderTimeline();
}

function createSubtitleBox(cue, selected) {
  const style = effectiveStyle(cue);
  const box = document.createElement("div");
  box.className = "subtitle-box" + (selected ? " selected" : "");
  box.textContent = cue.text;
  box.style.left = `${Number(style.x || 0.5) * 100}%`;
  box.style.top = `${Number(style.y || 0.87) * 100}%`;
  box.style.maxWidth = `${Number(style.max_width || 0.9) * 100}%`;
  const scale = (video.clientWidth || 1) / (data.canvas?.width || 1920);
  box.style.fontSize = `${Math.max(12, Number(style.font_size || 44) * scale)}px`;
  box.style.fontFamily = style.font_family || "Microsoft YaHei";
  box.style.color = style.color || "#fff";
  box.style.background = Number(style.background_opacity || 0) > 0
    ? hexToRgba(style.background_color || "#000", Number(style.background_opacity)) : "transparent";
  const outline = Number(style.outline_width || 0);
  box.style.textShadow = outline > 0
    ? `0 0 ${outline * 2}px ${style.outline_color || "#000"}, 1px 1px 2px ${style.outline_color || "#000"}` : "none";
  if (selected) {
    const handle = document.createElement("span");
    handle.className = "resize-handle";
    handle.addEventListener("pointerdown", event => startResize(event, cue));
    box.appendChild(handle);
    box.addEventListener("pointerdown", event => startMove(event, cue, box));
  } else {
    box.addEventListener("click", () => selectCue(cue.id));
  }
  return box;
}
function renderPreview() {
  subtitleLayer.replaceChildren();
  const timeMs = video.currentTime * 1000;
  const cue = selectedCue();
  if (cue) {
    subtitleLayer.appendChild(createSubtitleBox(cue, true));
    return;
  }
  const active = (data.cues || []).filter(item => item.visible !== false && timeMs >= item.start_ms && timeMs <= item.end_ms);
  const unique = new Map();
  for (const item of active) {
    if (!unique.has(item.text)) unique.set(item.text, item);
  }
  for (const item of unique.values()) subtitleLayer.appendChild(createSubtitleBox(item, false));
}
function startMove(event, cue, box) {
  event.preventDefault();
  event.stopPropagation();
  const stage = document.querySelector(".preview-stage").getBoundingClientRect();
  const startX = event.clientX;
  const startY = event.clientY;
  const style = effectiveStyle(cue);
  const originX = Number(style.x || 0.5);
  const originY = Number(style.y || 0.87);
  dragState = { type: "move", cue, originX, originY };
  const move = moveEvent => {
    const x = Math.max(0.02, Math.min(0.98, originX + (moveEvent.clientX - startX) / stage.width));
    const y = Math.max(0.02, Math.min(0.98, originY + (moveEvent.clientY - startY) / stage.height));
    cue.style = Object.assign({}, cue.style || {}, { x: Number(x.toFixed(3)), y: Number(y.toFixed(3)) });
    box.style.left = `${x * 100}%`;
    box.style.top = `${y * 100}%`;
    document.querySelector("#pos-x").value = x.toFixed(3);
    document.querySelector("#pos-y").value = y.toFixed(3);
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
  const origin = Number(style.font_size || 44);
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

function renderTimeline() {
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
    track.style.top = `${index * 42}px`;
    timelineTracks.appendChild(track);
  }
  for (const cue of data.cues || []) {
    if (activeKind !== "all" && cue.kind !== activeKind) continue;
    const block = document.createElement("div");
    block.className = `block ${cue.kind}` + (cue.id === selectedId ? " active" : "");
    block.style.left = `${cue.start_ms * pxPerMs}px`;
    block.style.width = `${Math.max(8, (cue.end_ms - cue.start_ms) * pxPerMs)}px`;
    block.style.top = `${(rows[cue.kind] ?? 0) * 42 + 6}px`;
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
  renderPreview();
}
function renderEmotion() {
  const config = data.emotion || {};
  const visible = config.visible !== false && emotionPoints.length > 0;
  emotionWrap.classList.toggle("visible", visible);
  emotionWrap.classList.toggle("top", config.position === "top");
  emotionWrap.style.setProperty("--emotion-height", `${config.height || 60}px`);
  if (!visible) { emotionSvg.innerHTML = ""; return; }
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
    document.querySelector("#back-link").href = `/projects/${projectId}`;

    const [projectResponse, themeResponse] = await Promise.all([
      fetch(`/api/projects/${projectId}/subtitle-project`, { cache: "no-store" }),
      fetch("/api/themes", { cache: "no-store" })
    ]);
    const projectPayload = await projectResponse.json();
    const themePayload = await themeResponse.json();
    if (!projectResponse.ok) throw new Error(projectPayload.detail || "字幕工程读取失败");
    data = projectPayload.data;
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
    document.querySelector("#emotion-visible").checked = emotionConfig.visible !== false;
    document.querySelector("#emotion-color").value = emotionConfig.color || "#2F80ED";
    document.querySelector("#emotion-height").value = emotionConfig.height || 60;
    document.querySelector("#emotion-position").value = emotionConfig.position || "bottom";
    renderCueList();
    renderInspector();
    renderEmotion();
    renderTimeline();
    renderPreview();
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
bindStyleInput("#font-size", "font_size", value => Number(value));
bindStyleInput("#text-color", "color");
bindStyleInput("#outline-color", "outline_color");
bindStyleInput("#outline-width", "outline_width", value => Number(value));
bindStyleInput("#bg-color", "background_color");
bindStyleInput("#bg-opacity", "background_opacity", value => Number(value));
bindStyleInput("#align", "align");
bindStyleInput("#pos-x", "x", value => Number(value));
bindStyleInput("#pos-y", "y", value => Number(value));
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
  markDirty();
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
zoomInput.addEventListener("input", event => {
  pxPerSecond = Number(event.target.value);
  renderTimeline();
  renderEmotion();
});
video.addEventListener("timeupdate", updatePlayhead);
video.addEventListener("seeked", updatePlayhead);
video.addEventListener("loadedmetadata", () => { renderPreview(); renderTimeline(); renderEmotion(); });
window.addEventListener("resize", renderPreview);
window.addEventListener("keydown", event => {
  if (["INPUT", "TEXTAREA", "SELECT"].includes(event.target.tagName)) return;
  if (event.code === "Space") { event.preventDefault(); video.paused ? video.play() : video.pause(); }
  if (event.code === "Delete" || event.code === "Backspace") { event.preventDefault(); deleteCue(); }
  if (event.code === "ArrowLeft") { event.preventDefault(); video.currentTime = Math.max(0, video.currentTime - 1 / (data.canvas?.fps || 30)); }
  if (event.code === "ArrowRight") { event.preventDefault(); video.currentTime = Math.min(video.duration || 0, video.currentTime + 1 / (data.canvas?.fps || 30)); }
});
init();