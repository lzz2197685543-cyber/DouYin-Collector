"""把界面上改的小设置存下来，下次打开还在。

为什么不放 ``config/setting.py``：那里是**代码常量**（接口路径、选择器、超时），
改一次要重启、还要进版本库；这里是**用户偏好**，运行时可改、存在 data 目录、
不跟代码走。两者混在一起是很多小工具的常见毛病 —— 用户改个间隔还要去找源文件。
"""

from __future__ import annotations

import json
from typing import Any, Dict

from utils.logger import get_logger
from utils.paths import DATA_DIR, ensure_dir

log = get_logger("settings")

PATH = DATA_DIR / "settings.json"

#: 默认值即"开箱可用"的取值，注释写清楚每个值影响什么
DEFAULTS: Dict[str, Any] = {
    #: 界面配色：dark / light。切换后重启界面，让所有自绘控件统一换色。
    "theme": "dark",
    #: 无头运行：不弹浏览器窗口。排障时可以关掉，看着它点。
    "headless": True,
    #: 请求间隔下限（秒）。调大能降低风控概率，代价是慢。
    "min_interval": 1.2,
    #: 每页条数。抖音网页默认 18，超过 20 容易触发风控。
    "page_size": 18,
    #: 页数上限，防止博主有几千条时把时间全耗进去。
    "max_pages": 300,
    #: 是否下载视频文件
    "download_videos": False,
    #: 每条视频默认抓多少条评论（评论是分页的，越多越慢）
    "comment_limit": 50,
    #: 一次搜索最多导出多少条（搜索接口翻页很便宜，默认给到 100）
    "search_limit": 100,
    #: 语音转写用的 whisper 模型：base / small / medium（越大越准也越慢）
    "whisper_model": "small",
    #: 取哪条音轨：mp4 = 视频音轨（默认，一定是视频里的原声），music = 原声直链
    "audio_source": "mp4",
    #: 转写完是否自动调大模型生成要点（没配模型时会被跳过）
    "transcribe_autosummary": True,
    #: 是否保留下载下来的音频文件（默认不保留，转完即删）
    "keep_audio": False,
    #: 问答检索带几段材料进上下文（越大越全，也越贵）
    "chat_topk": 6,
    #: 问答带几轮历史（每轮都截断，防止把材料挤掉）
    "chat_history_turns": 6,
    #: 上次选中的供应商/模型：转写页「生成要点」也用这个
    "chat_provider_id": "",
    "chat_model": "",
    #: 自定义问答提示词；空 = 用 services/chat/prompts.py 里的内置默认
    "chat_prompt_material": "",
    "chat_prompt_free": "",
    "chat_prompt_summary": "",
}


def load() -> Dict[str, Any]:
    settings = dict(DEFAULTS)
    if not PATH.exists():
        return settings
    try:
        data = json.loads(PATH.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        log.warning(f"设置文件读不了（用默认值）：{exc}")
        return settings
    if isinstance(data, dict):
        # 只接受认识且类型对的键，防止手改出一个奇怪的 json 把程序带崩
        for key, default in DEFAULTS.items():
            if key in data and isinstance(data[key], type(default)):
                settings[key] = data[key]
    return settings


def save(settings: Dict[str, Any]) -> None:
    ensure_dir(DATA_DIR)
    payload = {key: settings.get(key, default) for key, default in DEFAULTS.items()}
    tmp = PATH.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(PATH)

#: 一次搜索最多导出多少条的可选值（设置页和搜索页共用，别各写一份）
SEARCH_LIMIT_CHOICES = ["30", "50", "100", "200", "500", "1000"]
