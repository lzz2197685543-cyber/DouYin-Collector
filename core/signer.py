"""a_bogus 签名器（Python 侧）。

结构：``Python`` ←stdin/stdout 行协议→ ``node sign_server.js``（常驻）→ ``bdms.js``。

三个关键决定：

1. **常驻进程**，不是每次 ``execjs.compile``。后者每次都要把 37 万字符的 JS 重新
   编译一遍，实测单次 1 秒以上；常驻之后单次签名在 10 毫秒量级。
2. **uifid 跟着签名走**。BDMS 把 ``uifid`` 请求头算进签名，所以签名用的 uifid 和
   真实请求头里的 uifid 必须是同一个值，否则服务端会认为请求被篡改。
3. **stderr 必须有人读**。BDMS 会往 console 吐调试信息，我们在 ``sign_server.js``
   里把它导向 stderr。如果 Python 侧不读这个管道，管道缓冲区（约 64KB）写满后
   node 会阻塞在写 stderr 上，表现成"签名随机卡死"。
"""

from __future__ import annotations

import atexit
import json
import queue
import shutil
import subprocess
import threading
import time
from pathlib import Path
from typing import Any, Dict, Optional

from utils.logger import get_logger

log = get_logger("douyin_signer")

#: 交付目录（bdms.js + sign_server.js + node_modules 都在这儿）
BDMS_DIR = Path(__file__).resolve().parents[1] / "utils" / "bdms"
SERVER_JS = BDMS_DIR / "sign_server.js"


class SignerError(RuntimeError):
    """签名失败。上层应该把它和"网络失败"区分开：这类错误重试同一份 JS 没用。"""


class AbogusSigner:
    """常驻 Node 签名进程的 Python 外壳。线程安全。"""

    def __init__(self, *, node: Optional[str] = None, timeout: float = 20.0) -> None:
        self.node = node or shutil.which("node") or "node"
        self.timeout = timeout
        self._proc: Optional[subprocess.Popen] = None
        self._out: "queue.Queue[str]" = queue.Queue()
        self._lock = threading.Lock()
        self._stderr_tail: list[str] = []

    # ------------------------------------------------------------------ 生命周期

    def start(self) -> None:
        """拉起 node 进程。已经活着就直接返回。"""
        if self._proc is not None and self._proc.poll() is None:
            return
        if not SERVER_JS.exists():
            raise SignerError(
                f"签名件不存在：{SERVER_JS}\n先跑 python tools/update_bdms.py 生成它。"
            )
        if shutil.which(self.node) is None:
            raise SignerError(
                f"找不到 node（{self.node}）。签名器需要 Node.js，装好后重试。"
            )

        creationflags = 0
        if hasattr(subprocess, "CREATE_NO_WINDOW"):
            # GUI 里不能每次签名都闪一个黑框
            creationflags = subprocess.CREATE_NO_WINDOW

        self._out = queue.Queue()
        self._stderr_tail = []
        self._proc = subprocess.Popen(
            [self.node, str(SERVER_JS)],
            cwd=str(BDMS_DIR),
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            bufsize=1,
            creationflags=creationflags,
        )
        threading.Thread(target=self._pump_stdout, args=(self._proc,), daemon=True).start()
        threading.Thread(target=self._pump_stderr, args=(self._proc,), daemon=True).start()

        # 握手：能 ping 通才算真的可用
        pong = self._request({"action": "ping"}, timeout=10.0)
        if not pong.get("ok"):
            raise SignerError(f"签名进程启动失败：{pong.get('error')}")
        log.info(f"签名进程就绪（pid={pong.get('pid')}）")

    def close(self) -> None:
        proc, self._proc = self._proc, None
        if proc is None:
            return
        try:
            if proc.stdin:
                proc.stdin.close()
            proc.wait(timeout=3)
        except Exception:  # noqa: BLE001
            try:
                proc.kill()
            except Exception:  # noqa: BLE001
                pass

    def __enter__(self) -> "AbogusSigner":
        self.start()
        return self

    def __exit__(self, *exc: Any) -> None:
        self.close()

    # ------------------------------------------------------------------ 内部 IO

    def _pump_stdout(self, proc: subprocess.Popen) -> None:
        """把子进程 stdout 一行行塞进队列。进程退出就投一个 None 当结束信号。"""
        try:
            assert proc.stdout is not None
            for line in proc.stdout:
                self._out.put(line)
        except Exception:  # noqa: BLE001
            pass
        finally:
            self._out.put("")

    def _pump_stderr(self, proc: subprocess.Popen) -> None:
        """必须持续读，否则 64KB 管道写满后 node 会卡死。只留最后几十行当错误上下文。"""
        try:
            assert proc.stderr is not None
            for line in proc.stderr:
                line = line.rstrip("\n")
                if not line:
                    continue
                self._stderr_tail.append(line)
                if len(self._stderr_tail) > 50:
                    del self._stderr_tail[: -50]
        except Exception:  # noqa: BLE001
            pass

    def _request(self, payload: Dict[str, Any], timeout: float) -> Dict[str, Any]:
        proc = self._proc
        if proc is None or proc.poll() is not None:
            raise SignerError("签名进程已退出")

        assert proc.stdin is not None
        try:
            proc.stdin.write(json.dumps(payload, ensure_ascii=False) + "\n")
            proc.stdin.flush()
        except (BrokenPipeError, OSError) as exc:
            raise SignerError(f"写入签名进程失败：{exc}") from exc

        deadline = time.time() + timeout
        while True:
            remaining = deadline - time.time()
            if remaining <= 0:
                raise SignerError(
                    "签名进程超时。" + ("\nnode stderr:\n" + "\n".join(self._stderr_tail[-10:])
                                        if self._stderr_tail else "")
                )
            try:
                line = self._out.get(timeout=remaining)
            except queue.Empty:
                continue
            if line == "":
                raise SignerError(
                    "签名进程意外退出。"
                    + ("\nnode stderr:\n" + "\n".join(self._stderr_tail[-10:])
                       if self._stderr_tail else "")
                )
            line = line.strip()
            if not line:
                continue
            try:
                return json.loads(line)
            except json.JSONDecodeError:
                # 协议行以外的内容直接忽略（防御性：万一 BDMS 又往 stdout 打东西）
                continue

    # ------------------------------------------------------------------ 对外

    def sign(self, url: str, uifid: str = "") -> str:
        """生成 a_bogus。url **不要**带 a_bogus 参数。"""
        with self._lock:
            for attempt in (1, 2):
                try:
                    if self._proc is None or self._proc.poll() is not None:
                        self.start()
                    resp = self._request({"url": url, "uifid": uifid}, self.timeout)
                except SignerError as exc:
                    if attempt == 2:
                        raise
                    log.warning(f"签名进程异常，重启一次：{exc}")
                    self.close()
                    continue

                if resp.get("ok"):
                    return str(resp["a_bogus"])
                raise SignerError(f"签名失败：{resp.get('error')}")
        raise SignerError("签名失败：未知原因")  # pragma: no cover


#: 进程级单例。抓取线程和 GUI 共用同一个 node 进程，避免开一堆子进程。
_signer: Optional[AbogusSigner] = None
_signer_lock = threading.Lock()


def get_signer() -> AbogusSigner:
    global _signer
    with _signer_lock:
        if _signer is None:
            _signer = AbogusSigner()
            _signer.start()
            atexit.register(_signer.close)
        return _signer


def sign(url: str, uifid: str = "") -> str:
    """语法糖：``from core.signer import sign``。首次调用会拉起 node。"""
    return get_signer().sign(url, uifid)
