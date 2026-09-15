"""51job ehire 列表页抓取器（移植自 resume-filter-extension detector.ts）

DOM 结构（v3）：
  <div class="item resume-card">
    <div class="card">
      <div class="expect">
        <div class="apply_news" title="武汉 国内电商运营 7-8千/月">
          <span>求职意向：武汉</span><span>国内电商运营</span><span>7-8千/月</span>
        </div>
        <span>（距离:16.5公里）</span>
      </div>
      <div class="userinfo">
        <div class="user">
          <div class="info">
            <div class="firstline">
              <span class="name">许亮</span>
              <span class="active">刚刚活跃</span>
            </div>
            <div title="36岁 | 14年 | 大专 | 武汉-江夏区">
              <span>36岁</span><span>14年</span><span>大专</span>
              <span class="address">武汉-江夏区</span>
            </div>
          </div>
        </div>
      </div>
      <div class="userexperience">
        <ul>
          <li class="work">...</li>
          <li class="education">...</li>
        </ul>
      </div>
    </div>
  </div>
"""
import asyncio
import random
import re
import sys
from pathlib import Path
from typing import Optional

# Bootstrap: 让 `python lib/scraper.py` 也能找到 lib 包
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from playwright.async_api import Page

from lib.config_loader import load_config
from lib.logger import setup_logger

log = setup_logger()


# ============ 选择器常量（与 detector.ts 完全对齐）============

CARD_SELECTORS = [
    "div.item.resume-card",
    "div.resume-card",
    '[class*="resume-card"]',
    '[class*="talentItem"]',  # 兜底
]

NAME_SELECTORS = [".firstline .name", "span.name", ".user .name"]
PERSONAL_INFO_SELECTORS = [
    ".user .info",
    ".userinfo .info",
    '.user .info > div[title*="岁"]',
    ".userinfo .info > div[title]",
]
INTENT_BLOCK_SELECTORS = [
    '.apply_news [title*="千"], .apply_news [title*="万"], .expect .apply_news [title]',
    ".apply_news",
]
DISTANCE_SELECTORS = [".expect > span"]
TAG_SELECTORS = [".tag-list .tag", ".talent-tag", ".behavior_label"]
LOAD_MORE_SELECTORS = [
    ".load-more",
    '[class*="loadMore"]',
    'button[class*="more"]',
    '[class*="loadBtn"]',
]

EXCLUDE_TAGS_DEFAULT = ["已看", "已获取电话", "已投递", "已聊", "已沟通", "已下载"]


# ============ 活跃度诊断（按岗位记录，供 step1 跨岗位汇总）============
_LAST_ACTIVE_STATS: dict[str, dict] = {}


# ============ 活跃度过滤（Step1 列表页）============
# 接受的活跃文案（含口径明确为"近一个月"内的）
ACTIVE_KEEP_LITERAL = {
    "刚刚活跃", "今日活跃", "本日活跃", "今天活跃",
    "本周活跃", "近一周活跃", "近一周内活跃", "一周内活跃",
    "本月活跃", "近一月活跃", "近一个月活跃", "一个月内活跃", "近30天活跃", "30天内活跃",
}


def active_within_one_month(active_text: str) -> bool:
    """判断活跃文案是否落在"近一个月内"。
    缺失/未识别 → True（保留，避免误杀缺数据样本）。
    """
    s = (active_text or "").strip()
    if not s:
        return True
    if s in ACTIVE_KEEP_LITERAL:
        return True
    # "X分钟前 / X小时前" → 必在 1 月内
    if "分钟" in s or "小时" in s:
        return True
    # "X天前活跃" / "X天内活跃"
    m = re.search(r"(\d+)\s*天", s)
    if m:
        try:
            return int(m.group(1)) <= 30
        except ValueError:
            return True
    # "X周前活跃" / "X周内活跃"
    m = re.search(r"(\d+)\s*周", s)
    if m:
        try:
            return int(m.group(1)) <= 4
        except ValueError:
            return True
    # "半年前活跃" / "X年前活跃" → 直接剔除
    if "半年" in s or "年" in s:
        return False
    # "X个月前活跃" / "X月前活跃"
    m = re.search(r"(\d+)\s*个?月", s)
    if m:
        try:
            return int(m.group(1)) <= 1
        except ValueError:
            return True
    # 未知文案：保守保留
    return True


async def select_job(page: Page, position_51job: str) -> bool:
    """在 51job 搜索页选择正确的岗位

    岗位选择器是一个自定义组件：
    - 触发器: .cur_selected_job_tag_content（点击展开下拉）
    - 下拉面板: .talent_search_select_job_dropdown
    - 选项: div.job-item > p.job-item-name（岗位名称）
    """
    # 先记录当前选中的岗位（重试几次，确保 Vue 已渲染）
    current_name = ''
    for attempt in range(5):
        current_name = await page.evaluate("""
            () => {
                const el = document.querySelector('.cur_selected_job_tag_jobname');
                return el ? (el.textContent || '').trim() : '';
            }
        """)
        if current_name:
            break
        await asyncio.sleep(1)
    log.info(f"  selectJob: 当前={current_name!r}, 目标={position_51job!r}")

    # 如果当前已是目标岗位，跳过（仅精确匹配，不用子串）
    if current_name == position_51job:
        log.info(f"  ✅ 当前岗位已匹配: {current_name}")
        return True

    # 1. 点击触发器展开下拉框（增加超时 + 等待元素可见）
    try:
        trigger = page.locator('.cur_selected_job_tag_content').first
        await trigger.wait_for(state='visible', timeout=10000)
        await trigger.click(timeout=10000)
        await asyncio.sleep(2)
    except Exception as e:
        log.warning(f"  selectJob: 无法展开下拉框: {e}")
        return False

    # 2. 读取下拉选项
    options = await page.evaluate("""
        () => {
            const dropdown = document.querySelector('.talent_search_select_job_dropdown');
            if (!dropdown) return [];

            const items = dropdown.querySelectorAll('.job-item .job-item-name');
            return Array.from(items).map(el => ({
                text: (el.textContent || '').trim(),
            }));
        }
    """)
    log.info(f"  selectJob: 可选岗位={[o['text'] for o in options if o['text']]}")

    # 3. 匹配目标岗位
    matched_text = None
    for opt in options:
        t = opt.get("text", "")
        if t and t == position_51job:
            matched_text = t
            break
    if not matched_text:
        for opt in options:
            t = opt.get("text", "")
            if t and (position_51job in t or t in position_51job):
                matched_text = t
                break

    if matched_text:
        # 用 JS 点击匹配的 job-item
        clicked = await page.evaluate("""
            (targetText) => {
                const items = document.querySelectorAll('.job-item');
                for (const item of items) {
                    const nameEl = item.querySelector('.job-item-name');
                    if (nameEl && (nameEl.textContent || '').trim() === targetText) {
                        item.click();
                        return true;
                    }
                }
                // 模糊匹配
                for (const item of items) {
                    const nameEl = item.querySelector('.job-item-name');
                    if (nameEl && (nameEl.textContent || '').trim().includes(targetText)) {
                        item.click();
                        return true;
                    }
                }
                return false;
            }
        """, matched_text)

        if clicked:
            await asyncio.sleep(1.5)
            log.info(f"  ✅ selectJob 已选择: {matched_text}")
            return True

    log.warning(f"  ⚠️ selectJob: 下拉框中未找到 {position_51job!r}，可用={[o['text'] for o in options if o['text']]}")
    # 关闭下拉框
    try:
        await page.locator('.talent-search-container').first.click()
    except Exception:
        pass
    return False


async def is_login_page(page: Page) -> bool:
    try:
        url = page.url.lower()
        if "/login" in url or "revision/login" in url:
            return True
        return await page.locator("input[placeholder='手机号'], input[type=tel]").count() > 0
    except Exception:
        return True


async def wait_for_search_page_ready(page: Page, timeout_sec: int = 15) -> bool:
    deadline = asyncio.get_event_loop().time() + timeout_sec
    while asyncio.get_event_loop().time() < deadline:
        if await is_login_page(page):
            return False
        try:
            if await page.locator(".talent-search-container, input.el-input__inner").count() > 0:
                return True
        except Exception:
            pass
        await asyncio.sleep(0.5)
    return not await is_login_page(page)


# ============ 抓取核心 ============

async def apply_filters(page: Page, position: str, jd_keywords: list[str], position_51job: str | None = None) -> None:
    """在 51job 搜索页配置筛选条件（关键词 + 工作地）

    新版（2025+）URL：/Revision/talent/search
    - goto 搜索页 → evaluate 找主搜索 input（第一个非"姓名搜索"的 el-input__inner）
    - 用 React 兼容方式填关键词（直接改 value + dispatch input event）
    - 点搜索按钮
    """
    cfg = load_config()
    company_city = cfg.get("pipeline", {}).get("company_city", "武汉")

    keyword = " or ".join(jd_keywords[:3]) if jd_keywords else position

    # 1. 进新版搜索页（51job 会间歇性重定向到登录，需检测重试）
    base = "https://ehire.51job.com/Revision/talent/search"
    log.info(f"🔍 搜索 URL: {base} (keyword={keyword!r}, city={company_city})")

    ready = False
    for attempt in range(3):
        await page.goto(base, wait_until="domcontentloaded", timeout=60000)
        await asyncio.sleep(3)
        ready = await wait_for_search_page_ready(page)
        if ready:
            break
        log.warning(f"  ⚠️  被重定向到登录页或搜索页未就绪（尝试 {attempt + 1}/3），刷新重试...")
        await asyncio.sleep(2)

    if not ready:
        raise RuntimeError("51job 会话失效，被重定向到登录页")

    # 1a. 选择正确的岗位（如"电商运营主管"）
    if position_51job:
        try:
            await select_job(page, position_51job)
        except Exception as e:
            if await is_login_page(page):
                raise RuntimeError("51job 会话失效，被重定向到登录页") from e
            log.warning(f"  ⚠️ selectJob 异常，继续使用当前岗位: {e}")
        await asyncio.sleep(1)
        if await is_login_page(page):
            raise RuntimeError("51job 会话失效，被重定向到登录页")

    # 2. 用 evaluate 填主搜索框（51job 主搜索 placeholder="请输入关键字/姓名"）
    fill_result = None
    for attempt in range(2):
        try:
            fill_result = await page.evaluate("""
                (keyword) => {
                    const inputs = Array.from(document.querySelectorAll('input.el-input__inner'));
                    // 主搜索框：找 placeholder 包含"关键字"或"关键词"的输入（排除其他筛选条件）
                    let target = null;
                    for (const inp of inputs) {
                        const ph = inp.getAttribute('placeholder') || '';
                        if (ph.includes('关键字') || ph.includes('关键词')) {
                            target = inp;
                            break;
                        }
                    }
                    // 兜底：如果没找到，取第一个非筛选条件的输入框
                    if (!target) {
                        for (const inp of inputs) {
                            const ph = inp.getAttribute('placeholder') || '';
                            if (!ph.includes('期望') && !ph.includes('性别') && !ph.includes('求职状态') && ph.length > 1) {
                                target = inp;
                                break;
                            }
                        }
                    }
                    if (target) {
                        const setter = Object.getOwnPropertyDescriptor(
                            window.HTMLInputElement.prototype, 'value'
                        ).set;
                        setter.call(target, keyword);
                        target.dispatchEvent(new Event('input', { bubbles: true }));
                        target.dispatchEvent(new Event('change', { bubbles: true }));
                        return {ok: true, placeholder: target.getAttribute('placeholder') || ''};
                    }
                    return {ok: false, error: 'no_main_search_input'};
                }
            """, keyword)
            break
        except Exception as e:
            await asyncio.sleep(2)
            if await is_login_page(page):
                raise RuntimeError("51job 会话失效，被重定向到登录页") from e
            if attempt == 1:
                raise
            await wait_for_search_page_ready(page)
    log.info(f"  填主搜索框: {fill_result}")
    if not fill_result.get("ok"):
        raise RuntimeError(f"找不到主搜索框: {fill_result}")

    # 3. 点击搜索按钮（不用 Enter，51job 需要点击触发搜索）
    search_clicked = False
    for attempt in range(2):
        try:
            search_clicked = await page.evaluate("""
                () => {
                    const buttons = document.querySelectorAll('button');
                    for (const b of buttons) {
                        if ((b.textContent || '').trim() === '搜索' && !b.disabled) {
                            b.click(); return true;
                        }
                    }
                    // 兜底：Element UI 主按钮
                    const primary = document.querySelector('.el-button--primary');
                    if (primary && !primary.disabled) { primary.click(); return true; }
                    return false;
                }
            """)
            break
        except Exception as e:
            await asyncio.sleep(2)
            if await is_login_page(page):
                raise RuntimeError("51job 会话失效，被重定向到登录页") from e
            if attempt == 1:
                raise
            await wait_for_search_page_ready(page)
    if search_clicked:
        log.info("  ✅ 点击了搜索按钮")
    else:
        log.warning("  ⚠️ 未找到搜索按钮，兜底按 Enter")
        await page.keyboard.press("Enter")
    await asyncio.sleep(3)

    # 4. 等搜索结果加载（找第一个 resume-card）
    try:
        await page.locator("div.item.resume-card").first.wait_for(state="visible", timeout=15000)
        log.info("✅ 搜索结果已加载")
    except Exception:
        # 可能关键词没结果，不抛错让外层处理
        log.warning("⚠️ 15 秒内未看到 resume-card（可能关键词无结果）")


async def has_captcha(page: Page) -> bool:
    """检测验证码/滑块（只检测真实的滑块/captcha 元素，避免误判页面文案）"""
    try:
        # 1. 检查典型 captcha/滑块容器（更可靠）
        sel_count = await page.locator(
            "iframe[src*='captcha'], div.geetest_panel, div#captcha, "
            "div.nc_iconfont, div.slidetounlock, [class*='captcha'][class*='dialog']"
        ).count()
        if sel_count > 0:
            return True
        # 2. 文案兜底（仅匹配明确"请完成验证"或"滑动验证"，不匹配普通"验证"二字）
        body_text = await page.locator("body").text_content()
        if body_text and re.search(r"请[完滑]?[成动]验证|拖[动拽]滑块|安全验证|captcha", body_text, re.IGNORECASE):
            return True
    except Exception:
        pass
    return False


async def find_cards(page: Page) -> list[dict]:
    """用 JS 抽取所有卡片，返回 list[dict]（每个卡片对应一个 card 元素，已含 outerHTML）

    同时从 Vue talent-search-container 组件 data.itemsForShow 提取真实 userid/accountid/jobid
    并按顺序与卡片配对（51job v3 用户卡片 DOM 与 itemsForShow 数组 1:1 对齐）
    """
    result = await page.evaluate(
        r"""(selectors) => {
            const out = [];
            const debug = [];

            // 1. 抓 DOM 卡片
            for (const sel of selectors) {
                const nodes = Array.from(document.querySelectorAll(sel));
                debug.push({sel, count: nodes.length});
                if (nodes.length > 0) {
                    for (const n of nodes) out.push({html: n.outerHTML, className: n.className});
                    break;
                }
            }

            // 2. 抓 Vue itemsForShow（51job ehire 是 Vue 2，用 el.__vue__.$data）
            let itemsForShow = [];
            let selectJob = null;
            const tsc = document.querySelector('.talent-search-container');
            const vm = tsc && tsc.__vue__;
            if (vm && vm.$data) {
                const items = vm.$data.itemsForShow || [];
                if (Array.isArray(items)) {
                    const safeStr = v => (v === null || v === undefined) ? '' : String(v);
                    const safeArr = v => Array.isArray(v) ? v : [];
                    itemsForShow = items.map(it => {
                        const bi = it.base_info || {};
                        const rwi = it.recent_work_info || {};
                        const ji = it.job_intention || {};
                        // label_list: [{label_name: "..."}, ...] 或字符串数组
                        const labels = safeArr(it.label_list).map(x => {
                            if (typeof x === 'string') return x;
                            return x && (x.label_name || x.name || x.text) || '';
                        }).filter(Boolean);
                        // 期望薪资
                        let exp_sal = '';
                        if (ji.expect_salary) exp_sal = String(ji.expect_salary);
                        else if (ji.salary_min || ji.salary_max) exp_sal = `${ji.salary_min || ''}-${ji.salary_max || ''}`;
                        return {
                            userid: safeStr(it.userid || bi.userid),
                            accountid: safeStr(bi.accountid),
                            resume_name: safeStr(bi.resume_name),
                            requestid: safeStr(it.requestid),
                            fromModule: safeStr(it.fromModule),
                            sex: safeStr(bi.sex),
                            sex_value: safeStr(bi.sex_value),
                            age: safeStr(bi.age),
                            top_school: safeStr(bi.top_school_name),
                            top_major: safeStr(bi.top_major_value),
                            top_degree: safeStr(bi.top_degree_value),
                            recent_company: safeStr(rwi.recent_company || rwi.company_name).replace(/<\/?em>/g, ''),
                            recent_position: safeStr(rwi.recent_position || rwi.recent_job || rwi.job_name).replace(/<\/?em>/g, ''),
                            industry: safeStr(rwi.recent_industry_value || rwi.recent_industry || rwi.industry || rwi.industry_name),
                            work_distance: safeStr(it.work_distance || it.distance),
                            expect_salary: exp_sal,
                            expect_area: safeStr(ji.expect_job_area_value || ji.expect_area || ji.expect_city),
                            label_list: labels,
                            highlight: safeStr(it.highlight || it.summary),
                            resume_slicing: safeStr(it.resume_slicing || it.resumeSlicing || it.resume_summary || it.brief),
                            work_years: safeStr(bi.work_year_value || bi.work_years || bi.years),
                        };
                    });
                }
                const sj = vm.$data.selectJob;
                if (sj) {
                    selectJob = {jobid: sj.jobid || '', jobname: sj.jobname || ''};
                }
            }

            return {out, debug, itemsForShow, selectJob};
        }""",
        CARD_SELECTORS,
    )
    debug = result.get("debug", [])
    items = result.get("itemsForShow") or []
    select_job = result.get("selectJob") or {}
    cards = result.get("out", [])
    log.debug(f"  find_cards: cards={len(cards)}, itemsForShow={len(items)}, selectJob={select_job}")
    # 把 itemsForShow 按索引对齐到卡片上（v3 SPA DOM 与 Vue 数组顺序一致）
    for i, c in enumerate(cards):
        if i < len(items):
            it = items[i]
            c["vue_userid"] = it.get("userid", "")
            c["vue_accountid"] = it.get("accountid", "")
            c["vue_resume_name"] = it.get("resume_name", "")
            c["vue_requestid"] = it.get("requestid", "")
            c["vue_fromModule"] = it.get("fromModule", "")
            c["vue_sex"] = it.get("sex", "")
            c["vue_sex_value"] = it.get("sex_value", "")
            c["vue_age"] = it.get("age", "")
            c["vue_top_school"] = it.get("top_school", "")
            c["vue_top_major"] = it.get("top_major", "")
            c["vue_top_degree"] = it.get("top_degree", "")
            c["vue_recent_company"] = it.get("recent_company", "")
            c["vue_recent_position"] = it.get("recent_position", "")
            c["vue_industry"] = it.get("industry", "")
            c["vue_work_distance"] = it.get("work_distance", "")
            c["vue_expect_salary"] = it.get("expect_salary", "")
            c["vue_expect_area"] = it.get("expect_area", "")
            c["vue_label_list"] = it.get("label_list") or []
            c["vue_highlight"] = it.get("highlight", "")
            c["vue_resume_slicing"] = it.get("resume_slicing", "")
            c["vue_work_years"] = it.get("work_years", "")
        c["job_jobid"] = select_job.get("jobid", "")
        c["job_jobname"] = select_job.get("jobname", "")
    return cards


async def click_load_more(page: Page) -> bool:
    """尝试点击"加载更多"按钮"""
    for sel in LOAD_MORE_SELECTORS:
        try:
            count = await page.locator(sel).count()
            if count > 0:
                await page.locator(sel).first.click()
                await asyncio.sleep(1)
                return True
        except Exception:
            continue
    # 兜底：滚到底
    await page.evaluate("window.scrollTo(0, document.body.scrollHeight)")
    await asyncio.sleep(1)
    return False


async def click_next_page(page: Page) -> bool:
    """点击 el-pagination 的"下一页"按钮，跳转到下一页（51job ehire 是分页器，不是无限滚动）

    返回 True 表示成功点击；False 表示已是最后一页或找不到下一页按钮。
    """
    try:
        # 标记当前第一张卡片，等待真正切页
        first_uid = await page.evaluate("""
            () => {
                const tsc = document.querySelector('.talent-search-container');
                const vm = tsc && tsc.__vue__;
                const items = vm && vm.$data && vm.$data.itemsForShow;
                return Array.isArray(items) && items[0] ? (items[0].userid || (items[0].base_info && items[0].base_info.userid) || '') : '';
            }
        """)

        # el-pagination 标准类名：btn-next；disabled 时不点
        clicked = await page.evaluate("""
            () => {
                const btns = Array.from(document.querySelectorAll('button.btn-next, .el-pagination .btn-next, .el-pager + button.btn-next'));
                for (const b of btns) {
                    if (b.disabled) continue;
                    if (b.classList.contains('is-disabled')) continue;
                    b.click();
                    return true;
                }
                // 兜底：找含"下一页"文本的按钮
                const all = Array.from(document.querySelectorAll('button, a'));
                for (const b of all) {
                    if ((b.textContent || '').trim() === '下一页' && !b.disabled) {
                        b.click();
                        return true;
                    }
                }
                return false;
            }
        """)
        if not clicked:
            return False

        # 等列表换页：第一张卡片的 userid 改变 / 或 .resume-card 重新渲染
        for _ in range(20):
            await asyncio.sleep(0.5)
            new_uid = await page.evaluate("""
                () => {
                    const tsc = document.querySelector('.talent-search-container');
                    const vm = tsc && tsc.__vue__;
                    const items = vm && vm.$data && vm.$data.itemsForShow;
                    return Array.isArray(items) && items[0] ? (items[0].userid || (items[0].base_info && items[0].base_info.userid) || '') : '';
                }
            """)
            if new_uid and new_uid != first_uid:
                return True
        log.warning("  点击下一页后 10 秒内未观察到列表变化")
        return True  # 仍返回 True，让外层继续抓
    except Exception as e:
        log.warning(f"click_next_page 异常: {e}")
        return False


async def scroll_load_more(page: Page, wait_sec: float = 1.5) -> tuple[int, int]:
    """滚动列表内部容器加载更多（51job ehire 是虚拟滚动，每滚一次加载 50 条）

    返回 (before, after) 长度。
    """
    return await page.evaluate(
        """
        (waitSec) => new Promise(resolve => {
            const tsc = document.querySelector('.talent-search-container');
            const vm = tsc && tsc.__vue__;
            const data = vm && vm.$data || {};
            const before = (data.itemsForShow || []).length;
            // 找列表的滚动容器
            let scroller = document.querySelector('.main_container.eh-talent-search');
            if (!scroller) {
                const card = document.querySelector('.item.resume-card');
                if (card) {
                    let el = card.parentElement;
                    while (el && el !== document.body) {
                        const cs = getComputedStyle(el);
                        if ((cs.overflowY === 'auto' || cs.overflowY === 'scroll') && el.scrollHeight > el.clientHeight) {
                            scroller = el;
                            break;
                        }
                        el = el.parentElement;
                    }
                }
            }
            if (scroller) scroller.scrollTo(0, scroller.scrollHeight);
            else window.scrollTo(0, document.body.scrollHeight);
            setTimeout(() => {
                const after = (data.itemsForShow || []).length;
                resolve([before, after]);
            }, waitSec * 1000);
        })
        """,
        wait_sec,
    )


async def get_all_items_from_vue(page: Page) -> tuple[list[dict], dict]:
    """从 Vue itemsForShow 全量提取所有候选人（含丰富字段）+ selectJob

    比 DOM 提取可靠：DOM 因虚拟滚动只渲染可视的 ~28 个，但 Vue data 持有全部已加载条目。
    """
    result = await page.evaluate(
        r"""
        () => {
            const tsc = document.querySelector('.talent-search-container');
            const vm = tsc && tsc.__vue__;
            if (!vm || !vm.$data) return {items: [], selectJob: null};
            const items = vm.$data.itemsForShow || [];
            const safeStr = v => (v === null || v === undefined) ? '' : String(v);
            const safeArr = v => Array.isArray(v) ? v : [];
            const out = items.map(it => {
                const bi = it.base_info || {};
                const rwi = it.recent_work_info || {};
                const ji = it.job_intention || {};
                const labels = safeArr(it.label_list).map(x => {
                    if (typeof x === 'string') return x;
                    return x && (x.label_name || x.name || x.text) || '';
                }).filter(Boolean);
                let exp_sal = '';
                if (ji.expect_salary) exp_sal = String(ji.expect_salary);
                else if (ji.salary_min || ji.salary_max) exp_sal = `${ji.salary_min || ''}-${ji.salary_max || ''}`;
                return {
                    userid: safeStr(it.userid || bi.userid),
                    accountid: safeStr(bi.accountid),
                    resume_name: safeStr(bi.resume_name),
                    requestid: safeStr(it.requestid),
                    fromModule: safeStr(it.fromModule),
                    sex: safeStr(bi.sex),
                    sex_value: safeStr(bi.sex_value),
                    age: safeStr(bi.age),
                    top_school: safeStr(bi.top_school_name),
                    top_major: safeStr(bi.top_major_value),
                    top_degree: safeStr(bi.top_degree_value),
                    recent_company: safeStr(rwi.recent_company || rwi.company_name).replace(/<\/?em>/g, ''),
                    recent_position: safeStr(rwi.recent_position || rwi.recent_job || rwi.job_name).replace(/<\/?em>/g, ''),
                    recent_industry: safeStr(rwi.recent_industry_value || rwi.recent_industry || rwi.industry || rwi.industry_name),
                    recent_start: safeStr(rwi.start_date || rwi.start),
                    recent_end: safeStr(rwi.end_date || rwi.end),
                    work_distance: safeStr(it.work_distance || it.distance),
                    expect_salary: exp_sal,
                    expect_area: safeStr(ji.expect_job_area_value || ji.expect_area || ji.expect_city),
                    expect_function: safeStr(ji.expect_work_function_value || ji.expect_function || ji.expect_job),
                    label_list: labels,
                    highlight: safeStr(it.highlight || it.summary),
                    resume_slicing: safeStr(it.resume_slicing || it.resumeSlicing || it.resume_summary || it.brief),
                    work_years: safeStr(bi.work_year_value || bi.work_years || bi.years),
                    location: safeStr(bi.usual_area_value || bi.area_value || bi.location || bi.city || bi.area),
                    active_type: safeStr(it.active_type),
                    active_type_code: safeStr(it.active_type_code),
                };
            });
            const sj = vm.$data.selectJob;
            return {items: out, selectJob: sj ? {jobid: sj.jobid || '', jobname: sj.jobname || ''} : null};
        }
        """
    )
    return result.get("items") or [], result.get("selectJob") or {}


def vue_item_to_candidate(it: dict, select_job: dict) -> dict:
    """把 Vue itemsForShow 单条转换为 candidate dict（不依赖 DOM）"""
    sv = (it.get("sex_value") or "").strip()
    if sv in ("男", "女"):
        sex = sv
    else:
        sex_raw = (it.get("sex") or "").strip()
        if sex_raw == "0" or sex_raw == "男":
            sex = "男"
        elif sex_raw == "1" or sex_raw == "女":
            sex = "女"
        else:
            sex = "未知"
    try:
        age = int(it["age"]) if it.get("age") else None
    except (ValueError, TypeError):
        age = None
    try:
        years_raw = re.sub(r"[^\d]", "", str(it.get("work_years") or "")) or "0"
        years = int(years_raw) if years_raw else None
    except Exception:
        years = None
    try:
        wd = float(re.sub(r"[^\d.]", "", str(it.get("work_distance") or "")) or 0)
        distance_km = wd if wd > 0 else None
    except Exception:
        distance_km = None
    # 期望薪资 "6000-15000" 或 "6千-1.5万" 或纯数字
    sal_min = sal_max = None
    es = (it.get("expect_salary") or "").strip()
    if es:
        m = re.match(r"(\d+(?:\.\d+)?)\s*([万千Kk]?)\s*[-—–~]\s*(\d+(?:\.\d+)?)\s*([万千Kk]?)", es)
        if m:
            mult1 = 10000 if m.group(2) in ("万",) else (1000 if m.group(2) in ("千", "K", "k") else 1)
            mult2 = 10000 if m.group(4) in ("万",) else (1000 if m.group(4) in ("千", "K", "k") else 1)
            try:
                sal_min = int(float(m.group(1)) * (mult1 if mult1 > 1 else (mult2 if mult2 > 1 else 1)))
                sal_max = int(float(m.group(3)) * (mult2 if mult2 > 1 else (mult1 if mult1 > 1 else 1)))
            except Exception:
                pass
        else:
            m2 = re.match(r"(\d+)\s*[-—–~]\s*(\d+)", es)
            if m2:
                sal_min, sal_max = int(m2.group(1)), int(m2.group(2))

    name = it.get("resume_name") or ""
    fingerprint = f"{name}__{it.get('recent_start') or ''}"
    return {
        "name": name,
        "age": age,
        "education": it.get("top_degree") or None,
        "years": years,
        "location": it.get("location") or None,
        "active_status": (it.get("active_type") or "").strip(),
        "active_type_code": str(it.get("active_type_code") or "").strip(),
        "phone_acquired": False,
        "source_url": None,
        "expected_location": it.get("expect_area") or None,
        "expected_function": it.get("expect_function") or None,
        "expected_salary_min": sal_min,
        "expected_salary_max": sal_max,
        "distance_km": distance_km,
        "work_history": [{
            "start": it.get("recent_start") or "",
            "end": it.get("recent_end") or "",
            "company": it.get("recent_company") or "",
            "position": it.get("recent_position") or "",
        }] if it.get("recent_company") or it.get("recent_position") else [],
        "education_history": [{
            "start": "",
            "end": "",
            "school": it.get("top_school") or "",
            "major": it.get("top_major") or "",
            "degree": it.get("top_degree") or "",
        }] if it.get("top_school") or it.get("top_major") else [],
        "tags": [],
        "fingerprint": fingerprint,
        "recent_position": it.get("recent_position") or None,
        "source": "51job",
        "userid": it.get("userid") or "",
        "accountid": it.get("accountid") or "",
        "requestid": it.get("requestid") or "",
        "from_module": it.get("fromModule") or "",
        "job_id": (select_job or {}).get("jobid") or "",
        "job_name_51job": (select_job or {}).get("jobname") or "",
        "sex": sex,
        "top_school": it.get("top_school") or "",
        "top_major": it.get("top_major") or "",
        "top_degree": it.get("top_degree") or "",
        "vue_recent_company": it.get("recent_company") or "",
        "vue_recent_position": it.get("recent_position") or "",
        "industry": it.get("recent_industry") or "",
        "vue_expect_salary": it.get("expect_salary") or "",
        "vue_expect_area": it.get("expect_area") or "",
        "label_list": it.get("label_list") or [],
        "highlight": it.get("highlight") or "",
        "resume_slicing": it.get("resume_slicing") or "",
    }


async def random_delay(page: Page) -> None:
    """2-6 秒随机延时（防封）"""
    cfg = load_config()
    anti = cfg.get("playwright", {}).get("anti_ban", {})
    mn = anti.get("min_delay_sec", 2)
    mx = anti.get("max_delay_sec", 6)
    sec = random.uniform(mn, mx)
    await asyncio.sleep(sec)


# ============ 解析逻辑（在 Python 内基于 HTML 字符串解析，复用 detector.ts 算法）============

_PERSONAL_TITLE_RE = re.compile(r"(\d+)\s*岁|(\d+)\s*年|博士|硕士|研究生|本科|大专|专科|中专|高中|初中")


def _normalize_class_attr(html: str) -> str:
    """把 HTML 中所有标签的 class 属性移到第一位（兼容新版 51job 属性顺序变化）

    新版 51job（2025+）所有标签加 data-v-xxx 前缀，class 不再是第一位：
        <span data-v-xxx="" title="卢女士" class="name" style="...">
    老正则都假设 class 在第一位，匹配不上。本函数把 class 提取到最前面。
    """
    def fix(m):
        open_tag = m.group(1)  # <tag
        attrs_str = m.group(2)  # " attr1=val1 attr2=val2"
        cls_m = re.search(r"(\s+class=(\"[^\"]*\"|'[^']*'))", attrs_str)
        if not cls_m:
            return m.group(0)
        cls = cls_m.group(1)  # ' class="..."'
        rest = re.sub(r"\s+class=(\"[^\"]*\"|'[^']*')", "", attrs_str, count=1)
        return f"{open_tag}{cls}{rest}>"
    return re.sub(r"(<[a-zA-Z][a-zA-Z0-9-]*)([^>]*)>", fix, html)


def _parse_personal_info(html: str) -> dict:
    """从卡片 HTML 解析年龄/经验/学历/所在地

    复用 detector.ts parsePersonalInfo 的策略：
    1) 找 .info 内带 title 的 div，按 | · ， 拆
    2) 兜底从 spans 读
    """
    out: dict = {}
    # 找 title 属性（带"岁"的最优先）
    m_title = re.search(r'<div[^>]*title="([^"]*?岁[^"]*)"', html)
    if not m_title:
        m_title = re.search(r'<div[^>]*title="([^"]*)"', html)
    if m_title:
        title = m_title.group(1)
        parts = re.split(r"[|·・,，\s]+", title)
        parts = [p.strip() for p in parts if p.strip()]
        for p in parts:
            if "age" not in out:
                m = re.match(r"^(\d+)\s*岁$", p)
                if m:
                    out["age"] = int(m.group(1))
                    continue
            if "years" not in out:
                m = re.match(r"^(\d+)\s*年$", p)
                if m:
                    out["years"] = int(m.group(1))
                    continue
            if "education" not in out:
                for kw, normalized in [
                    ("博士", "博士"),
                    ("硕士", "硕士"),
                    ("研究生", "硕士"),
                    ("本科", "本科"),
                    ("大专", "大专"),
                    ("专科", "大专"),
                    ("中专", "中专"),
                    ("高中", "高中"),
                ]:
                    if kw in p:
                        out["education"] = normalized
                        break
                if "education" in out:
                    continue
            if "location" not in out and re.search(r"[一-龥]", p) and len(p) >= 3:
                out["location"] = p

    # 兜底从 spans 读
    spans = re.findall(r"<span[^>]*>([^<]+)</span>", html)
    if "age" not in out and len(spans) >= 1:
        m = re.match(r"^(\d+)\s*岁?$", spans[0].strip())
        if m:
            out["age"] = int(m.group(1))
    if "years" not in out and len(spans) >= 2:
        m = re.match(r"^(\d+)\s*年?$", spans[1].strip())
        if m:
            out["years"] = int(m.group(1))
    if "education" not in out and len(spans) >= 3:
        s = spans[2].strip()
        for kw, normalized in [
            ("博士", "博士"), ("硕士", "硕士"), ("研究生", "硕士"),
            ("本科", "本科"), ("大专", "大专"), ("专科", "大专"),
            ("中专", "中专"), ("高中", "高中"),
        ]:
            if kw in s:
                out["education"] = normalized
                break

    return out


def _parse_intent(html: str) -> dict:
    """解析期望工作地/职能/薪资/距离

    新版（2025+）：title 属性在 apply_news 内部的子 div 上，不在 apply_news 本身
    """
    out: dict = {}
    # 1. 找 apply_news 块，取其内的第一个 title
    apply_m = re.search(
        r'class="apply_news"[^>]*>(.*?)(?:<span\s+style="[^"]*color:\s*153|<span\s+style="[^"]*color:\s*\(153)',
        html,
        re.DOTALL,
    )
    inner_html = apply_m.group(1) if apply_m else html

    title_m = re.search(r'title="([^"]*)"', inner_html)
    title = title_m.group(1) if title_m else ""

    if title:
        # 提取薪资
        sm = re.search(
            r"(\d+(?:\.\d+)?)\s*[-—–~至到]\s*(\d+(?:\.\d+)?)\s*([万千Kk])(?:\/月)?",
            title,
        )
        if sm:
            lo = float(sm.group(1))
            hi = float(sm.group(2))
            mult = 10000 if sm.group(3).lower() == "万" else 1000
            out["expected_salary_min"] = int(lo * mult)
            out["expected_salary_max"] = int(hi * mult)
            rest = title.replace(sm.group(0), "").strip()
            segs = rest.split()
            if segs:
                out["expected_location"] = segs[0]
            if len(segs) >= 2:
                out["expected_function"] = segs[1]
        else:
            segs = title.split()
            if segs:
                out["expected_location"] = segs[0]
            if len(segs) >= 2:
                out["expected_function"] = segs[1]

    # 距离
    dm = re.search(r"距离[:：]\s*(\d+(?:\.\d+)?)", html)
    if dm:
        out["distance_km"] = float(dm.group(1))

    return out


def _parse_work_history(html: str) -> list[dict]:
    """解析工作经历 list

    新版（2025+）：<span class="time"> 内含嵌套 <span>，日期格式 "2025.09-至今 (9个月)"
    需去 HTML 标签再正则提取日期
    """
    items = []
    work_blocks = re.findall(r'<li[^>]*class="work"[^>]*>(.*?)</li>', html, re.DOTALL)
    for blk in work_blocks:
        if "暂未填写" in blk:
            continue
        # 提取 time 段（time span 到 work_content 之前的内容）
        tm_block = re.search(
            r'class="time"[^>]*>(.*?)<span[^>]*class="work_content"',
            blk,
            re.DOTALL,
        )
        time_text = re.sub(r"<[^>]+>", "", tm_block.group(1)).strip() if tm_block else ""
        m_time = re.match(
            r"(\d{4}[.\-/]\d{1,2})\s*[-—–~至到]\s*(\d{4}[.\-/]\d{1,2}|至今|present|now)",
            time_text,
        )
        start = _norm_date(m_time.group(1)) if m_time else ""
        end = _norm_date(m_time.group(2)) if m_time else ""

        cm = re.search(r'<span class="company_name"[^>]*title="([^"]*)"', blk)
        if not cm:
            cm = re.search(r'<span class="company_name"[^>]*>([^<]+)</span>', blk)
        company = cm.group(1).strip() if cm else ""

        # 新版：position 在 job_name 的 title 属性里（"新媒体运营"）
        pt = re.search(r'<span class="job_name"[^>]*title="([^"]*)"', blk)
        if pt:
            position = pt.group(1).strip()
        else:
            jm = re.search(r'<span class="job_name"[^>]*>(.*?)</span>\s*</span>\s*</li>', blk, re.DOTALL)
            position = ""
            if jm:
                inner = jm.group(1)
                text_m = re.search(r'<span class="text"[^>]*>([^<]+)</span>', inner)
                position = (text_m.group(1) if text_m else re.sub(r"<[^>]+>", "", inner)).strip()

        items.append({"start": start, "end": end, "company": company, "position": position})
    return items


def _parse_education_history(html: str) -> list[dict]:
    """解析教育经历 list

    新版（2025+）：<span class="time"> 内含嵌套 <span>，日期格式 "2018.09-2022.06"
    需去 HTML 标签再正则提取
    """
    items = []
    edu_blocks = re.findall(r'<li[^>]*class="education"[^>]*>(.*?)</li>', html, re.DOTALL)
    for blk in edu_blocks:
        # 提取 time 段（time span 到 education_content 之前的内容）
        tm_block = re.search(
            r'class="time"[^>]*>(.*?)<span[^>]*class="education_content"',
            blk,
            re.DOTALL,
        )
        time_text = re.sub(r"<[^>]+>", "", tm_block.group(1)).strip() if tm_block else ""
        m_time = re.match(
            r"(\d{4}[.\-/]\d{1,2})\s*[-—–~至到]\s*(\d{4}[.\-/]\d{1,2}|至今|present|now)",
            time_text,
        )
        start = _norm_date(m_time.group(1)) if m_time else ""
        end = _norm_date(m_time.group(2)) if m_time else ""

        sm = re.search(r'<span class="school_name"[^>]*title="([^"]*)"', blk)
        if not sm:
            sm = re.search(r'<span class="school_name"[^>]*>([^<]+)</span>', blk)
        school = sm.group(1).strip() if sm else ""

        mm = re.search(r'<span class="major_name"[^>]*>(.*?)</span>', blk, re.DOTALL)
        major = ""
        if mm:
            inner = mm.group(1)
            text_m = re.search(r'<span class="text"[^>]*>([^<]+)</span>', inner)
            major = (text_m.group(1) if text_m else re.sub(r"<[^>]+>", "", inner)).strip()

        # 学历：直接找 title 属性含学历关键词的 span
        degree_m = re.search(
            r'<span[^>]*title="(本科|硕士|博士|大专|中专|高中|研究生)"',
            blk,
        )
        degree = degree_m.group(1) if degree_m else ""

        items.append({"start": start, "end": end, "school": school, "major": major, "degree": degree})
    return items


def _parse_name(html: str) -> str:
    """姓名"""
    m = re.search(r'<span class="name"[^>]*>([^<]+)</span>', html)
    if m:
        s = m.group(1).strip()
        return s.replace("*", "")
    return ""


def _parse_active(html: str) -> str:
    """活跃状态"""
    m = re.search(r'<span class="active"[^>]*>([^<]+)</span>', html)
    return m.group(1).strip() if m else ""


def _parse_tags(html: str) -> list[str]:
    """标签"""
    tags = []
    for tag_sel in TAG_SELECTORS:
        cls_attr = tag_sel.replace(".tag-list .tag", "tag-list")
        # 简化：直接抓 .tag-list .tag / .talent-tag / .behavior_label
        if "tag-list" in tag_sel:
            block_m = re.search(r'<div class="tag-list"[^>]*>(.*?)</div>', html, re.DOTALL)
            if block_m:
                for tm in re.finditer(r'<span class="tag"[^>]*>([^<]+)</span>', block_m.group(1)):
                    tags.append(tm.group(1).strip())
        elif "talent-tag" in tag_sel:
            for tm in re.finditer(r'class="talent-tag"[^>]*>([^<]+)<', html):
                tags.append(tm.group(1).strip())
        elif "behavior_label" in tag_sel:
            for tm in re.finditer(r'class="behavior_label"[^>]*>([^<]+)<', html):
                tags.append(tm.group(1).strip())
    return list(dict.fromkeys(tags))  # 去重保序


def _norm_date(s: str) -> str:
    s = s.strip()
    if "今" in s or s in ("present", "now"):
        return "至今"
    m = re.match(r"(\d{4})[.\-/年](\d{1,2})", s)
    if m:
        return f"{m.group(1)}-{int(m.group(2)):02d}"
    return s


def parse_card_html(html: str, vue_meta: Optional[dict] = None) -> Optional[dict]:
    """主入口：把卡片 HTML 解析为候选人 dict

    Args:
        html: 卡片 outerHTML
        vue_meta: 同时从 Vue 拿到的 {vue_userid, vue_accountid, vue_resume_name, vue_requestid, vue_fromModule, job_jobid, job_jobname}
    """
    html = _normalize_class_attr(html)  # 兼容新版 51job 属性顺序变化
    name = _parse_name(html)
    if not name:
        return None

    personal = _parse_personal_info(html)
    intent = _parse_intent(html)
    work = _parse_work_history(html)
    edu = _parse_education_history(html)
    tags = _parse_tags(html)
    active = _parse_active(html)

    # 电话获取状态
    phone_acquired = bool(re.search(r"已获取|已上传|已下载|电话已获取|实名认证", html))

    # 详情链接
    link_m = re.search(r'<a[^>]*href="([^"]*(?:resume|candidate)[^"]*)"', html)
    source_url = link_m.group(1) if link_m else None

    # fingerprint：姓名 + 工作起始年（detector.ts 用这个做去重 key）
    fingerprint = f"{name}__{work[0]['start'] if work else ''}"

    # recent_position：第一段工作经历职位
    recent_position = work[0]["position"] if work else None

    out = {
        "name": name,
        "age": personal.get("age"),
        "education": personal.get("education"),
        "years": personal.get("years"),
        "location": personal.get("location"),
        "active_status": active,
        "phone_acquired": phone_acquired,
        "source_url": source_url,
        "expected_location": intent.get("expected_location"),
        "expected_function": intent.get("expected_function"),
        "expected_salary_min": intent.get("expected_salary_min"),
        "expected_salary_max": intent.get("expected_salary_max"),
        "distance_km": intent.get("distance_km"),
        "work_history": work,
        "education_history": edu,
        "tags": tags,
        "fingerprint": fingerprint,
        "recent_position": recent_position,
        "source": "51job",
    }
    # Vue 元数据：真实 userid（detail URL 用）+ 富字段
    if vue_meta:
        out["userid"] = vue_meta.get("vue_userid") or ""
        out["accountid"] = vue_meta.get("vue_accountid") or ""
        out["requestid"] = vue_meta.get("vue_requestid") or ""
        out["from_module"] = vue_meta.get("vue_fromModule") or ""
        out["job_id"] = vue_meta.get("job_jobid") or ""
        out["job_name_51job"] = vue_meta.get("job_jobname") or ""
        # 富字段（优先用 Vue 数据，覆盖 DOM 解析的兜底值）
        sv = (vue_meta.get("vue_sex_value") or "").strip()
        if sv in ("男", "女"):
            out["sex"] = sv
        else:
            sex_raw = (vue_meta.get("vue_sex") or "").strip()
            if sex_raw == "0" or sex_raw == "男":
                out["sex"] = "男"
            elif sex_raw == "1" or sex_raw == "女":
                out["sex"] = "女"
        if vue_meta.get("vue_age"):
            try:
                out["age"] = int(vue_meta["vue_age"])
            except (ValueError, TypeError):
                pass
        if vue_meta.get("vue_top_school"):
            out["top_school"] = vue_meta["vue_top_school"]
        if vue_meta.get("vue_top_major"):
            out["top_major"] = vue_meta["vue_top_major"]
        if vue_meta.get("vue_top_degree"):
            out["top_degree"] = vue_meta["vue_top_degree"]
        if vue_meta.get("vue_recent_company"):
            out["vue_recent_company"] = vue_meta["vue_recent_company"]
        if vue_meta.get("vue_recent_position"):
            out["vue_recent_position"] = vue_meta["vue_recent_position"]
        if vue_meta.get("vue_industry"):
            out["industry"] = vue_meta["vue_industry"]
        if vue_meta.get("vue_work_distance"):
            try:
                wd = float(re.sub(r"[^\d.]", "", str(vue_meta["vue_work_distance"])))
                if wd > 0 and not out.get("distance_km"):
                    out["distance_km"] = wd
            except Exception:
                pass
        if vue_meta.get("vue_expect_salary"):
            out["vue_expect_salary"] = vue_meta["vue_expect_salary"]
        if vue_meta.get("vue_expect_area"):
            out["vue_expect_area"] = vue_meta["vue_expect_area"]
        labels = vue_meta.get("vue_label_list") or []
        if labels:
            out["label_list"] = labels
        if vue_meta.get("vue_highlight"):
            out["highlight"] = vue_meta["vue_highlight"]
        if vue_meta.get("vue_resume_slicing"):
            out["resume_slicing"] = vue_meta["vue_resume_slicing"]
        if vue_meta.get("vue_work_years") and not out.get("years"):
            try:
                out["years"] = int(re.sub(r"[^\d]", "", str(vue_meta["vue_work_years"])) or 0) or None
            except Exception:
                pass
    return out


def has_excluded_tag(candidate: dict, exclude_tags: list[str]) -> bool:
    """是否命中排除标签（已看/已获取电话/已投递 等）"""
    for tag in candidate.get("tags", []):
        if any(ex in tag for ex in exclude_tags):
            return True
    return False


# ============ 抓取主流程 ============

async def scrape_position(
    page: Page,
    position: str,
    jd_keywords: list[str],
    target_count: int = 500,
    max_no_progress_rounds: int = 3,
    exclude_tags: Optional[list[str]] = None,
    position_51job: str | None = None,
    max_age: int | None = None,
    exclude_userids: Optional[set[str]] = None,
) -> list[dict]:
    """抓一个岗位的候选人列表（带标签过滤）

    机制：51job ehire 是 Vue 虚拟滚动列表，每滚一次 .main_container.eh-talent-search 加载 50 条到
    vm.$data.itemsForShow。本函数循环滚动直到 itemsForShow 长度满足目标，再一次性从 Vue 全量提取。
    DOM 永远只渲染可视的 ~28 张卡片，所以不能依赖 find_cards。

    硬过滤下沉：max_age（年龄>=该值剔除）和 exclude_userids（已打招呼/已沟通的 userid 集合）
    在抓取阶段就执行，target_count 是"已剔除硬条件后"的目标数。
    """
    exclude_tags = exclude_tags or EXCLUDE_TAGS_DEFAULT
    exclude_userids = exclude_userids or set()

    await apply_filters(page, position, jd_keywords, position_51job)

    # 严格策略：active_type_code=0 会被剔除（实测约 77%），缓冲倍数需要按剔除率反推
    # 目标 30 → 300+，目标 300 → 3000+；max_rounds 上调到 80 兜底
    scrape_buffer = max(target_count * 6, target_count + 200)

    no_progress = 0
    last_len = 0
    rounds = 0
    captcha_waits = 0
    max_rounds = 80  # 安全上限：80 次滚动 ≈ 4000 条
    max_captcha_waits = 6  # 验证码最多等 6×10s = 60s

    # 把"过滤 + 提取"封装成 extract()，方便先滚动到缓冲后做第一次过滤，
    # 不够目标再继续滚动 + 重提取（避免一次性滚到顶但还是不够）
    seen: set[str] = set()
    results: list[dict] = []
    filtered_excluded = 0
    filtered_invalid = 0
    filtered_inactive = 0
    filtered_no_active_data = 0  # active_type_code=0 / 空：51job 平台未返回活跃数据
    filtered_age = 0  # 年龄 >= max_age 剔除
    filtered_contacted = 0  # 已打招呼/已沟通剔除
    active_kept_counter: dict[str, int] = {}
    active_dropped_counter: dict[str, int] = {}

    async def extract_from_current_vue():
        nonlocal filtered_excluded, filtered_invalid, filtered_inactive, filtered_no_active_data, filtered_age, filtered_contacted
        items, select_job = await get_all_items_from_vue(page)
        log.info(f"[{position}] Vue itemsForShow 共 {len(items)} 条，selectJob={select_job}")
        for it in items:
            if len(results) >= target_count:
                break
            c = vue_item_to_candidate(it, select_job)
            uid = str(c.get("userid") or "").strip()
            if not uid or not str(c.get("name") or "").strip():
                filtered_invalid += 1
                continue
            dedup_key = c.get("userid") or c.get("fingerprint")
            if not dedup_key or dedup_key in seen:
                continue
            # 硬过滤：已打招呼/已沟通的 userid 跳过
            if uid in exclude_userids:
                filtered_contacted += 1
                continue
            # 硬过滤：年龄 >= max_age 跳过（age 为 None 时保留，避免误杀缺数据样本）
            if max_age is not None and isinstance(c.get("age"), int) and c["age"] >= max_age:
                filtered_age += 1
                continue
            # 严格策略：51job 没返回活跃文案（code=0 或 active_type 为空）直接剔除
            active_text = c.get("active_status") or ""
            active_code = (c.get("active_type_code") or "").strip()
            if not active_text or active_code in ("", "0"):
                filtered_no_active_data += 1
                continue
            # 文案非空：还要确认确实在一个月内
            if not active_within_one_month(active_text):
                filtered_inactive += 1
                active_dropped_counter[active_text] = active_dropped_counter.get(active_text, 0) + 1
                continue
            if has_excluded_tag(c, exclude_tags):
                filtered_excluded += 1
                continue
            seen.add(dedup_key)
            results.append(c)
            active_kept_counter[active_text] = active_kept_counter.get(active_text, 0) + 1

    while rounds < max_rounds:
        # 验证码检测
        if await has_captcha(page):
            captcha_waits += 1
            log.warning(f"⚠️ 检测到验证码（第 {captcha_waits}/{max_captcha_waits} 次），等待用户处理...")
            if captcha_waits >= max_captcha_waits:
                log.error(f"[{position}] 验证码等待超过 {max_captcha_waits} 次，跳过该岗位")
                break
            await asyncio.sleep(10)
            continue
        captcha_waits = 0

        before, after = await scroll_load_more(page, wait_sec=1.5)
        rounds += 1
        log.info(f"[{position}] 滚动 #{rounds}: itemsForShow {before} → {after}")

        if after >= scrape_buffer:
            log.info(f"[{position}] 已加载足够缓冲 {after} >= {scrape_buffer}，停止滚动")
            break

        if after == last_len:
            no_progress += 1
            if no_progress >= max_no_progress_rounds:
                log.info(f"[{position}] 连续 {max_no_progress_rounds} 轮无新数据，停止滚动")
                break
        else:
            no_progress = 0
            last_len = after

        await random_delay(page)

    # 第一次提取（基于当前 itemsForShow）
    await extract_from_current_vue()
    log.info(f"[{position}] 首轮提取后保留 {len(results)} / 目标 {target_count}")

    # 不够目标 → 继续滚动 + 重提取，直到达标或无新数据
    extra_rounds = 0
    no_progress_extra = 0
    max_extra_rounds = 60  # 兜底上限，避免极端情况下死循环
    last_total = await page.evaluate(
        "() => { const r=document.querySelector('.talent-search-container'); "
        "return r && r.__vue__ && r.__vue__.$data ? (r.__vue__.$data.itemsForShow||[]).length : 0; }"
    )
    while len(results) < target_count and extra_rounds < max_extra_rounds:
        if await has_captcha(page):
            log.warning(f"⚠️ 补抓阶段遇到验证码，等待...")
            await asyncio.sleep(10)
            continue
        before2, after2 = await scroll_load_more(page, wait_sec=1.5)
        extra_rounds += 1
        log.info(f"[{position}] 补抓滚动 #{extra_rounds}: itemsForShow {before2} → {after2}, 已保留 {len(results)}/{target_count}")
        if after2 == last_total:
            no_progress_extra += 1
            if no_progress_extra >= max_no_progress_rounds:
                log.info(f"[{position}] 补抓阶段连续 {max_no_progress_rounds} 轮无新数据，无法达标，提前退出")
                break
        else:
            no_progress_extra = 0
            last_total = after2
            await extract_from_current_vue()
        await random_delay(page)

    log.info(
        f"[{position}] 转换完成：保留 {len(results)} / 目标 {target_count}"
        f"（无效 {filtered_invalid}，排除标签 {filtered_excluded}，"
        f"无活跃数据 {filtered_no_active_data}，一月外 {filtered_inactive}，"
        f"年龄超限 {filtered_age}，已打招呼 {filtered_contacted}）"
    )
    # 活跃度命中率诊断 log
    kept_total = sum(active_kept_counter.values())
    dropped_total = sum(active_dropped_counter.values())
    total_judged = kept_total + dropped_total + filtered_no_active_data
    if total_judged:
        labeled_n = kept_total
        log.info(
            f"[{position}] 活跃度分布: 入选 {kept_total}，无活跃数据剔除 {filtered_no_active_data}，"
            f"一月外剔除 {dropped_total}，有效文案 {labeled_n}/{total_judged} = {labeled_n / total_judged:.1%}"
        )
        if active_kept_counter:
            top_kept = sorted(active_kept_counter.items(), key=lambda x: -x[1])[:8]
            log.info(f"[{position}] 保留侧 Top: " + ", ".join(f"{t}×{n}" for t, n in top_kept))
        if active_dropped_counter:
            top_dropped = sorted(active_dropped_counter.items(), key=lambda x: -x[1])[:8]
            log.info(f"[{position}] 剔除侧 Top: " + ", ".join(f"{t}×{n}" for t, n in top_dropped))

    # 把活跃文案诊断挂到模块级，供 step1 跨岗位汇总
    _LAST_ACTIVE_STATS[position] = {
        "kept_counter": dict(active_kept_counter),
        "dropped_counter": dict(active_dropped_counter),
        "kept_total": kept_total,
        "dropped_total": dropped_total,
        "filtered_inactive": filtered_inactive,
        "filtered_no_active_data": filtered_no_active_data,
    }
    return results


if __name__ == "__main__":
    # 自检：用一段固定 HTML 测试 parse_card_html
    sample_html = """
    <div class="item resume-card">
      <div class="card">
        <div class="expect">
          <div class="apply_news" title="武汉 国内电商运营 7-8千/月">
            <span>求职意向：武汉</span>
            <span>国内电商运营</span>
            <span>7-8千/月</span>
          </div>
          <span>（距离:16.5公里）</span>
        </div>
        <div class="userinfo">
          <div class="user">
            <div class="info">
              <div class="firstline">
                <span class="name">许亮</span>
                <span class="active">刚刚活跃</span>
              </div>
              <div title="36岁 | 14年 | 大专 | 武汉-江夏区">
                <span>36岁</span><span>14年</span><span>大专</span>
                <span class="address">武汉-江夏区</span>
              </div>
            </div>
          </div>
        </div>
        <div class="userexperience">
          <ul>
            <li class="work">
              <span class="time">2025.12-2026.02 (2个月)</span>
              <span class="work_content">
                <span class="company_name">湖北神地汇丰科技</span>
                <span class="job_name">电商运营</span>
              </span>
            </li>
            <li class="education">
              <span class="time">2008.09-2011.07</span>
              <span class="education_content">
                <span class="school_name">华中师范大学</span>
                <span class="major_name">电子商务</span>
                <span>大专</span>
              </span>
            </li>
          </ul>
        </div>
      </div>
    </div>
    """
    c = parse_card_html(sample_html)
    assert c and c["name"] == "许亮"
    assert c["age"] == 36
    assert c["years"] == 14
    assert c["education"] == "大专"
    assert c["location"] == "武汉-江夏区"
    assert c["expected_salary_min"] == 7000
    assert c["expected_salary_max"] == 8000
    assert c["distance_km"] == 16.5
    assert len(c["work_history"]) == 1
    assert c["work_history"][0]["position"] == "电商运营"
    print("scraper.parse_card_html ok →", c["name"], c["years"], "年", c["education"])