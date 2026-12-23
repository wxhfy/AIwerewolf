# 模型房里的 Agent Harness

> [决策版本](../agents/AUTONOMOUS_DECISIONS.md)以建局规格为准。新模型房及使用默认运行时的新评测采用 `autonomous-v1`。下文的主动加载质问技能、强制比较、角色专属提示和策略改选限于 `assisted-v1`。旧任务、未带版本的历史请求及 challenge_skill_ab 对照保留旧行为。跨版本样本应分组统计。

一位玩家轮到发言或投票时，游戏引擎先决定这位玩家知道什么、能做什么。Harness 负责在预算内收集决策并校验结果。正式模型房由 Match Worker 在进程内执行这条链路。浏览器单机桌、Pages 的历史回放和独立兼容性测试都不能用于证明 Worker 已执行整局。

| 想排查的问题 | 先看这里 |
| --- | --- |
| 为什么某席看到了这条消息 | [角色可见性](../../backend/engine/visibility.py)与[认知记忆](COGNITIVE_MEMORY.md) |
| 为什么投票还在等待 | 下文的[密封投票](#密封投票)和[调度测试](../../tests/test_vote_scheduling.py) |
| 为什么模型和最终执行的目标不同 | [角色策略与发言](WEREWOLF_STRATEGY.md) |
| 换一个模型后如何检查 | [模型接入契约](MODEL_NEUTRAL_AGENT.md)与[兼容性评测](MODEL_COMPATIBILITY_EVAL.md) |
| 为什么终局有分数却没有产生建议 | [终局评分与样本来源](../architecture/track-b-c.md#终局评分与样本来源) |

## 一次决策如何执行

```mermaid
flowchart TB
    E[引擎生成 PlayerView] --> A[适配器构造 DecisionRequest]
    A --> M[按对局与玩家准备记忆]
    M --> P[规划器选择上下文与合法选项]
    P --> H[Harness 在预算内调用模型]
    H -->|授权查询且还有预算| Tool[取说明或核对可见证据]
    Tool --> H
    H --> Validate{动作通过校验吗}
    Validate -->|有合法动作且完成| Map[映射决策，交给引擎结算]
    Validate -->|最终失败| Stop[保留失败状态，不能映射]
```

调试时沿同一个 `request_id` 对照输入选项、返回的动作 ID 和执行事件。先看[返回值处理](MODEL_NEUTRAL_AGENT.md#从返回值到动作)，再核对[实际落库位置](../architecture/storage.md#进程在哪一步退出)。

1. [MatchExecutor](../../backend/application/matches/executor.py) 读取已领取的纯 AI 任务。默认的 [LocalAgentRuntime](../../backend/application/agents/runtime.py) 给每个座位绑定独立的模型客户端和 Harness，按玩家 ID 路由。运行时共享能力注册表和记忆服务，记忆按对局、玩家分开。
2. [引擎](../../backend/engine/game.py) 取得该玩家的 `PlayerView`。[狼人杀适配器](../../backend/domains/werewolf/decision_adapter.py) 生成 `DecisionRequest`，包括可见状态、合法选项、角色与阶段、能力范围和预算。请求 ID 由对局 ID、决策序号、玩家 ID 和请求类型构成。公开角色配置只给出各角色数量。
3. [路由运行时](../../backend/application/agents/harness_runtime.py) 先检查座位，再让记忆服务吸收新增事件。[规划器](../../backend/domains/werewolf/planner.py) 将记忆投影、合法选项和任务组装成模型输入。模型可以提交选择，也可在授权范围内请求策略说明或核对证据。
4. [通用执行循环](../../backend/agent_harness/runner.py) 检查步骤、期限、能力和动作。[校验器](../../backend/agent_harness/validation.py) 从合法选项取动作参数。只有 `completed` 且带动作的结果才能转换为引擎决策。单次请求可能产生多个效果，例如女巫同轮使用两种药。
5. 引擎记录决策，按规则结算并发布事件。模型返回、决策提交、事件可见和赛后分析完成是四个不同的时间点。

## 密封投票

```mermaid
sequenceDiagram
    participant E as 引擎
    participant R as run_batch
    participant M as 模型端点
    participant D as 决策写入器
    E->>E: 冻结同轮各席视角并找出已确认票
    E->>R: 只提交缺失请求
    par 端点允许两个并发槽时
        R->>M: 甲的请求
    and
        R->>M: 乙的请求
    end
    M-->>R: 乙先返回
    R->>D: 暂存乙的步骤与记忆
    M-->>R: 甲后返回
    R->>D: 暂存甲的步骤与记忆
    R-->>E: 整批结果就绪
    E->>D: 按原请求顺序映射并保存决策
    E->>E: 结算并公开票型
```

图中的甲乙只表示两个席位。暂存由 [MatchDecisionWriter.stage](../../backend/application/matches/decisions.py) 完成，尚未到数据库提交点。

同轮投票要避免后投的人提前看到前面的选择。引擎先为整批玩家构建各自的视角和请求，识别可重放的决策，再将缺失项交给 `run_batch`。同批玩家共享同一个时间截面，各自的私有信息仍然不同。公开发言按顺序执行，下一位能看到前一位已公开的内容。

- **等待时间**。调度器按客户端端点建立线程池。批内等候执行槽位的时间不占单席 Harness 期限。模型 HTTP 调用还有自身的并发控制与超时。整批耗时可能超过一席的期限。
- **并发限制**。[端点配置](../../backend/llm/deepseek.py)默认给 `open.bigmodel.cn` 1 个并发、`weapi.pw` 2 个，其余 4 个。`LLM_MAX_CONCURRENT_REQUESTS` 可覆盖，设为 0 取消此项限制。多个进程各自调度，不能把该值当成集群总配额。
- **可见顺序**。每个完成的请求可更新 Worker 进度，不会立即公开这一票。收齐整批结果后，引擎按原请求顺序映射、记录，再进入投票结算。中断时，已提交的票可以重放，仅在内存里的返回值可能需要再次请求。

### 问票与追问历史

“现在就落票，你投谁？”问的是意向。回应时只引用提问前的公开说法，已有当日报票时提醒本人目标，允许坚持、解释改投或明确撤回。无关的插话不会抹掉前一个明确承诺，引用时保留报票的原始序号。遇到可能截断的发言就暂不推断。没有承诺时允许直接说还在等谁解释。只有本席白天亲口明确报出的合法座号才能成为这个提醒，竞选承诺、上轮旧票和转述不算。激进型玩家可以先表态再反问，谨慎型玩家可先核实。见[人格回归](../../tests/test_persona_intent.py)。

“昨天你投给谁？”仍要核对明票。发言规则会标记部分张冠李戴、虚构神态、无公开依据的他人查验，以及报放逐票又无条件认好同一席的矛盾，触发一次有限改写。改写后的回答单列，不能当作模型原答。这些规则只能识别明确的说法，无法判断所有暗示与动机。见[回应证据测试](../../tests/test_reply_grounding.py)。

非工具模式的警长归票采用精简发言上下文，保留候选座号、公开讨论、本人可见事实和已下发的策略。若首答因长度限制截断且无法解析，唯一一次格式纠错从同一份证据重新回答，不再把残句发回去。两次都失败仍记兜底。工具模式保留原有调用协议。见[归票与双截断回归](../../tests/test_public_discussion.py)。

### 查验、质询和报票怎样接起来

[本席协作判断](../../backend/domains/werewolf/village.py)随白天发言、警长归票和放逐进入 `decision_frame.village`。预言家的 `own_check` 来自亲验，听众的 `unverified_reports` 只来自已经公开的话。公开报票、前日首轮票和翻牌可改变核实力度。质询优先于新报验，警长与普通玩家都可改变主意。回执只记录模式、是否跨日和选择类别，不含其他人的隐藏身份。见[具体情境](WEREWOLF_STRATEGY.md#一次查验怎样影响第二天的票)。

### 投前能算出什么

[分席视图](../../backend/engine/visibility.py)在白天投票时提供 `day_vote_weights` 和 `is_pk_vote`，与正式结算共用[投票资格、票权和最高票规则](../../backend/engine/voting.py)。[请求适配器](../../backend/domains/werewolf/decision_adapter.py)把本席票权、警长座号和加赛标记放入 `observation.vote_rules`。这些规则与有无试算无关。

[条件试算](../../backend/domains/werewolf/vote_preview.py)只读本席可见信息与合法选项。首轮只取当天其他存活投票人明确的本人报票，改投覆盖旧票，反问、转述和假设不算。加赛只假设有资格的人沿用仍合法的首轮明票。没有可用报票或只剩一个选择时跳过。它不查询主持人的暗票，也不更改游戏状态。

`decision_context.current_task.decision_frame.vote_preview` 给出假设票向、未知席数以及本席分别投给每个合法目标时的结果。票没报齐时按剩余票权和禁止自投的规则判断能否追平，不提前宣布出局。仅在 assisted-v1 报齐后，已知同伴的狼人才可能得到保住队友并让好人单独最高的条件选项。不会删除合法动作，也不预言白痴翻牌或后续胜负。工具与无工具路径共享同一份试算，无需额外模型调用。预算不够时整体移除，见[裁剪与隔离测试](../../tests/test_vote_preview.py)和[三组对照](../architecture/track-b-c.md#投前推演对照)。

## 模式和预算

| `harness_mode` | 普通请求最大步数 | 高影响请求最大步数 | 加载策略说明 | 查询工具 |
| --- | ---: | ---: | ---: | ---: |
| `direct`，默认 | 1 | 2 | 0 | 0 |
| `agentic` | 3 | 4 | 最多 1 次 | 最多 1 次 |

高影响请求包含 `WITCH`、`SHOOT`、`BOOM` 和 `TRANSFER_BADGE`。仅 assisted-v1 在预算允许时先用一步比较选项。格式修复和重复发言修复可能在同一步内追加请求，不能用步数推算 API 调用量。运行时默认期限为 30,000 毫秒，优先用 `deadline_ms`，其次用 `AGENT_DECISION_DEADLINE_MS`，最小值为 100 毫秒。

[能力注册表](../../backend/domains/werewolf/capabilities.py)提供证据推理说明和当前角色说明。`werewolf.inspect_player_evidence` 只能检查当前玩家已掌握的信念、关系、声明和证据。`submit_action` 用于提交最终选择，和查询工具分开计数。能否使用工具协议还取决于客户端配置，启用 `agentic` 不保证实际调用工具。

## 写入与接管

| 记录 | 用途 | 模型房写入时机 |
| --- | --- | --- |
| `agent_decisions` | 对照请求、视角和映射后的动作 | 引擎提交该请求的全部效果时 |
| `agent_harness_events` | 定位运行步骤和失败阶段 | 与对应决策同一事务 |
| `actor_memories` | 接续该席最近的认知状态 | 与对应决策同一事务 |
| 事件和快照 | 表示已经发生的游戏变化 | 由观察回调保存新进度，终局另有完成事务 |

决策和步骤事件可能包含本席私有信息、原始输出或反思结果。对外排障时仅分享必要的状态、事件类型、错误类别和计数，避免直接导出整条记录。

[MatchDecisionWriter](../../backend/application/matches/decisions.py) 以请求 ID 暂存运行结果，提交时核对任务租约、对局和玩家，拒绝覆盖已提交的动作。独立运行时未传 `stage_result` 时，事件和记忆分别保存，没有上述事务保证。

Worker 接管后按冻结名单和已提交动作重建执行过程，逐条核对旧事件的日期、阶段、类型、可见性、接收人和载荷，保留旧事件 ID 和时间。请求与玩家、阶段或日期不符会中止恢复。只有新增部分继续发布。[终局事务](../../backend/infrastructure/persistence/completion.py)将胜负与赛后任务一起确认，分析结果稍后生成。需要了解消息、重试与部署边界时，参阅[系统架构](../architecture/README.md)。

## 本地回归

在仓库根目录、安装好测试依赖的环境中执行。使用临时 SQLite 和测试客户端，避免指定现有业务库。

```bash
unset AIWEREWOLF_SQLITE_PATH
python -m pytest tests/test_agent_harness.py tests/test_vote_scheduling.py tests/test_worker_transactions.py tests/test_match_checkpoint.py tests/test_werewolf_harness_integration.py --tb=short
```

检查同批视角、跨端点并发、旧 Worker 延迟返回、决策与记忆一起回滚、部分票重放和终局原子提交。真实提供方的可用性、并发容量和对局质量需要单独验证。
