"""文件导入预览的自检：真开弹窗、真勾行、真换列、真点确定。

跑法：python tools/file_preview_check.py
"""

from __future__ import annotations

import csv
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from gui.app import DouyinApp  # noqa: E402
from gui.pages.file_preview import PreviewDialog  # noqa: E402


def build_csv(path: Path) -> Path:
    rows = [["序号", "标题", "视频链接", "点赞"]]
    for index in range(1, 9):
        rows.append([
            str(index), f"演示视频 {index}",
            f"https://www.douyin.com/video/76993353673836167{index:02d}",
            str(index * 10),
        ])
    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        csv.writer(handle).writerows(rows)
    return path


def main() -> int:
    app = DouyinApp()
    app.update()
    app.geometry("1320x860+60+40")
    app.update()

    tmp = Path(tempfile.mkdtemp(prefix="preview_"))
    path = build_csv(tmp / "演示清单.csv")

    dialog = PreviewDialog(app, path)
    app.update()
    time.sleep(0.2)
    app.update()

    assert len(dialog.rows) == 8, len(dialog.rows)
    assert dialog.column_var.get() == "视频链接", dialog.column_var.get()
    assert len(dialog.selected) == 8
    print(f"读表：{len(dialog.rows)} 行 · 自动认出链接列「{dialog.column_var.get()}」")

    # 取消勾选两行
    dialog.selected.discard(0)
    dialog.selected.discard(3)
    dialog._refresh()
    app.update()
    print(f"取消勾选后：已选 {len(dialog.selected)} 行")

    # 换成标题列：这一列认不出 ID，确定应被拦下
    dialog.column_box.current(1)
    dialog._on_column_change()
    app.update()
    dialog._confirm()
    assert dialog.result is None, "标题列不该能通过"
    print("换到「标题」列被正确拦下：", dialog.hint.cget("text")[:30])

    # 换回链接列再确定
    dialog.column_box.current(2)
    dialog._on_column_change()
    app.update()
    dialog._confirm()
    assert dialog.result is not None
    assert dialog.result.ids == [
        f"76993353673836167{index:02d}" for index in (2, 3, 5, 6, 7, 8)
    ], dialog.result.ids
    print(f"确定后拿到 {len(dialog.result.ids)} 条：{dialog.result.ids[0]} …")

    # 截图（弹窗已经销毁，重开一次只为拍照）
    dialog2 = PreviewDialog(app, path)
    app.update()
    time.sleep(0.3)
    app.update()

    out = ROOT / "docs" / "shot_file_preview.png"
    from PIL import ImageGrab

    x, y = dialog2.winfo_rootx(), dialog2.winfo_rooty()
    ImageGrab.grab(bbox=(x - 8, y - 32, x + dialog2.winfo_width() + 8,
                          y + dialog2.winfo_height() + 8)).save(out)
    print("截图：", out)
    dialog2._cancel()
    app.destroy()
    print("✅ 文件导入预览自检通过")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
