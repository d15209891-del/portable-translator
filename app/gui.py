"""Tkinter 本地图形界面（非网页）。"""
import os
import threading
import tkinter as tk
import webbrowser
from tkinter import ttk, messagebox, simpledialog

from . import config, service
from . import overlay
from . import engines
from . import games
from .engines import EngineError
from .installer_common import APP_VERSION

# 界面缩放选项：标签 -> 相对系统缩放基准的倍数
UI_SCALES = {
    "紧凑 85%": 0.85,
    "标准 100%": 1.0,
    "较大 115%": 1.15,
    "特大 130%": 1.3,
}

# 设计基准窗口（96dpi 下的逻辑尺寸），实际像素 = 该尺寸 × 系统缩放比例
BASE_W, BASE_H = 780, 580

# 翻译精度模式：标签 -> 配置值
ACCURACY_MODES = {
    "标准（单引擎，最快）": "balanced",
    "高精度（双引擎交叉校验）": "high",
}

# 屏幕识别的取词方式：标签 -> 是否自动找文字
AUTO_MODES = {
    "自动找文字（推荐，不用选框）": True,
    "固定框（记住位置，可拖动）": False,
}

# 屏幕识别语言：显示文字 -> 内部代码（界面上给人看的是文字，不是 ja/zh/en）
OCR_LANGS = {
    "日文": "ja",
    "中文": "zh",
    "英文": "en",
}


class TranslatorApp:
    def __init__(self, root: tk.Tk):
        self.root = root
        self.cfg = config.load_config()

        root.title(f"便携翻译器 {APP_VERSION}")
        # 780×580 是 100% 缩放下的尺寸；150% 屏幕上实际 1170×870 像素
        ratio = float(getattr(root, "pt_ratio", 1.0) or 1.0)
        sw, sh = root.winfo_screenwidth(), root.winfo_screenheight()
        w = min(int(BASE_W * ratio), int(sw * 0.94))
        h = min(int(BASE_H * ratio), int(sh * 0.9))
        root.geometry(f"{w}x{h}")
        root.minsize(min(int(660 * ratio), w), min(int(500 * ratio), h))

        ico = config.resource_path(os.path.join("assets", "icon.ico"))
        if os.path.exists(ico):
            root.iconbitmap(ico)

        self.overlay = None
        self.selector = None
        root.protocol("WM_DELETE_WINDOW", self._on_quit)

        self._build_ui()
        self._refresh_engine_options()

        # 快捷键：Ctrl+Enter / F5 直接翻译
        root.bind("<Control-Return>", self._hotkey_translate)
        root.bind("<F5>", self._hotkey_translate)
        self.src_text.bind("<Control-Return>", self._hotkey_translate)

        # 调试入口：环境变量 PT_AUTO_REGION="x1,y1,x2,y2" 时自动进入浮层
        auto = os.environ.get("PT_AUTO_REGION")
        if auto:
            try:
                box = tuple(int(v) for v in auto.split(","))
                self.root.after(600, lambda: self._on_region(box))
            except ValueError:
                pass

    def _hotkey_translate(self, _evt=None):
        self._on_translate()
        return "break"

    def _on_quit(self):
        if self.overlay:
            self.overlay.close()
        if self.selector:
            try:
                self.selector.destroy()
            except tk.TclError:
                pass
        self.root.destroy()

    # ------------------------------------------------------------------ UI
    def _build_ui(self):
        r = float(getattr(self.root, "pt_ratio", 1.0) or 1.0)
        pad = {"padx": int(9 * r), "pady": int(6 * r)}

        # 语言 / 引擎 行
        top = ttk.Frame(self.root)
        top.pack(fill="x", **pad)

        self.src_var = tk.StringVar()
        self.dst_var = tk.StringVar()
        self.engine_var = tk.StringVar(value=self.cfg["engine"])

        ttk.Label(top, text="源语言").pack(side="left")
        self.src_combo = ttk.Combobox(top, textvariable=self.src_var, width=9,
                                       state="readonly", values=self._lang_labels(allow_auto=True))
        self.src_combo.pack(side="left", padx=(int(4 * r), int(10 * r)))
        self.src_combo.bind("<<ComboboxSelected>>", lambda e: self._save_cfg())

        self.swap_btn = ttk.Button(top, text="⇄ 互换", command=self._swap_lang)
        self.swap_btn.pack(side="left", padx=int(2 * r))

        ttk.Label(top, text="目标语言").pack(side="left", padx=(int(8 * r), 0))
        self.dst_combo = ttk.Combobox(top, textvariable=self.dst_var, width=9,
                                      state="readonly",
                                      values=self._lang_labels(allow_auto=False))
        self.dst_combo.pack(side="left", padx=(int(4 * r), int(10 * r)))
        self.dst_combo.bind("<<ComboboxSelected>>", lambda e: self._save_cfg())

        self._sync_lang_vars()

        # 引擎行（单独一行，给引擎名足够宽度）
        eng = ttk.Frame(self.root)
        eng.pack(fill="x", **pad)
        ttk.Label(eng, text="引擎").pack(side="left")
        self.engine_combo = ttk.Combobox(eng, textvariable=self.engine_var, width=26,
                                          state="readonly")
        self.engine_combo.pack(side="left", padx=(int(4 * r), int(10 * r)))
        self.engine_combo.bind("<<ComboboxSelected>>", lambda e: (self._save_cfg(), self._update_engine_hint()))
        self.engine_hint = ttk.Label(eng, text="", foreground="#6b7280")
        self.engine_hint.pack(side="left")

        # 原文 / 译文
        body = ttk.Frame(self.root)
        body.pack(fill="both", expand=True, **pad)

        left = ttk.Frame(body)
        left.pack(side="left", fill="both", expand=True)
        ttk.Label(left, text="原文").pack(anchor="w")
        lf = ttk.Frame(left)
        lf.pack(fill="both", expand=True, pady=(int(4 * r), 0))
        self.src_text = tk.Text(lf, wrap="word", width=1, height=1, undo=True, font=("Microsoft YaHei UI", 11), spacing1=2, spacing3=2)
        lsb = ttk.Scrollbar(lf, orient="vertical", command=self.src_text.yview)
        self.src_text.configure(yscrollcommand=lsb.set)
        lsb.pack(side="right", fill="y")
        self.src_text.pack(side="left", fill="both", expand=True)

        right = ttk.Frame(body)
        right.pack(side="left", fill="both", expand=True, padx=(int(10 * r), 0))
        ttk.Label(right, text="译文").pack(anchor="w")
        rf = ttk.Frame(right)
        rf.pack(fill="both", expand=True, pady=(int(4 * r), 0))
        self.dst_text = tk.Text(rf, wrap="word", width=1, height=1, font=("Microsoft YaHei UI", 11), spacing1=2, spacing3=2)
        rsb = ttk.Scrollbar(rf, orient="vertical", command=self.dst_text.yview)
        self.dst_text.configure(yscrollcommand=rsb.set)
        rsb.pack(side="right", fill="y")
        self.dst_text.pack(side="left", fill="both", expand=True)

        # 按钮行：左边的按钮先占位，状态文字只拿剩下的宽度，不能把按钮挤掉
        bottom = ttk.Frame(self.root)
        bottom.pack(fill="x", **pad)

        ttk.Button(bottom, text="屏幕实时翻译",
                   command=self._start_screen).pack(side="left", padx=int(4 * r))

        self.status_var = tk.StringVar(value="就绪")
        ttk.Label(bottom, textvariable=self.status_var, width=22,
                  anchor="w").pack(side="left", padx=(int(8 * r), 0))

        ttk.Button(bottom, text="设置", command=self._open_settings).pack(side="right", padx=int(4 * r))
        ttk.Button(bottom, text="复制译文", command=self._copy_result).pack(side="right", padx=int(4 * r))
        ttk.Button(bottom, text="清空", command=self._clear).pack(side="right", padx=int(4 * r))
        ttk.Button(bottom, text="历史", command=self._open_history).pack(side="right", padx=int(4 * r))
        self.translate_btn = ttk.Button(bottom, text="翻译", command=self._on_translate)
        self.translate_btn.pack(side="right", padx=int(4 * r))

    def _status(self, msg: str):
        """状态栏只放一行短消息，超长截断，避免把旁边的按钮挤变形。"""
        if len(msg) > 22:
            msg = msg[:21] + "…"
        self.status_var.set(msg)

    def _refresh_engine_options(self):
        labels = [f"{k}｜{v['label']}" for k, v in config.ENGINES.items()]
        self.engine_combo["values"] = labels
        # 让下拉显示 label，实际值仍用 key：用单独映射
        self._engine_keys = list(config.ENGINES.keys())
        cur_label = config.ENGINES.get(self.cfg["engine"], {}).get("label", "")
        self.engine_combo.set(f"{self.cfg['engine']}｜{cur_label}")
        self._update_engine_hint()

    def _update_engine_hint(self):
        key = self._selected_engine()
        meta = config.ENGINES.get(key, {})
        if key == "auto":
            text = "免密钥，开箱即用"
        elif key == "cache":
            text = "只查本地已译句子"
        elif meta.get("needs_key"):
            text = "需在「设置」填 Key"
        else:
            text = "免密钥"
        self.engine_hint.config(text=text)

    # ------------------------------------------------------------- helpers
    @staticmethod
    def _lang_labels(allow_auto: bool) -> list:
        return [v for k, v in config.LANGUAGES.items()
                if allow_auto or k != "auto"]

    @staticmethod
    def _lang_code(label: str, default: str = "auto") -> str:
        for code, name in config.LANGUAGES.items():
            if name == label:
                return code
        return default

    def _sync_lang_vars(self):
        """把配置里的语言代码翻译成下拉框显示名。"""
        self.src_var.set(config.LANGUAGES.get(self.cfg["source"], "自动检测"))
        dst = self.cfg["target"]
        self.dst_var.set(config.LANGUAGES.get(dst, "中文") if dst != "auto" else "中文")

    def _selected_engine(self) -> str:
        val = self.engine_var.get()
        key = val.split("｜")[0].strip()
        return key if key in config.ENGINES else self.cfg["engine"]

    def _save_cfg(self):
        self.cfg["source"] = self._lang_code(self.src_var.get(), "auto")
        dst = self._lang_code(self.dst_var.get(), "zh")
        self.cfg["target"] = "zh" if dst == "auto" else dst
        self.cfg["engine"] = self._selected_engine()
        config.save_config(self.cfg)

    def _swap_lang(self):
        src = self._lang_code(self.src_var.get(), "auto")
        dst = self._lang_code(self.dst_var.get(), "zh")
        if src == "auto":
            self._status("源语言为自动检测，请先选定源语言")
            return
        self.src_var.set(config.LANGUAGES.get(dst, "中文"))
        self.dst_var.set(config.LANGUAGES.get(src, "英文"))
        self._save_cfg()

    def _clear(self):
        self.src_text.delete("1.0", "end")
        self.dst_text.delete("1.0", "end")
        self._status("就绪")

    def _copy_result(self):
        text = self.dst_text.get("1.0", "end").strip()
        if not text:
            return
        self.root.clipboard_clear()
        self.root.clipboard_append(text)
        self._status("译文已复制到剪贴板")

    # ------------------------------------------------------------- translate
    def _on_translate(self):
        source = self.src_text.get("1.0", "end").strip()
        src = self._lang_code(self.src_var.get(), "auto")
        dst = self._lang_code(self.dst_var.get(), "zh")
        if dst == "auto":
            messagebox.showwarning("提示", "目标语言不能为自动检测")
            return
        if not source:
            # 空输入不弹错误框，直接把焦点放回原文框
            self._status("请先在左边输入要翻译的文字")
            self.src_text.focus_set()
            return
        self._save_cfg()

        self.translate_btn.config(state="disabled")
        self._status("翻译中…")
        self.dst_text.delete("1.0", "end")

        thread = threading.Thread(
            target=self._worker, args=(source, src, dst), daemon=True)
        thread.start()

    def _worker(self, source: str, src: str, dst: str):
        try:
            result = service.do_translate(source, src, dst, self.cfg)
        except EngineError as e:
            self._post(self._on_error, str(e))
        except Exception as e:  # noqa: BLE001
            self._post(self._on_error, f"未知错误：{e}")
        else:
            self._post(self._on_success, src, dst, source, result)

    def _post(self, fn, *args):
        """从工作线程回到界面线程；窗口已关闭时安静退出。"""
        try:
            self.root.after(0, fn, *args)
        except (tk.TclError, RuntimeError):
            pass

    def _on_success(self, src, dst, source, result):
        self.dst_text.insert("1.0", result)
        service.add_history(src, dst, self._selected_engine(), source, result)
        if self._selected_engine() == "auto":
            used = engines.last_engine_used or "auto"
            base = used.split("·")[0]
            label = config.ENGINES.get(base, {}).get("label", base).split("（")[0]
            suffix = "·多引擎校验" if "·" in used else ""
            self._status(f"完成（{label}{suffix}）")
        else:
            self._status("翻译完成")
        self.translate_btn.config(state="normal")

    def _on_error(self, msg: str):
        self._status("出错了")
        messagebox.showerror("翻译失败", msg)
        self.translate_btn.config(state="normal")

    # ------------------------------------------------------------- settings
    def _start_screen(self, force_select: bool = False):
        """启动屏幕翻译。

        默认不用手动拉框：
        - 选「自动找文字」：整屏扫描，自己把框贴到台词上；
        - 选「固定框」：第一次自动定位到屏幕下方，之后记住你拖过的位置；
        - 点浮层上的「重选」才会出现手动框选。
        """
        if self.overlay or self.selector:
            return
        auto = bool(self.cfg.get("overlay_auto_region", False))
        if not force_select:
            bbox = self.cfg.get("overlay_bbox") or []
            try:
                b = [int(v) for v in bbox]
            except (TypeError, ValueError):
                b = []
            if len(b) == 4 and b[2] - b[0] >= 40 and b[3] - b[1] >= 24:
                self.overlay = overlay.TranslateOverlay(
                    self.root, b, self.cfg, on_close=self._overlay_closed,
                    on_reselect=lambda: self._start_screen(True), auto=auto)
                self._watch_self_window()
                return
            # 没有记录过位置：直接自动定位，不再逼用户拉框
            self.overlay = overlay.TranslateOverlay(
                self.root, self._default_bbox(), self.cfg,
                on_close=self._overlay_closed,
                on_reselect=lambda: self._start_screen(True), auto=True)
            self._watch_self_window()
            return
        self.selector = overlay.SelectorOverlay(
            self.root, on_select=self._on_region, on_cancel=self._selector_cancel)

    def _watch_self_window(self):
        """每秒把主窗位置告诉浮层：自动模式整屏识别时躲开自己。"""
        ov = self.overlay
        if not ov:
            return
        try:
            if self.root.winfo_ismapped() and self.root.state() != "iconic":
                x, y = self.root.winfo_rootx(), self.root.winfo_rooty()
                ov.exclude_rects = [[x, y, x + self.root.winfo_width(),
                                     y + self.root.winfo_height()]]
            else:
                ov.exclude_rects = []
            self.root.after(1200, self._watch_self_window)
        except tk.TclError:
            pass

    def _default_bbox(self) -> list:
        """默认框：屏幕下方居中的一条（视觉小说对话框的常见位置）。"""
        try:
            sw = self.root.winfo_screenwidth()
            sh = self.root.winfo_screenheight()
        except tk.TclError:
            sw, sh = 1280, 720
        return [int(sw * 0.06), int(sh * 0.58), int(sw * 0.94), int(sh * 0.93)]

    def _selector_cancel(self):
        self.selector = None

    def _on_region(self, bbox):
        self.selector = None
        self._save_cfg()
        self.cfg = config.load_config()
        self.cfg["overlay_bbox"] = [int(v) for v in bbox]
        config.save_config(self.cfg)
        self.overlay = overlay.TranslateOverlay(
            self.root, bbox, self.cfg,
            on_close=self._overlay_closed,
            on_reselect=lambda: self._start_screen(True))
        self._watch_self_window()

    def _overlay_closed(self):
        self.overlay = None

    def _open_settings(self):
        SettingsDialog(self.root, self.cfg, on_save=self._after_settings)

    def _after_settings(self):
        self.cfg = config.load_config()
        self._refresh_engine_options()
        self._sync_lang_vars()

    # ------------------------------------------------------------- history
    def _open_history(self):
        HistoryDialog(self.root)


class SettingsDialog(tk.Toplevel):
    """引擎密钥与接口设置。配置只保存在本地 data/config.json。"""

    def __init__(self, parent, cfg: dict, on_save=None):
        super().__init__(parent)
        self.cfg = cfg
        self.on_save = on_save
        self.title("引擎设置")
        self.transient(parent)
        r = float(getattr(parent, "pt_ratio", 1.0) or 1.0)

        self.vars = {}
        nb = ttk.Notebook(self)
        nb.pack(fill="both", expand=True, padx=10, pady=10)

        # DeepL
        self._make_page(nb, "deepl", ["key"], {"key": "DeepL Key"})
        # OpenAI 兼容
        self._make_page(nb, "openai",
                        ["key", "api_base", "model"],
                        {"key": "Key", "api_base": "接口地址(base_url)", "model": "模型名"})
        # 豆包 / 火山方舟
        self._doubao_page(nb)
        # 百度
        self._make_page(nb, "baidu", ["app_id", "app_key"],
                        {"app_id": "App ID", "app_key": "密钥"})
        # 翻译精度与术语表
        self._accuracy_page(nb)
        # 自己的游戏人名库
        self._game_page(nb)
        # 屏幕实时翻译
        self._screen_page(nb)
        # 界面显示比例
        self._ui_page(nb)

        bar = ttk.Frame(self)
        bar.pack(fill="x", padx=10, pady=8)
        ttk.Button(bar, text="保存", command=self._save).pack(side="right")
        ttk.Button(bar, text="关闭", command=self.destroy).pack(side="right", padx=6)

        # 尺寸跟着内容走：150% 缩放下字号变大，固定 500×470 会把内容挤出去
        self.update_idletasks()
        w = max(self.winfo_reqwidth(), int(430 * r))
        h = max(self.winfo_reqheight(), int(380 * r))
        sw, sh = self.winfo_screenwidth(), self.winfo_screenheight()
        self.geometry(f"{min(w, int(sw * 0.9))}x{min(h, int(sh * 0.9))}")

    def _make_page(self, nb, engine, fields, labels):
        page = ttk.Frame(nb)
        nb.add(page, text=config.ENGINES[engine]["label"].split("（")[0])
        ec = self.cfg["engines"][engine]
        for i, f in enumerate(fields):
            ttk.Label(page, text=labels[f]).grid(row=i, column=0, sticky="w",
                                                  padx=10, pady=8)
            var = tk.StringVar(value=ec.get(f, ""))
            self.vars[(engine, f)] = var
            ttk.Entry(page, textvariable=var, width=34, show="*" if f in
                      ("key", "app_key") else "").grid(row=i, column=1, padx=10)

    def _doubao_page(self, nb):
        page = ttk.Frame(nb)
        nb.add(page, text="豆包")
        ec = self.cfg["engines"]["doubao"]
        self.doubao_vars = {}
        fields = [
            ("key", "豆包 API Key", True),
            ("model", "模型 ID / 接入点 ID", False),
            ("api_base", "接口地址(可留空=方舟默认)", False),
        ]
        for i, (f, label, secret) in enumerate(fields):
            ttk.Label(page, text=label).grid(row=i, column=0, sticky="w", padx=10, pady=8)
            var = tk.StringVar(value=ec.get(f, ""))
            ttk.Entry(page, textvariable=var, width=34,
                      show="*" if secret else "").grid(row=i, column=1, padx=10)
            self.doubao_vars[f] = var
        self.doubao_web = tk.BooleanVar(value=bool(ec.get("web_search", False)))
        ttk.Checkbutton(page, text="启用联网搜索（模型自行判断是否检索网页）",
                        variable=self.doubao_web).grid(row=3, column=0, columnspan=2,
                                                       sticky="w", padx=10, pady=8)

        # 一键接入：Key 与模型 ID 都要在方舟控制台申请，这里直接给入口
        links = ttk.Frame(page)
        links.grid(row=4, column=0, columnspan=2, sticky="w", padx=6, pady=2)
        ttk.Button(links, text="获取 Key（免费额度）",
                   command=lambda: webbrowser.open(config.ARK_CONSOLE_URL)).pack(side="left")
        ttk.Button(links, text="查看模型 ID",
                   command=lambda: webbrowser.open(config.ARK_MODEL_URL)).pack(side="left", padx=6)
        self.test_btn = ttk.Button(links, text="测试连接", command=self._test_doubao)
        self.test_btn.pack(side="left")

        ttk.Label(page,
                  text="新用户每个模型有 50 万 tokens 免费额度，Key 只需要申请一次。\n"
                       "不填 Key 也能用：把引擎切到「自动」，程序会自己走免费接口。",
                  foreground="#6b7280", justify="left").grid(
            row=5, column=0, columnspan=2, sticky="w", padx=10, pady=8)

    def _doubao_cfg(self) -> dict:
        ec = {
            "key": self.doubao_vars["key"].get().strip(),
            "model": self.doubao_vars["model"].get().strip(),
            "api_base": self.doubao_vars["api_base"].get().strip(),
            "web_search": self.doubao_web.get(),
        }
        tmp = dict(self.cfg)
        tmp["engines"] = dict(self.cfg.get("engines", {}))
        tmp["engines"]["doubao"] = ec
        return tmp

    def _test_doubao(self):
        """在后台线程里发请求，避免密钥配错时整个设置窗卡住十几秒。"""
        from .engines.doubao import DoubaoEngine

        cfg = self._doubao_cfg()
        self.test_btn.config(state="disabled", text="测试中…")

        def work():
            try:
                out = DoubaoEngine().translate("こんにちは、いい天気ですね。", "ja", "zh", cfg)
            except EngineError as e:
                self._post_test(False, str(e))
            except Exception as e:  # noqa: BLE001
                self._post_test(False, f"未知错误：{e}")
            else:
                self._post_test(True, out)

        threading.Thread(target=work, daemon=True).start()

    def _post_test(self, ok, payload):
        try:
            self.after(0, self._after_test, ok, payload)
        except tk.TclError:
            pass

    def _after_test(self, ok, payload):
        try:
            self.test_btn.config(state="normal", text="测试连接")
        except tk.TclError:
            return
        if ok:
            messagebox.showinfo(
                "连接成功",
                f"豆包接口可用。\n\n测试句：こんにちは、いい天気ですね。\n返回译文：{payload}",
                parent=self)
        else:
            messagebox.showerror("连接失败", payload, parent=self)

    def _accuracy_page(self, nb):
        """精度模式 + 术语表：直接影响译文准确率的两项设置。"""
        page = ttk.Frame(nb)
        nb.add(page, text="翻译精度")

        ttk.Label(page, text="精度模式").grid(row=0, column=0, sticky="nw",
                                          padx=10, pady=(12, 4))
        self.acc_var = tk.StringVar(value=self._accuracy_label())
        ttk.Combobox(page, textvariable=self.acc_var, width=26, state="readonly",
                     values=list(ACCURACY_MODES.keys())).grid(
            row=0, column=1, sticky="w", padx=10, pady=(12, 4))

        ttk.Label(page,
                  text="标准：只用当前引擎，响应最快。\n"
                       "高精度：自动模式下同时问 Google 和 MyMemory，\n"
                       "两边打分取更高的（多一次请求，慢约 0.5 秒）。",
                  foreground="#6b7280", justify="left").grid(
            row=1, column=0, columnspan=2, sticky="w", padx=10, pady=(0, 10))

        ttk.Label(page, text="术语表").grid(row=2, column=0, sticky="nw",
                                        padx=10, pady=4)
        self.glossary_text = tk.Text(page, width=36, height=6, wrap="none",
                                     font=("Consolas", 10))
        self.glossary_text.grid(row=2, column=1, padx=10, pady=4, sticky="ew")
        self.glossary_text.insert("1.0", self._glossary_text())
        sb = ttk.Scrollbar(page, orient="vertical", command=self.glossary_text.yview)
        sb.grid(row=2, column=2, sticky="ns", pady=4)
        self.glossary_text.config(yscrollcommand=sb.set)

        ttk.Label(page,
                  text="每行一条，写成「原文=译文」，例如：\n"
                       "アリス=爱丽丝\n"
                       "作用是固定人名 / 地名的译法，不让机翻按字面拆开。\n"
                       "可以留空；# 开头的行当作注释忽略。",
                  foreground="#6b7280", justify="left").grid(
            row=3, column=0, columnspan=3, sticky="w", padx=10, pady=(4, 6))

        ttk.Separator(page, orient="horizontal").grid(
            row=4, column=0, columnspan=3, sticky="ew", padx=10, pady=4)

        # ---- 分句 / 人名保护：galgame 剧情不出错的关键开关
        self.split_var = tk.BooleanVar(value=bool(self.cfg.get("split_sentences", True)))
        self.comma_var = tk.BooleanVar(value=bool(self.cfg.get("split_on_comma", True)))
        self.name_var = tk.BooleanVar(value=bool(self.cfg.get("name_protect", True)))

        ttk.Checkbutton(page, text="分句翻译：一句话一段，译文分行显示（推荐）",
                        variable=self.split_var).grid(
            row=5, column=0, columnspan=3, sticky="w", padx=10, pady=2)
        ttk.Checkbutton(page, text="长句在逗号处也断开，逗号小句各自成行",
                        variable=self.comma_var).grid(
            row=6, column=0, columnspan=3, sticky="w", padx=10, pady=2)
        ttk.Checkbutton(page, text="保护人名：人名不参与翻译，避免译错 / 串行",
                        variable=self.name_var).grid(
            row=7, column=0, columnspan=3, sticky="w", padx=10, pady=2)

        ttk.Button(page, text="载入内置人名表（Kanon / ONE / Moon）",
                   command=self._load_presets).grid(
            row=8, column=0, columnspan=2, sticky="w", padx=10, pady=(6, 2))
        ttk.Label(page,
                  text="内置表就是常见汉化写法，载入后可在上面直接改；重复的条目不重复添加。",
                  foreground="#6b7280", justify="left", wraplength=420).grid(
            row=9, column=0, columnspan=3, sticky="w", padx=10, pady=(0, 10))
        page.columnconfigure(1, weight=1)

    def _load_presets(self):
        """把内置人名表合并进术语表输入框（已存在的原文不重复加）。"""
        from .names import PRESET_LABEL, preset_lines

        cur = self.glossary_text.get("1.0", "end")
        have = set()
        for ln in cur.splitlines():
            ln = ln.strip()
            if not ln or ln.startswith("#"):
                continue
            sep = "=" if "=" in ln else ("＝" if "＝" in ln else None)
            if sep:
                have.add(ln.split(sep, 1)[0].strip())
        add = [ln for ln in preset_lines()
               if ln.split("=", 1)[0].strip() not in have]
        if not add:
            self.glossary_text.see("end")
            return
        body = cur if cur.endswith("\n") or not cur.strip() else cur + "\n"
        if "# 内置人名表：%s" % PRESET_LABEL not in body:
            body += "# 内置人名表：%s\n" % PRESET_LABEL
        body += "\n".join(add) + "\n"
        self.glossary_text.delete("1.0", "end")
        self.glossary_text.insert("1.0", body)
        self.glossary_text.see("end")

    def _accuracy_label(self) -> str:
        cur = str(self.cfg.get("accuracy", "balanced")).lower()
        for label, val in ACCURACY_MODES.items():
            if val == cur:
                return label
        return list(ACCURACY_MODES.keys())[0]

    def _glossary_text(self) -> str:
        from .textnorm import normalize_glossary
        pairs = normalize_glossary(self.cfg.get("glossary"))
        return "\n".join(f"{a}={b}" for a, b in pairs)

    def _ocr_label(self) -> str:
        cur = str(self.cfg.get("ocr_lang", "ja"))
        for label, code in OCR_LANGS.items():
            if code == cur:
                return label
        return "日文"

    def _auto_label(self) -> str:
        cur = bool(self.cfg.get("overlay_auto_region", True))
        for label, val in AUTO_MODES.items():
            if val is cur:
                return label
        return list(AUTO_MODES.keys())[0]

    def _screen_page(self, nb):
        page = ttk.Frame(nb)
        nb.add(page, text="屏幕翻译")
        self.screen_vars = {}

        ttk.Label(page, text="识别语言").grid(row=0, column=0, sticky="w", padx=10, pady=8)
        ocr_var = tk.StringVar(value=self._ocr_label())
        ttk.Combobox(page, textvariable=ocr_var, width=12, state="readonly",
                     values=list(OCR_LANGS.keys())).grid(row=0, column=1, padx=10)
        self.screen_vars["ocr_lang"] = ocr_var

        ttk.Label(page, text="轮询间隔(秒)").grid(row=1, column=0, sticky="w", padx=10, pady=8)
        int_var = tk.StringVar(value=str(self.cfg.get("poll_interval", 1.5)))
        ttk.Entry(page, textvariable=int_var, width=12).grid(row=1, column=1, padx=10)
        self.screen_vars["poll_interval"] = int_var

        ttk.Label(page, text="稳定延时(秒)").grid(row=2, column=0, sticky="w", padx=10, pady=8)
        stable_var = tk.StringVar(value=str(self.cfg.get("overlay_stable_delay", 0.9)))
        ttk.Entry(page, textvariable=stable_var, width=12).grid(row=2, column=1, padx=10)
        self.screen_vars["overlay_stable_delay"] = stable_var

        ttk.Label(page, text="截取方式").grid(row=3, column=0, sticky="w", padx=10, pady=8)
        auto_var = tk.StringVar(value=self._auto_label())
        ttk.Combobox(page, textvariable=auto_var, width=22, state="readonly",
                     values=list(AUTO_MODES.keys())).grid(row=3, column=1, padx=10)
        self.screen_vars["overlay_auto_region"] = auto_var

        # 自动翻译总开关：关掉只显示识别到的原文，想翻再点浮层上的「译这句」
        tr_var = tk.BooleanVar(value=bool(self.cfg.get("overlay_auto_translate", True)))
        ttk.Checkbutton(page, text="自动翻译（关掉只显示原文，点「译这句」再翻）",
                        variable=tr_var).grid(row=4, column=0, columnspan=2,
                                              sticky="w", padx=10, pady=(2, 2))
        self.screen_vars["overlay_auto_translate"] = tr_var

        # 框内按住拖动：开了以后鼠标能按住框内任意位置拖动（会挡住游戏点击）
        grab_var = tk.BooleanVar(value=bool(self.cfg.get("overlay_grab_mode", False)))
        ttk.Checkbutton(page, text="鼠标按住框内即可拖动（会挡住游戏点击）",
                        variable=grab_var).grid(row=5, column=0, columnspan=2,
                                                sticky="w", padx=10, pady=(2, 2))
        self.screen_vars["overlay_grab_mode"] = grab_var

        ttk.Label(page, text="提示：不用手动拉框，框会自己贴到屏幕上的台词处；拖动框即可自己摆位置。",
                  foreground="#6b7280", wraplength=560, justify="left").grid(
            row=6, column=0, columnspan=2, sticky="w", padx=10, pady=(8, 2))
        ttk.Label(page,
                  text="稳定延时＝同一段文字保持不动多久才翻译。\n"
                       "台词逐字显示时调大（1.5~2）能避免半句话被翻错；\n"
                       "文字一次全出时调小（0.5）响应更快。",
                  foreground="#6b7280", justify="left").grid(
            row=7, column=0, columnspan=2, sticky="w", padx=10, pady=(0, 10))

    # ------------------------------------------------------------- 游戏人名库
    def _game_page(self, nb):
        """自己的游戏人名表：每个游戏一套译名，切游戏即换，互不干扰。"""
        page = ttk.Frame(nb)
        nb.add(page, text="游戏人名")
        self.game_lib = games.load()
        self._game_shown = ""

        top = ttk.Frame(page)
        top.grid(row=0, column=0, columnspan=3, sticky="ew", padx=10, pady=(10, 4))

        ttk.Label(top, text="当前游戏").pack(side="left")
        self.game_var = tk.StringVar(value=self._game_active_label())
        self.game_box = ttk.Combobox(top, textvariable=self.game_var, width=18,
                                     state="readonly", values=self._game_values())
        self.game_box.pack(side="left", padx=6)
        self.game_box.bind("<<ComboboxSelected>>", lambda e: self._switch_game())

        for text, cmd in (("新建", self._new_game), ("删除", self._del_game),
                          ("导入内置", self._import_game)):
            ttk.Button(top, text=text, width=8, command=cmd).pack(side="left", padx=3)

        ttk.Label(page, text="人名表（每行「日文=中文」，中文留空可自动翻）").grid(
            row=1, column=0, sticky="nw", padx=10, pady=(8, 2))

        box = ttk.Frame(page)
        box.grid(row=1, column=1, columnspan=2, sticky="ew", padx=10, pady=(8, 2))
        self.game_text = tk.Text(box, width=40, height=8, wrap="none",
                                 font=("Consolas", 10))
        self.game_text.pack(side="left", fill="both", expand=True)
        gsb = ttk.Scrollbar(box, orient="vertical", command=self.game_text.yview)
        gsb.pack(side="right", fill="y")
        self.game_text.config(yscrollcommand=gsb.set)

        bar = ttk.Frame(page)
        bar.grid(row=2, column=0, columnspan=3, sticky="w", padx=10, pady=4)
        ttk.Button(bar, text="自动翻译人名（只翻中文留空的）",
                   command=self._auto_names).pack(side="left")
        self.game_status = tk.StringVar(value="")
        ttk.Label(bar, textvariable=self.game_status, foreground="#2563eb").pack(
            side="left", padx=8)

        ttk.Label(page,
                  text="用法：点「新建」写游戏名（如 Kanon、月姬），把人名贴进来；\n"
                       "点「自动翻译人名」先让它翻一遍，不对的直接在上面改。\n"
                       "选好「当前游戏」保存后，屏幕翻译和手动翻译都按这套译名走，\n"
                       "同一人名全篇只会有一个写法，不会串到别的人身上。",
                  foreground="#6b7280", justify="left", wraplength=640).grid(
            row=3, column=0, columnspan=3, sticky="w", padx=10, pady=(4, 10))
        page.columnconfigure(1, weight=1)

        self._load_game_text(self.game_var.get())

    def _game_active_label(self) -> str:
        name = str(self.game_lib.get("active") or "")
        names = games.list_games(self.game_lib)
        return name if name in names else games.INACTIVE

    def _game_values(self) -> list:
        return [games.INACTIVE] + games.list_games(self.game_lib)

    def _refresh_game_box(self):
        self.game_box.config(values=self._game_values())

    def _game_body(self) -> str:
        try:
            return self.game_text.get("1.0", "end")
        except tk.TclError:
            return ""

    def _load_game_text(self, name: str):
        self._game_shown = name
        pairs = games.pairs(self.game_lib, name)
        try:
            self.game_text.delete("1.0", "end")
            if name not in ("", games.INACTIVE) and pairs:
                self.game_text.insert("1.0", games.to_lines(pairs))
        except tk.TclError:
            pass

    def _flush_game(self):
        """把输入框内容写回当前游戏（切游戏 / 保存前都要先刷一次）。"""
        name = self._game_shown
        if not name or name == games.INACTIVE:
            return
        if name not in self.game_lib["games"]:
            self.game_lib["games"][name] = []
        self.game_lib["games"][name] = games.parse_lines(self._game_body())

    def _switch_game(self):
        self._flush_game()
        self._load_game_text(self.game_var.get())

    def _new_game(self):
        name = simpledialog.askstring("新建游戏", "游戏名（例如 Kanon / 月姫）：",
                                      parent=self)
        name = (name or "").strip()
        if not name or name == games.INACTIVE:
            return
        self._flush_game()
        self.game_lib["games"].setdefault(name, [])
        self.game_var.set(name)
        self._refresh_game_box()
        self._load_game_text(name)
        self.game_status.set(f"已新建「{name}」，把人名贴进来再点自动翻译")

    def _del_game(self):
        name = self.game_var.get()
        if name in ("", games.INACTIVE):
            return
        if not messagebox.askyesno("删除游戏", f"确定删除「{name}」的人名表吗？",
                                   parent=self):
            return
        self._game_shown = ""
        self.game_lib["games"].pop(name, None)
        if self.game_lib.get("active") == name:
            self.game_lib["active"] = ""
        self.game_var.set(games.INACTIVE)
        self._refresh_game_box()
        self._load_game_text(games.INACTIVE)
        self.game_status.set(f"已删除「{name}」")

    def _import_game(self):
        name = self.game_var.get()
        if name in ("", games.INACTIVE):
            messagebox.showinfo("先选游戏", "先在左边选一个游戏（或点「新建」）。",
                                parent=self)
            return
        pairs = games.import_preset(name)
        if not pairs:
            messagebox.showinfo(
                "没有内置表",
                f"「{name}」没有内置人名表（内置只有 Kanon / ONE ～輝く季節へ～ / Moon.）。\n"
                "可以自己把人名贴进来，再点「自动翻译人名」。", parent=self)
            return
        self._flush_game()
        have = {a for a, _ in self.game_lib["games"].get(name, [])}
        add = [(a, b) for a, b in pairs if a not in have]
        self.game_lib["games"].setdefault(name, []).extend(add)
        self._load_game_text(name)
        self.game_status.set(f"已导入 {len(add)} 条内置人名")

    def _auto_names(self):
        self._flush_game()
        name = self.game_var.get()
        if name in ("", games.INACTIVE):
            messagebox.showinfo("先选游戏", "先在左边选一个游戏（或点「新建」）。",
                                parent=self)
            return
        pairs = list(self.game_lib["games"].get(name) or [])
        todo = [a for a, b in pairs if not str(b).strip()]
        if not todo:
            self.game_status.set("这条人名表里没有缺中文的，都是手填/已翻好的")
            return
        self.game_status.set(f"正在翻译 {len(todo)} 个人名…（别关这个窗口）")
        cfg = self._live_cfg()

        def work():
            try:
                res = games.auto_translate(todo, cfg)
            except Exception as e:  # noqa: BLE001
                res = {}
                self._safe_ui(self._auto_done, name, res, str(e))
                return
            self._safe_ui(self._auto_done, name, res, "")

        threading.Thread(target=work, daemon=True).start()

    def _safe_ui(self, fn, *args):
        try:
            self.after(0, fn, *args)
        except tk.TclError:
            pass

    def _auto_done(self, name, res, err):
        try:
            if err:
                self.game_status.set("翻译失败：" + err.splitlines()[0][:40])
            pairs = self.game_lib["games"].get(name) or []
            got = 0
            new = []
            for a, b in pairs:
                if not str(b).strip():
                    zh = (res or {}).get(a, "")
                    if zh:
                        got += 1
                        b = zh
                new.append((a, b))
            self.game_lib["games"][name] = new
            if self._game_shown == name:
                self._load_game_text(name)
            left = sum(1 for _a, _b in new if not str(_b).strip())
            msg = f"翻好 {got} 个"
            if left:
                msg += f"，还有 {left} 个没认出来（引擎没给出中文），手动填一下"
            self.game_status.set(msg)
        except tk.TclError:
            pass

    def _live_cfg(self) -> dict:
        """把界面上还没保存的引擎设置也算进去（自动翻人名要用当前 Key）。"""
        cfg = dict(self.cfg)
        cfg["engines"] = {k: dict(v) for k, v in (self.cfg.get("engines") or {}).items()}
        for (engine, f), var in self.vars.items():
            cfg["engines"].setdefault(engine, {})[f] = var.get().strip()
        if hasattr(self, "doubao_vars"):
            de = cfg["engines"].setdefault("doubao", {})
            for f in ("key", "model", "api_base"):
                de[f] = self.doubao_vars[f].get().strip()
            de["web_search"] = bool(self.doubao_web.get())
        if hasattr(self, "acc_var"):
            cfg["accuracy"] = ACCURACY_MODES.get(self.acc_var.get(), "balanced")
        return cfg

    def _ui_page(self, nb):
        page = ttk.Frame(nb)
        nb.add(page, text="界面")
        self.ui_var = tk.StringVar(value=self._scale_label())

        ttk.Label(page, text="界面缩放").grid(row=0, column=0, sticky="w",
                                          padx=10, pady=10)
        ttk.Combobox(page, textvariable=self.ui_var, width=18, state="readonly",
                     values=list(UI_SCALES.keys())).grid(row=0, column=1, padx=10)

        ttk.Label(page,
                  text="「标准 100%」＝跟随系统缩放（150% 屏幕上字号自动放大到 18px）。\n"
                       "觉得字小选「较大 / 特大」，觉得窗口太占地方选「紧凑」。\n"
                       "改完需要重启程序才生效。",
                  foreground="#6b7280", justify="left").grid(
            row=1, column=0, columnspan=2, sticky="w", padx=10, pady=8)

        ttk.Button(page, text="恢复默认（标准）",
                   command=lambda: self.ui_var.set("标准 100%")).grid(
            row=2, column=0, sticky="w", padx=10, pady=8)

    def _scale_label(self) -> str:
        try:
            cur = float(self.cfg.get("ui_scale", 1.0) or 1.0)
        except (TypeError, ValueError):
            cur = 1.0
        for label, val in UI_SCALES.items():
            if abs(val - cur) < 0.001:
                return label
        return "标准 100%"

    def _save(self):
        for (engine, f), var in self.vars.items():
            self.cfg["engines"][engine][f] = var.get().strip()
        de = self.cfg["engines"]["doubao"]
        for f in ("key", "model", "api_base"):
            de[f] = self.doubao_vars[f].get().strip()
        de["web_search"] = self.doubao_web.get()
        self.cfg["ocr_lang"] = OCR_LANGS.get(self.screen_vars["ocr_lang"].get(), "ja")
        self.cfg["overlay_auto_region"] = bool(
            AUTO_MODES.get(self.screen_vars["overlay_auto_region"].get(), True))
        self.cfg["overlay_auto_translate"] = bool(
            self.screen_vars["overlay_auto_translate"].get())
        self.cfg["overlay_grab_mode"] = bool(
            self.screen_vars["overlay_grab_mode"].get())
        try:
            self.cfg["poll_interval"] = max(0.5, float(self.screen_vars["poll_interval"].get()))
        except ValueError:
            self.cfg["poll_interval"] = 1.5
        try:
            self.cfg["overlay_stable_delay"] = max(
                0.3, min(3.0, float(self.screen_vars["overlay_stable_delay"].get())))
        except ValueError:
            self.cfg["overlay_stable_delay"] = 0.9

        # 精度模式与术语表
        self.cfg["accuracy"] = ACCURACY_MODES.get(self.acc_var.get(), "balanced")
        self.cfg["split_sentences"] = bool(self.split_var.get())
        self.cfg["split_on_comma"] = bool(self.comma_var.get())
        self.cfg["name_protect"] = bool(self.name_var.get())
        self.cfg["glossary"] = [
            ln.strip() for ln in self.glossary_text.get("1.0", "end").splitlines()
            if ln.strip() and not ln.strip().startswith("#")]

        self.cfg["ui_scale"] = UI_SCALES.get(self.ui_var.get(), 1.0)

        # 游戏人名库：先刷当前输入框，再决定谁是「当前游戏」
        try:
            self._flush_game()
            self.game_lib["active"] = (games.INACTIVE
                                       if self.game_var.get() == games.INACTIVE
                                       else self.game_var.get())
            games.save(self.game_lib)
        except Exception as e:  # noqa: BLE001  人名库写失败不能拦住其它设置
            print("游戏人名库保存失败：", e)

        config.save_config(self.cfg)
        if self.on_save:
            self.on_save()
        self.destroy()


class HistoryDialog(tk.Toplevel):
    def __init__(self, parent):
        super().__init__(parent)
        self.title("翻译历史")
        self.transient(parent)
        r = float(getattr(parent, "pt_ratio", 1.0) or 1.0)

        wrap = ttk.Frame(self)
        wrap.pack(fill="both", expand=True, padx=10, pady=10)

        columns = ("time", "pair", "engine", "source", "target")
        self.tree = ttk.Treeview(wrap, columns=columns, show="headings")
        heads = {"time": "时间", "pair": "方向", "engine": "引擎",
                 "source": "原文", "target": "译文"}
        for c, w in zip(columns, (int(130 * r), int(80 * r), int(90 * r),
                                  int(180 * r), int(180 * r))):
            self.tree.heading(c, text=heads[c])
            self.tree.column(c, width=w, minwidth=int(60 * r), anchor="w")

        vsb = ttk.Scrollbar(wrap, orient="vertical", command=self.tree.yview)
        hsb = ttk.Scrollbar(wrap, orient="horizontal", command=self.tree.xview)
        self.tree.configure(yscrollcommand=vsb.set, xscrollcommand=hsb.set)

        self.tree.grid(row=0, column=0, sticky="nsew")
        vsb.grid(row=0, column=1, sticky="ns")
        hsb.grid(row=1, column=0, sticky="ew")
        wrap.rowconfigure(0, weight=1)
        wrap.columnconfigure(0, weight=1)

        for item in service.load_history():
            self.tree.insert("", "end", values=(
                item.get("time", ""),
                f"{item.get('src', '?')}→{item.get('dst', '?')}",
                item.get("engine", ""),
                str(item.get("source", ""))[:60],
                str(item.get("target", ""))[:60],
            ))

        # 双击一行复制译文
        self.tree.bind("<Double-1>", self._copy_row)

        bar = ttk.Frame(self)
        bar.pack(fill="x", padx=10, pady=8)
        ttk.Button(bar, text="清空历史", command=self._clear).pack(side="left")
        ttk.Button(bar, text="关闭", command=self.destroy).pack(side="right")

        sw, sh = self.winfo_screenwidth(), self.winfo_screenheight()
        w = min(int(700 * r), int(sw * 0.9))
        h = min(int(440 * r), int(sh * 0.9))
        self.geometry(f"{w}x{h}")

    def _copy_row(self, _evt=None):
        sel = self.tree.selection()
        if not sel:
            return
        vals = self.tree.item(sel[0], "values")
        if len(vals) >= 5:
            self.clipboard_clear()
            self.clipboard_append(vals[4])

    def _clear(self):
        if messagebox.askyesno("确认", "确定清空全部历史吗？"):
            service.clear_history()
            self.tree.delete(*self.tree.get_children())


def _dpi_ratio(root: tk.Tk) -> float:
    """系统缩放比例：100% = 1.0，125% = 1.25，150% = 1.5。

    进程已开启 DPI 感知，所以这里拿到的是真实物理 DPI；
    窗口尺寸与字号都乘这个比例，才能和系统里其它程序一样大。
    """
    try:
        ratio = float(root.winfo_fpixels("1i")) / 96.0
    except Exception:  # noqa: BLE001
        return 1.0
    return max(1.0, min(2.5, ratio))


def _apply_ui_scale(root: tk.Tk, cfg: dict) -> None:
    """按「96dpi 基准 × 系统缩放 × 用户比例」设定字号，并把比例记在 root 上。"""
    try:
        factor = float(cfg.get("ui_scale", 1.0) or 1.0)
    except (TypeError, ValueError):
        factor = 1.0
    factor = max(0.85, min(1.5, factor))
    ratio = _dpi_ratio(root)
    # 窗口尺寸、内边距、字号统一用这个比例，选「紧凑」时窗口也跟着变小，
    # 否则会出现「字变小了、窗口还是一样大，四周留一堆空白」的错位
    effective = max(0.9, min(2.5, ratio * factor))
    try:
        root.pt_ratio = effective
    except Exception:  # noqa: BLE001
        pass
    root.tk.call("tk", "scaling", (96.0 / 72.0) * effective)


def run():
    cfg = config.load_config()
    root = tk.Tk()
    _apply_ui_scale(root, cfg)
    TranslatorApp(root)
    root.mainloop()

