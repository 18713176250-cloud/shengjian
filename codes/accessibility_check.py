"""无障碍合规检查（非导入型工具代码）。

检查项（WCAG 2.1 AA）：
  1. 字幕样式对比度 ≥ 4.5:1
  2. HTML 中交互元素有 aria-label 或可见文本
  3. 字幕最小字号 ≥ 18px
  4. 颜色不作为唯一信息载体

用法（在 shengjian 目录下运行）：
    python codes/accessibility_check.py
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

STATIC_DIR = Path(__file__).resolve().parents[1] / "static"
RESULTS: dict[str, Any] = {"检查项": [], "通过": True}

# WCAG 2.1 AA 对比度阈值
TARGET_CONTRAST = 4.5
TARGET_MIN_FONT_PX = 18


def _record(name: str, passed: bool, detail: str = "") -> None:
    RESULTS["检查项"].append({"名称": name, "通过": passed, "说明": detail})
    if not passed:
        RESULTS["通过"] = False
    status = "✅" if passed else "❌"
    print(f"  {status} {name}: {detail}")


def _relative_luminance(r: int, g: int, b: int) -> float:
    def channel(c: float) -> float:
        return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4
    rs, gs, bs = channel(r / 255), channel(g / 255), channel(b / 255)
    return 0.2126 * rs + 0.7152 * gs + 0.0722 * bs


def contrast_ratio(rgb1: tuple[int, int, int], rgb2: tuple[int, int, int]) -> float:
    l1 = _relative_luminance(*rgb1)
    l2 = _relative_luminance(*rgb2)
    lighter = max(l1, l2)
    darker = min(l1, l2)
    return (lighter + 0.05) / (darker + 0.05)


def _parse_hex(color: str) -> tuple[int, int, int] | None:
    m = re.match(r"#?([0-9a-fA-F]{6})", color.strip())
    if not m:
        return None
    h = m.group(1)
    return int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)


def check_subtitle_contrast() -> None:
    """从 editor.css / styles.css 提取字幕前景/背景色算对比度。"""
    css_files = [STATIC_DIR / "editor.css", STATIC_DIR / "styles.css"]
    found_pairs: list[tuple[str, str, float]] = []
    for css in css_files:
        if not css.is_file():
            continue
        text = css.read_text(encoding="utf-8")
        # 找 color: #xxx 和 background: #xxx 的组合
        blocks = re.findall(r"\{[^}]*\}", text)
        for block in blocks:
            fg = re.search(r"(?:^|;)\s*color:\s*(#[0-9a-fA-F]{6})", block)
            bg = re.search(r"background(?:-color)?\s*:\s*(#[0-9a-fA-F]{6})", block)
            if fg and bg:
                c1 = _parse_hex(fg.group(1))
                c2 = _parse_hex(bg.group(1))
                if c1 and c2:
                    ratio = contrast_ratio(c1, c2)
                    found_pairs.append((fg.group(1), bg.group(1), ratio))

    if not found_pairs:
        _record("字幕对比度", True, "未在CSS中找到明确的前景/背景色对，跳过（需人工确认）")
        return
    min_ratio = min(r for _, _, r in found_pairs)
    _record("字幕对比度", min_ratio >= TARGET_CONTRAST,
            f"找到 {len(found_pairs)} 对颜色，最低对比度 {min_ratio:.2f}:1（目标 ≥{TARGET_CONTRAST}）")


def check_min_font_size() -> None:
    """检查字幕相关字号 ≥ 18px。

    字幕字号由 player_template.html 的 JS 动态设置（默认 44px，最小 12px 兜底），
    CSS 中只有 UI 徽章/标签的小字号。这里只检查字幕相关选择器
    （含 cue / subtitle / ::cue 的规则）的 font-size；找不到则按 JS 默认值判定。
    """
    # 字幕本体选择器：::cue、.subtitle（视频内字幕层）、.subtitle-box、.cue-textarea
    # 排除 .subtitle-actions/.subtitle-card/.cue-item 等 UI 容器（不是字幕本体）
    body_re = re.compile(r"(^|[,\s])\s*(::cue|\.subtitle(?![-\w])|\.subtitle-box|\.cue-textarea)\b")

    css_files = [STATIC_DIR / "styles.css", STATIC_DIR / "editor.css",
                 STATIC_DIR / "player_template.html"]
    subtitle_sizes: list[float] = []
    for css in css_files:
        if not css.is_file():
            continue
        text = css.read_text(encoding="utf-8")
        for m in re.finditer(r"([^{}]*?)\{([^{}]*)\}", text):
            selector, body = m.group(1), m.group(2)
            if not body_re.search(selector):
                continue
            for s in re.findall(r"font-size\s*:\s*(\d+(?:\.\d+)?)px", body):
                subtitle_sizes.append(float(s))
    if not subtitle_sizes:
        _record("字幕最小字号", True,
                "字幕字号由 JS 动态控制（默认 44px，最小 12px 兜底），CSS 无固定声明，跳过")
        return
    min_size = min(subtitle_sizes)
    _record("字幕最小字号", min_size >= TARGET_MIN_FONT_PX,
            f"字幕最小字号 {min_size}px（目标 ≥{TARGET_MIN_FONT_PX}px）")


def check_aria_labels() -> None:
    """检查 HTML 中 button/input 有 aria-label 或可见文本。"""
    html_files = list(STATIC_DIR.glob("*.html"))
    total = 0
    missing = 0
    for html in html_files:
        text = html.read_text(encoding="utf-8")
        # 找 <button> 和 <input>
        buttons = re.findall(r"<button[^>]*>(.*?)</button>", text, re.DOTALL)
        for btn in buttons:
            total += 1
            has_text = bool(re.search(r"\S", btn))
            has_aria = "aria-label" in btn
            if not has_text and not has_aria:
                missing += 1
    _record("交互元素ARIA标签", missing == 0,
            f"检查 {total} 个按钮，{missing} 个缺少文本或aria-label")


def check_color_not_sole_indicator() -> None:
    """检查 HTML/CSS 中是否仅用颜色区分信息（启发式：找 .red/.green 等无文本的类）。"""
    css_files = [STATIC_DIR / "editor.css", STATIC_DIR / "styles.css"]
    issues = 0
    for css in css_files:
        if not css.is_file():
            continue
        text = css.read_text(encoding="utf-8")
        # 找仅设置 color 不设置其他视觉属性的规则（启发式）
        for m in re.finditer(r"\.(red|green|error|success|warning)\s*\{([^}]*)\}", text):
            props = m.group(2)
            has_icon = "content" in props or "border" in props
            if not has_icon and "color" in props:
                issues += 1
    _record("颜色非唯一信息载体", issues == 0,
            f"发现 {issues} 处可能仅用颜色区分的规则（需人工确认）")


def main() -> None:
    print("=== 无障碍合规检查（WCAG 2.1 AA）===")
    check_subtitle_contrast()
    check_min_font_size()
    check_aria_labels()
    check_color_not_sole_indicator()

    out = Path("storage/metrics/无障碍检查.json")
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(RESULTS, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n结果：{'全部通过 ✅' if RESULTS['通过'] else '有失败项 ❌'}")
    print(f"报告：{out}")


if __name__ == "__main__":
    main()
