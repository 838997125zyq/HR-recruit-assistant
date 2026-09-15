"""51job 登录对话框：打开浏览器引导 HR 完成短信验证码登录"""
import asyncio
import threading
import tkinter as tk
from tkinter import ttk

from lib.config_loader import load_config
from lib.logger import setup_logger

log = setup_logger()


class LoginDialog(tk.Toplevel):
    """模态对话框：引导 HR 完成 51job 登录"""

    def __init__(self, parent, app_state):
        super().__init__(parent)
        self.app_state = app_state
        self.title("51job 登录")
        self.resizable(False, False)
        self.grab_set()

        self.transient(parent)
        self._center_on_parent(parent)

        cfg = load_config()
        phone = cfg.get("51job_account", {}).get("phone", "13800000000")

        frame = ttk.Frame(self, padding=20)
        frame.pack(fill="both", expand=True)

        ttk.Label(frame, text="51job 登录", font=("微软雅黑", 14, "bold")).pack(
            pady=(0, 10)
        )
        ttk.Label(frame, text=f"手机号: {phone}").pack(anchor="w")

        instructions = tk.Text(
            frame, height=6, width=50, wrap="word", font=("微软雅黑", 10)
        )
        instructions.insert(
            "1.0",
            "1. 点击下方「打开浏览器」按钮\n"
            "2. 在打开的浏览器中完成短信验证码登录\n"
            "3. 登录成功后，点击「我已完成」按钮\n\n"
            "提示：浏览器会一直保持打开，直到你点击「我已完成」",
        )
        instructions.config(state="disabled")
        instructions.pack(pady=10)

        btn_frame = ttk.Frame(frame)
        btn_frame.pack(fill="x", pady=5)

        self.open_btn = ttk.Button(
            btn_frame, text="打开浏览器", command=self._open_browser
        )
        self.open_btn.pack(side="left", padx=5)

        self.done_btn = ttk.Button(
            btn_frame, text="我已完成", command=self._on_done, state="disabled"
        )
        self.done_btn.pack(side="left", padx=5)

        ttk.Button(btn_frame, text="取消", command=self._on_cancel).pack(
            side="right", padx=5
        )

        self.status_var = tk.StringVar(value="等待操作...")
        ttk.Label(frame, textvariable=self.status_var, foreground="gray").pack(
            pady=(5, 0)
        )

        self._browser_thread: threading.Thread | None = None
        self._login_ok = False
        self._playwright_stop = threading.Event()  # signal to stop polling
        self._async_p = None  # playwright instance, for cleanup
        self._browser_context = None
        self._local_storage_path = None
        self.protocol("WM_DELETE_WINDOW", self._on_cancel)

    def _center_on_parent(self, parent):
        """安全解析父窗口 geometry，居中弹窗"""
        try:
            geo = parent.geometry()
            if geo and "+" in geo:
                parts = geo.split("+")
                x = int(parts[1]) if len(parts) > 1 and parts[1] else 200
                y = int(parts[2]) if len(parts) > 2 and parts[2] else 200
                self.geometry(f"+{x + 100}+{y + 100}")
                return
        except Exception:
            pass
        self.geometry("+400+300")

    def _status(self, text: str):
        """安全地从任意线程更新状态文字"""
        try:
            self.after(0, lambda: self.status_var.set(text))
        except Exception:
            pass

    def _open_browser(self):
        self._status("正在打开浏览器...")
        self.open_btn.config(state="disabled")

        def _run():
            asyncio.run(self._async_open_browser())

        self._browser_thread = threading.Thread(target=_run, daemon=True)
        self._browser_thread.start()

    async def _async_open_browser(self):
        try:
            from playwright.async_api import async_playwright
            from lib.login import prepare_sms_login

            self._local_storage_path = self.app_state.storage_state_path
            cfg = load_config()
            phone = cfg.get("51job_account", {}).get("phone", "13800000000")

            async with async_playwright() as p:
                self._async_p = p

                profile_dir = self.app_state.base / "chromium_profile"
                profile_dir.mkdir(parents=True, exist_ok=True)
                self._browser_context = await p.chromium.launch_persistent_context(
                    user_data_dir=str(profile_dir),
                    headless=False,
                )
                page = self._browser_context.pages[0] if self._browser_context.pages else await self._browser_context.new_page()

                await page.goto(
                    "https://ehire.51job.com/", wait_until="domcontentloaded"
                )

                # Check if already logged in
                if await page.locator("text=退出").count() > 0:
                    self._status("已登录！")
                    await self._save_storage_state(page)
                    self._login_ok = True
                    self.after(0, lambda: self.done_btn.config(state="normal"))
                    # Stay open until user clicks "我已完成" or closes
                    await self._wait_until_done()
                    return

                # Go to login page
                await page.goto(
                    "https://ehire.51job.com/Revision/login",
                    wait_until="domcontentloaded",
                )

                # Wait for the page to fully render
                await asyncio.sleep(2)

                ok = await prepare_sms_login(page, phone)
                if ok:
                    self._status("验证码已触发，请在浏览器中完成滑块/短信登录")
                else:
                    self._status("请在浏览器中完成登录")

                # Poll for login success — runs forever until dialog closes
                await self._poll_login(page)

        except Exception as e:
            log.error(f"登录浏览器异常: {e}")
            self._status(f"异常: {e}")
        finally:
            if self._browser_context:
                try:
                    await self._browser_context.close()
                except Exception:
                    pass

    async def _save_storage_state(self, page):
        """Save storage state to disk"""
        try:
            sp = self._local_storage_path or self.app_state.storage_state_path
            await self._browser_context.storage_state(path=sp)
        except Exception as e:
            log.warning(f"save storage state failed: {e}")

    async def _poll_login(self, page):
        """Keep polling until login detected or dialog closed."""
        check_interval = 3  # seconds between checks
        while not self._playwright_stop.is_set():
            try:
                if await page.locator("text=退出").count() > 0:
                    self._login_ok = True
                    self._status("登录成功！请点击「我已完成」")
                    await self._save_storage_state(page)
                    self.after(0, lambda: self.done_btn.config(state="normal"))
                    # Stop polling, wait for user to click done
                    break
            except Exception:
                pass
            try:
                await asyncio.wait_for(
                    self._async_wait_for_stop(check_interval), timeout=check_interval + 1
                )
            except asyncio.TimeoutError:
                continue

        # If we exit the loop (dialog closing), cleanup happens in _on_cancel

    async def _async_wait_for_stop(self, timeout):
        """Wait for stop event or timeout, cooperatively."""
        while timeout > 0 and not self._playwright_stop.is_set():
            await asyncio.sleep(0.5)
            timeout -= 0.5

    async def _wait_until_done(self):
        """Block until the user clicks '我已完成' or closes the dialog."""
        while not self._playwright_stop.is_set():
            await asyncio.sleep(0.5)

    def _on_done(self):
        """User clicked '我已完成' — login should be complete."""
        if self._login_ok:
            try:
                self.app_state.login_completed_this_session = True
            except Exception:
                pass
            self._stop_and_close()
        else:
            self._status("请先在浏览器中完成登录")
            self.done_btn.config(state="disabled")

    def _on_cancel(self):
        """User closed the dialog or clicked cancel."""
        self._stop_and_close()

    def _stop_and_close(self):
        """Signal background thread to stop, then close the dialog."""
        self._playwright_stop.set()
        # Small delay so background thread can clean up
        self.after(100, self.destroy)