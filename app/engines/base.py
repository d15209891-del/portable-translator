"""引擎基类与通用异常。"""
import re


class EngineError(Exception):
    """翻译引擎调用失败时抛出，message 直接展示给用户。"""


class BaseEngine:
    name = "base"
    # 大模型类引擎可以把术语表写进提示词，比占位符替换更可靠（能处理词形变化）
    supports_glossary_prompt = False

    def translate(self, text: str, src: str, dst: str, cfg: dict) -> str:
        """返回译文。失败抛 EngineError。"""
        raise NotImplementedError

    # 各引擎语言码映射在子类里实现；这里给默认（内部码直接使用）
    @staticmethod
    def map_lang(code: str) -> str:
        return code


LANG_NAME = {"zh": "中文", "ja": "日文", "en": "英文"}

# 提示词里最多列多少条术语，太多反而稀释注意力
MAX_PROMPT_TERMS = 60


def build_translation_system(src: str, dst: str, cfg: dict) -> str:
    """给大模型引擎的通用系统提示。

    这里不用"你是专业翻译"这种空话，而是把实际影响译文的约束写清楚：
    逐句忠实、保留换行和台词引号、专有名词按术语表、片段不要自作主张补全。
    """
    src_name = "自动检测" if src in ("auto", "") else LANG_NAME.get(src, src)
    dst_name = LANG_NAME.get(dst, dst)
    lines = [
        f"你是资深游戏与文学本地化译者。把用户给出的文本从{src_name}翻译成{dst_name}。",
        "要求：",
        "1. 逐句忠实原文，不增删信息，不解释、不加注、不写译名对照；",
        "2. 保留原文的换行、台词引号（「」『』“”）、省略号和标点风格；",
        "3. 人名、地名、专有名词按下方术语表处理；术语表没覆盖的，"
        "按原文读音或通行译法处理，不要生造；",
        "4. 如果原文是被截断的片段，就按片段翻译，不要自行补全或猜剧情；",
        "5. 只输出译文本身。",
    ]

    pairs = cfg.get("_glossary") or []
    if pairs:
        lines.append("术语表（原文 → 译文）：")
        for a, b in list(pairs)[:MAX_PROMPT_TERMS]:
            lines.append(f"- {a} → {b}")

    ctx = (cfg.get("_context") or "").strip()
    if ctx:
        # 上文只用来消歧（他/她、这/那），绝不能出现在译文里
        lines.append("上文（仅供理解指代关系，不要翻译，也不要复述）：")
        lines.append(ctx[-600:])

    return "\n".join(lines)



# 句子边界：中日文标点 + 英文句号（后面跟空白才算）
_SENT_SPLIT = re.compile(r"(?<=[。．！？!?…；;])")
_LATIN_SENT = re.compile(r"(?<=[.!?])\s+")
# 长句被迫硬切时的次级断点
_SOFT_SPLIT = re.compile(r"(?<=[、，,：:）)」』】》])")
# 太短的尾巴并回上一块：孤立的一两个字送翻只会得到离谱译文
_MIN_TAIL = 12


def _split_para(para: str, limit: int) -> list:
    """把一段（无换行）切成不超过 limit 的若干块，尽量落在句末。"""
    if len(para) <= limit:
        return [para]

    pieces = [p for p in _SENT_SPLIT.split(para) if p]
    # 英文句号后带空格的再切一刀，避免一整段英文只按句号切不动
    expanded = []
    for p in pieces:
        if len(p) > limit:
            expanded.extend(x for x in _LATIN_SENT.split(p) if x)
        else:
            expanded.append(p)
    pieces = expanded

    chunks, cur = [], ""
    for p in pieces:
        if len(p) > limit:
            # 单句超长：先按逗号类断点切
            soft = [x for x in _SOFT_SPLIT.split(p) if x]
            for s in soft:
                while len(s) > limit:
                    if cur:
                        chunks.append(cur)
                        cur = ""
                    chunks.append(s[:limit])
                    s = s[limit:]
                if len(cur) + len(s) > limit:
                    chunks.append(cur)
                    cur = ""
                cur += s
            continue
        if len(cur) + len(p) > limit:
            chunks.append(cur)
            cur = ""
        cur += p
    if cur:
        chunks.append(cur)
    return chunks


def chunk_text(text: str, limit: int = 1500) -> list:
    """把长文本切成不超过 limit 的片段，切点尽量落在句子边界。

    免费接口对单次请求长度有限制（Google 走 URL 时 ~2KB，
    MyMemory 单次 500 字节），不切会直接报 414/400。

    切法会直接影响译文质量：
    - 只在句末切，不从句子中间下刀（半句送翻最容易丢主语）
    - 段落之间的换行原样保留在块里，各引擎的换行处理才不会被抹平
    - 块尾过短的碎片并回上一块，避免孤立的一两个字被单独翻译
    """
    text = text or ""
    if not text.strip():
        return []
    if len(text) <= limit:
        return [text]

    chunks, cur = [], ""
    for para in text.split("\n"):
        para = para.strip()
        if not para:
            # 段落分隔：在块尾打一个换行标记，拼接时保留
            if cur and not cur.endswith("\n"):
                cur += "\n"
            continue
        for piece in _split_para(para, limit):
            if not cur:
                cur = piece
                continue
            # cur 末尾的 "\n" 是段落标记，不占正文长度
            body = cur[:-1] if cur.endswith("\n") else cur
            sep = "\n" if cur.endswith("\n") else ""
            if len(body) + len(sep) + len(piece) <= limit:
                cur = body + sep + piece
            else:
                chunks.append(cur.rstrip("\n"))
                cur = piece

    if cur:
        chunks.append(cur.rstrip("\n"))

    # 合并过短的块（最后一块特别短时并回上一块）
    if len(chunks) >= 2 and len(chunks[-1].strip()) < _MIN_TAIL:
        tail = chunks.pop()
        if len(chunks[-1]) + len(tail) <= limit * 1.15:
            chunks[-1] = chunks[-1].rstrip("\n") + tail
        else:
            chunks.append(tail)
    return chunks
