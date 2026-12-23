# 接入和替换模型

替换模型时先检查三个边界。引擎定义角色视角与合法动作，模型客户端负责协议转换，Harness 负责在预算内取得并校验一个选择。模型没有直接写入游戏状态的接口。

[模型房自主决策](AUTONOMOUS_DECISIONS.md)说明哪些选择由玩家决定，以及如何验证模型没有被程序改票。

## 模型房如何选择客户端

[运行时](../../backend/application/agents/harness_runtime.py)接收服务端已解析的配置。下面描述 `build_harness_runtime` 中的行为。对外开放的配置项和部署要求见[运维说明](../architecture/operations.md)。

1. 为每个座位复制配置，用 `role_models` 中匹配角色值或枚举名的字段覆盖通用配置。
2. 合并后如果 `provider`、`model`、`api_key`、`base_url` 均未指定，且模型池非空，按对局种子从池中选择。池来源依次为 `model_pool`、`MODEL_POOL`、`DOUBAO_MODEL_POOL`。建议写成 `provider:model`，无前缀的条目按 `dsv4flash` 解释。
3. [客户端工厂](../../backend/llm/__init__.py)按提供方创建客户端。客户端明确返回 `available=False` 时，运行时在对局初始化阶段报错。这个阶段还没有可供模型选择的动作。
4. 明确配置的 `tool_calling` 优先，否则读取客户端的 `supports_tool_calling`，缺失时关闭。模型名不参与判断。`harness_mode` 控制可使用的技能和查询次数，两者相互独立。

不要将密钥写入仓库、前端参数、测试样本或评测报告。已配置的模型名称只说明路由目标，价格、免费额度和账号访问范围以提供方当前实际状态为准。

## 客户端契约

[ModelClient](../../backend/agent_harness/model.py) 声明 `provider`、`model`、`supports_tool_calling` 与同步方法 `complete(messages, **kwargs)`。兼容入口 `complete_chat` 优先调用 `complete`，缺失时尝试 `chat_sync`，返回值须为字典。客户端负责将 `temperature`、`max_tokens`、`thinking`、`request_timeout_seconds` 及可选的工具参数转换为上游接口接受的格式。

[响应标准化](../../backend/agent_harness/response.py)读取 `choices[0].message`。`content` 可以是字符串或内容块列表。工具参数可以是 JSON 字符串或已解析的对象。以下示例假定请求中已包含 `vote:P2` 这个选项。

```json
{
  "choices": [{
    "message": {
      "role": "assistant",
      "content": "{\"option_id\":\"vote:P2\",\"response\":{},\"reasoning\":\"公开承诺与上一轮投票不一致\"}"
    }
  }]
}
```

支持工具时，可通过 `submit_action` 提交相同的三个字段。若只有提交工具，规划器要求使用它。可选的策略说明或证据工具也存在时，规划器使用 `auto`。控制调用仍需通过[能力检查](../../backend/agent_harness/policy.py)。

[逐步模型评审](../../backend/eval/llm_judge.py)有一项额外要求。它直接调用 `chat_sync`，因此仅实现 `complete` 的客户端通过决策测试后，还需单独验证赛后模型评审。

## 从返回值到动作

```mermaid
flowchart TD
    M[客户端返回文本或工具选择] --> P[解析为 ActionSelection]
    P --> V{符合当前合法选项吗}
    V -->|否且预算允许| Repair[一次小上下文修复]
    Repair -->|通过| Policy[检查公开发言，旧版另查角色策略]
    V -->|是| Policy
    Repair -->|仍失败| F[尝试确定性动作并重新校验]
    Err[调用异常] --> F
    F -->|通过| Policy
    F -->|无合法结果| Stop[返回失败状态]
    Policy --> End[交由引擎映射与结算]
```

图中画的是最终选择路径。工具查询和多步预算见 [Harness](AGENT_HARNESS_V2.md#模式和预算)。接入新客户端时至少核对一次正常响应、一次非法选项和一次调用失败，检查下表字段能否解释实际执行结果。

[规划器](../../backend/domains/werewolf/planner.py)把文本或工具参数转为 `ActionSelection`。无响应字段的封闭选项会清空 `response`，其余选项仅保留已声明字段。[动作校验器](../../backend/agent_harness/validation.py)核对 `option_id`，从选项本身取得动作类型和目标参数。校验器支持对象必填项与额外字段、枚举、字符串长度、数值范围、数组长度和递归元素校验。新增响应约束时先核对已实现的 Schema 子集。

| 情况 | 实际处理 | 可核对的字段 |
| --- | --- | --- |
| 部分截断的 JSON 可恢复合法选择 | 尝试本地语法恢复，随后校验 | `syntax_recovered` |
| 初次解析或动作校验失败 | 用剩余时间请求一次小上下文修复，仅提供合法选项和响应要求 | `repair_used`、`repair_error` |
| 模型调用异常或修复失败 | 尝试按合法选项构造确定性动作，仍需校验 | `fallback_used`、`safe_degradation_used`、`failure_kind` |
| 旧版角色策略触发，或公开发言未通过审查 | 按[策略层](WEREWOLF_STRATEGY.md)处理并留痕 | `policy_overridden`、`speech_rewritten` 等 |
| 超出运行预算、能力检查失败或最终无合法动作 | 检查 Harness 状态与事件，失败结果无法直接映射为决策 | `status`、`error`、`events` |

`classify_model_error` 根据异常类别和文字区分 `timeout`、`rate_limit`、`authentication`、`transport`、`provider_error`。这些是排查入口，不能代替上游响应的实际原因。传输重试、格式修复和任务重试分别消耗不同预算。不要把任一重试次数当成整局调用次数。

## 验收

```bash
unset AIWEREWOLF_SQLITE_PATH
python -m pytest tests/test_model_contract.py tests/test_model_response.py tests/test_werewolf_planner.py tests/test_agent_harness.py --tb=short
```

先用[跨模型兼容性评测](MODEL_COMPATIBILITY_EVAL.md)固定输入，确认模型能自主给出有效选择。再用[正式模型房路径](AGENT_HARNESS_V2.md)验证最终执行、投票调度、恢复和赛后任务。
