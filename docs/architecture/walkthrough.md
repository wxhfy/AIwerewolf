# 一张放逐票的来历

[架构索引](README.md) · [在线分步图](https://wxhfy.github.io/AIwerewolf/architecture/#debate) · [实机选段](https://wxhfy.github.io/AIwerewolf/demo/?film=council) · [玩家操作](../game/quick-table.md)

在九人快速桌里，1 号问 5 号想投谁，又劝他换人。5 号的两句原话都留在记事里。要查他有没有兑现承诺，可以沿着下面三个字段追到正式票。这里用第五版的本地策略，无需连接模型服务。

## 先看结果

```mermaid
sequenceDiagram
    participant P as 1 号玩家
    participant F as 5 号
    participant T as 3 号
    participant G as 规则引擎
    P->>F: 点名问票 ask:5
    F-->>P: 事件 16 · 原先想投 2 号
    P->>F: 别投二号，改投４号。
    F-->>P: 事件 18 · 现在改投 4 号
    P->>T: 你同意 5 号的判断吗？
    T-->>P: 事件 20 · 我更怀疑 2 号
    P->>G: 结束发言，随后提交自己的票
    F->>G: 提交 5 号自己的票
    G-->>P: 收齐后公布，事件 34 为 5 号投 4 号
```

| 事件 | 可核对的字段 | 用途 |
| --- | --- | --- |
| 16 | `actor=5, pledge=2` | 保留第一句表态，后续追问可以核对原话 |
| 18 | `actor=5, retort=4` | 记录新意向，不能覆盖第 16 条 |
| 20 | `actor=3, retort=2` | 另一席的反驳，不能算回 5 号头上 |
| 34 | `phase=DAY_VOTE, kind=vote, actor=5, target=4, weight=1.0` | 放逐时才计票。还要看轮次和票权 |

## 在仓库根目录复现

按[开发说明](../../README.md#在本机启动服务)安装 Python 依赖后，运行下面的例子。每次只追加一条玩家操作，重演到下个输入点。正式应用还会校验归属、版本和旧事件前缀，见[保存流程](storage.md)。

```python
from backend.application.matches.quick import QuickTable

moves = []
for step in [
    None, "stay", "vote:3", "ask:5",
    ("press:5", "别投二号，改投４号。"),
    ("press:3", "你同意5号的判断吗？"),
    ("talk", "过。"), "vote:4",
]:
    if isinstance(step, str):
        moves.append({"option": step})
    elif step is not None:
        moves.append({"option": step[0], "speech": step[1]})
    table = QuickTable(1, 9, "play", "Villager", moves, bot_version=5).play_turn()
    print(table["revision"], len(table["events"]), table["prompt"]["kind"])

events = table["events"]
assert events[15]["pledge"] == 2
assert events[17]["retort"] == 4
assert events[19]["actor"] == 3 and events[19]["retort"] == 2
assert (events[33]["kind"], events[33]["actor"], events[33]["target"]) == ("vote", 5, 4)
```

| 已提交操作数 | 0 | 1 | 2 | 3 | 4 | 5 | 6 | 7 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 事件条数 | 3 | 5 | 14 | 16 | 18 | 20 | 29 | 41 |
| 等待输入 | 报名 | 选警长 | 发言 | 发言 | 发言 | 发言 | 放逐票 | 继续 |

这里的 `vote:3` 用于警长选举，最后的 `vote:4` 是 1 号自己的放逐票。只按操作名检索会混淆两次投票。上表的事件序号只适用于这个种子、角色、版本和操作序列。

## 两个运行时怎样保持一致

| 追踪点 | 服务版 Python | Pages JavaScript |
| --- | --- | --- |
| 轮到谁、可以做什么 | [QuickTable](../../backend/application/matches/quick.py) 的 `_ask` 和 `_select` | [game.js](../../frontend/site/quick/game.js) 的 `playTurn` 和 [options.js](../../frontend/site/quick/options.js) |
| 点名与追问 | `_discussion` 和 `_exchange` 先记一次 `pledge`，再允许最多两次 `retort`，保留正常发言 | `discussionTurn` 和 `exchange` 同步处理。手写 `press` 也可以作为首问 |
| 为什么不同人回答不同 | [choose_move](../../backend/domains/werewolf/table_bot.py) 与 [Temperament](../../backend/domains/werewolf/table_roleplay.py) 根据席位、可见历史、压力和旧票选择回答 | [bot.js](../../frontend/site/quick/bot.js) 与 [roleplay.js](../../frontend/site/quick/roleplay.js) 共用[性格表](../../backend/domains/werewolf/table_roleplay.json) |
| 观众看到什么 | [project_timeline](../../backend/application/matches/timeline.py) 投影事件 | [规则 Worker](../../frontend/site/worker.js) 返回当前视角，[记事](../../frontend/components/table/Journal.tsx)随播放位置展示 |

第五版按规则识别否定、改票、引用和比较。比如只说「别投４号。」并没有建议改投 4 号。自由文本超出可识别范围时，不能假定对手理解了全部语义。旧存档重演时要传回原策略版本。

## 第六版的票前对质

[票前对质](../../backend/domains/werewolf/table_hearing.py)在首次收集放逐票之前读取当前玩家能看到的当日发言。只用仍有投票权的公开发言者和在场候选人，选出一位点名者及最多两条原话。引用作为普通操作回放。引擎照常收齐选票，随后公布和计票。

```mermaid
sequenceDiagram
    participant P as 真人
    participant Q as 快速桌
    participant B as 点名者
    P->>Q: 完成本轮发言
    Q-->>P: 公开质疑和可引用的当日原话
    P->>Q: cite:序号 或 pass
    Q-->>P: 确认选择并进入放逐票
    P->>Q: vote:座号
    Q->>B: 计算通常选票并核对引用
    Q-->>P: 收齐后公布全部选票
```

[固定用例](../../tests/test_table_hearing.py)使用九人村民、种子 1 和策略 6。依次提交 `stay`、`vote:3`、`talk`（「我怀疑3号。」）。3 号点名后，提交 `cite:23` 再投 `vote:4`，3 号也投 4 号。改用 `pass` 后提交相同的放逐票，3 号会投 1 号。第 23 条是 8 号归票 4 号的公开发言，序号仅用于这组输入。

## 换成狼队视角

```mermaid
flowchart TD
    A[存活狼队进入夜谈] --> B[提议目标 plot]
    B --> C{第二条计划}
    C -->|安排悍跳| D[bluff 指定队友与查杀对象]
    C -->|安排掩护| E[cover 指定队友]
    D --> F[私语与白天发言倾向]
    E --> F
    F --> G[另行提交 attack]
    G --> H[引擎结算夜间行动]
```

图中只画一条先提议目标的路径。将上例改为种子 6、九人、`Werewolf`，依次传入 `plot:2`、`bluff:6:3`、`attack:2`。也可以把第二步换成 `cover:1`。计划会影响次日发言，但前两步不会直接结算袭击。夜谈由 `_council` 写入私有事件，牌桌投影为 `whisper`，当夜存活的狼队与全知旁观视角可见。村民即使在终局看到身份，也不能补读夜谈。

## 修改后怎样验证

在已配置 Python 和 Node 的仓库根目录运行。若两个运行时只在中途不同，先比较第一处偏离的选项、随机数消耗和事件顺序，避免只查赢家。

```bash
python -m pytest -q tests/test_table_roleplay.py
python frontend/site/quick/parity.py
```

[角色回归](../../tests/test_table_roleplay.py)覆盖追问、否定、错误引用、旧版本与私语隔离。[跨语言脚本](../../frontend/site/quick/parity.py)将每次操作后的结果交给 [Node 校验](../../frontend/site/quick/parity.mjs)。[浏览器回归](../../frontend/site/roleplay-smoke.mjs)再检查玩家能否从实际页面走完这些选择。模型房的独立决策流程见 [Agent Harness](../agents/AGENT_HARNESS_V2.md)。
