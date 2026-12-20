"""自动找文字：从 OCR 行坐标里挑出「最像对话框」的一块区域。

为什么需要：
- 固定框要用户自己拉一次，换游戏/换分辨率还得再拉；
- 视觉小说的台词框位置很固定（屏幕下方一条），字多、行窄、成组出现，
  用「字符多 + 横向宽 + 偏下方」这三个特征就能稳定挑出来。

这里只做纯计算，输入是 ocr.recognize_lines 的结果，方便离线测试。
"""
import re

_CJK = r"\u3040-\u30ff\u4e00-\u9fff"


def _chars(text: str) -> int:
    """算了多少个「真字」（不算标点空格）。"""
    return len(re.findall(rf"[0-9A-Za-z{_CJK}]", text or ""))


def _median(vals):
    if not vals:
        return 16.0
    s = sorted(vals)
    return float(s[len(s) // 2])


def default_region(w: int, h: int):
    """什么都没识别出来时的兜底区域：屏幕下方居中的一大条。"""
    return (int(w * 0.06), int(h * 0.58), int(w * 0.94), int(h * 0.93))


def group_lines(lines) -> list:
    """把行按纵向相邻关系分组，返回 [{top,bottom,left,right,lines}]。"""
    ls = [l for l in (lines or []) if _chars(l.get("text", "")) >= 2]
    if not ls:
        return []
    med_h = _median([float(l.get("h", 16)) for l in ls])
    gap = max(10.0, med_h * 1.2)
    ls.sort(key=lambda l: (float(l.get("y", 0)), float(l.get("x", 0))))

    groups = []
    for l in ls:
        top = float(l.get("y", 0))
        bottom = top + float(l.get("h", med_h))
        left = float(l.get("x", 0))
        right = left + float(l.get("w", 0))
        for g in groups:
            # 纵向相邻（同一段台词的多行）就并进同一组
            if top <= g["bottom"] + gap and bottom >= g["top"] - gap:
                g["top"] = min(g["top"], top)
                g["bottom"] = max(g["bottom"], bottom)
                g["left"] = min(g["left"], left)
                g["right"] = max(g["right"], right)
                g["lines"].append(l)
                break
        else:
            groups.append({"top": top, "bottom": bottom, "left": left,
                           "right": right, "lines": [l]})
    return groups


def pick(lines, screen_w: int, screen_h: int):
    """返回 (区域, 文本)。区域是 (x1, y1, x2, y2)，文本按行用换行连接。"""
    screen_w = max(1, int(screen_w))
    screen_h = max(1, int(screen_h))
    groups = group_lines(lines)
    if not groups:
        return None, ""

    best, best_score = None, 0.0
    for g in groups:
        g["lines"].sort(key=lambda l: (float(l.get("y", 0)), float(l.get("x", 0))))
        text = "\n".join(str(l.get("text", "")).strip() for l in g["lines"]
                         if str(l.get("text", "")).strip())
        chars = _chars(text)
        width = g["right"] - g["left"]
        height = g["bottom"] - g["top"]
        if chars < 6 or width < 8 or height < 6:
            continue
        # 太窄的（竖排按钮、图标旁的字）和几乎空白的不当台词；
        # 竖排文字在视觉小说里几乎不用，宁可漏掉也别把按钮当台词翻
        if width < 40 or (width < screen_w * 0.18 and chars < 16):
            continue
        if height > width * 4:
            continue
        score = chars * (0.45 + 0.55 * min(1.0, width / screen_w))
        cy = (g["top"] + g["bottom"]) / 2.0
        if cy > screen_h * 0.5:
            score *= 1.25
        if cy > screen_h * 0.72:
            score *= 1.15
        # 占了半个屏幕的（设置菜单、整页说明）不要再放大
        if height > screen_h * 0.55:
            score *= 0.6
        if score > best_score:
            best, best_score = (g, text), score

    if not best:
        return None, ""
    g, text = best
    pad = 6
    box = (max(0, int(g["left"]) - pad), max(0, int(g["top"]) - pad),
           min(screen_w, int(g["right"]) + pad), min(screen_h, int(g["bottom"]) + pad))
    if box[2] - box[0] < 40 or box[3] - box[1] < 24:
        return None, ""
    return box, text


def same_region(a, b, tol: int = 24) -> bool:
    """两块区域差不多（避免每轮都轻微挪框、闪来闪去）。"""
    if not a or not b:
        return False
    return all(abs(int(x) - int(y)) <= tol for x, y in zip(a, b))


def text_only(lines) -> str:
    """只要文字（识别不到区域时兜底用）。"""
    ls = [l for l in (lines or []) if _chars(l.get("text", "")) >= 2]
    ls.sort(key=lambda l: (float(l.get("y", 0)), float(l.get("x", 0))))
    return "\n".join(str(l.get("text", "")).strip() for l in ls
                     if str(l.get("text", "")).strip())
