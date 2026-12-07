"""构建 Windows 便携版：PyInstaller + 内置 Chromium + 内置 Whisper 模型。

用法（项目根目录）：

    C:\\ProgramData\\anaconda3\\envs\\spider310\\python.exe tools\\build_windows.py

产物：

    dist/DouYinCollector/DouYinCollector.exe
    dist/DouYinCollector-win64.zip
"""

from __future__ import annotations

import hashlib
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import time
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DIST = ROOT / "dist" / "DouYinCollector"
ZIP_PATH = ROOT / "dist" / "DouYinCollector-win64.zip"

README_TEXT = """抖音采集助手（Windows 便携版）

1. 解压到一个有写权限的目录（不要放在 C:\\Program Files）。
2. 双击 DouYinCollector.exe。
3. 第一次采集时按提示用抖音 App 扫码登录。
4. 所有数据都在本目录的 data\\ 下：导出、转写缓存、登录态。
5. browsers\\ 是内置浏览器，data\\models\\ 是内置语音模型，删掉会导致功能不可用。
6. 要生成「要点」或使用「问答」，需要先在「问答 → 管理…」里配置一个
   OpenAI 兼容接口（Base URL、API Key、模型）；不配置也能正常转写，
   只是不会生成要点、也不能问答。

系统要求：Windows 10/11 64 位。

功能：博主作品 / 搜索 / 评论 / 视频下载 / 音频转写 / 问答。
转写模型：faster-whisper small（已内置，首次转写直接可用，不需要联网下载）。
"""


def _run(cmd: list[str]) -> None:
    print("+", " ".join(cmd), flush=True)
    subprocess.run(cmd, cwd=str(ROOT), check=True)


def _chromium_revision() -> str:
    spec = importlib.util.find_spec("playwright")
    if spec is None or not spec.origin:
        raise SystemExit("没装 playwright")
    package = Path(spec.origin).parent
    meta = json.loads((package / "driver" / "package" / "browsers.json").read_text("utf-8"))
    for item in meta["browsers"]:
        if item.get("name") == "chromium":
            return str(item["revision"])
    raise SystemExit("browsers.json 里没有 chromium")


def _model_snapshot() -> Path | None:
    root = ROOT / "data" / "models" / "models--Systran--faster-whisper-small"
    for snap in sorted(root.glob("snapshots/*")):
        if (snap / "model.bin").exists():
            return snap
    return None


def _fix_tcl_tk() -> None:
    """PyInstaller 在 conda 环境里会收错 Tcl/Tk 版本（8.6.14 vs 8.6.15）。

    不换的话窗口一启动就报 "Can't find a usable init.tcl ... version conflict"。
    这里强制用当前 conda 环境里的 Tcl/Tk 覆盖。
    """
    prefix = Path(sys.prefix)
    internal = DIST / "_internal"
    mapping = [
        (prefix / "Library" / "lib" / "tcl8.6", internal / "_tcl_data"),
        (prefix / "Library" / "lib" / "tk8.6", internal / "_tk_data"),
        (prefix / "Library" / "lib" / "tcl8", internal / "tcl8"),
    ]
    for src, dst in mapping:
        if not src.exists():
            continue
        print(f"修正 Tcl/Tk：{src} -> {dst}", flush=True)
        if dst.exists():
            shutil.rmtree(dst)
        shutil.copytree(src, dst)
    for dll in ("tcl86t.dll", "tk86t.dll"):
        src = prefix / "Library" / "bin" / dll
        if src.exists():
            shutil.copy2(src, internal / dll)


def _copy_chromium() -> None:
    revision = _chromium_revision()
    src = Path(os.environ["LOCALAPPDATA"]) / "ms-playwright" / f"chromium-{revision}"
    if not src.exists():
        raise SystemExit(
            f"本机没有 chromium-{revision}，先运行："
            f"python -m playwright install chromium"
        )
    dst = DIST / "browsers" / src.name
    print(f"复制 Chromium：{src} -> {dst}", flush=True)
    shutil.copytree(src, dst, dirs_exist_ok=True)
    (DIST / "browsers" / ".keep").write_text("Playwright bundled browser\n", encoding="utf-8")


def _copy_model() -> None:
    snap = _model_snapshot()
    if snap is None:
        raise SystemExit("本机没有 faster-whisper-small 模型，先运行 python tools/fetch_models.py small")
    dst = (
        DIST
        / "data"
        / "models"
        / "models--Systran--faster-whisper-small"
        / "snapshots"
        / snap.name
    )
    print(f"复制 Whisper 模型：{snap} -> {dst}", flush=True)
    shutil.copytree(snap, dst, dirs_exist_ok=True, symlinks=False)


def _prepare_dirs() -> None:
    for rel in (
        "data/exports",
        "data/transcripts",
        "data/sessions/douyin/chrome_data",
        "data/models",
        "logs",
    ):
        (DIST / rel).mkdir(parents=True, exist_ok=True)
    (DIST / "使用说明.txt").write_text(README_TEXT, encoding="utf-8-sig")


def _zip() -> None:
    if ZIP_PATH.exists():
        ZIP_PATH.unlink()
    print(f"压缩：{ZIP_PATH}", flush=True)
    with zipfile.ZipFile(ZIP_PATH, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
        for path in DIST.rglob("*"):
            if path.is_file():
                zf.write(path, Path("DouYinCollector") / path.relative_to(DIST))
    digest = hashlib.sha256(ZIP_PATH.read_bytes()).hexdigest()
    (ROOT / "dist" / "SHA256.txt").write_text(
        f"{digest}  {ZIP_PATH.name}\n", encoding="utf-8"
    )
    print(f"完成：{ZIP_PATH}（{ZIP_PATH.stat().st_size / 1024 / 1024:.0f} MB）")
    print(f"SHA256：{digest}")


def main() -> int:
    started = time.time()
    if DIST.exists():
        shutil.rmtree(DIST)
    _run([sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean", "DouYinCollector.spec"])
    if not (DIST / "DouYinCollector.exe").exists():
        raise SystemExit("PyInstaller 没有产出 DouYinCollector.exe")
    _fix_tcl_tk()
    _copy_chromium()
    _copy_model()
    _prepare_dirs()
    _zip()
    print(f"总耗时：{time.time() - started:.0f} 秒")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
