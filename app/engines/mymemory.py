"""MyMemory 免费翻译接口（免密钥，有每日额度限制）。"""
import html

import requests

from .base import BaseEngine, EngineError, chunk_text

# MyMemory 单次请求上限 500 字节，按 400 字符切分留余量
CHUNK = 400


class MyMemoryEngine(BaseEngine):
    name = "mymemory"
    URL = "https://api.mymemory.translated.net/get"

    LANG = {"zh": "zh-CN", "ja": "ja", "en": "en"}

    def _one(self, text: str, src: str, dst: str, timeout: float) -> str:
        params = {
            "q": text,
            "langpair": f"{self.LANG.get(src, src)}|{self.LANG.get(dst, dst)}",
        }
        try:
            r = requests.get(self.URL, params=params, timeout=timeout)
            r.raise_for_status()
            data = r.json()
        except requests.RequestException as e:
            raise EngineError(f"MyMemory 请求失败：{e}")
        except ValueError:
            raise EngineError("MyMemory 返回了无法解析的内容")

        if str(data.get("responseStatus", 200)) not in ("200", "0"):
            detail = data.get("responseDetails") or "接口返回异常"
            raise EngineError(f"MyMemory：{detail}")

        translated = (data.get("responseData") or {}).get("translatedText", "")
        if not translated:
            raise EngineError("MyMemory 没有返回译文")
        # 接口会把引号、撇号转义成 HTML 实体
        return html.unescape(translated)

    def translate(self, text: str, src: str, dst: str, cfg: dict) -> str:
        if not text.strip():
            return ""
        if src == "auto":
            raise EngineError("MyMemory 不支持自动检测源语言，请手动选择源语言，或改用 Google 引擎")
        timeout = cfg.get("timeout", 15)
        pieces = chunk_text(text, CHUNK)
        if len(pieces) == 1:
            return self._one(pieces[0], src, dst, timeout)
        return "".join(self._one(p, src, dst, timeout) for p in pieces)