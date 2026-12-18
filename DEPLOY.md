# 部署月隐村

只想玩一局，直接打开[在线单机版](https://wxhfy.github.io/AIwerewolf/)。验证后台、消息和监控时，在仓库根目录运行[无密钥演练](#无密钥演练)。已有数据库先读[迁移与回滚](docs/architecture/operations.md#迁移与回滚)。

| 运行方式 | 适合验证 | 数据位置 |
| --- | --- | --- |
| [GitHub Pages](docs/CI_CD.md#在线单机版) | 入座、旁观、断网续局、七人历史选段和演示视频 | 浏览器本地，没有后台服务 |
| [GitHub Codespaces](#github-codespaces) | 单实例 API、对局和分析 Worker、模拟模型、评分与复盘 | 当前开发空间里的独立卷 |
| 演练栈 | 两个 API、两组 Worker、模拟模型、Kafka、Grafana | 独立 Compose 项目和卷 |
| 基础栈 | 真实模型、单机联调 | PostgreSQL 和 Redis 默认使用固定名称的卷 |
| 宿主机开发 | 断点调试与前端热更新 | 复用基础栈的 PostgreSQL 和 Redis |
| 离线回归 | 规则、测试、单局 CLI | 临时 SQLite |

本机使用容器时需要 Docker Engine 24+、BuildKit 及支持 `!reset` 和 `up --wait` 的新版 Docker Compose，建议 v2.24.4+。下文用 `docker compose`，若只安装了独立版，请改用 `docker-compose`。使用 Python 脚本需 Python 3.12，宿主机运行前端建议 Node.js 22 和 npm 10+。

## 服务如何连接

```mermaid
flowchart TB
    B[浏览器] --> N[nginx]
    N -->|页面| F[frontend]
    N -->|API 与直播| A[backend]
    Init[migrate] -->|先迁移| DB[(postgres)]
    A -->|命令与查询| DB
    A <-->|限流与通知| R[(redis)]
    W[match-worker] -->|领取与写入| DB
    W -->|提交后唤醒| R
    W --> L[模型客户端]
    C[analysis-worker] -->|复盘与学习| DB
    C -.按配置评审.-> L
    DB -.可选发件箱.-> Relay[kafka-relay]
    Relay --> K[(Kafka)]
```

图中使用 [Compose 服务名](docker-compose.yml)，箭头表示请求或数据流。演练使用模拟客户端。切换真实模型后，检查 Worker 容器能否访问推理端点。应用启动先确认迁移完成，再看 API 就绪与 Worker 心跳。页面能打开只验证了网关到前端这一路。

[观测覆盖文件](docker-compose.observability.yml)增加本地 Kafka、建主题任务和[指标日志链路](docs/architecture/operations.md#grafana-与告警)。外部投递可以关闭，模型对局和赛后分析仍由数据库调度。[Pages 单机版](frontend/README.md#从数据源到画面)不启动图中的服务。

## GitHub Codespaces

1. 登录 GitHub，打开 [创建页](https://codespaces.new/wxhfy/AIwerewolf)，选主分支和 2 核机器。创建前在账户 Billing and licensing 检查个人剩余额度、付款和预算。按 [GitHub 计费说明](https://docs.github.com/en/billing/concepts/product-billing/github-codespaces)，个人 Free 每月含 120 核时和 15 GB·月存储，2 核约合 60 小时，所有空间共享。实际用量、组织限制和超额费用以账户为准。
2. [开发容器配置](.devcontainer/devcontainer.json) 每次启动执行 [game.sh](.devcontainer/game.sh)。首次拉取镜像和安装依赖需联网。它从源码构建，使用 `moonspace` 项目，启动 Nginx、前端、PostgreSQL、Redis、迁移、API 和两类 Worker。只转发 **18080**，数据库和缓存不发布宿主机端口。默认不启 Kafka 和监控。
3. 终端提示就绪后，从 Ports 面板打开 18080，保持 **Private**。选择「模型房」→「开始 AI 对局」→「确认开始」，到终局查看每位玩家的分数，再打开「查看复盘」。这是关闭认证的独立模拟环境，不要公开端口、导入真实数据或提供模型密钥。模拟分数用于验证显示，不能证明策略质量。
4. 在 [Codespaces 列表](https://github.com/codespaces) 停止开发空间才会停止计算用量。停止后仍计存储，删除空间会丢失其中的数据。重建开发容器也可能清空嵌套 Docker 的卷。空间空闲时会挂起，不能用于常驻服务。

已有本项目镜像且源码未变时，可以用 `bash .devcontainer/game.sh resume` 跳过构建。自动启动失败时，在开发空间的仓库根目录执行。先看 Docker 服务和构建日志，排除磁盘不足、网络中断或端口冲突后可重试。本地也可运行同一脚本，端口 18080 与下一节演练互斥。

```bash
bash .devcontainer/game.sh status
bash .devcontainer/game.sh logs
bash .devcontainer/game.sh start
curl -fsS http://127.0.0.1:18080/api/v1/health/ready
# 结束演练，保留当前 Docker 中的数据卷
bash .devcontainer/game.sh stop
```

## 无密钥演练

在 Bash 或 Zsh 的干净终端执行。若端口已占用，调整以下四个端口并同步修改后面的 URL。函数只在当前终端生效。

```bash
python3.12 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt

moonlab() {
  NGINX_PORT=18080 POSTGRES_PORT=15433 REDIS_PORT=16380 GRAFANA_PORT=13002 \
  BACKEND_IMAGE=aiwerewolf-backend:exercise FRONTEND_IMAGE=aiwerewolf-frontend:exercise \
  docker compose --env-file /dev/null -p moonexercise \
    -f docker-compose.yml -f docker-compose.exercise.yml \
    -f docker-compose.observability.yml "$@"
}

moonlab config --quiet
moonlab build backend frontend
moonlab up -d --wait --wait-timeout 300 --scale backend=2 \
  --scale match-worker=2 --scale analysis-worker=2 --scale kafka-relay=2
moonlab ps -a
.venv/bin/python -m scripts.compose_smoke --port 18080 --grafana-port 13002 --expected-apis 2
```

- 游戏入口为 [127.0.0.1:18080](http://127.0.0.1:18080)，[月隐村 · 对局与服务](http://127.0.0.1:13002/d/moon-village) 支持按对局 ID 查看事件。演练环境启用 AIWEREWOLF_EXERCISE=1 且供应商为 fake，模型房会标明本地模拟并忽略浏览器以前保存的外部模型偏好。端口仅绑定回环地址。Grafana 允许匿名只读访问。
- `--env-file /dev/null` 跳过项目的环境文件，仍会继承 shell 导出的变量。演练覆盖文件固定使用测试环境、内置模拟模型、无外部模型密钥、容器内数据库和 Redis。不要和真实环境混用项目名。演练数据卷为 `moonexercise_exercise_pg`、`moonexercise_exercise_redis`，监控与消息卷也跟随项目名。
- `migrate` 和 `topic-init` 成功时应为 `Exited (0)`。其余服务看健康状态。脚本检查一次并发开局、SSE 断线续接、终局、评分覆盖和 HTML 报告，再查 Grafana 两个采集目标及两条不同消息的 ACK。可用 `trace_gaps=0`、`collectors=2`、`broker_acks=2` 辅助定位。**脚本会写入新局**，连续执行多次可能触发开局限流。
- 只需游戏时，从函数中移除 `-f docker-compose.observability.yml`，同时从启动命令移除 `--scale kafka-relay=2`，脚本只传 `--port 18080`。需要国内构建镜像源时可在函数的 `"$@"` 前加 `-f docker-compose.mirror.yml`。从启动到结束保持同一组文件。
- [故障注入、持久化与跨进程测试](docs/architecture/operations.md#演练与验收)完成后执行 `moonlab down`，保留数据卷。不要加 `-v`。

## 邀请一个模型玩家

此选项仅供自托管快速桌入座使用，默认关闭。推理发生在 **API 进程**。模型房依然由 Worker 处理，修改 Worker 配置不会开启首页邀请入口。公开部署前请设置访问控制、写请求限流和服务商用量限制。

| 场景 | API 进程的环境变量 |
| --- | --- |
| 硅基流动 | 设置 `AIWEREWOLF_TABLE_MODEL_PROVIDER=siliconflow`、`AIWEREWOLF_TABLE_MODEL=Qwen/Qwen2.5-7B-Instruct`。由服务端注入 `SILICONFLOW_API_KEY`，不要设置本地端口。启用前核对[当前价格](https://www.siliconflow.cn/pricing) |
| 同机兼容接口 | 设置 `AIWEREWOLF_TABLE_MODEL_PROVIDER=loopback`、`AIWEREWOLF_TABLE_MODEL` 为服务端别名、`AIWEREWOLF_TABLE_MODEL_PORT` 为端口。只连接 API 进程所在网络空间的回环地址，模型需支持结构化发言输出 |

宿主机方式将变量导出到启动 API 的终端并重启服务。容器基础栈可以使用显式覆盖文件 `docker compose -f docker-compose.yml -f docker-compose.table-model.yml up -d --build` 启用硅基流动。此配置把密钥提供给后端，前端只获得是否可邀请。不要叠加无密钥演练文件。关闭时取消上述选项并重启，或只用基础栈文件重建 API 容器。

用当前访客访问 `GET /api/v1/tables/capabilities`，返回 `model_opponent=true` 仅代表开关与参数齐备。实际验收需提交一次发言或投票并核对模型决策计数。每桌最多尝试 24 次模型决策，每次玩家操作共享约 11 秒推理预算，单进程最多 2 个并发请求。服务不可用时牌桌标记接管并继续。已确认选择与操作共用数据库提交，短租约防止两个进程同时推进同一版本。进程在模型返回后、提交前退出，租约过期后可能再次请求模型。

## 基础栈与真实模型

```bash
test -e .env || (umask 077 && cp .env.example .env)
# 此处先在本机编辑 .env
docker compose --env-file .env config --quiet
docker compose --env-file .env build backend frontend
docker compose --env-file .env up -d --wait --wait-timeout 300
docker compose --env-file .env ps -a
```

1. 在 `.env` 设置 `LLM_PROVIDER` 和对应模型、密钥。以硅基流动为例，填写 `siliconflow`、`SILICONFLOW_MODEL`、`SILICONFLOW_API_KEY`。明确选择硅基流动且未指定模型时，服务端默认使用 `Qwen/Qwen2.5-7B-Instruct`。房间的显式模型优先于环境变量，混合桌另用上节的独立开关。模型权限、免费额度与速率以供应商账户为准。单模型测试请清空额外的 `MODEL_POOL` 配置。保留 `AIWEREWOLF_STRICT_MODE=true`、`ALLOW_FALLBACK=false`。不要把密钥放进前端、Git、日志或截图。避免对真实配置运行不带 `--quiet` 的 `config`。
2. `POSTGRES_*` 决定新卷首次初始化。修改用户名、密码或数据库名时，同步修改 `COMPOSE_DATABASE_URL`，其中主机为 `postgres:5432`。Redis 使用 `COMPOSE_REDIS_URL`，主机为 `redis:6379`。已有卷不会随环境变量重建账户。基础栈默认使用 `werewolf-pg-data` 和 `werewolf-redis-data`，多套基础栈须另外设置 `PG_VOLUME`、`REDIS_VOLUME` 和端口，仅改项目名可能仍指向同一卷。
3. 选用原始配置时，可用 `make deploy`、`make deploy-status`、`make deploy-logs`、`make deploy-down`。若基础栈也要启用监控，在所有 Compose 命令的子命令前加 `-f docker-compose.yml -f docker-compose.observability.yml`，Grafana 默认端口 3002。真实环境不要加载 exercise 文件。

模型端点的并发槽有限时，按 Worker 进程分配 `LLM_MAX_CONCURRENT_REQUESTS`。例如双槽由一个对局进程独占时设为 2。另按实际延迟调整 `LLM_TIMEOUT_SECONDS` 和单席 `AGENT_DECISION_DEADLINE_MS`，详见[投票调度与运维](docs/architecture/operations.md)。

默认入口 [游戏](http://127.0.0.1/) 与 [OpenAPI JSON](http://127.0.0.1/api/openapi.json) 由 Nginx 统一代理。也可访问 `/api/docs` 的 Swagger 页面。若页面找不到根路径的规范文件，直接读取上面的 JSON 或在宿主机开发时访问 FastAPI 的 `/docs`。

```bash
curl -fsS http://127.0.0.1/api/v1/health/live
curl -fsS http://127.0.0.1/api/v1/health/ready
curl -fsS http://127.0.0.1/api/health
curl -fsS http://127.0.0.1/api/v1/system/capabilities
```

健康接口只报告服务、数据库、Redis 和配置情况。要确认真实推理，请在模型房间选择「跟随服务端」，完成一局并核对决策、复盘与供应商用量。本地快桌使用本地策略，不消耗模型额度。启用认证后，除健康端点外的 API 需提供有效身份。

本机开发默认关闭认证。生产模式启动检查要求 PostgreSQL、真实模型、严格模式、禁用测试模型、`AUTH_MODE=static_token` 和非空的 `AUTH_TOKENS`。这些检查不能替代完整的身份系统。

## 宿主机开发

沿用上面的 Python 环境和本机 `.env`。先停止同库的容器 API 和 Worker。用 `docker compose up -d --wait postgres redis` 单独启动依赖。默认数据库账户对应以下本机地址，改过端口或凭据时需同步调整。每个后端终端先设置以下变量，使配置在模块导入前可见。

```bash
source .venv/bin/activate
export DATABASE_URL=postgresql+psycopg2://werewolf:werewolf_dev_password@127.0.0.1:5433/werewolf
export REDIS_URL=redis://127.0.0.1:6380/0
```

分别在四个终端启动以下进程。

```bash
# API，默认端口 8000
python -m uvicorn backend.app:app --host 127.0.0.1 --port 8000 --reload

# 模型对局
python -m backend.workers.match_worker

# 复盘与学习
python -m backend.workers.analysis_worker

# 前端，默认端口 3001
cd frontend && npm ci --legacy-peer-deps && npm run dev
```

前端默认代理到 `http://127.0.0.1:8000`，自定义地址时在启动 Next.js 前设置 `BACKEND_ORIGIN`。若选择容器热更新，先构建基础栈镜像，再执行 `docker compose --profile dev up -d redis dev-backend dev-match-worker dev-analysis-worker dev-frontend`，显式列出服务可避免普通 Worker 同时消费。结束时用 `docker compose --profile dev down`。

## 离线回归

在仓库根目录执行。以下子 shell 使用独立目录，避免命中开发库。测试数据仅供本地检查。

```bash
(
  set -e
  source .venv/bin/activate
  tempdir=$(mktemp -d)
  export AIWEREWOLF_SKIP_DOTENV=true DATABASE_URL='' REDIS_URL='' AIWEREWOLF_SQLITE_PATH="$tempdir/game.db"
  export APP_ENV=test AUTH_MODE=disabled LLM_PROVIDER=fake MODEL_POOL=fake:fake-llm _TEST_ALLOW_FAKE_LLM=true
  export STRATEGY_EMBEDDING_PROVIDER=hashing STRATEGY_RERANK_PROVIDER=off
  export AIWEREWOLF_STRICT_MODE=true ALLOW_FALLBACK=false
  python -m pytest tests -q
  python -m backend.run_demo --provider fake --seed 7
  python scripts/e2e_smoke.py
)
(cd frontend && npm ci --legacy-peer-deps && npm run lint && npm run build)
```

需要本地 Track B 数据集的用例可设置 `RUN_EXTERNAL_DATA_TESTS=true`。如需检查格式，先在虚拟环境安装 Ruff 再运行 `make lint`。涉及服务恢复的变更还应执行 PostgreSQL 演练，SQLite 仅供单进程开发与测试。

## 运行边界

该部署覆盖单机开发与多进程演练。公网部署还需要可信入口和 TLS、用户认证与授权、密钥管理、可回滚的数据库版本管理、备份恢复验证、跨节点高可用、告警投递及包含 SSE 和模型配额的容量测试。当前部署不能证明公司其他服务的可靠性或 3000 QPM 容量。详见[运维手册](docs/architecture/operations.md)。

镜像发布、生产环境变量、主机校验和手动部署见 [GitHub CI/CD](docs/CI_CD.md)。日常开发无需配置部署权限。
