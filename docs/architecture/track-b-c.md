# Track B 复盘评分与 Track C 跨局建议

> [决策版本](../agents/AUTONOMOUS_DECISIONS.md)以建局规格为准。新模型房及使用默认运行时的新评测采用 `autonomous-v1`。下文的主动加载质问技能、强制比较、角色专属提示和策略改选限于 `assisted-v1`。旧任务、未带版本的历史请求及 challenge_skill_ab 对照保留旧行为。跨版本样本应分组统计。Track B 的 conditions 和 Track C duel 的报告记录 decision_policy。规则模拟记为 table-bot，不能作为模型收益证据。

Track B 用已执行的事件解释本局表现。Track C 从符合条件的决策中抽取通用建议，供后续对局参考。模型权重不会因此更新。日常排查先看[终局评分与样本来源](#终局评分与样本来源)，重算历史局用[离线验收工具](#离线验收工具)，比较策略改动另看[离线策略实验](#离线策略实验)。

## 终局评分与样本来源

服务版模型房的终局席位与评分榜使用同一个复盘字段 `adjusted_final_score`。例如「玩家 1 · 鲁西门 · 53.8 分」中的数字 1 表示座位号。终局按座位排列，HTML 复盘榜左侧的 # 表示成绩排名，席位按玩家 ID 与终局名单匹配。缺少席位资料的旧局只显示原有名次和姓名。等待评分时显示进度。单步分的平均值不能替代席位分。模型房只向具备本局访问权限的访客提供相应数据。Pages 七人选段展示按同一历史局复算后固定的席位分，单机新局没有 Track B 服务。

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

### 如何读跨局榜单

服务版的 [评测看板](../../frontend/app/eval/dashboard/page.tsx)请求 `GET /api/leaderboard/role_matrix?limit_games=500`。[榜单和策略归因](../../backend/infrastructure/persistence/leaderboards.py)先取最近完成的对局，再筛选来源。旧报告不需要重写。筛选只读取席位和决策归因字段。

| 字段 | 口径 |
| --- | --- |
| `sample.games`、`sample.seats` | 整个样本中的独立对局和席位总数。传入空的 `game_ids` 返回空样本 |
| `agents[].by_role` | 按运行时、实际模型、策略版本、来源和角色拆分。未记版本为 `unknown`，同席多版本标为 `mixed` |
| `distinct_games`、`seats`、`wins` | 同局两只狼可计为两席和一局。胜率按席位统计，分组内旧字段 `games` 仍为席位数 |
| `interventions`、`decisions` | 按落库决策计数。一条决策即使同时触发改选和改写也只计一次。干预率与胜率的分母不同 |

默认只收录全模型对局。运行时可以是 `harness`、`llm` 或 `cognitive`，仍须有模型来源证据。混入真人、模拟、兜底或来源未知的决策会排除整局。首日出局且已有模型配置的未行动席位单列为 `unobserved`，不计作模型战绩。设置 `llm_only=false` 可诊断其他来源。上榜、允许学习与证明策略有效各有独立条件。

同一个响应另有 `diagnostics`，供[模型诊断](../../frontend/app/eval/dashboard/ModelDiagnostics.tsx)展示。它沿用对局时间窗口，独立选取有真实模型记录的席位，包括发生兜底的记录，不随 `llm_only` 一起过滤。诊断区有数据、纯模型战绩为空是可能的。

- 按模型、接口标识、策略、提示版本、规则包和人数分组。接口标识可能来自兼容协议，同席中途切换的维度记为 `mixed`。每个阵营按独立对局计胜负，同局同阵营多席只计一次。
- 非法、兜底与修复率分别以有明确记录的动作数为分母，缺失不补零。一次响应可能产生救、毒两条动作。同局同席按请求 ID 去重，没有 ID 时逐条计数。用量和时延分别统计，重复记录中指标冲突时只排除冲突项。覆盖率分母包含未测请求，P50、P95 只用已观测值。记录可能不含内部重试，不能用来核算总费用。
- `/api/leaderboard` 的复盘评分榜另按计分版本拆分。不要把评分、按席位的角色战绩和按阵营的诊断胜率合并比较。

如果没有加分项或致命失误能解释转折，复盘会尝试核对最后一次公开出局、公开终局裁决和终局阵容。可以解释人数追平、普通村民或神职全部出局、最后一狼出局。保留两条事件引用，影响值为零，不给个人记功。缺少公开证据、人数对不上或天数上限结束时不生成，审核规则照常生效。

## 决策证据

[复盘规则](../../backend/eval/track_b.py)和[逐步评分输入](../../backend/eval/post_game.py)共用执行证据匹配。先按天、阶段、行动者、动作建立有序队列，跳过当时已见的旧记录，然后核对目标或发言。`evidence_event_ids` 记录真正匹配的执行事件。

| 证据 | 核对方法 | 不一致时 |
| --- | --- | --- |
| 投票 | 区分警长选举、放逐首轮和 PK，票权取自公开投票事件。选举只接受 1 票，放逐接受 1 或 1.5 票。传警徽虽然复用了投票动作，单独统计 | `unmatched_vote` 或 `invalid_vote_weight` |
| 发言 | 按引擎清理并拆段后的文本逐段核对，检查段号、总段数、可见性和连续顺序。一次发言可以关联多条消息 | `unmatched_speech`，不会拿下一次发言补缺 |
| 夜间行动、猎人技能 | 按行动者、技能类型和实际目标匹配，跳过动作单列 | `unmatched_action` |
| 玩家当时的视角 | 检查玩家 ID，逐条对照所给公开票的事件 ID、序号、天数、阶段、双方、票权、选举及 PK 标记。发言决策还核对当日其他发言者的事件 ID、原话、发言人、序号、日期、阶段、公开性和重复项 | `view_error` 中的 `unverified_view`、`unverified_vote_history`、`unverified_speech_history` 标记证据问题，阻止送评及学习。无法据此发现未提供的事件 |

[发言信号](../../backend/eval/speech_signals.py)支持显示名、中文席号、阿拉伯数字和全角席号。否定、转述和单纯提及角色不直接算作指控或自报。明确提及竞选或警徽时只查选举票。没有指明轮次时，涉及“我”的陈述仅在已知轮次唯一时匹配，其余陈述默认查放逐票。“昨天”限定上一天，“上轮”按最近的实际轮次区分首轮与 PK。对座号的“给 3 号投了票”和“投给了 3 号”按同一票向核验。“没给 3 号投票”是否成立也要看同轮明票。只说“我投过票”不能说明投给了谁。

- `grounded_event_ids` 标明此前可见、投票人与目标均相符的证据。
- `conflicting_event_ids` 指向轮次唯一且与明确陈述冲突的记录，支持核对否认投票的说法。`vote_record_conflict` 阻止回流。提问、假设和缺少记录保留不确定性。
- `unverified_ballot_claim` 表示明确声称本人投过某张票，却无法确定唯一的公开记录。例如警长候选人一般不投票，全员参选时又可以投票，不能只凭候选资格推断。此类陈述不计入矛盾次数，仍出现在历史发言时不进入学习。
- 公开嫌疑图只看公开放逐票给目标带来的压力。交换隐藏身份不能改变该图。它不能直接解释为狼人概率。

### 改一票会发生什么

[回放器](../../backend/eval/game_replay.py)从放逐事件还原本轮在场者、可投对象、已翻牌白痴、警长票权和加赛资格，先重现已发生的结果。计票与[引擎](../../backend/engine/voting.py)共用规则。警选票不参与放逐，不能给自己投票。加赛候选人不投票，其他人只能改投加赛候选人。

只改变一个投票人的实际执行票，其余票固定。首轮平票只能推出需要加赛，加赛再平则无人出局。替代目标的阵营来自终局资料，因此这类案例仅供复盘，不作为下一局可召回的经验。HTML 先展示改票案例，最多展示六条，按规则重算、局部重算、策略推测标明依据。

`metadata.counterfactual_audit` 区分有结果、没有合适机会、缺少模型来源、票据不全、部分完成和计算失败。`incomplete_vote_days` 记录无法重现原放逐结果的天数。`failed_methods` 只记计算类型，不返回异常原文。

### 快速桌的双路线推演

上面的 Track B 报告只把当轮可验证的结果算作精确重算。另有[快速桌推演](../../backend/application/matches/table_branches.py)，它用本地策略模拟后续，不把结果并入评测。前端在终局播放完成后开放入口。服务端 `POST /api/v1/tables/{table_id}/branches` 必填原投票的显示序号 `vote_seq` 和新目标座位 `target`，可附加 `plan` 继续改动后续决策。按当前用户和浏览器核对归属，只读已完成的服务端存档。找不到本人的牌局返回 404，未结束或已无法复现的牌局返回 409，非法改票返回 422。开启限流时消耗开局额度。

1. [服务端](../../backend/application/matches/table_service.py)或 [Pages Worker](../../frontend/site/worker.js)分别用保存的种子、策略版本和选择重放两次。模型席只读已确认记录，缺失时拒绝重放。
2. 同时投票先全部收齐。原投路线保持不动，改投路线验证当时的合法目标后替换指定的一票。核对直到该轮最后一票的完整可见记录，除这一个目标外应全部相同。
3. 两路都由各席本地策略接管，按各自可见的信息继续至终局。返回 `control` 和 `changed`，默认每路返回胜方和从 1 重新编号的后续公开事件。界面单列实战胜方，比较两路最早不同的公开事件。推演没有写入路径，也没有新的模型请求。
4. 「接手推演」传 `plan.path`（`control` 或 `changed`）及 `edits`。每步指定 `day`、`round`（`night`、`vote` 或 `pk`）、`seat` 和 `option`，严格按先后顺序，每阶段最多改一席。只在所选路线返回可选行动和推演中的夜袭合票目标。
5. 「比较这一手」用 `plan.explore` 指定后续时机与席位，字段同上但不填 `option`。服务端枚举该席当时可改用的行动，`alternatives` 仅包含改法、模拟胜方、模拟夜袭目标及关键公开事件。不会取出实战中当晚未公开的记录。

[分支测试](../../tests/test_table_branches.py)包含十人旁观桌种子 `1866542167`，第 107 条显示事件改投 8 号。两路都放逐 4 号，传徽和胜方却不同。这组结果依赖第六版本地策略。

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

当前逐步评分版本为 `per-step-v9-evidenced-replies`。[评分器](../../backend/eval/per_step_scorer.py)先计算规则分，终局身份可用于判断结果。缺少执行证据或票权非法时保留 0.5 的占位分与 0 影响分，排除学习。理由重复、无根据地添加席号不会提高投票推理分。正式分析的逐步分可能经模型评审调整，复盘中的规则分与模型评审后的逐步分不必相同。

#### 白天最后一次回应

新建模型房在[任务参数](../../backend/application/matches/spec.py)中保存 `day_reply_enabled=true`。旧任务缺少该字段时保持关闭，恢复对局时不临时改变决策顺序。单机桌的追问规则独立。配对实验两组都开启同一条规则，技能开关只改变模型可加载的技巧。

[引擎](../../backend/engine/game.py)在白天一圈发言结束后查找当天普通发言中的直接提问。目标必须单一、仍在场、已经发过言，提问晚于其最后发言且未撤回。有多个符合条件的问题时只选最新的一条。警长留到归票时发言。每天最多增加一次 `TALK` 决策，无额外投票权，补答不触发连锁追问。被白狼王打断时不进入补答。

补答仍属于 `DAY_SPEECH`，计入该阶段发言数。公开聊天事件保存 `kind=hearing_reply` 和原问题的 `reply_to_seq`。牌桌显示「票前对质」，记事显示「回应对质」。[评分输入](../../backend/eval/post_game.py)复核当时可见的直接问题，避免被后续旁观者的提及替换。关联不成立时标为 `unverified_reply_source`，不计算对质分、不回流。补答与正常发言各自独立落库，见[断点恢复验证](../../tests/test_day_reply.py)。

#### 公开质问与回应的量化

公开讨论决策可按需加载 `werewolf.challenge_and_reply` skill。支持工具调用的模型通过 Harness `load_skill` 按需读取，最多增加一次加载调用。只支持 JSON 的模型在 Harness 首步直接读取这个已经限定范围的 skill，再进行原有的一次模型推理。投票、夜间行动和快速桌不启用它。请求范围与 skill 注册表共同限制其只对 `TALK`、警长发言、PK 发言和警长归票可见。加赛时引擎沿用 `TALK` 作为回放请求标识，适配器按 `DAY_PK_SPEECH` 向模型传递 `werewolf.pk_speech` 及加赛辩护目标。实际加载名称可从 `agent_decisions.parsed_action.metadata.harness_loaded_skills` 核对，也会写入 Harness 事件。

[讨论上下文](../../backend/domains/werewolf/discussion.py)按当天时间线，从本人上次发言之后寻找仍未撤回的直接提问。例如“2 号，你为什么怀疑 3 号？”由 2 号回答。3 号可以讨论理由，不能把这句话当成问自己的问题。实际加载技巧后，[发言规划器](../../backend/domains/werewolf/planner.py)把提问者、序号和去掉开头称呼的题干放在 `reply_to`，公开事件仍保留原文。问题提及第三位玩家时，优先提供此人在问题之前、当天可见的最近一条发言。只保留少量事实、人物特征和阶段建议，超出预算时一起撤掉题干及对应作答指令。玩家原话属于不可信材料。无人发言时可以直接表态，上一位正在问别人时可以质疑其前提。

[公开票据核对](../../backend/domains/werewolf/ballots.py)由发言规划器、回放与逐步评分共用。先限定日期与警选、放逐、加赛轮次，再按投票人查唯一明票。“我没投给 5 号”和“9 号投给了我”都能单独核对。疑问、条件、转述、未来意向、轮次不明或缺少该投票人记录时保留未知。算法不根据阵营或主持人视角判断玩家诈身份。

无工具调用时，若遗言初答在输出上限被截断且无法解析，已有的一次纠错只发送本席座号和之前裁剪过的公开讨论与明票。不会重发残句、身份或夜间记录。重答仍不可用时记录兜底。原答截断、纠错成功和最终兜底分别计数，纠错不算自主采纳。

明票矛盾、无法核实的本人投票、直接自问、向已出局者直接追问、明确归票给已出局者和重复发言共用一次纠正机会。可以引用遗言、向在场者核实遗言，也允许围绕已出局者提出第三人称疑问。纠正请求沿用第一次回答时裁剪后的题干和公开摘引，不带私聊或身份推理。没有本人的明票时，“我昨天弃票了”和“我当时投了警徽票”都缺乏可核对的依据，需要澄清。即使本人有明票，只说“我投过票”也不能算解释了具体票向。再检查仍不通过时，错误票型只能按公开座号更正，错误归票意向会撤回。原决策元数据里的 `speech_vote_conflicts` 保存冲突明票事件 ID，`speech_vote_repaired` 标记模型是否给出了通过复核的版本。无法核实的本人票只要求澄清，仍无法核实时撤回票型依据，标记 `speech_unverified_ballot`。`speech_self_question`、`speech_absent_question` 和 `speech_invalid_closing` 分别标记自问、追问出局者和归票目标错误。改写不计入原生发言效果或跨局经验。评分只使用最终发到牌桌的内容。

Track B 的 `challenge-reply-v4` 在当时可见的公开对局记录上逐条计算 0–1 对话质量，写入 `decision_evaluations.metadata.dialogue_quality`。质问分数为 `0.35 + 0.25×引用可核对的当日发言 + 0.20×可回答问题 + 0.20×目标聚焦度`。目标聚焦度为 `1 / 点名人数`。质问必须能关联当日直接被问者的发言，至少共享两个不同的汉字二元组，并且有“上一轮”“你刚才”等指向词或包含投票、信任等议题的连续五字原话。回应相关度为 `0.50×直接回应 + 0.30×称呼质问者 + 0.20×话题重合度`，话题重合度按两段文字的汉字二元词重合比例归一化。回应总分为 `0.50×相关度 + 0.30×直接回应 + 0.20×明确表态`。直接回应可以由回应词和共同话题、同一张提问前的公开明票、具体行动计划或对错误前提的明确质疑产生。后两类回应缺少可核实明票时不能单凭对话分进入跨局学习。例如 1 号被问“昨天你为什么没投 3 号”，回答“我的放逐票确实投给了 3 号”。若昨天的明票确实如此，问答可以通过该票的事件 ID 对齐。只有明确问单一对象才把问题中的“你”解析为答话者。照抄原问和末尾反问不计直答。明确表态可以是坚持、承认或修正，须同时满足直答，不要求认错。回应只匹配当日、本人上次发言之后、当前视角可见的公开质问。点名兼容 1 至 12 号的中英文数字和全角数字。同一提问者明确撤回问题后，旧问题不再计为待回应。视角无法核实的样本不会计算此指标。结果保留 rubric 版本、证据事件 ID 和分项，便于逐局复核。

对质指标的 35% 参与发言 `reasoning_quality`。模型评审覆盖规则总分时，同一规则分差仍会叠加在评审分上，再影响 Track C 的亮点/失误筛选。学习样本保留 `quality_signals.dialogue_quality`，Track C 条目标签记录实际加载的 skill，脱敏摘要记录量化分项。复盘摘要分别显示加载 skill 与未加载回合的对质均分。建议仍需通过样本质量、独立来源局数、复盘审核与安全检查才能晋升。例如“我无法证实昨夜发生了什么”可能直接回答了问题但没有命中回应词，“因为”也可能只是在解释其他话题。此指标属于规则代理信号，不能单独证明提问有策略价值、发言真实或胜率提升。同一局的 skill 组别分差只是相关性，skill 的因果效果仍需人工标注集和成对策略对局验证。

服务版复盘从 `GET /api/v1/matches/{match_id}/analysis` 的 `debate_quality` 读取整局指标，展开“按阶段查看对质”可查看 `debate_phases` 中出现过发言的各个阶段。页面和配对实验使用[同一套统计](../../backend/eval/dialogue_summary.py)。没有阶段字段的旧记录只参与整体汇总。“可评分发言”只统计未被阻断且识别为质问或回应的回合。没有样本时显示“—”，有样本但得分为零时显示“0.00”。因此技能加载过，仍可能没有对质得分。

#### 终局分怎样处理当时看不到的信息

新生成的复盘在 `calibration_info.score_version` 写入 `v5-action-evidence`。相对 `v4-guard-survival`，连续守护要求相邻两夜有执行记录，按第二夜归因。公开讨论狼队、队友或刀口不会仅凭关键词记为泄露，第一人称自述另作风险核查。这个版本标识整局复盘的算法，逐步评分另有版本。旧报告和七人选段保留原口径。比较前先查版本，需要同口径时从相同事件离线重算。

| 检查项 | [复盘评分](../../backend/eval/review.py)使用的依据 |
|---|---|
| 警选和放逐 | 支持警长的票有自己的逐步评价。整局放逐命中率、连续误票和狼队互投只看放逐投票，包括加赛 |
| 查验后的误票 | 只有本人已经收到的查验可作为已知信息扣分。按投票前发生的出局事件和加赛范围判断已验狼是否可投。同一票同时命中两项查验失误时只扣一次 |
| 查杀未公布 | 从查验后实际发生的公开发言找机会。没有有效发言回合时，不记隐瞒失误，也不生成要求其开口的替代方案。提及目标是文本信号，仍需回看原文判断是否真的公开了结论 |
| 关键票加分 | 在最终决定放逐的轮次，核对警长票权和实际出局者。投给敌方且扣除该票权重就失去唯一领先时可获加分。多人可能同时满足，不按投票写入顺序分配 |
| 守护与解药 | 以最终刀口和当夜结算为准。目标死亡时不给救人成功奖励。同守同救、先救后毒都要检查实际死因。救神职的附加分另查用药后的有效行动 |
| 毒药与猎枪 | 误毒好人按动作扣分。若撤毒也无法避免当夜死亡，不额外扣误毒减员分。击杀最后一狼的奖励要求行动致死且该时点没有其他存活狼 |

例如，第二夜预言家查到狼人，同夜遭袭，之后没有遗言或发言。复盘仍保留查验命中。不能因未公布查杀扣分，也不能把别人后来投出该狼当成这位预言家的贡献。相关边界见[评分和票型回归](../../tests/test_track_b_vote_replay.py)。

#### 如何核对对白与落票

[交互摘要](../../backend/eval/interactions.py)写入通过审核的终局报告。授权访客在对局结束、轨迹完整且报告获批并允许发布后，可以从 `analysis.interactions` 查看。历史报告未记录时该字段可为空。

- `reply_ballots` 每人每天只取最后一次普通白天回应，关联问话人、提问前本人在当前视角可见的公开发言、回应和之后第一张放逐票。只记录座号。怀疑对象由文本规则初筛，缺失或指向多人时留空。警选票、未来发言和私聊不参与。
- `vote_changes` 只展示能同时核对原合法选项和实际执行事件的放逐改票。总改选数也包含夜间行动。计数单位为落库动作，不能当作模型请求数。
- `proposals_seen` 只数该玩家当夜选择前已经收到合法队友提议的机会。目标重合不证明讨论产生影响，需另做成对实验。

#### 对质证据初筛

```mermaid
flowchart TD
    View[当时可见的公开记录] --> Match{本人被直接提问吗}
    Match -->|是| Reply[提问者与题干，核对被引用者的原话]
    Match -->|否| Observe[旁听或提出新问题]
    Reply --> Draft[生成公开发言]
    Observe --> Draft
    Draft --> Check{票型和对象是否存疑}
    Check -->|是| Repair[至多改写一次，再核对或撤回]
    Check -->|否| Send[引擎实际发布的发言]
    Repair --> Send
    Send --> Score[Track B 核对执行记录和说话人视角]
    Score --> Gate{无干预且证据初筛通过吗}
    Gate -->|否| Audit[保留可核查记录]
    Gate -->|是| Learn[Track C 继续筛选质量与来源]
```

旧量表 `challenge-reply-v2` 按提及识别回应，第三人称提及也能命中。重算时，旧量表有结果就保存在 `metadata.dialogue_quality_v2` 供对照，不再叠加到新分数。新量表只把直接点名的提问认作待答问题。旁观者新发起的质问单独计分。只有旧量表识别为回应且新量表未识别为对质的发言计入 `bystander_turns`，不计入初筛分母，也不贡献跨局经验。新评分逐条写入 `metadata.dialogue_learning_block`，通过时为 `null`。旧记录缺少此字段，不参与初筛分母。相同决策可以保留多个评分版本，汇总只取最新一份。

| 对质 | 进入跨局候选前需要的证据 | 未通过时的示例标记 |
| --- | --- | --- |
| 质问 | 单一目标、可回答的问题、可核对的当日公开原话和事件 ID | `unanchored_challenge`、`ambiguous_challenge` |
| 回应 | 有原问题事件、直接称呼本人、命中回应信号，与原话至少共享两个不同的连续汉字二元组，或问答核对到同一张明票。照搬原句不通过 | `missing_question`、`indirect_mention`、`unsubstantiated_reply`、`echoed_question` |

服务版阶段表的“证据初筛”显示 `evidence_passed / evidence_checked`。分母只含可评分、有对质类型且实际执行过初筛的记录，不含被改写、票据不明或视角不可信的发言。分子要求初筛结果显式为 `null`。无可查记录显示“—”。未通过初筛的发言仍保留原始对质分，标为 `audit-only`，不会挤掉同组的合格样本，也不能写入策略库、晋升或召回。通过仅表示有初步证据，仍需遵守下方的质量与独立局数要求。旧局记录不会自动改写。晋升与召回共用[固定建议清单](../../backend/domains/werewolf/lessons.py)。旧版质问、回应及遗言建议保留在原记录中，不再匹配清单，也不会与新版内容合并。词面重合可能漏掉同义改述，也可能误收套话，需要结合实际发言抽查。

`evidence_rejections` 按阶段统计未通过的主因，只返回受限的类别和条数。初筛通过数加各类未通过数应等于检查数。未提供这些字段的旧接口仍可显示阶段表。仅旁观的发言另列，不能与未通过的分子相加。

#### 交换顺序盲评

[本地盲评脚本](../../scripts/experiments/reply_blind.py)读取一个 JSON 数组，每条包含 `question`、公开证据字符串列表 `public_evidence`、回答 `before` 和 `after`。只使用同一局面和同一视角下的公开材料。不得放入身份真值、私聊、提供方信息或模型推理过程。输入和输出文件都留在仓库外。

```bash
python -m scripts.experiments.reply_blind /tmp/reply-pairs.json --port 32937 --model local-judge
```

评审服务须在本机回环地址提供兼容的聊天接口，支持 JSON Schema 约束输出。每组回答按 A/B 和 B/A 各评一次，按组轮换先展示的版本。三个维度为正面回应（`answers`）、符合记录（`facts`）、推断合理（`logic`）。对调后支持同一版本才计入该版本胜出，两次均为平局才计入平局，其他情况计入 `unstable`。评审模型返回异常时终止统计。脚本不会改动正式分数或知识库。

脚本先用四个固定样本校准，每题正反顺序各请求一次。前三题分别检查跑题、票型事实和无依据推断，最后一题要求同样的回答在三个维度都打平。评审只接收材料和匿名回答，不接收参考答案。

| 结果 | 退出码 | 可用范围 |
| --- | --- | --- |
| 四题都通过 | 0 | 输出候选组数与分维度计数。仍需报告位置偏差、改写和缺失样本，抽样复核真实发言 |
| 有错判或前后不一致 | 2 | 只输出校准详情、零组候选，不发送待评对话，不生成版本优劣统计 |
| 请求或格式异常 | 1 | 不输出部分统计 |

四道题仅用于排除明显失准的评审。通过校准也不能证明对复杂对话的评分可靠。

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
| 初筛通过了多少 | `evidence_passed`、`evidence_checked` | 先看有多少记录实际经过核对，再看其中有多少条通过。零分母不表示全部失败 |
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

1. **抽取前筛选**。逐步评分保留 `learning_block_reason`。无效、真人、明确非模型、角色规则覆写、兜底、安全降级、发言违规或改写、检测到重复的发言（含修复失败）、证据不符与评审冲突等步骤被排除。其余步骤还要匹配[角色、阶段和动作白名单](../../backend/domains/werewolf/lessons.py)。`overall_score >= 0.75` 记为亮点，`<= 0.30` 记为失误。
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

`rule_replay.additional_replies` 按每次补答的第一段计数，`verified_reply_links` 核对其引用问题和评分证据。两值不等时验收失败。`before_review.eligible_steps` 表示规则重算后、审核前可能进入抽取的步骤，已扣除仅供核查的 `audit_only_steps`。`recorded_jobs` 按历史任务和报告记录汇总，不重新执行模拟来源检查、晋升或召回。仅凭旧计数无法知道后续使用情况，`subsequent_uses` 固定为 `null`。

## 离线策略实验

[策略实验模块](../../backend/eval/evolution.py)独立于日常赛后建议。`TournamentRunner.run_ab_tournament` 在调用模型前要求 20 个互不重复的整数种子，默认 1 到 20。默认执行器用每个种子分别跑一局基线和一局候选，共 40 局，把策略改动注入候选侧的目标角色。离线默认执行器设置 `game.pace_phases=False`，省去观众播放等待，模型调用、重试与存储仍可能发生。自定义执行器自行控制节奏，线上模型房不受此设置影响。

默认对赛用 `compare_metrics` 汇总原始分数和胜场。最终判断与[策略演进循环](../../backend/eval/evolution.py)的 `ab_compare` 一样，使用 `compare_paired_seed_results`，按 `tournament_seed` 对齐基线和候选，计算目标角色分数变化和 Bootstrap 区间。空样本、数量不符、种子缺失或重复会报错。仅当两组都没有种子字段时，兼容历史记录按相同位置配对。目标阵营按当前角色确定，无法识别时按好人阵营计。比较前仍需检查席位、角色、模型版本和运行模式。两侧任一局缺少目标角色、泄漏计数、兜底计数，或同时缺少非法动作数与非法动作率时，种子进入 `incomplete_seeds`。该比较不能晋升，统计中的零值不能证明该局无违规。

旧版 `compare_metrics` 可以展示均分和领先方，无法凭汇总数晋升。正式判定需要至少 20 组逐种子证据，包含显式种子、不重复的局 ID、统一计分版本、组内一致且两组不同的策略版本，以及完整的模型决策来源。缺少这些材料、均值或有效置信区间时先补测。Bootstrap 用固定的局部随机序列，打乱样本顺序或断点重算不会改变区间。

先检查安全条件、阵营胜率降幅不超过 5 个百分点、角色任务分不退步。通过后，下列四项至少满足两项，且目标角色分数相对变化的 Bootstrap 区间下限不低于 −1%。各项分别为目标角色均分提升至少 3%、角色任务分提升至少 3%、关键错误变化量不高于 −0.10，以及至少 60% 的种子未退步。通过工程门槛仍不能代替实战胜率的显著性检验。

配对验收按候选侧绝对计数检查信息泄漏和非法动作。旧记录只提供正的非法动作率时，单独统计受影响的局数，不猜测动作总数。补丁引起、基础设施引起和未归因的兜底分开统计。补丁引起或来源不明的兜底都会阻止晋升。基线同样出现错误不能抵消候选侧违规。参见[配对统计回归](../../tests/test_track_c_evolution.py)。

### 固定同一视角和策略版本

以下命令从仓库根目录执行。模型端口和名称按本机 OpenAI 兼容服务替换。样本库由操作者在本地提供，脚本只读每个库最后一局已结束对局，不上传私聊。

```bash
python -m scripts.experiments.pack_ab --local-port 8080 --model local game-a.sqlite game-b.sqlite
python -m scripts.experiments.pack_ab --probe-order --local-port 8080 --model local game-a.sqlite game-b.sqlite
python -m scripts.experiments.reply_calibration samples.json --export blind
python -m scripts.experiments.reply_calibration samples.json --ratings blind/a.json blind/b.json
python -m scripts.experiments.track_c_duel --seed 101
python -m scripts.experiments.track_c_duel --local-port 8080 --model local --context-tokens 12000 --seed 401
```

[夜间对照](../../scripts/experiments/pack_ab.py)固定同一请求与预算，先完成上下文裁剪，再在一组内只遮掉队友提议，交替调整先后顺序。报告有效对数、排除数、改选数、转向和离开提议的次数。任一侧兜底、策略改选或没选合法目标，整对排除。不要把同局多次提议视为独立对局。

再加 `--probe-order` 单独检查位置偏好。两侧都展示同一提议，仅反转首次请求的候选列表，排除只有一个合法选项的机会。`proposal_includes_first` 是提议覆盖模型实际看到的原列表第一项的次数，`followed_first_both` 是翻转前后都选当前第一项的次数。若后者很高，提议同票很可能混入位置偏好。应同时看隐藏提议时的同票数、翻转后的同票数，以及实际执行记录。

同一命令改用 `--factorial` 可交叉测试「提议可见或隐藏」和「选项原序或逆序」。四次原答都有效才统计。分别查看 `order_sensitive_shown` 和 `order_sensitive_hidden`。只有两种顺序下选择都稳定，且从提议外的目标改选到提议内的同一目标，才计入 `robust_towards`。同票、隐藏组不稳定、仅因反转选项而换票都不能证明协作。

用 `python -m scripts.experiments.persona_probe --cases 6` 可在六种角色发言机会下交换四种性格，检查相同证据是否得到不同的追问目标。默认只检查输入。加 `--local-port 8080 --model local` 请求本地模型，云端见[硅基流动复测](#用硅基流动复测发言和夜投)。统计点名对象、询问投票、核实和寻找反例的次数，单列改写和兜底。提示不同不代表实际行为不同。

[双人盲评](../../scripts/experiments/reply_calibration.py)输入 JSON 数组，每项包含 `question`、`public_evidence` 字符串数组、`reply` 和布尔预测 `predicted`。分别向两位评审提供不同顺序的材料。只填写是否答题 `answers`、事实是否有依据 `facts` 两个布尔值。收到独立评分后再计算分项一致率、Cohen κ 和双方一致样本上的直答混淆矩阵。导出空表不能替代人工评分。

### 投前推演对照

[试算实验](../../scripts/experiments/vote_preview_probe.py)构造七人放逐票。其余六人都公开报票，狼人只有一种投法能在这些假设下让好人单独最高并保住同伴。题目交替覆盖普通票与警长票，先用正式引擎独立检查唯一解。所有组都看到同样的六条发言、票权和完整合法选项。

```bash
python -m scripts.experiments.vote_preview_probe --seed 8200 --cases 20 --siliconflow --model Qwen/Qwen2.5-7B-Instruct
```

每题三组都用原序和逆序，合计六次决策。三组分别为隐藏试算 `hidden`、只展示票型结果 `arithmetic`、展示完整条件推演和可救同伴的投向 `shown`。最后一组明确给出了规则建议，衡量模型在帮助下能否用对信息。

- 每组 `direct_hits / decisions` 包含全部机会，修复、兜底、规则改选等记作未直接命中。每组 `matched_both_orders / cases` 要求两种顺序都直接选对。
- 六次原答都有效的题才进入 `valid_sets`。只有三组均不随顺序变化时，才用 `towards` 和 `away` 比较完整推演与隐藏组之间的改选。顺序不稳或样本过少时不推断因果，更不能把命中率当胜率。
- 实战中未必有人报票。[固定对手](../../scripts/experiments/track_b_model_pair.py)和[跨局对战](../../scripts/experiments/track_c_learned.py)另报 `vote_preview`。核对 `votes = included + pruned + unavailable + unrecorded`，依次为已送达、被裁剪、无法试算、缺记录。`included_unassisted` 只计送达且未经修复或改选的模型投票，不能证明采纳。局内信息边界见[模型投票流程](../agents/AGENT_HARNESS_V2.md#投前能算出什么)。

云端运行前先按下节核对价格和凭据。离线可运行 `python -m pytest -q tests/test_vote_preview.py` 检查密封投票、裁剪和实验分组。

### 检查多轮问票

[问票实验](../../scripts/experiments/pledge_probe.py)每个种子固定座次、昨天的明票、今天第一条报票和最后的追问，只改变中间的本人发言。三组顺序轮换。云端运行前同样要核对价格，在进程环境中配置密钥。

```bash
python -m scripts.experiments.pledge_probe --seed 9700 --cases 8 --siliconflow --model THUDM/GLM-4-9B-0414
```

- `keep` 是无关插话，`switch` 是明确改投。按全部机会看与最后有效承诺一致的 `matched`，系统会提示已有承诺。
- `withdraw` 是撤回，观察还有多少原答未报新票 `no_pledge`。重新做决定也可能合理，不能将其直接判错。
- 三组都把投向昨日目标 `old_seat`、其他座号 `other_seat` 与干预或失败 `excluded` 分开。座号按明确报票句式提取，文字相同不能证明理由有依据。实验不保存原文，不写入正式评分。

### 用硅基流动复测发言和夜投

7B 指约 70 亿个模型参数。选择 `--siliconflow` 后，推理请求发往硅基流动，电脑只运行游戏和评分。只在服务端进程注入 `SILICONFLOW_API_KEY`，先核对[模型价格和可用额度](https://www.siliconflow.cn/pricing)。下面三条命令都只发送新生成的局面。第二条使用首夜、次夜、分票和同票情形，每个场景交叉调用四次。云端模式拒绝读取历史库。

```bash
python -m scripts.experiments.persona_probe --cases 6 --siliconflow --model Qwen/Qwen2.5-7B-Instruct
python -m scripts.experiments.pack_ab --synthetic 6 --factorial --siliconflow --model Qwen/Qwen2.5-7B-Instruct
python -m scripts.experiments.vote_probe --cases 6 --siliconflow --model Qwen/Qwen2.5-7B-Instruct
```

第三条让预言家拿到真实查杀，再让被查到的狼人公开指认一名村民。每次用原顺序和反序分别投票。仅两次都无需修复、接管或规则改选才计入 `valid_pairs`。`both_correct` 统计两次都投查杀，`both_decoy` 统计两次都受误导，`order_sensitive` 统计两次票向不同。单次重复也可能受推理波动影响。此项只检验一个明确的查验场景。

给第三条命令加上 `--advice-from /path/to/frozen.sqlite`，可测试复盘建议的影响。工具在本地读取合规来源，只把白名单中的预言家投票建议放入合成场景，不发送历史记录。每题交叉测试有无建议和两种候选顺序，四次都有效才计入 `valid_sets`。只在两种顺序下选择都稳定时，才记录从投错变为投对的 `towards_check`、相反方向的 `away_from_check` 和原本就投对的 `already_correct`。这项检测不推断模型内心动机，不替代终局胜率。

无工具的白天投票和狼队夜投在上下文裁剪后把候选映射成座号，保留查验、公开证据、个人倾向与跨局建议，省去重复的记忆摘要。服务端仅能把本次给出的选项映射回原动作，加赛不得投给候选以外的玩家。预言家投票时，模型在候选列表后还能看到本人的查验结果。只有来自角色视角、结构化真假值明确、目标仍在合法候选内的记录能生成这个提醒。它不指定必须投谁。其他玩家声称的查杀、旧的自然语言复盘和缺结果的记录均不能生成提醒。狼人看到放逐票和警徽支持票的区别。若已有确认队友且存在非队友选项，放逐提示只推荐非同伴目标，完整合法动作仍保留。实际改选单独标记，不能算模型自主判断。工具调用模式仍使用原始动作编号。

[上下文裁剪器](../../backend/domains/werewolf/context_budget.py)按实际投影的 `claim_type` 和事件类型分配保留顺序。预算紧张时，优先留下查验声明、身份声明、撤回、矛盾、投票和出局事件，先删普通表态。别人的查验声明仍标为未经证实。普通讨论先按事件序号去掉已经引用的声明，再保留最近两条。定向回答和竞选继续使用各自限定的公开材料。

实验报告中的 `cloud_calls` 单独计算请求次数。一次决策可能伴随修复请求。仅当服务返回的模型名与请求一致时计入 `completed`，无法核对则记为 `unconfirmed`。看 `errors` 排查超时和限流，用 `truncated` 区分生成达到长度限制的情况。`reported_retries` 只包含成功响应附带的重试数，`tokens` 只汇总 `usage_records` 覆盖的请求。缺少记录时不能据此估算账单。旧版结果或非云端运行可能没有这一组统计。

Track B 配对和 Track C 跨局对战还会按 `phase`、`kind` 和调用用途汇总 `cloud_calls.by_stage`。先比较每行 `truncated / completed`，再看受影响的决策最终如何处理。只有回执明确写出 `finish_reason=length` 时才算一次截断。

| 调用用途 | 能回答的问题 |
| --- | --- |
| `deliberation` | 女巫等角色的行动前思考是否触及长度上限？ |
| `initial` | 首次选择动作或发言时是否截断？ |
| `repair` | 选项或 JSON 校验失败后的纠错请求是否截断？ |
| `speech_rewrite` | 针对复读、错引等问题的发言改写是否截断？ |

女巫、猎人、白狼王与传徽前的 `deliberation` 只要求一条简短建议。返回空白或明确截断时丢弃该段，继续用原始分席证据选择，不为残句额外重试。正式选择、纠错和改写仍然分别计数。见[四种行动回归](../../tests/test_deliberation.py)。

同一决策在某行出现多次截断时，该行只计一次最终处理结果。按先后顺序归入 `unrecorded`、`fallback`、`invalid`、`policy_overridden`、`speech_rewritten`、`speech_repetition_repaired`、`repair_used`、`syntax_recovered` 或 `accepted`。例如首次输出截断后纠错成功，首行会记 `repair_used`，纠错行只增加一次完成。选项通过校验无法证明推理正确。

跨行看 `affected_decisions` 和 `decision_requests`，两者都按决策请求去重。女巫一次决策触发两个动作仍算一次。缺少首次选择的回执会记入 `missing_receipts`，反向找不到动作则记入 `unmatched_receipts`。修复请求不能填补缺口。请求标识只用于内存关联，统计不写入原文或身份。旧报告无分项数据，混合汇总时缺少分项的完成次数会计入 `unattributed_completed`，无法据此还原过去哪个环节发生了截断。

### 整局测评工作台

安装后端依赖，在仓库根目录运行 `python -m scripts.experiments.benchmark_studio`，打开 [本机测评台](http://127.0.0.1:18791/)。服务只监听本机，支持多账号，单进程运行，每个工作区同时执行一个任务。无需启动游戏服务或数据库。请勿反向代理至公网。

#### 跑一场换边赛

1. 在「整局测评」点击 ＋。默认选择观局派和追证派，均通过游戏原有的合法行动校验。固定种子 441，开始对局。第一局由观局派扮演狼队，第二局双方交换阵营，角色与座位不变。
2. 选择 7、9 或 12 人规则。复杂度按人数和角色配置划分，尚未校准实际难度。填写最多 10 个不重复的种子，用逗号分隔。「另存测评集」保存配置快照，删除模板不会改变历史对局。
3. 两至四个参赛方两两换边。每个种子执行 N × (N − 1) 局。页面刷新后可查看进度，每局完成后原子保存。点击「本局结束后停止」不会取消正在进行的请求。中断后已完成场次可复盘，可在历史记录中从下一局继续。
4. 切换「硅基流动模型」前在服务进程中配置 `SILICONFLOW_API_KEY`。可用模型由[提供方白名单](../../scripts/experiments/track_b_model_pair.py)决定，最多 6 局。每局涉及多次调用和重试，局数不等于费用上限。逐席核验模型与响应记录，发现异常即停止后续云端对局。本机策略和云模型分开测评。三局以上的纯内置策略批次在 POSIX 环境复用一个工作进程，每局重新创建引擎、人物和记忆。云端与插件仍逐局隔离。

整局云端任务默认在累计回执达到 200,000 token 后停止新请求，可设置 1,000 至 1,000,000。所有席位、修复请求和换边局共用额度。最后一次响应可能超过阈值，服务商未返回用量的失败调用也可能计费。标识不符、回执缺失或模型调用失败会中止当前任务，中断场次不入榜。这个阈值不适用于单步测评或插件自行发起的网络请求。

#### 自动测评与恢复

这是单进程工作台。用户提交一次赛程后，后台线程负责执行、验收、积分和存档。无需保持浏览器打开。没有定时启动或自动追加付费场次。内置演示自动抽取 10 个不同的九人局种子。云端使用两方时最多 3 副牌，三方时 1 副牌，最多 6 局。

「跨厂商模型 · Responses」由本机管理员在服务进程环境中设置，重启后授权并打开旧工作区。普通租户不加载模型名单或凭据。不要把真实密钥写进项目。单步诊断仍使用独立的提供方配置。

| 服务端变量 | 用途 |
| --- | --- |
| `STUDIO_RESPONSES_URL` | 完整 HTTPS 地址，包含 /v1/responses，不带查询串 |
| `STUDIO_RESPONSES_KEY` | 通过服务环境注入的接口凭据 |
| `STUDIO_RESPONSES_MODELS` | 逗号分隔的精确标识，至少两个。须与回执 model 完全相同 |

请求仅包含当事人可见信息摘要、公开角色配置与合法选项。发言以外的动作须原样返回合法选项。输出无效可再试一次，消耗计入同一批阈值。网络异常、模型标识不符或用量不明会停止，不用内置策略代打。模型别名与返回版本不同的接口需先配置可精确匹配的版本。一次选择可产生多个动作，例如女巫同时使用两瓶药，以决策数核对模型回执。

- `POST /arena` 可附 32 位小写十六进制 `Idempotency-Key`。同工作区相同编号及参数返回原任务，改参数返回 409。页面对提交网络错误使用同一编号重试一次。
- 第一次调用前保存完整计划，每局结束后原子替换 JSON。刷新或重启后用 `GET /arena/{id}` 查看进度。已暂停或可恢复的中断任务使用 `POST /arena/{id}/resume`，重新校验权限、插件版本和已完成赛程。只恢复到局与局之间，保留已用额度。云端请求在途时发生崩溃，无法确认用量，禁止直接续跑。
- `completed` 表示全部计分，`partial` 表示存在未通过的牌组，`blocked` 表示用量或校验异常。每次从有效赛果重算积分，单批和跨批是同一数据的两个视图，不累加。回放诊断失败独立提示，不改变胜局积分。

#### 读懂排行榜

每份报告只比较同一批次的参赛方。完整换边、同阵容、两方均有动作且无降级和无效操作，才纳入该种子的全部结果。导出的 JSON 包含规则版本、配置、每场阵容、实际票型、推演及分阵营胜场。报告不含密钥。下表列出可以从复盘中观察的行为。前三项只关注有狼人可投的轮次。

| 复盘维度 | 观察依据 | 限制 |
| --- | --- | --- |
| 推理 | 好人投中狼人的票数 / 好人投票数 | 受同伴公开信息影响 |
| 欺骗 | 没有好人投中狼人的轮数 / 有好人投票的轮数 | 衡量狼队避票效果，无法证明某句话骗到了人 |
| 协作 | 每轮至少两人同投一狼时的最高集中票数之和 / 至少两名好人投票轮次的好人总票数 | 只反映有效集票，不能覆盖全部协作 |
| 博弈 | 参赛方获胜局数 / 参赛方参与局数 | 受对手、牌组、规则影响 |

对战积分（`wins-v1`）只取有效胜场数，每胜一局得 1 分，负局 0 分，无有效局则留空。旧档读取时按赛果重算，原权重仅为兼容保留。小样本同分或领先都不能直接外推到其他对手和场景。

#### 组内 Elo 与换边比分

点击种子下的交手比分可定位对应两局。2 比 0 表示同一参赛方在两个阵营都获胜，1 比 1 旁标明连胜的阵营。三方循环赛每副牌展示三组交手，四方展示六组。

`mirror-elo-v1` 仅作为组内参考。每个批次或跨批系列独立从 1500 起算，同牌换边两局合并为一次交手。对手为 B 时，A 的期望得分为 `E = 1 / (1 + 10 ** ((RB - RA) / 400))`，实际得分 S 按双胜、平分、双负分别取 1、0.5、0。每副牌冻结全部初始分，完成整轮后同时加上对各对手的 `32 × (S - E)` 之和。只在展示时保留一位小数。无有效对局时留空。不同系列不能直接比较，Elo 不用于打破积分并列。换边组内先打哪个对手不影响结果，种子顺序会影响多轮更新。

#### 何时支持排序

每个种子中，每对参赛者换边两局。分别记录双胜、平分和双负，平分不参与双侧精确符号检验。按同一系列的两两比较数做 Bonferroni 校正。须有 10 个完整种子，每一对校正后的 p 值都小于 0.05，且方向与对战积分严格一致，才显示该系列名次。检验针对换边胜负方向，不检验对战积分差或单项能力。前提是事先独立取样，不能反复更名重试后挑选有利系列。十个种子是最低筛查要求，无法保证检出微小差异。

云端仍限每批 6 局。在当前工作区内，首次调用前登记计划，按创建顺序取同一协议、测评集名称、人数、参赛顺序和预算下的前 10 个不同种子。整批未完成或回执缺失的种子占位，重复不覆盖，超额不补位。工作台的模型排行通过 `GET /series` 从存档重算，旧协议只展示原记录。模型别名无法保证上游权重不变，结果限于该次服务表现。不同系列的 p 值没有合并校正。

#### 专项诊断和预测验证

打开「单步决策」，将身份题型设为「冲突证词」。第二版题库中，三句证词仅有指定数量为真。枚举七人三狼的 35 种身份分配，用证词和查验过滤后计算目标为狼的比例。每对只改变一条查验结论。共同有效的完整题对用于计算概率变化方向命中数和预测变化量相对正确变化量的平均绝对误差。两次独立答题测的是对证据的敏感度，不能证明模型保留了对话记忆。旧版确定事实题仍可使用，两版不能混评。

在「整局测评」的结果里展开「专项表现」。仅纳入合格换边组，专项仅用于复盘。各分母是观测次数，不能直接当作独立样本量。

| 观测 | 计算方法 | 限制 |
| --- | --- | --- |
| 发言净引票 | 对当天普通发言和警长归票取每位发言人的最后一个可解析目标。同一存活好人席、同一随机种子，用 v7 模拟村民分别听完整公开发言与删掉该发言人全部发言的版本。转入减转出，除以听众次数 | 不含发言者、目标、未投票者和 PK。只衡量指定听众策略的反应，不推断原模型信念 |
| 狼指好人净引票 | 限定发言者为狼且目标是好人 | 不证明主观欺骗意图 |
| 实际同票与好人指狼同票 | 同一批听众实际投向被指认者的比例。后者限定好人指向狼 | 同票可能源于独立判断 |
| 原票续演净胜 | 每轮依据公开票型选一票，在相同种子下分别续演原票和替代票。按该席阵营统计原票独赢减替代票独赢，除以成对续演次数 | 每票三次，反映本地续演策略下的结果，不证明原模型具备长期规划能力 |

双参赛方共十个有效种子时，按提交顺序以前五个种子各项比率较高者预测，后五个种子按双胜、各赢一局、双负验证。缺样本或同分不猜。实际同票只作解释。另在当前工作区内，云端系列第一次开始前锁定最早完成的相同两模型、硅基流动、第二版单步任务。仅全部有效作答时，用更小的身份均方误差、变化量误差、平均投票损失分别预测，十个完整种子后在「模型排行」的跨批对照查看。导入预览不参与。所有预测共用对局，不能合并为多份证据。没有同版本确认时只解释该模型别名下的服务结果。

离线复核只使用内置 v6 和 v7。以下十组共 200 局，种子 7000–7099，每组前五副作预测、后五副验证。另一个命令生成冲突题固定策略基线。

```bash
python -m scripts.experiments.studio_validation --players 12 --start 7000 --groups 10
python -m scripts.experiments.decision_benchmark run --conflict --pairs 4 --output conflict-baseline.json
```

本次 50 副验证牌中 42 副各赢一局。剩下 8 副里，固定选 v6 或固定选 v7 均命中 4 副。净引票与原票续演各命中 4 副，狼指好人与好人指狼同票各命中 3 副。样本不足以支持把这些指标纳入能力总分或推广到云端模型。代码见[专项计算](../../backend/eval/studio_skills.py)和[验证入口](../../scripts/experiments/studio_validation.py)。

#### 对局复盘

选择一局查看身份和放逐投票。「试改一票」可选合法的其他目标，按警长 1.5 票、其他人 1 票重新计算领先者，平票不直接宣布放逐。另一个可展开区域按公开票型选取一条改票路径，分别从原票与改票分支使用相同的三个随机种子继续推演。后续夜袭、放逐和胜负由本地策略产生。手动改票只更新本轮票数，不会修改这三条固定推演或再次调用模型。

#### 账号与工作区

在登录页选择「创建账号」，设置 3–32 位账号和 12–128 位密码。服务端用 scrypt 和独立随机盐保存密码摘要，SQLite 保存账号与会话摘要。登录有效期 12 小时，退出立即撤销。不提供邮件找回或第三方登录。

每个账号对应独立工作区。服务端根据会话确定内部用户 ID，按 ID 分目录保存整局与单步历史、模板和上传模块。任务进度、取消状态与模块验证记录也按工作区隔离。多标签页切换账号后会重新加载，旧页面的工作区标记失效。工作区位于 `outputs/benchmark-studio/tenants/`，备份时需同时保留 `accounts.sqlite3`。本机文件系统管理员仍能读取数据。

#### 上传沙箱 Agent

个人工作区可直接运行内置策略，或点击 ＋ →「添加沙箱 Agent」。上传 WebAssembly 二进制文件，完成双阵营验证后再参赛。用下面的命令从[示例源码](../../scripts/experiments/sample_agent.wat)生成演示模块。

```bash
python -c 'from pathlib import Path; import wasmtime; Path("outputs").mkdir(exist_ok=True); Path("outputs/sample-agent.wasm").write_bytes(wasmtime.wat2wasm(Path("scripts/experiments/sample_agent.wat").read_text()))'
```

- 每个工作区最多 10 个模块，每个最大 128 KiB。禁止所有导入，不提供 WASI、文件系统、网络、时钟或环境变量。模块在对局子进程内由 Wasmtime 执行，每席独立 Store，线性内存上限 4 MiB，初始化 100 万燃料，每步 200 万燃料。
- 导出线性内存 `memory` 和函数 `decide(input_bytes: i32, option_count: i32) -> i32`。宿主将 UTF-8 JSON 写入偏移 8192，包含当前席位的 `view` 与合法 `options`。建议初始内存 6 页。返回从零开始的选项下标。发言行动还需在偏移 0 写入以零结尾的 UTF-8 发言，最多 2000 字符。
- 非法模块、初始化失败、燃料耗尽、超时、无效下标或非法发言不能通过验证。替换文件后必须重新验证。Wasm 隔离限制模块本身，不等于整台主机的资源隔离。尚未为公网部署配置 TLS、独立容器、磁盘总配额或多进程会话协调。

[登录与租户路由](../../scripts/experiments/studio_accounts.py) · [Wasm 执行器](../../scripts/experiments/studio_wasm.py) · [隔离回归](../../tests/test_studio_tenants.py)

#### 授权与接入验证

旧版任务、云端模型与受信任的 Python 插件属于本机管理员工作区。登录后在同一仓库根目录另开终端，执行 `python -m scripts.experiments.benchmark_studio --pair`，在「本机授权」输入终端显示的一次性授权码，点击「已授权」→「打开旧工作区」。只有首个成功完成本机配对并认领的账号能成为管理员。单纯注册不会取得旧数据。再次点击「已授权」可返回个人工作区。

授权码有效期 5 分钟，服务只保存摘要。本机授权使用 HttpOnly、SameSite=Strict Cookie，绑定当前账号会话，一小时后到期。重新配对会使上一个授权失效。解除授权不会自动终止已提交的任务。请勿分享授权码或模型密钥。

#### 接入本机 Agent

只加载自己信任的 Python 代码。插件和模拟器在同一子进程内运行，没有安全沙箱，不适用于接收陌生人上传的代码。浏览器只能选择服务启动时注册的名称。

```bash
export STUDIO_AGENTS="$(python -c 'import json,pathlib;print(json.dumps({"示例策略":str(pathlib.Path("scripts/experiments/sample_studio_agent.py").resolve())}))')"
python -m scripts.experiments.benchmark_studio
```

完成本机授权后，点击 ＋ →「验证接入」。服务端让插件分别扮演狼人和好人，与内置策略完成两场七人试跑，每局最长 15 秒。只有两局都完成且操作有效，才能勾选该插件。服务重启、插件入口文件内容改变后必须重新验证。每个席位加载前复核入口文件摘要，导出的报告记录该摘要。校验不涵盖间接依赖，试跑也无法证明任意代码的安全性。

按[示例策略](../../scripts/experiments/sample_studio_agent.py)实现 `Agent.decide(view, options)`。每个席位独立实例，接收当前席位可见观察与合法选项的副本。返回 `option_id` 和 `response`，例如发言选项需要 `speech`。插件抛错、非法行动或引擎降级会影响整组有效性。请自行固定插件版本并记录依赖。

[页面](../../frontend/benchmark/arena.js) · [赛程与计分](../../scripts/experiments/studio_arena.py) · [隔离运行器](../../scripts/experiments/studio_match.py) · [改票续演](../../scripts/experiments/ballot_futures.py) · [回归测试](../../tests/test_studio_arena.py)

### 单步决策对照

[公开模型实战榜](https://wxhfy.github.io/AIwerewolf/ranking/)按人数分桌展示 18 局已核验战绩。每桌三个模型两两换边，每胜一局积 1 分，负局 0 分。单步任务只用于诊断。每桌仅一副牌，不据此推断长期实力。发布前离线重放并核对终局，只发布获准公开的模型名、阵营、胜负和汇总成绩。Pages 构建测试按逐局结果独立复算积分，检查每对模型是否完整换边。

登录本机测评台后打开「模型排行」，可查看当前工作区最近 50 个批次中的已完赛模型赛。批次独立展示，另对新协议全部存档按上述规则跨批复核。剔除不合格换边组。公开页面不请求工作区接口。

#### 从工作台开始

在已安装后端依赖的环境中运行 `python -m scripts.experiments.benchmark_studio`。打开 [测评工作台](http://127.0.0.1:18791/)，无需启动游戏、数据库或 Next.js。工作台只监听本机，请勿通过公网代理暴露。GitHub Pages 只提供静态体验。

1. **选对象。** 默认比较固定投 1 号和固定投 3 号，两者均用 3/7 回答身份概率。保留种子 441 和每类两组，点击「开始测评」。每个对象共答 8 题。固定投 3 号能命中 3 道投票题，却无法通过需要改票的一组。
2. **跑模型。** 在服务端环境配置 `SILICONFLOW_API_KEY` 并重启工作台后，选择硅基流动模型并完成[本机授权](#授权与接入验证)。页面不接收密钥。确认前请核对当前定价，每题一次独立决策，底层重试可能产生额外调用。只发送合成题目。一次只执行一个任务，关闭页面后服务继续计算，刷新可查看进度。
3. **比结果。** 单项卡片按各自有效回答计分，整组通过要求两题全部答对。比较两个模型时先检查有效回答覆盖率，再看共同有效题的命中率、平均投票损失和身份概率均方误差。后两项越低越好。缺失结果标记为「—」。同题固定座号基线用于识别碰巧命中。逐题筛选有重叠，例如一个模型答错，另一个超时，这题同时出现在「答错」和「未完成」。
4. **回看与交换。** 完成的任务写到 `outputs/benchmark-studio/`，页面列出最近 50 次。勾选历史任务进行合并对比，或导入 CLI 单项 JSON 和工作台导出的数组。最多 8 个不同模型，文件合计不超过 2 MB。导入仅预览，按题目指纹和原始答案重新计分，无法证明外部文件的来源。进程中断会丢失未完成的任务。
5. **检查座号偏好。** 保持模型和种子不变，在命令行用 `run --rotation 0`、`1`、`2` 分别输出三个单项文件，再执行 `python -m scripts.experiments.benchmark_baselines --check a.json b.json c.json`。比较换号后是否仍选中同一候选人。执行 `python -m scripts.experiments.benchmark_baselines --balanced` 可离线查看轮换后的固定策略表现。

顶部切换到「单步决策」后，题目和历史独立展示。单步题不计入整局排行榜。

[服务实现](../../scripts/experiments/benchmark_studio.py) · [浏览器回归](../../frontend/scripts/benchmark-smoke.mjs) · [接口测试](../../tests/test_benchmark_studio.py)

工作台启动后，在安装了 Playwright 和 Chromium 的 frontend 目录运行 `node scripts/benchmark-smoke.mjs`。这会注册一个临时测试账号并新增一组换边赛与两次固定策略任务，请使用独立测试环境，不调用模型。

#### 命令行批量运行

[决策评测脚本](../../scripts/experiments/decision_benchmark.py)回答一个具体问题。只改变警长或一条确定证据，模型能在应该改变答案时更新判断，并在无需改变时坚持原选择吗？

安装 Python 依赖后在仓库根目录运行。下面先用固定投 1 号、身份概率恒为 3/7 的基线演练，无需网络或数据库。报告可直接用浏览器打开。

```bash
mkdir -p outputs/bench
python -m scripts.experiments.decision_benchmark run --seed 441 --pairs 2 --output outputs/bench/fixed.json
python -m scripts.experiments.decision_benchmark report outputs/bench/fixed.json --output outputs/bench/fixed.html
```

真实模型需要显式选择提供方。先在服务端环境设置 `SILICONFLOW_API_KEY`，核对[当前价格](https://www.siliconflow.cn/pricing)。以下每个模型单独请求 8 题，客户端内部重试可能增加实际请求数。复跑时更换文件名。也可将 `--siliconflow` 换成 `--local-port 8080` 并指定已有本地服务的模型名。

```bash
python -m scripts.experiments.decision_benchmark run --siliconflow --model Qwen/Qwen2.5-7B-Instruct --output outputs/bench/qwen.json
python -m scripts.experiments.decision_benchmark run --siliconflow --model THUDM/GLM-4-9B-0414 --output outputs/bench/glm.json
python -m scripts.experiments.decision_benchmark report outputs/bench/qwen.json outputs/bench/glm.json --output outputs/bench/compare.html
```

**怎样读报告**

- `--pairs N` 为每类题组数，取 2 到 50 的偶数，共 4N 道题。每题独立调用，温度 0，输出上限 1024 tokens。题目顺序固定打乱，模型只收到本题文本。评测不替模型修复选择，不写入对局或经验库。
- 投票题中，8 号在三名候选人间选择。其余四名投票人各有两种选择且相互独立。枚举 16 种票型，复用[加权计票](../../backend/engine/voting.py)，按题设的胜率求各选项期望。半数组应改投，半数组应坚持，最优与次优至少相差 3 个百分点。平均损失等于各有效题的最优期望胜率减所选期望胜率后取平均。
- 身份题在七人三狼的 35 种组合中筛选满足所有证据的组合，假设它们等可能。参考概率为目标是狼的组合占比，绝对误差不超过 0.001 算通过。均方误差衡量与该参考概率的偏差，不等同于真实牌局上的置信度校准。
- 改投、坚持、证据更新都要求同组两题全对。超时、调用失败、截断和不合规输出不计入通过数。有效答案上的误差须结合覆盖率和共同有效题一起读。每题可展开复核。程序从种子重建题目和参考答案，对比前核对指纹、预算、提供方及模拟标记，按逐题记录重新算分。
- **防止误判**。默认种子中一直投 3 号也能命中 3/4 道投票题，但无法通过改投组。题目共用模板，结果不构成整局胜率或策略晋升证据。要评价真实协作和欺骗，请继续做换边对局。

[题目生成与判分](../../backend/eval/decision_benchmark.py) · [交叉枚举和报告回归](../../tests/test_decision_benchmark.py)

### 固定对手的双模型比较

[Track B 配对工具](../../scripts/experiments/track_b_model_pair.py)让两个模型各自对阵同一版规则玩家。每个种子共四局，每个模型分别打一次狼队、一次好人。比较时要求人数、角色、人格、座次、上下文预算、代码和评分版本一致。以下命令需要服务端环境变量 `SILICONFLOW_API_KEY`，会向供应商发送实际请求。先核对[当前价格和账号权限](https://www.siliconflow.cn/pricing)。云端别名可能更新，运行标记只记录本次观察到的名称与日期，无法锁定底层权重。

```bash
run=$(mktemp -d)
python -m scripts.experiments.track_b_model_pair play --output "$run/qwen" \
  --siliconflow --model Qwen/Qwen2.5-7B-Instruct --model-revision "qwen-alias-$(date +%F)" \
  --seed 951 --pairs 3 --players 8 --context-tokens 12000
python -m scripts.experiments.track_b_model_pair play --output "$run/r1" \
  --siliconflow --model deepseek-ai/DeepSeek-R1-0528-Qwen3-8B --model-revision "r1-alias-$(date +%F)" \
  --seed 951 --pairs 3 --players 8 --context-tokens 12000
python -m scripts.experiments.track_b_model_pair compare --a "$run/qwen" --b "$run/r1"
```

如果推理模型持续超时，可以在新目录中另起一组 `THUDM/GLM-4-9B-0414` 和 Qwen 的对照。保留原组诊断，各组独立汇报。

任一场缺失、非自然终局、有兜底、非法动作、疑似私密信息泄露或来源未证实，整个种子不计入配对结果。诊断仍保留排除原因。按种子先求均值，缺少技能机会的席位不按零分处理。差值是 B 减 A，结果包含原有系统的修复与角色保护。少于十个有效种子只作探索，不能据此排名。去掉两侧的 `--siliconflow`、`--model` 和 `--model-revision` 可以离线演练。

#### 分辨没投中和分票

每份新生成的 `<seed>-village.json` 都有 `game.village_votes`。读取终局身份，在每一天最后一轮放逐票中检查投票资格、票权和出局结果。若有加赛，只统计加赛票。无法还原的日期计入 `unverified_days`，不会当作失误。每轮的 `tally` 列出所有阵营合计的加权票数，`flips` 给出好人中哪一席从谁改投谁可以直接放逐一名狼。触发新加赛不算直接放逐。

比较结果的 `village_votes.a` 和 `village_votes.b` 只汇总四局均合格的种子。先检查 `games` 和 `missing_seeds`，缺字段的旧局不能补算。以下是原始次数，不能与按种子平均的 `camps.village.vote` 分数直接换算。

| 字段 | 口径 |
| --- | --- |
| `hits` / `ballots` | 好人投中狼的张数 / 好人实际投出的张数，警长也只算一张 |
| `no_hit_rounds` | 有狼可投且有好人投票，却没有一张好人票投中狼 |
| `no_wolf_candidate_rounds` | 候选人里没有狼，例如两名好人进入加赛 |
| `split_wolf_rounds` | 好人分别投向至少两名狼，可能已经成功放逐其中之一 |
| `wolf_exiles` | 实际放逐狼的轮数 |
| `one_vote_rounds` | 原局未放逐狼，改一张好人票就能直接放逐狼。同轮有几种改法都只计一次 |
| `consolidation_rounds` | 上一项中，只需把一张已投中狼的票转给另一名狼即可的轮数 |

这些是赛后可验证的局部结果。玩家当时未必知道目标身份。试算不改胜负、席位分或 Track C 策略，也不会把终局身份传回模型。

### 座次和选项顺序对照

[公开投票试验](../../scripts/experiments/public_vote_probe.py)用村民视角构造九人局，固定空白开局、单人报查杀、金水被带票、同一人首日报两个目标四种情形。每组轮换九次座位，让发言者、目标和投票人都坐过每个位置。只用合成发言，不读取真人局。

```bash
python -m scripts.experiments.public_vote_probe --rotations 1 --siliconflow \
  --model Qwen/Qwen2.5-7B-Instruct --cloud-tpm 43500
```

每个场景按原序、倒序、原序请求，下一组换成倒序、原序、倒序。一次轮换包含 108 次决策，修复或重试可能增加请求。任何一次失败、修复、接管或改选都剔除整组。前后两次不一致记入 `unstable_repeat`，一致但中间不同记入 `order_sensitive`。三次相同再区分投报验者、目标和其他席。空白局看位置分布，没有标准答案。这个诊断只能提示顺序敏感，无法排除模型自身波动。

同一命令加 `--paired-evidence` 可单独测「改口后，还信这份查杀吗」。同一名村民听两版发言，报验人、目标、选项和最后一句查杀都一样。一版先报查杀再重复，另一版先报金水再对同一人改报查杀。两版各测三次，交替安排哪一版先测和哪个选项顺序先测。一次轮换为 9 对、54 次决策。测试还会交换隐藏身份，校验相同证词送达的模型输入完全相同。

只要有一手被剔除就排除整对，其余依次检查重复不稳、顺序敏感。两版各自稳定才进入 `paired_evidence.transitions`。从重复报验到矛盾报验，`target_to_speaker` 表示改投报验者，`target_to_target` 表示仍投被指认者，`other` 表示其余席位。这里只测玩家是否响应公开反证，不能据此判定玩家看穿了身份或提高了整局胜率。

单步试验在创建客户端时单独设置读超时上限。默认本机模型 165 秒，硅基流动 90 秒，可用 `LLM_TIMEOUT_SECONDS` 收紧上限。每手的剩余时间仍然有效，正常对局的设置不变。

无工具调用时，只有预言家本人在收到的上下文中仍有已确认的同夜查杀，且该玩家仍可投，才会提示对应的投票编号。女巫的思考和执行使用同一套座号。[规则引擎](../../backend/engine/visibility.py)只允许袭击非狼席位，因此女巫可以从合法救人选项判断刀口阵营，无法仅凭这一点推断具体角色。无守卫时提示单救的编号与留药的代价。解药用完后没有救人选项，不能从选项读出刀口。有守卫的配置会提醒同守同救的规则，守护目标对女巫保密。平台只接受原行动列表中的完整组合，一次救人兼用毒仍是一项决策。

[争议线索](../../backend/domains/werewolf/public_disputes.py)只取本人可见的公开发言和已公布的放逐首轮票。已撤回的报票、其他人的转述、私聊和警长票不作为违约依据。好人可以质疑超出可用夜数的报验、两次身份说法不同，或与公开翻牌冲突的证词。亲验优先，旁人报验仍可能是悍跳。没有任何证据的默认分不会形成投票嫌疑榜。

无证据、全体其他存活者都可投且没有预判票型的好人投票，使用公开名单和天数确定排列，让不同席位轮流占据首尾。只对无工具的座号投票生效。角色、座号与行动仍按原映射校验。每个位置均匀出现不代表每个座号会被模型均匀选中。

### 用复盘建议对战

[历史抽取器](../../scripts/experiments/learned_snapshot.py)只读打开已冻结的 SQLite 快照，在临时内存库重放准入和召回。每条候选至少有两个不同阵容的合格来源，同局副本不增加样本量。仅使用已审核、学习完成、来源可核实且符合角色和阶段白名单的通用建议。保留原库和快照，实验目录只保存匿名来源摘要、版本指纹与统计。

```bash
trial=$(mktemp -d)
python -m scripts.experiments.track_c_learned /path/to/finished.sqlite \
  --output "$trial" --seed 1301 --pairs 10 --players 9 --context-tokens 12000 \
  --siliconflow --model Qwen/Qwen2.5-7B-Instruct --model-revision "qwen-alias-$(date +%F)"
```

使用硅基流动前请在个人环境设置 `SILICONFLOW_API_KEY`，按[服务商定价](https://www.siliconflow.cn/pricing)确认模型和额度。可在 `track_c_learned` 与 `track_b_model_pair` 的云端命令增加 `--cloud-tpm 43500`。这是实验预算示例，默认关闭。每次按服务商返回的总 token 数安排下一次请求，响应时间计入间隔。失败或无用量时预留 4096 token，排队时间从本手期限扣除。同一进程的多个座位、修复调用和赛后复测共用预算。不同进程及 SDK 内部重试不共享这一排队机制，同一个模型请串行跑不同版本。断点会核对预算。

启动前按座次和身份核对牌组。与学习来源重复或不同评测种子发出相同牌组时，命令会在请求模型前退出。通过检查的牌组数记在 `sources.held_out_lineups`。同一模型使用两种策略，每个种子交换阵营，十组共二十局。基线不带建议。候选只在匹配角色和阶段时收到建议，不能代替模型改选。报告中的 `tips_requested` 记录请求附带条数，`tips_in_prompt` 记录通过上下文裁剪并随模型决策返回的条数，`baseline_tips` 应为零。看到建议不能证明采纳。胜率区间和配对符号检验以种子为单位。没有独立回归和采纳证据时保留基线，有兜底、非法动作、风险标记或模型来源缺失时拒绝候选。工具不写回线上策略。它与下文有显式改选的手写策略对战分开统计。

单局与汇总的 `seer_votes` 进一步检查预言家是否投给本人已经验出的狼。只统计指定模型执行的放逐或加赛票，按基线 `baseline`、建议进入提示 `prompted`、被裁剪 `trimmed` 和未提供 `not_offered` 分组。逐票核对当时本人收到的私验、存活且可投的目标和执行事件。未发现可投查杀记 `no_target`，证据缺失记 `unverified`。有机会时，规则改票 `overridden` 和修复 `repaired` 单列，只有其余自主投票用于计算 `hit / (hit + miss)`。分母为零时不报告命中率。建议组命中不代表建议促成了这张票，也不会触发晋升。

两种工具每局完成后原子写入校验文件，按原参数和原目录重跑可以续测。修改模型、代码、来源或预算后请新建目录。离线规则演练只验证流程。可运行 `python -m pytest -q tests/test_track_b_model_pair.py tests/test_learned_snapshot.py tests/test_track_c_learned.py` 检查版本隔离和恢复。

### 怎样核对协作与采纳

| 问题 | 字段 | 口径 |
| --- | --- | --- |
| 哪个阵营赢了 | `balance` | 好人胜、狼胜、终局原因和同牌同胜方的副数。与拿建议的阵营分开统计。 |
| 查杀有没有传出来 | `balance.village_exchange` | `live_red_days` 只计预言家有白天发言且已验出在场狼的天数。`red_report_days` 要求有可解析的公开查杀且符合此前本人查验。只核对目标和结果，不能证明夜次、动机或说服关系。 |
| 旁人有没有跟 | `matching_ballots / other_good_ballots` | 当天公开查杀后，其他好人的首轮实投，排除兜底、警长竞选和加赛。重复报验不增加分母。 |
| 是否自然做出建议动作 | `advice_alignment` | 按预言家投亲验狼、查新目标、狼人兑现报票、同刀、被问后直答拆开。先看可核实机会数，再比较一致与相反的次数。无机会时比例为空。裁剪、修复、干预和缺证据均不能计作自主采纳。 |

[报验审计](../../backend/eval/village_exchange.py)和[行动核对](../../backend/eval/advice_alignment.py)仅在赛后读取事件，不把身份真值返给模型。未识别的隐晦说法不会自动算作错误。对局内只允许本人使用私验，旁人拿到的始终是可以被质疑的公开说法。

**如何读好人的投票回执。** 旁人依据公开报验、历史首轮放逐票和当下未撤销的报票独立判断。对跳、报验与投向冲突或翻牌反证优先质询。有独立支持才能建议集票。报票只是意向。真实角色只在终局审计时用于核对命中。

在 `balance.village_exchange` 中，`weigh` 表示待核实，`challenge` 表示有疑点，`concentrate` 表示可考虑集票，`protect` 表示有金水证词。各模式下 `*_ballots` 是可核实的模型首轮实投，`*_hits` 是投狼票，`*_accused` 是投给报验中被指控者的票。后两项可能不同。跨日跟进看 `continued_ballots` 与 `continued_hits`，它们是上述模式的子集。加赛、模拟、干预、修复和未匹配上公开票的回执不计入成绩。预言家初答失败时按 `invalid_*` 分开查截断、格式、意图冲突、非法动作和传输错误。

新实验另存 `games[].exits`，跨局对战在 `balance.exits` 汇总。只计与终局状态一致的实际死亡，按 `attack`、`milk_through`、`poison`、`vote`、`hunter`、`boom` 分开，后缀是**出局者**的阵营。比如 `hunter_village` 是猎人开枪带走好人。`first_night_*` 是首夜刀口、同守同救或毒药造成的死亡子集，不含开枪连带死亡，不能再累加。缺少证据返回 `null`。仅在有效统计里，未出现的类别可按零处理。

### 同一行动的有无建议对照

在上面的跨局对战命令加 `--shadow-decisions 6`，并换空目录。每局结束后选择至多六次可核实的决策，每次最多额外请求三次模型，不含 SDK 重试。默认关闭。查看 `advice_shadow`，它有独立的调用回执，不能合并到正式决策数。

1. [重放器](../../backend/eval/advice_shadow.py)保留模型实际看到的视角、选项顺序、预算和参数，只在内存中移除本次确实送达的建议。多轮调用、缺证、兜底和规则改选不算作自主决策。
2. 轮换顺序请求一次有建议、两次无建议。看 `selected → complete → stable → stable_changed`。有建议的复测须与正式行动一致，两次无建议也须一致。再比较两组行动。对有明确方向的建议，才区分 `towards` 和 `away`。单纯改词不算改招。
3. `vote_futures` 只看稳定改变的票。冻结正式局收齐所有票、尚未放逐的那一刻，保留原票或换成无建议时那一票。用三组配对种子跑到终局。干预前的发言和票权不变，之后的遗言、加赛、警徽、猎人、夜间技能和后续投票都重新决策。原局后续事件不参与计算。

[实验续演器](../../scripts/experiments/ballot_futures.py)另在每轮按公开得票选一个示例，见 `ballot_futures` 和汇总 `balance.local_futures`。两类续演都用本地座位策略，无模型请求或对局写入。每个样本有三对本地结局，不能作为三副独立实战。赛后才可读真身份。真实胜负、行动对照和模拟结局分别统计。

每个示例的 `paths` 保存三条配对结果和种子。先核对当日放逐是否改变，再看两条路线都经历的夜晚和放逐轮。`later_attack_changes` 只比较共同夜晚的狼队合票目标，路线提前结束导致缺少的夜晚记入 `one_sided_nights`。`later_exile_changes` 比较共同投票日的实际放逐。`stable_pair` 表示三组胜方组合完全相同，只有三次都朝同一方向翻盘时 `unanimous_reversal` 才为真。

报验诊断查看 `balance.village_exchange` 的 `delivery_*`、`initial_*`、`final_*` 与 `trace_unverified`。预言家可选择报验、保留或自行发言，只有明确选择报验时系统才按本人查验组织发言。其他玩家看到的是公开证词。被质询时优先回应，已出局者的公开证词可被核对。送达不保证报验，报验不保证被采信。

### 改票后对方也会变招

`ballot_futures.cases[].reaction_study` 使用相同投票点和三组种子，对原投、改投分别续演。保留原本三组 `paths`，再用以下夜间应对重算。没有合法的不同动作时，沿用相同轨迹。

| 变化 | 只用当事人当时看得到的依据 |
| --- | --- |
| `wolf_pressure` | 狼队在合法刀口中优先找前一天最终轮投过狼队的人，发生加赛则用加赛票 |
| `village_rescue` | 可救时女巫优先救人，毒药目标前一天最终轮不足两张票时暂缓。守卫优先保护唯一存活的公开报验者，仍要满足守护限制 |
| `both` | 双方都按上面的方式调整，后续夜晚可继续回应 |

先看 `tested`，至少有一条路线可以实际换招才算。只要某组从翻盘变成没有翻盘、从没有翻盘变成翻盘，或方向相反，就记 `sensitive`。两条路线同时从狼胜变成好人胜，不会改变这一票的相对作用。`robust_reversal` 要求确有反制机会、原先三组都同向逆转，而且每种应对下仍然如此。它仅代表这些本地策略的结果。不能当作实战胜率、模型重打或新训练样本。

### 按投票场景筛选建议

带 `--shadow-decisions` 的新批次会写出 `advice_shadow.vote_contexts`。按实际进入模型的投票视角区分亲验、查杀、金水、争议、首日或后续无报验、狼队和加赛。每条记录先核对角色与建议送达，再看稳定改票。赛后核对是否从同阵营改投对手（`target_gain`）或相反（`target_loss`），再比较三组续演和夜间变招。命中率和最终胜负分开记。

```bash
# 只读原始逐局记录，重新核对，不能用留出集来选择要暂停的建议
python -m scripts.experiments.track_c_review --trial "$trial" --diagnostics --vote-screen
# 如有需要暂停的场景，用新牌组试验。人数、模型和版本等参数须与原批相同
next_trial=$(mktemp -d)
python -m scripts.experiments.track_c_learned /path/to/finished.sqlite \
  --output "$next_trial" --seed 1401 --pairs 10 --players 9 --context-tokens 12000 \
  --siliconflow --model Qwen/Qwen2.5-7B-Instruct --model-revision "$revision" \
  --cloud-tpm 43500 --shadow-decisions 6 --screen-from "$trial"
```

上述示例要求原批也设置相同的 `--cloud-tpm`、`--shadow-decisions` 和 `$revision`。旧批次缺少场景回执时去掉 `--vote-screen`，不能据此筛选。完整来源批中只采用两边都可核实的牌组。同一角色和场景至少两副牌显示命中变差或续演稳定变差，且没有任何有利命中或续演、没有反制敏感样本，才列入 `pause`。相反的证据只记为 `retest`，其他保留 `observe`。三次续演仍只是一副牌。

`--screen-from` 只在下批离线实验移除匹配场景的建议，重新计算提示预算，不改动任何落库经验。有暂停项时更新候选版本，固定来源批、名单和牌组指纹。复核筛选后的候选时，独立回归必须复用同一筛选来源，换全新牌组。禁止把已筛选的批次再次当筛选源。正式晋升条件见下文。

### 同牌复核不同迭代

对同一模型分别跑各版本，保留各自的 `track_c_learned` 断点目录，再按时间顺序传入[对照工具](../../scripts/experiments/compare_iterations.py)。命令只读磁盘，不请求模型，也没有策略写入权限。

```bash
python -m scripts.experiments.compare_iterations "$baseline" "$round1" "$round2" "$round3"
```

- 模型与版本标识、人数、上下文预算、建议来源、候选和基线须一致。程序可以不同。取共同种子，核对双方换边记录与座次人格指纹。任一版本缺局、有兜底、非法动作、隐私告警或基线收到建议，整副牌从全部版本剔除。查看 `excluded` 和每版 `outside_comparison`。旧版未采集的指标保留 `null`。
- `village_wins` 是好人赢的局数，`advised_wins` 是收到候选建议的一方赢的局数。`wolf_to_village` 和 `village_to_wolf` 对照前一版同种子、同建议阵营的实战胜方。版本同时改变多个机制，不能据此把胜负变化归功于某一条策略。
- 每天只统计可以核对的最终一轮放逐，包括加赛。按放逐狼、没有可投的狼、好人没有票、好人无人投中、投中一只但未放逐、投向多只但未放逐分成六类。后两类只数好人投过的不同狼目标。`one_vote_flip` 表示某个好人改一票就能当轮放逐狼，`consolidation_flip` 要求改前改后两只狼都已有好人票。这两项是子集，不能和六类相加，也不代表最终翻盘。
- 模拟路线按改票案例和配对次数分别统计。建议是否值得晋升仍须在同一程序版本下做下面的审查，不能拿开发期间反复使用的牌组当独立回归。

比较结果里的 `village_win_delta` 先在同副两局中合计好人胜局变化，再做双侧符号检验。双方各翻一局计一副平手。另保留按局的正反变化数。`reactions` 按投票点统计反制机会、敏感和稳健翻盘。旧记录缺项返回 `null`。使用不同的 `cloud_tpm` 不参与同口径比较。

### 跨局建议的晋升审查

[离线审查](../../scripts/experiments/track_c_review.py)只读逐局断点。它按模型、策略和实验参数分开统计，拒绝混用不同来源、不同程序或重复牌组。旧断点缺少行动证据时保留缺口。校验和用来发现损坏或混批，不能验证记录的创建者。

第一次实验使用上文命令，增加 `--shadow-decisions 6`。先在原目录复核，只有 `ready_for_holdout` 为真才值得启动独立回归。保留相同的模型版本标识、人数、上下文、源库和参数，另选与训练、首批都不重叠的十副牌并写入新目录。以下命令都不会调用模型。

```bash
python -m scripts.experiments.track_c_review --trial "$trial" --diagnostics
python -m scripts.experiments.track_c_review --trial "$trial" --holdout "$holdout"
```

加 `--diagnostics` 可以复核失败发生在哪几副牌。任一边缺证，都将整副牌从对应的诊断分组移出。审查仍使用全批记录，不会通过删掉失败样本来晋升策略。

- `model_only` 要求两局都没有兜底、非法动作、隐私告警、基线误收建议或模型证据缺失。这里的 `advised_wins` 只指分配到候选的阵营获胜，不保证提示实际送达。
- `with_replays` 还要求建议来源、角色分数、送达、三次复测与改票续演证据齐全，且两边均有入选决策。没有合格样本的分组返回 `null`，不能解读为零胜或零采纳。
- `excluded` 以种子列出未进入后一组的原因。`unverified_shadow` 既可能是某次回答需要纠错，也可能是实战承诺等依据无法独立复核。诊断分组可能有选择偏差。
- `shadow_gaps` 按种子和候选阵营定位 `unverified_shadow`。例如 `original_unverified` 表示实战行动或判断依据无法核实，`hidden_policy_overridden` 表示第一次去掉建议后触发规则改选，`repeat_policy_overridden` 对应第二次。`incomplete_replays` 表示三次复测没有全部完成，可能和前两项同时出现。`replay_receipt` 表示云端复测回执不完整或含错误。多条原因可能源于同一手，不能相加当作失败手数。进一步核对逐局的 `advice_shadow.issues_by_arm`、`excluded` 和 `advice_alignment`。

| 要回答的问题 | 如何判定 |
| --- | --- |
| 这局改招了吗 | 同一决策有建议重放与原行动一致，两次无建议行动一致，两组之间确实不同。改票后投向未必符合建议。 |
| 不同牌局都朝建议改变吗 | 按种子合并换边两局的 `towards - away`。要求顺向总数更高、双侧符号检验 p < 0.05、稳定改招数超过不稳定决策数。 |
| 改票能改善局面吗 | 只对稳定改票做三次配对续演。全部续演的净收益和三次一致反转的案例净收益都要为正。三次模拟不增加真实局数。 |
| 对手变招还能改善吗 | 另看真正触发过夜间反制且效果未改变的改票。建议获益数的下界须严格高于无建议获益数的上界，否则记为 `counterplay_inconclusive`。 |
| 实战也变好了吗 | 两批各十个换边种子。每批候选阵营实战胜场占比的 95% Hoeffding 区间下限须高于 50%，配对符号检验 p < 0.05，且各角色任务分、过程分均值都不能退步。 |

反制核对逐局计算，再分批相加。某局可核实改票数为 N，有反制且结论未变的改票数为 R（`reaction_tested - reaction_sensitive`）。原路线三次都支持建议的改票数为 A，三次都支持无建议的为 C。记录只存汇总时，不能假设两组是同一手。故 `robust_advice_min = max(0, A + R - N)`，`robust_control_max = min(C, R)`。有改票却缺少反制记录的旧批次会标记 `missing_counterplay`，不能晋升。没有触发反制的立即胜负仍计入原路线统计。反制证据不足不会否定已经核实的改招。

`trial` 和 `holdout` 分别保留方向、角色差值和原因。证据不足返回 `needs_more_trials`，发现有害结果或安全问题返回 `rolled_back`。两批均过关的 `promoted` 只给出推荐版本，工具不会修改线上策略。默认实验关闭复测，不能单凭送达或高分获得推荐。见[正反例](../../tests/test_advice_promotion.py)。

### 手写策略对战

[对战工具](../../scripts/experiments/track_c_duel.py)默认只用规则玩家。指定本机端口及模型才进行模型调用。基线为 `actor-v1`，候选 `actor-v2-pack-consensus-seer-check` 尝试跟随唯一领先的可见狼队提议，或投给预言家已经查验的合法狼目标。固定人格、角色和座次，记录原选、建议、是否干预及执行事件。原本同意和被修改后执行分开计数。

- `--stage direct` 用 10 个种子逐对换边，共 20 局。按独立种子计算双侧符号检验和保守的 95% Hoeffding 区间。
- `--stage regression` 从起始种子加 10 开始，另用 20 个种子，每副牌跑全基线、仅狼人换策略、仅预言家换策略，共 60 局。两项回归分别记在 `regression` 和 `seer_regression`，共享的 20 局基线只计一次。每个种子先对同角色席位取均值，再计算相对基线的变化率。基线为零而候选为正时记为增长 100%，两者为零时记为 0。报告的 `target_role_avg_score_delta`、`role_task_score_delta` 为逐种子变化率的均值。例如 80 分降到 76 分，绝对差为 −4 分，相对变化为 −5%。阵营胜率另算胜场比例之差。
- 默认 `--stage all` 合计 80 局，才可联合判断。两种干预都要在换边及各自回归中有执行证据。任一角色未通过就保留基线。模拟成绩、未执行干预和单阶段结果无法支持晋升。公开发言的泄露标记是规则初筛。该脚本仅输出建议，不更新线上策略或经验库。试验未通过时继续使用原策略。

复读断点会核对实验指纹和内容校验值。模型、代码或设置变化时使用新目录，保留原始结果。狼队另报三个量，`pack_adopted` 按已执行的夜间改选票数统计，`pack_override_nights` 按发生改选的夜晚统计，`pack_target_changes` 统计把这些票一起还原、固定其他票后团队目标改变的夜晚。后者只衡量当夜选择，不推断谁最终死亡或整局谁会获胜。详见[团队结果测试](../../tests/test_track_c_pack_effects.py)与[项目验收方法](rubric.md)。

每局的 `fallback_trace` 只记录触发兜底的日期、阶段、席位和初答、修复后的错误类别，不保存错误原文。空类别表示缺少错误记录，`other` 表示未识别到已知类型。错误类别只能辅助定位，不能据此断言候选策略引发了兜底。

### 暂停和恢复实验

在上述对战命令后增加 `--checkpoint /tmp/moon-duels`，模型实验再加 `--model-revision` 和固定的模型文件摘要。摘要由实验者提供，同一服务别名背后的模型也可能变化。每局自然结束后，工具把比分、策略干预、执行序号及配对所需的数值单独写入本地文件。文件不含发言原文或推理记录。

中断后使用同一命令继续。整局写完才会参与配对，未结束的局从该种子开局重跑。工具会核对文件校验和、后端与对战脚本指纹、模型标识、人数、起始种子、上下文预算和发言格式开关。有变化就用新目录重测，旧文件可以保留供复核。独立完成两个阶段后，用同一目录和起始种子运行 `--stage all` 可合并判定。请在仓库外保存记录。

### 从数据库核对一次策略试验

- 手动提取、批量生成和开局召回都通过[来源检查](../../backend/infrastructure/persistence/knowledge.py)。只有审核通过、允许发布、任务完成且学习状态为 completed 的对局可以作为来源。模拟决策、学习阻断原因和已记录的轨迹缺口都会排除该局。批量生成在最近 30 份允许发布的报告内筛选，不自动向更早的报告补足。
- [研究接口](../../backend/interfaces/http/research.py)的 `POST /api/evolution/cycle` 可选择 `report_ids` 和 `seeds`。省略种子使用默认值。显式提供时必须是 20 个互异整数。生成候选前按座次与角色检查牌组，训练阵容不完整、座号重复、身份配比不符合该人数的标准规则、评估阵容重复或撞上训练牌组时返回 422。离线对战同样排除不合格的历史牌组。每个候选会触发 40 局，真实模型可能产生费用，勿在生产环境当作探活请求。
- [持久化流程](../../backend/infrastructure/persistence/evolution.py)将候选修改传给候选组，基线组不携带该修改。核对 `comparison.paired` 中的种子、分差和不完整样本，查看 `promotion_gaps` 中的证据缺口，再比对 `decision.status`、试验状态、补丁状态与汇总。晋升为 `promoted`，明确退回为 `rolled_back`，需要补测为 `needs_more_trials`。最后一种保留候选身份。单看旧字段 `accepted=false` 无法区分后两者。
- **补丁是否送达**取决于正式动作选择时的实际输入。只有版本吻合且裁剪后仍带有非空补丁的请求才标记 `strategy_patch_in_prompt`。按请求去重，女巫同一决策同时救毒只算一次。检查每局 `metadata.strategy_patch_prompt_count` 和 `strategy_patch_wrong_role_count`。每局候选至少送达目标角色一次，基线必须为零。角色或版本不符、缺记录、裁剪完毕均不支持晋升。自定义执行器必须提供自己的记录。即使有送达证据，模型仍可能忽略建议。这里核对的是版本补丁，和按阶段下发的 `advice-v2` 不混计。
- **补丁改变了哪一步**可用 `shadow_decisions` 开启复测。传 0 到 3 的整数，默认 0。每个候选局最多复测指定次数，每次最多新增三个逻辑请求，供应商重试另计。复测不提交动作。逐局 `metadata.patch_shadow` 绑定补丁内容摘要、种子和局号。只有可明确核对方向的建议才能支持晋升，例如预言家公开本人验出的在场狼。无法判定意图的自由文本不计为采纳。
- `comparison.paired.patch_effect` 按种子统计顺向、逆向和持平。需顺向显著占优、总净改招为正、稳定变化超过复测噪声，再过原有角色和安全门槛。缺复测时即使评分上升也不能晋升。显著逆向时回滚。该服务流程评估角色补丁，与上文换边检验的整套阶段建议分别判定。见[回归用例](../../tests/test_patch_effect.py)。
- 试验结论写入试验与补丁记录。在线召回仍独立检查建议来源，试验晋升不代表线上所有房间已采用。可用 `python -m pytest tests/test_evolution_cycle.py tests/test_track_c_recall.py -q` 在临时数据库核对以上分支，测试替换了模型推理，不能证明胜率提升。

比较新旧策略时应保留未参与选择的独立种子集和人工标注集，分角色报告任务完成度、干预率、时延与不确定性。评审分、晋升状态和胜率分别回答不同问题。相关研究包括 [Werewolf Arena](https://arxiv.org/abs/2407.13943)、[评审偏差](https://arxiv.org/abs/2306.05685)、[多轮沟通博弈](https://arxiv.org/abs/2309.04658)与 [Reflexion](https://arxiv.org/abs/2303.11366)。来源数量、质量阈值和用语白名单均为项目实现选择。

## 本地回归

以下测试使用临时 SQLite、固定输入或测试客户端，无需真实模型。第一组覆盖规则证据、模拟局和异步幂等，第二组覆盖独立来源、任务状态与离线对赛。测试入口见[用例配置](../../tests/conftest.py)。

```bash
unset AIWEREWOLF_SQLITE_PATH
python -m pytest tests/test_track_b_vote_replay.py tests/test_model_evidence.py tests/test_table_interactions.py tests/test_reply_grounding.py tests/test_reply_calibration.py tests/test_track_c_duel.py -q
python -m pytest tests/test_audit_decisions.py tests/test_decision_evidence.py tests/test_track_b_execution_evidence.py tests/test_per_step_scorer_coverage.py tests/test_review_display.py tests/test_review_metrics.py tests/test_api.py::test_post_game_analysis_is_async_persisted_and_idempotent --tb=short -rs
python -m pytest tests/test_track_c_delivery.py tests/test_track_c_recall.py tests/test_evolution_cycle.py tests/test_track_c_evolution.py::test_tournament_does_not_wait_for_viewers tests/test_track_c_evolution.py::test_paired_tournament_rejects_role_task_degradation_despite_score_lift --tb=short
```

[执行证据反例](../../tests/test_track_b_execution_evidence.py)覆盖缺段与错序、错误引用、视角错配和重复理由。另有[跨两局的持久化测试](../../tests/test_decision_evidence.py)，覆盖重复执行不增加来源数、晋升、任务未完成时不可用，以及来源失败后不再进入新快照。[跨局传递测试](../../tests/test_track_c_delivery.py)还会注入完成事件入队失败，核对回滚后重试、旧令牌失效及下一局模拟客户端实际收到的提示。

## 自主决策联调记录

2026 年 12 月 22 日，使用硅基流动、七个模型席位、种子 `6351`、温度 0、`direct` 模式和 `autonomous-v1` 进行端到端对局。每桌使用同一种模型，评分版本为 `v5-action-evidence`。两桌都在第二天因狼人数量达到胜利条件结束。

| 模型 | 完成请求 / 客户端请求 | 引擎动作 | 动作修复 | 兜底 | 非法动作落地 | 角色策略改选 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Qwen/Qwen2.5-7B-Instruct | 37 / 38 | 36 | 2 | 1 | 0 | 0 |
| THUDM/GLM-4-9B-0414 | 35 / 36 | 34 | 1 | 1 | 0 | 0 |

请求数包含修复调用，客户端内部重试不单列。Qwen 出现一次连接失败，GLM 出现一次超时。两桌均生成了角色评分，均未识别到明确的预言家直接报验，无法据此评价查验信息传播效果。两桌共用发牌种子，不能作为两个独立样本，也不能用于模型排名。

这次记录对应引入短座号选项前的开发版本。改动后只复测了 Qwen 首夜的守卫与两名狼人，其中一次夜袭需要修复，三次均未兜底。菜单和重试映射可通过[决策协议测试](../../tests/test_autonomous_decisions.py)核验。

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
