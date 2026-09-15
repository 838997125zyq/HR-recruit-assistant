"""探测：已沟通候选人详情页上「立即Hi聊」按钮的状态变化（绝不点击）

目的：找出区分「已沟通 / 未沟通」的 DOM 信号，让 step6 能在点 Hi聊 之前就跳过。

策略：
1. 拿 2 个已沟通的 userid（578366384 牛女士刚发过 / 618673778 之前已沟通）
2. 进详情页 → 只 dump 不点击：
   - `.resume_detail_header_status_interviews` 是否存在 + 内容
   - 所有 `button.tm_button` 的 text/cls/disabled
   - 详情页所有含「立即Hi聊 / 再次沟通 / 已沟通 / 已发送 / 已打招呼」的按钮
3. 输出到 D:\简历信息\_probe_chatted_button.json
"""
import argparse
import asyncio
import json
from pathlib import Path

from lib.login import new_logged_in_context
from lib.logger import setup_logger

log = setup_logger()

PROBE_OUT = Path(r"D:\简历信息\_probe_chatted_button.json")

# 已沟通候选人样本：578366384 牛女士（刚被误发）+ 618673778（之前 probe_say_hi 确认已沟通）
CHATTED_USERIDS = ["578366384", "618673778"]


async def probe_one(page, userid: str):
    """搜索 userid → 进详情页 → dump 按钮状态（绝不点击）"""
    log.info(f"========== userid={userid} ==========")
    await page.goto("https://ehire.51job.com/Revision/talent/search", wait_until="domcontentloaded", timeout=30000)
    await asyncio.sleep(3)
    if "/Revision/login" in page.url:
        raise RuntimeError("登录态过期")

    # 填 userid + 点搜索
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
    await page.evaluate(r"""
        () => {
            const btns = Array.from(document.querySelectorAll('button.el-button--primary'));
            for (const b of btns) {
                if ((b.innerText||'').trim() === '搜索') { b.click(); return; }
            }
        }
    """)
    await asyncio.sleep(5)

    # 进详情页（注意新标签页）
    context = page.context
    before_pages = len(context.pages)
    await page.evaluate(r"""
        () => {
            const card = document.querySelector('div.item.resume-card');
            const sel = ['.firstline .name a', '.firstline .name', 'a.name', '.user .name'];
            for (const s of sel) {
                const el = card && card.querySelector(s);
                if (el && el.offsetParent !== null) { el.click(); return; }
            }
        }
    """)
    await asyncio.sleep(4)
    detail_page = page
    if len(context.pages) > before_pages:
        detail_page = context.pages[-1]
        await detail_page.bring_to_front()
        await asyncio.sleep(2)
    log.info(f"   详情页 URL: {detail_page.url}")

    dump = await detail_page.evaluate(r"""
        () => {
            const out = {};
            // (1) 已沟通日期标记
            const stamp = document.querySelector('.resume_detail_header_status_interviews');
            out.has_interviews_stamp = !!stamp;
            out.interviews_stamp_text = stamp ? (stamp.innerText || '').trim() : '';

            // (2) 所有 button.tm_button 状态
            const tmBtns = Array.from(document.querySelectorAll('button.tm_button'));
            out.tm_buttons = tmBtns.map(b => ({
                text: (b.innerText || '').trim(),
                cls: b.className,
                disabled: b.disabled,
                aria_disabled: b.getAttribute('aria-disabled'),
                visible: b.offsetParent !== null,
                rect_w: Math.round(b.getBoundingClientRect().width),
                outer: (b.outerHTML || '').slice(0, 400),
            }));

            // (3) 含关键词的所有可见按钮
            const KW = /立即Hi聊|Hi聊|再次沟通|已沟通|已发送|已打招呼|已聊|继续聊天|查看聊天/;
            const all = Array.from(document.querySelectorAll('button, a, div, span'));
            const matches = [];
            for (const el of all) {
                const t = (el.innerText || '').replace(/\s+/g, ' ').trim();
                if (t.length === 0 || t.length > 30) continue;
                if (!KW.test(t)) continue;
                if (el.offsetParent === null) continue;
                const rect = el.getBoundingClientRect();
                if (rect.width === 0) continue;
                matches.push({
                    tag: el.tagName.toLowerCase(),
                    cls: (typeof el.className === 'string') ? el.className : '',
                    text: t,
                    disabled: el.disabled || el.getAttribute('aria-disabled') === 'true',
                    rect: { x: Math.round(rect.x), y: Math.round(rect.y), w: Math.round(rect.width) },
                });
            }
            // 去重（同 text+rect）
            const seen = new Set();
            out.kw_buttons = [];
            for (const m of matches) {
                const k = `${m.text}|${m.rect.x}|${m.rect.y}`;
                if (seen.has(k)) continue;
                seen.add(k);
                out.kw_buttons.push(m);
            }

            // (4) 顶部头部状态条（resume_detail_header_status_*）
            const headerStatus = Array.from(document.querySelectorAll('[class*="resume_detail_header_status"]'));
            out.header_status = headerStatus.map(el => ({
                cls: el.className,
                text: (el.innerText || '').trim().slice(0, 100),
            }));

            return out;
        }
    """)

    log.info(f"   📌 已沟通日期标记: has={dump['has_interviews_stamp']} text='{dump['interviews_stamp_text']}'")
    log.info(f"   📌 button.tm_button 数量: {len(dump['tm_buttons'])}")
    for b in dump["tm_buttons"][:5]:
        log.info(f"      · text='{b['text']}' disabled={b['disabled']} cls={b['cls'][:80]}")
    log.info(f"   📌 关键词按钮数量: {len(dump['kw_buttons'])}")
    for b in dump["kw_buttons"][:8]:
        log.info(f"      · {b['tag']}.{b['cls'][:50]} text='{b['text']}' disabled={b['disabled']}")
    log.info(f"   📌 header_status 数量: {len(dump['header_status'])}")
    for s in dump["header_status"][:3]:
        log.info(f"      · {s['cls'][:60]} text='{s['text']}'")

    # 关闭详情页（如果是新标签页）
    if detail_page is not page:
        await detail_page.close()
        await asyncio.sleep(1)
    return dump


async def main():
    browser, context, page, pw = await new_logged_in_context()
    try:
        results = {}
        for uid in CHATTED_USERIDS:
            try:
                results[uid] = await probe_one(page, uid)
            except Exception as e:
                log.error(f"❌ {uid} 出错: {e}")
                results[uid] = {"error": str(e)}

        PROBE_OUT.parent.mkdir(parents=True, exist_ok=True)
        with open(PROBE_OUT, "w", encoding="utf-8") as f:
            json.dump(results, f, ensure_ascii=False, indent=2)
        log.info(f"✅ dump 到 {PROBE_OUT}")
        log.warning("⚠️ 浏览器保持 60s 供人工核对")
        await asyncio.sleep(60)
    finally:
        await browser.close()
        await pw.stop()


if __name__ == "__main__":
    asyncio.run(main())
