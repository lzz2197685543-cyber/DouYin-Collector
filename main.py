"""抖音博主视频采集 —— 图形界面入口。

用法：

    python main.py                                   # 打开界面
    python main.py --crawl "https://www.douyin.com/user/MS4w..."   # 命令行直接抓作品
    python main.py --comments --video "https://www.douyin.com/video/7..."  # 命令行抓评论
    python main.py --transcribe 7699335367383616777  # 命令行转写（同一个 service）

命令行分支保留着，是因为定时任务和排障都不该被界面挡住。
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

# 打包后 Playwright 自带内核放在 exe 同级的 browsers/ 下；
# 临时目录也放到程序目录，避免少数机器 %TEMP% 权限异常导致浏览器起不来。
# 必须在 sync_playwright().start() 之前设置。
if getattr(sys, "frozen", False):
    package_root = Path(sys.executable).resolve().parent
    os.environ.setdefault("PLAYWRIGHT_BROWSERS_PATH", str(package_root / "browsers"))
    # 签名器需要 node；把 Playwright 自带的 node.exe 放进 PATH，
    # 用户机器上没装 Node.js 也能抓作品/评论。
    node_dir = package_root / "_internal" / "playwright" / "driver"
    if (node_dir / "node.exe").exists():
        os.environ["PATH"] = str(node_dir) + os.pathsep + os.environ.get("PATH", "")
    local_temp = package_root / "data" / "tmp"
    try:
        local_temp.mkdir(parents=True, exist_ok=True)
        os.environ["TEMP"] = str(local_temp)
        os.environ["TMP"] = str(local_temp)
    except OSError:
        pass

from utils.console import setup_console  # noqa: E402

setup_console()

USAGE = """抖音博主视频采集

用法：
  python main.py                                   打开界面（默认）
  python main.py --crawl <博主链接|抖音号|昵称>     命令行抓作品
  python main.py --comments --video <视频链接>      命令行抓评论
  python main.py --transcribe <作品ID|链接...>      命令行转写（音频 → 文字 → 要点）
  python main.py --version                          看版本
  python main.py --help                             看这个说明

界面里六个功能页：博主作品 / 搜索 / 评论 / 视频下载 / 音频转写 / 问答（另有设置）。
命令行转写还支持 --audio <本地文件> 与 --url <音频直链>，详见
python tools/transcribe_cli.py --help。
"""


def _run_cli(argv: list[str]) -> int:
    from tools.crawl_blogger import main as cli_main

    sys.argv = ["crawl_blogger.py"] + argv
    return cli_main()


def _run_comments(argv: list[str]) -> int:
    from tools.crawl_comments import main as cli_main

    sys.argv = ["crawl_comments.py"] + argv
    return cli_main()


def _run_transcribe(argv: list[str]) -> int:
    from tools.transcribe_cli import main as cli_main

    return cli_main(argv)


def main() -> int:
    argv = sys.argv[1:]
    # 没有 --help 的时候 `python main.py --help` 会直接开界面（挂住终端），
    # 命令行用户会以为程序卡死了。
    if any(arg in ("-h", "--help") for arg in argv):
        print(USAGE)
        return 0
    if "--version" in argv:
        from gui.app import APP_VERSION

        print(f"抖音博主视频采集 {APP_VERSION}")
        return 0

    if "--crawl" in sys.argv:
        index = sys.argv.index("--crawl")
        return _run_cli(sys.argv[index + 1:])

    if "--comments" in sys.argv:
        index = sys.argv.index("--comments")
        # 让 --comments 本身也成为参数：crawl_comments 认它
        return _run_comments(sys.argv[index + 1:])

    if "--transcribe" in sys.argv:
        index = sys.argv.index("--transcribe")
        return _run_transcribe(sys.argv[index + 1:])

    from gui.app import main as gui_main

    return gui_main()


if __name__ == "__main__":
    raise SystemExit(main())
