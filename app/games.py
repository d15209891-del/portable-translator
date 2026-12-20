"""游戏人名库：按游戏分别保存角色译名，翻译时自动生效。

为什么单独建库而不是全塞进术语表：
- 术语表是全局的，玩 A 游戏时的人名会去干扰 B 游戏的文本；
- 视觉小说人名量大（Kanon 十来个、长篇几十个），混在一起改起来很乱；
- 换游戏只要切一下「当前游戏」，各自的人名表互不影响。

存储：`data/games.json`
{
  "active": "Kanon",
  "games": {"Kanon": [["月宮あゆ", "月宫亚由"], ...]}
}
"""
import os
import re

from . import config

# 库里表示「不启用任何人名表」的名字
INACTIVE = "不启用"

_SEPS = ("=", "＝", "->", "→", "\t", "|")

_cache = {"mtime": None, "data": None}


def _path() -> str:
    return os.path.join(config.DATA_DIR, "games.json")


def parse_lines(text: str) -> list:
    """把「日文=中文」多行文本解析成 [(日文, 中文)]，忽略注释与空行。"""
    out = []
    for ln in (text or "").splitlines():
        ln = ln.strip()
        if not ln or ln.startswith("#"):
            continue
        for sep in _SEPS:
            if sep in ln:
                a, b = ln.split(sep, 1)
                a, b = a.strip(), b.strip()
                if a:
                    out.append((a, b))
                break
        else:
            out.append((ln, ""))
    # 去重（保留第一次出现）
    seen, uniq = set(), []
    for a, b in out:
        if a in seen:
            continue
        seen.add(a)
        uniq.append((a, b))
    return uniq


def to_lines(pairs) -> str:
    return "\n".join(f"{a}={b}" if b else a for a, b in pairs or [])


def _normalize(raw) -> list:
    """兼容多种历史写法：[[a,b]] / ["a=b"] / {a:b}。"""
    out = []
    if isinstance(raw, dict):
        for a, b in raw.items():
            if str(a).strip():
                out.append((str(a).strip(), str(b or "").strip()))
        return out
    for item in raw or []:
        if isinstance(item, (list, tuple)) and len(item) >= 2:
            a, b = str(item[0]).strip(), str(item[1]).strip()
            if a:
                out.append((a, b))
        elif isinstance(item, str):
            out.extend(parse_lines(item))
    return out


def load() -> dict:
    data = config.load_json(_path(), {})
    if not isinstance(data, dict):
        data = {}
    games = {}
    raw = data.get("games")
    if isinstance(raw, dict):
        for name, pairs in raw.items():
            n = str(name).strip()
            if n:
                games[n] = _normalize(pairs)
    active = str(data.get("active") or "").strip()
    return {"active": active, "games": games}


def save(data: dict) -> None:
    payload = {
        "active": str((data or {}).get("active") or ""),
        "games": {k: [[a, b] for a, b in v] for k, v in
                  ((data or {}).get("games") or {}).items()},
    }
    config.save_json(_path(), payload)
    _cache["mtime"] = None
    _cache["data"] = None


def list_games(data=None) -> list:
    data = data if data is not None else load()
    return sorted(data.get("games", {}).keys())


def pairs(data, name: str) -> list:
    return list((data.get("games") or {}).get(name) or [])


def active_pairs() -> list:
    """当前游戏的人名表；每次按文件修改时间判断是否需要重读。"""
    path = _path()
    try:
        mtime = os.path.getmtime(path)
    except OSError:
        return []
    if _cache["mtime"] != mtime or _cache["data"] is None:
        _cache["data"] = load()
        _cache["mtime"] = mtime
    data = _cache["data"]
    name = data.get("active") or ""
    if not name or name == INACTIVE:
        return []
    return pairs(data, name)


def set_active(name: str) -> None:
    data = load()
    data["active"] = INACTIVE if name == INACTIVE else str(name)
    save(data)


def import_preset(game: str) -> list:
    """按游戏名（模糊）取内置人名表，返回 [(日文, 中文)]。"""
    from .names import PRESETS

    g = (game or "").strip().lower()
    if not g:
        return []
    for key, pairs_ in PRESETS.items():
        k = key.lower()
        if g == k or g in k or k in g:
            return list(pairs_)
    # 「kanon」这种纯英文也认
    for key, pairs_ in PRESETS.items():
        k = key.lower().split()[0]
        if g == k or g in k:
            return list(pairs_)
    return []


def clean_name(text: str) -> str:
    """收拾引擎返回的人名译文：去引号/标点/多余空白，太长的截断。"""
    t = (text or "").strip()
    t = t.strip("「」『』\"'“”‘’《》【】()（）[] 　")
    t = re.sub(r"[\s]+", "", t)
    t = t.rstrip("。．.、，,！!？?；;：:")
    if len(t) > 8:
        t = t[:8]
    return t


def auto_translate(names_list, cfg: dict, on_each=None) -> dict:
    """把一批日文人名逐个翻成中文，返回 {日文: 中文}。

    单翻人名时关掉术语表和人名保护：否则占位符会把自己保护起来，
    翻出来还是原文。
    """
    from . import engines

    base = dict(cfg or {})
    base["glossary"] = []
    base["name_protect"] = False
    base["split_sentences"] = False

    out = {}
    for raw in names_list or []:
        name = str(raw).strip()
        if not name or name in out:
            continue
        try:
            zh = clean_name(engines.translate_text(name, "ja", "zh", base))
        except Exception:  # noqa: BLE001  单个失败不影响别人
            zh = ""
        # 还是假名/原文，说明没翻出来，留空等用户手填
        if zh and re.search(r"[\u3040-\u30ff]", zh):
            zh = ""
        out[name] = zh
        if on_each:
            try:
                on_each(name, zh)
            except Exception:  # noqa: BLE001
                pass
    return out
