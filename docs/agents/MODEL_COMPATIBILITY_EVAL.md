# 跨模型兼容性评测

先回答一个问题。同一位玩家拿到同样的可见事实和选项时，两个客户端能否通过同一套决策校验？[评测器](../../backend/eval/model_compatibility.py)每次单独运行 `AgentHarness(LLMActionPlanner(client)).run(request)`。它不自动挂接模型房的记忆服务、领域工具注册表、批量调度、事务写入或引擎结算。

## 用两个本地客户端复现

在仓库根目录安装测试依赖后执行。该用例用固定返回值与本地超时异常，不需要真实账号。

```bash
unset AIWEREWOLF_SQLITE_PATH
python -m pytest tests/test_model_compatibility.py::test_compatibility_runner_keeps_same_request_contract --tb=short
```

[用例](../../tests/test_model_compatibility.py)给两个客户端同一份请求，唯一合法动作是 `vote:P2`。正常客户端直接选中目标，另一个客户端超时后通过确定性降级取得合法选项。两条样本的 `valid_action_rate` 为 1.0，`safe_degradation_rate` 为 0.5，`failure_kinds` 中有 1 次 `timeout`。仅看合法率会漏掉这次调用失败。

## 复用评测接口

下面的函数接收已构造的 [DecisionRequest](../../backend/agent_harness/contracts.py) 和一组[模型客户端](MODEL_NEUTRAL_AGENT.md)。实际传入远程客户端会产生网络调用和潜在费用。保持请求、视角、选项与预算一致，另外记录各客户端工具能力和上下文设置。

```python
from backend.eval.model_compatibility import evaluate_model, summarize_results


def compare_clients(request, clients):
    samples = [evaluate_model(request, client) for client in clients]
    return summarize_results(samples)
```

`evaluate_model` 接受关键字参数 `model_id`、`provider` 来覆盖结果标签，实际执行的仍是传入的客户端。`summarize_results` 汇总所有样本。如需逐模型比较，应先按提供方和模型版本分组。

| 字段 | 读数方式 |
| --- | --- |
| `total_models` | 输入结果条数，同一模型重复执行会重复计数 |
| `action_valid`、`valid_action_rate` | Harness 状态为 `completed` 且返回动作，包括合法降级。引擎是否执行需另查事件 |
| `fallback_used`、`fallback_rate` | 动作元数据中的 `fallback_used` 或 `fallback`。格式修复后正常返回不会因此计为兜底 |
| `safe_degradation_used`、`safe_degradation_rate` | 单独读取安全降级标记，可能与兜底重叠，不能把两项直接相加 |
| `failure_kind`、`failure_kinds` | 读取动作元数据。没有动作时也可能没有分类，需同时检查 `statuses`、`error` 和 `harness_event_types` |
| `latency_ms` | 有效响应元数据的最小值、最大值、均值，未覆盖完整排队、反思和重试耗时 |
| `results` | 每次结果的明细，含选项、动作类型、错误文本和事件类型。对外分享前先脱敏 |

三项比例的分母都是全部输入样本，空集返回 0。无有效延迟时三个统计值均为 `None`。失败分类和状态计数跳过空值。若要统计首次解析成功率、角色规则覆写或发言改写，还需查看[规划器的动作元数据](../../backend/domains/werewolf/planner.py)，本接口没有这些计数。

## 从单步到整局

1. **格式与失败处理**。覆盖文本、工具参数、空响应、非法选项、超时、限流和格式修复，运行[响应测试](../../tests/test_model_response.py)及[规划器测试](../../tests/test_werewolf_planner.py)。
2. **角色隔离**。用[最终模型输入测试](../../tests/test_visibility_final_agent_input.py)确认无权读取的事件未进入请求。分别比较 `direct` 与 `agentic` 时，记录实际工具调用量。
3. **整局行为**。固定角色、牌局、席位和种子，在独立种子集上复核成功率、干预次数、端到端时延和人工评审。[Track B/C 验收说明](../architecture/track-b-c.md)区分规则分、模型评审和跨局建议。

[历史 GLM 记录](../archive/MODEL_VALIDATION_GLM.md)保留当时模型与对局指标。当前可用性、免费额度和延迟需要重新测量。
