"""探测 51job ehire 搜索结果列表页「立即Hi聊」按钮 + 点击后的弹框结构

策略（用户提示：可以在搜索框直接搜 userid 精准定位单个候选人）：
1. 复用登录态打开搜索页
2. 在主搜索框直接填 userid（如 578366384）
3. 等列表渲染（应该只有 1 张卡片）
4. JS 端找卡片上「立即Hi聊」按钮 selector
5. 点击 Hi聊 → 等 2.5s → dump 弹框结构（input/textarea/button）
6. 不点发送，保持 90s 让人工观察
7. 输出到 D:\\简历信息\\_probe_hi_modal.json
"""
import argparse
import asyncio
import json
import sys
from pathlib import Path

from lib.config_loader import load_config
from lib.login import new_logged_in_context
from lib.logger import setup_logger

log = setup_logger()

PROBE_OUT = Path(r"D:\简历信息\_probe_hi_modal.json")


def pick_unchatted_userid_from_step2() -> str:
    """从最近一次 step2_scored.json 取第一个 userid（probe_say_hi 已确认 578366384 未沟通）"""
    cfg = load_config()
    output_root = Path(cfg.get("pipeline", {}).get("output_root", r"D:\简历信息\pipeline"))
    candidates_dirs = sorted([d for d in output_root.iterdir() if d.is_dir()], reverse=True)
    for d in candidates_dirs:
        f = d / "step2_scored.json"
        if not f.exists():
            continue
        scored = json.loads(f.read_text(encoding="utf-8"))
        for pos, lst in scored.items():
            for c in lst:
                uid = str(c.get("userid") or "")
                if uid.isdigit():
                    return uid
    return "578366384"  # 兜底（牛女士，已确认未沟通）


async def probe(userid: str):
    browser, context, page, pw = await new_logged_in_context()
    try:
        # 1. 进搜索页
        await page.goto("https://ehire.51job.com/Revision/talent/search", wait_until="domcontentloaded", timeout=30000)
        await asyncio.sleep(3)
        if "/Revision/login" in page.url:
            log.error("❌ 登录态过期，请先 python lib/login.py")
            return

        # 2. 在主搜索框直接填 userid
        log.info(f"🔍 用 userid 直接搜索: {userid}")
        ok = await page.evaluate("""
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
                        return { ok: true, placeholder: ph };
                    }
                }
                return { ok: false };
            }
        """, userid)
        log.info(f"   填充结果: {ok}")
        if not ok.get("ok"):
            log.error("❌ 找不到主搜索框")
            return
        await asyncio.sleep(0.5)
        # 必须点搜索按钮才能触发搜索（回车不生效）
        clicked_search = await page.evaluate(r"""
            () => {
                // 尝试多种搜索按钮选择器
                const candidates = [
                    'button.search_btn',
                    'button.el-button.search_btn',
                    '.search_btn',
                    'button.el-button--primary',
                ];
                for (const s of candidates) {
                    const els = Array.from(document.querySelectorAll(s));
                    for (const el of els) {
                        const txt = (el.innerText || '').trim();
                        if (/搜索|搜 索|查找/.test(txt)) {
                            el.click();
                            return { ok: true, selector: s, text: txt };
                        }
                    }
                }
                // 兜底：找含「搜索」文字的 button
                const allBtns = Array.from(document.querySelectorAll('button, .el-button'));
                for (const b of allBtns) {
                    const t = (b.innerText || '').trim();
                    if (t === '搜索' || t === '搜 索') {
                        b.click();
                        return { ok: true, selector: 'fallback-text', text: t, cls: b.className };
                    }
                }
                return { ok: false };
            }
        """)
        log.info(f"   点击搜索按钮: {clicked_search}")
        if not clicked_search.get("ok"):
            log.error("❌ 找不到搜索按钮")
            await asyncio.sleep(60)
            return
        await asyncio.sleep(5)

        # 3. dump 列表卡片（应该只有 1 张）
        cards_info = await page.evaluate(r"""
            () => {
                const out = [];
                const selectors = ['.base_info', 'div.item.resume-card', '.resume-card'];
                let cards = [];
                let chosen = '';
                for (const s of selectors) {
                    const els = Array.from(document.querySelectorAll(s));
                    if (els.length > cards.length) { cards = els; chosen = s; }
                }
                for (let i = 0; i < Math.min(cards.length, 3); i++) {
                    const card = cards[i];
                    const allEls = Array.from(card.querySelectorAll('*'));
                    const hiEls = allEls.filter(el => {
                        const t = (el.innerText || '').replace(/\s+/g, ' ').trim();
                        return /立即Hi聊|Hi聊|打招呼/.test(t) && t.length < 30;
                    }).map(el => ({
                        tag: el.tagName.toLowerCase(),
                        cls: el.className && typeof el.className === 'string' ? el.className : '',
                        text: (el.innerText || '').trim(),
                        outerHTML: el.outerHTML ? el.outerHTML.slice(0, 400) : '',
                    }));
                    out.push({
                        card_idx: i,
                        card_class: card.className,
                        card_outer_head: card.outerHTML ? card.outerHTML.slice(0, 800) : '',
                        hi_buttons: hiEls,
                    });
                }
                return { selector_used: chosen, total_cards: cards.length, sample: out };
            }
        """)
        log.info(f"📊 selector={cards_info['selector_used']}  找到 {cards_info['total_cards']} 张卡片")
        for card in cards_info["sample"]:
            log.info(f"  [card {card['card_idx']}] hi_buttons={len(card['hi_buttons'])}")
            for hi in card["hi_buttons"]:
                log.info(f"     → {hi['tag']}.{hi['cls'][:60]} text='{hi['text']}'")

        if cards_info["total_cards"] == 0:
            log.error("❌ 列表为空，可能搜索框不接受纯数字 userid。请人工尝试在浏览器搜索框输入 userid 看是否能搜到")
            log.warning("浏览器保持 60 秒供人工尝试")
            await asyncio.sleep(60)
            return

        # 3.5 点击候选人姓名/卡片进入详情页（详情页通常新标签页打开）
        log.info("🔗 点击卡片中的候选人姓名进入详情页...")
        before_pages = len(context.pages)
        clicked_card = await page.evaluate(r"""
            () => {
                // 优先找姓名链接（候选人名字通常是 <a> 或 .name 容器）
                const card = document.querySelector('div.item.resume-card') || document.querySelector('.resume-card');
                if (!card) return { ok: false, reason: 'no_card' };
                // 尝试 .name / .firstline .name / a 标签
                const nameSelectors = ['.firstline .name a', '.firstline .name', '.name a', 'a.name', '.user .name', '.firstline a'];
                for (const sel of nameSelectors) {
                    const el = card.querySelector(sel);
                    if (el && el.offsetParent !== null) {
                        el.click();
                        return { ok: true, via: sel, tag: el.tagName, text: (el.innerText||'').trim().slice(0,40) };
                    }
                }
                // 兜底：卡片里第一个可见的 <a>
                const a = card.querySelector('a');
                if (a) { a.click(); return { ok: true, via: 'fallback-a', tag: 'A', text: (a.innerText||'').trim().slice(0,40) }; }
                return { ok: false, reason: 'no_name_link' };
            }
        """)
        log.info(f"   点击卡片结果: {clicked_card}")
        await asyncio.sleep(4)

        # 详情页可能在新标签页。切到最新页
        after_pages = context.pages
        if len(after_pages) > before_pages:
            log.info(f"   检测到新标签页（{before_pages}→{len(after_pages)}），切换到最新页")
            page = after_pages[-1]
            await page.bring_to_front()
            await asyncio.sleep(2)
        log.info(f"   当前页 URL: {page.url}")

        # 4. 在详情页找并点击 Hi聊 按钮
        log.warning("⚠️ 即将在详情页点击「立即Hi聊」按钮触发弹框（不会点发送）")
        # 先记录点击前 body 子节点数和高 z-index 元素
        before_state = await page.evaluate(r"""
            () => {
                const all = Array.from(document.body.querySelectorAll('*'));
                const high = all.filter(el => {
                    const z = parseInt(getComputedStyle(el).zIndex || '0', 10);
                    return z >= 1000;
                }).map(el => el.outerHTML ? el.outerHTML.slice(0, 80) : '').slice(0, 50);
                return { body_children: document.body.children.length, high_z_count: high.length, high_z_sample: high };
            }
        """)
        log.info(f"   点击前: body_children={before_state['body_children']}, high_z={before_state['high_z_count']}")

        clicked = await page.evaluate(r"""
            () => {
                // 先 dump 详情页所有含「立即Hi聊/Hi聊/打招呼」字样的可见元素，方便人工核对
                const all = Array.from(document.querySelectorAll('button, a, div, span, i'));
                const hiCandidates = [];
                for (const el of all) {
                    const t = (el.innerText || '').replace(/\s+/g, ' ').trim();
                    if (t.length === 0 || t.length > 30) continue;
                    if (!/立即Hi聊|Hi聊|打招呼/.test(t)) continue;
                    if (el.offsetParent === null) continue;
                    const rect = el.getBoundingClientRect();
                    if (rect.width === 0) continue;
                    hiCandidates.push({
                        tag: el.tagName,
                        cls: (el.className && typeof el.className === 'string') ? el.className : '',
                        text: t,
                        rect: { x: rect.x, y: rect.y, w: rect.width, h: rect.height },
                        outer: el.outerHTML ? el.outerHTML.slice(0, 200) : '',
                    });
                }
                // 尝试点击：优先 button.tm_button → button.el-button--primary → 最深的可见元素
                const candidates = [
                    'button.tm_button',
                    'button.el-button.tm_button',
                    'button.el-button--primary',
                ];
                for (const sel of candidates) {
                    const btns = Array.from(document.querySelectorAll(sel));
                    for (const btn of btns) {
                        const t = (btn.innerText || '').trim();
                        if (t === '立即Hi聊' && btn.offsetParent !== null) {
                            const rect = btn.getBoundingClientRect();
                            if (rect.width > 0) {
                                btn.click();
                                return {
                                    clicked: true, via: 'button',
                                    tag: btn.tagName, cls: btn.className,
                                    rect: { x: rect.x, y: rect.y, w: rect.width, h: rect.height },
                                    hi_candidates: hiCandidates,
                                };
                            }
                        }
                    }
                }
                // 兜底：任何含「立即Hi聊」文字且最深的可见元素
                let deepest = null;
                let deepestDepth = -1;
                for (const el of all) {
                    const t = (el.innerText || '').trim();
                    if (t === '立即Hi聊' && el.offsetParent !== null) {
                        const rect = el.getBoundingClientRect();
                        if (rect.width === 0) continue;
                        let d = 0; let p = el;
                        while (p) { d++; p = p.parentElement; }
                        if (d > deepestDepth) { deepest = el; deepestDepth = d; }
                    }
                }
                if (deepest) {
                    deepest.click();
                    return { clicked: true, via: 'deepest', tag: deepest.tagName, cls: deepest.className, hi_candidates: hiCandidates };
                }
                return { clicked: false, hi_candidates: hiCandidates };
            }
        """)
        log.info(f"🖱️ 点击结果: clicked={clicked.get('clicked')} via={clicked.get('via')}")
        log.info(f"   详情页找到 {len(clicked.get('hi_candidates', []))} 个含 Hi/打招呼 文字的可见元素：")
        for hc in clicked.get("hi_candidates", [])[:15]:
            log.info(f"     · {hc['tag']}.{hc['cls'][:60]} text='{hc['text']}' rect={hc['rect']}")
        if not clicked.get("clicked"):
            log.error("❌ 未找到可点击的「立即Hi聊」按钮")
            log.warning("浏览器保持 90 秒供人工查看 DevTools")
            await asyncio.sleep(90)
            return

        # 等 modal 弹出（拉长到 5s，弹框可能有动画）
        await asyncio.sleep(5)

        # 5. dump 弹框（精准策略：通过「发送」按钮反向追踪弹框容器）
        modal_dump = await page.evaluate(r"""
            () => {
                // 策略：找含「发送」文字的可见 button → 沿父链找 fixed/absolute 容器 = 弹框根
                const allBtns = Array.from(document.querySelectorAll('button, .el-button, [class*="btn"]'));
                const sendBtns = allBtns.filter(b => {
                    const t = (b.innerText || '').trim();
                    return /^发\s*送$|^发送$/.test(t) && b.offsetParent !== null;
                });

                const dialogs = [];
                const seenRoots = new Set();

                for (const btn of sendBtns) {
                    // 沿父链找最近的 position:fixed 或 absolute 且 z-index 较高的容器
                    let p = btn;
                    let root = null;
                    while (p && p !== document.body) {
                        const st = getComputedStyle(p);
                        if ((st.position === 'fixed' || st.position === 'absolute') &&
                            parseInt(st.zIndex || '0', 10) >= 100) {
                            root = p;
                            break;
                        }
                        p = p.parentElement;
                    }
                    // 如果父链没找到 fixed/absolute，向上找含 dialog/modal/popup/chat/im 的 ancestor
                    if (!root) {
                        let q = btn;
                        while (q && q !== document.body) {
                            const cls = (q.className && typeof q.className === 'string') ? q.className : '';
                            if (/(dialog|modal|popup|chat|im[_-]?box|hi[_-]?chat)/i.test(cls)) {
                                root = q;
                                break;
                            }
                            q = q.parentElement;
                        }
                    }
                    if (!root || seenRoots.has(root)) continue;
                    seenRoots.add(root);

                    const inputs = Array.from(root.querySelectorAll('input, textarea')).map(i => ({
                        tag: i.tagName.toLowerCase(),
                        cls: (i.className && typeof i.className === 'string') ? i.className : '',
                        placeholder: i.getAttribute('placeholder') || '',
                        value: i.value || '',
                        name: i.getAttribute('name') || '',
                        id: i.id || '',
                        outerHTML: i.outerHTML ? i.outerHTML.slice(0, 300) : '',
                    }));
                    const buttons = Array.from(root.querySelectorAll('button, .el-button, [class*="btn"]')).map(b => ({
                        tag: b.tagName.toLowerCase(),
                        cls: (b.className && typeof b.className === 'string') ? b.className : '',
                        text: (b.innerText || '').trim(),
                        outerHTML: b.outerHTML ? b.outerHTML.slice(0, 250) : '',
                    }));
                    // 弹框头部 / 标题
                    const titleEl = root.querySelector('[class*="title"], [class*="header"], .el-dialog__title');
                    const rect = root.getBoundingClientRect();
                    const st = getComputedStyle(root);
                    dialogs.push({
                        container_tag: root.tagName.toLowerCase(),
                        container_class: (root.className && typeof root.className === 'string') ? root.className : '',
                        container_id: root.id,
                        position: st.position,
                        z_index: st.zIndex,
                        rect: { x: rect.x, y: rect.y, w: rect.width, h: rect.height },
                        title: titleEl ? (titleEl.innerText || '').trim().slice(0, 100) : '',
                        inputs,
                        buttons,
                        outerHTML_head: root.outerHTML ? root.outerHTML.slice(0, 2000) : '',
                    });
                }
                return {
                    url: location.href,
                    send_buttons_visible: sendBtns.length,
                    dialogs_found: dialogs.length,
                    dialogs,
                };
            }
        """)
        PROBE_OUT.parent.mkdir(parents=True, exist_ok=True)
        with open(PROBE_OUT, "w", encoding="utf-8") as f:
            json.dump({"userid": userid, "cards_info": cards_info, "click_result": clicked, "modal": modal_dump}, f, ensure_ascii=False, indent=2)
        log.info(f"✅ dump 到 {PROBE_OUT}")
        log.info(f"   找到 {modal_dump['dialogs_found']} 个 dialog")
        for i, d in enumerate(modal_dump["dialogs"]):
            log.info(f"   [dialog {i}] {d['container_tag']}.{(d['container_class'] or '')[:80]}")
            log.info(f"      inputs={len(d['inputs'])}, buttons={len(d['buttons'])}")
            for inp in d["inputs"][:3]:
                log.info(f"        input: {inp['tag']} placeholder='{inp['placeholder']}' value='{(inp['value'] or '')[:40]}'")
            for btn in d["buttons"][:8]:
                log.info(f"        button: text='{btn['text']}'")

        log.warning("⚠️ 浏览器保持打开 90 秒，请手动观察弹框 + DevTools 看结构（不要点发送）")
        await asyncio.sleep(90)
    finally:
        await browser.close()
        await pw.stop()


def main():
    parser = argparse.ArgumentParser(description="探测 51job 搜索页 Hi聊弹框（按 userid 精准搜索）")
    parser.add_argument("userid", nargs="?", help="候选人 userid（不传则从 step2_scored 取第一个）")
    args = parser.parse_args()
    uid = args.userid or pick_unchatted_userid_from_step2()
    log.info(f"使用 userid={uid} 进行探测")
    asyncio.run(probe(uid))


if __name__ == "__main__":
    main()
