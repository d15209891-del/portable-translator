"""屏幕实时翻译浮层：框选游戏文本区 → 定时截屏 OCR → 联网翻译 → 置顶译文条。"""
import os
import time
import traceback
import threading
import tkinter as tk

from PIL import ImageGrab

from . import config, service, ocr, auto_region
from .engines import EngineError
from .langdetect import detect
from .textnorm import similarity

SELECT_COLOR = "#2dd4bf"
GRIP_COLOR = "#134e4a"
BAR_BG = "#1f2937"
BAR_FG = "#f9fafb"
# 抓握边框宽度（物理像素）：鼠标落在这一圈里就能按住拖动整个框。
# 2px 的线太细，实际根本点不中，所以画成一圈深色带，外沿还有青色细线。
GRIP = 10


def _grab(bbox):
    x1, y1, x2, y2 = bbox
    l, t = min(x1, x2), min(y1, y2)
    r, b = max(x1, x2), max(y1, y2)
    if r - l <= 12 or b - t <= 12:
        return None
    try:
        return ImageGrab.grab(bbox=(l, t, r, b), all_screens=True)
    except Exception:
        return None


def _grab_screen():
    """整屏截图：自动找文字模式用。"""
    try:
        return ImageGrab.grab(all_screens=True)
    except Exception:
        return None


class SelectorOverlay(tk.Toplevel):
    """全屏半透明遮罩，鼠标拖拽画出要识别的矩形区域。"""

    def __init__(self, master, on_select, on_cancel=None):
        super().__init__(master)
        self.on_select = on_select
        self.on_cancel = on_cancel
        self.attributes("-fullscreen", True)
        self.attributes("-topmost", True)
        self.attributes("-alpha", 0.25)
        self.overrideredirect(True)
        self.config(bg="black")

        self.canvas = tk.Canvas(self, bg="black", highlightthickness=0, cursor="cross")
        self.canvas.pack(fill="both", expand=True)
        # 拿到焦点，Esc 才能立刻取消（否则要先点一下遮罩）
        try:
            self.focus_force()
            self.canvas.focus_set()
        except tk.TclError:
            pass

        self._start = None
        self._rect = None
        self._closed = False
        self.canvas.bind("<ButtonPress-1>", self._down)
        self.canvas.bind("<B1-Motion>", self._drag)
        self.canvas.bind("<ButtonRelease-1>", self._up)
        self.bind("<Escape>", self._cancel)

    def _down(self, e):
        self._start = (e.x_root, e.y_root)
        self._sx, self._sy = e.x, e.y
        if self._rect:
            self.canvas.delete(self._rect)

    def _drag(self, e):
        if self._rect:
            self.canvas.delete(self._rect)
        self._rect = self.canvas.create_rectangle(
            self._sx, self._sy, e.x, e.y, outline=SELECT_COLOR, width=2)

    def _cancel(self, e=None):
        if self._closed:
            return
        self._closed = True
        try:
            self.destroy()
        except tk.TclError:
            pass
        if self.on_cancel:
            self.on_cancel()

    def _up(self, e):
        if self._closed or not self._start:
            return
        x1, y1 = self._start
        x2, y2 = e.x_root, e.y_root
        bbox = (min(x1, x2), min(y1, y2), max(x1, x2), max(y1, y2))
        self._closed = True
        try:
            self.destroy()
        except tk.TclError:
            pass
        if bbox[2] - bbox[0] > 12 and bbox[3] - bbox[1] > 12:
            self.on_select(bbox)
        elif self.on_cancel:
            self.on_cancel()


class TranslateOverlay:
    """选区边框窗 + 置顶译文条，后台线程轮询识别与翻译。"""

    def __init__(self, master, bbox, cfg, on_close, on_reselect=None, auto=False):
        self.master = master
        self.cfg = cfg
        self.on_close = on_close
        self.on_reselect = on_reselect
        # 自动找文字：每轮扫整屏，自己把框挪到台词上，用户不用框选
        self.auto = bool(auto)
        self._bar_rect = None
        self._auto_misses = 0
        # 自动翻译开关：关掉后只显示识别到的原文，想翻再点「译这句」
        self.auto_translate = bool(cfg.get("overlay_auto_translate", True))
        # 框内按住拖动：开一层几乎透明的窗口接住鼠标，能按住框内任意处拖
        self.grab_mode = bool(cfg.get("overlay_grab_mode", False))
        self._grab_win = None
        self._grab_off = None
        # 自动模式整屏识别时，要避开本程序自己的窗口（见 _blank_bar）
        self.exclude_rects = []

        self.bbox = list(bbox)
        self.paused = False
        self.running = True
        self.last_src = ""
        self.last_dst = ""
        # 同一句话连续失败几次后就放弃，避免每轮都重复请求、重复报错
        self._fails = {}
        # 待确认文本：游戏里文字是逐字显示的，半句话送翻必然出错，
        # 等同一段文字在若干次轮询里稳定下来再翻
        self._pending = ""
        self._pending_since = 0.0
        try:
            self.stable_delay = float(cfg.get("overlay_stable_delay", 0.9))
        except (TypeError, ValueError):
            self.stable_delay = 0.9
        self.stable_delay = max(0.3, min(3.0, self.stable_delay))
        try:
            self.interval = float(cfg.get("poll_interval", 1.5))
        except (TypeError, ValueError):
            self.interval = 1.5
        self.interval = max(0.6, min(8.0, self.interval))
        self.ocr_lang = cfg.get("ocr_lang", "ja")
        self.on_top = bool(cfg.get("overlay_on_top", True))
        self.font_size = int(cfg.get("overlay_font_size", 12))
        try:
            self.ratio = float(master.winfo_fpixels("1i")) / 96.0
        except Exception:  # noqa: BLE001
            self.ratio = 1.0
        self.ratio = max(1.0, min(2.5, self.ratio))

        self._build_frame()
        self._build_bar()
        self._place_bar()
        self._build_grab()

        self._thread = threading.Thread(target=self._loop, daemon=True)
        self._thread.start()

    # ------------------------------------------------------------- UI 构建
    def _build_frame(self):
        x, y, r, b = self.bbox
        w, h = max(40, r - x), max(24, b - y)
        self.win = tk.Toplevel(self.master)
        self.win.overrideredirect(True)
        self.win.attributes("-topmost", self.on_top)
        self.win.geometry(f"{w}x{h}+{x}+{y}")
        # magenta 作为透明色，只保留青色边框和把手
        self.win.attributes("-transparentcolor", "magenta")
        self.cv = tk.Canvas(self.win, bg="magenta", highlightthickness=0, bd=0)
        self.cv.pack(fill="both", expand=True)
        self._draw_frame(w, h)

        self.cv.bind("<Motion>", self._on_motion)
        self.cv.bind("<ButtonPress-1>", self._on_press)
        self.cv.bind("<B1-Motion>", self._on_drag)
        self.cv.bind("<ButtonRelease-1>", self._on_release)
        self._drag = None

    # 把手尺寸（物理像素）：够大才好点中
    HANDLE = 12

    def _draw_frame(self, w=None, h=None):
        """画抓握边框 + 四角四边共 8 个可拉伸把手。

        边框不是一根 2px 的线，而是一圈 10px 的深色带：鼠标落在带上就能
        按住拖动整框，落在青色小方块上是拉伸。2px 的线在实际屏幕上根本
        点不中，这是之前"拖不动框"的真正原因。
        """
        w = w or (self.bbox[2] - self.bbox[0])
        h = h or (self.bbox[3] - self.bbox[1])
        self.cv.delete("all")
        g = min(getattr(self, "GRIP", GRIP), max(3, w // 6), max(3, h // 6))
        # 四条深色带拼成闭合的框（太小的时候退化成细线，不影响识别）
        self.cv.create_rectangle(0, 0, w, g, fill=GRIP_COLOR, outline="")
        self.cv.create_rectangle(0, h - g, w, h, fill=GRIP_COLOR, outline="")
        self.cv.create_rectangle(0, 0, g, h, fill=GRIP_COLOR, outline="")
        self.cv.create_rectangle(w - g, 0, w, h, fill=GRIP_COLOR, outline="")
        # 内沿一条青色细线，标出真正的识别范围
        self.cv.create_rectangle(g, g, w - g, h - g, outline=SELECT_COLOR, width=1)
        s = getattr(self, "HANDLE", 12)
        # 四个角 + 四条边中点，画成实心小方块（拉伸用）
        spots = {
            "nw": (0, 0), "n": (w // 2 - s // 2, 0),
            "ne": (w - s, 0), "e": (w - s, h // 2 - s // 2),
            "se": (w - s, h - s), "s": (w // 2 - s // 2, h - s),
            "sw": (0, h - s), "w": (0, h // 2 - s // 2),
        }
        for _name, (hx, hy) in spots.items():
            self.cv.create_rectangle(hx, hy, hx + s, hy + s,
                                     fill=SELECT_COLOR, outline=SELECT_COLOR)

    def _zone(self, x, y):
        """判断鼠标落在把手 / 抓握带上返回方向；中间区域返回 None（点击穿透）。"""
        w = self.bbox[2] - self.bbox[0]
        h = self.bbox[3] - self.bbox[1]
        s = getattr(self, "HANDLE", 12)
        g = min(getattr(self, "GRIP", GRIP), max(3, w // 6), max(3, h // 6))
        near_l, near_r = x <= g, x >= w - g
        near_t, near_b = y <= g, y >= h - g
        # 四角：菱形一小块，拉伸两个方向
        if x <= s and y <= s:
            return "nw"
        if x >= w - s and y <= s:
            return "ne"
        if x <= s and y >= h - s:
            return "sw"
        if x >= w - s and y >= h - s:
            return "se"
        # 四边中点：只调一个方向
        if near_t or near_b:
            if abs(x - w / 2) <= s / 2:
                return "n" if near_t else "s"
        if near_l or near_r:
            if abs(y - h / 2) <= s / 2:
                return "w" if near_l else "e"
        # 抓握带剩下的部分：整框平移
        if near_l or near_r or near_t or near_b:
            return "move"
        return None

    _CURSOR = {"nw": "size_nwse", "se": "size_nwse", "ne": "size_nesw",
               "sw": "size_nesw", "n": "size_ns", "s": "size_ns",
               "w": "size_we", "e": "size_we", "move": "fleur"}

    def _on_motion(self, e):
        z = self._zone(e.x, e.y)
        try:
            self.cv.config(cursor=self._CURSOR.get(z, "arrow"))
        except tk.TclError:
            pass

    # ------------------------------------------------------------- 拖动 / 拉伸
    def _on_press(self, e):
        z = self._zone(e.x, e.y)
        if not z:
            return
        self._drag = {"zone": z, "start": (e.x_root, e.y_root),
                      "bbox": list(self.bbox)}
        self._stop_auto()

    def _on_drag(self, e):
        if not self._drag:
            return
        z = self._drag["zone"]
        x1, y1, x2, y2 = self._drag["bbox"]
        dx = e.x_root - self._drag["start"][0]
        dy = e.y_root - self._drag["start"][1]
        if z == "move":
            # 整个框跟着鼠标走，大小不变
            self.bbox = [x1 + dx, y1 + dy, x2 + dx, y2 + dy]
            self._apply_bbox()
            return
        if "w" in z:
            x1 += dx
        if "e" in z:
            x2 += dx
        if "n" in z:
            y1 += dy
        if "s" in z:
            y2 += dy
        # 最小尺寸，避免拉成一条线后再也点不中
        if x2 - x1 < 40:
            if "w" in z:
                x1 = x2 - 40
            else:
                x2 = x1 + 40
        if y2 - y1 < 24:
            if "n" in z:
                y1 = y2 - 24
            else:
                y2 = y1 + 24
        self.bbox = [x1, y1, x2, y2]
        self._apply_bbox()

    def _on_release(self, e):
        if not self._drag:
            return
        self._drag = None
        self._persist_bbox()

    def _apply_bbox(self):
        """把 self.bbox 应用到窗口与译文条。"""
        x1, y1, x2, y2 = self.bbox
        w, h = x2 - x1, y2 - y1
        try:
            self.win.geometry(f"{w}x{h}+{x1}+{y1}")
            self._draw_frame(w, h)
            self._place_bar()
            self._sync_grab()
        except tk.TclError:
            pass

    def _persist_bbox(self):
        """记住框的位置和大小，下次点「屏幕实时翻译」直接复用。"""
        self.cfg["overlay_bbox"] = [int(v) for v in self.bbox]
        config.save_config(self.cfg)

    def _stop_auto(self):
        """用户自己动过框，就不再自动找位置（不然会跟他抢）。"""
        if not self.auto:
            return
        self.auto = False
        try:
            self.state_var.set("已转固定框：可拖边框 / 拉把手调整")
        except tk.TclError:
            pass

    def _build_bar(self):
        self.bar = tk.Toplevel(self.master)
        self.bar.overrideredirect(True)
        self.bar.attributes("-topmost", self.on_top)
        self.bar.config(bg=BAR_BG)

        top = tk.Frame(self.bar, bg=BAR_BG)
        top.pack(fill="x", padx=8, pady=(6, 2))

        self.state_var = tk.StringVar(
            value="自动找文字中…（拖动框即转固定）" if self.auto else "实时翻译中…")
        state_lbl = tk.Label(top, textvariable=self.state_var, fg="#9ca3af", bg=BAR_BG,
                             font=("Microsoft YaHei UI", 9))
        state_lbl.pack(side="left")

        # 拖住译文条 = 移动整个选区（边框中间是点击穿透的，拖不动）
        self._move_off = None
        for w in (self.bar, top, state_lbl):
            w.bind("<ButtonPress-1>", self._bar_press)
            w.bind("<B1-Motion>", self._bar_drag)
            w.bind("<ButtonRelease-1>", self._bar_release)

        btn_kw = dict(bg="#374151", fg=BAR_FG, activebackground="#4b5563",
                      activeforeground="white", relief="flat", bd=0, padx=8)
        self.pause_btn = tk.Button(top, text="暂停", width=6, command=self._toggle_pause, **btn_kw)
        self.pause_btn.pack(side="right", padx=2)
        # 自动翻译开关：关掉后只显示识别到的原文，省流量也不会糊译文
        self.auto_btn = tk.Button(top, width=11, command=self._toggle_auto_translate, **btn_kw)
        self.auto_btn.pack(side="right", padx=2)
        # 框内按住拖动：默认关（中间点击穿透，不挡游戏），开了才接住鼠标
        self.grab_btn = tk.Button(top, width=11, command=self._toggle_grab, **btn_kw)
        self.grab_btn.pack(side="right", padx=2)
        tk.Button(top, text="译这句", width=7, command=self._force_translate,
                  **btn_kw).pack(side="right", padx=2)
        self._refresh_switch_buttons()
        self.top_btn = tk.Button(top, text="取消置顶" if self.on_top else "置顶",
                                 width=8, command=self._toggle_top, **btn_kw)
        self.top_btn.pack(side="right", padx=2)
        tk.Button(top, text="A-", width=4, command=lambda: self._change_font(-1), **btn_kw).pack(side="right", padx=2)
        tk.Button(top, text="A+", width=4, command=lambda: self._change_font(1), **btn_kw).pack(side="right", padx=2)
        if self.on_reselect:
            tk.Button(top, text="重选", width=6, command=self._reselect, **btn_kw).pack(side="right", padx=2)
        tk.Button(top, text="关闭", width=6, command=self.close, **btn_kw).pack(side="right", padx=2)

        self.dst_label = tk.Label(
            self.bar, text="", fg=BAR_FG, bg=BAR_BG, justify="left",
            wraplength=int(520 * self.ratio),
            font=("Microsoft YaHei UI", self.font_size))
        self.dst_label.pack(fill="x", padx=8, pady=(2, 8))

    def _place_bar(self):
        x, y, r, b = self.bbox
        self.bar.update_idletasks()
        bw = self.bar.winfo_reqwidth()
        bh = self.bar.winfo_reqheight()
        sw = self.master.winfo_screenwidth()
        sh = self.master.winfo_screenheight()
        bx = min(max(x, 0), max(sw - bw, 0))
        above = y - bh - 6
        below = b + 6
        if above >= 0:
            by = above
        elif below + bh <= sh:
            # 选区贴着屏幕顶部时放到下方，否则译文条会盖住识别区域，
            # 下一轮 OCR 就会把译文条自己识别进去，形成自我翻译的循环
            by = below
        else:
            by = max(0, min(above, sh - bh - 6))
        self.bar.geometry(f"{bw}x{bh}+{bx}+{by}")
        # 记下译文条在屏幕上的位置：自动模式整屏识别时要把这块涂掉，
        # 否则会把自己刚翻出来的中文再识别一遍，译文越翻越乱
        self._bar_rect = (bx, by, bx + bw, by + bh)

    # ------------------------------------------------------------- 拖动译文条移动选区
    # 边框中间是"点击穿透"的（透明色），所以移动整框靠拖译文条，
    # 拉伸靠四角/四边的青色小方块。
    def _bar_press(self, e):
        self._move_off = (e.x_root - self.bbox[0], e.y_root - self.bbox[1])

    def _bar_drag(self, e):
        if not self._move_off:
            return
        w = self.bbox[2] - self.bbox[0]
        h = self.bbox[3] - self.bbox[1]
        x = e.x_root - self._move_off[0]
        y = e.y_root - self._move_off[1]
        # 四边一起平移，否则拖动会把框越拖越小
        self.bbox = [x, y, x + w, y + h]
        self._apply_bbox()

    def _bar_release(self, e=None):
        if self._move_off:
            self._move_off = None
            self._persist_bbox()

    # ------------------------------------------------------------- 开关按钮
    def _refresh_switch_buttons(self):
        try:
            self.auto_btn.config(text="自动翻译:开" if self.auto_translate
                                 else "自动翻译:关",
                                 bg="#374151" if self.auto_translate else "#7f1d1d")
            self.grab_btn.config(text="框内拖动:开" if self.grab_mode
                                 else "框内拖动:关",
                                 bg="#7f1d1d" if self.grab_mode else "#374151")
        except tk.TclError:
            pass

    def _toggle_auto_translate(self):
        self.auto_translate = not self.auto_translate
        self.cfg["overlay_auto_translate"] = self.auto_translate
        config.save_config(self.cfg)
        self._refresh_switch_buttons()
        if self.auto_translate:
            self.state_var.set("自动翻译已开")
            # 关着的时候攒下的那一句，一开就补翻
            if self.last_src and not self.last_dst:
                self._force_translate()
        else:
            self.state_var.set("自动翻译已关：只显示原文，点「译这句」再翻")

    # ------------------------------------------------------------- 框内按住拖动
    def _build_grab(self):
        """框内按住拖动：开一层几乎全透明的窗口接住鼠标。

        框中间默认是透明色，在 Windows 上是"点击穿透"的，这样才不会挡住
        游戏里的选项和点击推进。要让"按住框内就能拖"，只能另外盖一层
        alpha≈0 的窗口接住鼠标——代价是这段时间点框内会落到本程序上，
        所以做成开关，默认关。
        """
        if not self.grab_mode:
            if self._grab_win is not None:
                try:
                    self._grab_win.destroy()
                except tk.TclError:
                    pass
                self._grab_win = None
            return
        if self._grab_win is not None:
            return
        g = tk.Toplevel(self.master)
        g.overrideredirect(True)
        g.attributes("-topmost", self.on_top)
        try:
            g.attributes("-alpha", 0.03)
        except tk.TclError:
            pass
        g.configure(bg="#000000")
        try:
            g.config(cursor="fleur")
        except tk.TclError:
            pass
        g.bind("<ButtonPress-1>", self._grab_press)
        g.bind("<B1-Motion>", self._grab_drag)
        g.bind("<ButtonRelease-1>", self._grab_release)
        self._grab_win = g
        self._sync_grab()

    def _sync_grab(self):
        gw = getattr(self, "_grab_win", None)
        if gw is None:
            return
        x1, y1, x2, y2 = self.bbox
        try:
            gw.geometry(f"{x2 - x1}x{y2 - y1}+{x1}+{y1}")
        except tk.TclError:
            pass

    def _grab_press(self, e):
        # 记下按下时鼠标在框内的偏移，拖动时框不会跳到鼠标位置
        self._grab_off = (e.x_root - self.bbox[0], e.y_root - self.bbox[1])
        self._stop_auto()

    def _grab_drag(self, e):
        if not self._grab_off:
            return
        w = self.bbox[2] - self.bbox[0]
        h = self.bbox[3] - self.bbox[1]
        x = e.x_root - self._grab_off[0]
        y = e.y_root - self._grab_off[1]
        self.bbox = [x, y, x + w, y + h]
        self._apply_bbox()

    def _grab_release(self, e=None):
        if self._grab_off:
            self._grab_off = None
            self._persist_bbox()

    def _toggle_grab(self):
        self.grab_mode = not self.grab_mode
        self.cfg["overlay_grab_mode"] = self.grab_mode
        config.save_config(self.cfg)
        self._build_grab()
        self._refresh_switch_buttons()
        self.state_var.set("框内按住即可拖动（此时框内点不到游戏）"
                           if self.grab_mode else "框内已恢复点击穿透")

    # ------------------------------------------------------------- 控制
    def _toggle_pause(self):
        self.paused = not self.paused
        self.pause_btn.config(text="继续" if self.paused else "暂停")
        self.state_var.set("已暂停" if self.paused else "实时翻译中…")

    def _toggle_top(self):
        self.on_top = not self.on_top
        for w in (self.win, self.bar, getattr(self, "_grab_win", None)):
            if w is None:
                continue
            try:
                w.attributes("-topmost", self.on_top)
            except tk.TclError:
                pass
        self.top_btn.config(text="取消置顶" if self.on_top else "置顶")
        self._persist()

    def _change_font(self, delta):
        self.font_size = max(8, min(28, self.font_size + delta))
        self.dst_label.config(font=("Microsoft YaHei UI", self.font_size))
        self._place_bar()
        self._persist()

    def _persist(self):
        self.cfg["overlay_on_top"] = self.on_top
        self.cfg["overlay_font_size"] = self.font_size
        config.save_config(self.cfg)

    def _reselect(self):
        self.close()
        if self.on_reselect:
            self.on_reselect()

    def close(self):
        self.running = False
        self._persist_bbox()
        for w in (self.win, self.bar, getattr(self, "_grab_win", None)):
            if w is None:
                continue
            try:
                w.destroy()
            except tk.TclError:
                pass
        if self.on_close:
            self.on_close()

    # ------------------------------------------------------------- 轮询
    def _loop(self):
        while self.running:
            if not self.paused:
                try:
                    if self.auto:
                        self._auto_round()
                    else:
                        img = _grab(self.bbox)
                        if img is not None:
                            src = ocr.recognize(img, self.ocr_lang)
                            if src:
                                self._consider(src)
                except ocr.OcrError as e:
                    self._safe_after(self._set_status, "OCR：" + str(e)[:40])
                except Exception as e:  # noqa: BLE001
                    self._log_error(e)
                    self._safe_after(self._set_status, "出错：" + type(e).__name__)
            time.sleep(self.interval)

    def _auto_round(self):
        """自动模式的一轮：整屏识别 → 挑出最像台词的一块 → 挪框 + 翻译。"""
        if not self.auto:
            return
        img = _grab_screen()
        if img is None:
            return
        self._blank_bar(img)
        lines = ocr.recognize_lines(img, self.ocr_lang)
        box, text = auto_region.pick(lines, img.width, img.height)
        if box:
            self._auto_misses = 0
            self._safe_after(self._set_auto_box, box)
        else:
            # 连续几轮找不到对话框，说明可能切到菜单/黑屏：保持原位，不清空译文
            self._auto_misses += 1
            if self._auto_misses == 3:
                self._safe_after(self._set_status, "没找到文字，检查游戏是否全屏/语言是否选对")
            return
        if text:
            self._consider(text)

    def _blank_bar(self, img):
        """把译文条 / 本程序自己的窗口涂白，避免把自己的文字识别进去。"""
        rects = []
        if self._bar_rect:
            rects.append(self._bar_rect)
        rects.extend(getattr(self, "exclude_rects", []) or [])
        for rect in rects:
            try:
                l, t, r, b = [int(v) for v in rect]
                l, t = max(0, l), max(0, t)
                r, b = min(img.width, r), min(img.height, b)
                if r > l and b > t:
                    img.paste((255, 255, 255), (l, t, r, b))
            except Exception:  # noqa: BLE001
                continue

    def _set_auto_box(self, box):
        if not self.running or not self.auto:
            return
        if auto_region.same_region(box, self.bbox, 24):
            return
        self.bbox = [int(v) for v in box]
        self._apply_bbox()

    def _consider(self, src: str):
        """决定这次识别结果要不要送去翻译。

        游戏里的台词是逐字刷出来的，如果每次 OCR 到一点就翻译，
        前半句会被当成完整句子译一遍，等整句出现再译一遍，译文来回跳。
        这里的规则是：
        - 和上次已译的句子几乎一样 → 跳过（挡住 OCR 抖动）
        - 和待确认文本相似（说明还在变）→ 等它稳定超过 stable_delay 再翻
        - 明显是另一句 → 立刻翻，不让用户等
        """
        if not ocr.is_meaningful(src):
            return  # 只有图标/边框时 OCR 会吐噪声，直接忽略

        if src == self.last_src:
            return
        if self.last_src and similarity(src, self.last_src) >= 0.96:
            # 同一句只差一两个字符（OCR 抖动），不再重复请求接口
            self.last_src = src
            return

        now = time.time()
        # 逐字显示时新文本往往是旧文本的延长（"私は" → "私はあなたの"），
        # 这种前缀关系相似度算出来不高，必须单独认出来
        same_line = bool(self._pending) and (
            similarity(src, self._pending) >= 0.75
            or src.startswith(self._pending)
            or self._pending.startswith(src))
        if same_line:
            self._pending = src
            if now - self._pending_since < self.stable_delay:
                return  # 文字还在增加，等它稳定
        else:
            self._pending = src
            self._pending_since = now

        self._handle_text(src)

    def _handle_text(self, src: str, force: bool = False):
        """一句话 → 译文。识别噪声、同语言文本都在这里拦掉。"""
        if not ocr.is_meaningful(src):
            return  # 双保险：_consider 已过滤，这里再挡一次

        src_lang = self.cfg.get("source", "auto")
        tgt_lang = self.cfg.get("target", "zh")
        lang = detect(src) if src_lang == "auto" else src_lang

        if lang == tgt_lang:
            # 画面上已经是目标语言，没必要（也翻不动）再送去翻译
            self.last_src, self.last_dst = src, src
            self._safe_after(self._update, src)
            return

        if not self.auto_translate and not force:
            # 自动翻译关着：只把识别到的原文显示出来，等人点「译这句」
            self.last_src = src
            self._safe_after(self._show_source, src)
            return

        try:
            # 上一句原文作为上下文，帮助模型判别人称和指代
            dst = service.do_translate(src, src_lang, tgt_lang, self.cfg,
                                       context=self.last_src)
        except EngineError as e:
            n = self._fails.get(src, 0) + 1
            self._fails[src] = n
            if n >= 3:
                self.last_src = src  # 这句放弃，等画面换下一句
            self._safe_after(self._set_status, "翻译失败：" + str(e).splitlines()[0][:36])
            return

        self._fails.pop(src, None)
        if not dst or not dst.strip():
            return
        self.last_src, self.last_dst = src, dst
        self._safe_after(self._update, dst)

    def _force_translate(self):
        """「译这句」：不管自动翻译开没开，都把当前这句翻一次。"""
        src = self.last_src or self._pending
        if not src:
            self.state_var.set("还没识别到文字，先把框对准台词")
            return
        self._set_status("译这一句…")
        threading.Thread(
            target=self._handle_text, args=(src,), kwargs={"force": True},
            daemon=True).start()

    def _show_source(self, src: str):
        if not self.running:
            return
        try:
            self.dst_label.config(text="原文：" + src, fg="#d1d5db")
            self.state_var.set("自动翻译已关：点「译这句」再翻")
            self._place_bar()
        except tk.TclError:
            pass

    def _safe_after(self, fn, *args):
        if not self.running:
            return
        try:
            self.master.after(0, fn, *args)
        except tk.TclError:
            pass

    def _log_error(self, e):
        try:
            log = os.path.join(config.DATA_DIR, "overlay-error.log")
            with open(log, "a", encoding="utf-8") as f:
                f.write(time.strftime("%Y-%m-%d %H:%M:%S") + "\n")
                f.write("".join(traceback.format_exception_only(type(e), e)) + "\n")
                f.write(traceback.format_exc() + "\n")
        except Exception:
            pass

    def _update(self, dst):
        if not self.running:
            return
        try:
            self.dst_label.config(text=dst, fg=BAR_FG)
            self.state_var.set("实时翻译中…")
            self._place_bar()
        except tk.TclError:
            pass

    def _set_status(self, msg):
        if not self.running:
            return
        try:
            self.state_var.set(msg)
        except tk.TclError:
            pass
