# 月隐村系统架构

[在线单机版](https://wxhfy.github.io/AIwerewolf/) 复用快速桌和牌桌组件。它在浏览器内通过 Worker 运行 Python 规则，使用 IndexedDB 在本机确认存档，不连接以下服务。详见[静态构建和验证](../CI_CD.md#在线单机版)。

自托管服务有两种推进方式，共用牌桌和规则。快速桌由一次 HTTP 操作推进到下一个选择点，模型桌由独立进程持续推进。两者都由服务端裁定胜负。打开[离线交互图](system-architecture.html)可切换查看快速桌、模型房、复盘学习和故障接管。

```mermaid
flowchart TD
  UI[Next.js 牌桌] -->|REST| A[FastAPI 身份和命令]
  A --> Q[快速桌服务]
  Q --> R[规则引擎与投影]
  A -->|准备和开局| PG[(PostgreSQL)]
  Q -->|版本与已确认记录| PG
  PG -->|领取任务| M[Match Worker]
  M -->|请求角色决策| H[Agent Harness]
  H -->|角色视角| L[模型服务]
  M --> R
  M -->|行动与检查点| PG
  PG -->|快照与事件| A
  A -->|按游标 SSE| UI
  A --- D[(Redis 限流与通知)]
  PG -->|赛后任务| B[Analysis Worker]
  B -->|评分 报告 建议| PG
  PG -->|可选 Outbox| K[Relay 与 Kafka]
  PG -->|首次领取时冻结建议| H
```

图中建议读取由 Match Worker 首次领取事务完成，经角色适配后进入 Harness。Redis 只作协调。Kafka 只传递外部订阅所需的事实，游戏推进不等待外部消费。生产运行使用 PostgreSQL，本机单进程演示也可选 SQLite。

## 读取和推送

- [模型桌读取](../../backend/infrastructure/persistence/match_feed.py)在同一条 SQL 中取对局状态和指定视角的快照，推送每批最多读取 64 帧。归还数据库连接后，用 pydantic-core 的 Rust 实现解析 JSON。查询、牌桌投影和编码在线程中执行，主事件循环负责推送。[增量协议](BACKEND_SKELETON.md#订阅模型牌桌)只在单条连接内保留前一帧。
- [快速桌](../../backend/application/matches/quick.py)重放一次操作时，依次投影新事件，公开记录共用，私有记录按接收人分开。每次重演从空记录开始，结束后释放。服务重启仍由已确认的操作和种子恢复。

## 状态归谁

| 数据 | 唯一确认方 | 可恢复的副本与限制 |
| --- | --- | --- |
| 访客与房间归属 | API 确认主体，房间记录持有 owner_id | 浏览器保留 HttpOnly Cookie。URL 和显示用短 ID 不能授权 |
| 动作与胜负 | 规则引擎校验，应用事务落库 | 牌桌只渲染当前视角，暂存的草稿不影响计票 |
| 对局任务 | 数据库租约、持有者和领取轮次 | Worker 重启后从检查点和已确认决策恢复，过期持有者写回会被拒绝 |
| 赛后结论 | 评分、报告审核、学习标记分别落库 | 记录存在不保证通过审核，历史学习标记缺失时禁止作为来源 |
| 对外事件 | Outbox 记录和原始事件 ID | ACK 后标发布，允许重投。消费方持久化去重 |
| 运行信号 | 各实例指标、业务结构化日志 | Prometheus 和 Loki 提供观察，Grafana 用 match_id 关联，不替代数据库 |

## 修改入口

- [前端牌桌](../../frontend/components/table/MatchBoard.tsx)统一布局、席位和回放。[快速桌](../../frontend/components/table/useTable.ts)处理版本和待同步指令，[模型桌](../../frontend/hooks/useRoomStream.ts)处理 SSE。组件可控制播放速度，不能更改游戏状态机。
- [HTTP](../../backend/interfaces/http)解析请求、身份和视角，[应用层](../../backend/application)负责命令、房间、任务、查询和跨局快照。[引擎](../../backend/engine)与[领域适配](../../backend/domains/werewolf)确定合法动作与可见记录。
- [持久化实现](../../backend/infrastructure/persistence)按任务、快照、终局、报告和消息拆分。[Worker](../../backend/workers)负责轮询、领取、续租和重试。旧导入路径保留兼容，新增逻辑放到对应的实现模块。
- [角色决策、评分和学习](track-b-c.md)记录样本选择依据。[接口契约](BACKEND_SKELETON.md)描述写入顺序。[运维手册](operations.md)列出重试条件、容量约束、故障演练及迁移路径。

## 取舍与边界

快桌保留种子和动作，短局可以重建。升级规则导致历史前缀改变时拒绝继续写入。模型桌外部推理有成本，恢复会重用已确认记录，提交前的外部调用仍可能重复。消息投递与业务提交解耦，参考 [Transactional Outbox](https://docs.aws.amazon.com/prescriptive-guidance/latest/cloud-design-patterns/transactional-outbox.html) 与[幂等重试](https://aws.amazon.com/builders-library/making-retries-safe-with-idempotent-APIs/)。

同机多进程验证覆盖竞争、失联和重启，未验证跨机主从切换、网络分区和全局配额。平台研究统计、公开人设与批准后的脱敏经验仍是共享资源。面向独立组织交付前须明确隔离策略。
