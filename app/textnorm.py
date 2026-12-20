"""文本预处理与译文质检：直接影响翻译准确率的公共工具。

实战里译错很少是引擎"笨"，多半是送进去的文本有问题：

1. 视觉小说 / 游戏对话框里一句话被硬换行切成三四行，逐行送翻会把
   句子切碎、主语和状语丢失，译文自然走形；
2. OCR 会插入零宽字符、全角空格、行首缩进，个别引擎会把它当成
   词边界，译出多余空格甚至断词；
3. 角色名、地名、专有名词被机翻按字面拆开（"Alice" → "爱丽丝" 还好，
   但自定义名字经常被译成一串音译）。

这里把这三件事统一处理，并给译文一个可解释的质量分：
分数低的译文宁可换引擎重试，也不要直接糊到用户脸上。
"""
import difflib
import re

# 中日文字符范围（含扩展 A、兼容区）
CJK_CLASS = "\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff"
_CJK_RE = re.compile(f"[{CJK_CLASS}]")
_KANA_RE = re.compile(r"[\u3040-\u30ff]")
_HAN_RE = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]")
_LATIN_RE = re.compile(r"[A-Za-z]")

# 句末：出现这些说明一句已经说完，下一行多半是新的一句
_TERMINAL = "。．.!?！？…‥：:；;」』）)】》〉\"'’”"
# 续行：出现这些说明句子没说完，下一行一定是同一句的后半截
_CONTINUE = "，、,；;：:（(「『【《〈—-"

_ZERO_WIDTH = dict.fromkeys(
    map(ord, "\u200b\u200c\u200d\u2060\ufeff\u00ad"), None)

# 术语占位符：用 ⟦n⟧，Google / DeepL / 各类 LLM 都倾向于原样保留
_PH_OPEN, _PH_CLOSE = "⟦", "⟧"


# ---------------------------------------------------------------------------
# 预处理
# ---------------------------------------------------------------------------
def normalize_source(text: str) -> str:
    """把一段待翻译文本整理成「引擎友好」的样子。

    - 去掉零宽字符、BOM、软连字符
    - 全角空格归一，行首行尾空白去掉
    - 把被硬换行切断的句子重新接起来（保留真正的段落分隔）
    """
    if not text:
        return ""
    t = text.translate(_ZERO_WIDTH).replace("\u00a0", " ").replace("\u3000", " ")
    t = t.replace("\r\n", "\n").replace("\r", "\n")

    lines = [ln.strip() for ln in t.split("\n")]
    out = []          # 已经拼好的行
    for ln in lines:
        if not ln:
            # 空行就是段落分隔，原样保留一个
            if out and out[-1] != "":
                out.append("")
            continue
        if out and out[-1] != "" and _should_join(out[-1], ln):
            out[-1] = _join(out[-1], ln)
        else:
            out.append(ln)

    t = "\n".join(out)
    # 标点前的多余空格（英文里也不该有）
    t = re.sub(r"[ \t]+([，。、；：！？,.;:!?])", r"\1", t)
    t = re.sub(r"[ \t]{2,}", " ", t)
    t = re.sub(r"\n{3,}", "\n\n", t)
    return t.strip()


def _should_join(prev: str, nxt: str) -> bool:
    """判断 next 是不是 prev 那句被换行截断的续行。"""
    if not prev:
        return False
    tail = prev[-1]
    # 上一行以续行标点结尾：一定是同一句
    if tail in _CONTINUE:
        return True
    # 上一行已经收句：新的一句
    if tail in _TERMINAL:
        return False
    # 明显是表格 / 菜单 / 单字标签，不要合并
    if len(prev) <= 4 or len(nxt) <= 1:
        return False
    # 中文/日文行没标点但长度够，基本可以判定是被换行截断的正文
    if _CJK_RE.search(prev) and len(prev) >= 8:
        return True
    # 英文行：上一行结尾没有标点，且首字母小写 → 续行
    if nxt[:1].islower():
        return True
    return False


def _join(prev: str, nxt: str) -> str:
    """拼接两行：中文直接相接，英文补一个空格，连字符断词去掉连字符。"""
    if prev.endswith("-") and nxt[:1].islower() and _LATIN_RE.match(nxt[:1] or " "):
        return prev[:-1] + nxt
    if _CJK_RE.search(prev[-1:]) and _CJK_RE.search(nxt[:1]):
        return prev + nxt
    return prev + " " + nxt


def similarity(a: str, b: str) -> float:
    """两段文本的相似度 0~1，用于挡住 OCR 抖动带来的重复翻译。"""
    a = (a or "").strip()
    b = (b or "").strip()
    if not a or not b:
        return 0.0
    if a == b:
        return 1.0
    return difflib.SequenceMatcher(None, a, b).ratio()


# ---------------------------------------------------------------------------
# 术语表：保护专有名词不被机翻拆解
# ---------------------------------------------------------------------------
def normalize_glossary(raw) -> list:
    """把用户填的术语表整理成 [(原文, 目标写法), ...]。

    支持两种来源：
    - 设置界面的多行文本："原文=译文" / "原文 -> 译文" / "原文,译文"
    - 配置文件里的列表：[{"from": "...", "to": "..."}] 或 ["原文=译文"]
    """
    pairs = []
    if isinstance(raw, str):
        for line in raw.splitlines():
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            for sep in ("=>", "->", "＝", "=", "\t", ",", "，", "|"):
                if sep in line:
                    a, b = line.split(sep, 1)
                    break
            else:
                continue
            a, b = a.strip(), b.strip()
            if a and b and a != b:
                pairs.append((a, b))
    elif isinstance(raw, (list, tuple)):
        for item in raw:
            if isinstance(item, dict):
                a = str(item.get("from", "")).strip()
                b = str(item.get("to", "")).strip()
            elif isinstance(item, str):
                a, b = item, ""
                for sep in ("=>", "->", "＝", "=", "\t", ",", "，", "|"):
                    if sep in item:
                        a, b = item.split(sep, 1)
                        a, b = a.strip(), b.strip()
                        break
            else:
                continue
            if a and b and a != b:
                pairs.append((a, b))
    # 长的先替换，避免 "Alice" 被 "Ali" 抢先吃掉
    pairs.sort(key=lambda p: len(p[0]), reverse=True)
    return pairs


def protect_terms(text: str, pairs) -> tuple:
    """把术语替换成占位符，返回 (带占位符的文本, 命中的术语列表)。"""
    if not text or not pairs:
        return text, []
    hit = []
    out = text
    for src_term, dst_term in pairs:
        if not src_term or src_term not in out:
            continue
        idx = len(hit)
        out = out.replace(src_term, f"{_PH_OPEN}{idx}{_PH_CLOSE}")
        hit.append(dst_term)
    return out, hit


def restore_terms(text: str, hit) -> str:
    """把占位符换回术语的目标写法。

    模型偶尔会给占位符加空格、换成方括号，这里放宽匹配。
    """
    if not text or not hit:
        return text
    out = text
    for i, dst_term in enumerate(hit):
        pattern = re.compile(
            rf"[{_PH_OPEN}\[［【(（]\s*{i}\s*[{_PH_CLOSE}\]］】)）]")
        out = pattern.sub(lambda _m, s=dst_term: s, out)
    return out


def expand_terms(text: str, pairs, honorifics=()) -> list:
    """把「术语 + 敬称」扩展成更长的替换项，长的排前面。

    「月宮あゆさん」整段占位、还原成术语表的译文，中文里就不会留
    「さん / くん」这种日文尾巴，也不会被机翻拆成两半。
    """
    if not pairs:
        return []
    out = []
    for src_term, dst_term in pairs:
        if not src_term:
            continue
        for hon in honorifics or ():
            if src_term + hon in text:
                out.append((src_term + hon, dst_term))
        out.append((src_term, dst_term))
    out.sort(key=lambda p: len(p[0]), reverse=True)
    return out


def mask_sequence(text: str, sequence) -> tuple:
    """按顺序把一组词替换成 ⟦0⟧ ⟦1⟧ …，返回 (带占位符的文本, 还原表)。

    sequence 是 [(原文, 还原成), ...]，用于把「术语表」和「自动识别的人名」
    合并成一次替换——分开替换会各自从 0 编号，还原时就串了。
    """
    if not text or not sequence:
        return text, []
    out = text
    restore = []
    for src_term, dst_term in sequence:
        if not src_term or src_term not in out:
            continue
        out = out.replace(src_term, f"{_PH_OPEN}{len(restore)}{_PH_CLOSE}")
        restore.append(dst_term)
    return out, restore


# ---------------------------------------------------------------------------
# 译文清洗与质检
# ---------------------------------------------------------------------------
_PREFIX_NOISE = re.compile(
    r"^\s*(译[文文]|翻译|译文如下|以下是译[文文]|Translation)\s*[:：]\s*", re.I)
# 术语占位符（评分时不算字数）
_PLACEHOLDER = re.compile(r"[⟦\[【(（]\s*\d+\s*[⟧\]】)）]")


def clean_translation(text: str) -> str:
    """去掉模型爱加的前后缀（"译文："、整段引号、多余空行）。"""
    if not text:
        return ""
    t = text.strip()
    t = _PREFIX_NOISE.sub("", t)
    # 整段被一对引号包住（模型有时会加）。
    # 只剥西文引号：日文台词的「」是原文格式，剥掉就丢语气了
    for lq, rq in (("“", "”"), ('"', '"')):
        if len(t) >= 2 and t.startswith(lq) and t.endswith(rq):
            inner = t[len(lq):-len(rq)]
            if lq not in inner and rq not in inner:
                t = inner.strip()
            break
    t = re.sub(r"\n{3,}", "\n\n", t)
    return t.strip()


def _target_ratio(text: str, lang: str) -> float:
    """译文里目标语言文字所占比例。"""
    if not text:
        return 0.0
    if lang == "zh":
        hits = len(_HAN_RE.findall(text))
    elif lang == "ja":
        hits = len(_KANA_RE.findall(text)) + len(_HAN_RE.findall(text))
    elif lang == "en":
        hits = len(_LATIN_RE.findall(text))
    else:
        return 1.0
    return hits / max(1, len(text))


def _source_ratio(text: str, lang: str) -> float:
    """译文里源语言文字所占比例（用来发现"根本没翻"）。"""
    if not text:
        return 0.0
    if lang == "ja":
        return len(_KANA_RE.findall(text)) / max(1, len(text))
    if lang == "zh":
        return len(_HAN_RE.findall(text)) / max(1, len(text))
    if lang == "en":
        return len(_LATIN_RE.findall(text)) / max(1, len(text))
    return 0.0


def quality_check(source: str, translated: str, src_lang: str, dst_lang: str):
    """给译文打分（0~1）并返回问题列表，分数越低越可疑。

    只在有明确证据时扣分，宁可放过也不要把正常译文判死。
    """
    problems = []
    t = (translated or "").strip()
    s = (source or "").strip()
    if not t:
        return 0.0, ["译文为空"]

    score = 1.0
    # 术语占位符 ⟦n⟧ 不算正文，评分时先摘掉
    t_m = _PLACEHOLDER.sub("", t)

    # 1) 原样返回（完全没翻）
    if s and t == s:
        return 0.0, ["与原文完全相同，疑似未翻译"]
    if s and similarity(s, t) >= 0.93 and _source_ratio(t, src_lang) > 0.5:
        score -= 0.45
        problems.append("与原文高度相似，疑似未翻译")

    # 2) 目标文字占比过低：译文里几乎没有目标语言的字符
    if dst_lang in ("zh", "ja", "en"):
        ratio = _target_ratio(t_m, dst_lang)
        need = 0.5
        if ratio < need:
            # 英文译文里的数字/符号很多时会误判，长度门槛挡一下
            if len(t_m) >= 6:
                score -= 0.3 * (1 - ratio / need)
                problems.append(f"目标文字占比偏低（{ratio:.0%}）")

    # 3) 源语言残留：中译里还留着一堆假名，基本等于没翻干净
    if src_lang == "ja" and dst_lang != "ja":
        kana = _source_ratio(t_m, "ja")
        if kana > 0.25 and len(t_m) > 4:
            score -= 0.35
            problems.append("译文里残留大量日文假名")
        elif kana > 0.4:
            # 很短的输出（比如只回了个「テスト」）也要拦：目标语言里
            # 不该出现这么多假名，这种情况基本就是没翻
            score -= 0.5
            problems.append("短译文仍是日文原文")
    if src_lang == "en" and dst_lang in ("zh", "ja"):
        if _target_ratio(t_m, dst_lang) < 0.4 and len(t_m) > 6:
            score -= 0.2
            problems.append("英文原文似乎没被译成目标语言")

    # 4) 长度比例离谱：一句话翻成十倍长，通常是模型开始"解释"
    if len(s) >= 4:
        ratio = len(t_m) / max(1, len(s))
        if ratio > 6 or ratio < 0.12:
            score -= 0.25
            problems.append(f"译文长度异常（{ratio:.1f}×）")

    # 5) 复读 / 崩坏：同一字符连续出现、同一短语反复
    if re.search(r"(.)\1{7,}", t_m):
        score -= 0.3
        problems.append("存在连续重复字符")
    if len(t_m) > 12:
        head = t_m[:8]
        if t_m.count(head) >= 4:
            score -= 0.3
            problems.append("存在重复片段")

    # 6) 解析失败留下的痕迹
    if "\ufffd" in t or "&quot;" in t or "&amp;" in t:
        score -= 0.2
        problems.append("译文含转义符或乱码")

    return max(0.0, min(1.0, score)), problems


# ---------------------------------------------------------------------------
# 中文译文排版：机翻常把日式引号、半角标点带过来，读起来"像机翻"
# ---------------------------------------------------------------------------
_ZH_QUOTES = str.maketrans({"「": "“", "」": "”", "『": "‘", "』": "’"})
# 中文（含中文引号）旁边的半角标点 → 全角
_ZH_PUNCT = (
    (re.compile(r"([\u3400-\u9fff，。！？：；、“”])\s*,\s*"), r"\1，"),
    (re.compile(r"([\u3400-\u9fff，。！？：；、“”])\s*!\s*"), r"\1！"),
    (re.compile(r"([\u3400-\u9fff，。！？：；、“”])\s*\?\s*"), r"\1？"),
    (re.compile(r"([\u3400-\u9fff，。！？：；、“”])\s*;\s*"), r"\1；"),
    (re.compile(r"([\u3400-\u9fff，。！？：；、“”])\s*:\s*"), r"\1："),
    (re.compile(r"([\u3400-\u9fff])\s*\.(?=\s|$)"), r"\1。"),
)
# 两个中文字符之间不该有空格（机翻常插一个）
_ZH_SPACE = re.compile(
    r"(?<=[\u3400-\u9fff，。！？：；、“”])\s+(?=[\u3400-\u9fff，。！？：；、“”])")


def polish_zh(text: str) -> str:
    """把中文译文里的日式引号、半角标点、莫名空格理顺。

    只动排版不改字词：读起来不像"机翻拼接"，也不影响术语与换行。
    """
    if not text:
        return text
    t = text.translate(_ZH_QUOTES)
    for pattern, repl in _ZH_PUNCT:
        t = pattern.sub(repl, t)
    t = _ZH_SPACE.sub("", t)
    return t
