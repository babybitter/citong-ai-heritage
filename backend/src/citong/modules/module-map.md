# 模块约定

API/worker 调用模块公开的 service；service 通过 infrastructure 接口持久化；领域规则不依赖 HTTP、UI 或模型供应商。模块间只用显式 service/事件契约，不跨模块读写私有表。

| 模块 | 所有权与后续任务 |
|---|---|
| identity | 账号、服务端会话、成员资格、动作授权；T030、T035–T036 |
| assets | 项目、古建、构件、点位与版本；T031、T045–T046 |
| inspections | 巡检计划、任务、现场观察、提交快照；T032、T047–T052 |
| evidence | 原件、派生图、hash、上传与访问授权；T033、T037、T040、T049 |
| jobs | durable job/attempt、lease、fencing、幂等/outbox；T050 |
| review | 证据补充、专家意见、自审拦截、签认版本；T055–T057、T060 |
| issues | 跨轮次病害、处置、复查与关闭，不覆盖历史观察；T053–T054、T058–T059 |
| knowledge | 来源、发布版本、混合检索与引用，不加载隔离旧库；T067–T074 |
| sop | 模板、实例、步骤、版本与HITL；T084–T090 |
| reports | 编制、复核、发布三方职责、不可变引用；T061–T062、T098 |
| notifications | 站内事件/推送、连接授权、重连；T063、T097；只通知，不承载业务真值 |

目录入口已创建，服务/模型/表没有以空壳冒充完成。确切任务关系以04主表为准；这里是职责索引。
