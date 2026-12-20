"""便携配置：所有数据存放在程序目录下的 data/ 文件夹，不写注册表、不写 AppData。"""
import os
import sys
import json
import threading

# ----------------------------------------------------------------------------
# 路径定位：打包成 exe 后用 exe 所在目录；源码运行时用项目根目录
# ----------------------------------------------------------------------------
def app_root() -> str:
    if getattr(sys, "frozen", False):
        return os.path.dirname(sys.executable)
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def resource_path(rel: str) -> str:
    """读取打包进 exe 的资源（frozen 时位于解压临时目录 _MEIPASS）。"""
    if getattr(sys, "frozen", False):
        base = getattr(sys, "_MEIPASS", os.path.dirname(sys.executable))
    else:
        base = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(base, rel)


DATA_DIR = os.path.join(app_root(), "data")
CONFIG_FILE = os.path.join(DATA_DIR, "config.json")
HISTORY_FILE = os.path.join(DATA_DIR, "history.json")
CACHE_FILE = os.path.join(DATA_DIR, "cache.json")

os.makedirs(DATA_DIR, exist_ok=True)

# 支持的语言：内部代码 -> 显示名
LANGUAGES = {
    "zh": "中文",
    "ja": "日文",
    "en": "英文",
    "auto": "自动检测",
}

# 引擎标识 -> 显示名；needs_key 表示是否需要在设置里填写密钥
ENGINES = {
    "auto":     {"label": "自动（免密钥）", "needs_key": False},
    "bing":     {"label": "Bing微软（免密钥·推荐）", "needs_key": False},
    "google":   {"label": "Google（免密钥）", "needs_key": False},
    "mymemory": {"label": "MyMemory（免密钥）", "needs_key": False},
    "doubao":   {"label": "豆包（需Key·有免费额度）", "needs_key": True},
    "deepl":    {"label": "DeepL（需Key）",       "needs_key": True},
    "openai":   {"label": "OpenAI兼容（需Key）",   "needs_key": True},
    "baidu":    {"label": "百度翻译（需Key）",     "needs_key": True},
    "cache":    {"label": "离线缓存",             "needs_key": False},
}

DEFAULT_CONFIG = {
    "engine": "auto",
    "source": "auto",
    "target": "zh",
    "timeout": 15,
    "poll_interval": 1.5,
    # 翻译精度：balanced=单引擎（最快）；high=双引擎交叉校验（更准，多一次请求）
    "accuracy": "balanced",
    # 术语表：每项 "原文=译文"，用来固定人名、地名等专有名词的译法
    "glossary": [],
    # 分句翻译：按标点把台词切成几段分别翻，结果一行一段
    "split_sentences": True,
    "split_on_comma": True,
    # 人名保护：带敬称的人名占位保护，不让机翻拆开重译
    "name_protect": True,
    "ocr_lang": "ja",
    # 屏幕翻译框的固定位置 [x1, y1, x2, y2]（物理像素），下次直接复用
    "overlay_bbox": [],
    # 自动找文字：整屏识别，自己把框挪到台词处（默认开，用户不用拉框）
    "overlay_auto_region": True,
    # 自动翻译开关：关掉后只显示识别到的原文，想翻再点「译这句」
    "overlay_auto_translate": True,
    # 框内按住拖动：开启后可以用鼠标按住框内任意位置拖动（会挡住游戏点击）
    "overlay_grab_mode": False,
    "overlay_on_top": True,
    "overlay_font_size": 12,
    # 屏幕翻译：同一段文字稳定多久（秒）才送去翻译，避开逐字显示的半句话
    "overlay_stable_delay": 0.9,
    "ui_scale": 1.0,
    "engines": {
        "deepl":   {"key": "", "api_base": ""},
        "openai":  {"key": "", "api_base": "https://api.openai.com/v1", "model": "gpt-4o-mini"},
        "doubao":  {"key": "", "api_base": "https://ark.cn-beijing.volces.com/api/v3",
                    "model": "doubao-seed-2-1-pro-260915", "web_search": False},
        "baidu":   {"app_id": "", "app_key": ""},
    },
}

# 火山方舟控制台（申请 Key / 开通模型）
ARK_CONSOLE_URL = "https://console.volcengine.com/ark/region:ark+cn-beijing/apiKey"
ARK_MODEL_URL = "https://console.volcengine.com/ark/region:ark+cn-beijing/model"


def _deep_merge(base: dict, patch: dict) -> dict:
    """把用户配置合并进默认配置：字典逐层合并，列表/标量直接覆盖。

    只做一层 update 的话，用户配置里只要少写 engines 下的某个引擎，
    取 self.cfg["engines"]["baidu"] 就会 KeyError，设置窗口直接打不开。
    """
    out = dict(base)
    for k, v in (patch or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _deep_merge(out[k], v)
        else:
            out[k] = v
    return out


def _load(path: str, default: dict) -> dict:
    if not os.path.exists(path):
        return json.loads(json.dumps(default))  # 深拷贝
    try:
        # utf-8-sig 可剥离记事本等工具可能写入的 BOM，避免解析失败回退默认
        with open(path, "r", encoding="utf-8-sig") as f:
            data = json.load(f)
        return _deep_merge(json.loads(json.dumps(default)), data)
    except (json.JSONDecodeError, OSError, UnicodeDecodeError):
        return json.loads(json.dumps(default))


def _save(path: str, data: dict) -> None:
    """先写临时文件再原子替换：中途被杀进程也不会留下半截 JSON。"""
    d = os.path.dirname(path)
    os.makedirs(d, exist_ok=True)
    # 临时文件名带进程/线程标识：主界面保存设置的同时浮层在改字号，
    # 两个线程若写同一个 xxx.tmp，后写的会因文件被占用而报 PermissionError
    tmp = f"{path}.{os.getpid()}.{threading.get_ident()}.tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            try:
                os.remove(tmp)
            except OSError:
                pass


def load_config() -> dict:
    return _load(CONFIG_FILE, DEFAULT_CONFIG)


def save_config(cfg: dict) -> None:
    """保存失败（磁盘满 / 目录只读）不应该让界面直接崩，记一行日志后继续。"""
    try:
        _save(CONFIG_FILE, cfg)
    except OSError as e:
        _log(e)


def _log(e: Exception) -> None:
    try:
        with open(os.path.join(DATA_DIR, "error.log"), "a", encoding="utf-8") as f:
            f.write(f"{e}\n")
    except OSError:
        pass


def load_json(path: str, default):
    if not os.path.exists(path):
        return default
    try:
        with open(path, "r", encoding="utf-8-sig") as f:
            return json.load(f)
    except (json.JSONDecodeError, OSError, UnicodeDecodeError):
        return default


def save_json(path: str, data) -> None:
    try:
        _save(path, data)
    except OSError as e:
        _log(e)

