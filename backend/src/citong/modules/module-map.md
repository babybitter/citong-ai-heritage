# 模块约定

API/worker 调用模块公开的 service；service 通过 infrastructure 接口持久化；领域规则不依赖 HTTP、UI 或模型供应商。模块间只用显式 service/事件契约，不跨模块读写私有表。

| 模块 | 职责说明 |
|---|---|
| identity | 账号、服务端会话、成员资格、动作授权 |
| assets | 项目、古建、构件、点位与版本 |
| inspections | 巡检计划、任务、现场观察、提交快照 |
| evidence | 原件、派生图、hash、上传与访问授权 |
| jobs | durable job/attempt、lease、fencing、幂等/outbox |
| review | 证据补充、专家意见、自审拦截、签认版本 |
| issues | 跨轮次病害、处置、复查与关闭，不覆盖历史观察 |
| knowledge | 来源、发布版本、混合检索与引用，不加载隔离旧库 |
| sop | 模板、实例、步骤、版本与HITL |
| reports | 编制、复核、发布三方职责、不可变引用 |
| notifications | 站内事件/推送、连接授权、重连；只通知，不承载业务真值 |
