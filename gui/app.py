"""HR招聘助手 — tkinter 主窗口"""
import threading
import tkinter as tk
from tkinter import messagebox, scrolledtext, ttk

from gui.app_state import AppState
from gui.login_dialog import LoginDialog
from gui.pipeline_runner import PipelineRunner


class HRApp:
    TITLE = "HR招聘助手 v1.0"
    WIDTH = 720
    HEIGHT = 760

    def __init__(self, app_data_dir: str):
        self.app_data_dir = app_data_dir
        self.state = AppState(app_data_dir)
        self.runner: PipelineRunner | None = None

        self.root = tk.Tk()
        self.root.title(self.TITLE)
        self.root.geometry(f"{self.WIDTH}x{self.HEIGHT}")
        self.root.minsize(600, 400)

        self._build_ui()
        self._refresh_status()

    # ── UI 构建 ──

    def _build_ui(self):
        # Status frame
        self._build_status_frame()
        # Run options
        self._build_options_frame()
        # Start button
        self._build_start_button()
        # Log frame
        self._build_log_frame()
        # Progress bar
        self._build_progress_bar()
        # Bottom buttons
        self._build_bottom_buttons()

    def _build_status_frame(self):
        frame = ttk.LabelFrame(self.root, text="状态", padding=8)
        frame.pack(fill="x", padx=10, pady=(10, 0))

        self.status_jd = tk.StringVar(value="招聘需求来源: 钉钉 Base")
        self.status_51job = tk.StringVar(value="51job: 未登录")
        self.status_last = tk.StringVar(value="上次运行: -")

        ttk.Label(frame, textvariable=self.status_jd).pack(anchor="w")
        ttk.Label(frame, textvariable=self.status_51job).pack(anchor="w")
        ttk.Label(frame, textvariable=self.status_last).pack(anchor="w")

    def _build_options_frame(self):
        frame = ttk.LabelFrame(self.root, text="运行参数", padding=8)
        frame.pack(fill="x", padx=10, pady=(8, 0))

        self.scrape_var = tk.StringVar(value="300")
        self.select_var = tk.StringVar(value="30")
        self.max_age_var = tk.StringVar(value="36")

        ttk.Label(frame, text="每岗位爬取人数").pack(side="left", padx=(0, 6))
        ttk.Entry(frame, textvariable=self.scrape_var, width=8).pack(side="left", padx=(0, 16))
        ttk.Label(frame, text="每岗位选取/打招呼人数").pack(side="left", padx=(0, 6))
        ttk.Entry(frame, textvariable=self.select_var, width=8).pack(side="left", padx=(0, 16))
        ttk.Label(frame, text="年龄剔除阈值(>=岁)").pack(side="left", padx=(0, 6))
        ttk.Entry(frame, textvariable=self.max_age_var, width=6).pack(side="left")

    def _build_start_button(self):
        self.start_btn = ttk.Button(
            self.root,
            text="开始运行",
            command=self._on_start,
        )
        self.start_btn.pack(pady=8)

    def _build_log_frame(self):
        frame = ttk.LabelFrame(self.root, text="运行日志", padding=4)
        frame.pack(fill="both", expand=True, padx=10, pady=(0, 5))

        self.log_box = scrolledtext.ScrolledText(
            frame,
            wrap="word",
            font=("Consolas", 9),
            bg="#1e1e1e",
            fg="#d4d4d4",
            insertbackground="white",
            state="disabled",
        )
        self.log_box.pack(fill="both", expand=True)

    def _build_progress_bar(self):
        self.progress = ttk.Progressbar(
            self.root, mode="indeterminate", length=400
        )
        self.progress.pack(pady=(0, 5))

    def _build_bottom_buttons(self):
        btn_frame = ttk.Frame(self.root)
        btn_frame.pack(fill="x", padx=10, pady=(0, 10))

        ttk.Button(btn_frame, text="检查招聘需求", command=self._check_requirements).pack(
            side="left", padx=2
        )
        ttk.Button(btn_frame, text="重新登录 51job", command=self._do_login).pack(
            side="left", padx=2
        )
        ttk.Button(btn_frame, text="退出", command=self.root.quit).pack(
            side="right", padx=2
        )

        self.status_var = tk.StringVar(value="就绪")
        ttk.Label(btn_frame, textvariable=self.status_var, foreground="gray").pack(
            side="right", padx=10
        )

    # ── 事件处理 ──

    def _on_start(self):
        """点击「开始运行」"""
        try:
            scrape = int(self.scrape_var.get().strip())
            select = int(self.select_var.get().strip())
            max_age = int(self.max_age_var.get().strip())
        except ValueError:
            messagebox.showwarning("提示", "爬取人数、选取人数、年龄阈值必须是数字")
            return
        if not (1 <= scrape <= 1000):
            messagebox.showwarning("提示", "每岗位爬取人数必须在 1-1000 之间")
            return
        if not (1 <= select <= 100):
            messagebox.showwarning("提示", "每岗位选取/打招呼人数必须在 1-100 之间")
            return
        if select > scrape:
            messagebox.showwarning("提示", "选取人数不能大于爬取人数")
            return
        if not (20 <= max_age <= 70):
            messagebox.showwarning("提示", "年龄剔除阈值必须在 20-70 之间")
            return

        self._run_pipeline(scrape=scrape, select=select, max_age=max_age)

    def _check_requirements(self):
        self.status_var.set("正在读取招聘需求...")

        def _load():
            try:
                from lib.config_loader import load_config
                from lib.recruitment_requirements import load_recruitment_positions

                cfg = load_config()
                positions = [p for p in load_recruitment_positions(cfg) if not p.get("skip")]
                self.root.after(0, self._show_requirements_window, positions, None)
            except Exception as e:
                self.root.after(0, self._show_requirements_window, [], e)

        threading.Thread(target=_load, daemon=True).start()

    def _show_requirements_window(self, positions: list[dict], error: Exception | None):
        if error:
            self.status_var.set("招聘需求读取失败")
            messagebox.showerror("招聘需求", f"读取招聘需求失败：{error}")
            return

        self.status_var.set(f"招聘中岗位 {len(positions)} 个")
        win = tk.Toplevel(self.root)
        win.title("招聘中岗位")
        win.geometry("900x420")
        win.transient(self.root)

        frame = ttk.Frame(win, padding=10)
        frame.pack(fill="both", expand=True)

        ttk.Label(
            frame,
            text=f"钉钉 Base「招聘需求系统 / 招聘需求填报」当前招聘中岗位：{len(positions)} 个",
            font=("微软雅黑", 11, "bold"),
        ).pack(anchor="w", pady=(0, 8))

        columns = ("position", "position_51job", "headcount", "keywords", "qualification")
        tree = ttk.Treeview(frame, columns=columns, show="headings", height=14)
        headers = {
            "position": "招聘岗位",
            "position_51job": "前程无忧职位",
            "headcount": "需求人数",
            "keywords": "搜索关键词",
            "qualification": "任职资格摘要",
        }
        widths = {"position": 130, "position_51job": 140, "headcount": 70, "keywords": 230, "qualification": 300}
        for col in columns:
            tree.heading(col, text=headers[col])
            tree.column(col, width=widths[col], anchor="w", stretch=True)

        ybar = ttk.Scrollbar(frame, orient="vertical", command=tree.yview)
        xbar = ttk.Scrollbar(frame, orient="horizontal", command=tree.xview)
        tree.configure(yscrollcommand=ybar.set, xscrollcommand=xbar.set)
        tree.pack(side="left", fill="both", expand=True)
        ybar.pack(side="right", fill="y")
        xbar.pack(side="bottom", fill="x")

        for p in positions:
            keywords = "、".join(str(x) for x in (p.get("keywords") or []))
            qualification = str(p.get("qualification") or "").replace("\n", " ").strip()
            if len(qualification) > 90:
                qualification = qualification[:90] + "..."
            tree.insert("", "end", values=(
                p.get("position", ""),
                p.get("position_51job", ""),
                p.get("headcount", ""),
                keywords,
                qualification,
            ))

        ttk.Button(win, text="关闭", command=win.destroy).pack(pady=(0, 10))

    def _do_login(self):
        LoginDialog(self.root, self.state)
        self._refresh_status()

    def _run_pipeline(self, scrape: int, select: int, max_age: int = 36):
        self.start_btn.config(state="disabled", text="运行中...")
        self.log_box.config(state="normal")
        self.log_box.delete("1.0", "end")
        self.log_box.config(state="disabled")
        self.progress.start(10)
        self.status_var.set("运行中...")

        self.runner = PipelineRunner(
            app_data_dir=self.app_data_dir,
            log_callback=self._append_log,
            done_callback=self._on_done,
            position="",
            scrape=scrape,
            select=select,
            max_age=max_age,
            skip_force_login=getattr(self.state, "login_completed_this_session", False),
        )
        self.runner.start()

    def _append_log(self, text: str):
        """从后台线程接收日志（在主线程中安全更新 UI）"""
        self.root.after(0, self._do_append_log, text)

    def _do_append_log(self, text: str):
        self.log_box.config(state="normal")
        # Color by content
        tag = None
        if text.startswith("[ERROR]") or text.startswith("[FATAL]"):
            tag = "err"
        elif text.startswith("[WARN]"):
            tag = "warn"
        elif text.startswith("[OK]") or "✅" in text:
            tag = "ok"
        elif text.startswith("Step") or "===" in text:
            tag = "step"

        self.log_box.insert("end", text + "\n", tag)
        self.log_box.see("end")
        self.log_box.config(state="disabled")

        # Configure tags
        self.log_box.tag_config("err", foreground="#f44747")
        self.log_box.tag_config("warn", foreground="#cca700")
        self.log_box.tag_config("ok", foreground="#4ec9b0")
        self.log_box.tag_config("step", foreground="#569cd6")

    def _on_done(self, success: bool):
        self.root.after(0, self._do_on_done, success)

    def _do_on_done(self, success: bool):
        self.progress.stop()
        self.start_btn.config(state="normal", text="开始运行")
        status = "全部成功" if success else "有步骤失败"
        self.state.last_run_status = status
        self.status_var.set(status)
        self._refresh_status()
        if success:
            messagebox.showinfo("完成", "所有步骤执行完成！")
        else:
            messagebox.showerror("失败", "管道执行失败，请查看日志")

    def _refresh_status(self):
        self.status_jd.set("招聘需求来源: 钉钉 Base（仅招聘中岗位）")

        login_status = "已登录" if self.state.storage_state_exists else "未登录"
        self.status_51job.set(f"51job: {login_status}")

        last = self.state.last_run_status
        self.status_last.set(f"上次运行: {last if last else '-'}")

    def run(self):
        # 延迟执行首次引导（确保窗口已渲染完成）
        self.root.after(100, self._first_run_check)
        self.root.mainloop()

    def _first_run_check(self):
        if not self.state.storage_state_exists:
            self._do_login()


def launch(app_data_dir: str):
    app = HRApp(app_data_dir)
    app.run()