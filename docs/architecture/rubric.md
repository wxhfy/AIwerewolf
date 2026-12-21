# 项目评分准则与验收方法

**主选 Track B。** 评审看四项，满分合计 100。进阶课题只占一项，B 与 C 不叠加。结算页的 0–100 分只评价一名玩家在一局中的表现。它和逐条决策分、项目评审分各有用途。

[建议对战与版本留存](track-b-c.md#用复盘建议对战) · [系统分层图](../assets/system-layers.svg) · [从一票走完整条链路](walkthrough.md) · [评分字段和实验命令](track-b-c.md)

| 评审维度 | 已实现，可检查的证据 | 仍需怎样验证 |
| --- | --- | --- |
| 单 Agent 能力 20% | [分席提示与决策流程](../agents/AGENT_HARNESS_V2.md)、[角色策略](../agents/WEREWOLF_STRATEGY.md)。核对角色目标、可见事实、候选动作、公开理由、修复标记和执行事件。用[投前推演对照](track-b-c.md#投前推演对照)区分读报票、比较票型和使用条件建议。用[四种人格的同场对照](../../scripts/experiments/persona_probe.py)和固定材料重放质问，分开统计原答与改写 | 用相同模型、机会和预算比较不同角色及人格。量化有效回应、证据引用和履职差异，独立盲评校准。加载一条提示无法证明行为有差异 |
| 多 Agent 协作 20% | [视角隔离](../../tests/test_visibility_final_agent_input.py)、[技能与回合](../../tests/test_werewolf_harness_integration.py)、[密封投票](../../tests/test_vote_scheduling.py)、[狼队提议对照](../../scripts/experiments/pack_ab.py)。核对谁能看到提议、谁改变选择、最终集火对象有无变化 | 用 `--factorial` 交叉测试遮蔽提议与反转候选顺序。结合跨日投票、质问、伪装和交叉验证判断协作。队友同票可能来自位置偏好 |
| 工程与完整度 30% | [分层与故障说明](README.md)、[接口测试](../../tests/test_api.py)、[页面验收](../../frontend/scripts/model-smoke.mjs)、[部署说明](../../DEPLOY.md)、[演示视频](../assets/moon-village.mp4)。验收开局、断网、重连、访客权限、结算和异步复盘 | 分别记录单机、模拟模型、真实模型及集群的环境和结果。部署配置不能证明生产容灾已验收。Pages 只提供浏览器单机体验 |
| 进阶 B 评测与复盘 30% | [多维计分](../../backend/eval/review.py) → [关键决策与反事实](../../backend/eval/track_b.py) → [报告](../../backend/eval/report_html.py) → [跨局榜单](../../backend/infrastructure/persistence/leaderboards.py)。用下方案例验证错误定位、建议和版本区分 | 能分组只是第一步。用[配对试验](track-b-c.md#固定对手的双模型比较)固定规则、座次、角色机会、模型预算和评分版本，报告独立种子数、差值、区间及排除条件。缺少匹配数据时不排优劣 |

## 三项联动验收

| 验收项 | 可核查的结果 | 反例 |
| --- | --- | --- |
| 好人阵营协作 | [同一段公开证词](../../tests/test_village_followup.py)在对跳、撤票、跨日和警长归票时如何处理，再看[实际票据](../../backend/eval/village_exchange.py) | 交换报验者隐藏身份，旁人的提示保持一致。跟票与投中狼分开统计。 |
| 多轮反事实 | [快速桌](../game/quick-table.md#改一票试试)能接手下一手并比较所有合法打法。[实验](../../tests/test_ballot_futures.py)用三组种子复测后续夜袭、放逐和胜方。 | 原局后续事件清空后仍能复现。模拟结果不加入真实战绩。 |
| 跨局学习 | [先复测采纳，再独立回归](track-b-c.md#跨局建议的晋升审查)，核对候选指纹、方向、改票收益和同角色成绩。 | 仅送达、原就一致、仅靠改写、换边缺一局、重复阵容或缺角色评分时不能推荐。 |

## 三局受控样例

运行 `python -m pytest -q tests/test_track_b_rubric_demo_report.py tests/test_track_b_rubric_evidence.py`。测试从当前代码构造三局，在临时目录生成报告，校验每条引用。想逐条阅读，可运行 `python -m scripts.build_rubric_demo`，打开生成的 `docs/track_b_rubric_demo_report.md`。同目录的分局 HTML 是各局原始复盘，额外的受控推演只出现在汇总演示中。

- 第一局检查预言家不报查杀、误投、女巫误毒、守卫连守和猎人误射。预言家一人改票后，猎人从五票降为四票，仍被放逐。错误能被定位，改变这一步却未必改变结果。
- 第二局检查狼人公开说漏嘴。只分析减少泄露的替代说法，无法预测其余玩家会如何投票。
- 第三局狼人投队友，缺乏证据区分切割和失误，标成存疑。它不进入反事实覆盖率的分母。

受控演示允许对构造的动作执行分析。四条规则重算与两条发言影响估计分开统计，缺失记录不发推演编号。演示不会写入真实模型榜单或学习库。

## 现场复核一处失误

1. 从报告中找到女巫同夜对同一玩家既救又毒的执行事件，核查是否经过选项修复。没有初答证据时，只评价实际动作。
2. 固定狼队最终刀口和守卫选择，分别重放原动作、只救、只毒和双不用。若同守同救已致死，仅撤毒仍救不活。建议应指出用药冲突，不能把每次死亡都归因于毒。
3. 对照规则分与附加调整。目标没活下来不奖救人成功。只有撤毒可避免该次死亡且符合其他条件时才追加误毒减员扣分。用没有用药的对照局排除误报。
4. 核对报告中的事件号、合法替代动作、结算结果及建议。推演只说明当夜结果。改一票时同理，平票需要加赛时不能虚构加赛赢家。
5. 在服务版评测页按阵营查看独立对局数、席位数、模型和策略版本。核查样本来源与兜底、修复覆盖率。历史报告不回写，同一计分版本内才比较分数。

## 另两条进阶路径

- **A 通用 Agent** 要求自主读改代码、构建、测试、失败回滚和审核。常规 CI 与人工迭代不满足这项要求，项目未选 A。
- **C 自进化 Agent** 只调整策略。人格和角色规则保持固定。[候选生成与版本追踪](../../tests/test_track_c_evolution.py)和[召回](../../tests/test_track_c_recall.py)可以单独验证。要证明进化有效，还需让实际生成的终版与初始版完成 20 局换边对战，证明显著提升，保留失败和回滚记录。[手写策略对照](../../scripts/experiments/track_c_duel.py)共 80 局，20 局换边加 60 局狼人与预言家共享基线的独立回归，只验证候选及实验方法，不能替代这项证据。

## 本地复验

在仓库根目录使用安装好测试依赖的 Python。下面的命令不需要真实模型。它们能验证规则与证据处理，不能给出真实模型能力结论。

```bash
make test-visibility
python -m pytest -q tests/test_speech_quote_scope.py tests/test_vote_scheduling.py \
  tests/test_track_b_poison_attribution.py tests/test_track_b_night_replay.py \
  tests/test_witch_scoring.py tests/test_scoring_versions.py tests/test_model_diagnostics.py \
  tests/test_track_c_pack_effects.py tests/test_track_c_duel.py \
  tests/test_vote_preview.py tests/test_agent_memory.py tests/test_deliberation.py \
  tests/test_persona_intent.py tests/test_reply_grounding.py tests/test_track_c_learned.py \
  tests/test_track_c_evolution.py tests/test_evolution_cycle.py
python -m scripts.experiments.track_c_duel --seed 101 --stage all
```

实测时保留模型修订、推理参数、角色与座次、评分版本和请求统计。区分模型原答、程序改写、规则执行与团队结果。对外只展示公开信息或终局后允许披露的证据，避免暴露访问凭据、私聊与未公开身份。
