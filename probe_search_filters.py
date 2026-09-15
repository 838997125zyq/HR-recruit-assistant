"""探测 51job ehire 人才搜索页的筛选表单 DOM 结构

重点找出「岗位/职位」选择器的真实元素，以便在 step6 搜 userid 之前先选对岗位。

用法：
    python probe_search_filters.py

浏览器打开后会自动 dump 搜索页所有 el-select / el-cascader / el-tree 等相关组件，
输出到 D:\简历信息\_probe_search_filters.json
"""
import asyncio
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from lib.config_loader import load_config
from lib.login import new_logged_in_context
from lib.logger import setup_logger

log = setup_logger()

PROBE_OUT = Path(r"D:\简历信息\_probe_search_filters.json")


async def main():
    cfg = load_config()
    browser, context, page, pw = await new_logged_in_context()

    try:
        await page.goto(
            "https://ehire.51job.com/Revision/talent/search",
            wait_until="domcontentloaded",
            timeout=30000,
        )
        await asyncio.sleep(4)

        if "/Revision/login" in page.url:
            raise RuntimeError("登录态过期，请先续期")

        dump = await page.evaluate(
            """
            () => {
                const out = {
                    url: location.href,
                    title: document.title,
                    selects: [],
                    cascaders: [],
                    tree_selects: [],
                    all_inputs: [],
                    search_buttons: [],
                    filter_labels: [],
                    // 整个搜索表单区域的 HTML 快照（前 5000 字符）
                    form_html: '',
                };

                // 1. 所有 el-select
                document.querySelectorAll('.el-select').forEach((el, idx) => {
                    const input = el.querySelector('.el-input__inner');
                    out.selects.push({
                        idx,
                        placeholder: input ? (input.getAttribute('placeholder') || '') : '',
                        value: input ? input.value : '',
                        label: input ? input.getAttribute('aria-label') : '',
                        visible: el.offsetParent !== null,
                        rect: el.getBoundingClientRect(),
                    });
                });

                // 2. 所有 el-cascader
                document.querySelectorAll('.el-cascader').forEach((el, idx) => {
                    const input = el.querySelector('.el-input__inner');
                    out.cascaders.push({
                        idx,
                        placeholder: input ? (input.getAttribute('placeholder') || '') : '',
                        value: input ? input.value : '',
                        visible: el.offsetParent !== null,
                    });
                });

                // 3. 所有 el-tree / el-tree-select
                document.querySelectorAll('[class*="el-tree"]').forEach((el, idx) => {
                    out.tree_selects.push({
                        idx,
                        cls: (el.className || '').slice(0, 100),
                        id: el.id || '',
                        visible: el.offsetParent !== null,
                    });
                });

                // 4. 所有 input.el-input__inner
                document.querySelectorAll('input.el-input__inner').forEach((el, idx) => {
                    out.all_inputs.push({
                        idx,
                        placeholder: (el.getAttribute('placeholder') || ''),
                        value: el.value,
                        type: el.type,
                        visible: el.offsetParent !== null,
                    });
                });

                // 5. 所有搜索按钮
                document.querySelectorAll('button').forEach((el, idx) => {
                    const text = (el.innerText || '').trim();
                    if (text.includes('搜索')) {
                        out.search_buttons.push({ idx, text, cls: (el.className || '').slice(0, 100) });
                    }
                });

                // 6. 找 label/span 包含"岗位""职位"字样的
                document.querySelectorAll('label, span, div').forEach((el, idx) => {
                    const text = (el.innerText || '').trim();
                    if ((text.includes('岗位') || text.includes('职位')) && text.length < 20) {
                        out.filter_labels.push({
                            idx,
                            tag: el.tagName.toLowerCase(),
                            text,
                            cls: (el.className || '').slice(0, 80),
                            rect: el.getBoundingClientRect(),
                        });
                    }
                });

                // 7. Vue 数据：看看有没有职位相关的 data
                const tsc = document.querySelector('.talent-search-container');
                const vm = tsc && tsc.__vue__;
                if (vm && vm.$data) {
                    const d = vm.$data;
                    out.vue_data_keys = Object.keys(d);
                    // selectJob 或类似的当前选中职位
                    if (d.selectJob) {
                        out.selectJob = JSON.stringify(d.selectJob).slice(0, 500);
                    }
                    // 尝试找职位列表
                    const posKeys = Object.keys(d).filter(k =>
                        /job|position|post|职|岗/.test(k)
                    );
                    out.position_related_data = {};
                    posKeys.forEach(k => {
                        out.position_related_data[k] = JSON.stringify(d[k]).slice(0, 300);
                    });
                }

                // 8. 表单区域整体结构
                const form = document.querySelector('.search-form, .talent-search-filter, [class*="search"]');
                if (form) {
                    out.form_html = form.outerHTML.slice(0, 5000);
                } else {
                    out.form_html = document.body.innerHTML.slice(0, 5000);
                }

                return out;
            }
            """
        )

        PROBE_OUT.parent.mkdir(parents=True, exist_ok=True)
        with open(PROBE_OUT, "w", encoding="utf-8") as f:
            json.dump(dump, f, ensure_ascii=False, indent=2)

        log.info(f"✅ 已 dump 到 {PROBE_OUT}")
        log.info(f"\n=== 筛选器概览 ===")
        log.info(f"el-select 数量: {len(dump['selects'])}")
        for s in dump['selects']:
            log.info(f"  [{s['idx']}] placeholder='{s['placeholder']}' value='{s['value']}' visible={s['visible']}")
        log.info(f"\nel-cascader 数量: {len(dump['cascaders'])}")
        for c in dump['cascaders']:
            log.info(f"  [{c['idx']}] placeholder='{c['placeholder']}' value='{c['value']}' visible={c['visible']}")
        log.info(f"\n所有 input 数量: {len(dump['all_inputs'])}")
        for inp in dump['all_inputs']:
            log.info(f"  [{inp['idx']}] placeholder='{inp['placeholder']}' value='{inp['value']}' visible={inp['visible']}")
        log.info(f"\n岗位/职位标签:")
        for lb in dump['filter_labels']:
            log.info(f"  [{lb['idx']}] <{lb['tag']}> '{lb['text']}'")
        log.info(f"\n搜索按钮: {dump['search_buttons']}")
        if dump.get('vue_data_keys'):
            log.info(f"\nVue data keys: {dump['vue_data_keys']}")
        if dump.get('selectJob'):
            log.info(f"\nselectJob: {dump['selectJob']}")
        if dump.get('position_related_data'):
            for k, v in dump['position_related_data'].items():
                log.info(f"  {k}: {v}")

        log.warning("\n⚠️ 浏览器保持打开 120 秒，请手动观察页面上岗位筛选器的位置和交互方式")
        log.warning("   特别是：岗位筛选是下拉单选？还是级联选择器（先选大类再选小类）？")
        log.warning("   然后检查 D:\\简历信息\\_probe_search_filters.json 的完整内容")
        await asyncio.sleep(120)

    finally:
        await browser.close()
        await pw.stop()


if __name__ == "__main__":
    asyncio.run(main())