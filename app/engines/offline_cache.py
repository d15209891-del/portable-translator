"""离线本地缓存：命中已翻译过的句子时直接返回，断网也能用。

缓存条目按 (src|dst|文本) 存储在 data/cache.json。未命中时抛出提示，
由上层回退到在线引擎；在线翻译成功后会把结果写回缓存。
"""
from .. import config
from .base import BaseEngine, EngineError

# 缓存条数上限：超出后按写入顺序丢最旧的，避免 cache.json 无限膨胀
MAX_ENTRIES = 4000


class OfflineCacheEngine(BaseEngine):
    name = "cache"

    @staticmethod
    def _key(src: str, dst: str, text: str) -> str:
        return f"{src}|{dst}|{text}"

    def lookup(self, src: str, dst: str, text: str):
        cache = config.load_json(config.CACHE_FILE, {})
        return cache.get(self._key(src, dst, text))

    def store(self, src: str, dst: str, text: str, translation: str) -> None:
        if not text or not translation:
            return
        cache = config.load_json(config.CACHE_FILE, {})
        if not isinstance(cache, dict):
            cache = {}
        cache[self._key(src, dst, text)] = translation
        while len(cache) > MAX_ENTRIES:
            cache.pop(next(iter(cache)))
        config.save_json(config.CACHE_FILE, cache)

    def translate(self, text: str, src: str, dst: str, cfg: dict) -> str:
        hit = self.lookup(src, dst, text)
        if hit:
            return hit
        raise EngineError("本地缓存中没有该句的记录，离线模式无法翻译；请联网使用在线引擎")
