"""probe IM 侧栏 — 点 Hi 后 dump 侧栏 DOM，验证输入框/发送按钮选择器

⚠️ 这个 probe 会真实点击「立即Hi聊」（消耗 1 个 Hi 点数 + 发出 51job 默认招呼语）！
   只在「下一个本来就要打招呼的候选人」上跑，不浪费点数。

流程：
1. 从 dingtalk_status=1 + say_hi_status=0 队列里拿第 1 个
2. 搜索 → 详情页 → 检查已沟通（已沟通则跳过、换下一个）
3. 点 button.store_resume_button（最小 rect.y）
4. 等 IM 侧栏 5s
5. dump 侧栏 DOM：
   - 标题区文本（验证切到的候选人是谁）
   - 所有 contenteditable=true 的元素（输入框候选）
   - 所有 textarea
   - 所有 visible button + text
6. 落到 D:\简历信息\_probe_im_panel.json
7. 浏览器停 120s 给人工核对

⚠️ 绝不调 send_followup_message，绝不点发送
"""
import asyncio
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from lib.config_loader import load_config
from lib.db import fetch_pushed_to_dingtalk, update_say_hi_status
from datetime import datetime
from lib.logger import setup_logger
from lib.login import new_logged_in_context
from step6_say_hi import goto_detail, is_already_chatted, click_hi_button, IM_APP_ID

log = setup_logger()

PROBE_OUT = Path(r"D:\简历信息\_probe_im_panel.json")


async def dump_im_panel(detail_page) -> dict:
    return await detail_page.evaluate(rf"""
        () => {{
            const out = {{}};
            const app = document.getElementById('{IM_APP_ID}');
            out.app_exists = !!app;
            if (!app) return out;

            const rect = app.getBoundingClientRect();
            out.app_rect = {{ x: Math.round(rect.x), y: Math.round(rect.y), w: Math.round(rect.width), h: Math.round(rect.height) }};

            // (1) 头部姓名（顶部 200px 内的短文本）
            out.header_texts = [];
            const all = app.querySelectorAll('span, h1, h2, h3, h4, div');
            for (const el of all) {{
                if (el.offsetParent === null) continue;
                const t = (el.innerText || '').trim();
                if (t.length === 0 || t.length > 12) continue;
                const r = el.getBoundingClientRect();
                if (r.y > 200 || r.width === 0) continue;
                const cls = (typeof el.className === 'string') ? el.className : '';
                out.header_texts.push({{
                    tag: el.tagName.toLowerCase(),
                    cls: cls.slice(0, 80),
                    text: t,
                    y: Math.round(r.y),
                }});
                if (out.header_texts.length >= 30) break;
            }}

            // (2) contenteditable 输入框候选
            out.contenteditables = [];
            const eds = app.querySelectorAll('[contenteditable="true"]');
            for (const e of eds) {{
                if (e.offsetParent === null) continue;
                const r = e.getBoundingClientRect();
                const cls = (typeof e.className === 'string') ? e.className : '';
                out.contenteditables.push({{
                    tag: e.tagName.toLowerCase(),
                    cls: cls.slice(0, 100),
                    placeholder: e.getAttribute('placeholder') || e.getAttribute('data-placeholder') || '',
                    rect: {{ x: Math.round(r.x), y: Math.round(r.y), w: Math.round(r.width), h: Math.round(r.height) }},
                    inner: (e.innerText || '').trim().slice(0, 50),
                    outer: (e.outerHTML || '').slice(0, 300),
                }});
            }}

            // (3) textarea
            out.textareas = [];
            const tas = app.querySelectorAll('textarea');
            for (const t of tas) {{
                if (t.offsetParent === null) continue;
                const r = t.getBoundingClientRect();
                const cls = (typeof t.className === 'string') ? t.className : '';
                out.textareas.push({{
                    cls: cls.slice(0, 100),
                    placeholder: t.placeholder || '',
                    rect: {{ x: Math.round(r.x), y: Math.round(r.y), w: Math.round(r.width), h: Math.round(r.height) }},
                    value: (t.value || '').slice(0, 50),
                    outer: (t.outerHTML || '').slice(0, 300),
                }});
            }}

            // (4) 所有 visible button
            out.buttons = [];
            const btns = app.querySelectorAll('button');
            for (const b of btns) {{
                if (b.offsetParent === null) continue;
                const r = b.getBoundingClientRect();
                if (r.width === 0) continue;
                const cls = (typeof b.className === 'string') ? b.className : '';
                out.buttons.push({{
                    cls: cls.slice(0, 100),
                    text: (b.innerText || '').trim().slice(0, 30),
                    disabled: b.disabled,
                    rect: {{ x: Math.round(r.x), y: Math.round(r.y), w: Math.round(r.width), h: Math.round(r.height) }},
                }});
            }}

            return out;
        }}
    """)


async def main():
    cfg = load_config()
    s6 = cfg["step6_say_hi"]

    rows = fetch_pushed_to_dingtalk()
    pending = [r for r in rows if (r.get("say_hi_status") or 0) == 0]
    if not pending:
        log.error("❌ 没有 say_hi_status=0 的候选人，无法 probe")
        return
    log.info(f"📊 待打 {len(pending)} 人，从第一个开始 probe（最多换 3 次直到找到非已沟通）")

    browser, context, page, pw = await new_logged_in_context()
    try:
        target = None
        detail_page = None
        opened_new = False
        for cand in pending[:3]:
            uid = str(cand["userid"])
            name = (cand.get("name") or "").strip()
            log.info(f"========== 尝试 {uid} ({name}) | {cand['job_position']} ==========")
            try:
                result = await goto_detail(
                    page, uid, name,
                    search_load_seconds=s6["search_load_seconds"],
                    detail_load_seconds=s6["detail_load_seconds"],
                )
            except Exception as e:
                log.error(f"   ❌ goto_detail 异常: {e}")
                continue
            if result is None:
                log.warning("   ⚠️ 找不到详情页，换下一个")
                continue
            detail_page, opened_new = result

            already, stamp = await is_already_chatted(detail_page)
            if already:
                log.info(f"   ⏭️ 已沟通 stamp='{stamp}'，写库后换下一个")
                update_say_hi_status(uid, 2, None)
                if opened_new and detail_page is not page:
                    await detail_page.close()
                    await asyncio.sleep(1)
                detail_page = None
                continue

            target = cand
            break

        if target is None or detail_page is None:
            log.error("❌ 前 3 个都已沟通或异常，无法 probe")
            return

        uid = str(target["userid"])
        name = target.get("name") or ""
        log.warning(f"⚠️ 即将真实点击 Hi 按钮（消耗 1 个点数 + 发出 51job 默认招呼语）")
        log.warning(f"   候选人：{uid} {name} | {target['job_position']}")
        log.warning(f"   5 秒后开点，可 Ctrl+C 中断")
        await asyncio.sleep(5)

        if not await click_hi_button(detail_page):
            log.error("❌ Hi 按钮点击失败")
            return

        log.info(f"   ✅ Hi 已点击，写库 sent + 等 IM 侧栏 {s6['im_panel_wait_seconds']}s")
        update_say_hi_status(uid, 1, datetime.now())
        await asyncio.sleep(s6["im_panel_wait_seconds"])

        dump = await dump_im_panel(detail_page)
        log.info(f"📌 IM 侧栏 dump:")
        log.info(f"   app_exists={dump.get('app_exists')} rect={dump.get('app_rect')}")
        log.info(f"   header_texts ({len(dump.get('header_texts', []))} 个):")
        for h in dump.get("header_texts", [])[:10]:
            log.info(f"      · {h['tag']}.{h['cls'][:40]} y={h['y']} text='{h['text']}'")
        log.info(f"   contenteditables ({len(dump.get('contenteditables', []))} 个):")
        for c in dump.get("contenteditables", []):
            log.info(f"      · {c['tag']}.{c['cls'][:60]} rect={c['rect']} placeholder='{c['placeholder']}' inner='{c['inner']}'")
        log.info(f"   textareas ({len(dump.get('textareas', []))} 个):")
        for t in dump.get("textareas", []):
            log.info(f"      · {t['cls'][:60]} rect={t['rect']} placeholder='{t['placeholder']}' value='{t['value']}'")
        log.info(f"   buttons ({len(dump.get('buttons', []))} 个):")
        for b in dump.get("buttons", []):
            log.info(f"      · {b['cls'][:60]} text='{b['text']}' disabled={b['disabled']} rect={b['rect']}")

        PROBE_OUT.parent.mkdir(parents=True, exist_ok=True)
        with open(PROBE_OUT, "w", encoding="utf-8") as f:
            json.dump({
                "userid": uid,
                "name": name,
                "job_position": target["job_position"],
                "expected_im_title": name,
                "im_dump": dump,
            }, f, ensure_ascii=False, indent=2)
        log.info(f"✅ dump 到 {PROBE_OUT}")

        log.warning("⚠️ 浏览器保持 120s 供人工核对：")
        log.warning(f"   1. IM 侧栏标题里有没有 '{name}'？")
        log.warning("   2. 输入框是哪个 contenteditable / textarea？")
        log.warning("   3. 发送按钮是哪个？看 .new-send-button 是否存在")
        log.warning("   4. 51job 默认招呼语是什么？记下来")
        await asyncio.sleep(120)
    finally:
        await browser.close()
        await pw.stop()


if __name__ == "__main__":
    asyncio.run(main())
