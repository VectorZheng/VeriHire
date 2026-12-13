# 明鉴智聘（VeriHire）· 华为云 AgentArts 设计方案与架构文档

> 适用于：华为 ICT 大赛创新赛初赛提交材料  
> 仓库地址：https://github.com/VectorZheng/VeriHire

## 1. 业务定位与合规红线

明鉴智聘（VeriHire）是一套面向企业 HR 与用人团队的**原文溯源型 AI 招聘与员工能力评估系统**，坚持四条不可越过的工程与合规边界：

1. **原文溯源、零黑盒编造**：每条技能核查结论严格区分「有项目原句证据」「只是自称（待追问）」「材料未覆盖（不等于不具备）」，并逐字附带原文片段；确定性防伪盖章拦截任何未命中原文的编造主张。
2. **零打分、零排名、零自动淘汰**：在数据模型、API 路由与 MCP 工具层内置防自动化红线校验（`assert_no_automation_signals`），强制拒绝输出综合评分、候选人排名或自动录用/淘汰建议。
3. **查缺补漏 + 发现额外优势**：自动识别简历中超出岗位清单的真实工程与量化亮点，作为可选记录项由 HR 按需勾选纳入评估档案，防止只看短板错失复合型人才。
4. **人工闸门与招培闭环**：入职学习计划草稿仅在 HR 明确确认「通过面试」并填写理由留痕后解锁，且严禁未经企业与员工确认直接绑定为自动考核 KPI。

## 2. 系统总体架构

```mermaid
flowchart LR
  subgraph Client["前端多形态入口"]
    Web1["官网介绍页 (/)\n零点击下滑4步剧场"]
    Web2["独立 HR 实战工作台 (/workspace)\n一屏三栏 + AI扫描动画"]
    Ext["Chrome/Edge 预筛插件 (MV3)\n本地折叠未达标 + 一键导入"]
  end

  subgraph Backend["VeriHire 核心服务 (FastAPI + SQLite)"]
    API["REST API (/api/v1/*)"]
    OCR["MinerU OCR 管线\n扫描PDF/图片 → Markdown"]
    Rule["确定性核查引擎\n精确词边界 + 防伪盖章 + 额外优势"]
    DB[("SQLite 持久化\n岗位/候选人/面试/决策/计划")]
  end

  subgraph Cloud["华为云 AgentArts 平台"]
    WF1["工作流 1：面试前核查与追问"]
    WF2["工作流 2：面试后学习计划草稿"]
    LLM["云端大模型推理"]
  end

  subgraph MCP["VeriHire MCP Server (:8000)"]
    M1["/mcp (Bearer 鉴权)\n5 个只读标准工具"]
    M2["/health (免鉴权探针)"]
  end

  Client --> API
  API --> OCR --> Rule --> DB
  API <-->|"出站: Bearer + X-Hw-Agentarts-Session-Id\n(返回经本地红线校验，失败自动兜底)"| Cloud
  Cloud -->|"入站: Streamable HTTP MCP"| M1
  M1 --> Rule
```

## 3. 华为云 AgentArts 两段式编排方案

### 第一段：面试前事实核查与追问（只读只核）
- **触发时机**：HR 通过浏览器插件导入简历，或在工作台拖放 PDF / Word / TXT / MD / 图片简历。
- **解析链路**：可选中 PDF/Word 本地直提；扫描版 PDF 或图片简历自动走 **MinerU OCR** 提取 Markdown。
- **AgentArts 编排**：调用 MCP 工具 `verihire_scan_resume`（自定义岗位技能）或 `ict_review_skills`（固定四技能合规基线），经防伪盖章校验后输出结构化核查单、追问建议与岗位外额外优势候选项。

### 第二段：面试后补强与入职学习计划（强人工闸门）
- **触发前提**：HR 填写 T2 结构化面试报告（可调用 `verihire_draft_interview` 从一句话纪要自动整理），并在「人工判断」页手动确认「通过面试」+ 填写决策理由写入审计日志。
- **AgentArts 编排**：仅当可信上游传入 `interview_passed=true` 时调用 `verihire_build_learning_plan` / `ict_plan_strengthening`，生成按「要补（30天）/ 先核实（14天）/ 先不补（观察）」分档的学习计划草稿，支持记录员工反馈、人工审核生效与导出 Markdown 档案。

## 4. 暴露给 AgentArts 的 5 个标准 MCP 工具

| 工具名 | 注解 | 输入要点 | 输出内容 |
| --- | --- | --- | --- |
| `ict_review_skills` | `readOnlyHint=True` | `claim_text`, `evidence_text` | 四项固定 ICT 技能原句审查单 |
| `ict_plan_strengthening` | `readOnlyHint=True` | `review`, `job_text`, `interview_passed` | 人工通过面试后的三档补强清单 |
| `verihire_scan_resume` | `readOnlyHint=True` | `raw_text`, `required_skills`, `candidate_name?` | 姓名、拆解后的自述/证据、逐句核查单与追问 |
| `verihire_draft_interview` | `readOnlyHint=True` | `raw_notes`, `interviewer?` | T2 四维结构化面试报告草稿 |
| `verihire_build_learning_plan` | `readOnlyHint=True` | `job_title`, `review_items`, `interview_passed` | 14/30 天学习计划草稿（未通过面试强制报错） |

## 5. 当前状态与云端联调步骤

- **已在本机实测验证**：
  - 官网、独立工作台、Chrome/Edge 预筛插件、MinerU OCR 模块、5 工具 MCP Server（stdio + Streamable HTTP + `/health` + 401 鉴权）及 AgentArts 客户端（脱敏配置、连通性测试、云端红线拦截与本地降级）均已通过自动化测试。
- **华为云实连待完成项（获得比赛云账号凭据后 10 分钟可上线）**：
  1. 构建并推送 ARM64 容器镜像至华为云 SWR：`docker buildx build --platform linux/arm64 -t <swr>/verihire-mcp:v1 .`；
  2. 在 AgentArts 控制台部署托管 MCP 或配置外部 Streamable HTTP MCP（地址 `https://<domain>/mcp`，健康探针 `/health`，配置 `ICT_MCP_BEARER_TOKEN`）；
  3. 发布 AgentArts 两段工作流，获取云端 Endpoint URL 与 API Key，填入 VeriHire 工作台右上角「AgentArts 配置中心」点击「测试云端连通性」即完成端到端实连。
