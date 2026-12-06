"use strict";

const projectId = window.location.pathname.split("/").filter(Boolean).pop();
const loading = document.querySelector("#page-loading");
const pageError = document.querySelector("#page-error");
const content = document.querySelector("#project-content");
const projectName = document.querySelector("#project-name");
const projectStatus = document.querySelector("#project-status");
const videoPlayer = document.querySelector("#video-player");
const videoError = document.querySelector("#video-error");
const liveCaption = document.querySelector("#live-caption");
const extractButton = document.querySelector("#extract-button");
const taskError = document.querySelector("#task-error");
const taskStatus = document.querySelector("#task-status");
const audioCard = document.querySelector("#audio-card");
const audioPlayer = document.querySelector("#audio-player");
const audioDownload = document.querySelector("#audio-download");
const eventsCard = document.querySelector("#events-card");
const detectButton = document.querySelector("#detect-button");
const eventsError = document.querySelector("#events-error");
const eventsStatus = document.querySelector("#events-status");
const eventList = document.querySelector("#event-list");
const transcribeButton = document.querySelector("#transcribe-button");
const transcribeError = document.querySelector("#transcribe-error");
const transcribeStatus = document.querySelector("#transcribe-status");
const subtitleCard = document.querySelector("#subtitle-card");
const subtitleError = document.querySelector("#subtitle-error");
const segmentList = document.querySelector("#segment-list");
const srtDownload = document.querySelector("#srt-download");
const editorLink = document.querySelector("#editor-link");
const editorLinkTop = document.querySelector("#editor-link-top");
const renderButton = document.querySelector("#render-button");
const renderError = document.querySelector("#render-error");
const renderStatus = document.querySelector("#render-status");
const renderedDownload = document.querySelector("#rendered-download");

const projectStatusLabels = {
  ready: "待提取音频",
  extracting: "正在提取音频",
  audio_ready: "音频已就绪",
  transcribing: "正在语音转写",
  transcribed: "字幕已生成",
  failed: "处理失败"
};
const audioTaskStatusLabels = {
  queued: "已排队，等待执行",
  running: "正在后台提取",
  succeeded: "提取完成",
  failed: "提取失败，可重试"
};
const transcribeTaskStatusLabels = {
  queued: "已排队，等待识别",
  running: "正在识别语音",
  succeeded: "识别完成",
  failed: "识别失败，可重试"
};
const eventTaskStatusLabels = {
  queued: "已排队，等待识别",
  running: "正在识别声音",
  succeeded: "识别完成",
  failed: "识别失败，可重试"
};
const renderTaskStatusLabels = {
  queued: "已排队，等待导出",
  running: "正在导出字幕视频",
  succeeded: "导出完成",
  failed: "导出失败，可重试"
};

let pollTimer = null;
let requestInProgress = false;
let renderedSegmentCount = -1;
let renderedEventCount = -1;
let renderedSubtitleCount = -1;
let lastProjectStatus = "";
let lastEventTaskStatus = "";
let subtitleItems = [];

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

function formatTimecode(milliseconds) {
  const total = Math.max(0, Math.round(milliseconds));
  const minutes = Math.floor(total / 60000);
  const seconds = Math.floor((total % 60000) / 1000);
  const millis = total % 1000;
  return `${String(minutes).padStart(2, "0")}:${String(seconds).padStart(2, "0")}.${String(millis).padStart(3, "0")}`;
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

function schedulePoll(project) {
  if (pollTimer) window.clearTimeout(pollTimer);
  const audioActive = project.latest_audio_task && ["queued", "running"].includes(project.latest_audio_task.status);
  const transcribeActive = project.latest_transcription_task && ["queued", "running"].includes(project.latest_transcription_task.status);
  const eventActive = project.latest_event_task && ["queued", "running"].includes(project.latest_event_task.status);
  const renderActive = project.latest_render_task && ["queued", "running"].includes(project.latest_render_task.status);
  if (project.status === "extracting" || project.status === "transcribing" || audioActive || transcribeActive || eventActive || renderActive) {
    pollTimer = window.setTimeout(loadProject, 1500);
  }
}

function renderProject(project) {
  document.title = `${project.original_filename} · 声见`;
  projectName.textContent = project.original_filename;
  projectStatus.className = `status-badge status-${project.status}`;
  projectStatus.textContent = projectStatusLabels[project.status] || project.status;
  setText("#video-duration", formatDuration(project.duration_seconds));
  setText("#video-resolution", `${project.width} × ${project.height}`);
  setText("#video-size", formatBytes(project.file_size));
  setText("#video-created", formatDate(project.created_at));

  if (!videoPlayer.getAttribute("src")) videoPlayer.src = project.video_url;
  const audioTask = project.latest_audio_task;
  taskStatus.textContent = audioTask ? audioTaskStatusLabels[audioTask.status] || audioTask.status : "尚未创建任务";
  taskStatus.title = audioTask ? `任务编号：${audioTask.id}` : "";

  clearError(taskError);
  if (project.error_message) showError(taskError, project.error_message);
  const isExtracting = project.status === "extracting" || (audioTask && ["queued", "running"].includes(audioTask.status));
  extractButton.disabled = Boolean(isExtracting);
  extractButton.classList.toggle("hidden", project.has_audio);
  extractButton.firstChild.textContent = project.status === "failed" ? "重新提取音频 " : isExtracting ? "正在提取… " : "提取音频 ";

  audioCard.classList.toggle("hidden", !project.has_audio);
  if (project.has_audio) {
    if (audioPlayer.getAttribute("src") !== project.audio_url) audioPlayer.src = project.audio_url;
    audioDownload.href = project.audio_download_url;
  } else {
    audioPlayer.removeAttribute("src");
    audioPlayer.load();
  }

  const eventTask = project.latest_event_task;
  eventsCard.classList.toggle("hidden", !project.has_audio);
  eventsStatus.textContent = eventTask ? eventTaskStatusLabels[eventTask.status] || eventTask.status : "尚未创建任务";
  eventsStatus.title = eventTask ? `任务编号：${eventTask.id}` : "";
  clearError(eventsError);
  if (eventTask && eventTask.status === "failed" && eventTask.error_message) {
    showError(eventsError, eventTask.error_message);
  }
  const isDetecting = eventTask && ["queued", "running"].includes(eventTask.status);
  detectButton.disabled = !project.has_audio || Boolean(isDetecting);
  detectButton.firstChild.textContent = isDetecting
    ? "正在识别… "
    : project.has_events
      ? "重新识别声音事件 "
      : "识别声音事件 ";
  const eventsJustFinished = eventTask && eventTask.status === "succeeded" && lastEventTaskStatus !== "succeeded";
  if (project.has_audio && (project.event_count !== renderedEventCount || eventsJustFinished)) {
    renderedEventCount = project.event_count;
    loadEvents();
  }
  lastEventTaskStatus = eventTask ? eventTask.status : "";

  const transcribeTask = project.latest_transcription_task;
  transcribeStatus.textContent = transcribeTask ? transcribeTaskStatusLabels[transcribeTask.status] || transcribeTask.status : "尚未创建任务";
  transcribeStatus.title = transcribeTask ? `任务编号：${transcribeTask.id}` : "";
  clearError(transcribeError);
  if (transcribeTask && transcribeTask.status === "failed" && transcribeTask.error_message) {
    showError(transcribeError, transcribeTask.error_message);
  }
  const isTranscribing = project.status === "transcribing" || (transcribeTask && ["queued", "running"].includes(transcribeTask.status));
  const canTranscribe = project.has_audio && project.cloud_configured;
  transcribeButton.disabled = Boolean(isTranscribing) || !canTranscribe;
  transcribeButton.firstChild.textContent = !project.cloud_configured
    ? "华为云未配置 "
    : isTranscribing
      ? "正在转写… "
      : project.has_segments
        ? "重新转写 "
        : "开始转写 ";
  transcribeButton.title = !project.cloud_configured
    ? "请先在 .env 配置华为云 AK/SK、项目 ID 和 OBS 桶"
    : !project.has_audio
      ? "请先提取音频"
      : "";

  const renderTask = project.latest_render_task;
  renderStatus.textContent = renderTask ? renderTaskStatusLabels[renderTask.status] || renderTask.status : "尚未生成";
  renderStatus.title = renderTask ? `任务编号：${renderTask.id}` : "";
  clearError(renderError);
  if (renderTask && renderTask.status === "failed" && renderTask.error_message) {
    showError(renderError, renderTask.error_message);
  }
  const isRendering = renderTask && ["queued", "running"].includes(renderTask.status);
  renderButton.classList.toggle("hidden", !project.has_subtitle_items);
  renderButton.disabled = !project.has_subtitle_items || Boolean(isRendering);
  renderButton.firstChild.textContent = isRendering
    ? "正在导出… "
    : project.render_available
      ? "重新导出字幕视频 "
      : "导出字幕视频 ";
  renderedDownload.classList.toggle("hidden", !project.render_available);
  if (project.rendered_video_url) renderedDownload.href = project.rendered_video_url;
  renderButton.title = !project.has_subtitle_items
    ? "还没有字幕或声音事件，无法导出"
    : project.render_available
      ? "重新导出会覆盖当前字幕视频"
      : "把当前字幕和声音事件烧录为 MP4";

  subtitleCard.classList.toggle("hidden", !project.has_subtitle_items);
  srtDownload.href = project.subtitles_url;
  editorLink.href = project.editor_url;
  editorLinkTop.href = project.editor_url;
  const justFinishedTranscribing = project.status === "transcribed" && lastProjectStatus === "transcribing";
  if (project.has_subtitle_items && (project.subtitle_item_count !== renderedSubtitleCount || justFinishedTranscribing)) {
    renderedSubtitleCount = project.subtitle_item_count;
    loadSubtitleItems();
  }
  if (!project.has_subtitle_items) {
    subtitleItems = [];
    liveCaption.classList.add("hidden");
  }
  lastProjectStatus = project.status;
  schedulePoll(project);
}

function renderSubtitleItems(items) {
  segmentList.replaceChildren();
  if (!items.length) {
    const empty = document.createElement("p");
    empty.className = "event-empty";
    empty.textContent = "还没有字幕或声音事件。";
    segmentList.append(empty);
    return;
  }
  items.forEach((item, index) => {
    const row = document.createElement("div");
    row.className = "segment-row";
    if (item.type === "event") row.classList.add("event-row");
    if (item.type === "speech" && item.text.startsWith("♪")) row.classList.add("singing");
    const time = document.createElement("span");
    time.className = "segment-time";
    time.textContent = `${formatTimecode(item.start_ms)} → ${formatTimecode(item.end_ms)}`;
    const input = document.createElement("textarea");
    input.className = "segment-text";
    input.value = item.text;
    input.rows = 1;
    input.setAttribute("aria-label", `第 ${index + 1} 条${item.type === "event" ? "声音事件" : "字幕"}`);
    const saveButton = document.createElement("button");
    saveButton.type = "button";
    saveButton.className = "secondary-button segment-save";
    saveButton.textContent = "保存";
    saveButton.addEventListener("click", () => saveSubtitleItem(item, input, saveButton));

    if (item.type === "event") {
      const main = document.createElement("div");
      main.className = "segment-main";
      const badge = document.createElement("span");
      badge.className = `event-badge ${item.kind}`;
      const prefix = item.kind === "music" ? "♫ " : "";
      badge.textContent = `${prefix}${item.label}`;
      main.append(badge, input);
      row.append(time, main, saveButton);
    } else {
      row.append(time, input, saveButton);
    }
    segmentList.append(row);
  });
}

async function loadSubtitleItems() {
  clearError(subtitleError);
  try {
    const response = await fetch(`/api/projects/${projectId}/subtitle-items`, { cache: "no-store" });
    const result = await response.json();
    if (!response.ok) throw new Error(result.detail || "字幕读取失败。");
    subtitleItems = result.items;
    renderSubtitleItems(subtitleItems);
    updateLiveCaption();
  } catch (error) {
    showError(subtitleError, `字幕读取失败：${error.message}`);
  }
}

function renderEvents(events) {
  eventList.replaceChildren();
  if (!events.length) {
    const empty = document.createElement("p");
    empty.className = "event-empty";
    empty.textContent = "未检测到明确的声音事件。";
    eventList.append(empty);
    return;
  }
  events.forEach((event) => {
    const row = document.createElement("div");
    row.className = "event-item";
    row.tabIndex = 0;
    row.title = `${formatTimecode(event.start_ms)} → ${formatTimecode(event.end_ms)}，点击跳到对应画面`;
    const time = document.createElement("span");
    time.className = "event-time";
    time.textContent = formatTimecode(event.start_ms);
    const badge = document.createElement("span");
    badge.className = `event-badge ${event.kind}`;
    const prefix = event.kind === "singing" ? "♪ " : event.kind === "music" ? "♫ " : "";
    badge.textContent = `${prefix}${event.label}`;
    const score = document.createElement("span");
    score.className = "event-score";
    score.textContent = `${Math.round(event.score * 100)}%`;
    row.append(time, badge, score);
    const jump = () => {
      videoPlayer.currentTime = event.start_ms / 1000;
      videoPlayer.play().catch(() => {});
    };
    row.addEventListener("click", jump);
    row.addEventListener("keydown", (keyEvent) => {
      if (keyEvent.key === "Enter" || keyEvent.key === " ") {
        keyEvent.preventDefault();
        jump();
      }
    });
    eventList.append(row);
  });
}

async function loadEvents() {
  clearError(eventsError);
  try {
    const response = await fetch(`/api/projects/${projectId}/events`, { cache: "no-store" });
    const result = await response.json();
    if (!response.ok) throw new Error(result.detail || "声音事件读取失败。");
    renderEvents(result.items);
  } catch (error) {
    showError(eventsError, `声音事件读取失败：${error.message}`);
  }
}

async function saveSubtitleItem(item, input, button) {
  const text = input.value.trim();
  clearError(subtitleError);
  if (!text) {
    showError(subtitleError, "字幕文本不能为空。");
    return;
  }
  button.disabled = true;
  button.textContent = "保存中…";
  const endpoint = item.type === "event"
    ? `/api/projects/${projectId}/events/${item.id}`
    : `/api/projects/${projectId}/segments/${item.id}`;
  try {
    const response = await fetch(endpoint, {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ text })
    });
    const result = await response.json();
    if (!response.ok) throw new Error(result.detail || "保存失败。");
    input.value = result.text;
    item.text = result.text;
    input.closest(".segment-row").classList.toggle("singing", item.type === "speech" && result.text.startsWith("♪"));
    button.textContent = "已保存";
    window.setTimeout(() => {
      button.textContent = "保存";
      button.disabled = false;
    }, 1500);
async function checkBackendFeatures() {
  try {
    const response = await fetch("/api/health", { cache: "no-store" });
    const health = await response.json();
    if (!health.render_video_available) {
      renderButton.disabled = true;
      showError(renderError, "当前运行的服务版本过旧，缺少字幕视频导出接口。请停止服务并重新运行 python -m app.main，然后按 Ctrl+F5 刷新页面。");
    }
  } catch (error) {
    // 连接失败由项目加载流程统一提示
  }
}

checkBackendFeatures();
loadProject();
  } catch (error) {
    showError(subtitleError, `保存失败：${error.message}`);
    button.textContent = "保存";
    button.disabled = false;
  }
}

function updateLiveCaption() {
  if (!subtitleItems.length || videoPlayer.classList.contains("hidden")) {
    liveCaption.classList.add("hidden");
    return;
  }
  const timeMs = videoPlayer.currentTime * 1000;
  const active = subtitleItems.filter((item) => timeMs >= item.start_ms && timeMs <= item.end_ms);
  if (!active.length) {
    liveCaption.textContent = "";
    liveCaption.classList.add("hidden");
    return;
  }
  const parts = active.filter((item) => item.type === "speech").map((item) => item.text);
  for (const item of active.filter((entry) => entry.type === "event")) {
    if (!parts.some((part) => part.includes(item.text))) parts.push(item.text);
  }
  liveCaption.textContent = parts.join(" ");
  liveCaption.classList.toggle("hidden", !parts.length);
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
    renderProject(project);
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
  if (!subtitleCard.classList.contains("hidden") && !window.confirm("重新转写会覆盖当前语音字幕，确定继续吗？")) {
    return;
  }
  transcribeButton.disabled = true;
  transcribeButton.firstChild.textContent = "正在提交任务… ";
  try {
    const response = await fetch(`/api/projects/${projectId}/transcribe`, { method: "POST" });
    const project = await response.json();
    if (!response.ok) throw new Error(project.detail || "转写任务提交失败。");
    renderProject(project);
  } catch (error) {
    showError(transcribeError, error.message);
    transcribeButton.disabled = false;
    transcribeButton.firstChild.textContent = "开始转写 ";
  }
});

detectButton.addEventListener("click", async () => {
  clearError(eventsError);
  detectButton.disabled = true;
  detectButton.firstChild.textContent = "正在提交任务… ";
  try {
    const response = await fetch(`/api/projects/${projectId}/detect-events`, { method: "POST" });
    const project = await response.json();
    if (!response.ok) throw new Error(project.detail || "任务提交失败。");
    renderProject(project);
  } catch (error) {
    showError(eventsError, error.message);
    detectButton.disabled = false;
    detectButton.firstChild.textContent = "识别声音事件 ";
  }
});

renderButton.addEventListener("click", async () => {
  clearError(renderError);
  renderButton.disabled = true;
  renderButton.firstChild.textContent = "正在提交任务… ";
  try {
    const response = await fetch(`/api/projects/${projectId}/render-video`, { method: "POST" });
    const result = await response.json().catch(() => ({}));
    if (!response.ok) {
      if (response.status === 404) {
        throw new Error("当前运行的服务版本过旧，缺少导出接口。请重启服务后按 Ctrl+F5 刷新页面。");
      }
      throw new Error(result.detail || "导出任务提交失败。");
    }
    renderProject(result);
  } catch (error) {
    showError(renderError, error.message);
    renderButton.disabled = false;
    renderButton.firstChild.textContent = "导出字幕视频 ";
  }
});

videoPlayer.addEventListener("error", () => {
  showError(videoError, "视频无法播放，文件可能不存在或浏览器不支持其编码。请重新上传有效的 MP4 视频。");
});
videoPlayer.addEventListener("loadedmetadata", () => clearError(videoError));
videoPlayer.addEventListener("timeupdate", updateLiveCaption);
videoPlayer.addEventListener("seeked", updateLiveCaption);
videoPlayer.addEventListener("play", updateLiveCaption);

loadProject();