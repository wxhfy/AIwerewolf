# 角色如何判断、发言和选择目标

排查“模型明明选了甲，为什么最后投给乙”时，先确认玩家当时知道什么，再查策略是否改写了选择，最后到引擎事件中确认实际动作。以下机制适用于服务端模型房。单机桌和离线回放有各自的行为来源。

## 从公开声明到主观判断

[发言解释器](../../backend/agent_memory/speech.py)从本席可见的发言中识别身份声明、查验声明、立场、投票承诺与撤回。[记忆归纳器](../../backend/agent_memory/reducer.py)更新主观信念、关系和证据图，并对照后来的投票检查承诺。

- “我是预言家，昨晚验了 3 号”属于发言者的声明。听众不能把该声明当成本席私有查验。
- 两位仍有有效声明的玩家同时声称同一个唯一身份会形成对跳。这里只表示存在冲突，哪一方说真话仍待验证。
- 主动撤回与未解释的立场反转分开记录。否定、反讽、条件句和省略指代仍可能误判。需要估计识别率时，应对独立样本做人工标注并记录争议。

在线解释器只更新角色的[单局记忆](COGNITIVE_MEMORY.md)。赛后 [speech_signals](../../backend/eval/speech_signals.py)负责核对已公开的文本和票型引用。两套规则使用场景不同，不能把赛后提取到的标签当成当时模型已知的证据。

## 三组候选排序

[策略快照](../../backend/domains/werewolf/strategy.py)按当前玩家的可见名单和主观记忆评估其他存活玩家。各组最多保留 5 人。分数限制在 0 到 1 之间，未入选的目标在 `strategy_score_for_option` 中返回 0。该分数不决定目标是否合法。

| 排序 | 依据 | 主要用途 |
| --- | --- | --- |
| `suspect_ranking` | 主观狼人概率、置信度、矛盾次数、对跳和信任 | 投票、查验等需要比较嫌疑的选择 |
| `protection_ranking` | 主观好人概率、置信度、公开影响力和信任 | 守护、传递警徽 |
| `wolf_attack_ranking` | 非狼可能性、影响力、威胁和置信度 | 狼人夜间目标。主观狼人概率和置信度均至少为 0.99 时排除 |

[上下文构造器](../../backend/domains/werewolf/context.py)将策略快照整理成 `inferences` 和 `current_task.guidance` 等字段。模型看到的是带来源的推断与任务提示。策略快照还供确定性兜底和角色规则比较候选使用。最终候选始终来自引擎的 `ActionSpace`。

## 什么时候会改动选择

[角色规则](../../backend/domains/werewolf/decision_policy.py)在规划器解析并校验选择后执行。有可替代选项且新旧选项不同时，记录 `policy_overridden`、`policy_original_option_id` 和 `policy_reason`。规则采用的证据强度有区别，尤其要区分亲历事实和他人的公开声明。

| 角色 | 触发情形 | 可选调整 |
| --- | --- | --- |
| 女巫 | 当夜受害者为自己，存在合法的单独自救选项，原选择没有使用解药 | 改为自救 |
| 狼人、白狼王 | 放逐票选中了已知队友 | 从其他合法目标中选择 |
| 预言家 | 想投给自己已验明的好人，或重复查验 | 尝试改投其他候选人，或查验尚未验过的玩家 |
| 猎人 | 唯一有效的预言家声明者曾公开表示猎人是好人，猎人选中了该声明者 | 尝试避开该目标。这是基于公开发言的启发式保护 |

这些调整只描述当前模型规划器。真人输入和游戏规则应查阅[引擎](../../backend/engine/game.py)。若模型调用异常，规划器还可能直接返回确定性兜底。对账时应同时检查 `fallback_used` 和 `safe_degradation_used`。

## 公开发言为什么变化

1. [发言检查](../../backend/domains/werewolf/communication.py)将内部玩家 ID 替换为显示名。空发言、泄露内部评分和特定狼队私有视角会触发违规。公开跳身份、假报查验等可以保留为策略声明，警告本身不会强制改写。
2. [规划器](../../backend/domains/werewolf/planner.py)对未通过检查的发言改用替代文本，记录 `speech_policy_violations`、`speech_rewritten`。新旧两段自身发言去掉空白后都至少 40 个字符，且相似度达到 0.82 时，尝试修复重复。`speech_repetition_detected` 和 `speech_repetition_repaired` 分别表示发现与成功修复。
3. 引擎发布前仍可能清理文字、分段。[赛后评分](../architecture/track-b-c.md#决策证据)核对真正公开的段落。策略覆写、兜底、违规改写及重复修复等步骤保留审计记录，排除在自主经验抽取之外。

## 本地回归与历史样本

```bash
unset AIWEREWOLF_SQLITE_PATH
python -m pytest tests/test_werewolf_strategy.py tests/test_werewolf_decision_policy.py tests/test_werewolf_communication.py tests/test_werewolf_planner.py tests/test_agent_memory.py --tb=short
```

[2026 年 9 月 21 日的七人局](../archive/MODEL_VALIDATION_GLM.md)使用 `glm-4-flash-250414`，记录 28 次决策、0 次非法动作、234 条 Harness 事件。当时的策略检查另记有 7 份角色记忆和 42 条声明，没有观察到对跳或改口。另一局托管 GLM 的 46 次决策属于不同实验。两局都不能用来估计当前对跳识别率、模型价格或策略胜率。
