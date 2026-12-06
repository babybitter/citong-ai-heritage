# 刺桐智护（CitongGuard）运维与恢复指南

## 备份策略

完整备份由以下三部分构成，并在受控隔离目录加密留存：

1. **数据库一致性快照**：导出当前目标 schema（默认 `citong`）完整结构与业务数据。
2. **受控对象存储清单与实体**：同步备份快照所登记全部原始影像、派生图及其 SHA-256 摘要。
3. **受控运行配置**：应用私有配置文件与认证密钥交由专用密钥管理库独立备份，不随代码或镜像明文存放。

每次数据库结构升级前均应先行完成全量备份并保留可追溯记录；若备份流程失败，应保留现场失败信息及告警记录，待确认问题解除后再重跑。

## 备份与还原核验工具

通过 [recovery.py](../infra/recovery.py) 在隔离目标上执行备份生成与完整性还原校验：

```powershell
python infra/recovery.py backup --env-file <private-env-file> --schema citong --directory <backup-output-dir>
python infra/recovery.py restore --env-file <private-env-file> --directory <backup-output-dir>
```

`restore` 流程按以下顺序校验一致性：

- 先核对备份清单摘要，再在隔离验证库与验证桶中执行数据库还原与对象回填。
- 逐表比对记录行数，逐对象比对元数据及二进制 SHA-256 摘要。
- 针对恢复库中仍处于 `queued` 状态的持久作业执行安全重投校验；历史已完成作业、等待人工签认节点及已发布报告版本保持幂等与不可变边界。

定期备份任务可基于 [scheduled_backup.py](../infra/scheduled_backup.py) 接入主机定时调度，并在目标值班责任人、保留周期与异地存储权限确认后启用。

## 监控与告警阈值

[monitor.py](../infra/monitor.py) 读取 [monitor-policy.json](../infra/monitor-policy.json) 定义的阈值策略，覆盖服务接口、基础设施健康、异步任务队列及业务积压情况：

| 指标 | 判定条件 | 阈值 | 责任角色 |
|---|---|---:|---|
| `http_error` | 高于 | `0` | OPS |
| `http_ms` | 高于 | `2000` | OPS |
| `database_unavailable` | 高于 | `0` | OPS |
| `queue_unavailable` | 高于 | `0` | OPS |
| `storage_unavailable` | 高于 | `0` | OPS |
| `business_probe_unavailable` | 高于 | `0` | OPS |
| `oldest_ready_seconds` | 高于 | `120` | OPS |
| `expired_worker_leases` | 高于 | `0` | BE |
| `failed_visual_jobs_1h` | 高于 | `0` | AI |
| `overdue_human_steps` | 高于 | `0` | PM |
| `storage_free_bytes` | 低于 | `1073741824` | OPS |
| `storage_volume_probe_unavailable` | 高于 | `0` | OPS |

## 账号管理与角色分工

- **账号密码开通与重置**：首建真实账号需确认实体 UUID、登录名及启用状态后，由运维人员在交互终端执行受控命令初始化或重置密码（重置将撤销既有活跃会话）：

```powershell
python -m citong.modules.identity.credential_admin reset-password --env-file <private-env-file> --account-id <account-uuid>
```

- **权限职责分离**：
  - **项目管理人员**：维护古建构件、固定观察点编码、项目成员权限及分派巡检任务。
  - **巡检员**：在分派任务下提交现场观察记录与原始全景/环境/细部影像证据。
  - **独立文保专家**：审查原图、标注、历史观测对照及知识引用，执行采纳、纠正、驳回或要求补证并留存签认依据；模型评分或规则结果不可替代专家结论。
  - **报告编制与发布人员**：基于已签认快照编制、审核与发布不可变版本巡检报告，支持版本修订与历史回溯。

## 故障应急处置

- 当网络或服务端短暂中断时，现场应先行本地受控留存原始采集影像与观察备注，待恢复连接并重新登录后核对已保存任务、证据清单与报告草稿版本，借助幂等提交机制避免重复记录。
- 服务恢复后先检查监控状态与数据库/对象存储连通性，再放开人工签认与报告发布操作。
