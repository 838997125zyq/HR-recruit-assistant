"""用正确的 div.el-tooltip.btn_item 选择器验证 Hi 按钮 + IM 侧栏"""
import asyncio
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from lib.login import new_logged_in_context
from lib.logger import setup_logger

log = setup_logger()


async def main():
    uid = sys.argv[1] if len(sys.argv) > 1 else "580181122"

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
                    if ((b.innerText||'').trim() === '搜索') { b.click(); return; }
                }
            }
        """)
        await asyncio.sleep(5)

        # enter detail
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
        if len(ctx2.pages) > before:
            dp = ctx2.pages[-1]
            await dp.bring_to_front()
            await asyncio.sleep(2)

        # test div.el-tooltip.btn_item selector
        result = await dp.evaluate("""
            () => {
                const items = Array.from(document.querySelectorAll('div.el-tooltip.btn_item'));
                const hi = items.filter(d => {
                    const t = (d.innerText || '').trim();
                    return t.includes('Hi聊') || t === '立即Hi聊';
                });
                return {
                    total_btn_items: items.length,
                    hi_matches: hi.map(d => ({
                        text: (d.innerText || '').trim(),
                        visible: d.offsetParent !== null,
                        rect: (() => { const r = d.getBoundingClientRect(); return {x:Math.round(r.x),y:Math.round(r.y),w:Math.round(r.width)}; })(),
                        cls: (typeof d.className === 'string') ? d.className : '',
                        outer: (d.outerHTML || '').slice(0, 300),
                    })),
                };
            }
        """)
        log.info(f"div.el-tooltip.btn_item test: {json.dumps(result, ensure_ascii=False)}")

        if not result.get("hi_matches"):
            log.error("Hi 按钮仍为零，停止")
            await asyncio.sleep(10)
            return

        # check already chatted
        already = await dp.evaluate("""
            () => {
                const el = document.querySelector('.resume_detail_header_status_interviews');
                return { exists: !!el, text: el ? (el.innerText||'').trim() : '' };
            }
        """)
        log.info(f"already chatted: {json.dumps(already, ensure_ascii=False)}")

        log.warning("5s 后真实点击 Hi 按钮...")
        await asyncio.sleep(5)

        # click RIGHTMOST Hi button (right sidebar)
        click_info = await dp.evaluate("""
            () => {
                const items = Array.from(document.querySelectorAll('div.el-tooltip.btn_item'));
                const hi = items.filter(d => {
                    const t = (d.innerText || '').trim();
                    return t.includes('Hi聊') || t === '立即Hi聊';
                });
                if (!hi.length) return { ok: false };
                // rightmost = sidebar
                hi.sort((a,b) => b.getBoundingClientRect().x - a.getBoundingClientRect().x);
                const target = hi[0];
                target.scrollIntoView({block:'center'});
                target.click();
                return { ok: true, text: (target.innerText||'').trim(), x: Math.round(target.getBoundingClientRect().x) };
            }
        """)
        log.info(f"Click: {json.dumps(click_info, ensure_ascii=False)}")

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
                    if (el.offsetParent===null) continue;
                    const t = (el.innerText||'').trim();
                    if (t.length===0||t.length>12) continue;
                    const rr = el.getBoundingClientRect();
                    if (rr.y>200||rr.width===0) continue;
                    out.header_texts.push({tag:el.tagName.toLowerCase(), text:t, y:Math.round(rr.y)});
                    if (out.header_texts.length>=20) break;
                }
                out.contenteditables = [];
                for (const e of app.querySelectorAll('[contenteditable="true"]')) {
                    if (e.offsetParent===null) continue;
                    const rr = e.getBoundingClientRect();
                    out.contenteditables.push({tag:e.tagName.toLowerCase(), placeholder:e.getAttribute('placeholder')||'', rect:{x:Math.round(rr.x),y:Math.round(rr.y),w:Math.round(rr.width),h:Math.round(rr.height)}, inner:(e.innerText||'').trim().slice(0,50)});
                }
                out.textareas = [];
                for (const t of app.querySelectorAll('textarea')) {
                    if (t.offsetParent===null) continue;
                    const rr = t.getBoundingClientRect();
                    out.textareas.push({placeholder:t.placeholder||'', rect:{x:Math.round(rr.x),y:Math.round(rr.y),w:Math.round(rr.width),h:Math.round(rr.height)}, value:(t.value||'').slice(0,50)});
                }
                out.buttons = [];
                for (const b of app.querySelectorAll('button')) {
                    if (b.offsetParent===null) continue;
                    const rr = b.getBoundingClientRect();
                    if (rr.width===0) continue;
                    out.buttons.push({text:(b.innerText||'').trim().slice(0,30), disabled:b.disabled, rect:{x:Math.round(rr.x),y:Math.round(rr.y),w:Math.round(rr.width)}, cls:(typeof b.className==='string')?b.className:''});
                }
                return out;
            }
        """)
        log.info(f"IM panel: found={dump.get('found')} rect={dump.get('rect')}")
        for h in dump.get("header_texts", [])[:10]:
            log.info(f"  header: {h['tag']} y={h['y']} '{h['text']}'")
        for c in dump.get("contenteditables", []):
            log.info(f"  contenteditable: {json.dumps(c, ensure_ascii=False)}")
        for ta in dump.get("textareas", []):
            log.info(f"  textarea: {json.dumps(ta, ensure_ascii=False)}")
        for b in dump.get("buttons", []):
            log.info(f"  button: text='{b['text']}' disabled={b['disabled']} cls={b['cls'][:60]}")

        with open(r"D:\简历信息\_probe_im_580181122.json", "w") as f:
            json.dump({"userid": uid, "url": dp.url, "hi_test": result, "click": click_info, "im_panel": dump}, f, ensure_ascii=False, indent=2)
        log.info("Dump saved")

        log.warning("浏览器保持 120s 供人工核对 IM 侧栏")
        await asyncio.sleep(120)
    finally:
        await browser.close()
        await pw.stop()


if __name__ == "__main__":
    asyncio.run(main())