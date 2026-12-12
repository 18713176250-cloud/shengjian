import argparse
import time
from pathlib import Path

import httpx


def get_json(response: httpx.Response) -> dict:
    try:
        return response.json()
    except Exception:
        return {"detail": response.text}


def wait_project(client: httpx.Client, project_id: str, predicate, timeout: float) -> dict:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        detail = get_json(client.get(f"/api/projects/{project_id}"))
        if predicate(detail):
            return detail
        time.sleep(1)
    raise SystemExit(f"等待项目状态超时（{timeout:.0f} 秒）")


def main() -> int:
    parser = argparse.ArgumentParser(description="声见端到端检查：上传、提取音频、声音事件识别，可选转写。")
    parser.add_argument("--video", required=True, help="测试 MP4 文件路径")
    parser.add_argument("--base-url", default="http://127.0.0.1:8000", help="服务地址")
    parser.add_argument("--transcribe", action="store_true", help="同时测试 SIS 语音转写")
    args = parser.parse_args()

    video = Path(args.video)
    if not video.is_file():
        raise SystemExit(f"找不到视频文件：{video}")
    if video.suffix.lower() != ".mp4":
        raise SystemExit("测试视频必须是 .mp4")

    with httpx.Client(base_url=args.base_url, timeout=120) as client:
        health = None
        for _ in range(30):
            try:
                health = get_json(client.get("/api/health"))
                break
            except Exception:
                time.sleep(0.5)
        if health is None:
            raise SystemExit(
                f"无法连接服务 {args.base_url}\n请先在另一个终端启动 python -m app.main"
            )
        print("健康检查:", health)
        if not health.get("ffmpeg_available"):
            print("警告：FFmpeg/FFprobe 不可用，提取音频会失败")
        if not health.get("yamnet_available"):
            print("警告：YAMNet 模型不可用，声音事件识别会失败")

        with video.open("rb") as handle:
            response = client.post(
                "/api/projects", files={"file": (video.name, handle, "video/mp4")}
            )
        if response.status_code != 201:
            raise SystemExit(f"上传失败（{response.status_code}）：{get_json(response)}")
        project = response.json()
        project_id = project["id"]
        print("上传成功:", project_id, project["original_filename"], f"{project['duration_seconds']} 秒")

        response = client.post(f"/api/projects/{project_id}/extract-audio")
        if response.status_code != 202:
            raise SystemExit(f"提取任务提交失败（{response.status_code}）：{get_json(response)}")
        detail = wait_project(
            client,
            project_id,
            lambda item: item.get("status") in ("audio_ready", "failed"),
            120,
        )
        if detail.get("status") == "failed":
            raise SystemExit(f"提取音频失败：{detail.get('error_message')}")
        print("提取音频成功: audio_ready")

        response = client.post(f"/api/projects/{project_id}/detect-events")
        if response.status_code != 202:
            raise SystemExit(f"声音事件任务提交失败（{response.status_code}）：{get_json(response)}")
        detail = wait_project(
            client,
            project_id,
            lambda item: (item.get("latest_event_task") or {}).get("status")
            in ("succeeded", "failed"),
            240,
        )
        task = detail.get("latest_event_task") or {}
        if task.get("status") == "failed":
            raise SystemExit(f"声音事件识别失败：{task.get('error_message')}")
        events = get_json(client.get(f"/api/projects/{project_id}/events")).get("items", [])
        print(f"声音事件识别完成: {len(events)} 条")
        for event in events:
            print(
                f"  {event['start_ms']:>6} - {event['end_ms']:>6} ms"
                f"  {event['kind']:<7}  {event['label']}  {event['score']:.3f}"
            )

        if not args.transcribe:
            print("\n未测试转写。确认华为云 SIS 已开通后，加 --transcribe 重新运行。")
            return 0

        response = client.post(f"/api/projects/{project_id}/transcribe")
        if response.status_code != 202:
            print(f"转写任务提交失败（{response.status_code}）：{get_json(response)}")
            return 1
        detail = wait_project(
            client,
            project_id,
            lambda item: (item.get("latest_transcription_task") or {}).get("status")
            in ("succeeded", "failed"),
            900,
        )
        task = detail.get("latest_transcription_task") or {}
        if task.get("status") == "failed":
            print(f"转写失败：{task.get('error_message')}")
            return 1
        segments = get_json(client.get(f"/api/projects/{project_id}/segments")).get("items", [])
        print(f"转写完成: {len(segments)} 段")
        for segment in segments:
            print(
                f"  {segment['start_ms']:>6} - {segment['end_ms']:>6} ms"
                f"  {segment['text']}"
            )
        print(f"\n项目页面: {args.base_url}/projects/{project_id}")
        print(f"SRT 下载: {args.base_url}/api/projects/{project_id}/subtitles.srt")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())