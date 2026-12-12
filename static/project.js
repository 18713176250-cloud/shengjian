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
const startButton = document.querySelector("#start-button");
const pipelineStatus = document.querySelector("#pipeline-status");
const pipelineError = document.querySelector("#pipeline-error");
const pipelineSteps = document.querySelector("#pipeline-steps");

const projectStatusLabels = {
  ready: "待开始",
  extracting: "正在提取音频",
  audio_ready: "音频已就绪",
  transcribing: "正在转写",
  transcribed: "字幕已生成",
  failed: "处理失败"
};

let pollTimer = null;
let requestInProgress = false;
let redirected = false;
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

function taskActive(task) {
  return Boolean(task && ["queued", "running"].includes(task.status));
}

function renderStep(step, state) {
  const item = pipelineSteps.querySelector(`[data-step="${step}"]`);
  if (!item) return;
  item.classList.toggle("done", state === "done");
  item.classList.toggle("active", state === "active");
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
  const transcribeTask = project.latest_transcription_task;
  const extracting = project.status === "extracting" || taskActive(audioTask);
  const transcribing = project.status === "transcribing" || taskActive(transcribeTask);
  const failed = project.status === "failed"
    || (audioTask && audioTask.status === "failed")
    || (transcribeTask && transcribeTask.status === "failed");
  const finished = project.status === "transcribed" || project.has_segments;

  clearError(pageError);
  clearError(pipelineError);
  if (project.error_message) showError(pipelineError, project.error_message);
  if (transcribeTask && transcribeTask.status === "failed" && transcribeTask.error_message) {
    showError(pipelineError, transcribeTask.error_message);
  }

  startButton.disabled = Boolean(extracting || transcribing);
  if (extracting) {
    startButton.firstChild.textContent = "正在提取音频… ";
    pipelineStatus.textContent = "正在提取音频，随后会自动开始识别与转写。";
  } else if (transcribing) {
    startButton.firstChild.textContent = "正在转写… ";
    pipelineStatus.textContent = "正在识别声音与语音，请保持页面打开。";
  } else if (failed) {
    startButton.firstChild.textContent = "重新开始 ";
    pipelineStatus.textContent = "上次处理未完成，可点击按钮重试。";
  } else if (finished) {
    startButton.firstChild.textContent = "进入字幕编辑器 ";
    pipelineStatus.textContent = "字幕已生成。";
  } else {
    startButton.firstChild.textContent = "开始转写 ";
    pipelineStatus.textContent = "准备就绪，点击一次即可完成全部处理。";
  }

  renderStep("audio", project.has_audio ? "done" : extracting ? "active" : "pending");
  renderStep("events", project.has_events ? "done" : transcribing ? "active" : "pending");
  renderStep("transcribe", finished ? "done" : transcribing ? "active" : "pending");

  if (finished && project.editor_url && !redirected) {
    redirected = true;
    pipelineStatus.textContent = "字幕已生成，正在进入字幕编辑器…";
    window.setTimeout(() => window.location.replace(project.editor_url), 450);
    return;
  }

  schedulePoll(project);
}

function schedulePoll(project) {
  if (pollTimer) window.clearTimeout(pollTimer);
  const audioActive = taskActive(project.latest_audio_task);
  const transcribeActive = taskActive(project.latest_transcription_task);
  if (
    project.status === "extracting"
    || project.status === "transcribing"
    || audioActive
    || transcribeActive
  ) {
    pollTimer = window.setTimeout(loadProject, 1500);
  }
}

async function loadProject() {
  if (requestInProgress) return;
  requestInProgress = true;
  try {
    const response = await fetch(`/api/projects/${projectId}`, { cache: "no-store" });
    const project = await response.json();
    if (!response.ok) throw new Error(project.detail || "项目读取失败。");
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

async function loadSubtitleItems() {
  try {
    const response = await fetch(`/api/projects/${projectId}/subtitle-items`, { cache: "no-store" });
    if (!response.ok) return;
    const result = await response.json();
    subtitleItems = result.items || [];
  } catch (error) {
    subtitleItems = [];
  }
}

function updateLiveCaption() {
  if (!subtitleItems.length) return;
  const timeMs = videoPlayer.currentTime * 1000;
  const active = subtitleItems.filter((item) => {
    if (item.type === "event") {
      return timeMs >= item.start_ms && timeMs <= Math.min(item.end_ms, item.start_ms + 4000);
    }
    return timeMs >= item.start_ms && timeMs <= item.end_ms;
  });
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

startButton.addEventListener("click", async () => {
  clearError(pipelineError);
  if (startButton.textContent.includes("进入字幕编辑器")) {
    const response = await fetch(`/api/projects/${projectId}`, { cache: "no-store" });
    if (response.ok) {
      const project = await response.json();
      window.location.assign(project.editor_url);
    }
    return;
  }
  startButton.disabled = true;
  startButton.firstChild.textContent = "正在提交任务… ";
  try {
    const response = await fetch(`/api/projects/${projectId}/start`, { method: "POST" });
    const project = await response.json();
    if (!response.ok) throw new Error(project.detail || "任务提交失败。");
    renderProject(project);
  } catch (error) {
    showError(pipelineError, error.message);
    startButton.disabled = false;
    startButton.firstChild.textContent = "重新开始 ";
  }
});

videoPlayer.addEventListener("error", () => {
  showError(videoError, "视频无法播放，文件可能不存在或浏览器不支持其编码。请重新上传有效的 MP4 视频。");
});
videoPlayer.addEventListener("loadedmetadata", () => clearError(videoError));
videoPlayer.addEventListener("timeupdate", updateLiveCaption);
videoPlayer.addEventListener("seeked", updateLiveCaption);
videoPlayer.addEventListener("play", updateLiveCaption);

loadSubtitleItems();
loadProject();

// 全屏作用于整个视频容器（视频 + 实时字幕），避免原生 video 全屏后字幕消失
(function setupVideoFullscreen() {
  const stage = document.querySelector(".video-stage");
  const btn = document.querySelector("#video-fullscreen");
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
    const active = document.fullscreenElement === stage;
    btn.textContent = active ? "✕" : "⛶";
    btn.title = active ? "退出全屏" : "全屏";
    updateLiveCaption();
  });
})();