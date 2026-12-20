"""百度翻译开放平台（需 App ID 与密钥）。"""
import hashlib
import random

import requests

from .base import BaseEngine, EngineError, chunk_text

# 百度单次 q 上限约 6000 字节，按 1000 字符切分留足余量
CHUNK = 1000


class BaiduEngine(BaseEngine):
    name = "baidu"
    URL = "https://fanyi-api.baidu.com/api/trans/vip/translate"
    LANG = {"zh": "zh", "ja": "jp", "en": "en", "auto": "auto"}

    def _one(self, text: str, src: str, dst: str, app_id: str,
             app_key: str, timeout: float) -> str:
        salt = str(random.randint(32768, 65536))
        sign = hashlib.md5(f"{app_id}{text}{salt}{app_key}".encode("utf-8")).hexdigest()
        params = {
            "q": text,
            "from": self.LANG.get(src, src),
            "to": self.LANG.get(dst, dst),
            "appid": app_id,
            "salt": salt,
            "sign": sign,
        }
        try:
            r = requests.get(self.URL, params=params, timeout=timeout)
            r.raise_for_status()
            data = r.json()
        except requests.RequestException as e:
            raise EngineError(f"百度请求失败：{e}")
        except ValueError:
            raise EngineError("百度返回了无法解析的内容")

        if "error_code" in data:
            code = str(data["error_code"])
            msg = data.get("error_msg", "")
            if code in ("54003", "54005"):
                raise EngineError(f"百度调用过于频繁（{code}），请稍后再试或换成别的引擎")
            if code == "52001":
                raise EngineError("百度请求超时（52001），请重试")
            raise EngineError(f"百度错误 {code}：{msg}")
        result = data.get("trans_result") or []
        if not result:
            raise EngineError("百度没有返回译文")
        # 百度按原文换行拆成多条，这里原样拼回换行
        return "\n".join(item.get("dst", "") for item in result)

    def translate(self, text: str, src: str, dst: str, cfg: dict) -> str:
        if not text.strip():
            return ""
        ec = cfg.get("engines", {}).get("baidu", {})
        app_id = ec.get("app_id", "").strip()
        app_key = ec.get("app_key", "").strip()
        if not app_id or not app_key:
            raise EngineError("还未填写百度 App ID / 密钥，请在设置中填入")
        timeout = cfg.get("timeout", 15)

        pieces = chunk_text(text, CHUNK)
        if len(pieces) == 1:
            return self._one(pieces[0], src, dst, app_id, app_key, timeout)
        return "".join(self._one(p, src, dst, app_id, app_key, timeout)
                       for p in pieces)
