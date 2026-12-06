# 刺桐智护（CitongGuard）

> 面向砖石古建文物保护团队的预防性保护巡检、现场取证、专家复核与报告发布平台。

将分散的现场拍照、口头记录与多轮复查整合为可追溯的协作流程——保留原图摘要与历史对照，并严格区分系统辅助线索与具备资质的文保专家签认。

---

## 功能特性

- **文物档案与点位管理**：统一维护保护项目、古建构件与固定观察点编码，保存可追溯修订版本。
- **巡检计划与现场取证**：支持巡检分派、全景/环境/细部三类原图受控上传与幂等提交。
- **长期病害与复查闭环**：跨轮次关联同一构件的观测变化，跟踪补证要求与固定点位对照复拍。
- **独立专家复核签认**：巡检员与复核专家职责分离；自动规则与辅助视觉结果仅作阅读参考，不替代专家结论或结构安全鉴定。
- **工作流、知识库与报告**：内置版本化知识检索、持久化 SOP 审批节点，以及基于已签认快照生成的不可变巡检报告。
- **生产运维与灾备工具**：内置部署预检、发布打包、数据库/对象存储一致性备份还原与阈值监控检查。

---

## 快速开始

### 前置条件

- **Python** `3.12.7` + [uv](https://docs.astral.sh/uv/)
- **Node.js** `>=20.19.0`（推荐 `25.8.0`）+ `pnpm@11.13.0`
- **完整持久化业务可选依赖**（仅探活与界面预览可先跳过）：PostgreSQL `17.12`、SeaweedFS `4.56`（S3 存储）、Redis `8.12.0`

### 1. 安装依赖

在仓库根目录执行：

```powershell
uv sync --project backend --frozen
pnpm --dir packages/contracts install --frozen-lockfile --ignore-scripts
pnpm --dir frontend install --frozen-lockfile --ignore-scripts
```

### 2. 启动最小服务（API + 前端界面）

从 `backend` 目录加载示例配置并启动后端服务（默认开启免库健康探活）：

```powershell
Copy-Item backend/.env.example backend/.env
cd backend
uv run --locked python -m citong.api --port 8000
```

另开终端在仓库根目录启动前端开发服务器（访问 `http://127.0.0.1:5173`，自动将 `/api` 代理到 `127.0.0.1:8000`）：

```powershell
pnpm --dir frontend dev
```

> 如需运行登录、数据持久化、影像上传与异步任务队列，请先按 [基础设施说明](infra/README.md) 启动 PostgreSQL、SeaweedFS 与 Redis 并执行数据库迁移。

---

## 最小可用示例

在仓库根目录运行下面这条独立命令（无需启动数据库、对象存储或 Redis），即可直接验证后端应用实例化、路由注册及健康检查接口：

```powershell
# Windows PowerShell（Linux / macOS 可使用: CITONG_APP_ENV=development CITONG_AUTH_ENABLED=false uv run ...）
$env:CITONG_APP_ENV='development'; $env:CITONG_AUTH_ENABLED='false'
uv run --project backend --locked python -c "from fastapi.testclient import TestClient; from citong.main import app
with TestClient(app) as c:
    print('live:', c.get('/api/health/live').status_code, c.get('/api/health/live').json())
    print('ready:', c.get('/api/health/ready').status_code, c.get('/api/health/ready').json())"
```

预期输出：

```text
live: 200 {'status': 'ok', 'service': 'citong-api', 'stage': 'foundation'}
ready: 503 {'status': 'not_ready', 'scope': 'infrastructure_only', 'business_ready': False, 'dependencies': {'database': {'status': 'not_configured', 'code': 'database_configuration_missing'}, 'storage': {'status': 'not_configured', 'code': 'storage_configuration_missing'}, 'queue': {'status': 'not_configured', 'code': 'queue_configuration_missing'}}}
```

若已启动 `python -m citong.api --port 8000`，也可以直接访问：

- 存活探针：`http://127.0.0.1:8000/api/health/live`
- 交互式 API 文档：`http://127.0.0.1:8000/docs`（OpenAPI 描述位于 `/api/openapi.json`）

---

## 配置说明

后端通过 `CITONG_` 前缀环境变量（或在 `backend/` 目录下放置 `.env`）配置运行参数，生产完整示例见 [production-configuration.example.json](docs/production-configuration.example.json)。

| 变量名 | 示例 / 默认值 | 说明 |
|---|---|---|
| `CITONG_APP_ENV` | `development` | 必填，可选 `development` / `test` / `production` |
| `CITONG_AUTH_ENABLED` | `false` | 是否启用服务端会话认证与项目权限校验 |
| `CITONG_AUTH_PUBLIC_ORIGIN` | `http://127.0.0.1:5173` | 浏览器访问源；`production` 模式须为 `https://` |
| `CITONG_AUTH_SECURE_COOKIE` | `false` | Cookie 安全属性，必须与访问源协议一致 |
| `CITONG_AUTH_CSRF_KEY` / `RATE_KEY` | Base64 编码 32 字节密钥 | 开启认证时必填，用于 CSRF 与限流签名 |
| `CITONG_DATABASE_URL` | `postgresql://...` | PostgreSQL 连接串；生产禁止指向开发库或 `_test` 库 |
| `CITONG_REDIS_URL` | `redis://...` | Redis 队列连接串（Worker 与持久化作业使用） |
| `CITONG_S3_ENDPOINT` / `BUCKET` / `ACCESS_KEY` / `SECRET_KEY` | — | S3 兼容对象存储连接参数与访问凭证 |
| `CITONG_VIDEO_EXTENSION_ENABLED` | 开发默认 `true` / 生产默认 `false` | 是否启用视频抽帧可选扩展 |
| `CITONG_VISION_RESEARCH_ENABLED` | `false` | 研究用视觉模型开关；`production` 模式禁止启用 |
| `CITONG_API_TARGET` | `http://127.0.0.1:8000` | 前端本地开发 `/api` 代理地址（见 [frontend/.env.example](frontend/.env.example)） |

- **前置约束**：数据库表结构不在 API 启动时自动创建，须先运行 `uv run --project backend --locked python -m citong.migrations upgrade head --env-file <env-file>`。
- **生产部署与运维**：拓扑要求、打包发布、上线预检（`infra/preflight.py`）、备份还原与告警阈值详见 [部署指南](docs/deployment.md) 与 [运维与恢复指南](docs/operations.md)。

---

## 项目结构

```text
.
├── backend/              # FastAPI 后端服务、Worker 与 Alembic 数据库迁移
│   ├── migrations/       # 数据库迁移链与版本脚本（0001–0037）
│   └── src/citong/       # api（路由）、modules（业务领域）、infrastructure、worker
├── packages/contracts/   # 由 OpenAPI 自动生成的共享 TypeScript HTTP 契约
├── frontend/             # Vue 3 + TypeScript + Element Plus 前端工作台与构建脚本
├── infra/                # Compose 编排、预检、发布打包、备份恢复与监控脚本
└── docs/                 # 生产部署拓扑、配置示例与运维恢复手册
```

---

## 常见问题

**Q：为什么接口服务能打开，但 `/api/health/ready` 返回 `503 not_ready`？**
未配置或未启动 PostgreSQL、SeaweedFS 与 Redis 时，服务仅保证 `/api/health/live` 存活探活可用，`/api/health/ready` 会明确报告缺失的基础设施项。请先按 [基础设施说明](infra/README.md) 启动本地服务并配置环境变量。

**Q：启动后端后提示找不到业务表或关系不存在怎么办？**
本工程禁止在应用启动时自动建表，所有结构变更通过显式 Alembic 迁移完成，参见 [数据迁移说明](backend/migrations/README.md)。

**Q：空数据库启动后如何获取首个可登录账号？**
出于安全边界，空库没有默认管理员账号或内置密码。请由运维人员在受控环境初始化身份记录后，通过 [运维与恢复指南](docs/operations.md) 中的 `citong.modules.identity.credential_admin reset-password` 命令设定登录口令。

**Q：修改后端接口后前端提示类型校验不匹配怎么同步？**
依次在根目录执行契约导出与前端生成命令（详见 [共享契约说明](packages/contracts/README.md)）：

```powershell
uv run --project backend --locked python -m citong.api.export_openapi --output packages/contracts/openapi.json
pnpm --dir packages/contracts generate
node frontend/scripts/generate-contract-runtime.mjs
```

---

## 贡献方式

提交代码前请先运行对应格式检查、类型校验、契约核对及前端构建（`pnpm --dir frontend build`）。所有 Git Commit 与 PR 描述均需使用英文并遵循 Conventional Commits 1.0.0，具体要求请查阅 [CONTRIBUTING.md](CONTRIBUTING.md)。

---

## 许可证

本仓库根目录尚未附带项目级 `LICENSE` 文件。前端所使用的第三方开源组件及衍生界面授权文本归档于 [frontend/LICENSES/](frontend/LICENSES/)（含 `Art-Design-Pro` 的 MIT 许可与 `Lucide Icons` 的 ISC / MIT 许可）；前后端依赖包及生产部署依赖（PostgreSQL、SeaweedFS、Redis）分别适用各自锁文件及上游发行版许可协议。
