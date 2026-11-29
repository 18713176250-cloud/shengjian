"use strict";

const projectId = window.location.pathname.split("/").filter(Boolean).pop();
const loading = document.querySelector("#page-loading");
const pageError = document.querySelector("#page-error");
const content = document.querySelector("#project-content");
const projectName = document.querySelector("#project-name");
const projectStatus = document.querySelector("#project-status");
const videoPlayer = document.querySelector("#video-player");
const videoError = document.querySelector("#video-error");
const overlay = document.querySelector("#playback-overlay");
const overlayDialogue = document.querySelector("#playback-dialogue");
const overlaySounds = document.querySelector("#playback-sounds");
const extractButton = document.querySelector("#extract-button");
const taskError = document.querySelector("#task-error");
const taskStatus = document.querySelector("#task-status");
const audioCard = document.querySelector("#audio-card");
const audioPlayer = document.querySelector("#audio-player");
const audioDownload = document.querySelector("#audio-download");
const transcriptHint = document.querySelector("#transcript-hint");
const transcribeButton = document.querySelector("#transcribe-button");
const transcribeError = document.querySelector("#transcribe-error");
const transcribeNote = document.querySelector("#transcribe-note");
const transcribeStatus = document.querySelector("#transcribe-status");
const subtitleList = document.querySelector("#subtitle-list");
const subtitleEmpty = document.querySelector("#subtitle-empty");
const subtitleSave = document.querySelector("#subtitle-save");
const subtitleDownload = document.querySelector("#subtitle-download");
const detectButton = document.querySelector("#detect-button");
const detectError = document.querySelector("#detect-error");
const detectNote = document.querySelector("#detect-note");
const detectStatus = document.querySelector("#detect-status");
const soundList = document.querySelector("#sound-list");
const soundEmpty = document.querySelector("#sound-empty");
const soundSave = document.querySelector("#sound-save");
const soundDownload = document.querySelector("#sound-download");
const mergedDownload = document.querySelector("#merged-download");

const projectStatusLabels = {
  ready: "待提取音频",
  extracting: "正在提取音频",
  audio_ready: "音频已就绪",
  failed: "处理失败"
};
const taskStatusLabels = {
  queued: "已排队，等待执行",
  running: "正在后台提取",
  succeeded: "提取完成",
  failed: "提取失败，可重试"
};
const transcribeStatusLabels = {
  queued: "已排队，准备上传音频",
  running: "正在识别语音",
  succeeded: "识别完成",
  failed: "识别失败，可重试"
};
const soundStatusLabels = {
  queued: "已排队，等待检测",
  running: "正在检测声音",
  succeeded: "检测完成",
  failed: "检测失败，可重试"
};

let pollTimer = null;
let requestInProgress = false;
let currentProject = null;
let subtitles = [];
let soundEvents = [];
let subtitlesDirty = false;
let soundsDirty = false;

function formatBytes(bytes) {
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}

function formatDuration(seconds) {
  const total = Math.round(seconds);
  return `${Math.floor(total / 60)} 分 ${String(total % 60).padStart(2, "0")} 秒`;
}

function formatDate(value) {
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? "时间未知" : new Intl.DateTimeFormat("zh-CN", {
    year: "numeric", month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit"
  }).format(date);
}

function formatSrtTime(milliseconds) {
  const total = Math.max(0, Math.round(Number(milliseconds) || 0));
  const millis = total % 1000;
  const seconds = Math.floor(total / 1000) % 60;
  const minutes = Math.floor(total / 60000) % 60;
  const hours = Math.floor(total / 3600000);
  return `${String(hours).padStart(2, "0")}:${String(minutes).padStart(2, "0")}:${String(seconds).padStart(2, "0")},${String(millis).padStart(3, "0")}`;
}

function parseCueTime(value) {
  const text = String(value || "").trim().replace("，", ",");
  if (!text) throw new Error("时间不能为空。");
  if (/^\d+$/.test(text)) return Number(text);
  const match = text.match(/^(?:(\d+):)?(\d{1,2}):(\d{1,2})(?:[,.](\d{1,3}))?$/);
  if (!match) throw new Error("时间格式应为 00:00:01,200。");
  const hours = Number(match[1] || 0);
  const minutes = Number(match[2]);
  const seconds = Number(match[3]);
  if (minutes > 59 || seconds > 59) throw new Error("时间的分钟或秒超出范围。");
  return ((hours * 60 + minutes) * 60 + seconds) * 1000 + Number((match[4] || "0").padEnd(3, "0"));
}

function setText(selector, value) {
  document.querySelector(selector).textContent = value;
}

function showError(element, message) {
  element.textContent = message;
  element.classList.remove("hidden");
}

function clearError(element) {
  element.textContent = "";
  element.classList.add("hidden");
}

function showNote(element, message) {
  element.textContent = message;
  element.classList.toggle("hidden", !message);
}

function isActive(task) {
  return Boolean(task && ["queued", "running"].includes(task.status));
}

function setDownload(link, path, enabled) {
  link.classList.toggle("is-disabled", !enabled);
  link.setAttribute("aria-disabled", String(!enabled));
  if (enabled) link.href = path;
  else link.removeAttribute("href");
}

function schedulePoll(project) {
  if (pollTimer) window.clearTimeout(pollTimer);
  if (
    project.status === "extracting" ||
    isActive(project.latest_audio_task) ||
    isActive(project.latest_transcribe_task) ||
    isActive(project.latest_sound_task)
  ) {
    pollTimer = window.setTimeout(loadProject, 1500);
  }
}

function renderProject(project) {
  document.title = `${project.original_filename} · 声见`;
  currentProject = project;
  projectName.textContent = project.original_filename;
  projectStatus.className = `status-badge status-${project.status}`;
  projectStatus.textContent = projectStatusLabels[project.status] || project.status;
  setText("#video-duration", formatDuration(project.duration_seconds));
  setText("#video-resolution", `${project.width} × ${project.height}`);
  setText("#video-size", formatBytes(project.file_size));
  setText("#video-created", formatDate(project.created_at));

  if (!videoPlayer.getAttribute("src")) videoPlayer.src = project.video_url;

  const audioTask = project.latest_audio_task;
  taskStatus.textContent = audioTask ? taskStatusLabels[audioTask.status] || audioTask.status : "尚未创建任务";
  taskStatus.title = audioTask ? `任务编号：${audioTask.id}` : "";
  clearError(taskError);
  if (project.error_message) showError(taskError, project.error_message);
  const isProcessing = project.status === "extracting" || isActive(audioTask);
  extractButton.disabled = Boolean(isProcessing);
  extractButton.classList.toggle("hidden", project.has_audio);
  extractButton.firstChild.textContent = project.status === "failed" ? "重新提取音频 " : isProcessing ? "正在提取… " : "提取音频 ";

  audioCard.classList.toggle("hidden", !project.has_audio);
  if (project.has_audio) {
    if (audioPlayer.getAttribute("src") !== project.audio_url) audioPlayer.src = project.audio_url;
    audioDownload.href = project.audio_download_url;
  } else {
    audioPlayer.removeAttribute("src");
    audioPlayer.load();
  }

  renderTranscriptionState(project);
  renderSoundState(project);
  schedulePoll(project);
}

function renderTranscriptionState(project) {
  const task = project.latest_transcribe_task;
  const active = isActive(task);
  transcribeStatus.textContent = task ? transcribeStatusLabels[task.status] || task.status : "尚未生成";
  transcribeStatus.title = task ? `任务编号：${task.id}` : "";
  clearError(transcribeError);
  if (task && task.status === "failed" && task.error_message) showError(transcribeError, task.error_message);

  let note = "";
  if (!project.has_audio) note = "请先提取音频，再生成字幕。";
  else if (!project.transcription_configured) {
    note = "未配置华为云 OBS / SIS，无法生成真实字幕。请在 .env 中填写凭据并重启服务。";
  }
  showNote(transcribeNote, note);

  const canRun = project.has_audio && project.transcription_configured && !active;
  transcribeButton.disabled = !canRun;
  transcribeButton.textContent = active
    ? (task && task.status === "queued" ? "已排队…" : "识别中…")
    : (task && task.status === "failed" ? "重新生成字幕" : "生成字幕");

  transcriptHint.textContent = project.has_audio
    ? "字幕与声效可同时显示"
    : "音频就绪后可生成";
  setDownload(subtitleDownload, `/api/projects/${project.id}/subtitles.srt`, project.has_subtitles);
}

function renderSoundState(project) {
  const task = project.latest_sound_task;
  const active = isActive(task);
  detectStatus.textContent = task ? soundStatusLabels[task.status] || task.status : "尚未检测";
  detectStatus.title = task ? `任务编号：${task.id}` : "";
  clearError(detectError);
  if (task && task.status === "failed" && task.error_message) showError(detectError, task.error_message);

  let note = "";
  if (!project.has_audio) note = "请先提取音频，再检测声音事件。";
  else if (!project.sound_detection_available) {
    note = `声音检测模型不可用：${project.sound_detection_reason || "运行环境缺少 TensorFlow。"}`;
  }
  showNote(detectNote, note);

  const canRun = project.has_audio && project.sound_detection_available && !active;
  detectButton.disabled = !canRun;
  detectButton.textContent = active
    ? (task && task.status === "queued" ? "已排队…" : "检测中…")
    : (task && task.status === "failed" ? "重新检测" : "检测声音");

  setDownload(soundDownload, `/api/projects/${project.id}/sound-events.srt`, project.has_sound_events);
  setDownload(mergedDownload, `/api/projects/${project.id}/merged.srt`, project.has_subtitles || project.has_sound_events);
}

function buildCueRow(item, index, kind) {
  const row = document.createElement("div");
  row.className = "cue-row";
  row.dataset.id = item.id || "";
  row.dataset.index = String(index);
  row.innerHTML = `
    <div class="cue-line">
      <span class="cue-index">${String(index + 1).padStart(2, "0")}</span>
      <input class="cue-input cue-start" aria-label="第 ${index + 1} 条开始时间">
      <span class="cue-arrow" aria-hidden="true">→</span>
      <input class="cue-input cue-end" aria-label="第 ${index + 1} 条结束时间">
      ${kind === "sound" ? '<span class="cue-score"></span>' : ""}
      <button class="cue-remove" type="button" aria-label="删除第 ${index + 1} 条">删除</button>
    </div>
    ${kind === "subtitle"
      ? '<textarea class="cue-text" rows="2" aria-label="第 ' + (index + 1) + ' 条字幕文字"></textarea>'
      : '<input class="cue-input cue-label" aria-label="第 ' + (index + 1) + ' 条声效标签">'}
  `;
  row.querySelector(".cue-start").value = formatSrtTime(item.start_ms);
  row.querySelector(".cue-end").value = formatSrtTime(item.end_ms);
  if (kind === "subtitle") row.querySelector(".cue-text").value = item.text || "";
  else {
    row.querySelector(".cue-label").value = item.label || "";
    const score = row.querySelector(".cue-score");
    score.textContent = item.score === null || item.score === undefined ? "" : `分数 ${Number(item.score).toFixed(2)}`;
  }
  return row;
}

function renderSubtitles(force) {
  if (!force && subtitlesDirty) return;
  subtitlesDirty = false;
  subtitleList.replaceChildren();
  subtitles.forEach((item, index) => subtitleList.append(buildCueRow(item, index, "subtitle")));
  subtitleList.classList.toggle("hidden", subtitles.length === 0);
  subtitleEmpty.classList.toggle("hidden", subtitles.length > 0);
  subtitleSave.disabled = subtitles.length === 0;
  markDirty(subtitleSave, false);
}

function renderSounds(force) {
  if (!force && soundsDirty) return;
  soundsDirty = false;
  soundList.replaceChildren();
  soundEvents.forEach((item, index) => soundList.append(buildCueRow(item, index, "sound")));
  soundList.classList.toggle("hidden", soundEvents.length === 0);
  soundEmpty.classList.toggle("hidden", soundEvents.length > 0);
  soundSave.disabled = soundEvents.length === 0;
  markDirty(soundSave, false);
}

function markDirty(button, dirty) {
  button.disabled = subtitles.length === 0 || (button === soundSave && soundEvents.length === 0) || !dirty;
}

async function loadSubtitles() {
  const response = await fetch(`/api/projects/${projectId}/subtitles`, { cache: "no-store" });
  if (!response.ok) return;
  const data = await response.json();
  subtitles = data.items || [];
  renderSubtitles(subtitlesDirty);
}

async function loadSoundEvents() {
  const response = await fetch(`/api/projects/${projectId}/sound-events`, { cache: "no-store" });
  if (!response.ok) return;
  const data = await response.json();
  soundEvents = data.items || [];
  renderSounds(soundsDirty);
}

function readSubtitleRows() {
  return [...subtitleList.querySelectorAll(".cue-row")].map((row) => ({
    id: row.dataset.id || null,
    start_ms: parseCueTime(row.querySelector(".cue-start").value),
    end_ms: parseCueTime(row.querySelector(".cue-end").value),
    text: row.querySelector(".cue-text").value
  }));
}

function readSoundRows() {
  return [...soundList.querySelectorAll(".cue-row")].map((row) => ({
    start_ms: parseCueTime(row.querySelector(".cue-start").value),
    end_ms: parseCueTime(row.querySelector(".cue-end").value),
    label: row.querySelector(".cue-label").value
  }));
}

async function saveSubtitles() {
  clearError(transcribeError);
  let items;
  try {
    items = readSubtitleRows();
  } catch (error) {
    showError(transcribeError, error.message);
    return;
  }
  subtitleSave.disabled = true;
  try {
    const response = await fetch(`/api/projects/${projectId}/subtitles`, {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ items })
    });
    const data = await response.json();
    if (!response.ok) throw new Error(data.detail || "字幕保存失败。");
    subtitles = data.items || [];
    renderSubtitles(true);
    showNote(transcribeNote, "字幕修改已保存。");
    window.setTimeout(() => renderTranscriptionState(currentProject), 2500);
    await loadProject();
  } catch (error) {
    showError(transcribeError, error.message);
    markDirty(subtitleSave, true);
  }
}

async function saveSounds() {
  clearError(detectError);
  let items;
  try {
    items = readSoundRows();
  } catch (error) {
    showError(detectError, error.message);
    return;
  }
  soundSave.disabled = true;
  try {
    const response = await fetch(`/api/projects/${projectId}/sound-events`, {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ items })
    });
    const data = await response.json();
    if (!response.ok) throw new Error(data.detail || "声音事件保存失败。");
    soundEvents = data.items || [];
    renderSounds(true);
    showNote(detectNote, "声音事件修改已保存。");
    window.setTimeout(() => renderSoundState(currentProject), 2500);
    await loadProject();
  } catch (error) {
    showError(detectError, error.message);
    markDirty(soundSave, true);
  }
}

function syncPlayback() {
  const milliseconds = Math.round(videoPlayer.currentTime * 1000);
  const activeSubtitles = subtitles.filter((item) => item.start_ms <= milliseconds && milliseconds < item.end_ms);
  const activeSounds = soundEvents.filter((item) => item.start_ms <= milliseconds && milliseconds < item.end_ms);
  const dialogue = activeSubtitles.map((item) => item.text).join(" ");
  overlayDialogue.textContent = dialogue;
  overlayDialogue.classList.toggle("hidden", !dialogue);
  overlaySounds.replaceChildren();
  activeSounds.forEach((item) => {
    const chip = document.createElement("span");
    chip.textContent = `［${item.label}］`;
    overlaySounds.append(chip);
  });
  overlay.classList.toggle("hidden", !dialogue && activeSounds.length === 0);

  const subtitleRows = [...subtitleList.querySelectorAll(".cue-row")];
  const soundRows = [...soundList.querySelectorAll(".cue-row")];
  const mark = (rows, items) => rows.forEach((row, index) => {
    const item = items[index];
    row.classList.toggle("active", Boolean(item && item.start_ms <= milliseconds && milliseconds < item.end_ms));
  });
  mark(subtitleRows, subtitles);
  mark(soundRows, soundEvents);
}

async function loadProject() {
  if (requestInProgress) return;
  requestInProgress = true;
  try {
    const response = await fetch(`/api/projects/${projectId}`, { cache: "no-store" });
    const project = await response.json();
    if (!response.ok) throw new Error(project.detail || "项目读取失败。");
    clearError(pageError);
    loading.classList.add("hidden");
    content.classList.remove("hidden");
    const previousSubtitleCount = subtitles.length;
    const previousSoundCount = soundEvents.length;
    renderProject(project);
    if (project.has_subtitles !== (previousSubtitleCount > 0) || !subtitles.length) await loadSubtitles();
    if (project.has_sound_events !== (previousSoundCount > 0) || !soundEvents.length) await loadSoundEvents();
    syncPlayback();
  } catch (error) {
    loading.classList.add("hidden");
    showError(pageError, `无法读取项目：${error.message}。请检查本地服务后刷新页面。`);
  } finally {
    requestInProgress = false;
  }
}

extractButton.addEventListener("click", async () => {
  clearError(taskError);
  extractButton.disabled = true;
  extractButton.firstChild.textContent = "正在提交任务… ";
  try {
    const response = await fetch(`/api/projects/${projectId}/extract-audio`, { method: "POST" });
    const project = await response.json();
    if (!response.ok) throw new Error(project.detail || "任务提交失败。");
    renderProject(project);
  } catch (error) {
    showError(taskError, error.message);
    extractButton.disabled = false;
    extractButton.firstChild.textContent = "重新提取音频 ";
  }
});

transcribeButton.addEventListener("click", async () => {
  clearError(transcribeError);
  transcribeButton.disabled = true;
  try {
    const response = await fetch(`/api/projects/${projectId}/transcribe`, { method: "POST" });
    const project = await response.json();
    if (!response.ok) throw new Error(project.detail || "语音识别任务提交失败。");
    renderProject(project);
  } catch (error) {
    showError(transcribeError, error.message);
    transcribeButton.disabled = false;
  }
});

detectButton.addEventListener("click", async () => {
  clearError(detectError);
  detectButton.disabled = true;
  try {
    const response = await fetch(`/api/projects/${projectId}/detect-sound-events`, { method: "POST" });
    const project = await response.json();
    if (!response.ok) throw new Error(project.detail || "声音检测任务提交失败。");
    renderProject(project);
  } catch (error) {
    showError(detectError, error.message);
    detectButton.disabled = false;
  }
});

subtitleSave.addEventListener("click", saveSubtitles);
soundSave.addEventListener("click", saveSounds);

subtitleList.addEventListener("input", () => {
  subtitlesDirty = true;
  subtitleSave.disabled = false;
});
subtitleList.addEventListener("click", (event) => {
  const button = event.target.closest(".cue-remove");
  if (!button) return;
  try {
    const items = readSubtitleRows();
    const index = Number(button.closest(".cue-row").dataset.index);
    items.splice(index, 1);
    subtitles = items;
    subtitlesDirty = true;
    renderSubtitles(true);
    subtitleSave.disabled = subtitles.length === 0;
    subtitlesDirty = true;
  } catch (error) {
    showError(transcribeError, error.message);
  }
});

soundList.addEventListener("input", () => {
  soundsDirty = true;
  soundSave.disabled = false;
});
soundList.addEventListener("click", (event) => {
  const button = event.target.closest(".cue-remove");
  if (!button) return;
  try {
    const items = readSoundRows();
    const index = Number(button.closest(".cue-row").dataset.index);
    items.splice(index, 1);
    soundEvents = items;
    soundsDirty = true;
    renderSounds(true);
    soundSave.disabled = soundEvents.length === 0;
    soundsDirty = true;
  } catch (error) {
    showError(detectError, error.message);
  }
});

videoPlayer.addEventListener("timeupdate", syncPlayback);
videoPlayer.addEventListener("seeked", syncPlayback);
videoPlayer.addEventListener("error", () => {
  showError(videoError, "视频无法播放，文件可能不存在或浏览器不支持其编码。请重新上传有效的 MP4 视频。");
});
videoPlayer.addEventListener("loadedmetadata", () => {
  clearError(videoError);
  syncPlayback();
});

loadProject();