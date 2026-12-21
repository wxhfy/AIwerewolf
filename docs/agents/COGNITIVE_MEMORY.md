# 角色认知记忆

以预言家为例，自己的查验、另一位玩家声称的查验和根据发言推断的嫌疑分别存放。即使两人听到同一段发言，各自的推断也可能不同。替换模型时，角色能掌握的事实仍由[玩家视角](../../backend/engine/visibility.py)和[请求适配器](../../backend/domains/werewolf/decision_adapter.py)决定。

## 从事件到记忆

```mermaid
flowchart TD
    V[本席可见的新增事件] --> F[亲历事实，如自己的查验]
    V --> C[公开声明，如他人报查验]
    C --> I[结合历史形成推断]
    F --> S[本局本席的记忆]
    C --> S
    I --> S
    S --> W[检索相关情景与当前目标]
    W --> B[上下文预算与裁剪]
    Tip[本局冻结的跨局建议] -->|按角色和阶段| B
    B --> P[本次模型输入]
```

例如 3 号说「我验了 5 号」，其他玩家可记下这条声明并据此推断，不能获得 3 号的私有查验结果。检查信息泄露时，从 `visible_history` 逐层对照记忆投影和裁剪后的提示。跨局建议来自[另一路审核](../architecture/track-b-c.md#跨局建议)，不能补充本局隐藏身份。

[ActorMemoryService](../../backend/agent_memory/service.py) 按 `(episode_id, actor_id)` 查找当前状态。未命中缓存时先从[数据库](../../backend/agent_memory/repository.py)加载，找不到才建立空记忆。[归纳器](../../backend/agent_memory/reducer.py)执行以下步骤。

1. 对跨天的状态施加衰减，结合当前可见名单和已知同伴更新关系。只吸收本席 `visible_history` 中 `seq > last_event_seq` 的事件，按序号排序后逐条推进游标。看不见的事件会造成序号间隔，不能仅凭间隔判断丢失。
2. 编码亲历事件，提取声明、承诺和矛盾，更新信念、证据、关系和情绪。公开阶段摘要跳过私有事件。解析与检索由本地规则执行，不产生模型调用。
3. 刷新目标和工作记忆，按相关性、重要性、时效、目标和情绪检索情景。先处理完整的新增可见事件，再按序号截取近期窗口供规划器使用。
4. 运行结束后，只有 `completed` 且有动作的结果会追加自身行动。模型选择仍需经过引擎结算。判断实际发生了什么，查看执行事件。

[默认配置](../../configs/cognitive_memory.yaml)版本为 `cognitive-memory-v1`。情景最多保留 96 条，声明和证据边各保留最近 192 条。近期事件、检索情景、工作记忆的基础数量分别为 10、5、5。[动态配置](../../backend/agent_memory/config.py)会按人格与情绪调整窗口和检索权重。配置版本、状态变更计数 `version` 与事件游标 `last_event_seq` 用途不同。

## 如何核对一次改口

2 号先说「我投三号」，后来问「你为什么改票？」。这句反问没有撤票。若他又说「我改投 5 号」，只拿后一次表态和当天首轮放逐明票核对。本人明确撤回后不追责。投给警长候选人、平票加赛、隔日改投都不算食言。履约只会增加一点信任，无法证明阵营。见[报票解析](../../backend/domains/werewolf/pledges.py)和[记忆回归](../../tests/test_agent_memory.py)。

同一个人反复指控同一目标不会反复增加证据，自己说过的话也不会成为独立佐证。若报验与本席亲验或已知队友冲突，只影响本席的判断。其他席位不会凭空获得冲突原因。

归纳器按事件序号处理增量，按事件发生日衰减。近期窗口滚动时优先保留最新亲验对应的情景，并在信念中保存结构化的 `private_result`。重启后可按事件序号、本人和目标恢复已验结果。旧档若只有自然语言摘要，不能据此生成阵营结论。

## 模型最终看到了什么

[上下文构造器](../../backend/domains/werewolf/context.py)将玩家状态投影到 `werewolf.decision_context.v1`。下表以查验和发言为例说明各字段的可信范围。

| 字段 | 信息来源 | 如何理解 |
| --- | --- | --- |
| `identity`、`game_contract`、`situation` | 自身身份、公开角色数量、局面和席位 | 知道角色配置不能推出其他座位的身份 |
| `confirmed_private_facts` | 本席直接获得的私有信息 | 旧查验可从记忆单独投影，即使已离开近期窗口 |
| `public_timeline`、`public_phase_summaries` | 公开事件及阶段摘要 | 能证明某人说过什么 |
| `public_claims` | 带发言者的声明 | 自报身份、公开报验都需要核实 |
| `inferences`、`agent_state` | 主观估计、注意力、关系、情景和自身立场 | 保留不确定性，允许判断错误 |
| `external_knowledge` | `knowledge_context` 中的跨局建议 | 只帮助选择策略，不能证明本局事实 |
| `current_task` | 当前任务、剩余预算、策略提示 | 选择范围由请求里的合法选项限定 |

[规划器](../../backend/domains/werewolf/planner.py)还有第二层数量限制。下表是裁剪前的上限，经过近期窗口、可见性过滤、去重和预算裁剪后，实际条数可能更少。

| 决策类型 | 公开时间线 | 阶段摘要 | 私有事实 | 公开声明 | 主观推断 | 跨局知识条目 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 发言、竞选发言、PK、归票、遗言 | 10 | 4 | 8 | 10 | 5 | 2 |
| 放逐投票、警长选举 | 14 | 5 | 8 | 10 | 6 | 2 |
| 其他请求 | 6 | 3 | 8 | 6 | 5 | 2 |

[预算管理器](../../backend/domains/werewolf/context_budget.py)按 UTF-8 字节数乘 0.58 向上取整估算输入，预留 384 个 token 给清单。超过预算时按优先级移除完整的可选项，必要信息仍放不下时抛出 `ContextBudgetExceeded`。可检查 `context_manifest.included`、`context_budget.pruned_counts` 和估算量。估算值不能替代供应商计费用量。

## 保存、接管与跨局边界

`actor_memories` 以 `(game_id, player_id)` 定位一条当前状态，保存结构化 JSON、版本与最后事件序号。记忆容量有限，不能代替完整对局存档。服务端模型房的[决策事务](../../backend/application/matches/decisions.py)同时提交本次决策、步骤事件与记忆。接管时复用已提交的动作，后续新请求再从本席已保存的游标继续归纳。独立 Harness 的写入方式见[写入与接管](AGENT_HARNESS_V2.md#写入与接管)。

角色记忆只在本局内使用。下一局收到的是经过[来源审核与角色筛选](../architecture/track-b-c.md#跨局建议)的通用建议。旧局玩家姓名、发言原文、私有查验和完整证据图都不属于该接口。访客访问哪一局由服务端授权控制，不能用 `actor_id` 替代访客身份。

## 本地回归

```bash
unset AIWEREWOLF_SQLITE_PATH
python -m pytest tests/test_agent_memory.py tests/test_context_budget.py tests/test_visibility_final_agent_input.py tests/test_worker_transactions.py::test_decision_and_harness_memory_rollback_together --tb=short
```

重点检查旧查验离开窗口后仍可投影、私有事件不进公开摘要、重复准备不重复归纳、不同玩家的最终输入隔离，以及写入失败时记忆和决策共同回滚。
