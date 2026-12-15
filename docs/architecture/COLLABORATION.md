# 三方协作约定

遵循仓库 [工程约定](../../AGENTS.md)。前端、后端平台、智能体与评估各自维护实现。后端平台维护共享 HTTP、SSE、事件、智能体及数据库契约。跨模块变更先对齐输入、输出和失败行为，自动检查按实际改动选择。人工评审可选。

## 改动从哪里开始

| 改动 | 负责实现 | 需要一起核对 |
| --- | --- | --- |
| 牌桌、动画、回放和断线提示 | [前端指南](../../frontend/README.md) · [牌桌](../../frontend/components/table/) | 快速桌读取版本，模型桌读取快照游标。暂停播放、切速、回看只影响显示 |
| 浏览器单机版 | [静态构建与存档](../../frontend/site/) | Python 快速桌定义行为，浏览器 Worker 仅用于单机。规则或策略变更时同步[浏览器实现](../../frontend/site/quick/game.js)，核对旧存档、离线升级和[逐步差分测试](../../frontend/site/quick/parity.py)。联网对局只采信服务端裁决 |
| 房间、任务、指令和投影 | [HTTP](../../backend/interfaces/http/) 与[应用层](../../backend/application/) | [成功点与错误响应](BACKEND_SKELETON.md)、调用者、角色可见性及重试后结果 |
| 角色能力和胜负 | [规则引擎](../../backend/engine/) 与[角色适配](../../backend/domains/werewolf/) | 快速桌、模型桌、历史回放是否显示相同的已执行行为。计票与评分都要使用实际票权 |
| 模型、提示词、记忆 | [Agent Harness](../../backend/agent_harness/) 与[应用适配器](../../backend/application/agents/) | 每席的 DecisionRequest、可见记忆、合法动作和预算。HarnessResult 表达提议，规则引擎决定是否采用 |
| 评分、经验与报告 | [分析服务](../../backend/application/analysis/) 与[评估实现](../../backend/eval/) | 来源、评分版本、审核结论与学习状态分别可追溯，见[评分链路](track-b-c.md) |
| 任务接管、数据和消息 | [存储实现](../../backend/infrastructure/persistence/) 与[后台进程](../../backend/workers/) | 持有者、领取轮次、去重标识、旧库兼容、失败重试、部署配置与回滚 |

## 模块依赖

```mermaid
flowchart TB
    App[app 装配 HTTP] --> I[interfaces 接口]
    I --> A[application 用例]
    W[workers 后台入口] --> A
    A --> D[engine 与 domains]
    A --> H[agent_harness 与 game_runtime]
    A --> Infra[infrastructure 与 db]
    Infra --> Ext[数据库、消息、外部服务]
```

图示常见调用方向。具体禁止的导入由[架构测试](../../tests/test_architecture.py)逐文件检查。引擎与领域代码不依赖应用、Web 框架、数据库或消息客户端。接口和 Worker 复用应用服务，接口不导入 Worker，后台进程不导入 HTTP 路由。新增一种持久化副作用时，先确定由哪个应用用例触发、与哪次写入一起确认，再到基础设施层实现，详见[事务边界](storage.md)。

## 共享契约变更

1. 写明触发入口、确认写入的事务和恢复依据。例如同一席投票，快速桌复用原 `revision` 与动作，模型桌恢复复用已提交的 `request_id`。`command_id` 属于模型任务控制，不能用作投票版本。
2. 同步更新服务端类型、前端接收端、相关样例与[接口说明](BACKEND_SKELETON.md)。破坏性改动提供版本或功能开关，保留现有调用方的升级路径。不要靠客户端重排序、补全隐藏信息或改变门槛掩盖不一致。
3. 涉及隐私时分别检查公开投影、主持人视角和模型最终输入。浏览器单机版的存档由用户控制，不得直接作为可信排名或学习来源。测试材料不含凭据、真实访客信息、私有日志或原始模型对话。
4. 数据库结构、配置或部署发生变化时核对基础栈、演练覆盖文件和相应 Worker。说明旧库迁移、回滚条件、已发消息和在途请求的处理方式。

## 按变更选回归

从仓库根目录使用[隔离测试环境](../../DEPLOY.md#离线回归)。下列命令对应特定风险，合并与发布仍按 [CI/CD](../CI_CD.md) 执行。

| 风险 | 最小验证 |
| --- | --- |
| HTTP、命令和访客归属 | `python -m pytest tests/test_api.py tests/test_local_room.py tests/test_architecture.py` |
| 旧版快速桌、投影和增量缺帧 | `python -m pytest tests/test_quick_table.py tests/test_table_projection.py tests/test_stream_frames.py`，再跑对应的[浏览器检查](../CI_CD.md#从失败位置排查) |
| 投票并发、角色信息隔离 | `python -m pytest tests/test_vote_scheduling.py tests/test_visibility_final_agent_input.py tests/test_werewolf_harness_integration.py` |
| 中断、续租和重复投递 | `python -m pytest tests/test_match_checkpoint.py tests/test_worker_transactions.py tests/test_queue_recovery.py`，再执行[多进程演练](operations.md#演练与验收) |
| 静态包和断网 | 按[在线单机版](../CI_CD.md#在线单机版)构建子路径站点并执行 `npm test --prefix site`。额外检查变更影响的历史存档 |

记录所用提交、环境、模型来源、实测结果和未覆盖项。模拟模型通过说明服务可以流转，不能据此评估真实模型质量。跨进程接管需要独立 PostgreSQL 证据。
