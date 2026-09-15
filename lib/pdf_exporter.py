"""PDF 导出器：Playwright 浏览器 → D:\\简历信息\\{userid}.pdf"""
import asyncio
import sys
from pathlib import Path
from typing import Optional

# Bootstrap: 让 `python lib/pdf_exporter.py` 也能找到 lib 包
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from playwright.async_api import Page

from lib.config_loader import load_config
from lib.logger import setup_logger

log = setup_logger()


def get_pdf_dir() -> Path:
    cfg = load_config()
    p = Path(cfg.get("pipeline", {}).get("pdf_local_dir", r"D:\简历信息"))
    p.mkdir(parents=True, exist_ok=True)
    return p


async def export_pdf(
    page: Page,
    userid: str,
    job_id: str = "",
    request_id: str = "",
    from_module: str = "foundTalentSerachCommon",
    pdf_dir: Optional[str | Path] = None,
    fallback_search: bool = False,
) -> Optional[str]:
    """导出单份简历 PDF（基于 51job v3 detail URL）

    URL 模板：
        https://ehire.51job.com/Revision/talent/resume/detail?
            resumeId={userid}&jobId={job_id}&requestId={request_id}&fromModule={from_module}

    Args:
        page: 已登录的 Playwright page
        userid: 51job resumeId（itemsForShow.userid）
        job_id: 当前 jobId（用于解锁简历）
        request_id: 搜索 requestId（用于上下文）
        from_module: 来源模块标识

    Returns:
        写入的本地路径，失败返回 None
    """
    pdf_dir = Path(pdf_dir or get_pdf_dir())
    pdf_dir.mkdir(parents=True, exist_ok=True)
    out_path = pdf_dir / f"{userid}.pdf"

    # 已存在且非登录页假 PDF（4195K-4199K 是登录页固定大小）
    if out_path.exists() and out_path.stat().st_size > 1024:
        sz = out_path.stat().st_size
        if 4195000 <= sz <= 4199000:
            log.warning(f"♻️  发现登录页假 PDF（{sz}B），重新下载: {out_path.name}")
            try:
                out_path.unlink()
            except Exception:
                pass
        else:
            log.info(f"⏭️  已存在: {out_path.name}")
            return str(out_path)

    # 构造 detail URL
    params = [f"resumeId={userid}"]
    if job_id:
        params.append(f"jobId={job_id}")
        params.append(f"recommendJobId={job_id}")
    if request_id:
        params.append(f"requestId={request_id}")
    params.append(f"fromModule={from_module}")
    detail_url = "https://ehire.51job.com/Revision/talent/resume/detail?" + "&".join(params)

    success = await _try_export(page, detail_url, out_path)
    if success:
        log.info(f"✅ PDF 已导出: {out_path.name}")
        return str(out_path)
    log.error(f"❌ PDF 导出失败: {userid}")
    return None


async def _try_export(page: Page, url: str, out_path: Path) -> bool:
    try:
        await page.goto(url, wait_until="domcontentloaded", timeout=30000)
        await asyncio.sleep(3)
        # 登录态检测：URL 跳到登录页 → 立刻终止整个批次
        cur = page.url
        if "/Revision/login" in cur or "/login" in cur.lower():
            log.error(f"⛔ 登录态失效，跳转到登录页 {cur}；请重跑 lib.login")
            raise RuntimeError("LOGIN_EXPIRED")
        # 等待简历内容加载（v3 用的是 .resume-detail-page 或 [class*='resume_detail']）
        try:
            await page.wait_for_selector(
                ".resume-detail-page, [class*='resume_detail'], [class*='resume-detail'], .resume-content",
                timeout=15000,
            )
        except Exception:
            log.debug("简历详情选择器超时，继续尝试导出")
        await asyncio.sleep(2)
        return await _export_current_page(page, out_path)
    except RuntimeError:
        raise
    except Exception as e:
        log.warning(f"详情页加载失败 ({url[:80]}...): {e}")
        return False


async def _export_current_page(page: Page, out_path: Path) -> bool:
    """对当前页面执行 PDF 导出"""
    try:
        await page.emulate_media(media="print")
        await page.pdf(
            path=str(out_path),
            format="A4",
            margin={"top": "10mm", "bottom": "10mm", "left": "10mm", "right": "10mm"},
            print_background=True,
        )
        if not (out_path.exists() and out_path.stat().st_size > 1024):
            return False
        # 二次校验：登录页固定 ~4196720 字节
        sz = out_path.stat().st_size
        if 4195000 <= sz <= 4199000:
            log.error(f"⛔ 导出后大小 {sz}B 命中登录页范围，删除并报错")
            try:
                out_path.unlink()
            except Exception:
                pass
            raise RuntimeError("LOGIN_EXPIRED")
        return True
    except RuntimeError:
        raise
    except Exception as e:
        log.warning(f"PDF 生成失败: {e}")
        return False


async def export_batch(
    page: Page,
    tasks: list[dict],
    concurrency: int = 5,
    pdf_dir: Optional[str | Path] = None,
) -> dict[str, Optional[str]]:
    """串行批量导出（共享同一 page，不能并发）

    Args:
        tasks: list of {userid, job_id, request_id, from_module}

    Returns:
        {userid: 路径 or None}
    """
    # 同一个 page 不能并发 goto，串行处理
    out: dict[str, Optional[str]] = {}
    for t in tasks:
        uid = t.get("userid", "")
        if not uid:
            continue
        try:
            path = await export_pdf(
                page,
                userid=uid,
                job_id=t.get("job_id", ""),
                request_id=t.get("request_id", ""),
                from_module=t.get("from_module") or "foundTalentSerachCommon",
                pdf_dir=pdf_dir,
            )
        except RuntimeError as e:
            if str(e) == "LOGIN_EXPIRED":
                log.error("登录态已失效，立刻中止 export_batch；请先 `python -m lib.login` 重新登录后再跑 step3")
                out[uid] = None
                break
            raise
        out[uid] = path
        # 节流避免触发反爬
        await asyncio.sleep(1.5)
    return out


if __name__ == "__main__":
    # 自检：检查 pdf_dir 可写
    p = get_pdf_dir()
    print(f"PDF 输出目录: {p}")
    assert p.exists() and p.is_dir()
    print("pdf_exporter.py ok")