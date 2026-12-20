"""引擎注册与统一调用入口。"""
from .base import BaseEngine, EngineError
from .bing import BingEngine
from .google import GoogleEngine
from .mymemory import MyMemoryEngine
from .deepl import DeepLEngine
from .openai_compat import OpenAICompatEngine
from .doubao import DoubaoEngine
from .baidu import BaiduEngine
from .offline_cache import OfflineCacheEngine
from .auto_chain import AutoEngine
from ..textnorm import (normalize_source, normalize_glossary, mask_sequence,
                        restore_terms, clean_translation, expand_terms,
                        polish_zh)
from ..names import detect_names, name_masks, HONORIFICS

_REGISTRY = {
    "auto": AutoEngine,
    "bing": BingEngine,
    "google": GoogleEngine,
    "mymemory": MyMemoryEngine,
    "deepl": DeepLEngine,
    "openai": OpenAICompatEngine,
    "doubao": DoubaoEngine,
    "baidu": BaiduEngine,
    "cache": OfflineCacheEngine,
}

# 最近一次实际产出译文的引擎标识（自动模式下可能是回退后的引擎）
last_engine_used = ""


def get_engine(name: str) -> BaseEngine:
    if name not in _REGISTRY:
        raise EngineError(f"未知引擎：{name}")
    return _REGISTRY[name]()


def translate_text(text: str, src: str, dst: str, cfg: dict, context: str = "") -> str:
    """按配置引擎翻译。

    统一在这里做三件事，所有引擎都自动受益：
    1. 文本预处理：把被硬换行切碎的句子接回去，去掉零宽字符与多余空白；
    2. 术语保护：机翻类引擎用占位符替换术语，大模型类引擎把术语写进提示词；
    3. 出处记录与缓存：在线引擎成功后写回本地缓存，断网可复用。
    """
    global last_engine_used
    text = normalize_source(text)
    if not text.strip():
        raise EngineError("请输入要翻译的内容")

    engine_name = cfg.get("engine", "auto")
    engine = get_engine(engine_name)

    pairs = normalize_glossary(cfg.get("glossary"))
    # 大模型能理解"术语表"，机翻接口只能靠占位符保住专有名词
    mask_glossary = bool(pairs) and not getattr(engine, "supports_glossary_prompt", False)

    # 术语表里没收录、但带敬称的高置信度人名：占位保护，译完原样还原成日文。
    # 宁可保留原名，也不要让机翻猜成「月宫阿尤 / 月宫鲇」这种错译。
    auto_names = []
    if cfg.get("name_protect", True):
        auto_names = detect_names(text, exclude=[a for a, _ in pairs])

    # 游戏人名库里的名字：不区分引擎，一律强制占位，
    # 保证「月宮あゆ」全篇只有一种译文，绝不出现这句亚由、那句阿尤
    forced = []
    for item in (cfg.get("_force_mask_pairs") or []):
        try:
            a, b = str(item[0]).strip(), str(item[1]).strip()
        except (IndexError, TypeError):
            continue
        if a and b:
            forced.append((a, b))

    sequence = []
    if mask_glossary:
        # 连敬称一起占位：「月宮あゆさん」→ 一个占位符 → 还原成「月宫亚由」
        sequence.extend(expand_terms(text, pairs, HONORIFICS))
    if forced:
        sequence.extend(expand_terms(text, forced, HONORIFICS))
    if auto_names:
        # 术语表里有译法的用译法，没有的原样保留（宁可留日文也不猜错）
        known = {a: b for a, b in pairs}
        sequence.extend(name_masks(text, auto_names, known))
    if sequence:
        # 长的先替换，"月宮あゆさん" 必须先于 "月宮あゆ"
        sequence.sort(key=lambda p: len(p[0]), reverse=True)

    payload, restore = mask_sequence(text, sequence) if sequence else (text, [])

    call_cfg = dict(cfg)
    call_cfg["_glossary"] = pairs
    call_cfg["_context"] = (context or "").strip()

    AutoEngine.last_used = ""
    AutoEngine.last_score = 0.0

    result = engine.translate(payload, src, dst, call_cfg)

    if restore:
        result = restore_terms(result, restore)
    result = clean_translation(result)
    if dst == "zh":
        # 「」 → “”、半角标点 → 全角、去掉中文字间莫名空格
        result = polish_zh(result)
    if not result:
        raise EngineError("引擎返回了空译文，请换个引擎或稍后重试")

    last_engine_used = ((AutoEngine.last_used or engine_name)
                        if engine_name == "auto" else engine_name)

    # 写回离线缓存；src=auto 时再按识别结果存一份，
    # 否则下次同一句话换了「自动/日文」就命中不了。
    try:
        store = OfflineCacheEngine()
        store.store(src, dst, text, result)
        if src == "auto":
            from ..langdetect import detect
            guess = detect(text)
            if guess and guess != dst:
                store.store(guess, dst, text, result)
    except Exception:
        pass
    return result

