# -*- coding: utf-8 -*-
"""生成《抖音外贸账号主题要点提炼》Word 文档。

要点严格取自标题文案（不额外引申），每条对应一条或一组同名作品。
数据来源：data/exports/**/*.csv（2 个账号，103 条作品）
输出：data/exports/抖音外贸账号主题要点提炼.docx
"""

import os

from docx import Document
from docx.enum.table import WD_TABLE_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Cm, Pt, RGBColor

OUT = r"D:\sd14\DouYin_Video\data\exports\抖音外贸账号主题要点提炼.docx"

INK = RGBColor(0x1A, 0x1A, 0x1A)
ACCENT = RGBColor(0x1F, 0x4E, 0x79)
MUTED = RGBColor(0x59, 0x59, 0x59)
BODY_FONT = "宋体"
HEAD_FONT = "微软雅黑"


# ---------------------------------------------------------------- 样式工具

def set_run_font(run, name=BODY_FONT, size=None, bold=None, color=None):
    run.font.name = name
    run._element.rPr.rFonts.set(qn("w:eastAsia"), name)
    if size is not None:
        run.font.size = Pt(size)
    if bold is not None:
        run.font.bold = bold
    if color is not None:
        run.font.color.rgb = color


def style_font(style, name, size, bold=False, color=INK):
    style.font.name = name
    style.font.size = Pt(size)
    style.font.bold = bold
    style.font.color.rgb = color
    rpr = style.element.get_or_add_rPr()
    rfonts = rpr.find(qn("w:rFonts"))
    if rfonts is None:
        rfonts = OxmlElement("w:rFonts")
        rpr.append(rfonts)
    rfonts.set(qn("w:eastAsia"), name)
    rfonts.set(qn("w:ascii"), name)
    rfonts.set(qn("w:hAnsi"), name)


def shade(cell, hex_fill):
    shd = OxmlElement("w:shd")
    shd.set(qn("w:val"), "clear")
    shd.set(qn("w:color"), "auto")
    shd.set(qn("w:fill"), hex_fill)
    cell._tc.get_or_add_tcPr().append(shd)


def para_border_bottom(paragraph, color="BFBFBF", size=6):
    ppr = paragraph._p.get_or_add_pPr()
    borders = OxmlElement("w:pBdr")
    bottom = OxmlElement("w:bottom")
    bottom.set(qn("w:val"), "single")
    bottom.set(qn("w:sz"), str(size))
    bottom.set(qn("w:space"), "4")
    bottom.set(qn("w:color"), color)
    borders.append(bottom)
    ppr.append(borders)


def _add_field(paragraph, code):
    run = paragraph.add_run()
    set_run_font(run, BODY_FONT, 9, color=MUTED)
    b = OxmlElement("w:fldChar")
    b.set(qn("w:fldCharType"), "begin")
    i = OxmlElement("w:instrText")
    i.set(qn("xml:space"), "preserve")
    i.text = f" {code} "
    s = OxmlElement("w:fldChar")
    s.set(qn("w:fldCharType"), "separate")
    e = OxmlElement("w:fldChar")
    e.set(qn("w:fldCharType"), "end")
    for node in (b, i, s, e):
        run._r.append(node)


# ---------------------------------------------------------------- 内容组件

def body(doc, text, size=10.5, bold=False, color=INK, indent=True, after=6):
    p = doc.add_paragraph()
    p.paragraph_format.space_after = Pt(after)
    p.paragraph_format.first_line_indent = Cm(0.74) if indent else Cm(0)
    r = p.add_run(text)
    set_run_font(r, BODY_FONT, size, bold, color)
    return p


def lead(doc, label, text):
    p = doc.add_paragraph()
    p.paragraph_format.space_after = Pt(6)
    p.paragraph_format.keep_with_next = True
    r = p.add_run(label)
    set_run_font(r, HEAD_FONT, 9.5, True, ACCENT)
    r = p.add_run(text)
    set_run_font(r, BODY_FONT, 10, False, MUTED)
    return p


def bullet(doc, text):
    p = doc.add_paragraph()
    p.paragraph_format.left_indent = Cm(0.9)
    p.paragraph_format.first_line_indent = Cm(-0.45)
    p.paragraph_format.space_after = Pt(3)
    r = p.add_run("· ")
    set_run_font(r, BODY_FONT, 10.5, True, ACCENT)
    r = p.add_run(text)
    set_run_font(r, BODY_FONT, 10.5, False, INK)


def numbered(doc, items, start=1):
    for i, text in enumerate(items, start):
        p = doc.add_paragraph()
        p.paragraph_format.left_indent = Cm(0.95)
        p.paragraph_format.first_line_indent = Cm(-0.95)
        p.paragraph_format.space_after = Pt(4)
        r = p.add_run(f"{i}. ")
        set_run_font(r, BODY_FONT, 10.5, True, ACCENT)
        r = p.add_run(text)
        set_run_font(r, BODY_FONT, 10.5, False, INK)


def fix_table_layout(t, widths):
    """让 Word / LibreOffice 都按给定列宽渲染（固定布局 + tblGrid + 单元格宽度）。"""
    tbl = t._tbl
    tblPr = tbl.tblPr

    layout = OxmlElement("w:tblLayout")
    layout.set(qn("w:type"), "fixed")
    tblPr.append(layout)

    tblW = OxmlElement("w:tblW")
    tblW.set(qn("w:type"), "dxa")
    tblW.set(qn("w:w"), str(int(sum(widths) * 567)))
    tblPr.append(tblW)

    for i, w in enumerate(widths):
        t.columns[i].width = Cm(w)

    first_tr = t.rows[0]._tr
    trPr0 = first_tr.get_or_add_trPr()
    tblHeader = OxmlElement("w:tblHeader")
    trPr0.append(tblHeader)

    for row in t.rows:
        trPr = row._tr.get_or_add_trPr()
        cant = OxmlElement("w:cantSplit")
        trPr.append(cant)
        for i, w in enumerate(widths):
            row.cells[i].width = Cm(w)


def table(doc, header, rows, widths, font_size=9, aligns=None):
    t = doc.add_table(rows=1, cols=len(header))
    t.style = "Table Grid"
    t.alignment = WD_TABLE_ALIGNMENT.CENTER
    t.autofit = False

    for i, text in enumerate(header):
        cell = t.rows[0].cells[i]
        cell.text = ""
        p = cell.paragraphs[0]
        p.alignment = WD_ALIGN_PARAGRAPH.CENTER
        p.paragraph_format.space_before = Pt(1.5)
        p.paragraph_format.space_after = Pt(1.5)
        p.paragraph_format.line_spacing = 1.1
        r = p.add_run(text)
        set_run_font(r, HEAD_FONT, font_size, True, RGBColor(0xFF, 0xFF, 0xFF))
        shade(cell, "1F4E79")

    for row in rows:
        cells = t.add_row().cells
        for i, text in enumerate(row):
            cells[i].text = ""
            p = cells[i].paragraphs[0]
            p.paragraph_format.space_before = Pt(1.5)
            p.paragraph_format.space_after = Pt(1.5)
            p.paragraph_format.line_spacing = 1.15
            keep = bool(aligns and aligns[i] == "l")
            p.alignment = WD_ALIGN_PARAGRAPH.LEFT if keep else WD_ALIGN_PARAGRAPH.CENTER
            r = p.add_run(text)
            set_run_font(r, BODY_FONT, font_size, False, INK)

    fix_table_layout(t, widths)
    return t


# ---------------------------------------------------------------- 数据（要点取自标题）

DATA_A = {
    "name": "天天正在做外贸",
    "tagline": "实操派：标题几乎都是「我遇到什么客户问题 + 我怎么解」。",
    "overview": [
        ["条数", "51 条", "时间跨度", "2026-08-05 至 11-30"],
        ["中位点赞", "915", "总点赞", "108,275"],
        ["收藏率", "67.0%", "转发率", "18.6%"],
        ["时长中位", "163 秒", "置顶作品", "3 条"],
    ],
    "sections": [
        {
            "title": "客户开发与获客",
            "position": "标题结构最统一的一组：0 成本 / 免费 / 邪修 + 具体渠道。",
            "points": [
                ("0 成本开发客户，方式比较「邪修」（系列 1.0）", "26,178"),
                ("0 成本开发客户，「邪修」方式 2.0", "6,408"),
                ("五种免费开发客户的方式", "1,699"),
                ("0 成本查海关数据：官方数据最好用、最真实", "2,035"),
                ("订单案例：8 月靠社媒开发的大客户", "14,834"),
                ("订单案例：9 月靠当地电商网站开发的客户", "2,822"),
                ("客户背调的总结", "2,293"),
                ("产品端背调：用豆包就能做（保姆级）", "1,864"),
                ("高效开发客户，不谈邪修、谈正经最常用的方法", "599"),
                ("海外伙伴如何寻找客源：两个成功案例", "243"),
           ],
        },
        {
            "title": "社媒与内容运营",
            "position": "把社媒当渠道看，标题多为「经验 + 判断」，不是教程。",
            "points": [
                ("社媒素材哪里来？发什么内容、怎么发", "1,791"),
                ("浅聊社媒：社媒偏 C 端、投流客户不精准，只做不定时更新", "253"),
                ("社媒播放量 173 万全部搞砸的教训", "1,938"),
           ],
        },
        {
            "title": "AI 工具落地",
            "position": "统一句式：「用豆包工作做 ××，保姆级教程」。",
            "points": [
                ("用豆包工作做报价单（保姆级教程）", "7,251"),
                ("用豆包工作做市场调研", "2,277"),
                ("用豆包工作做产品端背调", "1,864"),
                ("用豆包工作做形式发票 PI", "1,294"),
                ("十几分钟筛选 3,000 多个广交会采购商", "1,062"),
                ("用豆包 agent 快速做产品图册", "605"),
                ("给客户好看的图，提高自己的不可替代性", "983"),
                ("一句英语不会，也能给客户拍英文视频（中→多语言）", "607"),
                ("客户发语音和视频也能自动翻译", "531"),
                ("翻译插件，外贸必备", "407"),
            ],
        },
        {
            "title": "报价与成交推进",
            "position": "标题大多是客户的一句话，再给应对。",
            "points": [
                ("让 90% 老外都说 Perfect 的报价逻辑", "2,834"),
                ("客户比价，咱们不慌", "508"),
                ("新客户从破冰到下单全过程", "923"),
                ("客户说要下单但一直没付款：原因复盘与破局", "617"),
                ("怎么让客户心甘情愿付款：本质是解决信任", "528"),
                ("客户已读不回怎么办", "1,495"),
                ("被客户抛弃了，客户说从别人那买了", "1,412"),
                ("客户想要免费的样品怎么办", "262"),
            ],
        },
        {
            "title": "收款与风控",
            "position": "条数少，但都是「怕亏钱」这一类真实焦虑。",
            "points": [
                ("外贸怎么收款以及避坑指南", "915"),
                ("做外贸害怕被退款不敢开始", "152"),
                ("0 成本创业：新外贸模式最关心的 3 个问题（找伙伴 / 被替代 / 垫钱）", "677"),
            ],
        },
        {
            "title": "交付、服务与单证",
            "position": "成交之后那一段：怎么发货、做什么服务、出什么单据。",
            "points": [
                ("怎么把货发到客户手上：几种常用贸易术语", "699"),
                ("外贸中的服务有哪些：总之眼里要有活", "1,097"),
                ("大家担心的售后，其实没这么可怕", "311"),
            ],
        },
        {
            "title": "工厂与供应链",
            "position": "贸易商视角的身份问题：不是工厂，怎么让客户信。",
            "points": [
                ("客户说要来工厂参观怎么办", "1,030"),
                ("客户说：我觉得你不是工厂", "950"),
                ("工厂翘客户怎么预防：无法完全预防，只能提高不可替代性", "473"),
                ("新手做外贸该怎么找供应商", "262"),
            ],
        },
        {
            "title": "新手起步与 SOHO",
            "position": "入口型内容，标题多用「要准备什么 / 该选什么」。",
            "points": [
                ("新手做外贸要准备什么", "4,293"),
                ("外贸 SOHO 到底要注册什么主体：一次说清几种主体", "619"),
                ("新手怎么选品：三条思路", "283"),
                ("不会外语可以做外贸吗？当然可以", "445"),
                ("为什么建议多开发亚洲市场，特别是一带一路国家", "699"),
                ("一个让我月入过万的伙伴，我只为他做了这 4 件事", "1,150"),
                ("外贸 0-1 全链路流程 SOP", "825"),
                ("0 成本创业：新外贸模式三问", "677"),
            ],
        },
        {
            "title": "个人成长与收入",
            "position": "情绪内容，但绑定「收入数字」才有效。",
            "points": [
                ("普通人裸辞后如何实现半年收入 20 万", "5,466"),
                ("2017-2025，时间赋予我平静（Be water）", "327"),
            ],
        },
    ],
}

DATA_B = {
    "name": "旺崽儿 社媒获客",
    "tagline": "系统派：标题像课程目录——全流程、X 个步骤、X 张单证、别踩坑。",
    "overview": [
        ["条数", "52 条", "时间跨度", "2026-07-18 至 12-01"],
        ["中位点赞", "260", "总点赞", "112,139"],
        ["收藏率", "73.9%", "转发率", "26.9%"],
        ["时长中位", "208 秒", "置顶作品", "无"],
    ],
    "sections": [
        {
            "title": "外贸认知与全流程总纲",
            "position": "先用「全流程」建立结构感，再用「得罪人的判断」破圈。",
            "points": [
                ("如果从零开始做外贸，我会怎么做", "19,334"),
                ("很多人纠结做外贸还是跨境电商，我说点得罪人的", "21,549"),
                ("从产品、市场、获客…到售后复购，整整 17 步环环相扣", "7,315"),
                ("外贸的底层逻辑，远不止报价接单", "76"),
                ("全世界都在找中国的产品", "137"),
                ("外贸最赚钱的十个产品", "396"),
                ("做外贸最不能碰的五个行业", "178"),
                ("外贸没经验？那就简单粗暴地开始", "263"),
                ("标题只写「#外贸干货」、没有信息点（反面案例）", "224"),
            ],
        },
        {
            "title": "获客方法论",
            "position": "核心主张只有一句：客户是从存量里「撬」出来的。",
            "points": [
                ("外贸开发客户，就一个字：撬", "2,991"),
                ("六个步骤：Facebook 外贸获客的完整流程", "256"),
                ("外贸小白 7 天验证产品和市场的方法", "276"),
                ("用社媒做外贸常用的平台", "192"),
                ("询盘很简单，成交才是关键", "178"),
            ],
        },
        {
            "title": "Facebook 与社媒平台",
            "position": "账号最鲜明的观点：B 端出海，Facebook 是默认答案。",
            "points": [
                ("外贸一定要做 Facebook", "9,903"),
                ("社媒外贸一定首选 Facebook", "4,736"),
                ("社媒外贸 Facebook B 端客户投放技巧", "4,749"),
                ("很多人问 TOB 平台能不能做，我更推荐独立站", "202"),
                ("独立站出海的优势和注意事项", "702"),
                ("社媒来的客户很容易把销冠干离职", "207"),
                ("你给老外客户打 100 万，换做是你你敢吗", "9,036"),
            ],
        },
        {
            "title": "报价与条款",
            "position": "把报价拆成「术语 + 费用 + 责任」三件事。",
            "points": [
                ("EXW、FOB、CFR、CIF、DDP 怎么算：整柜拼柜、海运费、目的港费用一次讲透", "4,494"),
                ("新手报价最容易踩的坑，不是价格，是条款（费用谁负责，一张图列全）", "128"),
                ("客户一上来就要目录、要报价，你到底发不发", "227"),
                ("客户问完价就没影了咋办：7 个聊单方法", "313"),
                ("做外贸怎么和各国客户聊到一块", "134"),
            ],
        },
        {
            "title": "收款与高危订单",
            "position": "守住回款底线——标题直接点名三类危险客户。",
            "points": [
                ("别被大单迷惑：只愿付 10% 定金、许诺每月返柜的客户要警惕（3 种高危订单）", "1,474"),
                ("老客户要求先发货后付款，我差点上当：货到手再砍价", "534"),
                ("做外贸的正规收款渠道，以及要注意的坑", "336"),
               ("非洲：卖什么、卖给谁、钱怎么收", "217"),
            ],
        },
        {
            "title": "单证与交付",
            "position": "工具书式内容，收藏率最高的那一类。",
            "points": [
                ("外贸全流程中 9 张单证的作用和坑", "208"),
                ("装箱单到底怎么填、唛头又是什么", "166"),
                ("外贸的专业术语详解", "153"),
                ("外贸成交只是开始，交付才是能力", "68"),
                ("百万美金订单到手，接下来该干什么", "925"),
            ],
        },
        {
            "title": "新手入门与选品",
            "position": "用反常识抢注意力：先否定「选品」这个前提。",
            "points": [
                ("一个人干外贸 SOHO，选品根本不重要，跑通闭环才重要", "877"),
                ("做外贸为啥要选品啊？这个问题本身就错了", "199"),
                ("外贸到底怎么入门：新手必过的五道坎", "661"),
                ("把做外贸从「想」到「干」的全过程拆开讲", "502"),
                ("新手做外贸记住这八句话", "202"),
                ("义乌是最适合新手做外贸的地方", "174"),
                ("你做的产品选对国家了吗", "143"),
            ],
        },
        {
            "title": "工厂出海与代采",
            "position": "面向工厂老板：点赞低、转发率高（40%），是「转给老板看」的内容。",
            "points": [
                ("采购代理（代采）的完整流程：客户从哪来、怎么筛真买家、服务费加几个点", "9,005"),
                ("工厂为什么不自己做外贸，让外贸公司赚一笔", "292"),
                ("工厂为什么干不过外贸公司", "286"),
                ("更大规模地走出海外，工厂出海一定是大趋势", "211"),
                ("客户要视频看厂，我们需要做什么", "173"),
            ],
        },
        {
            "title": "AI 工具与效率",
            "position": "清单型内容——收藏率全样本第一。",
            "points": [
                ("做外贸一定离不开的几个软件", "6,348"),
                ("AI 作图：一句话出一套完整的境外产品图", "219"),
                ("做外贸合理运用 AI 工具降本增效", "66"),
            ],
        },
        {
            "title": "个人成长与感悟",
            "position": "这组最弱：用户来找方法，不是来找共鸣。",
            "points": [
                ("做外贸不会自动让你有钱，但它能拆掉你收入的天花板", "408"),
               ("外贸做久了，人真的是会被彻底重塑", "96"),
            ],
        },
    ],
}


# ---------------------------------------------------------------- 版式

def cover(doc):
    for _ in range(7):
        doc.add_paragraph()

    p = doc.add_paragraph()
    p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    r = p.add_run("抖音外贸账号")
    set_run_font(r, HEAD_FONT, 26, True, ACCENT)

    p = doc.add_paragraph()
    p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    r = p.add_run("标题主题与要点")
    set_run_font(r, HEAD_FONT, 26, True, ACCENT)
    p.paragraph_format.space_after = Pt(16)

    p = doc.add_paragraph()
    p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    r = p.add_run("天天正在做外贸　｜　旺崽儿 社媒获客")
    set_run_font(r, HEAD_FONT, 13, False, MUTED)
    p.paragraph_format.space_after = Pt(10)
    para_border_bottom(p)

    for _ in range(2):
        doc.add_paragraph()

    for k, v in [
        ("样本", "103 条作品（51 + 52）"),
        ("时间", "2026-07-18 至 2026-12-01"),
        ("来源", "data/exports/**/*.csv（抓取于 2026-12-02）"),
        ("口径", "要点取自标题文案，未做语音转录"),
    ]:
        p = doc.add_paragraph()
        p.alignment = WD_ALIGN_PARAGRAPH.CENTER
        r = p.add_run(f"{k}：")
        set_run_font(r, HEAD_FONT, 10.5, True, MUTED)
        r = p.add_run(v)
        set_run_font(r, BODY_FONT, 10.5, False, INK)


def intro(doc):
    doc.add_heading("一、说明", level=1)

    doc.add_heading("1.1 怎么读这份文档", level=2)
    body(doc, "两个账号共 103 条作品，按标题归入 9 至 10 个主题。每个主题给出：")
    bullet(doc, "主题定位——这组标题的共同句式；")
    bullet(doc, "要点表——把该主题下每条标题压缩成一句「它在说什么」，右侧附点赞数；")
    bullet(doc, "要点全部来自标题原文，不做内容延伸，因此可以直接当选题清单用。")
    body(doc, "最后一部分是两个账号的主题对照与速查表。")

    doc.add_heading("1.2 数据说明", level=2)
    table(doc, ["项目", "情况"], [
        ["样本", "2 个账号 103 条，无重复 ID"],
        ["可用字段", "标题、发布时间、时长、点赞、评论、收藏、转发、置顶"],
        ["缺失字段", "播放数全部为空（作者未公开），故不做播放转化分析"],
        ["主题划分", "按标题关键词 + 话题标签归类，一条作品只归一个主主题"],
        ["排序方式", "每个主题内按点赞数从高到低"],
    ], widths=[3.0, 12.6], aligns=["c", "l"])

    doc.add_heading("1.3 标题层面的三个规律", level=2)
    numbered(doc, [
        "「0 成本 / 免费 / 邪修」类标题中位点赞 4,222 至 6,408，是全部样本中位（599）的 7 至 10 倍。",
        "「全流程 / X 个步骤 / X 张单证」类标题点赞不一定高，但收藏率普遍超过 90%，是用来被保存的。",
        "「新手 / 小白 / 工厂」类身份标签反而是弱词，中位点赞只有基准的 0.5 至 0.8 倍。",
    ])


def account_block(doc, data, chapter_no):
    doc.add_heading(f"{chapter_no}、{data['name']}", level=1)
    lead(doc, f"{len(data['sections'])} 个主题　｜　", data["tagline"])
    table(doc, ["项目", "数值", "项目", "数值"], data["overview"], widths=[2.8, 5.2, 2.8, 5.2])

    for idx, sec in enumerate(data["sections"], 1):
        doc.add_heading(f"{idx}. {sec['title']}（{len(sec['points'])} 条）", level=2)
        lead(doc, "共同句式：", sec["position"])
        rows = [[str(i), text, likes] for i, (text, likes) in enumerate(sec["points"], 1)]
        table(doc, ["序", "标题要点", "点赞"], rows, widths=[1.2, 12.0, 2.5],
              font_size=8.5, aligns=["c", "l", "c"])


def compare(doc):
    doc.add_heading("四、主题对照与速查", level=1)

    doc.add_heading("4.1 同名主题的差异", level=2)
    table(doc, ["主题", "天天正在做外贸", "旺崽儿 社媒获客"], [
        ["获客", "0 成本 / 免费渠道清单 + 月度订单案例", "「撬」存量客户 + Facebook 六步流程"],
        ["社媒", "投流不精准、素材从哪来、播放≠询盘", "一定要做 Facebook、TOB 平台不如独立站"],
        ["报价", "报价逻辑与客户心理（比价、已读不回）", "术语算法与条款责任（EXW 到 DDP）"],
        ["收款", "收款方式 + 避坑、怕退款、垫钱", "3 种高危订单、先发货后付款"],
        ["单证", "贸易术语、PI、服务与售后", "9 张单证、装箱单、唛头、术语"],
        ["新手", "要准备什么、注册主体、选品三思路", "选品不重要、五道坎、八句话"],
        ["工厂", "被质疑不是工厂、参观工厂、翘客户", "工厂为什么不自营、为什么干不过"],
        ["AI", "豆包做报价单 / PI / 背调 / 调研 / 图册", "离不开的软件清单、AI 作图"],
        ["成长", "裸辞半年 20 万", "拆掉收入天花板"],
    ], widths=[1.8, 6.9, 6.9], font_size=8.5, aligns=["c", "l", "l"])

    doc.add_heading("4.2 两账号全部主题一览", level=2)
    rows = []
    for i in range(max(len(DATA_A["sections"]), len(DATA_B["sections"]))):
        a = DATA_A["sections"][i]["title"] if i < len(DATA_A["sections"]) else ""
        b = DATA_B["sections"][i]["title"] if i < len(DATA_B["sections"]) else ""
        rows.append([f"A{i + 1}　{a}" if a else "", f"B{i + 1}　{b}" if b else ""])
    table(doc, ["天天正在做外贸（9 个主题）", "旺崽儿 社媒获客（10 个主题）"], rows,
          widths=[7.8, 7.8], font_size=9, aligns=["l", "l"])

    p = doc.add_paragraph()
    p.paragraph_format.space_before = Pt(16)
    r = p.add_run("数据来源：data/exports/**/*.csv（103 条，抓取于 2026-12-02）；"
                  "要点均取自标题文案，点赞数为抓取时的快照值。")
    set_run_font(r, BODY_FONT, 8.5, False, MUTED)


def build():
    doc = Document()

    sec = doc.sections[0]
    sec.page_width, sec.page_height = Cm(21.0), Cm(29.7)
    sec.left_margin = sec.right_margin = Cm(2.4)
    sec.top_margin = Cm(2.4)
    sec.bottom_margin = Cm(2.2)

    normal = doc.styles["Normal"]
    style_font(normal, BODY_FONT, 10.5, False, INK)
    normal.paragraph_format.line_spacing = 1.45
    normal.paragraph_format.space_after = Pt(4)

    style_font(doc.styles["Heading 1"], HEAD_FONT, 16, True, ACCENT)
    style_font(doc.styles["Heading 2"], HEAD_FONT, 12.5, True, INK)
    doc.styles["Heading 1"].paragraph_format.space_before = Pt(10)
    doc.styles["Heading 1"].paragraph_format.space_after = Pt(8)
    doc.styles["Heading 2"].paragraph_format.space_before = Pt(14)
    doc.styles["Heading 2"].paragraph_format.space_after = Pt(4)
    doc.styles["Heading 1"].paragraph_format.keep_with_next = True
    doc.styles["Heading 2"].paragraph_format.keep_with_next = True

    footer_p = sec.footer.paragraphs[0]
    footer_p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    for txt in ("— ", None, " —"):
        if txt is None:
            _add_field(footer_p, "PAGE")
        else:
            r = footer_p.add_run(txt)
            set_run_font(r, BODY_FONT, 9, color=MUTED)

    cover(doc)
    doc.add_page_break()
    intro(doc)
    doc.add_page_break()
    account_block(doc, DATA_A, "二")
    doc.add_page_break()
    account_block(doc, DATA_B, "三")
    doc.add_page_break()
    compare(doc)

    doc.save(OUT)
    return OUT


if __name__ == "__main__":
    path = build()
    print("saved:", path, os.path.getsize(path), "bytes")
