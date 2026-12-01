# GAFBot

GAFBot is a Python Telegram bot and private administration panel, based on [Komorebiehco/GAFBot](https://github.com/Komorebiehco/GAFBot). This fork adds a responsive web dashboard, persistent storage, account and file workflows, and configurable background maintenance.

本项目是基于上游 GAFBot 的二次开发版本，提供 Telegram Bot 与管理员网页面板。仅用于管理经授权的账号和数据。项目保留上游 MIT License；使用者需自行遵守 Telegram、托管平台及所在地法律与服务条款。

## 功能

- **管理员面板**：登录保护的总览、账号、Telegram 工具、自动化设置、代理池、审计日志及 Bot 用户页面；支持账号搜索、筛选、批量选择与批量操作。
- **账号管理**：批量导入 ZIP 账号包，可读取 `.session`/JSON，或在包内包含 `tdata` 时转换；支持手机号登录及批量文本/TXT 导入，验证码 API 地址和可选 2FA 可按行填写。导入格式与大小限制由页面和服务端校验。
- **Telegram 与文件工具**：提供会话检查、隐私与账号工具、资料导出、号包合并/拆分、Session/Tdata 转换、号码筛选及其它已集成 Bot 工具。文件处理在后台执行并提供任务状态与结果下载。
- **代理池**：支持粘贴和多选 TXT 导入、去重、搜索、分页、启停、单项删除与全部清空；支持手动抽样检测，以及独立周期抽测和失效节点清理。全批检测失败时会检查直连状态，避免目标服务或网络异常导致误清理。
- **自动化任务**：面板可查看和配置 API 链接轮换、自动踢设备、失败重试、周期踢设备及代理检测等任务。账号级周期任务可单独管理；启用哪些操作由管理员配置决定。
- **持久化与访问保护**：账号元数据、操作记录和审计保存在 Supabase；账号会话、设置及代理池通过私有 Storage 持久保存。管理接口使用管理员会话和 CSRF 校验；敏感响应禁止缓存。
- **Render 运行**：启动器分别监督 Web 面板、Telegram Bot 与维护进程；部署包从受限的 Supabase Storage 获取，并在启动前校验 SHA-256。

## 部署配置

生产部署要求 Python 3.11.11、Supabase Postgres/私有 Storage 与 Render 环境变量。部署凭据、Bot Token、加密密钥和管理员密码必须通过托管平台的 Secret/Environment 设置，不要提交到 Git、写进镜像或发送到公开仓库。

`render.yaml` 展示了服务启动和发布包校验流程。此仓库不会包含生产 `.env`、账号数据、Session、代理凭据或发布包。实际部署还需要在 Render 配置 Supabase 连接、发布对象、加密密钥及 Bot/API 所需变量，并在 Supabase 初始化项目所需 schema 与私有 Storage。变更生产数据或自动化设置前，先确认目标环境和恢复方案。

本地安装依赖：

```bash
python -m pip install -r requirements-render.txt
python start.py
```

本地运行前需在安全的环境变量或未跟踪的 `.env` 文件中设置相应配置。不要把 `.env`、Session、账号 ZIP 或代理节点文件提交到仓库。

## 上游与许可证

- 上游项目：[Komorebiehco/GAFBot](https://github.com/Komorebiehco/GAFBot)
- 本项目沿用上游仓库中的 MIT License；新增组件的各自许可证见对应文件。
- 本分支的新增管理面板、Supabase 适配、自动维护与部署配置属于本二开版本。
