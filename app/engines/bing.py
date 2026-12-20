"""微软 Bing 网页翻译（免密钥）：国内可直连，质量明显好于免费 MyMemory。

为什么单独加这个引擎：

- MyMemory 是"翻译记忆库"拼出来的结果，短句还行，视觉小说的长句、
  语气词、人物对白它经常译得前言不搭后语；
- Google 免费端点在国内容易连不上，能连上时质量也不过是"能看懂"；
- Bing 走 `cn.bing.com` 的网页翻译接口，国内直连、单句约 1 秒，
  对日文的敬语、省略主语、语气这些处理得好不少。

接口没有官方 Key，靠网页里嵌的 `IG` / `IID` / `params_AbusePreventionHelper`
三个参数。它们会过期，所以这里缓存起来，失败时自动重取一次。
"""
import html
import re
import threading
import time

import requests

from .base import BaseEngine, EngineError, chunk_text

# 单次请求上限：Bing 网页接口吃得住一千字左右，留点余量
CHUNK = 900
# 缓存的会话参数多久失效（秒）：网页里的 token 大约 10 分钟后会拒
TOKEN_TTL = 420

HOSTS = ("https://cn.bing.com", "https://www.bing.com")

# 内部语言码 → Bing 语言码
LANG_MAP = {
    "zh": "zh-Hans",
    "zh-hant": "zh-Hant",
    "ja": "ja",
    "en": "en",
    "ko": "ko",
    "fr": "fr",
    "de": "de",
    "es": "es",
    "ru": "ru",
}

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")

_LOCK = threading.Lock()
_STATE = {}   # host -> {"session","ig","iid","key","token","ts"}


def _new_state(host: str, timeout: float) -> dict:
    """拉一次翻译页，取出本次要用的 IG / IID / token / key。"""
    s = requests.Session()
    s.headers.update({
        "User-Agent": UA,
        "Accept-Language": "zh-CN,zh;q=0.9,ja;q=0.8",
        "Referer": host + "/translator",
        "Origin": host,
    })
    try:
        page = s.get(host + "/translator", timeout=timeout)
        text = page.text or ""
    except requests.RequestException as e:
        raise EngineError(f"Bing 打不开翻译页：{e}")

    ig = re.search(r'IG:"([0-9A-Fa-f]+)"', text) or re.search(
        r'"ig":"([0-9A-Fa-f]+)"', text)
    iid = re.search(r'data-iid="(translator\.[0-9.]+)"', text)
    abuse = re.search(
        r'params_AbusePreventionHelper\s*=\s*\[(\d+),\s*"([^"]+)"', text)
    if not (ig and abuse):
        raise EngineError("Bing 翻译页结构变了（取不到 token），"
                          "请在设置里换用豆包 / DeepL 等引擎")
    return {
        "session": s,
        "ig": ig.group(1),
        "iid": iid.group(1) if iid else "translator.5023",
        "key": abuse.group(1),
        "token": abuse.group(2),
        "ts": time.time(),
    }


def _state_for(host: str, timeout: float, fresh: bool = False) -> dict:
    with _LOCK:
        st = _STATE.get(host)
        if fresh or not st or time.time() - st["ts"] > TOKEN_TTL:
            st = _new_state(host, timeout)
            _STATE[host] = st
        return st


def _post(st: dict, host: str, text: str, src: str, dst: str,
          timeout: float) -> str:
    url = (f"{host}/ttranslatev3?isVertical=1&IG={st['ig']}"
           f"&IID={st['iid']}")
    data = {
        "fromLang": "auto-detect" if src in ("auto", "") else LANG_MAP.get(src, src),
        "to": LANG_MAP.get(dst, dst),
        "text": text,
        "token": st["token"],
        "key": st["key"],
    }
    try:
        r = st["session"].post(url, data=data, timeout=timeout)
    except requests.RequestException as e:
        raise EngineError(f"Bing 请求失败：{e}")
    if r.status_code != 200 or not r.text.strip():
        raise EngineError(f"Bing 返回空内容（HTTP {r.status_code}）")
    try:
        data = r.json()
        out = data[0]["translations"][0]["text"]
    except (ValueError, KeyError, IndexError, TypeError):
        raise EngineError("Bing 返回了无法解析的内容")
    return html.unescape(out or "")


class BingEngine(BaseEngine):
    name = "bing"

    def _one(self, text: str, src: str, dst: str, timeout: float) -> str:
        last_err = None
        for host in HOSTS:
            for attempt in (0, 1):
                try:
                    st = _state_for(host, timeout, fresh=attempt == 1)
                    res = _post(st, host, text, src, dst, timeout)
                    if res.strip():
                        return res
                    last_err = EngineError("Bing 没有返回译文")
                except EngineError as e:
                    last_err = e
                    # token 过期 / 空响应才重取，其它错误换下一个站点
                    if "空内容" in str(e) or "无法解析" in str(e):
                        continue
                    break
                except Exception as e:  # noqa: BLE001
                    last_err = EngineError(f"Bing 出错：{e}")
                    break
        raise last_err or EngineError("Bing 没有返回译文")

    def translate(self, text: str, src: str, dst: str, cfg: dict) -> str:
        if not text.strip():
            return ""
        timeout = float(cfg.get("timeout", 15) or 15)
        # 屏幕翻译要快：给 Bing 单独收一点超时，卡住就换引擎
        timeout = max(4.0, min(timeout, 12.0))
        pieces = chunk_text(text, CHUNK)
        if not pieces:
            return ""
        out = [self._one(p, src, dst, timeout) for p in pieces]
        return "".join(out)
