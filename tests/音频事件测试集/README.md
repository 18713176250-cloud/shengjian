# 声音事件测试集

## 目录结构

```
音频事件测试集/
  键盘打字声/        ← 每类一个子目录，目录名=中文标签
    sample_01.wav
    sample_02.wav
    ...
  猫叫/
    ...
  标注格式.json      ← 标注规范
```

## 样本要求

- **格式**：`.wav`，16kHz 单声道 16 位 PCM
- **时长**：3-10 秒/条
- **数量**：每类 30-50 条
- **内容**：含正样本 + 易混淆负样本（如猫叫目录里放几条狗叫测误报）

## 9 类核心声音（必须达标）

键盘打字声、猫叫、炒菜声、切菜声、呼吸声、震动声、拍照声、时钟滴答声、风声

## 禽畜类

鸡叫声、羊叫声、牛叫声、马叫声、乌鸦叫声

## 安全类

警报声、敲门声、婴儿哭声、汽车喇叭

## 快速生成骨架

```bash
cd shengjian
python codes/eval_metrics.py --init-dataset tests/音频事件测试集
```

## 评估

```bash
# 完整评估（每类召回/精确/F1/混淆矩阵）
python codes/eval_metrics.py tests/音频事件测试集

# 阈值扫描找最优阈值
python codes/eval_metrics.py tests/音频事件测试集 --scan
```

报告输出到 `storage/metrics/评估报告.md`。
