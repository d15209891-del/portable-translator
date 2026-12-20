"""免密钥自动引擎：按质量顺序尝试免费接口，并给译文打分择优。

顺序：Bing（微软，国内直连、长句语气最稳）→ Google 免费端点 → MyMemory →
本地离线缓存。

之所以把 Bing 放最前面：MyMemory 是翻译记忆库拼的，短句能用，
视觉小说的长句、敬语、省略主语它经常译得前后不搭；Google 免费端点
国内多数时候连不上。Bing 单句约 1 秒，质量明显高一档。

三种模式：
1. balanced（默认）：按上面的顺序，第一个质检过关的译文就用，最快；
2. high（高精度）：**并行**同时问几家，各打分，取分最高的——
   不同引擎的错法不一样，交叉比对能挡掉单边的典型错误；
3. 全都不合格时，退回本地已缓存的句子，并在界面如实说明是缓存。

注意：并发是必要的。顺序问三家要 3 秒以上，屏幕翻译会明显变卡；
并行问用时基本等于最慢的那家。
"""
import re
import threading

from .base import BaseEngine, EngineError
from .bing import BingEngine
from .google import GoogleEngine
from .mymemory import MyMemoryEngine
from .offline_cache import OfflineCacheEngine
from ..langdetect import detect
from ..textnorm import quality_check, clean_translation

GOOGLE_PROBE_TIMEOUT = 4.0
# 低于这个分数视为"不可信"，能换一个引擎就换
MIN_SCORE = 0.6
# 两家分数差小于该值时，认为质量打平，优先 Bing（长句与语气更稳）
TIE_EPS = 0.06

_PH = re.compile(r"[⟦\[【(（]\s*\d+\s*[⟧\]】)）]")


def _score(source: str, out: str, src_lang: str, dst: str):
    """去掉术语占位符后再评分，避免占位符拉低目标文字占比。"""
    return quality_check(source, _PH.sub("", out or ""), src_lang, dst)


def _run(engine, text, src, dst, cfg, timeout=None):
    """在一个独立线程里跑单个引擎，异常统一转成 EngineError 文本。"""
    box = {}

    def work():
        try:
            call_cfg = dict(cfg)
            if timeout:
                call_cfg["timeout"] = timeout
            box["out"] = engine.translate(text, src, dst, call_cfg)
        except EngineError as e:
            box["err"] = str(e)
        except Exception as e:  # noqa: BLE001
            box["err"] = f"{type(e).__name__}: {e}"

    t = threading.Thread(target=work, daemon=True)
    t.start()
    return t, box


class AutoEngine(BaseEngine):
    name = "auto"

    # 上一次实际产出译文的引擎标识（供界面显示）
    last_used = ""
    # 上一次译文的质量分（0~1），界面可用来提示
    last_score = 0.0
    # 本次运行中 Google 是否可用；None=未试过
    _google_ok = None

    def translate(self, text: str, src: str, dst: str, cfg: dict) -> str:
        if not text.strip():
            return ""

        high = str(cfg.get("accuracy", "balanced")).lower() == "high"

        # MyMemory / Bing 都不适合"自动"的语言组合，先在本地判定源语言
        src_lang = detect(text) if src in ("auto", "") else src
        if src_lang == dst:
            raise EngineError(
                f"识别到的语言和目标语言相同（都是 {dst}），不需要翻译。\n"
                "如果识别错了，请在「设置 → 屏幕翻译 → 识别语言」里手动指定。")

        errors = []
        cands = []   # [(score, name, 译文)]

        # ---- 候选引擎 -------------------------------------------------------
        jobs = []   # [(name, engine, timeout, 是否只在 high 模式跑)]
        # 屏幕翻译对速度敏感：Bing 单独给短超时，卡住就让位
        jobs.append(("bing", BingEngine(), 12.0, False))
        if AutoEngine._google_ok is not False:
            jobs.append(("google", GoogleEngine(), GOOGLE_PROBE_TIMEOUT, False))
        jobs.append(("mymemory", MyMemoryEngine(), None, False))

        if high:
            self._run_parallel(jobs, text, src, src_lang, dst, cfg,
                               cands, errors)
        else:
            self._run_serial(jobs, text, src, src_lang, dst, cfg,
                             cands, errors)

        # ---- 择优 -----------------------------------------------------------
        if cands:
            best = self._pick(cands)
            return best

        # ---- 在线全挂：退回本地缓存 -----------------------------------------
        try:
            cached = OfflineCacheEngine().translate(text, src, dst, cfg)
            if cached and cached.strip():
                AutoEngine.last_score = 0.6
                AutoEngine.last_used = "cache"
                return cached
        except Exception:  # noqa: BLE001
            pass

        detail = "；".join(errors[:2]) if errors else "无可用免费接口"
        raise EngineError(
            "免费接口暂时不可用（" + detail + "）。\n"
            "可在设置里填入豆包 / DeepL Key，或改用其他引擎。")

    # ------------------------------------------------------------------ 执行
    def _run_serial(self, jobs, text, src, src_lang, dst, cfg, cands, errors):
        for name, engine, timeout, _late in jobs:
            try:
                call_cfg = cfg
                if timeout:
                    call_cfg = dict(cfg)
                    call_cfg["timeout"] = min(
                        float(cfg.get("timeout", 15) or 15), timeout)
                raw = engine.translate(text, src, dst, call_cfg)
            except Exception as e:  # noqa: BLE001
                if name == "google" and AutoEngine._google_ok is None:
                    AutoEngine._google_ok = False
                errors.append(f"{name}: {e}")
                continue
            if name == "google":
                AutoEngine._google_ok = True
            res = clean_translation(raw)
            if not res:
                continue
            sc, why = _score(text, res, src_lang, dst)
            if sc >= MIN_SCORE:
                AutoEngine.last_score = sc
                AutoEngine.last_used = name
                cands.append((sc, name, res))
                return   # 顺序模式：第一个过关就直接用
            errors.append(f"{name} 质量低：" + (why[0] if why else "未通过校验"))

    def _run_parallel(self, jobs, text, src, src_lang, dst, cfg, cands, errors):
        threads = []
        for name, engine, timeout, _late in jobs:
            t, box = _run(engine, text, src, dst, cfg, timeout)
            threads.append((name, t, box))
        for name, t, box in threads:
            # 并行时按最慢那家等，但不超过整体预算
            t.join(timeout=14.0)
        for name, t, box in threads:
            if t.is_alive():
                errors.append(f"{name}: 超时")
                continue
            if box.get("err"):
                if name == "google":
                    AutoEngine._google_ok = False
                errors.append(f"{name}: {box['err']}")
                continue
            if name == "google":
                AutoEngine._google_ok = True
            res = clean_translation(box.get("out") or "")
            if not res:
                continue
            sc, why = _score(text, res, src_lang, dst)
            if sc < MIN_SCORE:
                # 不合格的宁可不要：返回"半句日文"比报错更糟，
                # 让上层退到缓存或提示换引擎
                errors.append(f"{name} 质量低：" + (why[0] if why else "未通过校验"))
                continue
            cands.append((sc, name, res))

    def _pick(self, cands):
        """挑分数最高的；分差很小时优先 Bing，其次 Google。"""
        order = {"bing": 0, "google": 1, "mymemory": 2}
        cands = [c for c in cands if c[0] >= MIN_SCORE]
        cands.sort(key=lambda c: (-c[0], order.get(c[1], 9)))
        best_score, best_name, best = cands[0]
        for sc, name, res in cands:
            if order.get(name, 9) < order.get(best_name, 9) and \
                    best_score - sc <= TIE_EPS:
                best_score, best_name, best = sc, name, res
                break
        AutoEngine.last_score = best_score
        AutoEngine.last_used = (best_name if len(cands) == 1
                                else f"{best_name}·多引擎校验")
        return best
