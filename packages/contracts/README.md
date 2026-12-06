# 共享 HTTP 契约

FastAPI 实际注册路由是唯一 HTTP 类型来源。当前基线导出 OpenAPI `0.2.0`（171 条路径、187 个操作），覆盖身份认证、项目授权、审计、对象存储、古建档案、巡检观测、病害问题、专家复核与签认、追踪闭环、报告发布、通知统计、知识检索、SOP 工作流、辅助视觉与可选视频扩展等核心接口。没有实际处理器的占位接口不进入生成物。

从仓库根目录使用冻结依赖生成和校验：

```powershell
uv run --project backend --locked python -m citong.api.export_openapi --output packages/contracts/openapi.json
pnpm --dir packages/contracts generate
pnpm --dir packages/contracts check
node frontend/scripts/generate-contract-runtime.mjs
uv run --project backend --locked python -m citong.api.export_openapi --output packages/contracts/openapi.json --check
pnpm --dir frontend exec tsc --noEmit -p ../packages/contracts/tsconfig.json
```

首次安装依赖：

```powershell
uv sync --project backend --frozen
pnpm --dir packages/contracts install --frozen-lockfile --ignore-scripts
```

标准输出 `src/openapi.d.ts` 导出 `paths`、`components` 与 `operations`，`frontend/src/services/contract-runtime.ts` 由脚本自动生成错误目录与契约版本常量。禁止手工修改生成物或另行维护平行接口类型；客户端解析网络响应时仍需对身份、项目归属、版本号与状态执行运行时校验，编译期类型不能替代服务端授权。

`openapi-typescript` `7.13.0` 的 peer 依赖要求 TypeScript `^5.x`，本包使用锁定的 TypeScript `5.9.3`，前端包使用 TypeScript `6.0.3`；所有版本及依赖完整性均由各自锁文件固定。

## 兼容与安全边界

- **版本字符串与 CAS**：`authorization_version`、`security_version` 及各业务实体修订版本统一以规范十进制字符串输出，避免 JavaScript 整数精度丢失；账号管理接口 `expected_security_version` 保留兼容旧整数输入（已标记 `deprecated`），其余并发控制版本字段仅接受规范十进制字符串。
- **响应信封与幂等**：认证与项目核心接口保留原有响应结构，`204` 响应无 JSON body；对象上传、分片确认、档案写入及关键状态迁移需携带唯一 `Idempotency-Key`（同键异体返回 `409`）。
- **受控存储与数据激活**：二进制上传使用规范 `X-Upload-Version`，下载票据与单 Range 读取使用 `X-Download-Token` 请求头（禁止通过 query 参数传递令牌）；默认新建记录为 `user_provided` 草稿，禁止客户端伪造来源类型或专家签认状态。
