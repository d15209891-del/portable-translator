"""豆包（火山方舟 Ark）接口，OpenAI Chat Completions 兼容协议。

- base_url 默认指向火山方舟：https://ark.cn-beijing.volces.com/api/v3
- model 填方舟的 Model ID 或推理接入点 ID
- 可选「联网搜索」：开启后带 web_search_options，由模型自行判断是否检索网页
"""
import requests
from .base import BaseEngine, EngineError, build_translation_system
from ..textnorm import clean_translation

DEFAULT_BASE = "https://ark.cn-beijing.volces.com/api/v3"


class DoubaoEngine(BaseEngine):
    name = "doubao"
    supports_glossary_prompt = True

    def translate(self, text: str, src: str, dst: str, cfg: dict) -> str:
        if not text.strip():
            return ""
        ec = cfg.get("engines", {}).get("doubao", {})
        key = ec.get("key", "").strip()
        model = ec.get("model", "").strip()
        if not key:
            raise EngineError(
                "还未填写豆包（方舟）API Key。\n"
                "方案一：设置→豆包→点「获取 Key（免费额度）」，申请后粘贴进来；\n"
                "方案二：把引擎切到「自动」，不需要任何 Key 也能翻译。")
        if not model:
            raise EngineError("还未填写模型 ID 或推理接入点 ID（可在方舟控制台「模型」页看到 Model ID）")

        base = (ec.get("api_base") or DEFAULT_BASE).rstrip("/")
        timeout = cfg.get("timeout", 15)
        use_web = bool(ec.get("web_search", False))

        payload = {
            "model": model,
            "messages": [
                {"role": "system", "content": build_translation_system(src, dst, cfg)},
                {"role": "user", "content": text},
            ],
            # 翻译要稳定不要发挥：温度压低，避免同一句每次译得不一样
            "temperature": 0.1,
        }
        # Chat API 兼容协议：顶层 web_search_options 传入空对象即启用内置联网搜索
        if use_web:
            payload["web_search_options"] = {}

        headers = {"Authorization": f"Bearer {key}", "Content-Type": "application/json"}

        try:
            r = requests.post(f"{base}/chat/completions", json=payload,
                              headers=headers, timeout=timeout)
            r.raise_for_status()
            data = r.json()
        except requests.RequestException as e:
            raise EngineError(f"豆包请求失败：{e}")
        except ValueError:
            raise EngineError("豆包返回了无法解析的内容")

        try:
            content = data["choices"][0]["message"]["content"]
        except (KeyError, IndexError, TypeError):
            raise EngineError("豆包返回结构异常：" + str(
                data.get("error", {}).get("message", "未知")))

        # 模型偶尔会加「译文：」前缀或整段引号，统一清掉
        out = clean_translation(content)
        if not out:
            raise EngineError("豆包返回了空译文")
        return out
