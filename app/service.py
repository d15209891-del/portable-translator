"""业务层：历史记录管理 + 翻译调用包装。"""
import time

from . import config
from .engines import translate_text, EngineError
from .segment import split_for_translation

MAX_HISTORY = 200


def add_history(src: str, dst: str, engine: str, source: str, target: str) -> list:
    history = config.load_json(config.HISTORY_FILE, [])
    history.insert(0, {
        "time": time.strftime("%Y-%m-%d %H:%M:%S"),
        "src": src,
        "dst": dst,
        "engine": engine,
        "source": source,
        "target": target,
    })
    history = history[:MAX_HISTORY]
    config.save_json(config.HISTORY_FILE, history)
    return history


def load_history() -> list:
    return config.load_json(config.HISTORY_FILE, [])


def clear_history() -> None:
    config.save_json(config.HISTORY_FILE, [])


def with_game_names(cfg: dict) -> dict:
    """把「当前游戏」的人名表并进配置。

    当前游戏的人名会同时：① 进术语表（大模型引擎写进提示词）
    ② 标成强制占位（机翻引擎也一定按你的译法还原），
    保证同一人名在整段剧情里始终只有一种写法，不会这一句「亚由」、
    下一句「阿尤」。
    """
    try:
        from . import games
        pairs = games.active_pairs()
    except Exception:  # noqa: BLE001  人名库坏了也不能影响翻译
        pairs = []
    if not pairs:
        return cfg
    out = dict(cfg)
    base = list(cfg.get("glossary") or [])
    have = {str(x).split("=", 1)[0].strip() for x in base if "=" in str(x)}
    for a, b in pairs:
        if a not in have:
            base.append(f"{a}={b}")
    out["glossary"] = base
    out["_force_mask_pairs"] = [[a, b] for a, b in pairs]
    return out


def do_translate(text: str, src: str, dst: str, cfg: dict, context: str = "") -> str:
    """调用引擎翻译，异常统一抛 EngineError。

    context 是上一句原文，只用于消歧（人称、指代），不会出现在译文里。

    开启「分句翻译」时，先把台词按标点切成几段分别翻译，再用换行拼回去：
    机翻对长句的语序处理很差，一句里逗号多了容易后半句接错主语；
    逐段翻译还能让结果一行一段，读起来不乱。
    """
    if not text.strip():
        raise EngineError("请输入要翻译的内容")

    cfg = with_game_names(cfg)

    if cfg.get("split_sentences", True):
        segments = split_for_translation(
            text, comma=cfg.get("split_on_comma", True))
        if len(segments) > 1:
            parts = []
            prev = context
            try:
                for seg in segments:
                    parts.append(translate_text(seg, src, dst, cfg, context=prev))
                    prev = seg
            except EngineError:
                # 只要有一段失败就整段重来：半截结果拼出来更乱
                return translate_text(text, src, dst, cfg, context=context)
            merged = "\n".join(p for p in parts if p and p.strip())
            if merged.strip():
                return merged

    return translate_text(text, src, dst, cfg, context=context)
