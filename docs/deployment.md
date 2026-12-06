# 刺桐智护（CitongGuard）生产部署指南

## 部署拓扑

生产环境通过同一 HTTPS 反向代理对外暴露静态前端资源（`frontend/dist/`），并将 `/api` 请求转发至监听回环地址的 FastAPI 服务。API 进程与独立持久化 Worker 共用相同应用版本、PostgreSQL 业务数据库、Redis 队列与受控 S3 兼容对象存储桶。

- 浏览器仅可访问业务 API 路由与已鉴权的静态资源；密钥与服务凭据只注入服务端运行环境，禁止进入前端构建产物或代码仓库。
- TLS 证书绑定、反向代理路由、`CITONG_AUTH_PUBLIC_ORIGIN` 与专属服务主体按目标部署环境单独配置与登记。
- 生产构建与运行时参考配置见 [生产配置示例](production-configuration.example.json)。

## 生产配置要求

生产环境启动及预检脚本强制核对以下基线：

1. **环境与会话安全**：设置 `CITONG_APP_ENV=production`、`CITONG_AUTH_ENABLED=true`、`CITONG_AUTH_SECURE_COOKIE=true`，配置 `https://` 协议的 `CITONG_AUTH_PUBLIC_ORIGIN`，并注入独立的 `CITONG_AUTH_CSRF_KEY` 与 `CITONG_AUTH_RATE_KEY`。
2. **数据与存储隔离**：使用独立于开发及测试环境的 PostgreSQL 数据库（默认 schema `citong`）、S3 桶及 Redis 队列；S3 仅允许受控服务端凭证读写，下载访问通过短期校验票据放行。
3. **可选扩展控制**：生产环境默认关闭 `CITONG_VIDEO_EXTENSION_ENABLED` 与 `CITONG_VISION_RESEARCH_ENABLED`；前端构建对应设置 `VITE_CITONG_VIDEO_ENABLED=false`、`VITE_CITONG_ASR_ENABLED=false`、`VITE_CITONG_SPATIAL_ENABLED=false`（未启用的扩展由服务端与前端配置共同关闭）。

## 构建发布制品

使用受控发布打包工具将锁定依赖源码、数据库迁移脚本、构建后前端资源及运维脚本输出至仓库外部目录：

```powershell
pnpm --dir frontend build
python infra/package_release.py --output <external-archive-path.zip>
```

打包脚本仅收编生产运行必需目录与锁定清单，并记录逐文件清单与摘要。

## 上线预检与启动顺序

在已注入正式配置的目标主机按以下顺序执行：

1. **数据库备份与迁移**：升级前先按 [运维与恢复指南](operations.md) 完成既有数据库与对象存储一致性备份，再执行：

```powershell
python -m citong.migrations upgrade head --env-file <private-env-file>
```

2. **生产预检**：验证环境标识、HTTPS 源与安全 Cookie、数据库连接与迁移版本 `head`、对象存储可达性及 Redis 队列可用性：

```powershell
python infra/preflight.py --env-file <private-env-file> --require-production
```

3. **服务启动与核验**：分别拉起 `python -m citong.api` 与 `python -m citong.worker --loop`，验证健康检查、账号认证登录、受控证据读取及核心巡检/复核/报告链路。

> 注：本平台测试与开发演示种子工具严格限制在授权开发/测试环境，生产模式禁止执行演示数据导入，空库无默认管理员密码；首个正式账号与项目授权需由有权运维人员通过受控命令登记。
