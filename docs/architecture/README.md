# 月隐村系统架构

[![从表现层到存储与消息层，右侧为可选监控栈，底部为独立单机版。](../assets/system-layers.svg)](https://wxhfy.github.io/AIwerewolf/architecture/)

**箭头表示分层职责。** 快速桌在请求内处理动作，模型房与分析进程通过数据库任务交接。模型房直播从已提交的快照读取，浏览器不直接连接 Worker。

**读图从一票开始。** 在浏览器单机桌，这一票写入本机。自托管快速桌把操作交给服务器重演。模型房里，同轮选票先保密，规则引擎收齐再计票，直播随后读取已提交的快照。模型房的赛后评分和经验审核独立执行。

[在线全图](https://wxhfy.github.io/AIwerewolf/architecture/) · [下载单文件图解](system-architecture.html) · [项目评分与验收](rubric.md) · [还原一次真实计票过程](walkthrough.md)

[模型房自主决策](../agents/AUTONOMOUS_DECISIONS.md)说明哪些选择由玩家决定，以及如何验证模型没有被程序改票。

## 如何处理常见故障

| 发生了什么 | 设计与实现 | 核验方式 |
| --- | --- | --- |
| 桌面出现了，高清图还没到 | [入口](../../frontend/site/entry.jsx)先显示小图，规则就绪即可入座。离线缓存另行安装 | [延迟图片与规则请求](../../frontend/site/art-smoke.mjs)，核对按钮和头像 |
| 快速桌投票后断线 | [前端](../../frontend/components/table/useTable.ts)在当前标签页暂存动作。[服务端](../../backend/application/matches/table_service.py)比较版本与已提交内容。丢回执可重试，冲突返回 409 | [核对版本 6 到 7](BACKEND_SKELETON.md#快速桌的版本)。关页前尚未提交的操作可能丢失 |
| 两个访客打开同一个私有房间 | [接口](../../backend/interfaces/http/ownership.py)按当前主体核对归属，快速桌另检查浏览器标记 | [身份边界](BACKEND_SKELETON.md#先识别访问者)。更换访客后访问已有私有房间应返回 404 |
| 质问张冠李戴，或同轮投票泄露 | [公开上下文](../../backend/domains/werewolf/discussion.py)按席保留原话。[调度](../../backend/application/agents/harness_runtime.py)按冻结的视角推理 | [质问核对](../../tests/test_reply_grounding.py)和[密封投票测试](../../tests/test_vote_scheduling.py)。核对有限原话不能消除所有幻觉 |
| 模型房进程崩溃或直播中断 | [租约](../../backend/infrastructure/persistence/match_lease.py)挡住过期写入，接管者读取检查点。观众按已应用序号续读 | [竞争接管](../../tests/test_queue_recovery.py)与[直播帧](../../tests/test_stream_frames.py)。已调用未提交的推理可能重做 |
| Redis 或 Kafka 不可用 | API 改用进程内限流，直播回查数据库。[发件箱](../../backend/infrastructure/persistence/outbox.py)保留待发送事件 | [故障演练](operations.md#中间件中断)。降级期间无法保证集群总限额，重投需要消费端按事件 ID 去重 |
| 评分正常却没有新经验 | [审核](../../backend/infrastructure/persistence/knowledge.py)检查报告与独立来源，[召回](../../backend/application/matches/recall.py)在下局首次领取时固定 | [召回用例](../../tests/test_track_c_recall.py)。核对候选、冻结、引用与执行，分别统计 |

## 谁推进游戏，谁保存状态

| 入口 | 谁推进游戏 | 进度在哪里确认 | 网络中断时 |
| --- | --- | --- | --- |
| [Pages 单机版](https://wxhfy.github.io/AIwerewolf/) | [浏览器 Worker](../../frontend/site/quick/game.js) 用 JavaScript 重演快速桌，CI 逐步对照 Python | 本浏览器 IndexedDB，保留最近创建的 20 局 | 离线资源就绪后可以继续开局和操作。清站点数据可能丢失存档 |
| 自托管快速桌 | FastAPI 收到操作后用本地策略重演，推进到下个选择点或终局 | 数据库中的种子、策略版本、动作、当前投影和版本号 | 暂存操作和草稿，恢复连接并核对服务器版本后再继续 |
| 自托管模型桌 | Match Worker 逐步请求模型，规则引擎判定动作和胜负 | 数据库任务、决策、事件、快照与检查点 | 关闭浏览器不停止任务。重连后从已应用的快照序号继续 |

快速桌支持一位真人入座或旁观。模型房当前只支持 AI 对局。演练栈使用模拟响应，连接实际模型需要单独配置。[七人回放选段](https://wxhfy.github.io/AIwerewolf/#/demo/replay)读已整理的历史数据，[演示视频](https://wxhfy.github.io/AIwerewolf/demo/)按需加载。两者都不创建模型任务。

## 按问题看图

| 想弄清楚的问题 | 图与实现 |
| --- | --- |
| 同一个按钮怎么接两套规则，为什么暂停后仍收到直播 | [首屏与离线](../../frontend/README.md#进村与牌桌动效) · [前端数据源](../../frontend/README.md#从数据源到画面) · [追问与计票](walkthrough.md) |
| 哪些行动有先后顺序，哪些决策可以并发 | [昼夜循环](../../backend/engine/roles/README.md#一轮如何推进) · [密封投票](../agents/AGENT_HARNESS_V2.md#密封投票) |
| 角色看到什么，如何把模型返回值变成行动 | [记忆与裁剪](../agents/COGNITIVE_MEMORY.md#从事件到记忆) · [模型适配](../agents/MODEL_NEUTRAL_AGENT.md#从返回值到动作) · [角色规则](../agents/WEREWOLF_STRATEGY.md#什么时候会改动选择) |
| 断线重试会不会重复投票，进程退出从哪里接管 | [接口时序](BACKEND_SKELETON.md#快速桌的版本) · [表关系与提交点](storage.md) · [任务状态](operations.md#数据流和恢复条件) |
| 谁给席位打分，为什么有报告却没有新经验 | [评分证据](track-b-c.md#评分层级) · [跨局建议](track-b-c.md#跨局建议) |
| 如何运行、定位故障、发布 | [容器拓扑](../../DEPLOY.md#服务如何连接) · [监控](operations.md#grafana-与告警) · [持续交付](../CI_CD.md) |

## 数据流与确认点

![动作、决策、状态和经验如何流转](../assets/system-overview.svg)

## 自托管的数据流

```mermaid
flowchart TD
  UI[Next.js 牌桌] -->|REST| A[FastAPI 身份和命令]
  A --> Q[QuickTable 按动作重演]
  Q -->|按版本写入| PG[(PostgreSQL)]
  Q -.复用.-> R[规则引擎与可见性]
  A -->|准备房间和提交任务| PG
  PG -->|领取对局并冻结建议| M[Match Worker]
  M -->|每席可见请求| H[Agent Harness]
  H <-->|推理| L[模型服务]
  H -->|动作提议| M
  M --> R
  M -->|决策 检查点 终局| PG
  PG -->|按视角取快照| A
  A -->|SSE| UI
  A --- D[(Redis 限流与唤醒)]
  M -->|提交后唤醒| D
  PG -->|领取赛后任务| B[Analysis Worker]
  B -->|评分 报告 建议| PG
  PG -->|可选生命周期事件| K[Kafka Relay]
  K --> Broker[(Kafka)]
```

PostgreSQL 保存服务端可恢复状态。本机预览可以用 SQLite。图中的 Redis、Kafka 和后台进程均不参与 Pages 单机版。Redis 唤醒失败时订阅者仍能读取数据库。Kafka 不可用时保留待发布事件，游戏和赛后任务仍可推进。

## 按一次操作找实现

1. **入座和投票**。[前端](../../frontend/components/table/useTable.ts)提交操作，静态构建换用[本机存档](../../frontend/site/store.js)与[浏览器 Worker](../../frontend/site/worker.js)，服务版使用 [HTTP](../../frontend/components/table/transport.ts) 与[快速桌服务](../../backend/application/matches/table_service.py)。Python 用 [QuickTable.play_turn](../../backend/application/matches/quick.py)，JavaScript 用 [playTurn](../../frontend/site/quick/game.js) 重建历史。旧事件前缀不一致时保留原记录并拒绝写入。快速桌的[性格表](../../backend/domains/werewolf/table_roleplay.json)由两个运行时共用。[快速桌策略](../../backend/domains/werewolf/table_roleplay.py)从该角色可见的事件还原旧票、争论和当日战术，私语只发给当夜存活的狼队成员。模型房沿用独立的[决策上下文](../../backend/domains/werewolf/context.py)，夜间仅传已确认提议的双方座号，公开发言不附夜谈内容。
2. **模型行动**。[对局进程](../../backend/application/matches/executor.py)按[任务租约](../../backend/application/matches/repository.py)推进。[引擎](../../backend/engine/game.py)先固定同轮投票各席视角，再由[运行时](../../backend/application/agents/harness_runtime.py)按模型地址限制并发。返回顺序不改变记录顺序。已确认决策可重放，外部模型返回后、提交前中断仍可能重复计费。
3. **观看和续读**。[查询层](../../backend/infrastructure/persistence/match_feed.py)用同一条 SQL 读取任务对应的对局状态和指定视角的快照。直播每页最多 64 帧，归还连接后解析 JSON。[推送层](../../backend/interfaces/http/match_stream.py)在线程里查询、投影和编码，主事件循环发送数据。[接收方](../../frontend/hooks/useRoomStream.ts)只在同一条连接内拼接增量。
4. **赛后处理**。[终局事务](../../backend/infrastructure/persistence/completion.py)同时确认胜负和分析调度。[分析服务](../../backend/application/analysis/service.py)执行评分、报告和学习检查。报告能打开不代表建议已获采用。下一局首次领取时冻结可用建议，重试沿用原快照。
5. **外部通知**。[Outbox](../../backend/infrastructure/persistence/outbox.py)保存事件 ID 和发布状态。消息确认与数据库提交分开，允许重复投递。消费方应在本地事务内按事件 ID 去重并写入业务结果。参考 [Transactional Outbox](https://docs.aws.amazon.com/prescriptive-guidance/latest/cloud-design-patterns/transactional-outbox.html)。

## 部署与验证边界

[部署指南](../../DEPLOY.md)负责搭建环境。[接口与状态](BACKEND_SKELETON.md)列出身份、请求和确认点。[运维手册](operations.md)覆盖租约、限流、监控、故障演练和回滚。[评分与经验回流](track-b-c.md)解释哪些记录能进入后续对局。[协作约定](COLLABORATION.md)列出改动入口及回归用例。

单机多实例演练不能证明跨机容灾、数据库自动切换或集群全局模型配额。当前按房间校验对局归属，平台统计、公开人设和获准复用的经验仍可共享。对外提供多租户服务前需单独评估隔离范围。Grafana 观察接入本项目的实例，无法据此判断外部模型或公司其他系统的内部状态。
