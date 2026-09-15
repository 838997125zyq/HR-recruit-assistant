"""dump 580181122 详情页所有按钮的 raw HTML，找出真正的 Hi 聊按钮 class"""
import asyncio
import json, sys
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

        # DUMP ALL visible buttons with their outerHTML
        dump = await dp.evaluate("""
            () => {
                const out = {};
                out.url = location.href;
                out.all_buttons = [];
                const btns = document.querySelectorAll('button');
                for (const b of btns) {
                    const r = b.getBoundingClientRect();
                    const visible = b.offsetParent !== null && r.width > 0;
                    if (!visible) continue;
                    out.all_buttons.push({
                        text: (b.innerText||'').trim().slice(0, 40),
                        cls: (typeof b.className === 'string') ? b.className : '',
                        html: (b.outerHTML || '').slice(0, 500),
                    });
                }
                // also dump entire section that might contain the Hi button
                // look for any element containing 'Hi聊' or '立即'
                out.hi_elements = [];
                const all = document.querySelectorAll('*');
                for (const el of all) {
                    const t = (el.innerText||'').trim();
                    if (t.includes('Hi聊') || t === '立即Hi聊') {
                        const r2 = el.getBoundingClientRect();
                        out.hi_elements.push({
                            tag: el.tagName.toLowerCase(),
                            cls: (typeof el.className === 'string') ? el.className : '',
                            text: t.slice(0, 30),
                            rect: {x: Math.round(r2.x), y: Math.round(r2.y)},
                            visible: el.offsetParent !== null,
                            html: (el.outerHTML||'').slice(0, 400),
                        });
                    }
                }
                return out;
            }
        """)
        log.info(f"URL: {dump['url']}")
        log.info(f"total visible buttons: {len(dump['all_buttons'])}")
        for b in dump['all_buttons']:
            log.info(f"  {b['text']:>20} | cls={b['cls'][:80]}")
        log.info(f"Hi聊 elements: {len(dump.get('hi_elements',[]))}")
        for h in dump.get('hi_elements', []):
            log.info(f"  {h['tag']}.{h['cls'][:60]} text='{h['text']}' visible={h['visible']} rect={h['rect']}")
            log.info(f"    html={h['html']}")

        with open(r"D:\简历信息\_probe_detail_580181122.json", "w") as f:
            json.dump(dump, f, ensure_ascii=False, indent=2)

        log.warning("浏览器保持 60s")
        await asyncio.sleep(60)
    finally:
        await browser.close()
        await pw.stop()

asyncio.run(main())