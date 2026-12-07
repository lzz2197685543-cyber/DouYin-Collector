"""问答提示词：内置默认 + 用户可改，存 ``data/config.json``。

只让用户改**规则**（角色、语气、引用格式、输出结构），材料仍由程序附在问题后面：
这样他改坏了最多是回答风格不对，不会把检索到的原文弄丢。

两个键：

* ``chat_prompt_material`` —— 基于转写回答时的系统提示词（材料问答）
* ``chat_prompt_free``     —— 自由聊天的系统提示词

空字符串 = 用内置默认（也是「恢复默认」写回去的值）。
"""

from __future__ import annotations

from typing import Dict

#: 材料问答的默认系统提示词（原来是 service.py 里的 SYSTEM_PROMPT）
DEFAULT_MATERIAL = """你是抖音视频内容问答助手。规则：
1. 只依据【材料】回答；材料里没有的，直接说"视频里没提到"，不要编。
2. 每条结论后面用 [n] 标注引用的材料编号，可以标一个或多个。
3. 中文回答。先给结论，再给依据；能列点就列点。
4. 如果问题需要跨多条视频对比，按视频分开说，并标明各自引用。"""

#: 自由聊天的默认系统提示词
DEFAULT_FREE = """你是中文助手，回答要准确、简洁、可执行。
规则：
1. 不确定就说不确定，不要编造事实、数字或链接。
2. 用 Markdown 组织答案：先给结论，需要时用小标题和列表；代码用代码块。
3. 不要输出引用编号（这轮没有材料）。"""

#: 要点生成（转写 → 结构化 JSON）的**用户提示词**模板
#: 占位符：{title} {author} {duration} {text}；{text} 缺省时程序会自动把全文附在末尾
DEFAULT_SUMMARY_USER = """下面是视频《{title}》（作者 {author}，时长 {duration:.0f} 秒）的语音转写全文。
转写可能有错字、没有标点、专有名词不准，请按语义理解，不要逐字纠错。

请输出严格 JSON，字段如下：
{
  "一句话总结": "不超过 40 字",
  "主题": "不超过 12 字",
  "要点": ["3~6 条，每条不超过 40 字，动词开头"],
  "涉及数据": ["原文提到的数字/金额/比例，原样引用，没有就给空数组"],
  "提到的工具": ["产品、工具、平台、模型名，没有就给空数组"],
  "可执行建议": ["1~3 条，面向电商卖家，能落地"],
  "金句": ["最多 2 条，原文摘录"]
}

转写全文：
{text}
"""

KEY_MATERIAL = "chat_prompt_material"
KEY_FREE = "chat_prompt_free"
KEY_SUMMARY = "chat_prompt_summary"


def _load_conf() -> Dict[str, object]:
    from utils import config_store

    return config_store.load()


def custom() -> Dict[str, str]:
    """当前自定义内容；没配过就是空串。"""
    try:
        conf = _load_conf()
    except Exception:  # noqa: BLE001
        return {"material": "", "free": "", "summary": ""}
    return {
        "material": str(conf.get(KEY_MATERIAL) or ""),
        "free": str(conf.get(KEY_FREE) or ""),
        "summary": str(conf.get(KEY_SUMMARY) or ""),
    }


def save(material: str, free: str, summary: str = "") -> None:
    """保存三份提示词；传空串 = 回到内置默认。"""
    from utils import config_store

    conf = config_store.load()
    conf[KEY_MATERIAL] = (material or "").strip()
    conf[KEY_FREE] = (free or "").strip()
    conf[KEY_SUMMARY] = (summary or "").strip()
    config_store.save(conf)


def material_system() -> str:
    return custom()["material"].strip() or DEFAULT_MATERIAL


def free_system() -> str:
    return custom()["free"].strip() or DEFAULT_FREE


def reset() -> None:
    save("", "", "")


def summary_user_template() -> str:
    return custom()["summary"].strip() or DEFAULT_SUMMARY_USER
