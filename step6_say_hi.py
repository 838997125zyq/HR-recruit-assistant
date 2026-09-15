"""step6 - 批量打招呼（51job ehire）

策略（用户最终确认）：
1. 只处理当天 step2_scored.json 中已筛选、且 Step5 已推送到钉钉的候选人
2. 195 点数平均分给 N 个岗位（用完为止）
3. 单个候选人流程：
   a. 搜 userid → 详情页
   b. 检查 .resume_detail_header_status_interviews 是否存在 → 已沟通则跳过（status=2）
   c. 点 button.store_resume_button（最小 rect.y）触发默认招呼
   d. 等 IM 侧栏 5s → **校验**侧栏标题里的姓名 == 候选人姓名（防止发到错人）
   e. 在 IM 输入框里再输入我们的固定招呼语 → 点发送
   f. 写 say_hi_status=1
4. 反封：点击间隔 3-8s 随机；每 50 人休 30s
5. 中断恢复：写 step6_say_hi_index.json，下次跳过 status=1 的

⚠️ 安全开关：
- --dry-run-one 只处理第一个，停在浏览器里 5 分钟供人工验证
- --max N 上限处理 N 个
"""
import argparse
import asyncio
import json
import random
import sys
from collections import defaultdict
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from lib.config_loader import load_config
from lib.db import fetch_pushed_to_dingtalk, update_say_hi_status
from lib.recruitment_requirements import load_recruitment_positions
from lib.logger import setup_logger
from lib.login import new_logged_in_context
from lib.scraper import select_job  # DOM 交互式岗位切换

log = setup_logger()


# ============== 浏览器 driver 崩溃检测与续跑 ==============
MAX_BROWSER_RETRIES = 3  # 单次运行内最多重启 browser context 的次数
FATAL_DRIVER_PATTERNS = (
    "Connection closed while reading from the driver",
    "Connection closed",
    "Target closed",
    "Browser closed",
    "Browser context closed",
    "Page closed",
    "Protocol error",
)


def _is_fatal_driver_error(e: Exception) -> bool:
    """识别 Playwright driver pipe 已断这类不可恢复的致命错误"""
    msg = str(e)
    return any(p in msg for p in FATAL_DRIVER_PATTERNS)


# ============== 选择器（从 probe 确认）==============
SEARCH_URL = "https://ehire.51job.com/Revision/talent/search"
# 真实 Hi 按钮（从 probe_detail_html 确认是 div.el-tooltip.btn_item，不是 button）
HI_BUTTON_SELECTOR = "div.el-tooltip.btn_item"
# 已沟通信号（从 probe_chatted_button 确认）
CHATTED_STAMP_SELECTOR = ".resume_detail_header_status_interviews"
# IM 侧栏（从 _probe_hi_modal.json 确认是 #imComponentApp，position:fixed z-index:1500）
IM_APP_ID = "imComponentApp"


def allocate_quota(by_position: dict[str, list[dict]], total_quota: int) -> dict[str, int]:
    """把 total_quota 平均分给岗位，剩余从前往后多给"""
    if not by_position:
        return {}
    n = len(by_position)
    base = total_quota // n
    extra = total_quota - base * n
    quotas = {}
    positions_sorted = sorted(by_position.keys())  # 稳定顺序
    for i, pos in enumerate(positions_sorted):
        quotas[pos] = base + (1 if i < extra else 0)
        # 不能超过该岗位的实际待打数
        quotas[pos] = min(quotas[pos], len(by_position[pos]))
    return quotas


def load_step2_selected(step2_path: Path) -> tuple[dict[str, set[str]], dict[str, dict]]:
    """读取当天 Step2 已筛选名单，Step6 不再从历史待打招呼池补人。"""
    if not step2_path.exists():
        raise FileNotFoundError(f"未找到 Step2 筛选结果: {step2_path}")
    with open(step2_path, "r", encoding="utf-8") as f:
        step2_data = json.load(f)

    allowed_by_pos: dict[str, set[str]] = defaultdict(set)
    info_by_uid: dict[str, dict] = {}
    for pos, cands in step2_data.items():
        if not isinstance(cands, list):
            continue
        for c in cands:
            uid = str(c.get("userid") or "").strip()
            if not uid:
                continue
            allowed_by_pos[pos].add(uid)
            info_by_uid[uid] = c
    if not info_by_uid:
        raise RuntimeError(f"Step2 筛选结果为空: {step2_path}")
    return dict(allowed_by_pos), info_by_uid


async def _read_subscribes_list(page) -> list[dict]:
    """从 Vue subscribesList 读取岗位→jobid 映射"""
    return await page.evaluate(r"""
        () => {
            const tsc = document.querySelector('.talent-search-container');
            const vm = tsc && tsc.__vue__;
            const subs = (vm && vm.$data && vm.$data.subscribesList) || [];
            const out = [];
            for (const s of subs) {
                const jobname = s.last_search_job_name || s.title || '';
                const jobid = s.last_search_jobid || s.id || '';
                if (jobname && jobid) out.push({jobname, jobid});
            }
            return out;
        }
    """)


def _match_position(subscribes: list[dict], target: str) -> dict:
    """从 subscribesList 中匹配目标岗位，返回 {jobid, jobname, matched}

    匹配策略（严格，避免歧义如"售后客服"误配"售前客服"）：
    1. 精确匹配
    2. startWith / endWith 关系（一个名字完整包含另一个的开头或结尾）
    3. 兜底：仅设 jobname，不设 jobid
    """
    for s in subscribes:
        if s["jobname"] == target:
            return {"jobid": s["jobid"], "jobname": s["jobname"], "matched": True}
    for s in subscribes:
        a, b = s["jobname"], target
        if a.startswith(b) or b.startswith(a) or a.endswith(b) or b.endswith(a):
            return {"jobid": s["jobid"], "jobname": a, "matched": True}
    return {"jobid": "", "jobname": target, "matched": False}


async def select_position_by_vue(page, job_position: str) -> dict:
    """在搜索页通过 Vue data 设置 selectJob，使 Hi聊关联到正确岗位

    先用 Python 读取 subscribesList 做精准匹配（避免 substring 歧义），
    再写入 Vue selectJob。
    """
    subscribes = await _read_subscribes_list(page)
    matched = _match_position(subscribes, job_position)

    result = await page.evaluate(r"""
        ({jobname, jobid}) => {
            const tsc = document.querySelector('.talent-search-container');
            const vm = tsc && tsc.__vue__;
            if (!vm || !vm.$data) return {ok: false, reason: 'no_vm'};
            vm.$data.selectJob = {
                jobid: jobid || '',
                jobname: jobname || '',
                funtypeKeyword: jobname || '',
            };
            try {
                const ev = new CustomEvent('position-changed', {bubbles: true});
                tsc.dispatchEvent(ev);
            } catch(e) {}
            return {ok: true, jobname, jobid: jobid || ''};
        }
    """, {"jobname": matched["jobname"], "jobid": matched["jobid"]})
    result["method"] = "subscribesList" if matched["matched"] else "direct_set"
    return result


async def goto_detail(page, userid: str, name: str, job_position: str,
                      search_load_seconds: int, detail_load_seconds: int):
    """搜 userid → 进详情页（处理新标签页）

    流程：先选岗位 → 再填 userid → 搜 → 进详情

    Returns: (detail_page, opened_new_tab: bool) 或 None
    """
    await page.goto(SEARCH_URL, wait_until="domcontentloaded", timeout=30000)
    await asyncio.sleep(2)
    if "/Revision/login" in page.url:
        raise RuntimeError("登录态过期")

    # 0. 选择岗位（DOM 交互方式，触发后端 API 上下文切换）
    if job_position:
        ok = await select_job(page, job_position)
        if ok:
            log.info(f"  ✅ 已切换到岗位: {job_position}")
        else:
            log.warning(f"  ⚠️ 岗位切换未成功: {job_position}，使用当前默认岗位")

    # 1. 填 userid
    await page.evaluate("""
        (uid) => {
            const inputs = Array.from(document.querySelectorAll('input.el-input__inner'));
            for (const inp of inputs) {
                const ph = inp.getAttribute('placeholder') || '';
                if (!ph.includes('姓名') && !ph.includes('期望') && !ph.includes('性别')
                    && !ph.includes('求职状态') && !ph.includes('请输入') && ph.length > 1) {
                    const setter = Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, 'value').set;
                    setter.call(inp, uid);
                    inp.dispatchEvent(new Event('input', { bubbles: true }));
                    inp.dispatchEvent(new Event('change', { bubbles: true }));
                    return;
                }
            }
        }
    """, userid)
    await asyncio.sleep(0.5)

    # 点搜索
    await page.evaluate(r"""
        () => {
            const btns = Array.from(document.querySelectorAll('button.el-button--primary'));
            for (const b of btns) {
                if ((b.innerText||'').trim() === '搜索') { b.click(); return; }
            }
        }
    """)
    await asyncio.sleep(search_load_seconds)

    # 点候选人姓名进详情页（注意新标签页）
    context = page.context
    before_pages = len(context.pages)
    clicked = await page.evaluate(r"""
        () => {
            const card = document.querySelector('div.item.resume-card');
            if (!card) return false;
            const sel = ['.firstline .name a', '.firstline .name', 'a.name', '.user .name'];
            for (const s of sel) {
                const el = card.querySelector(s);
                if (el && el.offsetParent !== null) { el.click(); return true; }
            }
            return false;
        }
    """)
    if not clicked:
        log.warning(f"   ⚠️ {userid} 找不到候选人卡片")
        return None, False

    await asyncio.sleep(detail_load_seconds)
    detail_page = page
    opened_new = False
    if len(context.pages) > before_pages:
        detail_page = context.pages[-1]
        await detail_page.bring_to_front()
        await asyncio.sleep(2)
        opened_new = True

    return detail_page, opened_new


async def is_already_chatted(detail_page) -> tuple[bool, str]:
    """检查详情页是否已显示「沟通日期」标记

    区分三种情况：
    - "投递日期" → 候选人主动投递，但未沟通过 → Hi 按钮可用
    - "沟通日期" → 已沟通过 → 跳过
    """
    info = await detail_page.evaluate(f"""
        () => {{
            const els = document.querySelectorAll('{CHATTED_STAMP_SELECTOR}');
            if (!els || els.length === 0) {{
                return {{ exists: false, text: '', is_chatted: false }};
            }}
            for (const el of els) {{
                const t = (el.innerText || '').trim();
                if (t.includes('沟通日期')) {{
                    return {{ exists: true, text: t, is_chatted: true }};
                }}
            }}
            // 有元素但只有"投递日期"没有"沟通日期"
            const firstText = (els[0].innerText || '').trim();
            return {{ exists: true, text: firstText, is_chatted: false }};
        }}
    """)
    if info.get("is_chatted"):
        return True, info.get("text", "")
    return False, info.get("text", "")


async def click_hi_button(detail_page) -> str:
    """点详情页右侧栏那个「立即Hi聊」按钮

    Hi 按钮真实 DOM（从 probe_detail_html 确认）：
    div.per_info_wrap_right > div.btn_wrap > div.el-badge > div.el-tooltip.btn_item.btn_item_bg { "立即Hi聊" }
    不是 button 元素！

    注意：此元素是 sticky/fixed 定位，offsetParent=null / rect=0 是正常的，
    不能用常规 visible 判断，直接用文本匹配 + exist
    """
    clicked = await detail_page.evaluate(r"""
        () => {
            const bodyText = (document.body && document.body.innerText) || '';
            if (/点数不足|Hi聊点数不足|剩余点数不足|权益不足|暂无可用点数|余额不足|点数已用完|今日.*已用完/.test(bodyText)) {
                return { ok: false, reason: 'quota_empty', text: bodyText.slice(0, 300) };
            }
            const items = Array.from(document.querySelectorAll('div.el-tooltip.btn_item'));
            const hi = items.filter(d => {
                const t = (d.innerText || '').trim();
                return t.includes('Hi聊') || t === '立即Hi聊';
            });
            if (!hi.length) return { ok: false, reason: 'no_element', count: items.length };
            // 取 rect.x 最大的 = 右侧栏的那个
            hi.sort((a, b) => b.getBoundingClientRect().x - a.getBoundingClientRect().x);
            const target = hi[0];
            const text = (target.innerText || '').trim();
            const cls = (typeof target.className === 'string') ? target.className : '';
            if (target.getAttribute('aria-disabled') === 'true' || /disabled|is-disabled/.test(cls)) {
                return { ok: false, reason: 'quota_empty', text };
            }
            target.dispatchEvent(new MouseEvent('click', { bubbles: true, cancelable: true }));
            return { ok: true, text };
        }
    """)
    if not clicked.get("ok"):
        if clicked.get("reason") == "quota_empty":
            log.error(f"   ❌ Hi 聊点数不足或按钮不可用，停止后续打招呼: {clicked.get('text', '')[:80]}")
            return "quota_empty"
        log.warning(f"   ⚠️ 找不到 Hi 按钮: {clicked}")
        return "failed"
    log.info(f"   ✅ 点了 Hi 按钮 text='{clicked.get('text')}'")
    return "clicked"


async def verify_im_target(detail_page, expected_name: str) -> tuple[bool, str]:
    """点 Hi 后 IM 侧栏会切到目标对话，校验侧栏当前对话标题里的姓名"""
    info = await detail_page.evaluate(rf"""
        () => {{
            const app = document.getElementById('{IM_APP_ID}');
            if (!app) return {{ found: false, reason: 'no_im_app' }};
            // 找当前对话的标题（通常是顶部一个明显的姓名 span/h*）
            // 优先 .chat-title / .header / [class*=name]，文本长度 < 10 的
            const candidates = [];
            const all = app.querySelectorAll('span, h1, h2, h3, h4, div');
            for (const el of all) {{
                if (el.offsetParent === null) continue;
                const t = (el.innerText || '').trim();
                if (t.length === 0 || t.length > 8) continue;
                // 只看顶部 200px
                const r = el.getBoundingClientRect();
                if (r.y > 200) continue;
                if (r.width === 0) continue;
                const cls = (typeof el.className === 'string') ? el.className : '';
                if (/title|header|name|chat/i.test(cls) || el.tagName.toLowerCase().match(/^h[1-4]$/)) {{
                    candidates.push({{ text: t, cls, y: Math.round(r.y) }});
                }}
            }}
            return {{ found: true, candidates }};
        }}
    """)
    if not info.get("found"):
        return False, info.get("reason", "")
    cands = info.get("candidates", [])
    titles = [c["text"] for c in cands]
    matched = expected_name in titles or any(expected_name in t for t in titles)
    return matched, "|".join(titles[:5])


async def send_followup_message(detail_page, message: str, send_after_hi_delay_sec: int) -> str:
    """在 IM 侧栏输入框追发我们的固定话术"""
    await asyncio.sleep(send_after_hi_delay_sec)

    quota_info = await detail_page.evaluate(r"""
        () => {
            const text = (document.body && document.body.innerText) || '';
            const matched = text.match(/点数不足|Hi聊点数不足|剩余点数不足|权益不足|暂无可用点数|余额不足|点数已用完|今日[^\n]{0,20}已用完/);
            return matched ? matched[0] : '';
        }
    """)
    if quota_info:
        log.error(f"   ❌ Hi 聊点数不足，停止后续打招呼: {quota_info}")
        return "quota_empty"

    # 1. 找 IM 输入框 + 填话术：IM 侧栏可能加载慢，no_input 时重试 3 次
    # 重试都失败不再直接判 quota_empty —— 历史经验：误判会让整批候选人被错误跳过
    typed = None
    for attempt in range(3):
        typed = await detail_page.evaluate(rf"""
            (msg) => {{
                const app = document.getElementById('{IM_APP_ID}');
                if (!app) return {{ ok: false, reason: 'no_im_app' }};
                let target = null;
                const eds = app.querySelectorAll('[contenteditable="true"]');
                for (const e of eds) {{
                    if (e.offsetParent === null) continue;
                    const r = e.getBoundingClientRect();
                    if (r.width < 100 || r.height < 20) continue;
                    target = e;
                    break;
                }}
                if (!target) {{
                    const tas = app.querySelectorAll('textarea');
                    for (const t of tas) {{
                        if (t.offsetParent === null) continue;
                        const r = t.getBoundingClientRect();
                        if (r.width < 100) continue;
                        target = t;
                        break;
                    }}
                }}
                if (!target) return {{ ok: false, reason: 'no_input' }};
                target.focus();
                if (target.tagName.toLowerCase() === 'textarea') {{
                    const setter = Object.getOwnPropertyDescriptor(window.HTMLTextAreaElement.prototype, 'value').set;
                    setter.call(target, msg);
                    target.dispatchEvent(new Event('input', {{ bubbles: true }}));
                    target.dispatchEvent(new Event('change', {{ bubbles: true }}));
                }} else {{
                    target.innerText = msg;
                    target.dispatchEvent(new Event('input', {{ bubbles: true }}));
                }}
                return {{ ok: true, tag: target.tagName.toLowerCase() }};
            }}
        """, message)
        if typed.get("ok"):
            break
        if typed.get("reason") == "no_im_app":
            break
        if attempt < 2:
            log.warning(f"   ⏳ IM 输入框未就绪，等 2 秒重试 (attempt {attempt+1}/3)")
            await asyncio.sleep(2)

    if not typed.get("ok"):
        # 重试 3 次都失败：再次检查页面是否真的出现 quota 弹窗文字
        quota_info_retry = await detail_page.evaluate(r"""
            () => {
                const text = (document.body && document.body.innerText) || '';
                const matched = text.match(/点数不足|Hi聊点数不足|剩余点数不足|权益不足|暂无可用点数|余额不足|点数已用完|今日[^\n]{0,20}已用完/);
                return matched ? matched[0] : '';
            }
        """)
        if quota_info_retry:
            log.error(f"   ❌ IM 输入框缺失 + 页面检测到点数不足文字: {quota_info_retry}")
            return "quota_empty"
        # 重试 3 次仍 no_input 且页面无点数不足文字：单个候选人 IM 侧栏加载失败，
        # 不再直接判 quota_empty（历史教训：误判会让整批候选人被错误跳过）。
        # 改为 failed：跳过该候选人继续下一个；真配额耗尽由主循环连续失败计数器兜底。
        log.warning(f"   ⚠️ IM 输入框 3 次重试失败（无点数不足文字），记 failed 不停止整批: {typed}")
        return "failed"
    log.info(f"   ✅ 已填话术 ({typed.get('tag')})")

    await asyncio.sleep(1)

    # 2. 点发送：button.new-send-button（从 probe 确认）
    sent = await detail_page.evaluate(rf"""
        () => {{
            const app = document.getElementById('{IM_APP_ID}');
            if (!app) return {{ ok: false, reason: 'no_im_app' }};
            const text = (document.body && document.body.innerText) || '';
            const quotaMatched = text.match(/点数不足|Hi聊点数不足|剩余点数不足|权益不足|暂无可用点数|余额不足|点数已用完|今日[^\n]{{0,20}}已用完/);
            if (quotaMatched) return {{ ok: false, reason: 'quota_empty', text: quotaMatched[0] }};
            // 优先 .new-send-button
            let btn = app.querySelector('button.new-send-button');
            if (!btn || btn.offsetParent === null) {{
                // 兜底：找 text='发送' 且 visible 的 button（排除 wx 交换）
                const all = app.querySelectorAll('button');
                for (const b of all) {{
                    if (b.offsetParent === null) continue;
                    const t = (b.innerText || '').trim();
                    if (t !== '发送') continue;
                    const cls = (typeof b.className === 'string') ? b.className : '';
                    if (cls.includes('exchange-wx')) continue;
                    btn = b;
                    break;
                }}
            }}
            if (!btn) return {{ ok: false, reason: 'no_send_button' }};
            if (btn.disabled) return {{ ok: false, reason: 'send_disabled' }};
            btn.click();
            return {{ ok: true }};
        }}
    """)
    if not sent.get("ok"):
        if sent.get("reason") == "quota_empty":
            log.error(f"   ❌ Hi 聊点数不足，停止后续打招呼: {sent.get('text', '')}")
            return "quota_empty"
        log.warning(f"   ⚠️ 发送失败: {sent}")
        return "failed"
    log.info(f"   ✅ 已点发送")
    return "sent"


async def process_one(page, candidate: dict, cfg: dict, dry_run: bool,
                       position_51job: str = "") -> str:
    """处理 1 个候选人，返回状态字符串：sent | already_chatted | failed | aborted"""
    userid = str(candidate["userid"])
    name = (candidate.get("name") or "").strip()
    job_position = candidate.get("job_position", "")
    log.info(f"========== {userid} ({name}) | {job_position} ==========")

    # 信息日志：候选人期望岗位（来自简历），供参考
    expected_fn = candidate.get("_expected_function", "") or ""
    if expected_fn:
        import re
        expected_fn_clean = re.sub(r"</?em>", "", expected_fn, flags=re.IGNORECASE).strip()
        log.info(f"   ℹ️  候选人期望岗位: {expected_fn_clean}")

    s6 = cfg["step6_say_hi"]
    detail_page = None
    opened_new = False
    try:
        result = await goto_detail(
            page, userid, name, position_51job or candidate.get("job_position", ""),
            search_load_seconds=s6["search_load_seconds"],
            detail_load_seconds=s6["detail_load_seconds"],
        )
        if result is None:
            return "failed"
        detail_page, opened_new = result

        # 已沟通判断
        already, stamp = await is_already_chatted(detail_page)
        if already:
            log.info(f"   ⏭️  已沟通，跳过 stamp='{stamp}'")
            return "already_chatted"

        if dry_run:
            log.warning("   🟡 dry-run 模式：不点 Hi，停 5 分钟供人工验证")
            await asyncio.sleep(300)
            return "aborted"

        # 点 Hi
        hi_status = await click_hi_button(detail_page)
        if hi_status == "quota_empty":
            return "quota_empty"
        if hi_status != "clicked":
            return "failed"

        # 等 IM 侧栏切换
        await asyncio.sleep(s6["im_panel_wait_seconds"])

        # 校验 IM 侧栏目标姓名（仅日志，失败不阻断 — 用户决策：忽略校验直接追发）
        matched, titles = await verify_im_target(detail_page, name)
        if matched:
            log.info(f"   ✅ IM 侧栏姓名匹配 expected='{name}' titles='{titles}'")
        else:
            log.warning(f"   ⚠️ IM 侧栏姓名不匹配 expected='{name}' got='{titles}'（按用户策略：忽略校验，继续追发）")

        # 追发我们的固定话术
        followup_status = await send_followup_message(
            detail_page,
            message=s6["fixed_greeting"],
            send_after_hi_delay_sec=s6["send_after_hi_delay_sec"],
        )
        if followup_status == "quota_empty":
            return "quota_empty"
        if followup_status != "sent":
            log.warning(f"   ⚠️ 追发失败 followup_status={followup_status}，记 failed")
            return "failed"

        # 发完后关掉 IM 弹框（按 ESC 关闭），避免残留影响下一个候选人
        await detail_page.keyboard.press("Escape")
        await asyncio.sleep(1)

        return "sent"
    finally:
        if opened_new and detail_page is not None and detail_page is not page:
            try:
                await detail_page.close()
            except Exception:
                pass
            await asyncio.sleep(1)


async def ensure_logged_in(cfg):
    """登录预检：打开可见浏览器检查 51job 会话是否有效

    之前是 no-op（因 headless 假阳性），现在改为 visible 浏览器真实检测，
    如果过期则弹登录页让用户重登，避免静默失败。
    """
    from lib.login import verify_login
    log.info("🔐 登录预检...")
    ok = await verify_login(cfg)
    if not ok:
        raise RuntimeError("51job 登录预检失败，无法继续打招呼流程")
    log.info("✅ 登录预检通过")


async def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--dry-run-one", action="store_true", help="只跑第一个候选人，停浏览器供人工验证（不发消息）")
    parser.add_argument("--max", type=int, default=None, help="本次最多处理 N 个")
    parser.add_argument("--skip-step2-filter", action="store_true",
                        help="跳过「当天 step2 名单」限制，处理所有 status=0 + 招聘中 + 已推钉钉的候选人（用于重打历史 failed）")
    parser.add_argument("--created-date", type=str, default="",
                        help="只处理 created_at 为该日期(YYYY-MM-DD)的候选人；不填则不限日期")
    parser.add_argument("--keep-browser-open", action="store_true",
                        help="打招呼完成后不自动关闭浏览器，保持窗口供人工核查回复；手动关闭浏览器窗口后程序自动退出")
    args = parser.parse_args()

    cfg = load_config()
    s6 = cfg["step6_say_hi"]

    # 0a. 读 step2_scored.json 限定本次执行范围
    output_root = Path(cfg.get("pipeline", {}).get("output_root", r"D:\简历信息\pipeline"))
    step2_path = output_root / datetime.now().strftime("%Y-%m-%d") / "step2_scored.json"
    if args.skip_step2_filter:
        # 跳过 step2 名单限制：用于重打历史 failed 候选人
        log.warning("⚠️  --skip-step2-filter 已启用：将处理所有 status=0 + 招聘中 + 已推钉钉的候选人，不受当天 step2 名单限制")
        allowed_by_pos: dict[str, set[str]] = {}
        allowed_userids: set[str] = set()
        expected_function_map: dict[str, str] = {}
    else:
        allowed_by_pos, step2_info_by_uid = load_step2_selected(step2_path)
        allowed_userids = set(step2_info_by_uid.keys())
        expected_function_map: dict[str, str] = {
            uid: c.get("expected_function") or ""
            for uid, c in step2_info_by_uid.items()
        }
        log.info(f"📋 Step6 本次仅处理 Step2 已筛选候选人: {sum(len(v) for v in allowed_by_pos.values())} 人 / {len(allowed_by_pos)} 个岗位")

    # 0. 读钉钉招聘需求获取岗位映射（internal → 51job name）和招聘中岗位
    jd_positions = load_recruitment_positions(cfg)
    position_51job_map: dict[str, str] = {}
    active_positions: set[str] = set()
    skip_positions: set[str] = set()
    for p in jd_positions:
        position_51job_map[p["position"]] = p.get("position_51job") or p["position"]
        if p.get("skip"):
            skip_positions.add(p["position"])
        else:
            active_positions.add(p["position"])

    # 1. 拉数据 + 限定为本次 Step2 已筛选、当前招聘中、Step5 已推送成功的候选人
    all_rows = fetch_pushed_to_dingtalk()
    pending = [r for r in all_rows if (r.get("say_hi_status") or 0) == 0]
    # 可选：只处理 created_at = 指定日期的候选人
    if args.created_date:
        pending = [r for r in pending if str(r.get("created_at") or "")[:10] == args.created_date]
        log.info(f"📅 限定 created_at={args.created_date}：剩余 {len(pending)} 人")
    before_filter = len(pending)
    if args.skip_step2_filter:
        # 跳过 step2 名单限制：只过滤「招聘中」+「跳过岗位」
        pending = [
            r for r in pending
            if r.get("job_position") in active_positions
        ]
    else:
        pending = [
            r for r in pending
            if str(r.get("userid") or "") in allowed_userids
            and r.get("job_position") in active_positions
            and str(r.get("userid") or "") in allowed_by_pos.get(r.get("job_position"), set())
        ]
    if skip_positions:
        before_skip = len(pending)
        pending = [r for r in pending if r["job_position"] not in skip_positions]
        if before_skip != len(pending):
            log.info(f"⏭️ 过滤跳过岗位 {skip_positions}（{before_skip}→{len(pending)}）")
    log.info(f"📊 dingtalk_status=1 共 {len(all_rows)}，历史待打招呼 {before_filter}，本次待打招呼 {len(pending)}")

    # 2. 按岗位分组 + 配额
    by_position: dict[str, list[dict]] = defaultdict(list)
    for r in pending:
        by_position[r["job_position"]].append(r)
    quotas = allocate_quota(dict(by_position), s6["total_quota"])
    log.info("📊 配额分配：")
    for pos, q in sorted(quotas.items()):
        log.info(f"   {pos}: {q} / {len(by_position[pos])}")

    # 3. 拼接执行队列（每个 candidate 带上 position_51job + expected_function）
    queue: list[dict] = []
    for pos in sorted(by_position.keys()):
        for cand in by_position[pos][: quotas[pos]]:
            cand["_position_51job"] = position_51job_map.get(pos, pos)
            cand["_expected_function"] = expected_function_map.get(str(cand.get("userid", "")), "")
            queue.append(cand)
    if args.max is not None:
        queue = queue[: args.max]
    if args.dry_run_one:
        queue = queue[:1]
    log.info(f"📊 本次执行队列长度: {len(queue)}")
    if not queue:
        log.info("没有本次需要打招呼的候选人，Step6 结束")
        return

    # 4. 确保登录态
    await ensure_logged_in(cfg)

    browser, context, page, pw = await new_logged_in_context()

    out_dir = Path(cfg["pipeline"]["output_root"]) / datetime.now().strftime("%Y-%m-%d")
    out_dir.mkdir(parents=True, exist_ok=True)
    out_path = out_dir / "step6_say_hi_index.json"
    results: list[dict] = []
    counter = {"sent": 0, "already_chatted": 0, "failed": 0, "aborted": 0, "quota_empty": 0}

    try:
        retry_count = 0
        cursor = 0  # 已处理游标（指向下一个待处理的候选人）
        quota_exhausted = False
        consecutive_failures = 0  # 连续 failed 计数：>=3 时判定真配额耗尽，停止整批
        CONSECUTIVE_FAIL_THRESHOLD = 3
        crashed = False  # 队列为空时循环不执行，此处兜底初始化
        while cursor < len(queue):
            crashed = False
            for i in range(cursor, len(queue)):
                cand = queue[i]
                idx = i + 1
                if quota_exhausted:
                    # Hi 聊点数已耗尽：剩余候选人不实际访问、不写库、不回写钉钉
                    # 仅在本地 results 中记一个 quota_empty，便于下次跑直接复用
                    counter["quota_empty"] = counter.get("quota_empty", 0) + 1
                    results.append({
                        "userid": cand["userid"],
                        "name": cand.get("name"),
                        "job_position": cand.get("job_position"),
                        "record_id": cand.get("dingtalk_record_id"),
                        "status": "quota_empty",
                        "at": datetime.now().isoformat(),
                        "skip_write": True,
                    })
                    log.info(f"   ⏭️  [{idx}/{len(queue)}] {cand['userid']} 跳过（quota_empty，不入库/不回写）")
                    cursor = i + 1
                    continue

                crashed_this = False
                try:
                    status = await process_one(page, cand, cfg, dry_run=args.dry_run_one,
                                               position_51job=cand.get("_position_51job", ""))
                except Exception as e:
                    if _is_fatal_driver_error(e):
                        log.error(f"💥 [{idx}/{len(queue)}] {cand.get('userid')} 触发浏览器 driver 崩溃: {e}")
                        log.warning("⚠️  检测到致命错误，立即停止当前批次（避免后续无效循环，将重启浏览器续跑）")
                        status = "failed"
                        crashed_this = True
                    else:
                        log.error(f"❌ {cand.get('userid')} 异常: {e}")
                        status = "failed"

                counter[status] = counter.get(status, 0) + 1
                now = datetime.now()
                results.append({
                    "userid": cand["userid"],
                    "name": cand.get("name"),
                    "job_position": cand.get("job_position"),
                    "record_id": cand.get("dingtalk_record_id"),
                    "status": status,
                    "at": now.isoformat(),
                    # quota_empty 不回写钉钉；crashed 的也不回写（保持 say_hi_status=0，下次自动重试）
                    "skip_write": status == "quota_empty" or crashed_this,
                })

                # 写库：quota_empty / crashed 都不写，保证下次能重试
                if status != "quota_empty" and not crashed_this:
                    db_status = {"sent": 1, "already_chatted": 2, "failed": 3, "aborted": 0}.get(status, 0)
                    try:
                        update_say_hi_status(cand["userid"], db_status, now if status == "sent" else None)
                    except Exception as e:
                        log.error(f"   ⚠️ 写库失败: {e}")

                # 落盘（每个都存一次，断点续）
                with open(out_path, "w", encoding="utf-8") as f:
                    json.dump({"counter": counter, "results": results}, f, ensure_ascii=False, indent=2)

                log.info(f"   ✅ [{idx}/{len(queue)}] {cand['userid']} → {status}（累计 {counter}）")
                if status == "quota_empty":
                    log.error("❌ Hi 聊点数已用完，本次后续候选人全部跳过（不入库/不回写钉钉）")
                    quota_exhausted = True
                    cursor = i + 1
                    consecutive_failures = 0
                    continue

                # 连续失败计数：单个候选人 IM 加载失败记 failed 不停止；
                # 但若连续 N 个都 failed，基本可判定为真配额耗尽（文字检测漏掉），停止整批
                if status == "failed":
                    consecutive_failures += 1
                    if consecutive_failures >= CONSECUTIVE_FAIL_THRESHOLD:
                        log.error(
                            f"❌ 连续 {consecutive_failures} 个候选人 failed，判定为 Hi 聊点数耗尽（文字检测漏掉），停止整批"
                        )
                        quota_exhausted = True
                        cursor = i + 1
                        continue
                else:
                    consecutive_failures = 0

                cursor = i + 1

                if crashed_this:
                    crashed = True
                    break

                # 反封：随机延时 + 阶段休息
                if idx < len(queue) and not args.dry_run_one:
                    if idx % s6["break_every"] == 0:
                        log.warning(f"   💤 已处理 {idx} 人，休息 {s6['break_seconds']}s")
                        await asyncio.sleep(s6["break_seconds"])
                    else:
                        delay = random.uniform(s6["click_min_delay_sec"], s6["click_max_delay_sec"])
                        await asyncio.sleep(delay)

            # 检测到崩溃，尝试重启 browser context 续跑
            if crashed and cursor < len(queue) and retry_count < MAX_BROWSER_RETRIES and not quota_exhausted:
                retry_count += 1
                remaining = len(queue) - cursor
                log.warning(f"🔄 浏览器崩溃，第 {retry_count}/{MAX_BROWSER_RETRIES} 次重启，从第 {cursor + 1}/{len(queue)} 个候选人续跑（剩余 {remaining} 人）...")
                try:
                    await browser.close()
                except Exception as e:
                    log.warning(f"   旧 browser.close 失败（可忽略）: {e}")
                try:
                    await pw.stop()
                except Exception as e:
                    log.warning(f"   旧 playwright stop 失败（可忽略）: {e}")
                await asyncio.sleep(3)
                browser, context, page, pw = await new_logged_in_context()
                log.info(f"✅ 浏览器已重启，继续处理剩余 {remaining} 个候选人")
            elif crashed and not quota_exhausted:
                log.error(f"❌ 浏览器 driver 崩溃且已达最大重试次数 {MAX_BROWSER_RETRIES}，剩余 {len(queue) - cursor} 个候选人未处理")
                break

        # quota_exhausted 路径下也要把最终 results 落盘
        with open(out_path, "w", encoding="utf-8") as f:
            json.dump({"counter": counter, "results": results}, f, ensure_ascii=False, indent=2)

        # 5. 回写打招呼状态到钉钉表（通过 DWS cli，无需 AppKey）
        if results:
            from lib.sftp_client import SFTPClient

            # 招呼状态 fieldId + 选项映射（quota_empty 不在表内回写，保持"未发送"）
            FIELD_ID = "I9EpHdN"
            STATUS_OPTION = {0: "未发送", 1: "已发送", 2: "已沟通跳过", 3: "失败"}
            status_map = {"sent": 1, "already_chatted": 2, "failed": 3, "aborted": 0}

            # 构建 DWS update records：跳过 quota_empty / skip_write
            updates = []
            for r in results:
                if r.get("skip_write") or r.get("status") == "quota_empty":
                    continue
                record_id = r.get("record_id")
                if not record_id:
                    continue
                status_val = status_map.get(r["status"], 0)
                option = STATUS_OPTION.get(status_val, "未发送")
                updates.append({
                    "recordId": record_id,
                    "cells": {FIELD_ID: option},
                })

            if updates:
                log.info(f"📤 回写打招呼状态到钉钉表（共 {len(updates)} 条）...")
                try:
                    BATCH = 50
                    dt = cfg.get("dingtalk", {})
                    base_id = dt.get("base_id", "")
                    table_id = dt.get("table_id", "")

                    with SFTPClient() as sftp:
                        success = fail = 0
                        for start in range(0, len(updates), BATCH):
                            chunk = updates[start : start + BATCH]
                            chunk_json = json.dumps(chunk, ensure_ascii=False)
                            remote_path = f"/tmp/step6_say_hi_update_{start}.json"

                            # 写远程文件（DWS cli 不能传超大 JSON 字符串，用文件更稳）
                            local_name = f"step6_update_{start}.json"
                            with open(local_name, "w", encoding="utf-8") as f:
                                f.write(chunk_json)
                            sftp._sftp.put(local_name, remote_path)

                            cmd = (
                                f"dws aitable record update "
                                f"--base-id {base_id} "
                                f"--table-id {table_id} "
                                f"--records-file {remote_path} "
                                f"--yes "
                                f"-f json"
                            )
                            out, err, rc = sftp.run_command(cmd)
                            if rc == 0:
                                success += len(chunk)
                            else:
                                fail += len(chunk)

                            # 清理
                            try:
                                sftp.run_command(f"rm -f {remote_path}")
                                import os
                                os.remove(local_name)
                            except Exception:
                                pass
                            import time
                            time.sleep(0.3)

                    log.info(f"✅ 钉钉回写完成: success={success}, fail={fail}")
                except Exception as e:
                    log.error(f"❌ 钉钉回写异常: {e}")

        log.info(f"🎉 step6 完成: {counter}")
        log.info(f"📁 索引: {out_path}")

        # 打招呼完成后保持浏览器打开供人工核查回复（手动关窗后退出，最长等 1 小时）
        keep_open = args.keep_browser_open or cfg.get("step6_say_hi", {}).get("keep_browser_open", False)
        if keep_open and not crashed:
            log.warning("🔎 打招呼完成，浏览器保持打开供人工核查回复。核查完毕后请直接关闭浏览器窗口，程序将自动退出（最长等待 1 小时后自动关闭）。")
            closed_event = asyncio.Event()
            loop = asyncio.get_event_loop()
            try:
                context.on("close", lambda *_: loop.call_soon_threadsafe(closed_event.set))
            except Exception as e:
                log.warning(f"   注册关窗监听失败（将仅按超时退出）: {e}")
            try:
                await asyncio.wait_for(closed_event.wait(), timeout=3600)
                log.info("✅ 检测到浏览器已手动关闭，退出。")
            except asyncio.TimeoutError:
                log.warning("⏰ 已保持浏览器打开 1 小时，自动关闭退出。")
    finally:
        # driver 已崩溃时 browser.close/pw.stop 会再抛一次，吞掉避免 FATAL 退出
        try:
            await browser.close()
        except Exception as e:
            log.warning(f"finally browser.close 失败（可忽略）: {e}")
        try:
            await pw.stop()
        except Exception as e:
            log.warning(f"finally pw.stop 失败（可忽略）: {e}")


if __name__ == "__main__":
    asyncio.run(main())
