"""DeepL 接口（需填写 Key）。"""
import requests
from .base import BaseEngine, EngineError, chunk_text

# DeepL 单次请求正文上限约 128 KiB，这里按句切成 1200 字符，
# 既避开上限，也比整段塞进去更容易保持句间语气一致
CHUNK = 1200


class DeepLEngine(BaseEngine):
    name = "deepl"
    LANG = {"zh": "ZH", "ja": "JA", "en": "EN"}

    def _endpoint(self, ec: dict) -> str:
        """免费版 Key（以 :fx 结尾）必须走 api-free.deepl.com，否则 403。"""
        base = (ec.get("api_base") or "").strip().rstrip("/")
        key = ec.get("key", "").strip()
        if base:
            return base
        if key.endswith(":fx"):
            return "https://api-free.deepl.com"
        return "https://api.deepl.com"

    def _one(self, text: str, src: str, dst: str, timeout: float,
             base: str, key: str, context: str) -> str:
        form = {
            "text": text,
            "target_lang": self.LANG.get(dst, dst.upper()),
            # 保留原文换行，术语占位符不会被拆到两行
            "preserve_formatting": "1",
            "split_sentences": "1",
        }
        if src != "auto":
            form["source_lang"] = self.LANG.get(src, src.upper())
        # context 只影响译文选择（代词指代、语气），不会出现在结果里
        if context:
            form["context"] = context[:2000]
        headers = {"Authorization": f"DeepL-Auth-Key {key}"}

        try:
            r = requests.post(f"{base}/v2/translate", data=form,
                              headers=headers, timeout=timeout)
            if r.status_code == 403:
                raise EngineError(
                    "DeepL 拒绝了请求（403）：免费版 Key 请填写以「:fx」结尾的那种，"
                    "程序会自动改用 api-free.deepl.com。")
            r.raise_for_status()
            data = r.json()
        except requests.RequestException as e:
            raise EngineError(f"DeepL 请求失败：{e}")
        except ValueError:
            raise EngineError("DeepL 返回了无法解析的内容")

        translations = data.get("translations") or []
        if not translations:
            raise EngineError("DeepL 没有返回译文：" + str(data.get("message", "未知错误")))
        return "".join(t.get("text", "") for t in translations)

    def translate(self, text: str, src: str, dst: str, cfg: dict) -> str:
        if not text.strip():
            return ""
        ec = cfg.get("engines", {}).get("deepl", {})
        key = ec.get("key", "").strip()
        if not key:
            raise EngineError("还未填写 DeepL Key，请在设置中填入")
        base = self._endpoint(ec)
        timeout = cfg.get("timeout", 15)
        context = (cfg.get("_context") or "").strip()

        pieces = chunk_text(text, CHUNK)
        if len(pieces) == 1:
            return self._one(pieces[0], src, dst, timeout, base, key, context)
        out = []
        for i, p in enumerate(pieces):
            # 后续分块把前一块的结尾当作上下文，保持人称与语气连续
            ctx = context if i == 0 else (pieces[i - 1] or "")[-400:]
            out.append(self._one(p, src, dst, timeout, base, key, ctx))
        return "".join(out)
