# 共享 HTTP 契约

FastAPI 的实际注册路由是唯一 HTTP 类型来源。T038 固定的 OpenAPI 版本为 0.2.0、合同标识 T038-v1；T039-v1 在保留既有 10 个操作的基础上新增 2 个真实只读审计 API，共 12 个操作，info.x-audit-contract-version 标识审计扩展。未来上传、任务与专家接口不会通过占位 handler 出现在生成物中。

从仓库根目录进入 backend，使用其冻结环境导出：

    uv sync --frozen
    uv run --frozen python -m citong.api.export_openapi --output ../packages/contracts/openapi.json

再在 packages/contracts 执行：

    pnpm install --frozen-lockfile --ignore-scripts
    pnpm generate
    pnpm check

检查服务端与快照是否漂移时，在 backend 执行：

    uv run --frozen python -m citong.api.export_openapi --output ../packages/contracts/openapi.json --check

标准导出位于 src/openapi.d.ts：paths、components、operations。只通过上述命令生成，不手改 d.ts 或另写业务接口类型。生成类型是编译期合同；网络 JSON 仍须按 unknown 校验身份、项目、版本和响应状态，不能以类型推断代替实际授权。

生成器 openapi-typescript 7.13.0 的 peer 要求 TypeScript ^5.x，因此本包固定 TypeScript 5.9.3。前端既有 TypeScript 6.0.3 不变；两者不是两套业务类型源。tests/consumer-compatibility.ts 直接导入已验 T042 consumer 接口，检查真实生成输出可赋给现有 Session/ProjectPage/Capabilities；另用实际前端编译器验证：

    pnpm --dir ../../frontend exec tsc --noEmit -p ../packages/contracts/tsconfig.json

生成命令与 CLI 依据 [openapi-typescript 官方说明](https://openapi-ts.dev/introduction) 和 [CLI 文档](https://openapi-ts.dev/cli)。依赖精确版本及传递完整性见 pnpm-lock.yaml，生成器只读取本地 OpenAPI，不调用应用服务或数据库。

兼容边界：登录/会话/项目响应保留原裸结构，204 无 JSON body；authorization_version 与 security_version 输出为规范十进制字符串。账号管理 expected_security_version 仍接受历史严格安全整数，但已标 deprecated；新客户端使用字符串。T035 原数值 security_version 响应已改为字符串，此变化必须随版本更新说明，不能在客户端转 Number 丢精度。详细规则、稳定错误码和后继责任见 docs/deliverables/T038/api-contract-conventions.md。


T039 并行交付边界：本版本 OpenAPI/类型位于已验快照内；根 packages/contracts 在 T043 锁定旧输入期间保持 T038，后续由 T044 对已验版本统一集成。审计接口只返回受当前授权约束的元数据，客户端不能通过 actor/project 过滤参数扩大范围；不提供通用审计写入或导出接口。


T040 扩展：在此前 12 个操作上加入 9 个真实存储传输操作（8 条路径，GET/HEAD 共用一条），合计 21 个操作、20 条路径；info.x-storage-contract-version=T040-v1。上传请求/确认/状态/取消/清理、应用下载票据与真实单 Range 下载均有实际处理器；生产域上下文和服务配置缺失仍失败关闭 503，不因此伪称 T047 巡检任务已接通。当前合同另在本 T040 冻结源包内生成，根共享合同等待 T044 集成已验版本。

上传 POST 必须提供唯一 Idempotency-Key，PUT 二进制必须提供规范 X-Upload-Version，下载 GET/HEAD 使用唯一 X-Download-Token，不能使用 query token。会话/Origin/CSRF 沿用既有安全边界；所有下载响应 no-store，当前权/有效期每个 64 KiB 块前重查，已经发送的网络缓冲字节不能召回。201 固定结果、202 待处理与 204 无 body 不混用。
