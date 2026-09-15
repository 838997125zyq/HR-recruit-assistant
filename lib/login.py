"""51job 登录（含极验滑块 + 短信验证码人工输入）

51job 真实 DOM（Element UI）：
- 手机号输入框: <input placeholder="手机号">
- 验证码输入框: <input placeholder="验证码">
- 获取验证码按钮: <span class="primary_span sent_code">获取验证码</span>
- 登录按钮: <button>立即登录</button>
- 已登录检测: text=退出（用户菜单）
- 极验滑块: .geetest_panel_loading_content / .geetest_panel_success_title
"""
import asyncio
import json
import shutil
import sys
from pathlib import Path
from typing import Optional

# Bootstrap: 让 `python lib/login.py` 也能找到 lib 包
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from playwright.async_api import BrowserContext, Page, async_playwright

from lib.config_loader import load_config
from lib.logger import setup_logger

log = setup_logger()


def _profile_dir_for(storage_state_path: Path) -> Path:
    return storage_state_path.parent / "chromium_profile"


async def _save_storage_state(context: BrowserContext, storage_state_path: Path) -> None:
    storage_state_path.parent.mkdir(parents=True, exist_ok=True)
    await context.storage_state(path=str(storage_state_path))


async def _restore_storage_state(context: BrowserContext, storage_state_path: Path) -> None:
    if not storage_state_path.exists():
        return
    try:
        state = json.loads(storage_state_path.read_text(encoding="utf-8"))
        cookies = state.get("cookies") or []
        if cookies:
            await context.add_cookies(cookies)
    except Exception as e:
        log.warning(f"恢复 storage_state 到持久化 profile 失败: {e}")


def clear_login_state(storage_state_path: str | Path) -> None:
    storage_state_path = Path(storage_state_path)
    profile_dir = _profile_dir_for(storage_state_path)
    if profile_dir.exists():
        shutil.rmtree(profile_dir, ignore_errors=True)
    if storage_state_path.exists():
        storage_state_path.unlink()


# ============ 选择器（基于真实 DOM 勘察）============
PHONE_INPUT = "input[placeholder='手机号']"
CODE_INPUT = "input[placeholder='验证码']"
SEND_CODE_BTN = ".primary_span.sent_code"  # 获取验证码（Element UI）
LOGIN_BTN = "button:has-text('立即登录')"  # 不是"登录"
SMS_TAB = "text=短信登录"
LOGOUT_BTN = "text=退出"
GEETEST_LOADING = ".geetest_panel_loading_content"
GEETEST_SUCCESS = ".geetest_panel_success_title"


async def prepare_sms_login(page: Page, phone: str) -> bool:
    """切到短信登录，自动填手机号并点击获取验证码。"""
    try:
        sms_tab = page.locator(SMS_TAB).first
        if await sms_tab.count() > 0:
            await sms_tab.click(force=True, timeout=5000)
            await asyncio.sleep(0.5)
    except Exception:
        log.warning("短信登录 tab 不可见，尝试直接找输入框")

    phone_selectors = [PHONE_INPUT, "input[type=tel]", "input[placeholder*='手机']"]
    filled = False
    for selector in phone_selectors:
        try:
            phone_input = page.locator(selector).first
            await phone_input.wait_for(state="visible", timeout=3000)
            await phone_input.fill("")
            await phone_input.fill(phone)
            filled = True
            break
        except Exception:
            continue
    if not filled:
        log.warning("自动填写手机号失败，请在浏览器里手动填写")
        return False
    log.info(f"已输入手机号: {phone}")

    send_selectors = [SEND_CODE_BTN, "text=获取验证码", "span:has-text('获取验证码')", "button:has-text('获取验证码')"]
    for selector in send_selectors:
        try:
            send_btn = page.locator(selector).first
            if await send_btn.count() > 0:
                await send_btn.click(force=True, timeout=5000)
                log.info("已点击'获取验证码'")
                return True
        except Exception:
            continue
    log.warning("自动点击获取验证码失败，请在浏览器里手动点击")
    return False


async def is_logged_in(page: Page) -> bool:
    """检查是否已登录（找"退出"按钮）"""
    try:
        count = await page.locator(LOGOUT_BTN).count()
        return count > 0
    except Exception:
        return False


async def wait_for_captcha_solved(page: Page, timeout: int = 120) -> bool:
    """等待用户完成极验滑块（'通过验证' 出现）"""
    log.warning("⚠️ 检测到极验滑块验证码，请在浏览器里手动完成")
    try:
        await page.wait_for_selector(GEETEST_SUCCESS, state="visible", timeout=timeout * 1000)
        log.info("✅ 极验滑块已通过")
        return True
    except Exception:
        log.error("❌ 极验滑块超时未完成")
        return False


async def login_51job(
    phone: str,
    storage_state_path: str | Path,
    headless: bool = False,
) -> bool:
    """登录 51job ehire，保存 storage_state

    - 已登录 → 直接返回
    - 未登录 → 短信登录 + 极验滑块人工 + 验证码人工输入
    """
    storage_state_path = Path(storage_state_path)
    storage_state_path.parent.mkdir(parents=True, exist_ok=True)

    async with async_playwright() as p:
        profile_dir = _profile_dir_for(storage_state_path)
        profile_dir.mkdir(parents=True, exist_ok=True)
        context = await p.chromium.launch_persistent_context(
            user_data_dir=str(profile_dir),
            headless=headless,
            slow_mo=100,
        )
        await _restore_storage_state(context, storage_state_path)
        try:
            page = context.pages[0] if context.pages else await context.new_page()
            await page.goto("https://ehire.51job.com/", wait_until="domcontentloaded")
            await asyncio.sleep(3)

            # 51job 会自动跳到登录页（如果未登录）
            if "/Revision/login" in page.url or "login" in page.url.lower():
                pass  # 在登录页
            else:
                await page.goto("https://ehire.51job.com/Revision/login", wait_until="domcontentloaded")
                await asyncio.sleep(2)

            if await is_logged_in(page):
                log.info("✅ 51job 已登录（复用 storage_state）")
                await context.storage_state(path=str(storage_state_path))
                return True

            # 1-3. 切换短信登录、输入手机号、点击获取验证码
            log.info("准备短信登录并触发验证码...")
            await prepare_sms_login(page, phone)
            log.info("等待极验滑块...")

            # 4. 处理极验滑块（如有）
            if await page.locator(GEETEST_LOADING).count() > 0 or await page.locator(".geetest_panel").count() > 0:
                log.warning("⚠️ 请在弹出的浏览器窗口里完成极验滑块验证")
                ok = await wait_for_captcha_solved(page, timeout=120)
                if not ok:
                    await page.screenshot(path=str(storage_state_path.parent / "geetest_failed.png"))
                    return False
            await asyncio.sleep(1)

            # 5. 暂停等待用户输入手机收到的验证码
            log.warning("[SMS] 验证码已发送（滑块通过后），请查看手机短信")
            captcha = input("请输入 51job 验证码（输入后回车）: ").strip()
            if not captcha:
                log.error("验证码为空")
                return False

            # 6. 填验证码（程序填，避免用户切窗口慢导致验证码过期）
            code_input = page.locator(CODE_INPUT).first
            await code_input.fill(captcha)
            log.info(f"已填验证码: {captcha[:2]}***{captcha[-2:]}（已脱敏）")

            # 7. 等待用户手动点"立即登录"——程序不再自动 click（避免 51job 风控）
            log.warning("[ACTION] 现在请在浏览器窗口里：")
            log.warning("   1. 检查验证码是否填好（6 位数字）")
            log.warning("   2. 手动点击'立即登录'按钮")
            log.warning("   3. 看到登录成功页面后回到控制台按回车")
            log.info("回到控制台按回车确认...")

            # 8. 用户手动确认登录成功（最稳的方式：避免任何 DOM 探测失败）
            input("确认登录成功后按回车: ")

            # 保险检查：URL 是否已跳离登录页 + 是否能看到"退出"按钮
            current_url = page.url
            has_logout = await page.locator("text=退出").count() > 0
            if "/Revision/login" in current_url and not has_logout:
                log.warning(f"⚠️ 当前 URL 仍在登录页: {current_url}")
                log.warning("   可能登录未成功，但程序仍可保存当前 storage_state（可能无效）")
                ans = input("是否仍要保存？(y/N): ").strip().lower()
                if ans != "y":
                    log.error("❌ 用户取消保存，登录失败")
                    return False

            await _save_storage_state(context, storage_state_path)
            log.info(f"✅ storage_state 已保存: {storage_state_path}")
            return True

        finally:
            await context.close()


async def new_logged_in_context(
    headless: bool = False,
    storage_state_path: str | Path | None = None,
) -> tuple["BrowserContext", "Page"]:
    """启动一个已登录的 Playwright context + page + playwright（调用方负责关闭）

    Returns: (browser, context, page, playwright_instance)
    """
    cfg = load_config()
    storage_state_path = storage_state_path or cfg.get("playwright", {}).get(
        "storage_state_path", "D:\\resume-crawler\\storage_state.json"
    )
    storage_state_path = Path(storage_state_path)

    if not storage_state_path.exists():
        log.error(f"storage_state 不存在: {storage_state_path}；请先跑 login_51job()")
        raise FileNotFoundError(storage_state_path)

    pw = await async_playwright().start()
    profile_dir = _profile_dir_for(storage_state_path)
    profile_dir.mkdir(parents=True, exist_ok=True)
    context = await pw.chromium.launch_persistent_context(
        user_data_dir=str(profile_dir),
        headless=headless,
        slow_mo=100,
    )
    await _restore_storage_state(context, storage_state_path)
    page = context.pages[0] if context.pages else await context.new_page()
    if storage_state_path.exists():
        await _save_storage_state(context, storage_state_path)
    return context, context, page, pw


async def verify_login(
    cfg: dict | None = None,
    storage_state_path: str | Path | None = None,
    force_relogin: bool = False,
) -> bool:
    """登录预检：打开可见浏览器，检查 51job 登录态是否有效

    流程：
    1. 打开可见浏览器 → 去搜索页
    2. 如果被重定向到登录页 → 弹窗让用户在浏览器里自己完成登录
       （程序自动填手机号 + 点获取验证码，后续滑块验证码+登录由用户操作）
    3. 程序用轮询等待登录成功（最多等 5 分钟）
    4. 刷新 storage_state，关闭浏览器

    Returns: True=已登录 / False=登录失败或超时
    """
    cfg = cfg or load_config()
    storage_state_path = storage_state_path or cfg.get("playwright", {}).get(
        "storage_state_path", "D:\\resume-crawler\\storage_state.json"
    )
    storage_state_path = Path(storage_state_path)
    phone = cfg.get("51job_account", {}).get("phone", "13800000000")

    if force_relogin:
        log.warning("🔁 已启用强制重新登录：清理旧 51job 会话，重新获取最新登录态")
        clear_login_state(storage_state_path)

    log.info("=" * 50)
    log.info("🔐 登录态预检：打开浏览器检查 51job 会话...")
    log.info("=" * 50)

    async with async_playwright() as p:
        profile_dir = _profile_dir_for(storage_state_path)
        profile_dir.mkdir(parents=True, exist_ok=True)
        context = await p.chromium.launch_persistent_context(
            user_data_dir=str(profile_dir),
            headless=False,
            slow_mo=100,
        )
        await _restore_storage_state(context, storage_state_path)
        try:
            page = context.pages[0] if context.pages else await context.new_page()
            await page.goto("https://ehire.51job.com/Revision/talent/search", wait_until="domcontentloaded", timeout=30000)
            await asyncio.sleep(3)

            # 检查是否被重定向到登录页
            redirected = force_relogin or "/Revision/login" in page.url or "login" in page.url.lower()
            if force_relogin:
                await page.goto("https://ehire.51job.com/Revision/login", wait_until="domcontentloaded", timeout=30000)
                await asyncio.sleep(2)

            if redirected:
                log.warning("⚠️ 登录态已过期，请在浏览器中重新登录")
                log.warning("   程序将自动填手机号 + 点获取验证码，你只需：")
                log.warning("   1. 完成滑块验证")
                log.warning("   2. 查手机短信验证码并填入浏览器")
                log.warning("   3. 手动点击「立即登录」")
                log.warning("   ⏳ 程序将等待最多 5 分钟，登录成功后自动继续...")

                # 帮用户填手机号并点获取验证码
                ok = await prepare_sms_login(page, phone)
                if not ok:
                    log.warning("自动填手机号/点获取验证码失败，请在浏览器里手动操作")

                # 轮询等待登录成功：最多等 5 分钟，每 3 秒检查一次
                LOGIN_TIMEOUT = 300  # 5 分钟
                POLL_INTERVAL = 3
                waited = 0
                logged_in = False
                while waited < LOGIN_TIMEOUT:
                    await asyncio.sleep(POLL_INTERVAL)
                    waited += POLL_INTERVAL
                    try:
                        current = page.url
                        has_logout = await page.locator(LOGOUT_BTN).count() > 0
                        # 登录成功标志：未在登录页 且 (URL 含搜索 或 看到退出按钮)
                        if "/Revision/login" not in current and "/login" not in current.lower():
                            if has_logout or "talent" in current or "search" in current:
                                logged_in = True
                                break
                    except Exception:
                        pass
                    if waited % 30 == 0:  # 每 30 秒提醒一次
                        log.warning(f"   ⏳ 仍在等待登录完成...（已等 {waited}s）")

                if not logged_in:
                    log.error(f"❌ 登录超时（{LOGIN_TIMEOUT}s 内未检测到登录成功）")
                    return False

                log.info("✅ 检测到登录成功")
            else:
                log.info("✅ 登录态有效")

            await _save_storage_state(context, storage_state_path)
            log.info(f"✅ storage_state 已保存: {storage_state_path}")
            return True

        finally:
            await context.close()


async def verify_login_silent(
    cfg: dict | None = None,
    storage_state_path: str | Path | None = None,
    headless: bool = True,
) -> bool:
    """静默登录预检：headless 模式下检查 storage_state 是否仍有效

    与 verify_login() 不同，此函数不在浏览器中弹出窗口，
    适合在已确认用户有有效登录态的场景下做快速验证。

    如果静默检测发现过期，会打印日志并返回 False，由调用方决定是否调 verify_login() 弹窗。
    """
    cfg = cfg or load_config()
    storage_state_path = storage_state_path or cfg.get("playwright", {}).get(
        "storage_state_path", "D:\\resume-crawler\\storage_state.json"
    )
    storage_state_path = Path(storage_state_path)

    if not storage_state_path.exists():
        log.warning("storage_state 不存在，需要登录")
        return False

    async with async_playwright() as p:
        profile_dir = _profile_dir_for(storage_state_path)
        profile_dir.mkdir(parents=True, exist_ok=True)
        context = await p.chromium.launch_persistent_context(
            user_data_dir=str(profile_dir),
            headless=headless,
        )
        await _restore_storage_state(context, storage_state_path)
        try:
            page = context.pages[0] if context.pages else await context.new_page()
            await page.goto("https://ehire.51job.com/Revision/talent/search", wait_until="domcontentloaded", timeout=15000)
            await asyncio.sleep(2)

            if "/Revision/login" in page.url or "login" in page.url.lower():
                log.warning("⏳ 静默检测：登录态已过期")
                return False

            await _save_storage_state(context, storage_state_path)
            return True
        finally:
            await context.close()


if __name__ == "__main__":
    cfg = load_config()
    phone = cfg.get("51job_account", {}).get("phone", "13800000000")
    storage = cfg.get("playwright", {}).get("storage_state_path", "D:\\resume-crawler\\storage_state.json")
    asyncio.run(login_51job(phone, storage, headless=False))