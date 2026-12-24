# 月隐村脚本导航

从仓库根目录运行，先按[部署指南](../DEPLOY.md)准备 Python 环境。普通玩家可直接[在线开局](https://wxhfy.github.io/AIwerewolf/)。浏览器单机版的 Worker 与构建脚本在 [frontend/site](../frontend/site/)，不需要启动这里的服务脚本。

## 模型测评工作台

[整局测评](../docs/architecture/track-b-c.md#整局测评工作台)支持多方轮赛、四维排行、改票推演、测评集管理和本机 Agent。

从仓库根目录执行 `python -m scripts.experiments.benchmark_studio` 启动[本机测评台](http://127.0.0.1:18791/)。在页面选定模型并确认后才会提交云端任务。

[生成投票和身份推断题，输出离线对照报告](../docs/architecture/track-b-c.md#单步决策对照)。以下 CLI 默认只运行固定基线，在命令行指定模型和提供方才会发起请求。

## 核对现有记录

- [审计已结束对局](audit_decisions.py)用只读 SQLite 连接核对决策、执行事件、票权和评分。将路径与完整对局 ID 换成同一份数据库中的实际值，多个 ID 用空格分开。该脚本不能直接读取 Pages 的 IndexedDB。
- [查看本机历史房](view_local_room.py)使用房间 UUID。只用于 SQLite 预览，需与正在运行的本机 API 使用同一个 `AIWEREWOLF_SQLITE_PATH`，并留空 `DATABASE_URL`。未绑定的房间会**写入一次性绑定票**，五分钟内用目标浏览器打开。已绑定的房间要沿用原访客。

```bash
python scripts/audit_decisions.py --sqlite "$DB_PATH" --match-id "$MATCH_ID"
python -m scripts.view_local_room "$ROOM_ID" --port 3001
```

## 运行验收

| 任务 | 入口和前提 | 实际影响 |
| --- | --- | --- |
| 方舟密钥检查 | 在 Git 仓库根目录运行 `sh scripts/check_ark_keys.sh` | 只扫描暂存快照，不输出匹配行。发现泄露时按[处置步骤](../docs/CI_CD.md#方舟密钥防护)处理 |
| 文档一致性 | [check_docs.py](check_docs.py)，在仓库根目录运行 `python -m scripts.check_docs` | 离线检查相对链接、标题、导航和历史文件标识。工作区按 Git 文件清单检查，包含未忽略的新文档。源码包可脱离 Git 运行。不校验外部网站 |
| 本机模型房流程 | [e2e_smoke.py](e2e_smoke.py)，按[离线回归](../DEPLOY.md#离线回归)运行 | 拉起临时 API 和 Match Worker，用 SQLite 及模拟响应验证建房至终局 |
| 容器联调 | 按[无密钥演练](../DEPLOY.md#无密钥演练)启动后运行 `python -m scripts.compose_smoke --port 18080 --grafana-port 13002 --expected-apis 2` | 写入新局，检查直播续接、评分、报告、采集目标和消息确认 |
| 保留进度重建 | [compose_smoke.py](compose_smoke.py) 增加 `--restart-check`，按[恢复演练](../docs/architecture/operations.md#演练与验收)分两个终端操作 | 暂停等待手工重建，再读取同一局。自动重建参数 `--recreate-ci` 专供隔离的 wolfci 项目 |
| PostgreSQL 接管 | [reliability_smoke.py](reliability_smoke.py)，仅向 `RELIABILITY_DATABASE_URL` 提供本机独立测试实例 | 创建临时库、启动多进程并模拟故障，正常结束后清理。使用模拟消息确认，不连接真实 Kafka |
| 前端断网和页面验证 | [浏览器脚本](../frontend/scripts/)与[静态版验收](../docs/CI_CD.md#在线单机版) | 服务版需要对应的演练栈。静态版使用独立子路径站点，检查离线资源和存档 |

旧的 [human_smoke.py](human_smoke.py)针对真人模型房。当前模型房禁用真人席，测试真人入座请走快速桌与 [quick-smoke.mjs](../frontend/scripts/quick-smoke.mjs)。

## 连接外部服务

以下命令只显示参数。实际执行前核对供应商、价格、数据范围与输出路径，避免把密钥放进命令行或日志。

```bash
python -m scripts.siliconflow_match --help
python -m scripts.real_llm_probe --help
```

- [单局启动器](siliconflow_match.py)固定使用硅基流动 `Qwen/Qwen2.5-7B-Instruct`，可选 7 至 12 人，默认 9 人。其可用性和计费以[供应商](https://www.siliconflow.cn/pricing)为准。脚本先发送真实探测请求，通过后创建本机房间、自行领取该局并执行复盘。与历史房工具共用 SQLite 要求，避免其他 Worker 抢先领取。`--no-open` 仅关闭自动打开浏览器。
- [模型探测](real_llm_probe.py)会调用指定供应商并生成结果文件。使用 `--output` 指向仓库外可写位置，避免提交本机实验输出。
- [容器入口](docker-entrypoint.sh)供镜像启动和迁移使用。[远程部署](deploy_remote.sh)由[部署流程](../docs/CI_CD.md#配置部署)调用，会更换运行中的服务，不能当作本地检查脚本。

## 离线研究与历史工具

| 路径 | 用途与当前入口 |
| --- | --- |
| [evaluation](evaluation/) | `python scripts/evaluation/run_pipeline.py --list` 列出九个阶段。省略参数默认执行整条离线流水线，可能改写 `data/health` 中的产物 |
| [人格](experiments/persona_probe.py)、[狼队夜投](experiments/pack_ab.py)与[预言家投票](experiments/vote_probe.py) | [使用硅基流动复测合成场景](../docs/architecture/track-b-c.md#用硅基流动复测发言和夜投)，分开统计发言修复、队友提议和选项顺序的影响 |
| [同条件双模型](experiments/track_b_model_pair.py) | 每个种子四局，按相同角色机会比较，保留被排除的种子与原因。见[运行示例](../docs/architecture/track-b-c.md#固定对手的双模型比较) |
| [跨局建议对战](experiments/track_c_learned.py) | 冻结合规来源，交换双方阵营，分别统计附带建议和实际进入上下文的条数。见[验收说明](../docs/architecture/track-b-c.md#用复盘建议对战) |
| [公开质问技能对照](experiments/challenge_skill_ab.py) | `python -m scripts.experiments.challenge_skill_ab --seeds 7 29` 默认离线跑两对模拟局。可加 `--harness-mode agentic`。使用临时库并输出[分阶段统计](../docs/architecture/track-b-c.md#固定种子对照实验)，显式指定真实供应商和模型可能产生费用 |
| [experiments](experiments/) | `python scripts/experiments/run_game_experiment.py --help` 查看对局实验参数，核对模型和数据源再运行 |
| [reports](reports/) | [排行榜公共逻辑](reports/leaderboard_common.py)、离线汇总和静态报告。在线复盘由 Analysis Worker 生成 |
| [retrieval](retrieval/) | 从[检索评估](retrieval/eval_retrieval.py)了解检索、重排和命中分析 |
| [strategy](strategy/) | `python scripts/strategy/manage_knowledge.py --help` 查看知识管理操作。采集、翻译、导入可能访问外部服务或写入数据 |
| [promote.py](promote.py) | 策略维护工具。先查看 `python -m scripts.promote --help`。默认预演，显式 `--apply` 才执行相应变更 |
| [training](training/) · [legacy](legacy/) | 历史模型微调、旧晋升流程、一次性修复与演示材料。复现前核对当时的样本、依赖、硬件和路径 |

历史笔记中出现旧命令时，可用 `find scripts -name run_pipeline.py` 按文件名查当前位置。部分样本与模型没有随仓库发布，详见[评分与经验回流](../docs/architecture/track-b-c.md)。离线训练、报告及人工标注不会随普通开局自动执行。
