# 角色注册表与扩展

本目录登记后端角色元数据。要核对某个角色能否上桌，请同时检查注册表、人数配置和实际行动规则。面向玩家的说明见[快速桌指南](../../../docs/game/quick-table.md)。

## 当前角色

导入 [roles 包](./__init__.py)时，各模块调用 [register_role](./registry.py) 登记不可变的 `RoleSpec`。每个 [Role 枚举](../models.py)只能登记一次，重复登记会抛出 `ValueError`。

| 模块 | 可玩 | 仅有模板，现行人数配置不发牌 |
| --- | --- | --- |
| [basic.py](basic.py) | 村民 | — |
| [gods.py](gods.py) | 预言家、女巫、猎人、守卫 | — |
| [wolves.py](wolves.py) | 狼人、白狼王 | — |
| [wolfcha.py](wolfcha.py) | 白痴 | 丘比特、大恶狼、小狼狗 |
| [extensions.py](extensions.py) | — | 狼王、骑士、长老 |

白狼王与狼王是不同的枚举。可玩的白狼王属于狼队，具有自爆能力。狼王只保留模板。警长是竞选后取得的警徽持有者，可以移交或撕毁警徽，不占发牌名额。

## 一轮如何推进

```mermaid
flowchart TD
    N[入夜] --> Roles[守卫 → 狼队 → 预言家]
    Roles --> W[女巫行动与夜间结算]
    W --> Check{已分胜负吗}
    Check -->|是| End[终局]
    Check -->|否| D[天亮，首日可竞选警长]
    D --> Speak[依次发言]
    Speak --> Reply{新模型房有尚待回应的点名吗}
    Reply -->|有| Brief[每天最多一位非警长玩家补答]
    Reply -->|无| S[警长归票]
    Brief --> S
    S --> Vote[放逐与结算]
    Vote --> Day{已分胜负吗}
    Day -->|否| N
    Day -->|是| End
```

### 放逐与加赛

```mermaid
flowchart TD
    V{放逐最高票} -->|唯一| Out[处理翻牌或出局]
    V -->|并列| P[候选人发言，其他有票者复投]
    P -->|唯一| Out
    P -->|再平票| None[无人被放逐]
    V -->|无有效票| None
    Out --> Win[后续技能与胜负检查]
    None --> Win
```

从 [play_until_blocked](../game.py) 跟到 [CompositePhase.run](../phases.py)。图中是常规轮次，缺席或无法行动的角色会跳过。胜负已定或发生中断时，组合阶段提前退出。猎人开枪和警徽移交按待处理状态触发，白狼王自爆也会改变后续路径。

排查平票时看 `_day_resolve` 如何写入 `pk_targets`，清除本轮发言与计票的完成标记，再执行加赛。第一次平票才进入这个分支。加赛再平票会清空候选并结束当天放逐。对照[引擎回归](../../../tests/test_engine.py)与[发言和投票的区别](../../../docs/architecture/walkthrough.md)。

## 哪个模块决定什么

| 问题 | 核对位置 |
| --- | --- |
| 阵营、名称、描述、技能标记、可玩资格 | [registry.py](registry.py) 的 `ROLE_REGISTRY` 和各注册模块。`RoleSpec.playable` 默认值为 `True`，模板必须显式指定 `False` |
| 哪些角色可以发到哪些桌 | [rules.py](../rules.py) 的 `WOLFCHA_ROLE_CONFIGS` 定义 7–12 人名单。模块导入时校验只包含可玩角色。`ROLE_SPECS` 是旧接口的精简映射。快速桌另外限制为 8、9、10、12 人 |
| 什么时间行动、谁能成为目标 | [phases.py](../phases.py) 组织阶段，[game.py](../game.py) 执行阶段和结算，[actions.py](../actions.py) 校验动作，[visibility.py](../visibility.py) 生成角色视角，[决策适配器](../../domains/werewolf/decision_adapter.py) 构造本轮合法选项 |
| 谁能看见动作 | [可见性](../visibility.py) 控制玩家视角，[时间线](../../application/matches/timeline.py) 生成牌桌展示事件。公开发言里的身份声明不能替代实际查验或翻牌 |
| 页面显示哪些身份和说明 | [共享牌桌映射](../../../frontend/components/table/model.ts) 维护中文说明、图标和快速桌选项，[类型定义](../../../frontend/types/index.ts)与[翻译表](../../../frontend/lib/i18n.ts)另行维护，不随 Python 注册自动更新 |

### 容易混淆的规则

- **神职与胜负**　预言家、女巫、猎人和守卫注册时设置了 `is_god=True`。白痴未设置此标记，但 `WerewolfGame._check_win` 将白痴计入神职。判断屠边胜负时以结算逻辑为准。白痴第一次被放逐翻牌留场，失去投票权。
- **夜间顺序**　当前 `_night_role_actions_parallel` 按守卫、狼队、预言家顺序处理，再由外层阶段安排女巫和夜间结算。方法名保留了旧实现的叫法。不要通过并行修改共享阶段来构造不同席位的视角。
- **用药与亮牌**　通用决策适配器在资源允许时可给出同夜救毒组合。[QuickTable](../../application/matches/quick.py) 过滤该组合，快速桌每夜至多用一瓶。快速桌另开 `reveal_exile`，只有因放逐出局才额外公开阵营。
- **投票与上限**　放逐按警长 1.5 票计算。加赛候选人不参与加赛投票，白狼王在加赛发言时自爆可中断当日。快速桌上限为 10 天，[模型房执行器](../../application/matches/executor.py) 默认 20 天。显式配置的研究对局按自身设置运行。

## 扩展步骤

1. 在 `Role` 增加枚举并在对应模块注册。新增模块须在 `__init__.py` 导入。尚未完成规则时先标为 `playable=False`，保持现行人数配置不变。
2. 定义角色的行动阶段、允许目标、资源消耗和死亡或中断后的结算。检查 `RoleAbilities`、状态序列化、事件可见性、胜负归类和恢复时的重放。不得把其他席位的隐藏身份传入当前玩家视角。
3. 同步[角色指引](../../domains/werewolf/capabilities.py)、决策适配器与[本地策略](../../domains/werewolf/table_bot.py)。同步前端类型、翻译、牌桌角色、[操作表单](../../../frontend/components/table/TurnActions.tsx)和[播报](../../../frontend/components/table/narration.ts)。若影响快速桌，同步 [Pages 规则](../../../frontend/site/quick/game.js)与[可选操作](../../../frontend/site/quick/options.js)，运行[逐步差分测试](../../../frontend/site/quick/parity.py)。
4. 验证可见性、合法动作、胜负及恢复后，再开启可玩资格并更新目标人数名单。若改变快速桌人数或可选身份，一并核对 [API 限制](../../interfaces/http/tables.py)、大厅配置和[验收矩阵](../../../docs/game/REQUIREMENTS.md)。

## 回归

从仓库根目录使用已安装项目依赖的虚拟环境运行。

```bash
env -u AIWEREWOLF_SQLITE_PATH .venv/bin/python -m pytest \
  tests/test_role_registry.py tests/test_engine.py tests/test_quick_table.py \
  tests/test_table_projection.py tests/test_vote_scheduling.py
```

[注册表测试](../../../tests/test_role_registry.py)覆盖枚举完整性、模板排除、人数配置、重复注册与冻结字段。它不会自动验证浏览器是否提供正确的身份选项或文案。涉及前端时继续执行[浏览器回归](../../../docs/game/REQUIREMENTS.md#执行回归)，涉及任务恢复时补充[检查点测试](../../../tests/test_match_checkpoint.py)。
