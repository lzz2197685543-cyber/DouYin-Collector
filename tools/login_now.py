"""人工登录入口：双击/命令行跑一次，扫完码就能用。

    python tools/login_now.py           # 有可用快照就只打印，没有才开浏览器
    python tools/login_now.py --force   # 强制重新扫码
    python tools/login_now.py --status  # 只体检，不开浏览器
    python tools/login_now.py --logout  # 删掉登录快照
"""

from __future__ import annotations

import sys
from pathlib import Path

# 允许直接 `python tools/login_now.py` 运行（此时 sys.path[0] 是 tools/，
# 项目根不在里面，import config/core 会失败）。用 -m 方式运行则不需要这一步。
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from utils.console import setup_console  # noqa: E402  —— 必须在其他输出之前

setup_console()

from core.login import _main  # noqa: E402

if __name__ == "__main__":
    raise SystemExit(_main(sys.argv[1:]))
