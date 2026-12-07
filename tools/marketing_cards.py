"""把演示截图排成小红书 3:4 功能图（1080x1440），产物在 marketing/xhs/。"""

from __future__ import annotations

import os
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont, ImageOps

ROOT = Path(__file__).resolve().parents[1]
RAW = ROOT / "marketing" / "raw"
OUT = ROOT / "marketing" / "xhs"
OUT.mkdir(parents=True, exist_ok=True)

W, H = 1080, 1440
M = 72
RED = (255, 45, 85)
WHITE = (245, 247, 250)
GRAY = (166, 174, 188)
DIM = (110, 119, 134)
CARD = (20, 25, 34)
CARD2 = (26, 32, 43)
LINE = (42, 50, 64)
BG_TOP = (10, 13, 19)
BG_BOTTOM = (18, 23, 32)

FONT_BOLD = r"C:\Windows\Fonts\msyhbd.ttc"
FONT_REG = r"C:\Windows\Fonts\msyh.ttc"


def font(size: int, bold: bool = False) -> ImageFont.FreeTypeFont:
    return ImageFont.truetype(FONT_BOLD if bold else FONT_REG, size)


def fill_bg() -> Image.Image:
    img = Image.new("RGB", (W, H), BG_TOP)
    d = ImageDraw.Draw(img)
    for y in range(H):
        t = y / (H - 1)
        c = tuple(int(BG_TOP[i] * (1 - t) + BG_BOTTOM[i] * t) for i in range(3))
        d.line([(0, y), (W, y)], fill=c)
    # 右上角红色氛围
    glow = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    gd = ImageDraw.Draw(glow)
    gd.ellipse([W - 360, -260, W + 220, 320], fill=(255, 45, 85, 34))
    glow = glow.filter(ImageFilter.GaussianBlur(80))
    img = Image.alpha_composite(img.convert("RGBA"), glow)
    # 细网格
    grid = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    gd = ImageDraw.Draw(grid)
    for x in range(0, W, 60):
        gd.line([(x, 0), (x, H)], fill=(255, 255, 255, 5))
    for y in range(0, H, 60):
        gd.line([(0, y), (W, y)], fill=(255, 255, 255, 5))
    return Image.alpha_composite(img, grid).convert("RGB")


def badge(d: ImageDraw.ImageDraw, text: str, x: int = M, y: int = 64) -> None:
    f = font(23, True)
    tw = d.textlength(text, font=f)
    w = int(tw + 44)
    d.rounded_rectangle([x, y, x + w, y + 48], radius=24, fill=RED)
    d.text((x + 22, y + 10), text, font=f, fill=(255, 255, 255))


def wrap(d: ImageDraw.ImageDraw, text: str, f, max_w: int) -> list[str]:
    lines, line = [], ""
    for ch in text:
        if d.textlength(line + ch, font=f) <= max_w:
            line += ch
        else:
            lines.append(line)
            line = ch
    if line:
        lines.append(line)
    return lines


def para(d, xy, text, f, fill, max_w, gap=12):
    x, y = xy
    for line in wrap(d, text, f, max_w):
        d.text((x, y), line, font=f, fill=fill)
        y += f.size + gap
    return y


def rounded(img: Image.Image, radius: int) -> Image.Image:
    img = img.convert("RGBA")
    mask = Image.new("L", img.size, 0)
    ImageDraw.Draw(mask).rounded_rectangle([0, 0, img.size[0], img.size[1]], radius=radius, fill=255)
    out = Image.new("RGBA", img.size, (0, 0, 0, 0))
    out.paste(img, (0, 0), mask)
    return out


def screenshot_block(base: Image.Image, src_path: Path, *, crop_bottom: int = 0,
                     top: int = 356, height: int = 620) -> None:
    src = Image.open(src_path).convert("RGB")
    if crop_bottom:
        src = src.crop((0, 0, src.width, max(1, src.height - crop_bottom)))
    box_w, box_h = 960, height
    x, y = (W - box_w) // 2, top

    shadow = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    sd = ImageDraw.Draw(shadow)
    sd.rounded_rectangle([x + 10, y + 18, x + box_w + 10, y + box_h + 18], radius=30, fill=(0, 0, 0, 130))
    base.alpha_composite(shadow.filter(ImageFilter.GaussianBlur(18)))

    d = ImageDraw.Draw(base)
    d.rounded_rectangle([x, y, x + box_w, y + box_h], radius=30, fill=(12, 16, 23), outline=LINE, width=2)
    inner = ImageOps.contain(src, (box_w - 24, box_h - 24), Image.LANCZOS)
    inner = rounded(inner, 20)
    ix = x + (box_w - inner.width) // 2
    iy = y + (box_h - inner.height) // 2
    base.alpha_composite(inner, (ix, iy))


def footer(d: ImageDraw.ImageDraw, right: str = "Windows 10/11 64 位") -> None:
    d.line([(M, 1328), (W - M, 1328)], fill=LINE, width=2)
    d.text((M, 1352), right, font=font(23), fill=DIM)
    tw = d.textlength("解压即用", font=font(23, True))
    d.text((W - M - tw, 1352), "解压即用", font=font(23, True), fill=RED)


def cover() -> None:
    img = fill_bg().convert("RGBA")
    d = ImageDraw.Draw(img)
    badge(d, "抖音运营 · 对标数据")

    d.text((M, 150), "做对标账号", font=font(84, True), fill=WHITE)
    d.text((M, 248), "最累的不是拍视频", font=font(70, True), fill=WHITE)
    d.text((M, 336), "是扒数据", font=font(96, True), fill=RED)

    d.text((M, 480), "一条链接，把作品数据扒成表", font=font(36, True), fill=WHITE)
    d.text((M, 540), "标题 · 点赞 · 时长 · 链接 · 评论", font=font(26), fill=GRAY)
    d.text((M, 596), "Windows 解压即用，不用装环境", font=font(25), fill=DIM)

    chip_data = [
        ("01", "博主作品", "批量整理成表"),
        ("02", "关键词搜索", "直接建选题库"),
        ("03", "评论整理", "看用户真实反馈"),
        ("04", "视频下载", "需要拆的存本地"),
        ("05", "音频转写", "离线视频转文字"),
        ("06", "要点问答", "对材料直接提问"),
    ]
    cw, ch = 452, 116
    for i, (num, title, desc) in enumerate(chip_data):
        col, row = i % 2, i // 2
        x = M + col * (cw + 24)
        y = 680 + row * (ch + 18)
        d.rounded_rectangle([x, y, x + cw, y + ch], radius=22, fill=CARD, outline=LINE, width=2)
        d.ellipse([x + 20, y + 25, x + 66, y + 71], fill=RED)
        d.text((x + 32, y + 31), num, font=font(20, True), fill=WHITE)
        d.text((x + 82, y + 20), title, font=font(31, True), fill=WHITE)
        d.text((x + 82, y + 64), desc, font=font(22), fill=GRAY)

    d.text((M, 1218), "个人授权 · 一台电脑", font=font(25), fill=DIM)
    footer(d)
    img.convert("RGB").save(OUT / "00-封面.png", quality=95)


def overview() -> None:
    img = fill_bg().convert("RGBA")
    d = ImageDraw.Draw(img)
    badge(d, "功能总览")
    d.text((M, 150), "6 个功能", font=font(76, True), fill=WHITE)
    d.text((M, 240), "串成一条工作流", font=font(76, True), fill=WHITE)
    d.text((M, 350), "从找账号、拆作品，到转写和提问", font=font(30), fill=GRAY)

    rows = [
        ("01", "博主作品", "主页 / 抖音号 / 昵称识别，作品批量成表"),
        ("02", "关键词搜索", "按词找作品，结果直接进表"),
        ("03", "评论整理", "评论、点赞、IP、时间、评论人一起看"),
        ("04", "视频下载", "需要慢慢拆的视频存到本地"),
        ("05", "音频转写", "内置离线模型，视频 / 音频转文字"),
        ("06", "要点问答", "转写稿提炼要点，也能直接提问"),
    ]
    y = 440
    for num, title, desc in rows:
        d.rounded_rectangle([M, y, W - M, y + 120], radius=20, fill=CARD, outline=LINE, width=2)
        d.text((M + 24, y + 30), num, font=font(34, True), fill=RED)
        d.text((M + 90, y + 20), title, font=font(35, True), fill=WHITE)
        d.text((M + 90, y + 68), desc, font=font(23), fill=GRAY)
        y += 134

    d.text((M, 1268), "所有数据都在本地 data\\ 下", font=font(24), fill=DIM)
    footer(d)
    img.convert("RGB").save(OUT / "01-功能总览.png", quality=95)


def feature(name: str, index: str, title1: str, title2: str, subtitle: str,
            image: Path, bullets: list[str], crop_bottom: int = 90) -> None:
    img = fill_bg().convert("RGBA")
    d = ImageDraw.Draw(img)
    badge(d, f"功能 {index} / 06")
    d.text((M, 142), title1, font=font(58, True), fill=WHITE)
    if title2:
        d.text((M, 212), title2, font=font(58, True), fill=WHITE)
        sub_y = 296
    else:
        sub_y = 220
    d.text((M, sub_y), subtitle, font=font(28), fill=GRAY)

    screenshot_block(img, image, crop_bottom=crop_bottom, top=356, height=620)
    d = ImageDraw.Draw(img)

    y = 1035
    for text in bullets:
        d.ellipse([M + 2, y + 12, M + 14, y + 24], fill=RED)
        d.text((M + 32, y), text, font=font(30), fill=(214, 220, 230))
        y += 68

    d.text((M, 1290), "界面演示 · 数据为示例", font=font(18), fill=(88, 96, 110))
    footer(d)
    img.convert("RGB").save(OUT / name, quality=95)


def main() -> int:
    cover()
    overview()
    feature(
        "02-博主作品.png", "01", "一个账号的作品", "批量整理成表",
        "标题、点赞、时长、链接，一次导出",
        RAW / "blogger.png",
        ["输入主页链接 / 抖音号即可识别", "作品列表直接导出 CSV", "看中的还能继续下载、抓评论"],
        crop_bottom=0,
    )
    feature(
        "03-关键词搜索.png", "02", "按关键词找作品", "顺手建选题库",
        "搜完直接进表格，不用手工复制",
        RAW / "search.png",
        ["综合 / 视频两种结果", "支持筛选、去重、导出", "结果可以继续拆评论和转写"],
        crop_bottom=0,
    )
    feature(
        "04-评论整理.png", "03", "评论区就是", "最好的选题库",
        "评论内容、点赞、IP、时间和评论人",
        RAW / "comment.png",
        ["单条链接、批量清单都能抓", "评论人资料可选补充", "导出的表直接拿去做用户研究"],
        crop_bottom=0,
    )
    feature(
        "05-视频下载.png", "04", "需要拆的视频", "存到本地",
        "粘贴链接就能下，批量清单也行",
        RAW / "download.png",
        ["单条链接 / mp4 直链 / 批量文件", "下载完成直接打开文件夹", "适合慢慢拆解、做逐帧笔记"],
        crop_bottom=0,
    )
    feature(
        "06-音频转写.png", "05", "视频丢进去", "转成可搜的文字",
        "内置离线模型，长视频也能转",
        ROOT / "docs" / "shot_transcribe_points.png",
        ["视频 / 音频 / 本地文件都支持", "自动提炼要点，先看结论", "转写结果可导出、可复制"],
        crop_bottom=0,
    )
    feature(
        "07-要点问答.png", "06", "对转写材料", "直接提问",
        "回答带引用编号，点开能回到原视频",
        ROOT / "docs" / "shot_chat_answer.png",
        ["不用来回翻几十分钟视频", "引用可跳转，核对原文", "支持 Markdown，复制不丢格式"],
        crop_bottom=0,
    )
    print("输出：", OUT)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())


