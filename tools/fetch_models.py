"""预下载 whisper 模型（界面「下载模型」按钮和命令行共用）。

用法：
    python tools/fetch_models.py                 # 只查缓存状态
    python tools/fetch_models.py small            # 下 small（约 460MB）
    python tools/fetch_models.py base medium      # 下多个
    python tools/fetch_models.py --dir D:\\models small
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from services.transcribe.engine import (  # noqa: E402
    MODEL_SIZE_MB,
    ensure_model,
    is_model_cached,
    model_dir,
)
from utils.paths import DATA_DIR  # noqa: E402

DEFAULT_DIR = DATA_DIR / "models"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="预下载 faster-whisper 模型")
    parser.add_argument("sizes", nargs="*", default=[], help="base / small / medium …")
    parser.add_argument("--dir", default=str(DEFAULT_DIR), help="模型缓存目录")
    args = parser.parse_args(argv)

    root = Path(args.dir)
    sizes = args.sizes or [size for size in ("base", "small", "medium")]
    if not args.sizes:
        print(f"模型目录：{root}")
        for size in sizes:
            state = "已缓存" if is_model_cached(size, root) else "未下载"
            print(f"  {size:8s} {MODEL_SIZE_MB.get(size, 0):5d} MB  {state}")
        print("\n下载某个：python tools/fetch_models.py small")
        return 0

    failed = 0
    for size in sizes:
        if is_model_cached(size, root):
            print(f"✅ {size} 已缓存：{model_dir(size, root)}")
            continue
        try:
            path = ensure_model(size, root, on_event=lambda text: print(f"   {text}"))
        except Exception as exc:  # noqa: BLE001
            failed += 1
            print(f"⛔ {size} 下载失败：{type(exc).__name__}: {exc}")
            print("   换镜像：$env:HF_ENDPOINT='https://hf-mirror.com'，再跑一次")
        else:
            print(f"✅ {size} 就绪：{path}")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
