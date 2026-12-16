# Track B 复盘评分与 Track C 跨局建议

Track B 用已执行的事件解释本局表现。Track C 从符合条件的决策中抽取通用建议，供后续对局参考。模型权重不会因此更新。日常排查先看[终局评分与样本来源](#终局评分与样本来源)，重算历史局用[离线验收工具](#离线验收工具)，比较策略改动另看[离线策略实验](#离线策略实验)。

## 终局评分与样本来源

服务版模型房的终局席位与评分榜使用同一个复盘字段 `adjusted_final_score`。例如「玩家 1 · 司南 · 47.1 分」中的数字 1 表示座位号。终局按座位排列，HTML 复盘榜左侧的 # 表示成绩排名，席位按玩家 ID 与终局名单匹配。缺少席位资料的旧局只显示原有名次和姓名。等待评分时显示进度。单步分的平均值不能替代席位分。模型房只向具备本局访问权限的访客提供相应数据。Pages 七人选段展示固定的历史评分，单机新局没有 Track B 服务。

[终局事务](../../backend/infrastructure/persistence/completion.py)确认对局完成并安排赛后工作。[分析服务](../../backend/application/analysis/service.py)领取任务后，从持久化状态重建终局，先保存指标和复盘，再核对记录、计算逐步分，并按条件抽取建议和生成反思。完成对局时，分析任务可能仍为 `pending`。

对有权限的模型房查询 `GET /api/v1/matches/{id}/analysis`。逐条结果看 `GET /api/v1/matches/{id}/decision-evaluations`。以下字段来自[分析仓库](../../backend/application/analysis/repository.py)。

| 想确认的事项 | 检查字段 | 解读 |
| --- | --- | --- |
| 任务是否完成 | `job.status`、`job.attempts`、`job.retry_at`、`job.last_error` | 失败或等待重试时，可能已有部分产物 |
| 记录是否一致 | `trace_gaps`、`decision_count` | [记录核对](../../backend/infrastructure/persistence/reviews.py)按请求检查完成事件与决策，女巫双药单独核对两个目标。无跟踪记录的旧局也可能返回 0 |
| 逐步评分是否齐全 | `evaluated_decision_count`、`evaluation_coverage`、`evaluator_versions`、`scoring_tiers` | 同一决策只统计最新记录。重试按决策和评分版本更新，保留历史版本 |
| 能否作为学习来源 | `review_status`、`learning_status`、`learning_block_reason` | 已完成但缺少新版学习标记的历史任务为 `unknown`，页面显示「旧局未核验」 |
| 本局贡献了哪些候选 | `strategy_counts` | 按状态统计关联的知识条目。该值无法说明后续模型是否采用了建议 |

整局允许学习要求 `trace_gaps=0`、复盘 `approved` 且允许发布，并且落库决策中至少有一个非空的 `provider`，缺失时标记 `missing_provider`。`provider` 去除首尾空白并转为小写后，任何一条为 `fake` 都会阻止学习。即使只混入一个模拟席位，整局仍标记 `learning_status=blocked`、`learning_block_reason=simulated_model`，只做规则评分，不抽取建议、不晋升、不生成跨局反思。之后更换 Worker 的模型配置不会改变这局的来源。参见[模拟局异步验收](../../tests/test_api.py)和[历史来源验证](../../tests/test_track_c_recall.py)。

## 决策证据

[复盘规则](../../backend/eval/track_b.py)和[逐步评分输入](../../backend/eval/post_game.py)共用执行证据匹配。先按天、阶段、行动者、动作建立有序队列，跳过当时已见的旧记录，然后核对目标或发言。`evidence_event_ids` 记录真正匹配的执行事件。

| 证据 | 核对方法 | 不一致时 |
| --- | --- | --- |
| 投票 | 区分警长选举、放逐首轮和 PK，票权取自公开投票事件。选举只接受 1 票，放逐接受 1 或 1.5 票。传警徽虽然复用了投票动作，单独统计 | `unmatched_vote` 或 `invalid_vote_weight` |
| 发言 | 按引擎清理并拆段后的文本逐段核对，检查段号、总段数、可见性和连续顺序。一次发言可以关联多条消息 | `unmatched_speech`，不会拿下一次发言补缺 |
| 夜间行动、猎人技能 | 按行动者、技能类型和实际目标匹配，跳过动作单列 | `unmatched_action` |
| 玩家当时的视角 | 检查玩家 ID，逐条对照所给公开票的事件 ID、序号、天数、阶段、双方、票权、选举及 PK 标记 | `view_error` 标记未核实的视角，阻止送评及学习。无法据此发现未提供的事件 |

[发言信号](../../backend/eval/speech_signals.py)支持显示名、中文席号、阿拉伯数字和全角席号。否定、转述和单纯提及角色不直接算作指控或自报。只有明确提及竞选或警徽时，投票陈述才使用选举票核对。“昨天”限定上一天，“上轮”按最近的实际轮次区分首轮与 PK。

- `grounded_event_ids` 标明此前可见、投票人与目标均相符的证据。
- `conflicting_event_ids` 指向明确时间限定下与肯定陈述冲突的记录。`vote_record_conflict` 阻止回流。提问、假设和缺少记录保留不确定性。
- 公开嫌疑图只看公开放逐票给目标带来的压力。交换隐藏身份不能改变该图。它不能直接解释为狼人概率。

## 评分层级

```mermaid
flowchart TD
    G[已保存的终局与事件] --> Report[指标与复盘报告]
    Report --> Score[席位 adjusted_final_score]
    Score --> Panel[终局按座位展示]
    Score --> Rank[复盘按名次展示]
    G --> Match[把每条决策与实际事件匹配]
    Match --> Rule[逐步规则评分]
    Rule -.符合条件.-> Judge[模型评审]
    Judge --> Store[(decision_evaluations)]
    Rule -->|直接保留| Store
    Store --> Gate[逐步学习资格检查]
```

要查「玩家 1 的分数」，从[终局组件](../../frontend/components/review/MatchScores.tsx)按玩家 ID 找席位分。要查「为什么这一票扣分」，从 `decision_id` 对照执行证据和逐步评分版本。两条路径都读取终局数据，页面没有用逐步分的均值替代席位分。

当前逐步评分版本为 `per-step-v6-dialogue-quality`。[评分器](../../backend/eval/per_step_scorer.py)先计算规则分，终局身份可用于判断结果。缺少执行证据或票权非法时保留 0.5 的占位分与 0 影响分，排除学习。理由重复、无根据地添加席号不会提高投票推理分。正式分析的逐步分可能经模型评审调整，复盘中的规则分与模型评审后的逐步分不必相同。

#### 公开质问与回应的量化

公开讨论决策可按需加载 `werewolf.challenge_and_reply` skill。支持工具调用的模型通过 Harness `load_skill` 按需读取，最多增加一次加载调用。只支持 JSON 的模型在 Harness 首步直接读取这个已经限定范围的 skill，再进行原有的一次模型推理。投票、夜间行动和快速桌不启用它。请求范围与 skill 注册表共同限制其只对 `TALK`、警长发言、PK 发言和警长归票可见。加赛时引擎沿用 `TALK` 作为回放请求标识，适配器按 `DAY_PK_SPEECH` 向模型传递 `werewolf.pk_speech` 及加赛辩护目标。实际加载名称可从 `agent_decisions.parsed_action.metadata.harness_loaded_skills` 核对，也会写入 Harness 事件。

Track B 的 `challenge-reply-v2` 在当时可见的公开对局记录上逐条计算 0–1 对话质量，写入 `decision_evaluations.metadata.dialogue_quality`。质问分数为 `0.35 + 0.25×引用可核对的当日发言 + 0.20×可回答问题 + 0.20×目标聚焦度`。目标聚焦度为 `1 / 点名人数`。只有话题词与被质问者的公开发言重合，且含有“上一轮”“你刚才”等锚点，才计为引用可核对内容并关联事件 ID。回应相关度为 `0.50×直接回应 + 0.30×称呼质问者 + 0.20×话题重合度`，话题重合度按两段文字的汉字二元词重合比例归一化。回应总分为 `0.50×相关度 + 0.30×直接回应 + 0.20×明确表态`。明确表态可以是坚持、承认或修正，不要求认错。回应只匹配当日、本人上次发言之后、当前视角可见的公开质问。点名兼容 1 至 12 号的中英文数字和全角数字。同一提问者明确撤回问题后，旧问题不再计为待回应。视角无法核实的样本不会计算此指标。结果保留 rubric 版本、证据事件 ID 和分项，便于逐局复核。

对质指标的 35% 参与发言 `reasoning_quality`。模型评审覆盖规则总分时，同一规则分差仍会叠加在评审分上，再影响 Track C 的亮点/失误筛选。学习样本保留 `quality_signals.dialogue_quality`，Track C 条目标签记录实际加载的 skill，脱敏摘要记录量化分项。复盘摘要分别显示加载 skill 与未加载回合的对质均分。建议仍需通过样本质量、独立来源局数、复盘审核与安全检查才能晋升。此指标属于规则代理信号，不能单独证明提问有策略价值、发言真实或胜率提升。同一局的 skill 组别分差只是相关性，skill 的因果效果仍需人工标注集和成对策略对局验证。

服务版复盘从 `GET /api/v1/matches/{match_id}/analysis` 的 `debate_quality` 读取整局指标，展开“按阶段查看对质”可查看 `debate_phases` 中出现过发言的各个阶段。页面和配对实验使用[同一套统计](../../backend/eval/dialogue_summary.py)。没有阶段字段的旧记录只参与整体汇总。“可评分发言”只统计未被阻断且识别为质问或回应的回合。没有样本时显示“—”，有样本但得分为零时显示“0.00”。因此技能加载过，仍可能没有对质得分。

#### 固定种子对照实验

从仓库根目录运行[对照脚本](../../scripts/experiments/challenge_skill_ab.py)。每个不重复的整数种子都跑两局，按种子交替安排先开或先关技能。脚本核对相同的座位、人设、角色和模型，并检查双方都到达终局、落库的决策 ID 与引擎记录一致。建议首先用模拟模型检查流程。

```bash
python -m scripts.experiments.challenge_skill_ab --seeds 7 29 --players 9
```

| 观察点 | JSON 中的证据 | 如何解读 |
| --- | --- | --- |
| 技能是否生效 | `pairs[].off/on.phases` 下的 `skill_loads`、`speech_turns` | 关闭组和非讨论阶段不允许加载。开启组可按需选择，允许零次加载 |
| 问题能否核实 | 各阶段的 `challenges`、`anchored_challenges`、`mean_challenge_score` | 只统计未被阻断的质问。报告不输出玩家身份或原文 |
| 对方如何回应 | `replies`、`direct_replies`、`position_updates`、`mean_topic_overlap`、`mean_reply_score` | “明确表态”包括坚持原判断 |
| 样本是否足够 | `eligible_turns`、`scored_turns`、`scoring_coverage` | 分母为本阶段全部发言。被改写、兜底或证据不一致的回合不计入得分，零发言时覆盖率为 `null` |
| 开启后变化多大 | `summary.phases` 下的 `comparable_pairs` 与 `mean_on_minus_off` | 在同一阶段、同一种子、两组都有该项观测时计算开启减关闭，再按种子等权平均。没有可比较样本时差值为 `null` |
| 对局是否正常 | `decision_count`、`invalid_decisions`、`fallback_decisions`、`reached_day_limit`、`winner_transitions` | 同时看异常数量、天数上限和胜方变化。双方阵营都使用同一技能配置，不能据此给某个角色归因 |

实验只在临时 SQLite 上运行，跳过项目 `.env`。使用 Track B 规则评分，不启用模型评审、不写入正式知识库、不触发 Track C 晋升。模拟模型使用固定台词，能验证加载范围与统计流程，不能衡量技能对真实推理的提升。真实供应商需要显式传入 `--provider` 和 `--model`，从进程环境读取凭据，会产生外部调用且可能收费。种子不会消除模型采样和服务时延的差异。

#### 逐步评分层级

| 层级 | 启用条件和处理 |
| --- | --- |
| `deterministic`、`deterministic_generic` | 规则评分。通用动作不进入建议抽取 |
| `light_llm` | 整局允许学习、客户端可用、步骤没有阻断原因且规则标记为需要进一步评审时，尝试单次评审 |
| `heavy_llm` | 需要评审且 `impact > 0.5` 时尝试[三视角逐步评审](../../backend/eval/llm_judge.py)。三票取中位数，两票取均值，少于两票不形成有效合议 |

逐步模型评审接收行动者当时的可见材料，超长上下文按整条记录裁剪。三种评审角色可以来自同一客户端。`judge_agreement` 记录标准差，数值越小分歧越低。若有效票中同时出现不高于 3 分和不低于 7.5 分的判断，标记 `judge_disagreement`。已尝试合议却未得到有效结果时标记 `panel_unavailable`。这些步骤可查分，不贡献建议。整局评审里的 Critic 与这里的逐步合议分开。

## 跨局建议

```mermaid
flowchart TD
    G{整局来源与报告合格吗}
    G -->|否| Stop[保留可查记录，阻止学习]
    G -->|是| D{该步可学习且命中白名单吗}
    D -->|否| Skip[排除该步]
    D -->|是| Extract[提取亮点或失误建议]
    Extract -->|脱敏且质量至少 0.70| Pool[候选按不同来源局合并]
    Pool -->|至少两局、质量至少 0.75 等检查| Active[启用建议]
```

晋升后，新局还要决定是否带入这条建议。下面是正常召回路径。

```mermaid
flowchart TD
    Active[已启用建议] -->|新局首次领取并复核来源| Freeze[固定 recall_by_role]
    Freeze -->|角色和阶段匹配| Tips[每组最多两条]
    Tips -->|预算裁剪| Prompt[实际提示可能剩零条]
```

例如同一局反复分析三次，仍只有一个独立来源。第二局提供相同建议后，还要复核两局的报告、模型来源和执行记录。若第一局后来失去资格，后续新建的快照不能再依赖它，已在进行的对局沿用原快照。

服务端当前自动回流的是 `advice-v2`，每个环节的数量要分开统计。

1. **抽取前筛选**。逐步评分保留 `learning_block_reason`。无效、真人、明确非模型、角色规则覆写、兜底、安全降级、发言违规或改写、重复修复、证据不符与评审冲突等步骤被排除。其余步骤还要匹配[角色、阶段和动作白名单](../../backend/domains/werewolf/lessons.py)。`overall_score >= 0.75` 记为亮点，`<= 0.30` 记为失误。
2. **抽取与写入**。[抽取器](../../backend/eval/knowledge_abstractor.py)在同局、同角色、同阶段、同实验中为相同建议选取质量最高的样本，并用步骤 ID 处理并列。[持久化层](../../backend/infrastructure/persistence/knowledge.py)过滤质量低于 0.70、空建议、原始玩家记录等条目。相同建议合并证据，按新增独立局数更新质量。同一批里的不同局分别计入，重试同一局不能增加来源局数。`lessons_stored` 可以包含合并操作。
3. **提交与晋升**。[任务完成事务](../../backend/infrastructure/persistence/analysis_jobs.py)核对领取令牌，复核当前来源，将任务完成、候选合并、晋升和完成事件入队一并提交。入队失败时这几项一起回滚，已完成的评分和复盘仍可查。[晋升规则](../../backend/infrastructure/persistence/knowledge.py)只处理本局支持的非实验、已脱敏、公开或全局脱敏、无当前局私有信息且非人格专属的 `per_step_lesson` 候选。质量至少 0.75、至少两局不同来源、所有来源通过复核、无矛盾且未被人工拒绝或修订时，可转为 `active`。
4. **首次领取**。[任务仓库](../../backend/application/matches/repository.py)在首次领取、可解析名单且尚无快照时生成 `recall_by_role`。`TRACK_C_RECALL_ENABLED` 默认开启。关闭它或设置 `TIER_EXPERIMENT_ID` 会固定空快照。接管沿用已保存的内容，来源失效只影响之后新生成的快照。
5. **来源复核**。[召回实现](../../backend/application/matches/recall.py)从本局角色范围内预筛最多 128 条高质量、已启用、公开或全局脱敏、非实验和非人格专属的合格建议。排除本局来源，要求至少两局独立来源，且每个来源均已终局、报告已批准且可发布、分析与学习完成、没有已记录的轨迹缺口或学习阻断原因、具备模型来源记录且无模拟决策。还要检查适用人数、角色、阶段、人工裁决、矛盾与白名单，无法验证的附加条件会阻止召回。
6. **传给角色**。每个角色和阶段最多保留两条不重复建议。[适配器](../../backend/domains/werewolf/decision_adapter.py)只把当前阶段的建议放入 `knowledge_context`，不附带来源局号、玩家身份或原始发言。[预算管理器](../../backend/domains/werewolf/context_budget.py)优先裁剪普通外部材料、较旧的摘要和推断，再裁剪短的当前阶段建议。当前目标、近期发言、关键票型和必要事实优先保留。

核对一条决策时，比较 `agent_decisions.metadata` 中的两个计数。`cross_episode_tips` 是当前角色和阶段命中的建议数，`context_budget.cross_episode_tips_in_prompt` 是裁剪后仍留在提示中的建议数。预算紧张时后者可能为零。旧决策没有第二个字段，不能推断为零。建议进入提示无法证明模型采纳或胜率提升，生成快照也不会增加 `usage_count`。

## 离线验收工具

在仓库根目录运行[只读工具](../../scripts/audit_decisions.py)，把示例路径和 ID 替换为自己的已结束对局。两种写法等效，同一局只计一次。

```bash
python -m scripts.audit_decisions --sqlite /path/to/local.sqlite --match-id MATCH_A MATCH_B
python scripts/audit_decisions.py --sqlite /path/to/local.sqlite --match-id MATCH_A --match-id MATCH_B
```

工具要求现行 SQLite 表结构、包含事件的终局主持人快照和持久化决策。它通过 `mode=ro`、`query_only` 和一致性读事务重算，不启动服务、不调用模型、不写回评分。标准输出只含 JSON 汇总，省略对局 ID、玩家名、发言、推理和事件正文。

| 退出码 | 检查结果 | 下一步 |
| ---: | --- | --- |
| 0 | 规则重放与当次重算的规则报告一致，证据与视角核对通过，识别出的干预已排除 | 另外核对真实来源和任务审核 |
| 1 | 发现差异 | 查看 `rule_replay.coverage`、`report_agreement`、`unverified_views` 和 `before_review` |
| 2 | 参数、路径、数据库结构或终局数据有误 | 检查路径与对局状态，确认存在完整快照和决策 |

`coverage` 以对应类型的决策数为分母，没有样本时为 `null`。公开票总数、1.5 票数量、票权和影响分还会独立核对。`observed_public_ballots` 统计各次决策视角中重复出现的票，不能直接与独立票数比较。

`before_review.eligible_steps` 表示规则重算后、审核前可能进入抽取的步骤。`recorded_jobs` 按历史任务和报告记录汇总，不重新执行模拟来源检查、晋升或召回。仅凭旧计数无法知道后续使用情况，`subsequent_uses` 固定为 `null`。

## 离线策略实验

[策略实验模块](../../backend/eval/evolution.py)独立于日常赛后建议。`TournamentRunner.run_ab_tournament` 在调用模型前要求 20 个互不重复的整数种子，默认 1 到 20。默认执行器用每个种子分别跑一局基线和一局候选，共 40 局，把策略改动注入候选侧的目标角色。离线默认执行器设置 `game.pace_phases=False`，省去观众播放等待，模型调用、重试与存储仍可能发生。自定义执行器自行控制节奏，线上模型房不受此设置影响。

默认对赛用 `compare_metrics` 汇总原始分数和胜场。最终判断与[策略演进循环](../../backend/eval/evolution.py)的 `ab_compare` 一样，使用 `compare_paired_seed_results`，按 `tournament_seed` 对齐基线和候选，计算目标角色分数变化和 Bootstrap 区间。空样本、数量不符、种子缺失或重复会报错。仅当两组都没有种子字段时，兼容历史记录按相同位置配对。目标阵营按当前角色确定，无法识别时按好人阵营计。比较前仍需检查席位、角色、模型版本和运行模式。两侧任一局缺少目标角色、泄漏计数、兜底计数，或同时缺少非法动作数与非法动作率时，种子进入 `incomplete_seeds`。该比较不能晋升，统计中的零值不能证明该局无违规。

配对验收按候选侧绝对计数检查信息泄漏和非法动作。旧记录只提供正的非法动作率时，单独统计受影响的局数，不猜测动作总数。补丁引起、基础设施引起和未归因的兜底分开统计。补丁引起或来源不明的兜底都会阻止晋升。基线同样出现错误不能抵消候选侧违规。参见[配对统计回归](../../tests/test_track_c_evolution.py)。

### 从数据库核对一次策略试验

- 手动提取、批量生成和开局召回都通过[来源检查](../../backend/infrastructure/persistence/knowledge.py)。只有审核通过、允许发布、任务完成且学习状态为 completed 的对局可以作为来源。模拟决策、学习阻断原因和已记录的轨迹缺口都会排除该局。批量生成在最近 30 份允许发布的报告内筛选，不自动向更早的报告补足。
- [研究接口](../../backend/interfaces/http/research.py)的 `POST /api/evolution/cycle` 可选择 `report_ids` 和 `seeds`。不传种子使用默认值，显式传入非数组、空数组、重复或非整数种子会在生成候选前返回 422。每个候选会触发 40 局，真实模型可能产生费用，勿在生产环境当作探活请求。
- [持久化流程](../../backend/infrastructure/persistence/evolution.py)将候选修改传给候选组，基线组不携带该修改。核对 `comparison.paired` 中的种子、分差和不完整样本，再比对 `decision.status`、试验状态、补丁状态与汇总。晋升为 `promoted`，明确退回为 `rolled_back`，需要补测为 `needs_more_trials`。最后一种保留候选身份。单看旧字段 `accepted=false` 无法区分后两者。
- 试验结论写入试验与补丁记录。在线召回仍独立检查建议来源，试验晋升不代表线上所有房间已采用。可用 `python -m pytest tests/test_evolution_cycle.py tests/test_track_c_recall.py -q` 在临时数据库核对以上分支，测试替换了模型推理，不能证明胜率提升。

比较新旧策略时应保留未参与选择的独立种子集和人工标注集，分角色报告任务完成度、干预率、时延与不确定性。评审分、晋升状态和胜率分别回答不同问题。相关研究包括 [Werewolf Arena](https://arxiv.org/abs/2407.13943)、[评审偏差](https://arxiv.org/abs/2306.05685)、[多轮沟通博弈](https://arxiv.org/abs/2309.04658)与 [Reflexion](https://arxiv.org/abs/2303.11366)。来源数量、质量阈值和用语白名单均为项目实现选择。

## 本地回归

以下测试使用临时 SQLite、固定输入或测试客户端，无需真实模型。第一组覆盖规则证据、模拟局和异步幂等，第二组覆盖独立来源、任务状态与离线对赛。测试入口见[用例配置](../../tests/conftest.py)。

```bash
unset AIWEREWOLF_SQLITE_PATH
python -m pytest tests/test_audit_decisions.py tests/test_decision_evidence.py tests/test_track_b_execution_evidence.py tests/test_per_step_scorer_coverage.py tests/test_review_display.py tests/test_review_metrics.py tests/test_api.py::test_post_game_analysis_is_async_persisted_and_idempotent --tb=short -rs
python -m pytest tests/test_track_c_delivery.py tests/test_track_c_recall.py tests/test_evolution_cycle.py tests/test_track_c_evolution.py::test_tournament_does_not_wait_for_viewers tests/test_track_c_evolution.py::test_paired_tournament_rejects_role_task_degradation_despite_score_lift --tb=short
```

[执行证据反例](../../tests/test_track_b_execution_evidence.py)覆盖缺段与错序、错误引用、视角错配和重复理由。另有[跨两局的持久化测试](../../tests/test_decision_evidence.py)，覆盖重复执行不增加来源数、晋升、任务未完成时不可用，以及来源失败后不再进入新快照。[跨局传递测试](../../tests/test_track_c_delivery.py)还会注入完成事件入队失败，核对回滚后重试、旧令牌失效及下一局模拟客户端实际收到的提示。

## 历史复验记录

2026 年 12 月 14 日以只读方式重放三局，分别有 46、35、50 条决策，没有调用外部模型或改写原库。下表只描述当时那批样本。

| 指标 | `per-step-v3` | `per-step-v4` |
| --- | ---: | ---: |
| 规则分与规则报告一致 | 131 / 131 | 131 / 131 |
| 1.5 票匹配 | 5 / 5 | 5 / 5 |
| 达到亮点阈值的投票 | 8 | 7 |
| 无选举语境却引用警徽票加分 | 2 | 0 |
| 只因提到狼队或队友触发泄密风险 | 2 | 0 |
| 已识别干预全部排除 | 13 / 13 | 13 / 13 |
| 审核前可供抽取步骤 | 113 | 113 |

v4 工具退出码为 0。独立公开票匹配 51 / 51，跨视角重复观测 864 次，未核实视角 0。发言匹配 54 / 54，技能匹配 21 / 21，另有 4 次跳过和 1 次传警徽。13 步干预包含 6 次策略覆写、1 次兜底、4 次改写和 2 次重复修复。三局没有多段发言，也未出现明确时间限定的票型冲突，这两类反例由构造测试覆盖。

历史任务共记录 51 次写入、21 次晋升。三局均缺新版学习标记，归入 `unknown_learning`，没有可核实为学习通过的来源。上述数据可以检查规则一致性，无法说明当前模型胜率或人工标注准确率。

当日专项回归 279 项通过、113 项跳过、62 条警告，架构与视角另有 12 项通过。跳过项涉及外部数据、训练产物、人工标注与可选依赖。该统计属于当时的扩大测试集，当前实际测试范围以上面的命令与运行结果为准。

### 跨局提示复验

2026 年 12 月 15 日，分别只读两份独立的真实模型历史库，沿用 29 和 44 条已持久化逐步评分。两局均通过来源复核，每库各自只有一局，因此原先各自没有晋升。在隔离库内重建两局候选并依次领取、提交分析任务，各写入或合并 13 和 15 条。去重后共 19 条，其中 9 条来自两局，5 条晋升。各重复领取重算一次，均未新增写入或晋升。

随后以种子 23 和 7 启动两场九人局，使用相同模拟客户端、预算 6000 和上述隔离库的建议，仅改变建议的裁剪顺序。守卫未在该板子出场，两局首次领取时各冻结 4 条。共捕获 33 和 55 次模拟模型请求，分别有 7 和 14 次命中建议。按旧顺序裁剪后共保留 0/21 条，调整后保留 21/21 条，和决策元数据中的计数一致。这项复验只覆盖提示传递，没有测量真实模型的采纳或对局收益。
