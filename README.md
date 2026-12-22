![月隐村 · AI 狼人杀](docs/assets/moon-village.jpg)

**[进入月隐村，在线玩一局](https://wxhfy.github.io/AIwerewolf/)**　·　[看 55 秒实机演示](https://wxhfy.github.io/AIwerewolf/demo/)　·　[试改一票](https://wxhfy.github.io/AIwerewolf/demo/branches/)　·　[看七人局选段](https://wxhfy.github.io/AIwerewolf/#/demo/replay)

**三号说昨晚查验了你，五号却说自己才是预言家。天黑前，你把票投给谁？**

在月隐村，你可以选个身份入座，也可以旁观一桌 AI 玩狼人杀。把牌局停在关键一轮，翻翻笔记，看看谁改了口、谁跟了票。

[![播放 55 秒实机演示，夜间查验、白天竞选与终局评分](docs/assets/demo.jpg)](https://wxhfy.github.io/AIwerewolf/demo/)

[播放演示](https://wxhfy.github.io/AIwerewolf/demo/) · [下载 MP4](https://raw.githubusercontent.com/wxhfy/AIwerewolf/main/docs/assets/moon-village.mp4)　前 32 秒是九人单机入座，随后切到另一局七人历史回放。第 49 秒起可查看七位玩家的评分。无声，含中文字幕。

**[开局与玩法](docs/game/quick-table.md)** · [在 Codespaces 演练模型房](https://codespaces.new/wxhfy/AIwerewolf) · [无密钥容器演练](DEPLOY.md#无密钥演练) · [系统架构](#系统架构) · [评分与跨局经验](docs/architecture/track-b-c.md) · [项目评分与验收](docs/architecture/rubric.md) · [构建与发布](docs/CI_CD.md)

## 系统架构

[![单机桌在浏览器保存。自托管快速桌按版本提交，模型房经分席决策、规则裁决、持久化进入复盘与学习。](docs/assets/system-layers.svg)](https://wxhfy.github.io/AIwerewolf/architecture/)

| 设计问题 | 如何处理 | 验证依据 |
| --- | --- | --- |
| 断网前投的票，重试会不会多算一次？ | 单机桌在 IndexedDB 事务中核对版本。自托管快速桌用原版本与内容重试，冲突时返回 409 | [第 6 版提交后丢失回执](docs/architecture/BACKEND_SKELETON.md#快速桌的版本) |
| 模型怎么避免看到其他玩家的暗票？ | 同轮先冻结分席视角，再分批推理。由规则引擎确认实际动作 | [密封投票](docs/agents/AGENT_HARNESS_V2.md#密封投票) · [并发回归](tests/test_vote_scheduling.py) |
| 服务中断后谁接手？ | 数据库租约决定写入权，新进程从检查点恢复。模型已返回、尚未提交时仍可能重复调用 | [故障接管](docs/architecture/operations.md#worker-中断与双实例竞争) |
| 有了复盘，为什么下一局还没采用建议？ | Track B 按实际行动评分。Track C 核对来源、审核和独立局数，下局首次领取时冻结可用建议 | [评分与回流](docs/architecture/track-b-c.md) |

[系统全图与故障处理](https://wxhfy.github.io/AIwerewolf/architecture/) · [分层实现](docs/architecture/README.md) · [跟着一次改票读代码](docs/architecture/walkthrough.md)

## 选择运行方式

| 入口 | 你能做什么 | 启动条件 |
| --- | --- | --- |
| [在线单机版](https://wxhfy.github.io/AIwerewolf/) | 8、9、10、12 人局，入座、旁观和复盘。显示「已可离线游玩」后可断网继续 | 现代浏览器，存档只在本机 |
| 自托管首页 → 入座 | 坐在 1 号位，查验、救人、发言或投票。其他人只会根据自己的线索行动 | 前端和 API。默认使用本地策略，可[邀请一个模型席](docs/game/quick-table.md#和模型玩家同桌) |
| 自托管首页 → 旁观 | 观察所有身份，暂停、单步、倍速，按章节和票型回看 | 同上，无需模型密钥 |
| 模型房 `/arena` | 让 7–12 名模型玩家完成一局，追踪决策、实际动作与赛后报告 | 数据库、模型配置、Match Worker 和 Analysis Worker |
| 七人局选段 `/demo/replay` | 在「警徽迷局」里核对原话和明票，猜猎人的最后一枪 | 前端，无需登录 |

![九人局实机画面，右侧可以查阅发言和票型](docs/assets/table.jpg)

## 先玩一局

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
