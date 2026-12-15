# 一局数据存在哪里

[架构索引](README.md) · [接口与身份](BACKEND_SKELETON.md) · [单局排查 SQL](operations.md#查单局与队列) · [接管流程](https://wxhfy.github.io/AIwerewolf/architecture/#recovery)

看到界面上的一条发言时，先确认是哪个入口。快速桌能从一串真人操作重演出整局。模型房还要保存每次模型决策，因为即使种子相同，下一次模型返回的内容也可能不同。

## 快速桌的两种保存方式

```mermaid
flowchart TB
    Start[取出原记录与待提交操作] --> Check{该版本已有动作吗}
    Check -->|相同| Read[读当前结果]
    Check -->|不同| Reject[保留原记录，提示冲突]
    Check -->|尚未提交| Sim[重演到下个输入点]
    Sim --> Prefix{旧事件前缀一致吗}
    Prefix -->|否| Reject
    Prefix -->|是| JS[Pages 写事务内再读版本]
    Prefix -->|是| Py[服务版核对归属后按版本更新]
    JS --> IDB[(IndexedDB 的 tables)]
    Py --> SQL[(数据库的 table_sessions)]
```

- [单机版](../../frontend/site/store.js)在写事务外调用 Worker 推演，避免占着事务等待计算。标签页 A 推演时，B 可能已经写入。因此 `post` 在 `readwrite` 事务里再调用 `alreadyApplied`，等待 `tx.done` 才完成。创建新桌时按创建时间保留最近 20 局。Service Worker 只缓存静态资源。
- [服务版](../../backend/application/matches/table_service.py)在 `submit` 中以原版本尝试更新。遇到并发提交时要核对已保存的同一位置。浏览器暂存只用于恢复输入，最后以[服务端回读](BACKEND_SKELETON.md#快速桌的版本)为准。快速桌无需领取 `match_jobs`，也不产生模型评分任务。

## 用对局编号查关系

模型房启动后返回的 `match_id` 对应 `games.id`。下面是[数据模型](../../backend/db/models.py)的局部关系，连线表示查询路径，包含应用层关联。每局最多一行检查点，可以有许多帧快照。房间可先于对局存在。

### 房间与运行状态

```mermaid
erDiagram
    rooms ||..o{ match_jobs : room_id
    games ||--o| match_jobs : game_id
    games ||--o| match_checkpoints : game_id
    match_jobs |o--o| match_checkpoints : job_id
    games ||--o{ match_commands : match_id
```

### 角色、决策与评分

```mermaid
erDiagram
    direction LR
    games ||--o{ actor_memories : game_id
    games ||--o{ agent_harness_events : game_id
    games ||--o{ agent_decisions : game_id
    agent_decisions ||--o{ decision_evaluations : decision_id
```

### 回放与赛后处理

```mermaid
erDiagram
    direction LR
    games ||--o{ game_events : game_id
    games ||--o{ game_snapshots : game_id
    games ||--o| published_reviews : game_id
    games ||--o| track_c_post_game_jobs : game_id
    games ||..o{ outbox_events : aggregate_id
```

以上三图中实线对应数据库外键，虚线表示应用层使用的标识。`rooms.current_game_id` 指向当前局，房间历史和任务中的 `room_id` 可以把同房的多局区分开。分析从 `games` 的终局读起，独立的快速桌存档不会出现在这里。

| 从哪条记录查起 | 关联方式 | 常见误读 |
| --- | --- | --- |
| 某次投票 | 用 `game_id`、行动者、阶段和轮次核对实际事件，再按 `agent_decisions.id` 取评分 | 同一个 `request_id` 可以产生多个动作，例如女巫用药。逐步分按 `decision_id` 与 `evaluator_version` 区分 |
| 某个角色的判断 | `actor_memories` 按 `game_id + player_id` 唯一，运行步骤按 `request_id + seq` 排序 | 局内记忆没有直接复制到另一局，跨局只传经筛选的[建议](track-b-c.md#跨局建议) |
| 某一帧直播 | `game_snapshots` 和 `game_events` 各自按 `game_id + seq` 唯一 | 一个快照可包含多条新增事件。不要用屏幕播放条数定位数据库快照 |
| 一次暂停 | `match_commands.id` 是客户端传入的命令 ID，结果属于指定 `match_id` 和调用者 | 暂停按钮也可能只是本地暂停，先查有没有发出服务端命令 |
| 一条完成消息 | 按聚合类型、`aggregate_id` 和事件类型过滤，再查具体事件 ID | 内部分析请求、命令审计与发往 Kafka 的事件用途不同，不能只数行数 |

## 进程在哪一步退出

下表每行是一次独立的数据库提交。前两行在对局中会重复发生。写入前，[租约校验](../../backend/infrastructure/persistence/match_lease.py)核对当前持有者、领取轮次与有效期，避免旧进程在接管后继续写入。

| 提交点 | 同时确认什么 | 此后立即退出会怎样 |
| --- | --- | --- |
| [MatchDecisionWriter.save](../../backend/application/matches/decisions.py) | 接受的决策、对应 Harness 步骤和角色记忆。`stage` 只在进程内暂存 | 已提交的决策供重演使用。若只收到模型响应就退出，重试可能再次调用并计费 |
| [save_snapshot_and_checkpoint](../../backend/infrastructure/persistence/match_state.py) | 新增事件、公开与完整快照、最新检查点及任务进度 | 即使唤醒通知丢失，订阅者仍能从数据库读到快照。接管方核对历史前缀 |
| [complete_match_transaction](../../backend/infrastructure/persistence/completion.py) | 胜负、末尾事件、房间与任务完成、赛后任务、内部分析请求，以及启用时的完局消息 | 对局已经结束，分析可继续排队。读不到分数时先查分析状态 |
| [complete_track_c_post_game_job](../../backend/infrastructure/persistence/analysis_jobs.py) | 独立核对分析领取令牌，再提交学习结果、符合条件的候选合并与晋升、任务完成及可选完成消息 | 未提交时这些变更一起回滚，先前保存的评分和复盘仍可能可读。已提交的消息可等待 Relay 发送 |

[执行器](../../backend/application/matches/executor.py)接管时使用已冻结的名单和建议，重用 `recovery_decisions`，由 `verify_event` 核对已落库的事件。前缀不一致时应保留现场，核对版本和输入，不能直接覆盖历史。对照[任务状态](operations.md#数据流和恢复条件)判断是否还允许重试。

## 如何验证

```bash
python -m pytest -q tests/test_quick_table.py tests/test_match_checkpoint.py \
  tests/test_worker_transactions.py tests/test_queue_recovery.py tests/test_stream_frames.py
```

这些测试用于定位单个提交点和重连逻辑。要核对 PostgreSQL 上的行锁、多个 Worker 竞争和外部消息投递，另跑[容器演练](operations.md#演练与验收)。只读排查时先看状态、序号和计数，避免把完整快照、私有发言或认证信息带入日志。
