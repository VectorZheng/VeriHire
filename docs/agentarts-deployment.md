# ICT 技能缺口：华为云 AgentArts 部署方案

状态：MCP 已在本机用虚构材料通过 stdio 和 Streamable HTTP 测试；没有上传 SWR、创建云资源、连接真实 HR 系统或验证云端运行。默认不处理真人简历。

## 架构决定

**推荐：两段 AgentArts 工作流 + 一套受保护的 ICT MCP 工具。** 第一段只做材料审查；第二段由可信系统核对已通过面试后触发，不让同一智能体根据对话内容决定是否放行。两段都复用 MCP 内相同的固定词表、原文校验和分档规则。云端审查单如需跨阶段保留，存入有访问审计及到期清理的业务存储，以不透明审查 ID 恢复。当前本地工具无持久化、不查询人事系统，布尔关卡不替代上游身份认证。

| 阶段 | 建议节点 | 由谁决定输出 |
| --- | --- | --- |
| 面试前 | 人工/应用提交脱敏材料 → 简历阅读与证据核对（演示可选）→ 调用 `ict_review_skills` → 人工可读审查单 | MCP 确定性规则，不采信 Agent 自评或无法对回原文的结论 |
| 面试后 | 应用根据 HR 权限加载审查单和通过记录 → 人/可信服务启用分支 → 绑定职位要求 → `ict_plan_strengthening` | MCP 只输出补强档位与原句，不产生录取决定 |

首期不用四个模型节点才能通过验收；有竞赛展示需求再把 README 中的四角色加成只提建议的节点，不让节点替换盖章规则。网页 Agent 工作台和其私有项目记忆不部署到华为云。

## 部署步骤与限制

1. 用虚构样例跑 `python -m pytest -q`，含布尔关卡、伪造原句、MCP 握手和鉴权。准备 ARM64 容器：`docker buildx build --platform linux/arm64 --load -t ict-skill-gap-mcp:demo .`。本机未验证 Docker 构建。
2. **首选 AgentArts 高代码托管 MCP。** 由云账号管理员在目标 Region 确认运行时权限和配额、SWR 同区仓库、MCP 入站；审批后推送镜像并创建测试服务。概述/规范写默认容器端口 8000，而官方镜像教程示例是 8080；本镜像默认 8000，可由 `PORT` 配置，以控制台的入站配置为准。在容器内监听 `0.0.0.0`，服务路径 `/mcp`，云侧调用地址使用控制台显示值，不假定是否附加路径。先确认运行时健康探针要求及发到容器的 Host，再设置 `ICT_MCP_ALLOWED_HOSTS`；不得用任意 Host 通配。
3. **先验收鉴权兼容，再接工作流。** 官方运行时外部调用示例用云运行时 API Key（Bearer）及 `X-Hw-Agentarts-Session-Id`；MCP 协议会话头 `Mcp-Session-Id` 是另一件事。本服务的本地 HTTP 模式初始请求也要求独立 Bearer；尚未验证云运行时是否透传/替换 `Authorization`。生产方案只在测试证明云边界与容器为受限链路、鉴权清楚后采用；不能盲用同一长效密钥加入镜像或为接入关闭认证。如果托管不兼容，选备用路径。
4. **备用：受控自建 MCP + AgentArts 外部 MCP 接入。** 容器运行在批准的 ECS/CCE，TLS 由受控网关终止，限制入口；由网关注入/转交服务端 Bearer，令牌仅来自密钥服务。AgentArts 低代码中添加可达的 Streamable HTTP MCP，先验证能否配置访问凭据或可用的受管网关；没有可审计的身份传递就不开放服务。避免暴露 macOS 工作台、MCP 调试端口或直接公网上传简历。
5. 先仅在测试工作空间导入两工具并跑 `initialize`、`tools/list`、`tools/call`。验收：无凭据 401、两工具可发现、假定凭据不能跨项目、未通过面试不能生成补强、示例 `evidenced.json` 的三条补强结果正确、结果和日志无候选人标识、故障可回退到上一镜像摘要。通过才申请演示发布；没有任何一步已在云端执行。

## 官方依据

- [AgentArts：MCP Server 与入站协议](https://support.huaweicloud.com/highcode-agentarts/agentarts_10_126.html)
- [AgentArts：MCP 运行时规范](https://support.huaweicloud.com/highcode-agentarts/agentarts_10_069.html)
- [AgentArts：制作 MCP Server 镜像](https://support.huaweicloud.com/highcode-agentarts/agentarts_10_080.html)
- [AgentArts：低代码应用添加外部 MCP](https://support.huaweicloud.com/lowcode-agentarts/agentarts_05_0021.html)
