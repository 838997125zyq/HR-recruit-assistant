# 简历智能爬取与筛选系统

> 51job → 5维评分 → 钉钉 AI 表格 — 端到端自动化管道

## 项目状态

- ✅ Stage 0：脚手架 + DDL + 工具库（已完成）
- ⏳ Stage 1-6：待 51job 登录 + 用户补齐云服务器/钉钉凭据

## 文件结构

```
D:\resume-crawler\
├── main.py                      # 主入口（一键跑完 Step 1-5）
├── step1_scrape_candidates.py   # 51job 抓取
├── step2_score_candidates.py    # 5维评分 + 去重 + LLM 评语
├── step3_download_pdfs.py       # 下载 PDF 到 D:\简历信息\
├── step4_upload_pdfs.py         # SFTP 上传到云服务器
├── step5_publish_to_dingtalk.py # 写库 + 推钉钉 AI 表格
├── lib/
│   ├── config_loader.py         # 配置加载（合并 yaml + .env）
│   ├── logger.py                # loguru 双写
│   ├── db.py                    # MySQL + DDL（init_schema）
│   ├── login.py                 # 51job 登录（含验证码人工）
│   ├── scraper.py               # 51job 列表抓取（移植 detector.ts）
│   ├── normalizer.py            # 字段归一化
│   ├── scorer.py                # 5 维评分
│   ├── deduplicator.py          # userid 去重 + 补员
│   ├── llm_client.py            # 钉钉AI 评语生成
│   ├── pdf_exporter.py          # Playwright page.pdf()
│   ├── sftp_client.py           # paramiko SFTP
│   ├── dingtalk_client.py       # 钉钉 OpenAPI + DWS cli 调用
│   └── login.py
├── config/
│   ├── config.yaml              # 主配置
│   ├── 51job_account.yaml       # 51job 手机号
│   └── .env                     # SFTP/钉钉凭据（不入 git）
├── output/pipeline/             # 各 step 的 JSON 输出
├── tests/                       # 单测 + E2E
└── storage_state.json           # 51job 登录态（不入 git）
```

## 快速开始

### 1. 安装依赖

```bash
pip install -r requirements.txt
python -m playwright install chromium
```

### 2. 准备配置与凭据

```bash
# Windows 用 copy，macOS/Linux 用 cp
copy config\config.example.yaml config\config.yaml
copy config\.env.example config\.env
```

编辑 `config/.env` 填入真实凭据：
```bash
SFTP_PASSWORD=                     # 云服务器 SSH/MySQL 密码
DINGTALK_BASE_ID=                  # 待用户补
DINGTALK_TABLE_ID=                 # 待用户补
DINGTALK_APP_KEY=                  # 待用户补
DINGTALK_APP_SECRET=               # 待用户补
DINGTALK_AI_KEY=                   # 待用户补
```

### 3. 初始化 MySQL 表

```bash
python -c "from lib.db import init_schema; init_schema()"
```

会自动执行：
- 清理历史重复 userid
- 添加 `uniq_userid` 唯一索引
- 新增 `resume_remote_path` / `dingtalk_record_id` / `dingtalk_status` 3 个字段

### 4. 登录 51job（生成 storage_state.json）

```bash
python lib/login.py
# 浏览器打开 → 输入手机号 → 点获取验证码 → 控制台输入验证码 → 自动保存 storage_state
```

### 5. 跑全流程

```bash
# 全月份：6 岗位各抓 500 → 筛 50 → 下载 PDF → 上传 → 推钉钉
python main.py

# 单岗位调试
python main.py --position "运营经理" --scrape 20 --select 5

# 只跑某一步
python step2_score_candidates.py --date 2026-06-15
```

## 5 维评分规则

| 维度 | 满分 | 规则 |
|------|------|------|
| 工作经验 | 25 | ≥min 经验=25 / 1-2年=15 / <1年=8 |
| 学历 | 15 | 博士/硕士=15 / 本科=12 / 大专=8 / 中专=5 / 高中=3 |
| 技能匹配 | 25 | JD 关键词 vs recent_position 重合度 × 25 |
| 薪资期望 | 20 | 落在 [6000, 15000]=20 / 偏离 20%=14 / 偏离 50%=6 |
| 距离 | 15 | <2km=15 / 2-10km=15→10 / 10-20=10→5 / 20-40=5→1 / >40=0 |

## 异常处理

| 异常 | 处理 |
|------|------|
| 51job 验证码 | 控制台 `log.warning("⚠️ 验证码...")`，自动每 10s 复检 |
| 登录过期 | `storage_state.json` 失效 → 重新跑 `python lib/login.py` |
| SSH 失败 | `config/.env` 的 `SFTP_PASSWORD` 错误 → 联系云服务器管理员 |
| DWS cli 缺失 | 自动降级到钉钉 OpenAPI（`lib/dingtalk_client.py`） |
| LLM 评语失败 | 模板兜底："X年Y学历经验，曾任Z，距公司W km" |
| userid 冲突 | `deduplicator.py` 保留评分最高岗位 |

## 测试

```bash
python -X utf8 tests/test_normalizer.py
python -X utf8 tests/test_scorer.py
python -X utf8 tests/test_deduplicator.py
```

## 阶段依赖

| 阶段 | 依赖 |
|------|------|
| 1-3 | 51job 登录态（`storage_state.json`）|
| 4 | 云服务器 SSH 密码登录已开启 + `SFTP_PASSWORD` 已配 |
| 5 | `DINGTALK_BASE_ID` / `DINGTALK_TABLE_ID` / `DINGTALK_APP_KEY` / `DINGTALK_APP_SECRET` 已配 |

## 已知风险

- 51job 改版 → 选择器会失效；先看 `lib/scraper.py` 顶部 DOM 注释，再调整 `CARD_SELECTORS` / `NAME_SELECTORS`
- 钉钉 OpenAPI 限流 → 429 时自动退避
- 云服务器 `/data/resumes` 已存在但与新文件冲突 → `sftp_client.py` 按 size 比对跳过
