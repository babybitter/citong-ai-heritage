# 本地与部署基础设施

T027已提供隔离的原生 PostgreSQL/S3 开发环境和待运行的 Docker Compose 配置。
完整步骤、版本、目录、验证及未完成边界见 [T027运行手册](../docs/deliverables/T027/infrastructure-development-runbook.md)。

从仓库根目录启动已核验的 Windows 原生服务：

```powershell
python infra/dev_services.py start --env development
python infra/dev_services.py start --env test
```

原生数据库/对象服务分别为 54329/18333 与 54330/28333；密码配置只保存在忽略的 `.runtime/infra/<环境>/backend-native.env`，不可输出或提交。
Windows PostgreSQL不兼容本仓库中文根路径，原生运行工具与数据默认放在当前用户 `%LOCALAPPDATA%/CitongZhihu/infra`，可由 `CITONG_NATIVE_RUNTIME` 指定独占ASCII目录。没有修改全局PATH、系统服务或Windows功能。

Redis尚未启动；容器数据库/对象持久化依用户决定暂缓。因此`/api/health/ready`仍为503，并分别显示数据库、存储与队列状态；这不是业务API已就绪的声明。
停止指定原生环境（保留数据）：`python infra/dev_services.py stop --env test`。
