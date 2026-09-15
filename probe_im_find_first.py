"""遍历候选人的详情页，直到找到有真实 Hi 按钮的，再 dump IM 侧栏

1. 从 MySQL 取 say_hi_status=0 的候选人（按岗位 + 评分排序）
2. 对每个候选人搜 userid → 进详情页
3. 检查 .resume_detail_header_status_interviews：有 → 写库 skip + 继续下一个
4. 检查 button.store_resume_button：无 → 写库 failed + 继续下一个
5. 找到 → dump DOM → 点 Hi → dump IM 侧栏 → 浏览器停 180s 验证
"""
import asyncio
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from lib.config_loader import load_config
from lib.db import fetch_pushed_to_dingtalk, update_say_hi_status
from lib.logger import setup_logger
from lib.login import new_logged_in_context
from datetime import datetime

log = setup_logger()
PROBE_OUT = Path(r"D:\简历信息\_probe_im_verified.json")


async def check_detail(detail_page):
    return await detail_page.evaluate("""
        () => {
            const out = {};
            // already chatted / contacted
            const el = document.querySelector('.resume_detail_header_status_interviews');
            out.already = el ? (el.innerText || '').trim() : '';
            out.has_stamp = !!el;

            // store_resume_button
            const btns = Array.from(document.querySelectorAll('button.store_resume_button'));
            out.store_resume = btns.map(b => ({
                text: (b.innerText || '').trim(),
                visible: b.offsetParent !== null,
                disabled: b.disabled,
                y: Math.round(b.getBoundingClientRect().y),
            }));
            out.hi_visible = btns.filter(b => b.offsetParent !== null && b.getBoundingClientRect().width > 0 && (b.innerText||'').trim().includes('Hi聊')).length;

            // all visible buttons
            out.all_buttons = Array.from(document.querySelectorAll('button')).filter(b => b.offsetParent !== null).map(b => ({
                text: (b.innerText||'').trim().slice(0, 30),
                cls: (typeof b.className === 'string') ? b.className : '',
            }));
            return out;
        }
    """)


async def goto_and_check(page, uid):
    await page.goto("https://ehire.51job.com/Revision/talent/search", wait_until="domcontentloaded", timeout=30000)
    await asyncio.sleep(3)
    if "/Revision/login" in page.url:
        raise RuntimeError("login expired")

    # search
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
    """, uid)
    await asyncio.sleep(0.5)
    await page.evaluate("""
        () => {
            const btns = Array.from(document.querySelectorAll('button.el-button--primary'));
            for (const b of btns) {
                if ((b.innerText||'').trim() === '搜索') { b.click(); return; }
            }
        }
    """)
    await asyncio.sleep(5)

    # click name
    ctx = page.context
    before = len(ctx.pages)
    await page.evaluate("""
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
    await asyncio.sleep(4)
    dp = page
    opened = False
    if len(ctx.pages) > before:
        dp = ctx.pages[-1]
        await dp.bring_to_front()
        await asyncio.sleep(2)
        opened = True
    return dp, opened


async def main():
    cfg = load_config()

    rows = fetch_pushed_to_dingtalk()
    pending = [r for r in rows if (r.get("say_hi_status") or 0) == 0]
    log.info(f"待打候选 {len(pending)} 个，遍历直到找到有 Hi 按钮的")

    browser, ctx, page, pw = await new_logged_in_context()
    try:
        target = None
        dp = None
        opened = False

        for cand in pending:
            uid = str(cand["userid"])
            name = (cand.get("name") or "").strip()
            log.info(f"→ {uid} {name} ({cand['job_position']})")

            try:
                dp, opened = await goto_and_check(page, uid)
            except Exception as e:
                log.warning(f"  goto 异常: {e}")
                if "/Revision/login" in page.url:
                    log.error("登录态过期，需重新登录"); return
                continue

            info = await check_detail(dp)
            log.info(f"  stamp='{info['already'][:40]}' hi_visible={info['hi_visible']} buttons={[b['text'] for b in info['all_buttons']]}")

            if info["has_stamp"]:
                log.info(f"  ⏭️ 已沟通/已联系 → skip")
                update_say_hi_status(uid, 2)
                if opened and dp is not page:
                    await dp.close(); await asyncio.sleep(1)
                continue

            if info["hi_visible"] > 0:
                target = cand
                log.info(f"  ✅ 找到有 Hi 按钮的候选人！")
                break
            else:
                log.info(f"  ⏭️ 无 Hi 按钮 → skip")
                update_say_hi_status(uid, 3)
                if opened and dp is not page:
                    await dp.close(); await asyncio.sleep(1)

        if target is None or dp is None:
            log.error("❌ 遍历完都没找到 Hi 按钮"); return

        uid = str(target["userid"])
        name = (target.get("name") or "").strip()

        # click Hi
        log.warning(f"⚠️ 即将点 Hi: {uid} {name}，5s 后执行")
        await asyncio.sleep(5)

        click_ok = await dp.evaluate("""
            () => {
                const btns = Array.from(document.querySelectorAll('button.store_resume_button'))
                    .filter(b => b.offsetParent !== null && (b.innerText||'').trim().includes('Hi聊'));
                if (!btns.length) return false;
                btns.sort((a,b) => a.getBoundingClientRect().y - b.getBoundingClientRect().y);
                btns[0].scrollIntoView({block:'center'});
                btns[0].click();
                return true;
            }
        """)
        log.info(f"Hi click: {'ok' if click_ok else 'FAILED'}")
        if not click_ok:
            return

        update_say_hi_status(uid, 1, datetime.now())

        await asyncio.sleep(6)

        # dump IM panel
        dump = await dp.evaluate("""
            () => {
                const out = {};
                const app = document.getElementById('imComponentApp');
                if (!app) { out.found = false; return out; }
                out.found = true;
                const r = app.getBoundingClientRect();
                out.rect = {x:Math.round(r.x),y:Math.round(r.y),w:Math.round(r.width),h:Math.round(r.height)};

                out.header_texts = [];
                const all = app.querySelectorAll('span,h1,h2,h3,h4,div');
                for (const el of all) {
                    if (el.offsetParent === null) continue;
                    const t = (el.innerText || '').trim();
                    if (t.length === 0 || t.length > 12) continue;
                    const rr = el.getBoundingClientRect();
                    if (rr.y > 200 || rr.width === 0) continue;
                    out.header_texts.push({tag:el.tagName.toLowerCase(), text:t, y:Math.round(rr.y)});
                    if (out.header_texts.length >= 20) break;
                }

                out.contenteditables = [];
                for (const e of app.querySelectorAll('[contenteditable="true"]')) {
                    if (e.offsetParent === null) continue;
                    const rr = e.getBoundingClientRect();
                    out.contenteditables.push({tag:e.tagName.toLowerCase(), placeholder:e.getAttribute('placeholder')||'', rect:{x:Math.round(rr.x),y:Math.round(rr.y),w:Math.round(rr.width),h:Math.round(rr.height)}, inner:(e.innerText||'').trim().slice(0,50), outer:(e.outerHTML||'').slice(0,300)});
                }

                out.textareas = [];
                for (const t of app.querySelectorAll('textarea')) {
                    if (t.offsetParent === null) continue;
                    const rr = t.getBoundingClientRect();
                    out.textareas.push({placeholder:t.placeholder||'', rect:{x:Math.round(rr.x),y:Math.round(rr.y),w:Math.round(rr.width),h:Math.round(rr.height)}, value:(t.value||'').slice(0,50), outer:(t.outerHTML||'').slice(0,300)});
                }

                out.buttons = [];
                for (const b of app.querySelectorAll('button')) {
                    if (b.offsetParent === null) continue;
                    const rr = b.getBoundingClientRect();
                    if (rr.width === 0) continue;
                    out.buttons.push({text:(b.innerText||'').trim().slice(0,30), disabled:b.disabled, rect:{x:Math.round(rr.x),y:Math.round(rr.y),w:Math.round(rr.width)}, cls:(typeof b.className==='string')?b.className:'', id:b.id, outer:(b.outerHTML||'').slice(0,250)});
                }
                return out;
            }
        """)

        log.info(f"IM panel (found={dump.get('found')} rect={dump.get('rect')})")
        log.info("Headers:")
        for h in dump.get("header_texts", [])[:10]:
            log.info(f"  {h['tag']} y={h['y']} '{h['text']}'")
        log.info("Contenteditables:")
        for c in dump.get("contenteditables", []):
            log.info(f"  {json.dumps(c, ensure_ascii=False)}")
        log.info("Textareas:")
        for t in dump.get("textareas", []):
            log.info(f"  {json.dumps(t, ensure_ascii=False)}")
        log.info("Buttons:")
        for b in dump.get("buttons", []):
            log.info(f"  text='{b['text']}' disabled={b['disabled']} rect={b['rect']} cls={b['cls'][:60]}")

        PROBE_OUT.parent.mkdir(parents=True, exist_ok=True)
        with open(PROBE_OUT, "w", encoding="utf-8") as f:
            json.dump({
                "userid": uid,
                "name": name,
                "job_position": target["job_position"],
                "url": dp.url,
                "im_panel": dump,
            }, f, ensure_ascii=False, indent=2)
        log.info(f"Dump saved to {PROBE_OUT}")

        log.warning("浏览器保持 180s 供人工核对：")
        log.warning(f"  1. IM 侧栏标题里有没有 '{name}'？")
        log.warning("  2. 输入框是哪个？看 contenteditable / textarea")
        log.warning("  3. 发送按钮是哪个？")
        log.warning("  4. 51job 默认招呼语长什么样？记下关键词")
        log.warning("  5. 核对完直接关浏览器窗口即可")
        await asyncio.sleep(180)
    finally:
        try:
            await browser.close()
        except Exception:
            pass
        await pw.stop()


if __name__ == "__main__":
    asyncio.run(main())