import csv
import logging
import os
import threading
import wave
from pathlib import Path
from typing import Any

import numpy as np

from app import config

os.environ.setdefault("TF_CPP_MIN_LOG_LEVEL", "2")

logger = logging.getLogger(__name__)

SAMPLE_RATE = 16000
FRAME_HOP_MS = 480
FRAME_PATCH_MS = 960


class EventDetectionError(Exception):
    def __init__(self, message: str, status_code: int = 500) -> None:
        super().__init__(message)
        self.message = message
        self.status_code = status_code


SPEECH_SOURCES = (
    "Speech",
    "Child speech, kid speaking",
    "Hubbub, speech noise, speech babble",
)
SINGING_SOURCES = (
    "Singing",
    "Child singing",
    "Synthetic singing",
    "Vocal music",
)
MUSIC_SOURCES = ("Music", "Background music")

SOUND_LABELS: dict[str, tuple[str, str]] = {
    "Knock": ("敲门声", "sound"),
    "Door": ("开关门声", "sound"),
    "Doorbell": ("门铃声", "sound"),
    "Slam": ("摔门声", "sound"),
    "Vehicle horn, car horn, honking": ("汽车喇叭", "sound"),
    "Air horn, truck horn": ("气喇叭", "sound"),
    "Train horn": ("火车鸣笛", "sound"),
    "Reversing beeps": ("倒车提示音", "sound"),
    "Meow": ("猫叫", "sound"),
    "Cat": ("猫叫", "sound"),
    "Caterwaul": ("猫嚎叫", "sound"),
    "Bark": ("狗叫", "sound"),
    "Dog": ("狗叫", "sound"),
    "Applause": ("掌声", "sound"),
    "Clapping": ("拍手声", "sound"),
    "Laughter": ("笑声", "sound"),
    "Cough": ("咳嗽声", "sound"),
    "Baby cry, infant cry": ("婴儿哭声", "sound"),
    "Alarm": ("警报声", "sound"),
    "Siren": ("警笛声", "sound"),
    "Police car (siren)": ("警车警笛", "sound"),
    "Ambulance (siren)": ("救护车警笛", "sound"),
    "Fire engine, fire truck (siren)": ("消防车警笛", "sound"),
    "Alarm clock": ("闹钟", "sound"),
    "Telephone bell ringing": ("电话铃声", "sound"),
    "Ringtone": ("手机铃声", "sound"),
    "Buzzer": ("蜂鸣器", "sound"),
    "Bell": ("铃铛声", "sound"),
    "Church bell": ("教堂钟声", "sound"),
    "Bicycle bell": ("自行车铃", "sound"),
    "Whistling": ("口哨声", "sound"),
    "Whistle": ("哨声", "sound"),
    "Steam whistle": ("汽笛", "sound"),
    "Foghorn": ("雾号", "sound"),
    "Engine": ("引擎声", "sound"),
    "Engine knocking": ("发动机敲击声", "sound"),
    "Tire squeal": ("轮胎摩擦声", "sound"),
    "Car passing by": ("车辆经过", "sound"),
    "Walk, footsteps": ("脚步声", "sound"),
    "Glass": ("玻璃声", "sound"),
    "Shatter": ("玻璃碎裂声", "sound"),
    "Explosion": ("爆炸声", "sound"),
    "Bang": ("巨响", "sound"),
    "Thunder": ("雷声", "sound"),
    "Rain": ("雨声", "sound"),
    "Water": ("水声", "sound"),
    "Splash, splatter": ("水花声", "sound"),
    "Wind": ("风声", "sound"),
    "Crackle": ("噼啪声", "sound"),
    "Static": ("静电噪声", "sound"),
    "White noise": ("白噪声", "sound"),
    "Pink noise": ("粉红噪声", "sound"),
    "Smoke detector, smoke alarm": ("烟雾报警", "sound"),
    "Fire alarm": ("火警", "sound"),
    # 键盘打字声
    "Typing": ("键盘打字声", "sound"),
    "Typewriter": ("键盘打字声", "sound"),
    "Computer keyboard": ("键盘打字声", "sound"),
    # 炒菜与厨房
    "Frying (food)": ("炒菜声", "sound"),
    "Chopping (food)": ("切菜声", "sound"),
    "Microwave oven": ("微波炉声", "sound"),
    # 呼吸与鼻息
    "Breathing": ("呼吸声", "sound"),
    "Snoring": ("打鼾声", "sound"),
    "Snort": ("鼻息声", "sound"),
    "Gasp": ("喘息声", "sound"),
    "Pant": ("喘息声", "sound"),
    "Wheeze": ("喘息声", "sound"),
    "Sigh": ("叹息声", "sound"),
    # 手机震动与拍照
    "Vibration": ("震动声", "sound"),
    "Throbbing": ("震动声", "sound"),
    "Camera": ("拍照声", "sound"),
    "Single-lens reflex camera": ("拍照声", "sound"),
    # 钟表滴答
    "Tick": ("时钟滴答声", "sound"),
    "Tick-tock": ("时钟滴答声", "sound"),
    "Clock": ("钟表声", "sound"),
    # 风
    "Wind noise (microphone)": ("风声", "sound"),
    # 鸡 / 羊 / 牛 / 马 / 鸦
    "Chicken, rooster": ("鸡叫声", "sound"),
    "Cluck": ("鸡叫声", "sound"),
    "Crowing, cock-a-doodle-doo": ("鸡叫声", "sound"),
    "Sheep": ("羊叫声", "sound"),
    "Bleat": ("羊叫声", "sound"),
    "Goat": ("羊叫声", "sound"),
    "Moo": ("牛叫声", "sound"),
    "Cattle, bovinae": ("牛叫声", "sound"),
    "Neigh, whinny": ("马叫声", "sound"),
    "Crow": ("乌鸦叫声", "sound"),
    "Caw": ("乌鸦叫声", "sound"),
    # 人声反应
    "Shout": ("喊叫声", "sound"),
    "Bellow": ("喊叫声", "sound"),
    "Screaming": ("尖叫声", "sound"),
    "Whispering": ("耳语声", "sound"),
    # 动物补充
    "Growling": ("狗低吼", "sound"),
    "Pig": ("猪叫声", "sound"),
    "Oink": ("猪叫声", "sound"),
    "Duck": ("鸭叫声", "sound"),
    "Quack": ("鸭叫声", "sound"),
    "Goose": ("鹅叫声", "sound"),
    "Bird vocalization, bird call, bird song": ("鸟叫声", "sound"),
    "Chirp, tweet": ("鸟叫声", "sound"),
    "Squawk": ("鸟叫声", "sound"),
    "Pigeon, dove": ("鸟叫声", "sound"),
    "Insect": ("虫鸣声", "sound"),
    "Cricket": ("虫鸣声", "sound"),
    "Bee, wasp, etc.": ("蜂鸣声", "sound"),
    # 自然补充
    "Stream": ("流水声", "sound"),
    "Fire": ("火声", "sound"),
    # 家居补充
    "Dishes, pots, and pans": ("碗碟声", "sound"),
    "Water tap, faucet": ("水龙头声", "sound"),
    "Sink (filling or washing)": ("水槽声", "sound"),
    "Toilet flush": ("冲水声", "sound"),
    "Vacuum cleaner": ("吸尘器声", "sound"),
    # 工具/机械补充
    "Printer": ("打印机声", "sound"),
    "Hammer": ("锤击声", "sound"),
    "Sawing": ("锯声", "sound"),
    "Drill": ("电钻声", "sound"),
    "Fireworks": ("烟花声", "sound"),
    # 交通补充
    "Engine starting": ("引擎启动声", "sound"),
    # 视频场景补充：动作/悬疑/生活 Vlog 常见
    "Gunshot, gunfire": ("枪声", "sound"),
    "Cap gun": ("枪声", "sound"),
    "Machine gun": ("机枪声", "sound"),
    "Crying, sobbing": ("哭泣声", "sound"),
    "Wail, moan": ("哀号声", "sound"),
    "Sneeze": ("打喷嚏", "sound"),
    "Sniff": ("吸鼻涕", "sound"),
    "Hiccup": ("打嗝", "sound"),
    "Vomiting": ("呕吐声", "sound"),
    "Washing machine": ("洗衣机声", "sound"),
    "Heartbeat": ("心跳声", "sound"),
    "Pulse": ("脉搏声", "sound"),
    "Dentist's drill": ("牙钻声", "sound"),
    "Chewing": ("咀嚼声", "sound"),
    "Gargling": ("漱口声", "sound"),
    "Burping": ("打嗝", "sound"),
    "Farting": ("放屁声", "sound"),
}

# 对不同声音标签单独设阈值：弱/易漏的声音略降阈值提高召回，明显声音维持 0.35。
SOUND_THRESHOLDS: dict[str, float] = {
    "键盘打字声": 0.32,
    "炒菜声": 0.32,
    "切菜声": 0.32,
    "微波炉声": 0.32,
    "呼吸声": 0.30,
    "打鼾声": 0.30,
    "鼻息声": 0.30,
    "喘息声": 0.30,
    "叹息声": 0.30,
    "震动声": 0.30,
    "拍照声": 0.32,
    "时钟滴答声": 0.30,
    "钟表声": 0.30,
    "风声": 0.32,
    "鸡叫声": 0.32,
    "羊叫声": 0.32,
    "牛叫声": 0.32,
    "马叫声": 0.32,
    "乌鸦叫声": 0.32,
    "喊叫声": 0.30,
    "尖叫声": 0.30,
    "耳语声": 0.30,
    "狗低吼": 0.32,
    "猪叫声": 0.32,
    "鸭叫声": 0.32,
    "鹅叫声": 0.32,
    "鸟叫声": 0.32,
    "虫鸣声": 0.32,
    "蜂鸣声": 0.32,
    "流水声": 0.32,
    "火声": 0.32,
    "碗碟声": 0.32,
    "水龙头声": 0.32,
    "水槽声": 0.32,
    "冲水声": 0.30,
    "吸尘器声": 0.32,
    "打印机声": 0.32,
    "锤击声": 0.32,
    "锯声": 0.32,
    "电钻声": 0.32,
    "烟花声": 0.32,
    "引擎启动声": 0.32,
    # 视频场景补充：弱/易漏声音降阈值提召回
    "枪声": 0.32,
    "机枪声": 0.32,
    "哭泣声": 0.30,
    "哀号声": 0.30,
    "打喷嚏": 0.32,
    "吸鼻涕": 0.30,
    "打嗝": 0.30,
    "呕吐声": 0.30,
    "洗衣机声": 0.32,
    "心跳声": 0.28,
    "脉搏声": 0.28,
    "牙钻声": 0.32,
    "咀嚼声": 0.30,
    "漱口声": 0.30,
    "放屁声": 0.30,
}

# 所有需要测试的声音事件标签（由映射表去重生成，保证清单与实际支持一致）。
TESTABLE_SOUND_LABELS: list[str] = sorted(
    {label_zh for label_zh, _kind in SOUND_LABELS.values()}
)

_KIND_ORDER = {"singing": 0, "speech": 1, "music": 2, "sound": 3}

_model_bundle: tuple[Any, list[str]] | None = None
_model_lock = threading.Lock()


def _label_groups() -> list[dict[str, Any]]:
    grouped: dict[str, dict[str, Any]] = {}

    def add(label_zh: str, kind: str, sources: tuple[str, ...], threshold: float) -> None:
        entry = grouped.setdefault(
            label_zh,
            {"label_zh": label_zh, "kind": kind, "sources": [], "threshold": threshold},
        )
        for source in sources:
            if source not in entry["sources"]:
                entry["sources"].append(source)

    add("说话", "speech", SPEECH_SOURCES, 0.40)
    add("唱歌", "singing", SINGING_SOURCES, 0.25)
    add("背景音乐", "music", MUSIC_SOURCES, 0.32)
    for name, (label_zh, kind) in SOUND_LABELS.items():
        add(label_zh, kind, (name,), SOUND_THRESHOLDS.get(label_zh, 0.35))
    return list(grouped.values())


def _resolve_threshold(entry: dict[str, Any], overrides: dict[str, Any]) -> float:
    threshold = entry["threshold"]
    for key in (entry["label_zh"], *entry["sources"]):
        if key in overrides:
            try:
                threshold = float(overrides[key])
            except (TypeError, ValueError):
                continue
            break
    return min(max(threshold, 0.01), 0.99)


def aggregate_events(
    scores: np.ndarray,
    class_names: list[str],
    duration_ms: int,
    *,
    overrides: dict[str, Any] | None = None,
    merge_gap_ms: int | None = None,
    min_event_ms: int | None = None,
) -> list[dict[str, Any]]:
    matrix = np.asarray(scores, dtype=float)
    if matrix.ndim != 2:
        raise ValueError("YAMNet 分数矩阵必须是二维数组")
    if matrix.shape[1] != len(class_names):
        raise ValueError("YAMNet 类别数量与分数矩阵不匹配")

    overrides = overrides or {}
    gap = config.YAMNET_MERGE_GAP_MS if merge_gap_ms is None else merge_gap_ms
    minimum = config.YAMNET_MIN_EVENT_MS if min_event_ms is None else min_event_ms
    name_to_index = {name: index for index, name in enumerate(class_names)}

    candidates: list[dict[str, Any]] = []
    for entry in _label_groups():
        indices = [
            name_to_index[name]
            for name in entry["sources"]
            if name in name_to_index
        ]
        if not indices:
            continue
        threshold = _resolve_threshold(entry, overrides)
        frame_scores = matrix[:, indices].max(axis=1)
        for frame, score in enumerate(frame_scores):
            if float(score) < threshold:
                continue
            start_ms = frame * FRAME_HOP_MS
            if start_ms >= duration_ms:
                break
            candidates.append(
                {
                    "start_ms": start_ms,
                    "end_ms": min(start_ms + FRAME_PATCH_MS, duration_ms),
                    "label_zh": entry["label_zh"],
                    "kind": entry["kind"],
                    "score": round(float(score), 3),
                }
            )

    buckets: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for candidate in candidates:
        buckets.setdefault(
            (candidate["label_zh"], candidate["kind"]), []
        ).append(candidate)

    events: list[dict[str, Any]] = []
    for (label_zh, kind), items in buckets.items():
        items.sort(key=lambda item: item["start_ms"])
        current: dict[str, Any] | None = None
        for item in items:
            if current is not None and item["start_ms"] <= current["end_ms"] + gap:
                current["end_ms"] = max(current["end_ms"], item["end_ms"])
                current["score"] = max(current["score"], item["score"])
            else:
                if current is not None:
                    events.append(current)
                current = dict(item)

        if current is not None:
            events.append(current)

    events = [
        event
        for event in events
        if event["end_ms"] - event["start_ms"] >= minimum
    ]
    events.sort(
        key=lambda event: (
            event["start_ms"],
            _KIND_ORDER.get(event["kind"], 9),
            -event["score"],
        )
    )
    for event in events:
        event["label"] = event.pop("label_zh")
    return events


def read_wav_mono_16k(path: Path) -> np.ndarray:
    if not path.is_file():
        raise EventDetectionError("音频文件不存在，请先提取音频。", 404)
    try:
        with wave.open(str(path), "rb") as source:
            channels = source.getnchannels()
            sample_width = source.getsampwidth()
            frame_rate = source.getframerate()
            frame_count = source.getnframes()
            if sample_width != 2:
                raise EventDetectionError(
                    "音频格式不是 16 位 PCM，无法进行声音事件识别。", 400
                )
            raw = source.readframes(frame_count)
    except wave.Error as error:
        raise EventDetectionError(f"无法读取 WAV 音频：{error}", 400) from error
    except (FileNotFoundError, EOFError) as error:
        raise EventDetectionError(f"无法读取 WAV 音频：{error}", 400) from error

    samples = np.frombuffer(raw, dtype="<i2").astype(np.float32) / 32768.0
    if channels > 1:
        samples = samples.reshape(-1, channels).mean(axis=1)
    if frame_rate != SAMPLE_RATE and samples.size:
        target_length = max(1, int(samples.size * SAMPLE_RATE / frame_rate))
        source_axis = np.linspace(0, 1, samples.size, endpoint=False)
        target_axis = np.linspace(0, 1, target_length, endpoint=False)
        samples = np.interp(target_axis, source_axis, samples).astype(np.float32)
    return samples


def _load_model() -> tuple[Any, list[str]]:
    global _model_bundle
    if _model_bundle is not None:
        return _model_bundle
    with _model_lock:
        if _model_bundle is not None:
            return _model_bundle

        model_dir = config.resolve_yamnet_model_dir()
        if model_dir is None:
            raise EventDetectionError(
                "未找到本地 YAMNet 模型，请将模型放到 storage/models/yamnet，"
                "或在 .env 设置 YAMNET_LOCAL_MODEL_DIR。",
                503,
            )
        class_map_path = model_dir / "assets" / "yamnet_class_map.csv"
        if not class_map_path.is_file():
            raise EventDetectionError(
                "YAMNet 模型缺少类别表 assets/yamnet_class_map.csv。", 503
            )

        try:
            import tensorflow_hub as hub

            model = hub.load(str(model_dir))
        except Exception as error:
            logger.exception("加载 YAMNet 模型失败")
            raise EventDetectionError(f"加载 YAMNet 模型失败：{error}", 500) from error

        with class_map_path.open("r", encoding="utf-8", newline="") as handle:
            class_names = [
                row["display_name"] for row in csv.DictReader(handle)
            ]
        _model_bundle = (model, class_names)
        logger.info("YAMNet 模型已加载：%s，共 %s 类", model_dir.name, len(class_names))
        return _model_bundle


def detect_events(audio_path: Path) -> list[dict[str, Any]]:
    if not audio_path.is_file():
        raise EventDetectionError("音频文件不存在，请先提取音频。", 404)

    samples = read_wav_mono_16k(audio_path)
    if samples.size == 0:
        return []

    model, class_names = _load_model()
    try:
        outputs = model(samples)
    except Exception as error:
        logger.exception("YAMNet 推理失败")
        raise EventDetectionError(f"声音事件识别失败：{error}", 500) from error

    scores = outputs[0] if isinstance(outputs, (tuple, list)) else outputs
    duration_ms = int(samples.size / SAMPLE_RATE * 1000)
    events = aggregate_events(
        np.asarray(scores),
        class_names,
        duration_ms,
        overrides=config.YAMNET_LABEL_THRESHOLDS,
    )
    logger.info(
        "声音事件识别完成：%s，时长 %s ms，事件 %s 条",
        audio_path.name,
        duration_ms,
        len(events),
    )
    return events