"""屏幕 OCR：截图 → 轻量预处理 → 调用系统内置 WinRT OCR（PowerShell 子进程）。

不打包离线识别模型，复用 Win10 自带 OCR 引擎（已装 en-US / ja / zh-Hans-CN）。
"""
import json
import os
import re
import subprocess
import tempfile

from PIL import Image, ImageOps, ImageEnhance

from . import config


class OcrError(Exception):
    """OCR 不可用或识别失败时抛出。"""


# 内部语言码 -> WinRT OCR 语言标签
_OCR_LANG = {
    "ja": "ja",
    "zh": "zh-Hans-CN",
    "en": "en-US",
}

_CJK = r"\u3040-\u30ff\u4e00-\u9fff\u3000-\u303f\uff00-\uffef"

# 「像文字」的字符：假名 / 汉字 / 拉丁字母 / 数字
_MEANINGFUL = re.compile(r"[0-9A-Za-z\u3040-\u30ff\u4e00-\u9fff]")


def _ps1_path() -> str:
    return config.resource_path(os.path.join("app", "ocr_winrt.ps1"))


def _preprocess_scaled(img: Image.Image):
    """灰度 + 自动对比度 + 适度放大，返回 (处理后的图, 放大倍数)。

    放大倍数要记下来：WinRT 返回的坐标是放大后的，换算回原图才准。
    """
    g = img.convert("L")
    g = ImageOps.autocontrast(g)
    g = ImageEnhance.Contrast(g).enhance(1.4)
    w, h = g.size
    scale = 1.0
    if w < 1200:
        scale = 1.6
        g = g.resize((int(w * scale), int(h * scale)))
    return g.convert("RGB"), scale


def preprocess(img: Image.Image) -> Image.Image:
    """灰度 + 自动对比度 + 适度放大，提升细长文本条的识别率。"""
    return _preprocess_scaled(img)[0]


def _clean(text: str) -> str:
    """去掉系统 OCR 在日文/中文之间插入的多余空格，保留英文词内空格。"""
    text = text.replace("\u3000", " ").strip()
    # 两个 CJK 字符之间的空格直接删除
    text = re.sub(rf"(?<=[{_CJK}])\s+(?=[{_CJK}])", "", text)
    # CJK 与英文相邻处的空格删除
    text = re.sub(rf"(?<=[{_CJK}])\s+", "", text)
    text = re.sub(rf"\s+(?=[{_CJK}])", "", text)
    # 折叠剩余普通空白
    text = re.sub(r"[ \t]+", " ", text)
    return text.strip()


def is_meaningful(text: str) -> bool:
    """判断识别结果是不是真的文字。

    系统 OCR 在画面上只有图标、边框或文字太小的时候，会吐出
    「亠、、」这类纯噪声。这类结果如果继续送给翻译接口，只会
    得到一个「语言相同/无法翻译」的错误，并且每轮都重复一次。
    """
    t = (text or "").strip()
    if len(t) < 2:
        return False
    hits = len(_MEANINGFUL.findall(t))
    if hits < 2:
        return False
    return hits / len(t) >= 0.3


def _run_ps1(img: Image.Image, lang: str, timeout: int, json_mode: bool = False):
    """把图写成临时 png，调 PowerShell 跑系统 OCR，返回 stdout 文本。"""
    proc, scale = _preprocess_scaled(img)
    ps1 = _ps1_path()
    if not os.path.exists(ps1):
        raise OcrError("找不到 OCR 脚本（打包资源缺失）")

    ocr_lang = _OCR_LANG.get(lang, "ja")
    with tempfile.TemporaryDirectory() as tmp:
        png = os.path.join(tmp, "ocr.png")
        proc.save(png, "PNG")
        cmd = [
            "powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass",
            "-File", ps1, "-ImagePath", png, "-Lang", ocr_lang,
        ]
        if json_mode:
            cmd += ["-Json", "1"]
        try:
            # CREATE_NO_WINDOW：GUI 程序下不弹 PowerShell 黑色控制台窗口
            r = subprocess.run(cmd, capture_output=True, timeout=timeout,
                               creationflags=0x08000000)
        except subprocess.TimeoutExpired:
            raise OcrError("OCR 识别超时")
        except OSError as e:
            raise OcrError(f"无法启动 OCR 进程：{e}")

        text = r.stdout.decode("utf-8", errors="replace").strip()

        if not text and r.returncode != 0:
            err = r.stderr.decode("utf-8", errors="replace").strip()
            hint = err.splitlines()[-1] if err else f"退出码 {r.returncode}"
            raise OcrError(f"OCR 进程执行失败：{hint[:160]}")

    if text == "__OCR_UNAVAILABLE__":
        raise OcrError("系统未安装该语言的 OCR 识别包，请在系统语言设置中添加")
    return text, scale


def recognize(img: Image.Image, lang: str = "ja", timeout: int = 20) -> str:
    """识别 PIL 图像中的文字，返回清洗后的文本；失败抛 OcrError。"""
    text, _scale = _run_ps1(img, lang, timeout)
    if not text:
        return ""
    return _clean(text)


def recognize_lines(img: Image.Image, lang: str = "ja", timeout: int = 25) -> list:
    """识别文字并带上每行坐标，返回 [{"text", "x", "y", "w", "h"}]（原图坐标）。

    用于「自动找文字」：只有拿到坐标，才能判断画面里哪一块是对话框。
    """
    text, scale = _run_ps1(img, lang, timeout, json_mode=True)
    if not text:
        return []
    try:
        data = json.loads(text)
    except (ValueError, TypeError):
        return []
    if isinstance(data, dict):
        data = [data]
    out = []
    for it in data if isinstance(data, list) else []:
        try:
            t = _clean(str(it.get("t", "")))
            if not t:
                continue
            x = float(it.get("x", 0)) / scale
            y = float(it.get("y", 0)) / scale
            w = float(it.get("w", 0)) / scale
            h = float(it.get("h", 0)) / scale
        except (TypeError, ValueError):
            continue
        if w < 4 or h < 4:
            continue
        out.append({"text": t, "x": x, "y": y, "w": w, "h": h})
    return out

