# 对局服务运维手册

首次启动按[无密钥演练](../../DEPLOY.md#无密钥演练)操作。下文的 `moonlab` 指该指南中的隔离演练函数。每个新终端都需先定义该函数，在仓库根目录执行。基础服务、模拟模型与监控覆盖文件的顺序和项目名须保持一致。除特别注明，命令仅用于本机测试。不要在正在使用的环境注入故障。

**先区分存档位置。** Pages 单机版不经过本手册中的 API 或 Worker。离线资源未就绪时先联网加载，检查是否沿用原浏览器配置和站点路径，避免清除 IndexedDB。出现旧界面时先关闭旧版标签页，再重新访问以完成资源切换。详见[静态站更新](../CI_CD.md#在线单机版)。

## 先判断故障范围

| 现象 | 首先检查 | 下一步 |
| --- | --- | --- |
| 页面打不开、API 502 | Nginx、前端、后端的健康状态 | 查 `migrate` 退出码、后端就绪检查与 PostgreSQL |
| 页面能开，模型房或报告 404 | 使用原浏览器和相同主机名，确认 `/api/v1/me` 的用户没有变化 | 检查房间与对局归属。拿到对局 ID 本身不能获得访问权 |
| 自托管快速桌 404 或 409 | 核对 `table_browser`、认证主体和牌桌版本 | 404 先恢复原浏览器上下文。409 重新读取投影，若为 `table_version` 则保留旧局，返回大厅另开一桌 |
| 模型桌长时间不推进 | `match_jobs` 的状态、暂停标志、租约、重试时间 | 查 Match Worker、数据库、模型超时和供应商额度 |
| 已结束，报告未就绪 | `track_c_post_game_jobs` 和 `/api/v1/matches/{id}/analysis` | 分开看计算失败、报告未通过和学习被阻止 |
| 计数不一致、SSE 迟缓 | Redis、限流策略和每个 API 的连接数 | 确认游标、访客身份、反向代理缓冲与本机降级 |
| 能复盘，外部系统收不到消息 | Outbox 的事件类型、状态与可投递时间 | 查 Kafka、Topic、Relay 及消费位点 |
| Grafana 没有数据 | Prometheus 目标与数据库采集结果、Alloy 和 Loki 的健康状态 | 区分指标失效、事件采集失效与真实业务中断 |

```bash
moonlab ps -a
moonlab logs --since=10m --tail=100 migrate backend match-worker analysis-worker
curl -fsS http://127.0.0.1:18080/api/v1/health/live
curl -sS -i http://127.0.0.1:18080/api/v1/health/ready
curl -fsS http://127.0.0.1:18080/api/health
```

`live` 表示 API 能回应。数据库不可用时 `ready` 返回 503。Redis 故障时仍可就绪，此时检查 `checks.redis`。Worker 和 Relay 没有 HTTP 探针，容器检查 `/tmp/worker-heartbeat` 更新时间是否在 120 秒内。进程存活、某局仍有租约、任务队列在前进需要分别确认。仅标记为 unhealthy 不会触发 Docker 自动重启。

## 数据流和恢复条件

```mermaid
stateDiagram-v2
    [*] --> prepared : 准备名单和检查点
    prepared --> queued : 启动
    queued --> running : 获得行锁并领取
    running --> running : 持有者续租
    running --> queued : 可恢复且还有重试次数
    running --> failed : 无法恢复或次数耗尽
    running --> completed : 终局事务提交
    completed --> [*]
    failed --> [*]
```

图中是 `match_jobs.status`。[任务仓库](../../backend/application/matches/repository.py)在 PostgreSQL 用 `FOR UPDATE SKIP LOCKED` 跳过已锁行。处理可重试错误时还要有检查点，并用 `retry_at` 控制下次领取时间。租约过期由 `fail_expired_leases` 另行扫描。`control_state=paused` 是独立的控制字段，暂停不会自动释放运行中的租约。接管要核对[四个提交点](storage.md#进程在哪一步退出)。

- **模型桌**。API 持久化房间、准备态和 0 号检查点，启动请求写入对局任务。Match Worker 按数据库行锁领取任务，每次领取递增 `attempts`。默认内置 Agent Harness 由游戏适配器提供裁剪后的玩家视角，结合 `actor_memories` 和 [记忆配置](../../configs/cognitive_memory.yaml)请求模型。规则引擎验证动作，写入时检查任务持有者、领取轮次和租约。动作、执行记录、记忆一起确认。事件、快照和检查点分批次提交，提交后才通知订阅者。恢复时重放已确认的决策，并核对事件前缀。外部模型已响应而本地提交前进程退出，可能再次调用、再次计费。
- **终局**。胜负和末尾事件、房间状态、对局任务完成、赛后任务与内部 `match.analysis.requested` 同一事务提交。Analysis Worker 分派内部 Outbox、核对缺失的任务，再使用独立领取令牌执行 Track B 复盘和 Track C 学习。评分完成不代表允许学习，需核对 `trace_gaps`、报告审核与 `learning_status`。学习被阻止时保留现场并修复证据缺口，不要手动把状态改为通过。
- **快桌与断网**。本地策略桌使用 `/api/v1/tables`，与模型桌 Worker 分开，以 `table_browser` 和当前身份确定归属。生产构建可缓存公开的页面资源，当前标签页的私有投影和待提交内容保存在 sessionStorage，不能代替服务器确认。恢复网络后核对最新版本和操作结果。模型桌 SSE 使用 `/api/matches/{id}/stream?table=true`，从 `Last-Event-ID` 与 `after_seq` 较大值之后续接，读完已提交快照才发终态。Nginx 对此路径禁用缓冲和压缩。Redis 只负责唤醒，断开时从数据库轮询。
- **访客**。本地开发的模型房间使用 HttpOnly Cookie `moon_visitor`，API 侧以其摘要识别归属。切换 API 副本保留同一浏览器会话即可。清理 Cookie、切换主机名或新建独立客户端可能失去访问权。历史未绑定房间不能靠首次访问自动认领。认证环境使用服务端解析出的身份。

## 查单局与队列

在演练项目执行以下命令进入 psql。把 `mid` 替换为脚本打印的 match 值。查询只取状态、计数和时间，不导出私有角色信息、模型输入、Cookie、令牌或检查点正文。

```bash
moonlab exec postgres psql -X -U werewolf -d werewolf
```

```sql
\set mid '替换为对局ID'
SET TIME ZONE 'UTC';
SELECT j.status, j.control_state, j.attempts, j.max_attempts, j.worker_id,
       j.heartbeat_at, j.lease_expires_at, j.retry_at, c.seq, c.status AS checkpoint
FROM match_jobs j LEFT JOIN match_checkpoints c ON c.game_id=j.game_id
WHERE j.game_id=:'mid';
SELECT status, attempts, max_attempts, locked_at, retry_at, finished_at,
       lessons_stored, promoted_count
FROM track_c_post_game_jobs WHERE game_id=:'mid';
SELECT event_type, id, status, attempts, available_at, published_at
FROM outbox_events WHERE aggregate_id=:'mid' ORDER BY created_at;
SELECT COUNT(*) AS positive_snapshots, MIN(seq), MAX(seq)
FROM game_snapshots WHERE game_id=:'mid' AND seq>0;
SELECT status, COUNT(*), MIN(created_at)
FROM match_jobs GROUP BY status;
```

### 排查投票等待

先确认 `match_jobs` 为运行中且没有暂停。投票期间引擎等所有席位返回后才按座位顺序确认，短时间没有新快照可能属于正常等待。以下查询统计已提交的请求，按日和阶段汇总。同一天发生平票重投时会合并多个轮次。

```sql
SELECT a.day, a.phase, COUNT(DISTINCT a.request_id) AS requests,
       MAX(e.timestamp_ms) - MIN(e.timestamp_ms) AS start_span_ms,
       COUNT(DISTINCT CASE WHEN CAST(a.metadata AS TEXT) LIKE '%ReadTimeout%'
                           THEN a.request_id END) AS read_timeouts
FROM agent_decisions a LEFT JOIN agent_harness_events e
  ON e.game_id=a.game_id AND e.request_id=a.request_id AND e.event_type='run.started'
WHERE a.game_id=:'mid' AND a.phase IN ('DAY_VOTE','DAY_BADGE_ELECTION')
GROUP BY a.day, a.phase ORDER BY a.day, a.phase;
```

`start_span_ms` 是首末请求启动时间差，缺少启动事件时可能为空。它无法反映单次推理耗时。`read_timeouts` 只计入元数据出现该错误名的请求。尚未落库的在途调用和其他超时类型不在此数中。结合 Worker 日志、模型服务槽位和实际等待时间定位。

2026-12-15 本机双槽模型单局复查中，警长选举 3 个请求的启动跨度为 51,946 毫秒，放逐投票 6 个请求为 124,087 毫秒，两组已确认记录均未发现 `ReadTimeout`。当时单 Worker 并发为 2，单席预算为 150,000 毫秒。该样本只用于说明如何解读批次等待，不代表默认配置或稳定吞吐量。

### 查被隔离的赛后消息

分析 Worker 分派 `match.analysis.requested` 前会核实原局已经结束。源记录不存在或未完局时，该消息单独记为 `failed`，保留 ID 和尝试次数，日志事件为 `analysis.dispatch_failed`。同批正常对局照常处理。以下 SQL 只读内部消息，不包括 Kafka 生命周期事件。

```sql
SELECT e.id, e.aggregate_id AS match_id, e.attempts, e.created_at, g.status AS game_status
FROM outbox_events e LEFT JOIN games g ON g.id = e.aggregate_id
WHERE e.aggregate_type = 'match' AND e.event_type = 'match.analysis.requested'
  AND e.status = 'failed' AND e.last_error = 'MissingFinishedMatch'
ORDER BY e.created_at LIMIT 50;
```

先核实数据库恢复范围、原局 ID 及终局证据。源对局确实恢复为 `finished` 后，后台核对会自动重新分派原记录。已存在的分析任务不会因此重置。不要直接伪造终局或把 Outbox 改成已投递。

### 重试和人工处理

| 环节 | 基础栈默认值 | 处理原则 |
| --- | --- | --- |
| 对局 | `MATCH_WORKER_POLL_SECONDS=1`，`MATCH_MAX_ATTEMPTS=3` | 领取次数含首次。存在检查点、有剩余次数且错误可重试才重新排队。Worker 将 ValueError 视为不可重试 |
| 租约 | `MATCH_LEASE_SECONDS=600`，`MATCH_LEASE_RECOVERY_SECONDS=30` | 进度和有界慢决策续租。过期或缺少租约时，旧 Worker 返回的失败也不能覆盖对局。由空闲 Worker 扫描接管。演练覆盖为 15 秒和 2 秒 |
| 赛后 | 轮询 2 秒，每批最多 5 个，`ANALYSIS_JOB_STALE_SECONDS=900`，默认最多 3 次 | 定期刷新领取时间。令牌变更后旧执行者不能写入。状态重建失败直接失败 |
| 公开发言格式 | `DEEPSEEK_SPEECH_JSON_SCHEMA=false` | 仅限使用 deepseek 适配器且支持严格 JSON Schema 的兼容端点。在对局 Worker 环境设置为 true 并重启，只影响新建的模型客户端。先用单局核对格式修复、失败和兜底次数。不支持时恢复 false 并重启 |
| 模型 | `LLM_TIMEOUT_SECONDS=30`，`LLM_MAX_RETRIES=1`，`AGENT_DECISION_DEADLINE_MS=30000` | HTTP 等待和重试受单席剩余决策时间约束。模型端重试和整局重新领取分别计数 |
| 数据库轮询 | 连接或连接池异常时退避上限 30 秒 | 恢复连接后继续轮询，轮询失败本身不消耗任务次数 |
| 业务重试及 Relay | 指数退避并加随机抖动，上限 300 秒 | 对局和分析查看 `retry_at`，Kafka 查看 `available_at`。Relay 没有自动转死信的次数上限 |

入队记录缺少角色或座位列表格式错误时，Worker 只将该局判为失败，保留原始记录，后续对局继续领取。排查时先检查写入版本和备份完整性，不要重新随机分配角色。

警长竞选和放逐投票先固定各席视角，再按模型服务地址分批调度。同一批内，等待执行的席位尚未启动决策计时。全部返回后按座位顺序记录，其他玩家无法提前看到选票。整批可能超过单席时限，期间每席完成都向续租线程报告进度。连续超过单席时限未进展时，后台停止续租。恢复时重放已落库的票，仅对缺少记录的席位重新请求模型。

暂停中的对局先通过原页面恢复。已失败且耗尽次数的对局，保留记录定位原因，修复后新开一局。不要直接修改租约、清空动作或覆盖检查点。需重做赛后分析时，由原用户向 `POST /api/v1/matches/{id}/analysis/retry` 发起请求，返回 202 后轮询分析接口。正在执行或对局尚未结束会返回 409，已在排队则保持原计划。已完成任务再次提交会重新排队，应避免反复执行。

## Kafka、Redis 与容量控制

```mermaid
flowchart TB
    Finish[终局提交] --> Internal[内部分析请求与任务]
    Internal --> Analysis[分析进程]
    Finish -.开启投递.-> M[match.completed.v1]
    Analysis -.开启投递.-> A[analysis.completed.v1]
    M --> R[Kafka Relay]
    A -->|同局完局消息已确认后| R
    R -->|对局 ID 分区| K[(Kafka)]
    K -->|ACK 后标记已发布| O[(outbox_events)]
```

[内部调度](../../backend/infrastructure/persistence/completion.py)由数据库驱动。[Relay](../../backend/workers/kafka_relay.py)只处理配置的外部事件。若报告已生成、下游还没收到消息，先查对应的 [Outbox](../../backend/infrastructure/persistence/outbox.py) 行和同局的发布顺序，避免重跑整局。

监控覆盖文件在两个 Worker 上开启 `KAFKA_EVENTS_ENABLED`，创建单节点 Kafka 3.9.1、3 分区、1 副本的 `werewolf.lifecycle.v1`。保留期配置为 168 小时。对局和分析分别提交 `match.completed.v1`、`analysis.completed.v1`，内部分析任务不需要 Kafka。仅使用外部 Broker 时，在基础栈为两个 Worker 启用事件，设置容器可达的 `KAFKA_BOOTSTRAP_SERVERS`，预建上述 Topic，使用 `docker compose --profile external-broker up -d`。当前生产者没有配置 TLS 或 SASL，仅适用于匹配的受控测试网络。

Relay 用对局 ID 做分区键，消息包含 `event_id`、`event_type`、`match_id` 和 `created_at`。同局存在未确认的完局消息时，分析消息等待。收到 Broker ACK 后才把记录标为 published。进程可能在 ACK 后、数据库提交前退出，消费方须将 `event_id` 去重与业务写入一起持久化。发布成功不能证明下游消费成功。关闭开关不清除历史积压，重新开启也不会自动补齐此前未生成的消息。

```bash
moonlab logs --since=10m --tail=100 kafka-relay topic-init kafka
moonlab exec kafka /opt/kafka/bin/kafka-topics.sh --bootstrap-server kafka:9092 \
  --describe --topic werewolf.lifecycle.v1
moonlab exec kafka /opt/kafka/bin/kafka-get-offsets.sh --bootstrap-server kafka:9092 \
  --topic werewolf.lifecycle.v1
moonlab exec redis redis-cli ping
```

- 按 API 看到的客户端 IP 计数。Compose 默认固定窗口 60 秒，读取 600 次、普通写入 120 次、开局类 24 次。创建房间、准备、开局和分析重试都会占用开局额度，失败请求也可能计数。写入配额为 0 时继承读取，开局配额为 0 时继承写入。三项均为 0 才关闭这三类限流。
- Redis 正常时共享窗口。失联时每个 API 按本机记录限流，恢复后在当前窗口保留已知计数下界，无法保证故障期间全局上限。实例时钟要同步。多个容器共用出口可能落入同一 IP 配额。遇到 429 查看响应的 `policy` 与 `Retry-After`，先约束调用方再评估扩容。
- `MAX_LIVE_STREAMS=128` 限制每个 API 进程的在途直播连接。接口请求体按 Content-Length 默认限制 2 MiB，Nginx 另有限制 10 MiB。API 仅在内部网络信任代理转发，新增入口应由可信网关重写来源地址，不直接发布后端端口。
- 每个 API、对局 Worker 和分析 Worker 的连接池默认 4+2，Relay 为 2+0。各两个副本时池上限合计 40，另给迁移、管理与其他应用留余量。增加副本前同时检查 PostgreSQL 连接预算、模型并发、排队时间及限流。多个 Worker 可分担不同对局，同一局仍由一个持有者推进。
- `LLM_MAX_CONCURRENT_REQUESTS` 按进程、模型服务地址限并发。留空时 `open.bigmodel.cn` 为 1，`weapi.pw` 为 2，其余为 4。设为 0 关闭限制。单个 Worker 独占双槽推理服务时设为 2。两个 Worker 共享双槽且无其他调用方时，每个设为 1。跨进程不会自动共享额度，其他任务占用同一服务时，仍可能在模型端排队超时。

## Grafana 与告警

```mermaid
flowchart LR
    API[API 实例] -->|内部 metrics| P[Prometheus]
    P --> Rules[告警规则]
    P --> G[Grafana]
    API --> Files[共享事件卷]
    W[对局、分析与 Relay] --> Files
    Files --> Alloy --> Loki --> G
```

从指标定位异常时间窗口，再用同一 `match_id` 查结构化事件。若请求量正常、某局日志缺失，分开核对进程是否写入事件文件、Alloy 是否采集、Loki 是否仍在保留期内。

打开[演练看板](http://127.0.0.1:13002/d/moon-village)。默认监控栈请把端口换为 3002。Prometheus 每 10 秒从内部网络采集各 API 的 `/metrics`，DNS 每 15 秒刷新，瞬时查询回看 30 秒。网关对该路径返回 404。Grafana 预置 Werewolf Metrics 和 Werewolf Events 两个数据源。

1. 先看在线 API 与数据库采集状态。进程级请求、连接数可按实例相加。队列与最近 500 条决策由每个 API 查询同一数据库，使用 `max by (queue,status) (werewolf_queue_jobs)` 去重。HTTP P95 统计到响应头，未计入观看完整对局的时间。
2. 在「链路事件」输入对局 ID，扩大时间范围至开局前，检查 `match.start_requested`、`match.claimed`、可选的 `match.recovering`、`match.completed`、`analysis.claimed`、`analysis.completed` 与 `kafka.delivery`。确认两条不同的事件 ID 均已 published。并发开始可能有多条请求日志，任务数仍以数据库为准。
3. 排查采集缺口时查看 `moonlab logs --since=10m --tail=80 prometheus alloy loki grafana`。Alloy 从共享卷 `/events/*.jsonl` 读取结构化事件写入 Loki。每个进程的文件按 16 MiB 轮转、备份 3 份。容器重建后观察旧文件累计占用。Prometheus 和 Loki 配置保留 7 天。该链路不收集完整 stdout，也不能覆盖外部公司服务或充当审计记录。

[告警规则](../../ops/monitoring/alerts.yml)每 15 秒评估一次。API 失联或数据库采集失败持续 1 分钟触发严重告警。最老排队任务超过 300 秒并持续 2 分钟触发积压告警。5 分钟内 5xx 或同类 Redis 降级超过 5 次且持续 30 秒触发相应告警。未配置通知接收端，需另行接入和验证。

## 演练与验收

### 保留访客身份重建容器

按[部署指南](../../DEPLOY.md#无密钥演练)启动含监控的演练栈。原终端执行以下命令，在脚本提示处保持进程运行。

```bash
.venv/bin/python -m scripts.compose_smoke --port 18080 --grafana-port 13002 \
  --expected-apis 2 --restart-check
```

第二个终端进入同一仓库，复制同一个 `moonlab` 函数，执行以下命令。保持相同的项目名和卷，切勿使用 `down -v`。

```bash
moonlab ps -a
moonlab down && moonlab up -d --wait --wait-timeout 300 --scale backend=2 \
  --scale match-worker=2 --scale analysis-worker=2 --scale kafka-relay=2
moonlab ps -a
```

健康后回到原终端按回车。应读取同一局的全部快照、评分和报告，并在 Grafana 看到两个 API 采集目标和两条 Broker 确认。只重新运行脚本会创建新局，无法证明旧数据可恢复。

### Worker 中断与双实例竞争

独立脚本需要允许创建和删除临时库的本机 PostgreSQL 账户。下例采用演练栈端口和公开的测试默认值。脚本创建随机测试库、启动两个本地 API，模拟进程中断、竞争接管、跨实例 SSE 续读、来源缺失的分析消息、并发 Relay 和一次消息 ACK 丢失，正常退出时清理临时库。模型与 ACK 使用模拟实现，该脚本不连接 Redis 或 Kafka。

```bash
RELIABILITY_DATABASE_URL=postgresql+psycopg2://werewolf:werewolf_dev_password@127.0.0.1:15433/werewolf \
  .venv/bin/python -m scripts.reliability_smoke
```

通过标志为 `PASS 2 APIs, 1 owner`，决策前缀保持一致，快照连续，评分齐全，完局消息重发仍使用原 ID，输出 `1 orphan isolated` 表示异常的内部消息已隔离。若中途强制退出，先检查临时进程是否仍有连接，按创建记录核实临时库归属再处理。

### 中间件中断

每次只在独立的演练项目中停一个组件。恢复并核对后再试下一个。确认 `moonlab ps` 指向演练项目，避免操作其他环境。

| 组件 | 演练步骤 | 通过条件 |
| --- | --- | --- |
| Kafka | `moonlab stop kafka` 后执行 `.venv/bin/python -m scripts.compose_smoke --port 18080`，查两条生命周期消息，再 `moonlab start kafka` | 中断期间仍完局、评分。恢复后按原事件 ID 依次发布，无需重开对局 |
| Redis | 启动一局后 `moonlab stop redis`，检查 ready、SSE 和复盘，再 `moonlab start redis` | 就绪返回 200 且 Redis 显示不可用，读取继续，恢复后 Redis 为 ok。脚本在启动前强制检查 Redis，此时不能用它新开局 |
| PostgreSQL | 完局后保留浏览器会话，执行 `moonlab stop postgres`，核对 live 与 ready，再 `moonlab start postgres` | 存活 200、就绪 503。恢复后就绪 200，原局尾游标和评分保持一致 |

2026-12-14 单机模拟模型验收中，9 人种子 23 的模型桌并发准备和开局只产生一个任务。容器强退时，已读 20 帧、数据库检查点为 23，另一 Worker 接管后补齐 61 帧，最终 33 个唯一决策全部评分。另一次保卷重建后仍读到同一局的 81 帧。Kafka 三个分区实读 9 局共 18 条唯一消息，数据库记录 19 次投递尝试。以上数字是该次样本，不能作为所有种子、不同规则版本或真实模型的固定断言。

## 迁移与回滚

以下操作面向**基础栈自带的 PostgreSQL**，示例使用默认测试账户。外部数据库应按实际目标和备份制度操作。监控叠加部署需始终使用同一套 Compose 参数，并将 Relay 纳入停写范围。

1. 记录现有提交、镜像不可变标签、项目名、卷名和挂载的配置版本。停止入口和所有写入客户端，允许在途任务结束，暂停其他定时脚本。确认无在途写入后停止旧 Worker、API 和 Relay。运行过 dev profile 的服务也需停写。基础栈可以使用 `docker compose stop nginx`，待任务排空后执行 `docker compose stop match-worker analysis-worker backend frontend`。保留 PostgreSQL 运行。
2. 备份到受保护的仓库外目录。以下示例会创建一个新目录和独立恢复验证库。先确认检查库名称未使用，检查任一步失败即停止升级。

```bash
(
  set -eu
  umask 077
  backup_dir=$(mktemp -d)
  echo "$backup_dir"
  docker compose exec -T postgres pg_dump -U werewolf -d werewolf -Fc > "$backup_dir/before.dump"
  docker compose exec -T postgres pg_restore --list < "$backup_dir/before.dump" > "$backup_dir/contents"
  check_db=werewolf_restore_$(date +%Y%m%d%H%M%S)
  docker compose exec -T postgres createdb -U werewolf "$check_db"
  docker compose exec -T postgres pg_restore --exit-on-error -U werewolf -d "$check_db" < "$backup_dir/before.dump"
  docker compose exec -T postgres psql -X -U werewolf -d "$check_db" -c 'SELECT count(*) FROM games'
  echo "$check_db"
)
```

3. 对照源库与恢复副本的表数、关键行数、最新时间、终局和检查点。将副本接入隔离的迁移环境时只使用副本的数据库地址，不要让业务 Worker 和 Relay 连接到副本。转存备份到受保护的持久位置。检查 PostgreSQL 的时间类型及旧版本连接时区，必要时查历史部署记录。当前应用连接强制使用 UTC。部分历史 SQL 建表使用 `TIMESTAMPTZ`，ORM 新建的 `TIMESTAMP WITHOUT TIME ZONE` 按 UTC 解释。两者不能仅根据数据库当前的时区判断历史写入值。

```sql
SHOW TimeZone;
SELECT table_name, column_name, data_type
FROM information_schema.columns
WHERE table_schema = current_schema()
  AND table_name IN ('match_jobs', 'track_c_post_game_jobs', 'outbox_events', 'agent_harness_events')
  AND (data_type LIKE 'timestamp%' OR column_name='timestamp_ms')
ORDER BY table_name, column_name;
```

已知带时区或已经按 UTC 写入的时间无需平移。对于确证旧连接写入当地墙钟值的无时区列，先在恢复副本上按受影响时间段预览。例如已证实按上海时间写入的 `lease_expires_at` 可对照 `(lease_expires_at AT TIME ZONE 'Asia/Shanghai') AT TIME ZONE 'UTC'`。核对心跳、租约、任务锁、重试与消息可投递时间，并与已知事件时间比较。按已核实的写入批次制定一次性事务修复，记录受影响行与前后值。不要整库统一减八小时。无法判断的旧值先保留，避免触发错误接管。

4. 在副本验证后构建目标镜像，执行 `docker compose build backend frontend`、`docker compose run --rm migrate`。检查退出码。该服务通过[入口脚本](../../scripts/docker-entrypoint.sh)执行 [init_db](../../backend/db/database.py)，使用 PostgreSQL advisory lock 串行创建表和兼容字段。对照 [007](../../backend/db/migrations/007_match_checkpoints.sql)、[008](../../backend/db/migrations/008_worker_recovery.sql)、[009](../../backend/db/migrations/009_room_ownership.sql) 核实检查点、重试时间、分析领取令牌、毫秒字段 BIGINT 和房间归属。现有流程不会逐一执行目录中的 SQL，也不会改写历史时区或推断房间归属。其余容器设置 `AUTO_MIGRATE=false`，只做必要列检查。
5. 执行 `docker compose up -d --wait backend match-worker analysis-worker frontend`，检查任务状态、旧局可读性与采集状态，确认无异常后恢复入口 `docker compose up -d --wait nginx`。启用 Relay 的部署需同步恢复投递并核对待发数量。
6. 若迁移或回归失败，保持入口关闭并再次停写。兼容旧版数据结构时，恢复旧版 Compose、挂载配置和预先保存的前后端镜像标签，确认数据库兼容后用 `up -d --no-build --wait` 启动原版本。若数据库已不兼容，应将备份恢复到新库，核对行数、时间、未完成任务和事件位点，再切换旧版 `COMPOSE_DATABASE_URL`。保留故障库，明确恢复点之后的写入损失并制定补偿方案。外发消息无法随数据库回滚撤销，恢复 Relay 前必须核对下游去重记录。不要删除数据卷来回滚。
