"""Google 非官方免费端点（免密钥）。仅做文本翻译，不做任何内容过滤。"""
import requests
from .base import BaseEngine, EngineError, chunk_text

# 单次请求体上限：超过就分段，避免 URL 过长被端拒绝（414）
CHUNK = 1600
# 用 URL 传参的长度阈值，超过改用 POST 表单
POST_THRESHOLD = 900


class GoogleEngine(BaseEngine):
    name = "google"
    URL = "https://translate.googleapis.com/translate_a/single"

    def _one(self, text: str, src: str, dst: str, timeout: float) -> str:
        params = {
            "client": "gtx",
            "sl": "auto" if src == "auto" else src,
            "tl": dst,
            "dt": "t",
            "ie": "UTF-8",
            "oe": "UTF-8",
            "q": text,
        }
        try:
            if len(text) <= POST_THRESHOLD:
                r = requests.get(self.URL, params=params, timeout=timeout)
            else:
                r = requests.post(self.URL, data=params, timeout=timeout)
            r.raise_for_status()
            data = r.json()
        except requests.RequestException as e:
            raise EngineError(f"Google 请求失败：{e}")
        except ValueError:
            raise EngineError("Google 返回了无法解析的内容")

        if not data or not data[0]:
            raise EngineError("Google 没有返回译文")
        return "".join(seg[0] for seg in data[0] if seg and seg[0])

    def translate(self, text: str, src: str, dst: str, cfg: dict) -> str:
        if not text.strip():
            return ""
        timeout = cfg.get("timeout", 15)
        pieces = chunk_text(text, CHUNK)
        if len(pieces) == 1:
            return self._one(pieces[0], src, dst, timeout)
        out = [self._one(p, src, dst, timeout) for p in pieces]
        return "".join(out)