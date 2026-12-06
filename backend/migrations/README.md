# 数据迁移入口

数据库结构只通过可审核的 Alembic 迁移链变更，不在 API 启动时自动建表。

从 `backend` 目录运行：

```powershell
uv run --locked python -m citong.migrations upgrade head --env-file '<path-to-env-file>'
```

只接受显式指定的环境配置文件，默认 schema 为 `citong`。测试环境须使用数据库名以 `_test` 结尾的 PostgreSQL 实例，每个测试用例创建独占 `ct_test_` 随机 schema 并在结束后仅清理该 schema，禁止将正式业务数据混入测试库。

`0001` 建立平台元数据表，`0002` 增补时间字段并保留已有 key/value（既有行回填迁移事务时间，不冒充历史编辑时间）；后续版本按顺序管理业务表、约束与审计触发器。每个迁移版本头部均说明变更目的、破坏性与恢复策略；回退可能删除新增列或表，针对非独占测试 schema 回退时须提供非空备份文件引用并将文件摘要写入结果。实际恢复流程参见 [运维与恢复指南](../../docs/operations.md)。
