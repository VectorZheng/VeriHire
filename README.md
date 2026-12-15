# VeriHire（明鉴智聘）：企业级 AI 简历核验与入职能力评估工作台

<p align="center">
  <img src="https://img.shields.io/badge/Python-3.12-blue.svg" alt="Python 3.12">
  <img src="https://img.shields.io/badge/FastAPI-ASGI-green.svg" alt="FastAPI">
  <img src="https://img.shields.io/badge/MCP-1.30.0-purple.svg" alt="MCP 1.30.0">
  <img src="https://img.shields.io/badge/Huawei%20Cloud-AgentArts%20Ready-orange.svg" alt="Huawei Cloud AgentArts Ready">
  <img src="https://img.shields.io/badge/Browser%20Extension-MV3-teal.svg" alt="Chrome/Edge MV3">
  <img src="https://img.shields.io/badge/License-Apache%202.0-yellow.svg" alt="License Apache 2.0">
</p>

## 项目简介

**VeriHire（明鉴智聘）** 是一套面向企业 HR 与业务面试官的「证据可回溯、人工可控」AI 招聘核验与入职能力补强系统（华为 ICT 大赛创新赛作品）。系统以 **「拒绝黑盒评分、拒绝自动淘汰、每一条结论必有原文出处」** 为核心红线，整合了简历多格式解析（含 MinerU OCR 扫描件/图片支持）、招聘网站浏览器预筛插件、确定性会商与盖章防幻觉机制、岗位外额外优势识别、入职 30 天学习计划草稿，以及面向华为云 AgentArts 的双向接入与 5 工具只读 MCP Server。

### 代码导读

如果你的目标是从零吃透当前实现、快速进入可改代码或评审状态，建议先看：

- [AgentArts 部署与接入方案](docs/agentarts-deployment.md)
- [AgentArts 设计方案与架构文档](submission/AgentArts设计方案与架构文档.md)
- [浏览器预筛插件使用说明](browser-extension/README.md)
- [作品 Demo 视频拍摄与录屏脚本](submission/作品Demo视频拍摄与录屏脚本.md)

说明：

- README 更适合建立系统概念大图与快速上手。
- 如果 README 与当前代码实现有冲突，请以 `app/` 源码与 `tests/` 测试用例为准。

### 核心能力

- **证据可回溯事实核查（T1）**：严格区分简历「自称」与项目/周报/证书「证据」，所有判定绑定原句并生成针对性面试追问，不把夸大描述写成已具备。
- **多格式简历与 MinerU OCR 解析**：原生解析 `.pdf` / `.docx` / `.txt` / `.md`，对扫描件 PDF 与图片简历（`.png` / `.jpg` / `.jpeg` / `.webp`）支持调用远程 MinerU HTTP API 或本地 MinerU CLI，未配置时平滑降级。
- **结构化个人档案、在线文档与批量 Excel 台账**：自动抽取第一/第二学历、院校 985/211 标签、专业与面试阶段/时间；支持公开在线文档链接抓取（含 SSRF 校验）、面试官一手面试记录表自动回填、500 行内 Excel/CSV 批量建档，以及双 Sheet 标准 `.xlsx` 一键导出。
- **客观生源与进度占比统计**：院校和最高学历用饼图，当前阶段用柱状图。985/211 合计、研究生合计与已通过面试人数单列，不重复计入图形。支持按岗位筛选，不参与打分或排序。
- **招聘网站浏览器预筛插件（Chrome/Edge MV3）**：在主流招聘网站列表页对照企业岗位要求，对高匹配候选人绿色高亮、待核实候选人蓝色标注、明显不匹配简历执行**可一键展开的视觉折叠**（绝不自动点拒绝/淘汰）。
- **岗位外额外优势识别**：自动发掘候选人简历中超出当前岗位清单的亮点（如架构重构、开源、量化工程产出、额外技术栈），由人工按需勾选纳入归档，不计分不排序。
- **确定性会商与防幻觉盖章**：多角色主张分析与不调模型的规则盖章解耦，自动拦截伪造原句或原文错配主张，保证相同输入输出完全一致。
- **华为云 AgentArts 双向集成**：既提供符合 Streamable HTTP 规范的 5 工具只读 MCP Server（带 `/health` 探针与 Bearer 鉴权）供云端编排调用，也支持工作台按需接入云端 AgentArts 工作流并在异常时安全降级至本地引擎。
- **零评分零淘汰合规守门**：全链路内置 `assert_no_automation_signals` 合规校验，覆盖输入、中间状态与输出，所有推进、录用与入职学习计划均由人工确认并审计留痕。

---

## 系统架构

```text
┌────────────────────────────────────┐        ┌─────────────────────────────────────────┐
│  Chrome / Edge 招聘网站预筛插件     │        │        HR 实战单屏工作台 & 官网          │
│  (Manifest V3 · 视觉折叠/高亮)      │        │  / (产品首页) · /workspace · /extension-demo │
└─────────────────┬──────────────────┘        └────────────────────┬────────────────────┘
                  │ POST /api/v1/extension/screen                  │ HTTP REST (JSON / Multipart)
                  └───────────────────────┬────────────────────────┘
                                          ▼
                   ┌──────────────────────────────────────────────┐
                   │       FastAPI 业务与合规守门层 (app/demo.py)   │
                   │  • assert_no_automation_signals 合规红线拦截   │
                   │  • 岗位管理 / 候选人档案 / 额外优势 / 导出归档   │
                   └──────┬───────────────┬───────────────┬───────┘
                          │               │               │
         ┌────────────────┘               │               └────────────────┐
         ▼                                ▼                                ▼
┌───────────────────────┐    ┌──────────────────────────┐    ┌──────────────────────────┐
│  简历扫描与 OCR 引擎    │    │  确定性会商与规则盖章引擎   │    │  华为云 AgentArts 双向桥接 │
│  resume_scanner.py    │    │  skill_gap / deliberation│    │  agentarts_client.py     │
│  mineru_ocr.py        │    │  learning_plan.py        │    │  mcp_server.py (5 Tools) │
│  • pypdf / docx / md  │    │  • 原句连续子串校验        │    │  • Streamable HTTP /mcp  │
│  • MinerU API / CLI   │    │  • 拦截伪造/错配主张       │    │  • /health 探针 & 降级    │
└──────────┬────────────┘    └────────────┬─────────────┘    └────────────┬─────────────┘
           │                              │                               │
           └──────────────────────────────┼───────────────────────────────┘
                                          ▼
                         ┌─────────────────────────────────┐
                         │       SQLite 持久化与审计留痕     │
                         │    data/hiring_workspace.db     │
                         │  • jobs / candidates / 审计日志  │
                         │  • agentarts_config.json (0600) │
                         │  • Markdown 决策与学习档案导出    │
                         └─────────────────────────────────┘
```

---

## 技术栈

### 后端框架

| 组件 | 版本 | 用途 |
|------|------|------|
| **Python** | 3.12+ | 主要编程语言 |
| **FastAPI** | latest | Web API、工作台静态资源、合规接口与插件预筛服务 |
| **Uvicorn** | latest | ASGI 服务器 |
| **Pydantic v2** | latest | 严格输入/输出 Schema 校验（`extra="forbid"`） |
| **HTTPX** | latest | AgentArts 云端出站请求与 MinerU OCR API 调用 |

### AI 与 Agent 集成

| 组件 | 版本 / 协议 | 用途 |
|------|-------------|------|
| **MCP Python SDK (`mcp`)** | 1.30.0 | 实现 `stdio` 与 `streamable-http` 5 工具只读 MCP Server |
| **Huawei Cloud AgentArts** | REST / Streamable HTTP | 双向接入：云端编排调用本地 MCP 工具 + 工作台调用云端工作流 |
| **确定性会商与盖章引擎** | 内置规则引擎 | 防幻觉原句校验、伪造主张拦截、零随机性兜底 |

### 文档与 OCR 处理

| 组件 | 用途 |
|------|------|
| **pypdf** | 本地文本型 PDF 简历解析 |
| **Python stdlib `zipfile` + XML** | 零外部重依赖 `.docx` 简历解析 |
| **MinerU (`MINERU_API_URL` / CLI)** | 扫描件 PDF 与图片简历（`.png/.jpg/.jpeg/.webp`）OCR 结构化提取 |

### 前端与浏览器插件

| 组件 | 用途 |
|------|------|
| **原生 HTML5 / CSS3 / ES6** | 产品介绍页（`/`）、默认双栏 HR 工作台（`/workspace`）、模拟招聘页（`/extension-demo`） |
| **Chrome / Edge Manifest V3** | 招聘网站列表页实时预筛、视觉折叠、高亮标记与一键回看 |

### 数据存储与测试

| 组件 | 用途 |
|------|------|
| **SQLite (`WAL` 模式)** | 岗位、候选人档案、额外优势、面试记录、学习计划与审计日志持久化 |
| **Pytest** | 单元测试、MCP 协议测试、AgentArts 模拟联调、OCR 与插件端到端测试 |

---

## 目录结构

```text
VeriHire/
├── 📦 核心后端应用 (app/)
│   ├── demo.py                      # FastAPI 主服务入口（工作台 + 官网 + 插件 + AgentArts API）
│   ├── main.py                      # 轻量级核心规则 HTTP API（/review, /strengthen, /deliberate/*）
│   ├── hiring_workspace.py          # SQLite 持久化、岗位/候选人状态机、额外优势、插件预筛与导出
│   ├── hr_archive.py                # 个人档案提取、985/211识别、在线文档抓取、Excel批量导入/导出与统计
│   ├── resume_scanner.py            # 多格式简历扫描、姓名推断、自称/证据拆分、面试草稿整理
│   ├── mineru_ocr.py                # MinerU OCR 客户端（远程 HTTP API + 本地 CLI 检测与降级）
│   ├── agentarts_client.py          # 华为云 AgentArts 出站客户端、0600 密钥配置、连通探测与降级
│   ├── mcp_server.py                # 5 工具只读 MCP Server（stdio / streamable-http + /health）
│   ├── skill_gap.py                 # 基础确定性技能核验、原句连续子串盖章与合规守门
│   ├── deliberation.py              # 多角色会商主张轨迹与伪造/错配原句拦截
│   └── learning_plan.py             # 面试通过后入职 30 天学习计划草稿生成
│
├── 📁 app/demo_web/                 # 前端静态资源
│   ├── index.html                   # 官网落地页（含 4 步零点击流程剧场与合规说明）
│   ├── workspace.html               # HR 工作台（含拖拽导入、统计图表、AgentArts 配置弹窗）
│   ├── extension-demo.html          # 招聘网站模拟演示页（免安装体验折叠/高亮预筛）
│   ├── demo.css                     # 工作台与弹窗响应式样式
│   └── demo.js                      # 工作台状态管理、紧凑手风琴核查、额外优势勾选与接口交互
│
├── 📁 browser-extension/            # Chrome / Edge Manifest V3 预筛插件
│   ├── manifest.json                # MV3 插件清单与站点权限声明
│   ├── popup.html / popup.css / popup.js # 插件弹窗（服务地址、岗位切换、统计与一键操作）
│   ├── content.js / content.css     # 招聘页面卡片识别、视觉折叠条、高亮与原位展开
│   └── README.md                    # 插件安装、权限说明与合规边界文档
│
├── 📁 docs/                         # 架构与部署文档
│   └── agentarts-deployment.md      # 华为云 SWR / AgentArts 部署、MCP 注册与环境变量指南
│
├── 📁 submission/                   # 华为 ICT 大赛初赛提交材料
│   ├── 华为ICT大赛创新赛-作品信息收集表-VeriHire明鉴智聘.docx
│   ├── 华为ICT大赛创新赛-作品介绍PPT-VeriHire明鉴智聘.pptx
│   ├── AgentArts设计方案与架构文档.md
│   └── 作品Demo视频拍摄与录屏脚本.md
│
├── 📁 examples/                     # 内置确定性演示样例
│   ├── walkthrough.json             # 完整流程样例（三种补强档位）
│   ├── evidenced.json               # 有证据样例
│   ├── claim_only.json              # 仅自称样例
│   ├── missing.json                 # 技能缺失样例
│   └── empty.json                   # 空输入边界样例
│
├── 📁 tests/                        # 自动化测试套件
│   ├── test_skill_gap.py            # 核心原句校验与合规红线单测
│   ├── test_deliberation_and_plan.py # 会商拦截与学习计划草稿单测
│   ├── test_hiring_workspace.py     # 工作台 CRUD、额外优势、旧库迁移与导出测试
│   ├── test_mcp.py                  # stdio 与 Streamable HTTP MCP 协议测试
│   ├── test_agentarts_integration.py # AgentArts 配置脱敏、探测、降级与 5 工具测试
│   ├── test_mineru_ocr.py           # MinerU HTTP API / 本地 CLI / 扫描件与图片简历测试
│   ├── test_hr_archive.py           # 个人档案、985/211统计、在线文档、面试表回填与 Excel 导入导出测试
│   ├── test_extension_screening.py  # 浏览器插件预筛接口、CORS、演示页与下载包测试
│   └── test_demo.py                 # 演示页面与路由冒烟测试
│
├── Dockerfile                       # MCP Server / 应用容器化配置
├── requirements.txt                 # Python 运行依赖
├── LICENSE                          # Apache 2.0 开源协议
└── README.md                        # 项目文档
```

---

## 核心组件详解

### 1. HR 实战工作台与核心服务 (`app/demo.py` & `app/hiring_workspace.py`)

面向 HR 日常流程的工作台：

- **岗位与技能词表管理**：内置 3 个典型岗位，支持企业新增任意自定义岗位与技能词（含 ASCII 词边界正则保护，避免 `Go` 误匹配 `Google`/`MongoDB`、`Java` 误匹配 `JavaScript`）。
- **默认双栏**：左侧候选人列表，右侧当前任务。「筛选」展开阶段与岗位，「更多」可粘贴简历、导出 Excel 或配置 AgentArts。批量拖入简历后统一刷新，打开首份成功档案。保存面试报告后进入人工判断，人工通过后进入学习计划。
- **紧凑手风琴事实核查**：优先置顶「待核实 / 未提及」项，提供状态筛选胶囊、一键全部展开/收起、一键复制精准追问。
- **岗位外额外优势**：在岗位核心技能核验之外，独立提取有证据或自称的额外亮点，HR 可手动勾选或补充说明并同步进 Tab 3 复盘与 Markdown 归档。

### 2. 简历扫描与 MinerU OCR 解析引擎 (`app/resume_scanner.py` & `app/mineru_ocr.py`)

支持多源简历的自动拆解与容错降级：

```text
上传简历文件 (.pdf / .docx / .txt / .md / .png / .jpg / .jpeg / .webp)
    ├─ 文本型 PDF / DOCX / TXT / MD ──► pypdf / zipfile-XML 直接提取
    ├─ 扫描件 PDF (有效文本极少)     ──► 自动触发 MinerU OCR (API 优先 → 本地 CLI)
    └─ 图片简历 (.png/.jpg/.webp)   ──► 调用 MinerU OCR；未配置时返回友好中文提示
                                            │
                                            ▼
                         自动推断姓名 + 拆分「自称 / 证据」 + 最佳岗位匹配
```

### 3. 华为云 AgentArts 双向桥接与 MCP Server (`app/agentarts_client.py` & `app/mcp_server.py`)

系统实现与华为云 AgentArts 平台的双向兼容：

| 方向 | 实现模块 | 核心能力 |
|------|----------|----------|
| **入站（云端调用本地）** | `app/mcp_server.py` | 暴露 5 个 `READ_ONLY` MCP 工具；提供免鉴权 `GET /health` 探针与 Bearer 鉴权 `/mcp` 入口 |
| **出站（本地调用云端）** | `app/agentarts_client.py` | 通过 `/workspace` 顶栏弹窗配置 Endpoint / API Key（`0o600` 权限落盘，状态接口自动脱敏），支持连通性探测、合规拦截与失败自动降级本地引擎 |

**5 个只读 MCP 工具**：

| 工具名 | 用途 |
|--------|------|
| `ict_review_skills` | 对自称与证据执行基础确定性原句审查 |
| `ict_plan_strengthening` | 在确认通过面试后对照岗位要求生成能力补强清单 |
| `verihire_scan_resume` | 一键扫描简历原文，输出核查结论、追问建议与岗位匹配信息 |
| `verihire_draft_interview` | 将面试官简短手记整理为结构化面试草稿 |
| `verihire_build_learning_plan` | 依据人工确认的通过状态与缺口生成入职 30 天学习计划草稿 |

### 4. 招聘网站浏览器预筛插件 (`browser-extension/`)

- **核心交互**：连接本地/内网 VeriHire 服务拉取企业岗位要求，扫描当前招聘网页候选人卡片，批量调用 `POST /api/v1/extension/screen`。
- **分级视觉标记**：
  - `recommended`（重点看）：绿色高亮边框与命中技能标签
  - `verify`（建议核实）：蓝色提示条并列出需追问的待核实技能
  - `mismatch`（建议折叠）：将卡片折叠为一行可随时点击「展开查看」的摘要条
- **合规边界**：插件仅修改本地浏览器 DOM 样式，**绝不触发招聘网站上的拒绝、淘汰或发消息按钮**。

### 5. 确定性会商、盖章与合规防线 (`app/skill_gap.py` & `app/deliberation.py`)

- **原句强制绑定**：任何「有证据」结论必须满足证据片段为原文的真实连续子串，分析阶段若出现伪造或错配原句，盖章层直接拦截并记录拦截轨迹。
- **防自动化红线**：`assert_no_automation_signals` 严格拒绝包含评分、排名、自动淘汰、自动录用建议等禁用键或关键词的输入与输出。

---

## 数据流程

### 端到端处理流水线

```text
招聘网站列表页 (浏览器插件预筛) ──或──► 本地拖拽上传简历 (PDF/DOCX/图片/TXT)
                                                │
                                                ▼
                                ┌───────────────────────────────┐
                                │   文本提取 / MinerU OCR 解析   │
                                │  • 拆分自称文本与项目证据文本   │
                                └───────────────┬───────────────┘
                                                │
                                                ▼
                                ┌───────────────────────────────┐
                                │  T1 事实核查 & 额外优势发现    │
                                │  • 岗位核心技能原句比对        │
                                │  • 生成面试追问 & 额外亮点清单  │
                                └───────────────┬───────────────┘
                                                │
                                                ▼
                                ┌───────────────────────────────┐
                                │  T2 结构化面试整理 & 人工定夺  │
                                │  • 一句话手记 → 结构化面试草稿 │
                                │  • 人类确认通过 / 暂缓 / 原因  │
                                └───────────────┬───────────────┘
                                                │ 仅人工确认 passed 后解锁
                                                ▼
                                ┌───────────────────────────────┐
                                │  T4 入职学习计划草稿 & 归档    │
                                │  • 30 天分周补强与验收标准     │
                                │  • 人工审定 + Markdown 导出    │
                                └───────────────────────────────┘
```

### 核验档位与预筛状态码

| 类别 | 状态值 | 含义 | 说明 |
|------|--------|------|------|
| **T1 事实核查** | `有证据` | 证据材料中有连续原句支撑 | 无需重复质疑基础事实，可深挖细节 |
| **T1 事实核查** | `只是自称` | 仅在自评中提及，缺少项目证据 | 置顶提示并生成具体面试追问 |
| **T1 事实核查** | `未提及` | 简历中未发现相关技能表述 | 标注缺口供面试确认或入职补强 |
| **T4 能力补强** | `先不补` | 已有可核查项目证据 | 保留证据归档，0 周补强 |
| **T4 能力补强** | `先核实` | 仅有自称，尚未证实 | 安排入职首周实操复核 |
| **T4 能力补强** | `要补` | 岗位要求但材料缺失 | 纳入入职 30 天专项学习任务 |
| **浏览器预筛** | `recommended` | 核心技能覆盖度高 | 绿色高亮，优先点开细看 |
| **浏览器预筛** | `verify` | 部分技能待核实 | 蓝色标记，提示追问方向 |
| **浏览器预筛** | `mismatch` | 与目标岗位核心要求明显偏差 | 视觉折叠为单行摘要，可随时展开 |

---

## 数据库设计

### SQLite 表结构 (`data/hiring_workspace.db`)

**`jobs`（企业岗位表）**

```sql
id                    TEXT PRIMARY KEY       -- 岗位唯一标识
title                 TEXT NOT NULL          -- 岗位名称
department            TEXT NOT NULL          -- 所属部门
industry              TEXT NOT NULL          -- 行业分类
required_skills_json  TEXT NOT NULL          -- 必备技能词表 (JSON 数组)
jd_text               TEXT NOT NULL          -- 岗位职责原文
created_at            TEXT NOT NULL          -- 创建时间 (ISO 8601)
updated_at            TEXT NOT NULL          -- 更新时间 (ISO 8601)
```

**`candidates`（候选人全流程档案表）**

```sql
id                    TEXT PRIMARY KEY       -- 候选人唯一标识
job_id                TEXT NOT NULL          -- 关联岗位 ID (外键)
name                  TEXT NOT NULL          -- 候选人姓名
stage                 TEXT NOT NULL          -- 所处阶段 (review/interview/decision/learning_plan)
claim_text            TEXT NOT NULL          -- 简历自评文本
evidence_text         TEXT NOT NULL          -- 项目/周报/证书证据文本
review_json           TEXT                   -- T1 事实核查结构化结果
bonus_strengths_json  TEXT                   -- 岗位外额外优势清单与人工勾选状态（支持旧库自动迁移）
interview_json        TEXT                   -- T2 结构化面试复盘记录
human_decision        TEXT NOT NULL          -- 人工决策 (pending/passed/hold)
decision_reason       TEXT NOT NULL          -- 人工决策理由
decision_by           TEXT NOT NULL          -- 决策人
decision_at           TEXT                   -- 决策时间
learning_plan_json    TEXT                   -- T4 入职学习计划草稿与审批状态
audit_log_json        TEXT NOT NULL          -- 全流程操作审计留痕数组
created_at            TEXT NOT NULL          -- 创建时间
updated_at            TEXT NOT NULL          -- 更新时间
```

### 配置文件结构 (`data/agentarts_config.json`)

通过工作台弹窗保存后以 `0o600` 权限落盘，仅限本机进程可读：

```json
{
  "enabled": false,
  "mode": "local_only",
  "endpoint_url": "",
  "api_key": "",
  "app_id": "",
  "timeout_seconds": 12
}
```

---

## API 文档

### 1. 简历一键扫描导入

```http
POST /api/v1/candidates/scan
Content-Type: multipart/form-data

Form Fields:
  file: <resume.pdf | resume.docx | resume.png | resume.txt>
  raw_text: "（可选，直接粘贴简历原文）"
  job_id: "job-backend-python"（可选，留空自动匹配最佳岗位）
  name: "（可选，留空自动从简历推断）"
```

### 2. 保存岗位外额外优势勾选

```http
POST /api/v1/candidates/{candidate_id}/strengths
Content-Type: application/json

{
  "strengths": [
    {
      "id": "bonus-a1b2c3d4",
      "label": "量化/工程产出",
      "source": "evidence",
      "quote": "重构核心订单查询接口，接口 P95 延迟降低 42%。",
      "selected": true,
      "note": "岗位清单外的额外事实，供人工按需勾选纳入档案（不计分不排序）"
    }
  ]
}
```

### 3. 浏览器插件批量预筛

```http
POST /api/v1/extension/screen
Content-Type: application/json

Request:
{
  "job_id": "job-backend-python",
  "min_matches": 1,
  "must_have_skills": ["Python"],
  "cards": [
    {
      "id": "card-1",
      "name": "张明",
      "text": "5年 Python FastAPI 后端开发经验，主导 SQL 慢查询优化、Docker 容器化部署与单元测试。"
    }
  ]
}

Response:
{
  "job_id": "job-backend-python",
  "job_title": "Python 后端开发工程师",
  "counts": { "recommended": 1, "verify": 0, "mismatch": 0 },
  "compliance_notice": "仅作本机页面视觉高亮与折叠辅助，不作自动化人事判断；未提及技能不代表不具备。",
  "results": [
    {
      "id": "card-1",
      "name": "张明",
      "status": "recommended",
      "status_label": "推荐重点看",
      "matched_skills": ["Python", "FastAPI", "SQL", "Docker", "单元测试"],
      "missing_skills": [],
      "bonus_labels": [],
      "evidence_quotes": [{ "skill": "Python", "quote": "5年 Python FastAPI 后端开发经验..." }],
      "meets_view_filter": true,
      "should_fold": false,
      "reason": "已命中全部 5 项岗位要求技能，可优先人工核实项目细节。"
    }
  ]
}
```

### 4. 华为云 AgentArts 接入管理

- `GET /api/v1/agentarts/status`：返回当前运行模式、脱敏配置状态、已注册的 5 个 MCP 工具及接入摘要。
- `POST /api/v1/agentarts/config`：保存 AgentArts 云端 Endpoint、App ID 与 API Key（`0o600` 落盘，支持显式清空密钥）。
- `POST /api/v1/agentarts/test`：探测云端连通性并返回诊断结果（失败不影响本地引擎运行）。

### 5. HR 档案、在线文档、批量 Excel 与客观统计接口

- `PATCH /api/v1/candidates/{candidate_id}/profile`：更新候选人第一/第二学历、院校（自动推导 985/211）、专业、当前面试轮次（一面/二面/实习等）与面试时间。
- `POST /api/v1/candidates/{candidate_id}/interview/import`：上传面试官一手面试记录表（PDF/Word/图片/TXT），自动提取面试官、时间、轮次并生成 T2 四维评价回填档案。
- `POST /api/v1/import/excel`：上传 `.xlsx` / `.csv` 批量导入学生台账建档（自动模糊映射常见中文表头，支持 500 行内）。
- `POST /api/v1/import/online-doc`：接入公开在线文档 URL（带 SSRF 防护与登录页识别），自动抓取并建立个人档案。
- `GET /api/v1/analytics`：按全部或指定岗位返回 985/211 占比、本科/研究生占比、一面/二面/实习各阶段占比。
- `GET /api/v1/export/excel`：一键导出双 Sheet 标准台账 `verihire-candidates-archive.xlsx`（Sheet 1 候选人档案总表 + Sheet 2 招聘统计汇总）。

### 6. 页面与插件下载入口

| 路径 | 用途 |
|------|------|
| `GET /` | 明鉴智聘 VeriHire 产品首页（含 4 步零点击流程剧场） |
| `GET /workspace` | HR 单屏实战工作台 |
| `GET /extension-demo` | 模拟招聘网站预筛演示页（免装插件直观体验折叠与高亮） |
| `GET /api/v1/extension/download` | 一键下载 `verihire-browser-extension.zip` 插件压缩包 |

---

## 快速开始

### 1. 环境准备

需要 **Python 3.12+**，建议使用独立虚拟环境：

```bash
python3.12 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

### 2. 启动工作台

```bash
python -m app.demo
```

默认监听 `http://127.0.0.1:8812/`：

- 产品介绍页：<http://127.0.0.1:8812/>
- HR 实战工作台：<http://127.0.0.1:8812/workspace>
- 插件模拟招聘页：<http://127.0.0.1:8812/extension-demo>

如需部署到局域网/云服务器：

```bash
HOST=0.0.0.0 PORT=8812 ALLOWED_HOSTS="127.0.0.1,localhost,your-server-ip" python -m app.demo
```

### 3. 启动 MCP Server（供华为云 AgentArts 接入）

本地 stdio 模式：

```bash
python -m app.mcp_server
```

远程 Streamable HTTP 模式（用于华为云 AgentArts 注册自定义 MCP 工具）：

```bash
export ICT_MCP_BEARER_TOKEN="your-strong-random-token"
export ICT_MCP_ALLOWED_HOSTS="127.0.0.1,localhost,your-domain.com"
python -m app.mcp_server --transport streamable-http --host 0.0.0.0 --port 8000
```

健康探针：`GET http://<host>:8000/health`（免鉴权）；MCP 端点：`http://<host>:8000/mcp`（需携带 `Authorization: Bearer <token>`）。详细部署步骤见 [docs/agentarts-deployment.md](docs/agentarts-deployment.md)。

### 4. 安装浏览器预筛插件

1. 打开 Chrome 或 Edge 浏览器，访问 `chrome://extensions/`（或 `edge://extensions/`）。
2. 开启右上角「开发者模式」。
3. 点击「加载已解压的扩展程序」，选择本仓库下的 `browser-extension/` 目录（或从 `/api/v1/extension/download` 下载解压）。
4. 打开 <http://127.0.0.1:8812/extension-demo> 或主流招聘网站列表页，点击插件图标选择岗位并启动预筛。

---

## 配置

### 常用环境变量

| 变量 | 默认值 | 用途 |
|------|--------|------|
| `HOST` | `127.0.0.1` | 工作台服务监听地址 |
| `PORT` | `8812` | 工作台服务监听端口 |
| `ALLOWED_HOSTS` | `127.0.0.1,localhost` | 允许访问的 Host 白名单 |
| `HIRING_DB_PATH` | `data/hiring_workspace.db` | SQLite 数据库文件路径 |
| `AGENTARTS_CONFIG_PATH` | `data/agentarts_config.json` | AgentArts 接入配置文件路径 |
| `AGENTARTS_ENDPOINT_URL` | 空 | 环境变量覆盖云端 AgentArts 工作流地址 |
| `AGENTARTS_API_KEY` | 空 | 环境变量覆盖 AgentArts API Key |
| `AGENTARTS_APP_ID` | 空 | 环境变量覆盖 AgentArts 应用 ID |
| `ICT_MCP_BEARER_TOKEN` | 空（HTTP 模式必填） | Streamable HTTP MCP 鉴权令牌 |
| `ICT_MCP_ALLOWED_HOSTS` | `127.0.0.1,localhost` | MCP HTTP 服务信任的 Host 列表 |
| `MINERU_API_URL` | 空 | 远程 MinerU OCR HTTP API 地址（解析扫描件/图片简历） |
| `MINERU_API_KEY` | 空 | 远程 MinerU API 鉴权密钥（可选） |
| `MINERU_TIMEOUT_SECONDS` | `45` | MinerU OCR 请求超时秒数 |

---

## 测试与质量检查

运行全量测试（建议附加 `NO_PROXY=127.0.0.1,localhost`，防止本机代理拦截 MCP Streamable HTTP 回环请求）：

```bash
NO_PROXY=127.0.0.1,localhost python -m pytest -q
```

按模块分组运行：

```bash
# 核心确定性规则、会商与学习计划
python -m pytest -q tests/test_skill_gap.py tests/test_deliberation_and_plan.py

# 工作台持久化、额外优势与导出
python -m pytest -q tests/test_hiring_workspace.py

# 华为云 AgentArts 接入与 5 工具 MCP 协议
NO_PROXY=127.0.0.1,localhost python -m pytest -q tests/test_mcp.py tests/test_agentarts_integration.py

# MinerU OCR 与浏览器插件预筛
python -m pytest -q tests/test_mineru_ocr.py tests/test_extension_screening.py

# 前端与插件脚本语法校验
node --check app/demo_web/demo.js
node --check browser-extension/popup.js
node --check browser-extension/content.js
```

---

## 故障排查

### 本地运行 `test_mcp.py` 报 502 或连接被代理拒绝

- 系统环境设置了 `HTTP_PROXY` / `ALL_PROXY` 时，`httpx` 默认会把 `127.0.0.1` 发往代理。
- 运行测试前加上 `NO_PROXY=127.0.0.1,localhost` 即可解决。

### 上传扫描件 PDF 或图片简历提示未提取到文本

- 纯文本 PDF/DOCX 无需外部依赖；若简历为纯图片或扫描件 PDF，需配置 `MINERU_API_URL` 指向已部署的 MinerU HTTP 服务，或在本机安装 `mineru` / `magic-pdf` CLI。
- 未配置 MinerU 时，系统会保留安全降级提示，建议改传可复制文字的 PDF/DOCX 版本。

### 华为云 AgentArts 未连通或探测失败

- 请检查工作台顶栏「AgentArts 接入」弹窗中的 Endpoint URL、App ID 与 API Key 是否正确，以及目标网络是否可达华为云端点。
- 远端异常时系统会自动降级到本地确定性引擎并在界面标注来源，不影响正常简历核验与演示。

### 浏览器插件无法拉取本地岗位列表

- 确认 `python -m app.demo` 已在 `http://127.0.0.1:8812` 运行。
- 插件弹窗中的服务地址须与实际启动端口一致（默认 `http://127.0.0.1:8812`）。

---

## 已知边界

- **华为云 AgentArts 实网状态**：仓库已完成 5 工具只读 MCP Server、`/health` 探针、双向出站客户端、`0o600` 脱敏配置弹窗及全量 Mock 集成测试；**真实华为云 AgentArts 实网联调需填入实际云端 Endpoint / API Key 并将 MCP Server 镜像部署至华为云 SWR / AgentArts 平台**，代码仓库不包含任何云端凭据。
- **MinerU OCR 运行条件**：仓库已完成 MinerU HTTP API 与本地 CLI 双路径适配及单测；实际执行扫描件/图片 OCR 依赖外部可访问的 `MINERU_API_URL` 服务或本机已安装的 MinerU CLI。
- **合规校验范围**：防自动化信号守门采用确定性关键词与禁用字段校验，并非语义级大模型审核；系统输出的所有事实核查、额外优势、面试草稿与学习计划草稿均须由人类 HR/业务主管最终确认。
- **隐私与数据留存**：真实生产环境中导入候选人简历前应先完成必要脱敏，并遵循企业数据保留与权限审计规范。

---

## 参考文档

- [docs/agentarts-deployment.md](docs/agentarts-deployment.md)
- [browser-extension/README.md](browser-extension/README.md)
- [submission/AgentArts设计方案与架构文档.md](submission/AgentArts设计方案与架构文档.md)
- [submission/作品Demo视频拍摄与录屏脚本.md](submission/作品Demo视频拍摄与录屏脚本.md)
- [submission/华为ICT大赛创新赛-作品信息收集表-VeriHire明鉴智聘.docx](submission/华为ICT大赛创新赛-作品信息收集表-VeriHire明鉴智聘.docx)
- [submission/华为ICT大赛创新赛-作品介绍PPT-VeriHire明鉴智聘.pptx](submission/华为ICT大赛创新赛-作品介绍PPT-VeriHire明鉴智聘.pptx)

## License

[Apache-2.0](LICENSE)
