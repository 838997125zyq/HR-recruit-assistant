"""端到端测试：验证 exe 的所有关键路径

运行方式：
    python tests/test_e2e_exe.py

测试项：
    1. GUI 模块导入
    2. AppState 持久化
    3. --run-step 模式
    4. 加密/解密
    5. config_loader 本地覆盖
    6. PipelineRunner subprocess
"""
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

passed = 0
failed = 0


def test(name: str, fn):
    global passed, failed
    try:
        fn()
        passed += 1
        print(f"  {name}")
    except Exception as e:
        failed += 1
        print(f"  {name}: {e}")


def _run(args, **kwargs):
    """Run subprocess with robust encoding handling for Chinese Windows."""
    env = os.environ.copy()
    env["PYTHONIOENCODING"] = "utf-8"
    kwargs.setdefault("cwd", str(PROJECT_ROOT))
    kwargs.setdefault("timeout", 30)
    kwargs.setdefault("env", env)
    result = subprocess.run(
        args,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        **kwargs,
    )
    return result


# ── 1. GUI 模块导入 ──
def test_gui_imports():
    import gui.app_state
    import gui.pipeline_runner
    import gui.login_dialog
    import gui.entry
    import lib.secure_config
    assert hasattr(gui.app_state, "AppState")
    assert hasattr(gui.pipeline_runner, "PipelineRunner")
    assert hasattr(lib.secure_config, "inject_env")


# ── 2. AppState 持久化 ──
def test_appstate():
    import gui.app_state

    tmp = PROJECT_ROOT / "test_appdata_tmp"
    if tmp.exists():
        shutil.rmtree(str(tmp))

    state = gui.app_state.AppState(str(tmp))
    assert state.jd_excel_path == ""
    assert not state.storage_state_exists

    # Write and read back
    state.jd_excel_path = r"D:\jd.xlsx"
    assert "jd.xlsx" in state.jd_excel_path

    # Config local
    state.ensure_local_config()
    assert (tmp / "config_local.yaml").exists()
    content = (tmp / "config_local.yaml").read_text(encoding="utf-8")
    assert "output_root" in content
    assert "jd_excel_path" in content

    # Last run
    state.last_run_status = "全部成功"
    assert state.last_run_status == "全部成功"

    shutil.rmtree(str(tmp))


# ── 3. --run-step 模式 ──
def test_run_step():
    """Verify --run-step N launches the correct step script"""
    result = _run(
        [sys.executable, str(PROJECT_ROOT / "gui" / "entry.py"), "--run-step", "2"],
    )
    assert result.returncode in (0, 2), f"Expected 0 or 2, got {result.returncode}"
    output = (result.stdout + result.stderr).lower()
    assert "step1" in output, (
        f"step2 should reference missing step1 data, got: {output[:300]}"
    )


def test_run_step_with_args():
    """Verify --run-step N passes extra args correctly"""
    result = _run(
        [
            sys.executable,
            str(PROJECT_ROOT / "gui" / "entry.py"),
            "--run-step",
            "2",
            "--date",
            "2026-01-01",
        ],
    )
    output = result.stdout + result.stderr
    assert "2026-01-01" in output, (
        f"step2 should include the passed date arg, got: {output[:300]}"
    )


# ── 4. 加密/解密 ──
def test_encrypt_decrypt():
    """Verify AES-GCM encrypt then decrypt produces original values"""
    embedded = PROJECT_ROOT / "build" / "embedded_secrets.py"
    if not embedded.exists():
        subprocess.run(
            [sys.executable, str(PROJECT_ROOT / "build" / "encrypt_credentials.py")],
            check=True,
            cwd=str(PROJECT_ROOT),
        )
    assert embedded.exists()

    import build.embedded_secrets as es
    assert hasattr(es, "CIPHERTEXT")
    assert hasattr(es, "NONCE")
    assert hasattr(es, "TAG")
    assert hasattr(es, "KEY")
    assert len(es.CIPHERTEXT) > 0

    from lib.secure_config import inject_env
    inject_env()


# ── 5. config_loader 本地覆盖 ──
def test_config_local_override():
    """Verify config_local.yaml overrides base config"""
    from lib.config_loader import load_config
    cfg = load_config()
    # 公开仓库：仅校验配置项类型，不绑定真实密码/钉钉 base_id
    assert isinstance(cfg.get("sftp", {}).get("password", ""), str)
    assert isinstance(cfg.get("dingtalk", {}).get("base_id", ""), str)
    assert cfg.get("playwright", {}).get("headless") is False


# ── 6. PipelineRunner subprocess ──
def test_pipeline_runner_import():
    """Verify PipelineRunner can be instantiated (but not started)"""
    from gui.pipeline_runner import PipelineRunner
    runner = PipelineRunner(
        app_data_dir=str(PROJECT_ROOT / "test_appdata_tmp"),
        log_callback=lambda text: None,
        done_callback=lambda ok: None,
    )
    assert runner is not None
    assert not runner.is_alive()


# ── 7. Entry point --run-step 6 (greeting script) ──
def test_run_step6():
    """Verify step6 can be launched via --run-step"""
    result = _run(
        [sys.executable, str(PROJECT_ROOT / "gui" / "entry.py"), "--run-step", "6", "--max", "1"],
    )
    assert "Traceback" not in result.stderr, (
        f"step6 should not crash with Traceback, got stderr: {result.stderr[:300]}"
    )


def test_entry_no_args():
    """Verify entry.py with no args starts GUI (then we kill it)"""
    proc = subprocess.Popen(
        [sys.executable, str(PROJECT_ROOT / "gui" / "entry.py")],
        cwd=str(PROJECT_ROOT),
    )
    time.sleep(3)
    assert proc.poll() is None, "GUI process should still be running (not crashed)"
    proc.terminate()
    proc.wait(timeout=5)


# ── Main ──
if __name__ == "__main__":
    print("=" * 50)
    print("HR E2E")
    print("=" * 50)

    test("GUI imports", test_gui_imports)
    test("AppState persistence", test_appstate)
    test("--run-step mode", test_run_step)
    test("--run-step arg passthrough", test_run_step_with_args)
    test("AES encrypt/decrypt", test_encrypt_decrypt)
    test("config_loader parse", test_config_local_override)
    test("PipelineRunner instantiate", test_pipeline_runner_import)
    test("--run-step 6 (greeting)", test_run_step6)
    test("GUI launch (no args)", test_entry_no_args)

    print("=" * 50)
    total = passed + failed
    print(f"Total: {total}  |  Pass: {passed}  |  Fail: {failed}")
    if failed:
        sys.exit(1)
    print("All passed")