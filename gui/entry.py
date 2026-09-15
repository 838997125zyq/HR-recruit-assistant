"""exe 入口点

两种运行模式：
1. `--run-step N [extra args]` — 运行指定 pipeline 步骤（供子进程调用）
2. 无参数 — 启动 tkinter GUI
"""
import io
import os
import runpy
import sys
from pathlib import Path

# Ensure project root is on sys.path (needed for subprocess and dev runs)
if not getattr(sys, "frozen", False):
    _project_root = Path(__file__).resolve().parent.parent
    if str(_project_root) not in sys.path:
        sys.path.insert(0, str(_project_root))


def _fix_stdio_encoding():
    """Replace sys.stderr and sys.stdout with UTF-8 wrappers.

    PyInstaller --console exe on Windows often ends up with cp936 encoding on
    sys.stderr regardless of PYTHONIOENCODING.  This forces UTF-8 so that
    Chinese text and emoji in loguru output don't get garbled.
    """
    for name in ("stderr", "stdout"):
        stream = getattr(sys, name, None)
        if stream is None:
            continue
        try:
            raw = stream.buffer
        except AttributeError:
            continue
        enc = (stream.encoding or "").upper()
        if enc not in ("UTF-8", "UTF8"):
            setattr(sys, name, io.TextIOWrapper(raw, encoding="utf-8"))


def _run_step():
    """Run a specific pipeline step and exit (used by pipeline_runner subprocess)"""
    step_num = int(sys.argv[2])
    extra_args = sys.argv[3:]

    # Fix: replace sys.stderr/sys.stdout with UTF-8 encoding
    _fix_stdio_encoding()

    # Set Chromium path for bundled browser (before any step imports Playwright)
    if getattr(sys, "frozen", False):
        os.environ["PLAYWRIGHT_BROWSERS_PATH"] = str(Path(sys._MEIPASS) / "browsers")

    # Inject encrypted credentials into os.environ (needed by config_loader for DB/SFTP/DingTalk)
    try:
        from lib.secure_config import inject_env
        inject_env()
    except Exception:
        pass

    step_scripts = {
        1: "step1_scrape_candidates.py",
        2: "step2_score_candidates.py",
        3: "step3_download_pdfs.py",
        4: "step4_upload_pdfs.py",
        5: "step5_publish_to_dingtalk.py",
        6: "step6_say_hi.py",
    }

    if getattr(sys, "frozen", False):
        project_root = Path(sys._MEIPASS)
    else:
        project_root = Path(__file__).resolve().parent.parent

    script = project_root / step_scripts[step_num]
    if not script.exists():
        print(f"[FATAL] Script not found: {script}")
        sys.exit(1)

    # Inject project root into sys.path so `from lib.xxx import ...` works
    sys.path.insert(0, str(project_root))
    # Set argv as the step script expects
    sys.argv = [str(script)] + extra_args

    try:
        runpy.run_path(str(script), run_name="__main__")
        sys.exit(0)
    except SystemExit as e:
        sys.exit(e.code if e.code is not None else 0)
    except Exception as e:
        print(f"[FATAL] Step {step_num} crashed: {e}")
        sys.exit(1)


def main():
    # --run-step mode (invoked by pipeline_runner subprocess)
    if len(sys.argv) > 2 and sys.argv[1] == "--run-step":
        _run_step()
        return

    # Normal GUI mode - hide console window (exe is built as --console for encoding reasons)
    try:
        import ctypes
        ctypes.windll.user32.ShowWindow(
            ctypes.windll.kernel32.GetConsoleWindow(), 0  # SW_HIDE
        )
    except Exception:
        pass

    # 1. Set Chromium path for bundled browser
    if getattr(sys, "frozen", False):
        os.environ["PLAYWRIGHT_BROWSERS_PATH"] = str(Path(sys._MEIPASS) / "browsers")

    # 2. Ensure app data dir exists
    app_data_dir = Path(os.environ.get("APPDATA", ".")) / "HR招聘助手"
    app_data_dir.mkdir(parents=True, exist_ok=True)

    # 3. Inject encrypted credentials into os.environ
    try:
        from lib.secure_config import inject_env

        inject_env()
    except Exception:
        pass  # Non-fatal: config_loader may fall back to .env file

    # 4. Set PYTHONIOENCODING for Chinese output on Windows
    os.environ.setdefault("PYTHONIOENCODING", "utf-8")

    # 5. Launch GUI
    from gui.app import launch

    launch(str(app_data_dir))


if __name__ == "__main__":
    main()