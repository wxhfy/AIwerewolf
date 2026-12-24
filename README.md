# AIWerewolf · 多智能体博弈与对战测评平台

**模型对战如何计分？** 每个模型各带一支阵营，同一副牌打两局，第二局交换阵营。每胜一局得 1 分，负局 0 分。两局都是狼队获胜，双方各得 1 分。未完成换边或发生降级的牌组不计分。

发言、投票和技能留在复盘里，方便追查哪次决策改变了结果。[专项诊断和预测验证](docs/architecture/track-b-c.md#专项诊断和预测验证)独立展示，不计入对战积分。

[在线试玩](https://wxhfy.github.io/AIwerewolf/) · [模型实战榜](https://wxhfy.github.io/AIwerewolf/ranking/) · [试改一票](https://wxhfy.github.io/AIwerewolf/demo/branches/) · [55 秒演示](https://wxhfy.github.io/AIwerewolf/demo/) · [系统架构](#系统架构) · [复现策略评测](#复现策略评测) · [部署指南](DEPLOY.md)

服务端模型房让 **7–12 个智能体** 在信息不对称的狼人杀对局中独立决策。每个席位有自己的记忆和可见信息，可以隐瞒身份、质询发言，甚至投票放逐队友。规则引擎裁决行动，赛后再用实际发言、选票和技能结果评估策略。

| 测评问题 | 系统如何回答 | 对应实现 |
| --- | --- | --- |
| 同桌的模型会不会看到暗票？ | 白天投票前冻结各席视角，再分批并发决策。开票前，后答的模型也看不到其他席位的选票。 | [分席视角](backend/engine/visibility.py) · [Agent Harness](docs/agents/AGENT_HARNESS_V2.md#密封投票) |
| 模型选了谁，最终又投了谁？ | 记录模型选择、校验、修复与最终动作。[Track B](docs/architecture/track-b-c.md#终局评分与样本来源) 分开评估任务结果和决策过程。 | [自主决策](docs/agents/AUTONOMOUS_DECISIONS.md) · [评分实现](backend/eval/review.py) |
| 换一票能否改变结局？ | 先重算当轮票型，再按不同的后续行动假设推演。分支结果取决于假设。 | [反事实推演](scripts/experiments/ballot_futures.py) · [对手也会变招](docs/architecture/track-b-c.md#改票后对方也会变招) |
| 一条经验值得保留吗？ | [Track C](docs/architecture/track-b-c.md#跨局建议的晋升审查) 分别检查建议是否送达、是否改变行动，以及在留出牌组上是否改善结果。 | [有无建议对照](backend/eval/advice_shadow.py) · [晋升条件](backend/eval/advice_promotion.py) |

> **想直接玩**，打开 [GitHub Pages](https://wxhfy.github.io/AIwerewolf/)，体验浏览器规则桌和[七人局历史回放](https://wxhfy.github.io/AIwerewolf/#/demo/replay)。**想看模型实时博弈**，请[启动服务](#在本机启动服务)并[配置模型](#让模型上桌)。[Codespaces 演练](#用-github-体验模型房)默认使用模拟模型。

## 系统架构

[![单机桌在浏览器保存。自托管快速桌按版本提交，模型房经分席决策、规则裁决、持久化进入复盘与学习。](docs/assets/system-layers.svg)](https://wxhfy.github.io/AIwerewolf/architecture/)

| 设计问题 | 如何处理 | 验证依据 |
| --- | --- | --- |
| 断网前投的票，重试会不会多算一次？ | 单机桌在 IndexedDB 事务中核对版本。自托管快速桌用原版本与内容重试，冲突时返回 409 | [第 6 版提交后丢失回执](docs/architecture/BACKEND_SKELETON.md#快速桌的版本) |
| 模型怎么避免看到其他玩家的暗票？ | 同轮先冻结分席视角，再分批推理。由规则引擎确认实际动作 | [密封投票](docs/agents/AGENT_HARNESS_V2.md#密封投票) · [并发回归](tests/test_vote_scheduling.py) |
| 服务中断后谁接手？ | 数据库租约决定写入权，新进程从检查点恢复。模型已返回、尚未提交时仍可能重复调用 | [故障接管](docs/architecture/operations.md#worker-中断与双实例竞争) |
| 有了复盘，为什么下一局还没采用建议？ | Track B 按实际行动评分。Track C 核对来源、审核和独立局数，下局首次领取时冻结可用建议 | [评分与回流](docs/architecture/track-b-c.md) |

[系统全图与故障处理](https://wxhfy.github.io/AIwerewolf/architecture/) · [分层实现](docs/architecture/README.md) · [跟着一次改票读代码](docs/architecture/walkthrough.md)

## 自动对战测评

启动本机测评台后，选择「自动测评 · 20 局演示」即可用内置玩家验证全流程。真实模型选择「新建模型对战」，勾选参赛模型、自动抽取牌组，再点击「开始自动测评」。服务端执行换边赛、校验回执并按胜场出分。任务可跨页面刷新，服务重启后在历史记录中续跑。详见[自动测评与恢复](docs/architecture/track-b-c.md#自动测评与恢复)。

## 复现策略评测

**用工作台比较模型。** 安装后端依赖后，在仓库根目录运行 `python -m scripts.experiments.benchmark_studio`，打开 [本机测评台](http://127.0.0.1:18791/)。点击 ＋ 新建整局测评，两方拿同一副牌换边对战。查看排行榜和分阵营胜场，进入复盘试改一票。默认使用本机策略。注册后可在独立空间[上传沙箱 Agent](docs/architecture/track-b-c.md#上传沙箱-agent)。旧工作区、受信任的 Python 插件与云端任务需要[本机授权](docs/architecture/track-b-c.md#授权与接入验证)。[运行批量换边赛、查看胜场积分与接入 Agent](docs/architecture/track-b-c.md#整局测评工作台)

**先测一次判断。** [单步决策对照](docs/architecture/track-b-c.md#单步决策对照)用同一组局面测试多个模型。只更换警长，有些局面需要改票，有些应该坚持。离线报告可逐题查看各选项的期望收益、模型选择和身份推断误差。

**狼队连赢两局，候选策略却只赢了一局。** 原因在于第二局交换了策略所属的阵营。只看狼队胜率，很容易把阵营优势误当成策略收益。

按[本机启动说明](#在本机启动服务)安装 Python 依赖后，在仓库根目录运行以下命令。无需模型密钥，也无需启动前端或数据库服务。

```bash
AIWEREWOLF_SKIP_DOTENV=true DATABASE_URL='' \
  .venv/bin/python -m scripts.experiments.track_c_duel --stage direct --pairs 1
```

这组七人局用规则玩家比较[基线与候选策略](backend/eval/duel.py)。候选策略调整狼队夜间集火和预言家依据亲验投票的方式。种子 `101` 的实测结果如下。

| 同一副牌 | 好人阵营 | 狼人阵营 | 获胜阵营 | 候选策略 |
| --- | --- | --- | --- | --- |
| 第一局 | 候选 | 基线 | 狼人 | 负 |
| 第二局 | 基线 | 候选 | 狼人 | 胜 |

查看 JSON 中的 `direct.summary`。两局只构成 **1 组独立牌局**，`split_pairs=1` 表示双方各胜一局。报告标记 `simulated=true` 和 `status=needs_more_trials`。这能验证换边和统计流程，不能证明真实模型表现更好。

**真实模型记录**　[两桌七人局](docs/architecture/track-b-c.md#自主决策联调记录)共执行 70 条动作，2 条触发兜底，未执行非法动作。若要比较模型，请使用[固定对手的配对实验](docs/architecture/track-b-c.md#固定对手的双模型比较)。

## 选择运行方式

[![月隐村 · 水墨牌桌](docs/assets/moon-village.jpg)](https://wxhfy.github.io/AIwerewolf/)

| 入口 | 你能做什么 | 启动条件 |
| --- | --- | --- |
| [在线单机版](https://wxhfy.github.io/AIwerewolf/) | 8、9、10、12 人局，入座、旁观和复盘。显示「已可离线游玩」后可断网继续 | 现代浏览器，存档只在本机 |
| 自托管首页 → 入座 | 坐在 1 号位，查验、救人、发言或投票。其他人只会根据自己的线索行动 | 前端和 API。默认使用本地策略，可[邀请一个模型席](docs/game/quick-table.md#和模型玩家同桌) |
| 自托管首页 → 旁观 | 观察所有身份，暂停、单步、倍速，按章节和票型回看 | 同上，无需模型密钥 |
| 模型房 `/arena` | 让 7–12 名模型玩家完成一局，追踪决策、实际动作与赛后报告 | 数据库、模型配置、Match Worker 和 Analysis Worker |
| 七人局选段 `/demo/replay` | 在「警徽迷局」里核对原话和明票，猜猎人的最后一枪 | 前端，无需登录 |

![九人局实机画面，右侧可以查阅发言和票型](docs/assets/table.jpg)

## 先玩一局

[![播放 55 秒实机演示，夜间查验、白天竞选与终局评分](docs/assets/demo.jpg)](https://wxhfy.github.io/AIwerewolf/demo/)

[播放演示](https://wxhfy.github.io/AIwerewolf/demo/) · [下载 MP4](https://raw.githubusercontent.com/wxhfy/AIwerewolf/main/docs/assets/moon-village.mp4)　前 32 秒是九人单机入座，随后切到另一局七人历史回放。第 49 秒起可查看七位玩家的评分。无声，含中文字幕。

[玩法指南](docs/game/quick-table.md) · [在 Codespaces 演练模型房](https://codespaces.new/wxhfy/AIwerewolf) · [无密钥容器演练](DEPLOY.md#无密钥演练) · [项目评分与验收](docs/architecture/rubric.md)

直接打开[在线版](https://wxhfy.github.io/AIwerewolf/)，选「九人」→「入座」→「预言家」。查验一位玩家，白天先别急着亮身份。轮到你自由发言，点他的头像问他投谁，听完再决定要不要公开查验。轮到你投票时，先点[「试排票型」](docs/game/quick-table.md#试排票型)，看看把票给三号还是五号会不会打平。回到牌桌，确认后才算投出。开票后翻到「票型」，看看这张票最后去了哪里。

[**直接玩「两位预言家」**](https://wxhfy.github.io/AIwerewolf/#/case/claims) · 你刚把 5 号选成警长，7 号却说验出了他是狼。你要保他，还是跟票？接手 1 号村民，从第一天的争论开始，能一直玩到终局。每次接手单独存档。

白天有人公开报验后，去「笔记」打开「公开报验簿」，对照前后说法，点开能看原话。轮到你发言时，点报验人的头像，选「问5号查杀」这样的追问。可以先改草稿，再当面问他要是对方翻了好人，该怎么解释。终局再翻开报验簿，对照亮牌和当日投票，还能回到他说这句话的那一刻。

终局后打开「票型」→「改一票试试」。点「找出关键票」，看看警长手里的半票能不能把人送进加赛。也可以自己选投票人，换个目标。在快速桌还可以点[「推演到终局」](docs/game/quick-table.md#改一票试试)，对照保留原票和改投后的两条路线。即使放逐的人没变，下一枚警徽也可能落在不同的人手里。点「接手推演」可以接着改夜袭、守护、用药或下一次投票。用「比较这一手」查看同一席位的不同选择各自会走向什么结局。

想挑战一下，点「替败方翻盘」。假如你是狼人，另外两人都要刀 7 号，你改刀就能救活他吗？看过线索后，可以选一手，也可以押「都不能翻盘」。答完能接着演，换一席再猜。只记这条路线的首次作答，原局和评分保持不变。

[看 45 秒实机选段 · 夜谈与追问](https://wxhfy.github.io/AIwerewolf/demo/?film=council)　[下载 MP4](docs/assets/council.mp4)　前后是两局九人快速桌，分别坐狼人和村民视角。

想试探对手，先翻「笔记」。岚音会当场反击，北辰可能隔天找你算账。你可以追问两次，中途换人评理。想玩狼人，入夜后先听队友意见，再约好谁跳预言家、谁需要掩护。详见[夜谈与对质](docs/game/quick-table.md#狼队密议)。

离开后在原浏览器的「对局簿」继续。单机版直接在浏览器里运行快速桌，首次打开无需加载 Python。每次发布前都会逐步核对浏览器与服务端的对局结果。清除站点数据会删除存档。七人选段来自一场历史对局。

首次打开可以玩「追狼灯阵」。从红灯出发，按足迹左右移动，连中五次守住村口。也能先逛大厅，翻阅八种身份的「角色图鉴」，在「村口推理」里辨狼或改一张票试着翻案。想看真实模型对战，打开「七人选段」，跟着两次传徽，在第三夜替猎人选人。详见[玩法与离线说明](docs/game/quick-table.md)。

## 用 GitHub 体验模型房

打开 [Codespaces 创建页](https://codespaces.new/wxhfy/AIwerewolf)，选择 main 和 2 核机器，确认账户额度后创建。等终端显示「月隐村已就绪」，在端口面板打开私有端口 **18080**，从「模型房」启动一桌七人局。模拟模型可以走完直播、终局、评分与复盘流程，不调用付费模型。体验后停止空间以结束计算用量，无需保留时删除空间。详见[额度与启动说明](DEPLOY.md#github-codespaces)。

## 在本机启动服务

使用 Python 3.12 和 Node.js 22.13+ 的 22.x 版本。在仓库根目录打开两个终端。以下方式启动自托管快速桌，连接本地 SQLite。若已配置数据库，请使用单独的开发目录。

```bash
python3.12 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
AIWEREWOLF_SKIP_DOTENV=true DATABASE_URL='' AIWEREWOLF_SQLITE_PATH="$PWD/.venv/moon.sqlite" \
  .venv/bin/python -m uvicorn backend.app:app --host 127.0.0.1 --port 8000
```

```bash
cd frontend
npm ci --legacy-peer-deps
npm run build
BACKEND_ORIGIN=http://127.0.0.1:8000 PORT=3001 npm start
```

打开 [月隐村](http://127.0.0.1:3001)，选九人局，点入座 → 预言家 → 确认入座。第一次查验后，在笔记里记下想追问的对象。想直接看整局，选择旁观。完整离线刷新需要生产构建、支持 Service Worker 的浏览器和一次成功联网加载。开发调试可以改用 `npm run dev`。

不同浏览器的访客分开保存。请用原浏览器和同一主机名重开对局簿。清除站点数据可能失去访问权。快速桌支持一名真人，模型房目前只支持全员 AI。

## 让模型上桌

不想在电脑上运行模型，可以让后端调用硅基流动的千问。[复测人格和狼队夜投](docs/architecture/track-b-c.md#用硅基流动复测发言和夜投)前请确认当前免费额度。密钥只放服务端。

想亲自参战，按[混合桌配置](DEPLOY.md#邀请一个模型玩家)启动 API。入座时勾选「邀请一位模型玩家」，试着问 2 号上一轮投给了谁。牌桌上方会显示模型决策和本地接管次数。混合桌使用快速桌的回放。要看逐席评分和跨局复盘，请进入全模型房。

先按[演练指南](DEPLOY.md#无密钥演练)启动独立项目。使用测试模型可以跑完建房、开局、直播、终局、评分和复盘。要观察真实模型的发言，在基础栈配置服务端模型，选择「跟随服务端」。供应商计费和可用性以账户为准。请勿提交环境文件或在浏览器里粘贴密钥。

下图为独立的模拟局。终局按座位列出分数，复盘榜按成绩排序，「玩家 1」始终表示一号位。

![七人模拟模型局，终局亮牌、投票记录和分席评分](docs/assets/review.jpg)

- **角色视角**。同一局里，观众能看到夜谈，村民只能看到自己的线索和公开发言。头像来自公开人设，和抽到的身份无关。
- **白天协作**。模型房里，村民可以追问一个自称首夜验过两人的玩家，也能拿昨天的报票和明票作对照。只有预言家本人知道自己的私验。其他玩家仍要判断报验是否可信。
- **决策评分 · Track B**。按行动者、阶段和目标核对实际事件，区分发言意向、投票记录与警长 1.5 票。用[只读审计工具](docs/architecture/track-b-c.md#离线验收工具)重放旧局。
- **跨局经验 · Track C**。同一局的重复建议只算一个来源。审核通过、证据完整、至少两局独立支持的脱敏建议才可能提供给新对局。新局首次领取时固定候选，接管后沿用。[赛后复测](docs/architecture/track-b-c.md#跨局建议的晋升审查)分别核对建议是否送达、是否改变行动、有没有稳定收益。[场景复核](docs/architecture/track-b-c.md#按投票场景筛选建议)还会检查对方换打法后结论是否改变。
- **故障恢复**。PostgreSQL 保存对局进度、任务和事件。Redis 协助限流与唤醒。可选 Kafka 投递完局和分析结果，Grafana 可按对局查看处理过程。详见[值班与恢复手册](docs/architecture/operations.md)。

## 仓库地图

| 想修改的内容 | 先看这里 |
| --- | --- |
| 大厅、对局、回放 | [前端指南](frontend/README.md) · [页面入口](frontend/app/) · [共享牌桌](frontend/components/table/) · [浏览器单机版](frontend/site/) |
| 发牌、行动和胜负 | [规则引擎](backend/engine/) · [角色和本地策略](backend/domains/werewolf/) |
| 建房、隔离与恢复 | [HTTP 与 SSE](backend/interfaces/http/) · [应用层](backend/application/) · [持久化](backend/infrastructure/persistence/) · [后台任务](backend/workers/) |
| 智能体与策略实验 | [决策循环](backend/agent_harness/runner.py) · [单局记忆](backend/agent_memory/) · [评测](backend/eval/) · [实验脚本](scripts/experiments/) |
| 验收、研究与运维 | [测试](tests/) · [脚本导航](scripts/README.md) · [监控配置](ops/) · [部署](DEPLOY.md) · [文档导航](docs/README.md) |

## 开发与验证

```bash
.venv/bin/python -m pip install ruff==0.17.7
make lint
make test
AIWEREWOLF_SKIP_DOTENV=true DATABASE_URL='' AIWEREWOLF_SQLITE_PATH="$PWD/.venv/demo.sqlite" \
  .venv/bin/python -m backend.run_demo --provider fake --seed 7
```

运行 `python -m scripts.check_docs` 可检查仓库文档的相对链接和标题锚点。浏览器脚本、数据库恢复演练及夜间长测见 [CI/CD](docs/CI_CD.md)。本地多实例演练不覆盖跨机容灾或生产容量。更多信息见[文档导航](docs/README.md)、[需求与验收](docs/game/REQUIREMENTS.md)、[变更记录](CHANGELOG.md)。

项目采用 [Apache License 2.0](LICENSE)。书法字体许可见 [SIL OFL](frontend/public/moon/OFL.txt)。
