"""人名识别与人名保护。

视觉小说里最容易被机翻毁掉的就是人名：同一个「月宮あゆ」在不同句子里
可能被译成「月宫阿尤 / 月宫鲇 / 月宫爱」，甚至被拆成「月宫」+「阿尤」
两半，和剧情文字粘在一起，读起来完全乱。

这里的做法：
1. 用户术语表里有的人名，优先按术语表的译法（占位符保护，不参与翻译）；
2. 没收录的人名，用「人名 + 敬称」这种高置信度特征识别出来，同样占位保护，
   翻译后原样还原成日文——宁可保留原名，也不要让机翻瞎猜；
3. 内置一份 Key 系作品（Kanon / ONE / Moon.）的常用译名表，一键载入术语表。

识别只认「Xさん / Xちゃん / Xくん / X様 / X先輩 / X先生 / X氏」这类结构，
不做「Xは」这种宽匹配：后者会把「ゲームは」也当成人名，反而更糟。
"""
import re

_KATA = r"[\u30a1-\u30f6\u30fc]"
_KANJI = r"[\u4e00-\u9fff]"
# 敬称：中日文混排时这些字跟在人名后面，中文译文里留着会很别扭
HONORIFICS = ("さん", "ちゃん", "くん", "君", "様", "さま", "先輩", "先生", "氏")
_HONOR = r"(?:" + "|".join(HONORIFICS) + r")"

# 片假名 2~8 字 + 敬称；汉字 2~4 字 + 敬称
_PATTERNS = (
    re.compile(rf"({_KATA}{{2,8}})(?={_HONOR})"),
    re.compile(rf"({_KANJI}{{2,4}})(?={_HONOR})"),
    re.compile(rf"({_KANJI}{{1,2}}[ぁ-ん]{{1,3}})(?={_HONOR})"),
)

# 明显不是人名的常见词（含敬称前的普通名词），避免误保护
_STOP = {
    "お客", "皆", "みんな", "自分", "相手", "先生方", "奥", "旦那", "子供", "大人",
    "学生", "生徒", "店員", "医者", "看護婦", "彼女", "彼氏", "友達", "家族",
}


def detect_names(text: str, exclude=()) -> list:
    """从一段文本里挑出高置信度的人名，返回去重后的列表。"""
    if not text:
        return []
    seen = []
    skip = {e for e in (exclude or []) if e}
    for pat in _PATTERNS:
        for m in pat.finditer(text):
            name = m.group(1)
            if name in skip or name in _STOP:
                continue
            if len(name) < 2:
                continue
            if name not in seen:
                seen.append(name)
    # 长的先替换，避免短名把长名切碎
    seen.sort(key=len, reverse=True)
    return seen


def name_masks(text: str, names_list, translate=None) -> list:
    """把「人名 + 敬称」组合成占位替换表，长的排前面。

    「月宮あゆさん」一起占位、还原成「月宮あゆ」：中文译文里就不会残留
    「さん」这种日文尾巴，也不会被机翻拆成「月宫」+「阿尤」。
    """
    out = []
    for name in names_list or []:
        repl = (translate or {}).get(name, name)
        for hon in HONORIFICS:
            if name + hon in text:
                out.append((name + hon, repl))
        out.append((name, repl))
    out.sort(key=lambda p: len(p[0]), reverse=True)
    return out


# 内置常用译名（Key 系三作主要角色，译名采用中文圈通行写法）
# 只是"起点"，用户可以在术语表里随时改；认不出来的人名会在翻译时原样保留日文。
PRESETS = {
    "Kanon": [
        ("月宮あゆ", "月宫亚由"),
        ("水瀬名雪", "水濑名雪"),
        ("川澄舞", "川澄舞"),
        ("美坂栞", "美坂栞"),
        ("沢渡真琴", "泽渡真琴"),
        ("倉田佐祐理", "仓田佐祐理"),
        ("天野美汐", "天野美汐"),
        ("相沢祐一", "相泽祐一"),
        ("美坂香里", "美坂香里"),
        ("久瀬", "久濑"),
        ("入江", "入江"),
    ],
    "ONE ～輝く季節へ～": [
        ("折原浩平", "折原浩平"),
        ("長森瑞佳", "长森瑞佳"),
        ("川名みさき", "川名美咲"),
        ("七瀬留美", "七濑留美"),
        ("里村茜", "里村茜"),
        ("椎名繭", "椎名茧"),
        ("氷上シュン", "冰上瞬"),
    ],
    "Moon.": [
        ("天沢郁未", "天泽郁未"),
    ],
}

PRESET_LABEL = "Kanon / ONE ～輝く季節へ～ / Moon."


def preset_lines(which=None) -> list:
    """把内置译名表展开成术语表的行（"原文=译文"）。"""
    out = []
    seen = set()
    for game, pairs in PRESETS.items():
        if which and game not in which:
            continue
        for a, b in pairs:
            if a in seen:
                continue
            seen.add(a)
            out.append(f"{a}={b}")
    return out
