"""探测 51job ehire 候选人详情页的"打招呼/聊一聊"按钮 DOM 结构

用法：
    python probe_say_hi.py                # 自动从最近一次 step2_scored.json 取首个 userid
    python probe_say_hi.py 12345678       # 指定 userid

不点击任何按钮，仅 dump 候选人详情页中所有可能的「打招呼/发起聊天/聊一聊/IM/沟通」相关元素，
保存到 D:/简历信息/_probe_say_hi.json，由人工审阅后确定 step6 的 selector。
"""
import argparse
import asyncio
import json
import sys
from datetime import date
from pathlib import Path

from lib.config_loader import load_config
from lib.login import new_logged_in_context
from lib.logger import setup_logger

log = setup_logger()


PROBE_OUT = Path(r"D:\简历信息\_probe_say_hi.json")


def pick_userids_from_recent_step2(limit: int = 10) -> list[tuple[str, str, str]]:
    """返回最近一次 step2_scored.json 前 N 个真实 userid 的 (userid, job_id, request_id) 列表"""
    cfg = load_config()
    output_root = Path(cfg.get("pipeline", {}).get("output_root", r"D:\简历信息\pipeline"))
    candidates_dirs = sorted([d for d in output_root.iterdir() if d.is_dir()], reverse=True)
    out: list[tuple[str, str, str]] = []
    for d in candidates_dirs:
        f = d / "step2_scored.json"
        if not f.exists():
            continue
        scored = json.loads(f.read_text(encoding="utf-8"))
        for pos, lst in scored.items():
            for c in lst:
                uid = str(c.get("userid") or "")
                if uid.isdigit():
                    out.append((uid, c.get("job_id", "") or "", c.get("requestid", "") or ""))
                    if len(out) >= limit:
                        return out
        if out:
            return out
    raise RuntimeError("未在 step2_scored.json 找到可用 userid")


async def probe_one(page, userid: str, job_id: str = "", request_id: str = ""):
    """探测单个 userid，返回 (是否已沟通, dump dict)"""
    params = [f"resumeId={userid}"]
    if job_id:
        params.append(f"jobId={job_id}")
        params.append(f"recommendJobId={job_id}")
    if request_id:
        params.append(f"requestId={request_id}")
    params.append("fromModule=foundTalentSerachCommon")
    detail_url = "https://ehire.51job.com/Revision/talent/resume/detail?" + "&".join(params)
    log.info(f"探测 URL: {detail_url}")

    await page.goto(detail_url, wait_until="domcontentloaded", timeout=30000)
    await asyncio.sleep(5)

    # 登录态校验
    cur_url = page.url
    if "/Revision/login" in cur_url:
        raise RuntimeError(f"登录态已过期: {cur_url}，请先 python lib/login.py")

    # 已沟通检测（避免在已聊过的候选人身上找不到打招呼按钮）
    already_chatted = await page.evaluate(
        r"""() => !!document.querySelector('.resume_detail_header_status_interviews')"""
    )

    dump = await page.evaluate(
        r"""
        () => {
            const KW = /打招呼|聊一聊|发起聊天|发聊|沟通|发消息|招呼|Hi聊|hi聊|HI聊|立即Hi|Hi\b|IM/i;
            const out = [];
            const all = document.querySelectorAll('button, a, div, span, i');
            all.forEach((el, idx) => {
                const txt = (el.innerText || '').replace(/\s+/g, ' ').trim();
                const aria = el.getAttribute('aria-label') || '';
                const title = el.getAttribute('title') || '';
                const cls = el.className && typeof el.className === 'string' ? el.className : '';
                const id = el.id || '';
                if (KW.test(txt) || KW.test(aria) || KW.test(title) || KW.test(cls) || KW.test(id)) {
                    if (txt && txt.length > 80) return;
                    const tag = el.tagName.toLowerCase();
                    const clsShort = cls.split(/\s+/).filter(Boolean).slice(0, 3).join('.');
                    const rect = el.getBoundingClientRect();
                    out.push({
                        tag,
                        cls: cls,
                        cls_short: clsShort ? `${tag}.${clsShort}` : tag,
                        id,
                        text: txt,
                        aria,
                        title,
                        visible: rect.width > 0 && rect.height > 0,
                        rect: { x: rect.x, y: rect.y, w: rect.width, h: rect.height },
                        outerHTML: el.outerHTML ? el.outerHTML.slice(0, 300) : '',
                    });
                }
            });
            const seen = new Set();
            const dedup = [];
            for (const e of out) {
                const k = `${e.tag}|${e.text}|${Math.round(e.rect.x)}|${Math.round(e.rect.y)}`;
                if (seen.has(k)) continue;
                seen.add(k);
                dedup.push(e);
            }
            return {
                url: location.href,
                title: document.title,
                candidates: dedup,
                total_buttons: document.querySelectorAll('button').length,
            };
        }
        """
    )
    return already_chatted, dump


async def probe(userid: str, job_id: str = "", request_id: str = "", auto_skip: bool = True):
    """探测：如果给定 userid 已沟通，自动从 step2_scored 列表里找下一个未沟通的"""
    browser, context, page, pw = await new_logged_in_context()
    try:
        candidates_to_try: list[tuple[str, str, str]] = [(userid, job_id, request_id)]
        if auto_skip:
            try:
                more = pick_userids_from_recent_step2(limit=15)
                # 把当前 userid 排第一，其他追加
                seen = {userid}
                for u, j, r in more:
                    if u not in seen:
                        candidates_to_try.append((u, j, r))
                        seen.add(u)
            except Exception as e:
                log.warning(f"无法读 step2 候选列表: {e}")

        last_dump = None
        for idx, (uid, jid, rid) in enumerate(candidates_to_try):
            log.info(f"========== [{idx+1}/{len(candidates_to_try)}] 尝试 userid={uid} ==========")
            try:
                already, dump = await probe_one(page, uid, jid, rid)
            except Exception as e:
                log.error(f"   ❌ {uid} probe 异常: {e}")
                continue
            last_dump = dump
            if already:
                log.warning(f"   ⏭️ userid={uid} 已沟通过（沟通日期标记存在），跳过")
                continue
            log.info(f"   ✅ userid={uid} 未沟通过，dump 这个候选人")
            break
        else:
            log.error("⚠️ 试了所有候选人都已沟通过，仍 dump 最后一个的结果以供参考")

        PROBE_OUT.parent.mkdir(parents=True, exist_ok=True)
        with open(PROBE_OUT, "w", encoding="utf-8") as f:
            json.dump(last_dump, f, ensure_ascii=False, indent=2)

        log.info(f"✅ 已 dump 到 {PROBE_OUT}")
        log.info(f"   候选元素数: {len(last_dump['candidates'])}")
        for i, c in enumerate(last_dump["candidates"][:30]):
            log.info(f"   [{i}] {c['cls_short']:40s} text='{c['text']}' visible={c['visible']}")

        log.warning("⚠️  浏览器保持打开 60 秒，请手动观察「打招呼/聊一聊」按钮位置 + DevTools 看 DOM")
        await asyncio.sleep(60)
    finally:
        await browser.close()
        await pw.stop()


def main():
    parser = argparse.ArgumentParser(description="探测 51job 详情页打招呼按钮")
    parser.add_argument("userid", nargs="?", help="候选人 userid（不传则从 step2_scored 自动取第一个）")
    parser.add_argument("--job-id", default="", help="jobId（可选）")
    parser.add_argument("--request-id", default="", help="requestId（可选）")
    args = parser.parse_args()

    if args.userid:
        uid, jid, rid = args.userid, args.job_id, args.request_id
    else:
        first = pick_userids_from_recent_step2(limit=1)
        uid, jid, rid = first[0]
        log.info(f"自动选择 userid={uid} job_id={jid} request_id={rid}")

    asyncio.run(probe(uid, jid, rid))


if __name__ == "__main__":
    main()
