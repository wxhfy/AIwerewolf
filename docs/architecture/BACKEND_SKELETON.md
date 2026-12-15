# 接口与状态变更

本页描述自托管服务。Pages 单机版在浏览器内执行规则，见[数据流](README.md)。接口结构以当前服务的 OpenAPI 为准。直连 FastAPI 读取 `/openapi.json`，通过仓库 Nginx 读取 `/api/openapi.json`。

## 先识别访问者

- **模型房**。调用 `GET /api/v1/me` 查看 `user_id` 与 `kind`。关闭认证时由 HttpOnly Cookie `moon_visitor` 标记访客，服务端保存其摘要对应的主体。保持同一主机名和浏览器配置，脚本复用同一客户端。[归属检查](../../backend/interfaces/http/ownership.py)在处理房间、对局、分析、直播和导出前执行，越权访问返回 404。
- **快速桌**。[归属键](../../backend/interfaces/http/tables.py)取当前认证主体和 `table_browser` 的组合摘要。关闭认证时该主体为开发环境的匿名身份。此时只核对 `/me` 无法判断快速桌归属。
- **启用认证**。[中间件](../../backend/app.py)从 Bearer 凭据解析主体，私有视角参数 `show_private=true` 或 `moderator=true` 还要求 moderator 角色。当前观战页请求主持人视角。接入时需同时验证 API 与 SSE 的身份传递，原生 EventSource 不能自行设置 Authorization 请求头。
- **历史模型房**。仅可信本机 SQLite 工具可为无主房生成[五分钟一次性绑定票](../../backend/application/matches/local_room.py)，由访客通过 `POST /api/v1/local-view` 兑换。绑定后无法用新票替换原主。普通链接不会自动认领。

## 快速桌的版本

以第 6 版提交放逐票为例。假设写库成功后网络中断，页面还留着未收到确认的操作。

```mermaid
sequenceDiagram
    participant UI as useTable
    participant API as 快速桌接口
    participant DB as table_sessions
    UI->>UI: 暂存版本 6、选项和发言
    UI->>API: POST moves
    API->>DB: 读归属与历史，重演后按版本 6 更新
    DB-->>API: 已提交版本 7
    API--xUI: 回执丢失
    UI->>API: 用原版本和原内容重试
    API->>DB: 读当前记录并比较 moves 第七项
    alt 内容一致
        API-->>UI: 返回当前版本
        UI->>API: GET stream
        API-->>UI: 一帧 table，回读后清除暂存
    else 该位置已是不同操作
        API-->>UI: 409，刷新后重新选择
    end
```

[前端操作](../../frontend/components/table/useTable.ts)与[服务端提交](../../backend/application/matches/table_service.py)以操作所在位置对应。两个请求同时读到版本 6 时，只有一个条件更新能写入，另一方会重读同一位置。两种运行环境的写入过程见[存储图](storage.md)。

| 请求 | 确认点 |
| --- | --- |
| `POST /api/v1/tables` | `mode` 为 `play` 或 `watch`，`count` 支持 8、9、10、12，默认 9。返回 201 与新桌 `id`。重复创建会另开一桌 |
| `GET /api/v1/tables/{id}/stream` | 返回一条 `table` SSE 消息后关闭。消息 ID 为 `revision`，内容含当前视角和可选动作 |
| `POST /api/v1/tables/{id}/moves` | 提交 `revision`、`option` 及可选的 `speech`。条件更新成功后返回当前版本，再读一帧确认画面 |

回执丢失时按原版本和原内容重试。[服务层](../../backend/application/matches/table_service.py)发现该位置的操作相同会返回最新版本，即使后续已有其他行动。不同选择或过期操作返回 409，非法选项返回 422。若错误码为 `table_version`，当前规则无法重现旧历史，应保留记录并新开桌。429 时按 `Retry-After` 等待。

## 模型房的任务与命令

| 请求 | 确认点与重试 |
| --- | --- |
| `POST /api/rooms` | 保存房间和拥有者，返回房间 `id`。接受 `llm` 或 `cognitive`，真人席暂未开放。重复创建可能产生多个房间 |
| `POST /api/rooms/{id}/prepare` | 确定出场角色，写入初始状态与检查点。同房并发准备指向同一局 |
| `POST /api/rooms/{id}/start` | 可直接准备并提交任务，用返回的 `match_id` 查询。同一局重复启动不新增任务。成功返回时可能仍在排队 |
| `GET /api/v1/matches/{id}` | 查看任务、`latest_seq`、公开快照和检查点摘要。对局 ID 与房间 ID 分开使用 |
| `POST /api/v1/matches/{id}/commands` | `pause`、`resume` 更新控制状态。枚举中的 `cancel` 尚未实现，返回 501 |

[命令](../../backend/application/commands/contracts.py)需要 8 至 128 个字符的 `command_id` 和 `type`。传入 `expected_seq` 时与最新快照序号比较，冲突返回 409。相同 ID 重试时，调用者、对局、类型、期望序号和 `payload` 都需一致。[处理器](../../backend/application/commands/repository.py)先查已确认结果，再做新命令的序号校验。变更内容请先刷新状态，再以新 ID 提交。控制状态、命令结果和本地审计事件一同提交，审计事件标为 `recorded`，不会交给 Kafka。

暂停本地回放只改变播放进度。服务端暂停在 Worker 检查控制状态时生效，已发出的模型请求可能先返回。正在执行的任务保留租约。

## 订阅模型牌桌

```mermaid
sequenceDiagram
    participant UI as 观战页
    participant API as FastAPI
    participant DB as 数据库
    participant W as 对局进程
    UI->>API: start 房间
    API->>DB: 必要时准备，提交任务
    API-->>UI: match_id
    W->>DB: 领取并持续提交快照
    UI->>API: 订阅 table 和 delta
    API->>DB: 取指定视角的已提交帧
    API-->>UI: snapshot 12
    API-->>UI: delta 13，基于 12
    API--xUI: 连接中断
    UI->>API: 新连接 after_seq=13
    API->>DB: 读取 13 之后的帧
    API-->>UI: 首条数据仍为完整 snapshot
    API-->>UI: 读完尾帧后发送终态
```

图中的序号是示例。[读模型](../../backend/infrastructure/persistence/match_feed.py)先取指定视角再释放连接，[SSE 接口](../../backend/interfaces/http/match_stream.py)在当前连接内计算增量。新连接没有上一次编码的基准帧。

[直播](../../backend/interfaces/http/match_stream.py)使用 `GET /api/matches/{id}/stream?table=true&delta=true&after_seq=0`。起始游标取 `Last-Event-ID` 与 `after_seq` 的较大值，返回严格大于游标的快照。默认是公开视角。增量可选，需同时传 `table=true` 与 `delta=true`。

1. 每条连接的第一条数据为完整 `snapshot`。仅同局、序号连续且上一帧事件前缀完全匹配时才发送 `delta`。其 `events` 仅含新增事件，其余字段替换原值。
2. [接收端](../../frontend/hooks/useRoomStream.ts)核对对局 ID、SSE 消息 ID 和帧 `seq`，增量再检查 `base_seq` 与新增事件顺序。缺帧时关闭旧连接，使用最后成功应用的游标重新读取完整帧。不要把画面里已显示的事件条数当作快照游标。
3. 已提交尾帧读完后收到 `complete` 或 `failed`。核对终局对局 ID 和游标。心跳注释不推进进度。另一个接口 `GET /api/matches/{id}/events` 分页返回公开事件，私有事件经筛选后序号可以不连续。

## 终局与复盘

[分析接口](../../backend/interfaces/http/analysis_api.py)使用对局 ID。先读 `GET /api/v1/matches/{id}/analysis`，核对 `job.status`、`evaluation_coverage`、`trace_gaps`、`review_status` 与 `learning_status`。需要逐步查证时，在同一对局路径下读取 `decisions` 和 `decision-evaluations`，按决策 ID 对齐。两者均支持 `offset`，默认每页 100 条，上限 500 条。

[报告状态](../../backend/interfaces/http/reviews.py)通过 `GET /api/games/{id}/reviews/status` 返回。生成期间也可能是 HTTP 200，先看 `hasHtml` 再访问 `/api/games/{id}/reviews/html`。`publishAllowed` 表示报告审核结果，学习资格需另查分析接口。人工重跑与冲突处理见[运维手册](operations.md#重试和人工处理)。

[协作与验证](COLLABORATION.md) · [评分和学习](track-b-c.md) · [验收矩阵](../game/REQUIREMENTS.md)

## 研究接口

策略试验与普通对局的异步分析分开运行。手动提取、批量生成和开局召回共用来源检查。试验提交的种子格式、候选对照、费用和状态持久化见[策略试验核对步骤](track-b-c.md#从数据库核对一次策略试验)。旧报告可能允许展示但无法用于学习。
