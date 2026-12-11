"use strict";

const projectId = window.location.pathname.split("/").filter(Boolean).pop();
const loading = document.querySelector("#page-loading");
const pageError = document.querySelector("#page-error");
const content = document.querySelector("#project-content");
const projectName = document.querySelector("#project-name");
const projectStatus = document.querySelector("#project-status");
const videoPlayer = document.querySelector("#video-player");
const videoError = document.querySelector("#video-error");
const extractButton = document.querySelector("#extract-button");
const taskError = document.querySelector("#task-error");
const taskStatus = document.querySelector("#task-status");
const audioCard = document.querySelector("#audio-card");
const audioPlayer = document.querySelector("#audio-player");
const audioDownload = document.querySelector("#audio-download");
const transcribeButton = document.querySelector("#transcribe-button");
const transcribeError = document.querySelector("#transcribe-error");
const transcribeStatus = document.querySelector("#transcribe-status");
const subtitleCard = document.querySelector("#subtitle-card");
const subtitleError = document.querySelector("#subtitle-error");
const segmentList = document.querySelector("#segment-list");
const srtDownload = document.querySelector("#srt-download");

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

let pollTimer = null;
let requestInProgress = false;
let renderedSegmentCount = -1;
let lastProjectStatus = "";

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
  if (project.status === "extracting" || project.status === "transcribing" || audioActive || transcribeActive) {
    pollTimer = window.setTimeout(loadProject, 4000);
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

  subtitleCard.classList.toggle("hidden", !project.has_segments);
  srtDownload.href = project.subtitles_url;
  const justFinishedTranscribing = project.status === "transcribed" && lastProjectStatus === "transcribing";
  if (project.has_segments && (project.segment_count !== renderedSegmentCount || justFinishedTranscribing)) {
    renderedSegmentCount = project.segment_count;
    loadSegments();
  }
  lastProjectStatus = project.status;
  schedulePoll(project);
}

function renderSegments(segments) {
  segmentList.replaceChildren();
  segments.forEach((segment, index) => {
    const row = document.createElement("div");
    row.className = "segment-row";
    const time = document.createElement("span");
    time.className = "segment-time";
    time.textContent = `${formatTimecode(segment.start_ms)} → ${formatTimecode(segment.end_ms)}`;
    const input = document.createElement("textarea");
    input.className = "segment-text";
    input.value = segment.text;
    input.rows = 1;
    input.setAttribute("aria-label", `第 ${index + 1} 段字幕`);
    const saveButton = document.createElement("button");
    saveButton.type = "button";
    saveButton.className = "secondary-button segment-save";
    saveButton.textContent = "保存";
    saveButton.addEventListener("click", () => saveSegment(segment.id, input, saveButton));
    row.append(time, input, saveButton);
    segmentList.append(row);
  });
}

async function loadSegments() {
  clearError(subtitleError);
  try {
    const response = await fetch(`/api/projects/${projectId}/segments`, { cache: "no-store" });
    const result = await response.json();
    if (!response.ok) throw new Error(result.detail || "字幕读取失败。");
    renderSegments(result.items);
  } catch (error) {
    showError(subtitleError, `字幕读取失败：${error.message}`);
  }
}

async function saveSegment(segmentId, input, button) {
  const text = input.value.trim();
  clearError(subtitleError);
  if (!text) {
    showError(subtitleError, "字幕文本不能为空。");
    return;
  }
  button.disabled = true;
  button.textContent = "保存中…";
  try {
    const response = await fetch(`/api/projects/${projectId}/segments/${segmentId}`, {
      method: "PATCH",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ text })
    });
    const result = await response.json();
    if (!response.ok) throw new Error(result.detail || "保存失败。");
    input.value = result.text;
    button.textContent = "已保存";
    window.setTimeout(() => {
      button.textContent = "保存";
      button.disabled = false;
    }, 1500);
  } catch (error) {
    showError(subtitleError, `保存失败：${error.message}`);
    button.textContent = "保存";
    button.disabled = false;
  }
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
  if (!subtitleCard.classList.contains("hidden") && !window.confirm("重新转写会覆盖当前字幕，确定继续吗？")) {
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

videoPlayer.addEventListener("error", () => {
  showError(videoError, "视频无法播放，文件可能不存在或浏览器不支持其编码。请重新上传有效的 MP4 视频。");
});
videoPlayer.addEventListener("loadedmetadata", () => clearError(videoError));

loadProject();