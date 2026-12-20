"""剧情文本分句：把一句台词切成适合逐句翻译的小段，并保住台词引号。

为什么要在标点处断开：
- 免费机翻对长句的处理很不稳定，一句里逗号一多，经常把后半句的主语
  接错、或者把两个分句揉成一句；
- 视觉小说的一句台词常常是「A、B、C」三段并列，逐段翻再分行显示，
  读起来清楚，也方便对照原文。

断句规则（保守，避免切得太碎反而更差）：
1. 句末标点（。！？!?…；;）一定断；
2. 逗号（、，,）只在两侧子句都不太短时才断，避免「あ、はい」被拆成两段；
3. 台词引号「」『』整句保留：开引号跟着第一段，闭引号跟着最后一段；
4. 片段太多（超过上限）就放弃细分，整段翻——切太碎会额外增加请求。
"""
import re

from .textnorm import normalize_source

# 成对的引号/括号：只处理整行首尾的那种
_OPEN = "「『（(“\"【《〈"
_CLOSE = "」』）)”\"】》〉"

# 句末：中日文标点，或英文 . ! ? 后跟空白和下一个词
_SENT_END = re.compile(r"(?<=[。．！？!?…；;])\s*|(?<=[.!?])\s+(?=[A-Z「『“\"])")
# 分句：逗号类
_COMMA = re.compile(r"(?<=[、，,])\s*")

# 子句太短就不在逗号处断开（「あ、はい」「祐一くん、」这种）
# 8 字的门槛能挡住「人名+顿号」单独成行，又不至于把长台词并回一整句
MIN_CLAUSE = 8
# 整句太短也不折腾
MIN_SENT = 16
# 片段上限：超过就整段翻，避免一次台词发十几个请求
MAX_SEGMENTS = 8
# 超长文本不做逐句（走整段分块更稳）
MAX_CHARS = 700

# 逗号左边以这些结尾＝话没说完（助词 / て形 / 接续），在这里断会切出
# 「月宫亚由是」「我一直在等」这种半截句，宁可连上后半句一起翻
_OPEN_TAIL = (
    "は", "が", "を", "に", "で", "と", "も", "の", "へ", "や", "ば", "って",
    "て", "から", "まで", "より", "ので", "けど", "けれど", "なら", "たら",
    "ながら", "のに", "ため", "とき", "こと", "もの",
)


def _ends_open(clause: str) -> bool:
    """这句是不是还没说完（以助词 / 接续结尾）。"""
    t = clause.rstrip(" 　、，,")
    if not t:
        return True
    return t.endswith(_OPEN_TAIL)


def _split_commas(sentence: str) -> list:
    """在逗号处分句；遇到「没说完」的半句就并到下一段。"""
    parts = [x.strip() for x in _COMMA.split(sentence) if x and x.strip()]
    out = []
    for p in parts:
        if out and (_ends_open(out[-1]) or len(out[-1]) < MIN_CLAUSE):
            out[-1] = out[-1] + p
        else:
            out.append(p)
    return out



def _unwrap(line: str):
    """剥掉整行首尾的台词引号，返回 (开引号, 正文, 闭引号)。"""
    lq = rq = ""
    if line and line[0] in _OPEN:
        lq, line = line[0], line[1:]
    if line and line[-1] in _CLOSE:
        rq, line = line[-1], line[:-1]
    return lq, line, rq


def split_for_translation(text: str, comma: bool = True,
                          max_segments: int = MAX_SEGMENTS) -> list:
    """把文本切成逐句翻译的片段；不需要切时返回单元素列表。"""
    text = normalize_source(text)
    if not text.strip():
        return []
    if len(text) > MAX_CHARS:
        return [text]

    segments = []
    for line in text.split("\n"):
        line = line.strip()
        if not line:
            continue
        lq, body, rq = _unwrap(line)
        if not body.strip():
            continue

        pieces = [p.strip() for p in _SENT_END.split(body) if p and p.strip()]
        out = []
        for p in pieces:
            if comma and len(p) >= MIN_SENT:
                subs = _split_commas(p)
                if len(subs) > 1:
                    out.extend(subs)
                    continue
            out.append(p)

        if not out:
            continue
        if lq:
            out[0] = lq + out[0]
        if rq:
            out[-1] = out[-1] + rq
        segments.extend(out)

    if len(segments) <= 1 or len(segments) > max_segments:
        return [text]
    return segments

