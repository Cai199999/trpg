# 角色 Agent 流式输出（SSE）

> 版本：v0.3.18  
> 更新：2026-12-08  
> 状态：已实现  
> 关联：`30_character_generation_policy.md`、`31_character_agent_trace.md`、`33_character_agent_stability.md`

## 1. 结论

角色 Agent 新增 `POST /api/v1/me/characters/chat/stream`：

- 模型逐块返回时，先把 `reply` 文本增量推给前端，降低主观等待；
- 流结束后仍走与非流式完全一致的后处理与 trace 记录；
- `done` 事件携带的 JSON 与非流式 `/me/characters/chat` 响应同构；
- 流不可用时前端自动退回整包接口，行为不退化。

本轮是真正的 token 增量，不是“阶段占位”。

## 2. 事件协议

`Content-Type: text/event-stream`，每帧标准 SSE：

```text
event: status
data: {"stage": "thinking", "label": "正在理解你的设定…"}

event: delta
data: {"text": "好，老水手"}

event: status
data: {"stage": "finalizing", "label": "正在整理角色卡…"}

event: done
data: {"agent": "character_agent", "reply": "...", "sheet": {...}, "trace": {...}}
```

| 事件 | 触发 | 语义 |
| --- | --- | --- |
| `status` | thinking / reasoning / fallback / finalizing | 仅用于更新等待文案，不承载业务数据 |
| `delta` | 流式模型每块 | reply 字段已能安全解码的增量；可能为空串 |
| `done` | 收尾完成 | 最终结果，结构与非流式接口一致 |
| `error` | 流内不可恢复错误 | 当前降级路径不触发，前端预留 |

约束：

- `delta` 只包含 `reply` 字段，不推送原始 JSON、sheet 或隐藏字段；
- v4 推理模型的 `reasoning_content` 只触发一次 `status(reasoning)`，
  思维链正文不会进入事件流；
- 模型返回的 JSON 尚未闭合时，只输出已经完整的转义序列；
- 代理对（emoji）必须高位与低位同时到达才输出，避免非法 UTF-8；
- `done.reply` 可能比 delta 拼接略长：服务端会追加技能点说明等派生文本，
  前端以 `done.reply` 为最终正文。

## 3. 服务端流程

```text
请求上下文内（同步）
  └─ _prepare_chat：档案校验、表单/规则准备
  校验失败 → 普通 JSON 错误（不会先建立 200 流）

SSE 迭代
  ├─ status(thinking)
  ├─ 模型流式调用（stream=true, stream_options.include_usage）
  │    └─ partial_string(累积文本, "reply") → delta
  ├─ 非流式后处理（合并 sheet、补技能、点数校验、warnings）
  ├─ status(finalizing)
  ├─ 头像工具 / 姓名兜底 / trace 记录 / 成本计算
  └─ done(最终结果)
```

- 同步与流式共用 `_build_deepseek_request` 与 `_postprocess_model_output`，
  避免两套 prompt 与两套校验漂移；
- 流式响应缺少 `usage` 时按既有 `estimate_tokens` 口径估算，并在
  `usage.estimated` 标记；
- 模型流在输出前失败、或未按 JSON 格式输出时，降级到 Mock，
  trace 记录 `source=fallback_to_mock` 与错误摘要；
- 降级路径会用一次 `delta` 补齐正文，前端无需区分“是否真的流过”。

## 4. 前端行为

1. 发送后先显示 `正在理解你的设定…`；
2. 第一个 `delta` 到达时清空占位，逐字追加；
3. `finalizing` 状态覆盖为 `正在整理角色卡…`；
4. `done` 用最终 `reply` 替换正文，并渲染 warnings、trace 元信息；
5. 流式请求失败（非 2xx、非 event-stream、连接中断）时自动回退到
   `POST /me/characters/chat`，保证旧浏览器或代理环境仍可用。

## 5. Portal 反代

Portal（8900）按 `X-Mode` 转发请求，原先会把上游响应整包读完后返回，
SSE 会被重新缓冲。现在 Proxy 改为：

- 上游 `content-type` 为 `text/event-stream` 时返回 `StreamingResponse`，
  用 `aiter_bytes()` 边收边转，连接与客户端生命周期绑定；
- 其他响应仍整包读取后返回，行为与旧实现一致；
- 转发 `Cache-Control: no-cache` 与 `X-Accel-Buffering: no`。

真实链路验证：Portal 8900 → CoC 8901，首个 delta 3.08s 到达，
完整结果 6.51s，确认没有一次性缓冲。

## 6. 测试

- `tests/test_character_agent_stream.py`：
  - 增量字符串提取跨分片、转义、emoji、代理对；
  - Mock 路径 `delta == done.reply`；
  - 模型路径 delta 拼接等于模型 reply，done 携带 sheet/usage；
  - 流前失败降级 `fallback_to_mock`；
  - 未知档案返回普通错误而非 200 流。
- 真实模型冒烟：首个 delta 约 1.5s 到达，完整结果约 4.6s。

## 7. 口径与缺口

- 仅角色 Agent 接入流式；GM 叙事仍走现有引擎链路；
- 不做 token 级计费实时展示，成本仍以最终 trace 为准；
- 未做客户端断线续传；重发由用户触发；
- `error` 事件协议已预留，但当前异常统一走降级，不中断会话。
