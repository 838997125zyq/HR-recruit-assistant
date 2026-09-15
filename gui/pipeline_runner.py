"""后台管道执行器：通过 subprocess 调用 main.py / step 脚本"""
import os
import subprocess
import sys
import threading
from pathlib import Path
from queue import Queue


class PipelineRunner(threading.Thread):
    """在后台线程中运行 pipeline，通过回调更新 GUI"""

    def __init__(
        self,
        app_data_dir: str,
        log_callback: callable,
        done_callback: callable,
        position: str = "",
        scrape: int = 300,
        select: int = 30,
        max_age: int = 36,
        skip_force_login: bool = False,
    ):
        super().__init__(daemon=True)
        self.app_data_dir = app_data_dir
        self.log_callback = log_callback
        self.done_callback = done_callback
        self.position = position
        self.scrape = scrape
        self.select = select
        self.max_age = max_age
        self.skip_force_login = skip_force_login
        self._process: subprocess.Popen | None = None


    def stop(self):
        """终止正在运行的 pipeline"""
        if self._process and self._process.poll() is None:
            self._process.terminate()

    def run(self):
        """后台线程入口"""
        queue: Queue = Queue()

        # Determine executable and entry point
        if getattr(sys, "frozen", False):
            exe = sys.executable
            # Re-execute self with --run-step per step via main.py
            # Actually, easier: run main.py directly by re-executing the exe with the right argv
            # But main.py uses subprocess which calls sys.executable with step scripts...
            # So let's use the entry.py --run-step approach directly, bypassing main.py
            # We'll run each step as a separate subprocess of the exe
            entry = exe
        else:
            exe = sys.executable
            entry = str(Path(__file__).resolve().parent.parent / "main.py")

        env = os.environ.copy()
        env["PYTHONUNBUFFERED"] = "1"
        env["PYTHONIOENCODING"] = "utf-8"

        def _reader(pipe, label):
            """Read lines from a pipe and put into queue"""
            try:
                for line in iter(pipe.readline, ""):
                    if line:
                        queue.put((label, line.rstrip()))
            finally:
                pipe.close()

        steps = [1, 2, 3, 4, 5, 6]
        common_extra = []
        if self.position:
            common_extra += ["--position", self.position]

        all_ok = True
        for step_num in steps:
            queue.put(("info", f"\n{'='*50}\nStep {step_num} 开始...\n{'='*50}"))

            if getattr(sys, "frozen", False):
                # Exe mode: re-execute self with --run-step
                step_extra = common_extra.copy()
                if step_num == 1:
                    step_extra += ["--limit", str(self.scrape), "--max-age", str(self.max_age)]
                    if self.skip_force_login:
                        step_extra += ["--no-force-login"]
                elif step_num == 2:
                    step_extra += ["--select", str(self.select), "--max-age", str(self.max_age)]
                cmd = [entry, "--run-step", str(step_num)] + step_extra
            else:
                # Dev mode: subprocess main.py
                cmd = [exe, entry, "--step", str(step_num), "--scrape", str(self.scrape), "--select", str(self.select), "--max-age", str(self.max_age)] + common_extra
                if step_num == 1 and self.skip_force_login:
                    cmd += ["--no-force-login"]

            try:
                proc = subprocess.Popen(
                    cmd,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    env=env,
                    cwd=str(Path(__file__).resolve().parent.parent),
                )
                self._process = proc

                # Read stdout and stderr concurrently
                t_out = threading.Thread(
                    target=_reader, args=(proc.stdout, "out"), daemon=True
                )
                t_err = threading.Thread(
                    target=_reader, args=(proc.stderr, "err"), daemon=True
                )
                t_out.start()
                t_err.start()

                # Drain queue until process exits
                while proc.poll() is None or not queue.empty():
                    try:
                        label, text = queue.get(timeout=0.2)
                        self.log_callback(text)
                    except Exception:
                        pass

                t_out.join()
                t_err.join()

                # Drain remaining
                while not queue.empty():
                    try:
                        label, text = queue.get_nowait()
                        self.log_callback(text)
                    except Exception:
                        pass

                if proc.returncode != 0:
                    self.log_callback(f"[ERROR] Step {step_num} 失败 (exit code={proc.returncode})")
                    all_ok = False
                    break
                else:
                    self.log_callback(f"[OK] Step {step_num} 完成")

            except Exception as e:
                self.log_callback(f"[ERROR] Step {step_num} 异常: {e}")
                all_ok = False
                break

        # Final status
        if all_ok:
            self.log_callback("\n[OK] 所有步骤完成！")
        else:
            self.log_callback("\n[FAIL] 管道执行失败")

        self.done_callback(all_ok)