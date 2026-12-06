# 开发与部署基础设施

本目录提供数据库、对象存储、队列编排以及生产预检、发布打包、灾备恢复与运行监控工具。

## 本地依赖拓扑

本地 `development` 与 `test` 环境分别运行独立的 PostgreSQL（基于 [compose.yaml](compose.yaml) 固定摘要 `17.12`）、SeaweedFS S3 对象存储及本地 Redis 队列服务：

| 环境 | PostgreSQL | S3 | Redis | 配置路径 |
|---|---:|---:|---:|---|
| development | 54329 | 18333 | 6379 | `.runtime/infra/development/backend-windows.env` |
| test | 54330 | 28333 | 28380 | `.runtime/infra/test/backend-windows.env` |

在仓库根目录准备本地依赖配置并启动数据库与对象存储容器：

```powershell
foreach ($profileName in 'development','test') {
    python infra/dev_services.py prepare --env $profileName
    docker compose --env-file ".runtime/infra/$profileName/compose.env" -f infra/compose.yaml up -d --wait database storage
}
```

## 数据库迁移与 Worker 检查

从仓库根目录针对显式环境配置文件执行迁移和队列就绪检查：

```powershell
$envFile = (Resolve-Path '.runtime/infra/development/backend-windows.env').Path
backend/.venv/Scripts/python.exe -m citong.migrations upgrade head --env-file $envFile
backend/.venv/Scripts/python.exe -m citong.worker --check --env-file $envFile
```

在 `backend` 目录使用有效配置运行 API（`python -m citong.api`）与持久化 Worker（`python -m citong.worker --loop`）。新检出环境首次使用前需显式注入独立数据库、Redis、S3 与安全密钥配置，认证账号、项目与授权均按受控运维流程登记，禁止混用测试配置与生产数据。

## 生产发布与运维工具

- `infra/preflight.py`：生产/本机上线前预检（校验环境名、HTTPS 源与安全 Cookie、数据库及迁移 `head`、对象存储、Redis 队列与 Worker）。
- `infra/package_release.py`：按清单构建生产发布包，校验输入文件完整性并输出产物列表。
- `infra/recovery.py`：生成数据库与对象存储一致性备份包并执行独立库还原校验与队列重投核对。
- `infra/scheduled_backup.py`：面向计划任务的周期性备份封装与告警联动。
- `infra/monitor.py` 与 `infra/monitor-policy.json`：服务健康、队列积压、Worker 租约、逾期人工节点与存储余量阈值检查。

详细生产拓扑与运维说明请参阅 [部署指南](../docs/deployment.md) 与 [运维与恢复指南](../docs/operations.md)。
