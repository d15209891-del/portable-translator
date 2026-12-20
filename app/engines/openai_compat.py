"""OpenAI 兼容 Chat 接口（需 Key，可自定义 base_url 与模型）。

可对接 OpenAI、DeepSeek、通义、Kimi 等任何兼容 /chat/completions 协议的服务。
"""
import requests
from .base import BaseEngine, EngineError, build_translation_system
from ..textnorm import clean_translation


class OpenAICompatEngine(BaseEngine):
    name = "openai"
    supports_glossary_prompt = True

    def translate(self, text: str, src: str, dst: str, cfg: dict) -> str:
        if not text.strip():
            return ""
        ec = cfg.get("engines", {}).get("openai", {})
        key = ec.get("key", "").strip()
        if not key:
            raise EngineError("还未填写接口 Key，请在设置中填入")
        base = (ec.get("api_base") or "https://api.openai.com/v1").rstrip("/")
        model = ec.get("model", "gpt-4o-mini").strip()
        timeout = cfg.get("timeout", 15)

        payload = {
            "model": model,
            "messages": [
                {"role": "system", "content": build_translation_system(src, dst, cfg)},
                {"role": "user", "content": text},
            ],
            "temperature": 0.1,
        }
        headers = {"Authorization": f"Bearer {key}", "Content-Type": "application/json"}

        try:
            r = requests.post(f"{base}/chat/completions", json=payload,
                              headers=headers, timeout=timeout)
            r.raise_for_status()
            data = r.json()
        except requests.RequestException as e:
            raise EngineError(f"接口请求失败：{e}")
        except ValueError:
            raise EngineError("接口返回了无法解析的内容")

        try:
            content = data["choices"][0]["message"]["content"]
        except (KeyError, IndexError, TypeError):
            raise EngineError("接口返回结构异常：" + str(
                data.get("error", {}).get("message", "未知")))

        out = clean_translation(content)
        if not out:
            raise EngineError("接口返回了空译文")
        return out
