# 数据迁移入口

T029建立Alembic版本链，数据库结构只通过可审核迁移改变，不在API启动时自动建表。

从backend目录运行：

```powershell
uv run --locked python -m citong.migrations upgrade head --env-file '../.runtime/infra/development/backend-native.env'
```

只有显式development/test配置可用。默认schema为citong。测试必须选择库名以_test结尾的PostgreSQL，且每个用例创建独占ct_test_随机schema，只清理该schema。禁止将正式数据混入测试。

0001建立平台元数据表，0002增补时间字段并保留已有key/value；既有行回填的是迁移事务时间，不能伪称历史编辑时间。每个版本头部说明目的、破坏性与恢复策略。回退会丢列/表，非独占测试schema必须提供非空备份文件引用，文件hash写入结果；这只是前置防误触，不证明备份可以恢复，真实恢复演练仍由T109承担。失败会返回非零并回滚事务，不能用stamp伪造已迁移。

完整命令、实测和边界见[迁移策略](../../docs/deliverables/T029/database-migration-strategy.md)。
