# 明鉴智聘 VeriHire · 招聘简历预筛浏览器插件（Manifest V3）

面向 HR 的本机辅助浏览器扩展：在常见招聘网站或本地模拟演示页中，读取当前展示的候选人卡片文本并发送至本机运行的 VeriHire 服务，按企业岗位技能清单完成**视觉高亮、待核实提示、原句依据展示与可选折叠**，并支持由 HR 显式点击导入本地 VeriHire 工作台。

---

## 一、本地启动与 `/extension-demo` 体验方式

1. 在项目根目录启动本地 VeriHire 服务（默认监听 `127.0.0.1:8812`）：

```bash
uvicorn app.demo:app --host 127.0.0.1 --port 8812
```

2. 打开本地模拟招聘站演示页：

- 访问 `http://127.0.0.1:8812/extension-demo`
- **免装插件现场演示**：页面内置「**一键模拟插件预筛**」「**展开已折叠**」「**恢复全部**」按钮，可直接调用 `GET /api/v1/jobs` 与 `POST /api/v1/extension/screen` 展示推荐重点看、建议核实、建议折叠三种视觉状态与可复核原句依据。
- **打包下载插件**：可点击演示页右上角「下载插件 ↓」，或直接请求 `GET /api/v1/extension/download` 获取 `verihire-browser-extension.zip`。

---

## 二、Chrome / Edge 安装步骤

### Chrome 浏览器
1. 解压下载的 `verihire-browser-extension.zip`（或直接使用仓库中的 `browser-extension/` 目录）。
2. 地址栏打开 `chrome://extensions/`，开启右上角 **「开发者模式」**。
3. 点击 **「加载已解压的扩展程序」**，选择解压后的插件目录（包含 `manifest.json`）。
4. 固定插件图标后，打开支持的招聘页面或 `http://127.0.0.1:8812/extension-demo`，点击插件图标选择岗位并点击「立即扫描当前页面」。

### Microsoft Edge 浏览器
1. 解压 `verihire-browser-extension.zip`（或使用 `browser-extension/` 目录）。
2. 地址栏打开 `edge://extensions/`，开启左下角 **「开发人员模式」**。
3. 点击 **「加载解压缩的扩展」**，选择包含 `manifest.json` 的目录即可使用。

---

## 三、权限说明

| 权限 / 配置 | 用途说明 |
| --- | --- |
| `storage` | 在浏览器本地保存上次选择的本机服务地址、岗位 ID、最少命中项数、必含技能与折叠模式。 |
| `activeTab` | 仅在用户点击弹窗中的「扫描 / 还原」按钮时，与当前激活标签页中的内容脚本通信。 |
| 本机 `host_permissions` (`127.0.0.1` / `localhost`) | 仅允许扩展连接本机回环地址的 VeriHire 接口（`GET /api/v1/jobs`、`POST /api/v1/extension/screen`、`POST /api/v1/candidates/scan`），禁止发送数据至外部服务器。 |
| 站点 `content_scripts` 匹配 | 仅在本地 `/extension-demo` 与列出的主流招聘网站中注入只读提取与视觉标注脚本。 |

---

## 四、支持网站列表

- 本地演示页：`http://127.0.0.1:8812/extension-demo*`、`http://localhost:8812/extension-demo*`
- BOSS直聘：`https://*.zhipin.com/*`
- 拉勾网：`https://*.lagou.com/*`
- 智联招聘：`https://*.zhaopin.com/*`
- 猎聘：`https://*.liepin.com/*`
- 前程无忧：`https://*.51job.com/*`
- 脉脉：`https://*.maimai.cn/*`

---

## 五、合规与安全边界

- **仅作视觉辅助，不代行平台操作**：插件仅向页面插入本地状态标签与折叠样式（`.vh-panel` / `.vh-folded`），**绝不点击招聘平台页面上的任何拒绝、退回或沟通按钮**。
- **不做量化打分与候选人排序**：接口与界面均只返回客观匹配技能、待核实技能、卡片原句依据与展示状态（`recommended` 推荐重点看 / `verify` 建议核实 / `mismatch` 建议折叠）。
- **未提及不代表不具备**：卡片摘要篇幅有限，折叠结果附带一键「展开查看」，供 HR 随时复核完整内容。
- **人工确认导入**：仅当 HR 在展开面板中主动点击「导入 VeriHire 工作台」时，才会将对应卡片文本发送至本机工作台创建候选人档案。
