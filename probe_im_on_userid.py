"""针对特定 userid 探测：详情页 Hi 按钮 + IM 侧栏 DOM

用法：python probe_im_on_userid.py <userid>
Userid 不传则默认 543718482（席彪，34岁，非已沟通）
"""
import asyncio
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from lib.login import new_logged_in_context
from lib.logger import setup_logger

log = setup_logger()
PROBE_OUT = Path(r"D:\简历信息\_probe_im_on_userid.json")


async def main():
    uid = sys.argv[1] if len(sys.argv) > 1 else "543718482"

    browser, ctx, page, pw = await new_logged_in_context()
    try:
        await page.goto("https://ehire.51job.com/Revision/talent/search", wait_until="domcontentloaded", timeout=30000)
        await asyncio.sleep(3)
        if "/Revision/login" in page.url:
            log.error("login expired")
            return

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
                    if ((b.innerText || '').trim() === '搜索') { b.click(); return; }
                }
            }
        """)
        await asyncio.sleep(5)

        # enter detail page
        ctx2 = page.context
        before = len(ctx2.pages)
        await page.evaluate("""
            () => {
                const card = document.querySelector('div.item.resume-card');
                if (!card) return;
                const sel = ['.firstline .name a', '.firstline .name', 'a.name', '.user .name'];
                for (const s of sel) {
                    const el = card.querySelector(s);
                    if (el && el.offsetParent !== null) { el.click(); return; }
                }
            }
        """)
        await asyncio.sleep(4)
        dp = page
        opened_new = False
        if len(ctx2.pages) > before:
            dp = ctx2.pages[-1]
            await dp.bring_to_front()
            await asyncio.sleep(2)
            opened_new = True

        # check Hi button
        hi = await dp.evaluate("""
            () => {
                const btns = Array.from(document.querySelectorAll('button.store_resume_button'));
                const visible = btns.filter(b => b.offsetParent !== null && (b.innerText || '').trim().includes('Hi聊'));
                return {
                    count: btns.length,
                    visible_count: visible.count,
                    buttons: btns.map(b => ({
                        text: (b.innerText || '').trim(),
                        visible: b.offsetParent !== null,
                        disabled: b.disabled,
                        y: Math.round(b.getBoundingClientRect().y),
                        cls: (typeof b.className === 'string') ? b.className : '',
                    })),
                };
            }
        """)
        log.info(f"Hi button: {json.dumps(hi, ensure_ascii=False)}")

        # all visible buttons
        allb = await dp.evaluate("""
            () => Array.from(document.querySelectorAll('button')).filter(b=>b.offsetParent!==null).map(b=>({
                text: (b.innerText||'').trim().slice(0,30),
                cls: (typeof b.className==='string')?b.className:'',
                disabled: b.disabled,
                y: Math.round(b.getBoundingClientRect().y),
            }))
        """)
        log.info(f"All visible buttons: {json.dumps(allb, ensure_ascii=False)}")

        # check already chatted
        already = await dp.evaluate("""
            () => {
                const el = document.querySelector('.resume_detail_header_status_interviews');
                return { exists: !!el, text: el ? (el.innerText||'').trim() : '' };
            }
        """)
        log.info(f"Already chatted: {json.dumps(already, ensure_ascii=False)}")

        if hi.get("visible_count", 0) == 0 and hi.get("count", 0) == 0:
            log.warning("No Hi button at all, done")
            await asyncio.sleep(30)
            return

        log.warning("Hi button exists, 5s to click")
        await asyncio.sleep(5)

        # click top Hi
        click_result = await dp.evaluate("""
            () => {
                const btns = Array.from(document.querySelectorAll('button.store_resume_button'))
                    .filter(b => b.offsetParent !== null && (b.innerText||'').trim().includes('Hi聊'));
                if (!btns.length) return { ok: false };
                btns.sort((a,b) => a.getBoundingClientRect().y - b.getBoundingClientRect().y);
                btns[0].scrollIntoView({block:'center'});
                btns[0].click();
                return { ok: true, text: (btns[0].innerText||'').trim(), y: Math.round(btns[0].getBoundingClientRect().y) };
            }
        """)
        log.info(f"Click result: {json.dumps(click_result, ensure_ascii=False)}")

        await asyncio.sleep(5)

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
                    out.contenteditables.push({tag:e.tagName.toLowerCase(), placeholder:e.getAttribute('placeholder')||'', rect:{x:Math.round(rr.x),y:Math.round(rr.y),w:Math.round(rr.width),h:Math.round(rr.height)}, inner:(e.innerText||'').trim().slice(0,50)});
                }
                out.textareas = [];
                for (const t of app.querySelectorAll('textarea')) {
                    if (t.offsetParent === null) continue;
                    const rr = t.getBoundingClientRect();
                    out.textareas.push({placeholder:t.placeholder||'', rect:{x:Math.round(rr.x),y:Math.round(rr.y),w:Math.round(rr.width),h:Math.round(rr.height)}, value:(t.value||'').slice(0,50)});
                }
                out.buttons = [];
                for (const b of app.querySelectorAll('button')) {
                    if (b.offsetParent === null) continue;
                    const rr = b.getBoundingClientRect();
                    if (rr.width === 0) continue;
                    out.buttons.push({text:(b.innerText||'').trim().slice(0,30), disabled:b.disabled, rect:{x:Math.round(rr.x),y:Math.round(rr.y),w:Math.round(rr.width)}, cls:(typeof b.className==='string')?b.className:''});
                }
                return out;
            }
        """)
        log.info(f"IM panel ({uid}):")
        log.info(f"  found={dump.get('found')} rect={dump.get('rect')}")
        for h in dump.get("header_texts", [])[:10]:
            log.info(f"  header: {h['tag']} y={h['y']} text='{h['text']}'")
        for c in dump.get("contenteditables", []):
            log.info(f"  contenteditable: {c}")
        for t in dump.get("textareas", []):
            log.info(f"  textarea: {t}")
        for b in dump.get("buttons", []):
            log.info(f"  button: {b}")

        PROBE_OUT.parent.mkdir(parents=True, exist_ok=True)
        with open(PROBE_OUT, "w", encoding="utf-8") as f:
            json.dump({
                "userid": uid,
                "url": dp.url,
                "already_chatted": already,
                "hi_button_info": hi,
                "all_buttons": allb,
                "click_result": click_result,
                "im_panel": dump,
            }, f, ensure_ascii=False, indent=2)
        log.info(f"Dump saved to {PROBE_OUT}")

        log.warning("浏览器保持 120s 供人工核对，注意看 IM 侧栏标题是谁")
        await asyncio.sleep(120)
    finally:
        await browser.close()
        await pw.stop()


if __name__ == "__main__":
    asyncio.run(main())