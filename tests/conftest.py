"""Pytest 全局初始化：在任何测试模块导入 app 之前，把数据目录指向临时目录。

背景：tests/test_app.py 在模块顶部设置 APP_DATA_DIR/APP_DATABASE_PATH，但 pytest
会先收集并导入其他测试模块（例如 tests/test_audio_events.py）。这些模块会提前
导入 app.config，使路径在环境变量设置之前就被绑定到真实的 storage/，导致
test_app.py 的 setUp 里 `DELETE FROM projects` 清空真实数据库。

这里在 pytest 加载任何测试模块之前完成环境变量设置并提前导入 app.config，
确保所有测试始终使用独立的临时目录，绝不触碰项目的 storage/。
"""

import os
import tempfile
from pathlib import Path

_TEST_DIRECTORY = tempfile.TemporaryDirectory(prefix="shengjian-tests-")
_TEST_ROOT = Path(_TEST_DIRECTORY.name)
os.environ["APP_DATA_DIR"] = str(_TEST_ROOT / "storage")
os.environ["APP_DATABASE_PATH"] = str(_TEST_ROOT / "storage" / "test.db")

# 提前导入并绑定路径，防止后续测试模块在环境变量变更前再次导入 app.config。
from app import config as _config  # noqa: E402

_config.DATA_DIR.mkdir(parents=True, exist_ok=True)
