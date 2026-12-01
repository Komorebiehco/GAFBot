# GAFBot

GAFBot is a Python Telegram bot and private administration panel, based on [Komorebiehco/GAFBot](https://github.com/Komorebiehco/GAFBot). This fork adds a responsive web dashboard, persistent storage, account and file workflows, and configurable background maintenance.

本项目是基于 GAFBot 的二次开发版本，提供 Telegram Bot 与管理员网页面板，面向自己的或已获授权的 Telegram 账号管理。

## 功能

- **管理员面板**：管理员密码登录；总览、账号、Telegram 工具、功能、代理池、审计日志及 Bot 用户页面。表格分行底色、清晰表头和独立分页区，支持桌面及手机布局。
- **账号列表与统计**：账号总数、手机号与国家/地区、Premium 标识、号码旁备注、OKPay 余额；查看修改 2FA、踢设备、防找回和转 API 的逐账号结果及汇总。支持搜索、筛选、检查全部、单个与批量操作，错误详情可完整查看。
- **账号导入**：多选 ZIP 账号包，可读取 `.session`/同名 JSON，或转换包内 `tdata`；支持手机号登录、粘贴多行或上传 TXT 导入。验证码 API 可自动取码，需 2FA 时优先尝试所提供/API 返回的密码，验证未通过再由管理员处理。
- **账号工具**：修改 2FA、踢其他设备、防找回、打开/更新接码 API、OKPay 余额查询、双向测试、隐私配置、筛料、清理账号、销毁会话、Passkey 创建与 Session/JSON 导出。防找回后可以导出当前保存的新 Session。
- **号包工具**：号包合并、按数量拆包、Session/Tdata 互转、号码筛 BAN、Passkey 登录和注册时间查询。合并、拆包、Session 转 Tdata 可直接选用账号库最新 Session；任务提供进度、逐项结果及下载。
- **代理池**：支持粘贴和多选 TXT 导入、去重、搜索、分页、启停、单项删除与全部清空；支持手动抽样检测，以及独立周期抽测和失效节点清理。全批检测失败时会检查直连状态，避免目标服务或网络异常导致误清理。
- **自动化任务**：面板可分别控制 API 链接轮换、自动踢设备、踢设备失败重试、账号级周期踢设备和代理检测；支持配置周期、等待时间和抽样量。代理任务独立于 Bot 运行，持久记录最后结果和下次时间，检测异常一分钟后重试。
- **接码页面**：显示验证码和读取状态，不展示 2FA；区分等待验证码、链接到期、会话失效与暂时读取失败。启用自动轮换后，每 60 秒检查，在到期前 10 分钟换发有效期 30 天的新链接；旧链接失效，需从面板获取当前地址。
- **Bot 管理**：VIP/FREE 用户管理、管理员广播、可选入群门槛、广告和 OKPay 集成状态；Bot 原有工具继续保留。
- **持久化与访问保护**：账号元数据、操作记录和审计保存在 Supabase Postgres；账号配置、备注、Session、自动化设置及代理池使用 Fernet 加密，文件存入私有 Storage。管理接口使用管理员会话和 CSRF 校验；接码、代理和认证响应禁止缓存。
- **Render 运行**：启动器分别监督 Web 面板、Telegram Bot 与维护进程；部署包从受限的 Supabase Storage 获取，并在启动前校验 SHA-256。

## 部署配置

生产部署要求 Python 3.11.11、Supabase Postgres/私有 Storage 与 Render 环境变量。部署凭据、Bot Token、加密密钥和管理员密码必须通过托管平台的 Secret/Environment 设置，不要提交到 Git、写进镜像或发送到公开仓库。

1. 在 Supabase 新项目运行 [`docs/supabase-schema.sql`](docs/supabase-schema.sql)，创建表、权限、RPC 和私有 Storage bucket。已有项目执行前先备份并核对迁移差异。
2. 按 [`.env.example`](.env.example) 在 Render 设置环境变量。`SUPABASE_SERVICE_ROLE_KEY` 是项目服务角色密钥，不是 Supabase 个人管理令牌；`SESSION_ENCRYPTION_KEY` 必须长期保留，不能在重新部署时随意更换。
3. 直接从本仓库部署时，Build Command 使用 `python deploy_bootstrap.py`，Start Command 使用 `python start.py`，健康检查路径为 `/healthz`。固定依赖清单面向 Linux x86_64 / CPython 3.11。
4. 当前 [`render.yaml`](render.yaml) 使用私有发布包模式，需要另外配置 `RELEASE_OBJECT` 和 `RELEASE_SHA256`；它会先下载并校验发布包，再安装固定依赖。普通仓库部署可以使用上一步的构建命令。

Linux 环境运行（先在进程环境中设置配置）：

```bash
python deploy_bootstrap.py
python start.py
```

完整启动器使用 Gunicorn，原生 Windows 不适用；Windows 开发可使用 WSL/Linux。面板和维护进程依赖进程环境变量，不应假设仅创建 `.env` 就会自动载入全部配置。`requirements-render.txt` 是依赖需求清单，`deploy_dependencies.json` 是经过校验的部署依赖锁。

## 导入与运行边界

| 项目 | 支持范围 |
| --- | --- |
| 账号 ZIP | 每批最多 50 个；每个 50 MiB，合计 200 MiB；解压校验路径、成员数量和总大小 |
| 手机号文本 | 每批最多 50 个；支持 `手机号----接码API----2FA` 或 `手机号\|接码API\|2FA`，2FA 可省略，API 与 2FA 可交换位置 |
| 代理 TXT | 每批最多 20 个 UTF-8 文件；每个 5 MiB、20,000 条，文件合计 20 MiB；与手动输入一起去重 |
| 代理格式 | 带凭据的 HTTP 代理：`http://user:password@host:port`、省略 `http://` 的形式，或 `host:port:user:password:到期时间戳` |
| 自动代理检测 | 周期 1-1440 分钟，每次 1-50 条；检测启用且未过期的节点，连续失败后按保护规则清理 |
| 部署拓扑 | 当前按单个服务实例设计；代理池写锁协调同实例内的不同进程，不能作为跨实例分布式锁 |

后台任务只会在服务运行时执行。账号配置、Session 和设置持久化；正在执行的网页任务及临时下载结果属于进程临时数据，重启后需重新提交。接码链接轮换改变的是访问令牌，不会修复失效的 Telegram Session。

## 上游与许可证

- 上游项目：[Komorebiehco/GAFBot](https://github.com/Komorebiehco/GAFBot)
- 本项目沿用上游仓库中的 MIT License；新增组件的各自许可证见对应文件。
- 本分支的新增管理面板、Supabase 适配、自动维护与部署配置属于本二开版本。
