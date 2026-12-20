"""极轻量的源语言判断（只服务于不能自动检测源的免费接口）。

判断顺序（先强证据，后弱证据）：
1. 出现平假名 / 片假名 -> 日文（汉字里的「々」「ヶ」也算）
2. 只有汉字，但带日文专用标点（「」『』・）-> 日文
3. 只有汉字 -> 中文
4. 有拉丁字母 -> 英文
5. 其余（纯数字 / 符号）-> 英文

为什么要把「只有汉字的日文」单独挑出来：日语里「了解」「大丈夫」这类
汉字词句不带假名，按中文送进翻译接口会被当成中文原文直接返回，
用户看到的就是"没翻译"。
"""
import re

_KANA = re.compile(r"[\u3040-\u30ff]")
_HAN = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]")
_LATIN = re.compile(r"[A-Za-z]")
# 日文专用标点 / 记号
_JA_MARK = re.compile(r"[「」『』・〜～々〆ヶ〇]")
# 中文里常见、日文正文里几乎不出现的字（提高纯汉字判定的准确率）
_ZH_HINT = re.compile(r"[这那们说么着过还很没个吗呢吧啊哦您]")


def detect(text: str) -> str:
    t = (text or "").strip()
    if not t:
        return "en"
    if _KANA.search(t):
        return "ja"
    if _HAN.search(t):
        # 没有假名的日文：带日文标点，或明显不是中文用字
        if _JA_MARK.search(t) and not _ZH_HINT.search(t):
            return "ja"
        return "zh"
    if _LATIN.search(t):
        return "en"
    return "en"


def has_kana(text: str) -> bool:
    return bool(_KANA.search(text or ""))


def cjk_ratio(text: str) -> float:
    """中日文字符占比，用来判断 OCR 结果是不是有效正文。"""
    t = (text or "").strip()
    if not t:
        return 0.0
    return (len(_HAN.findall(t)) + len(_KANA.findall(t))) / max(1, len(t))
