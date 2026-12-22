# GitHub 构建、验收与发布

工作流位于 [.github/workflows](../.github/workflows)。查看 [Actions 运行记录](https://github.com/wxhfy/AIwerewolf/actions) 时先核对分支和提交号。定时验收成功只涵盖验收子集。

| 触发 | 实际执行 | 可写权限 |
| --- | --- | --- |
| 目标为 main 的 PR、手动运行 CI | 静态检查 → 后端测试、PostgreSQL 恢复、前端和 Pages 浏览器测试 → 双镜像集成。手动运行另做跨任务镜像导入校验 | 仓库只读 |
| 推送 main 或版本标签 vX.Y.Z | 同一套检查通过后，交接已测试的镜像给 Release Images | 只有发布任务可写 Packages |
| 仅推送 main | 静态版实玩和容器集成都通过后，将本次构建的网站部署到 GitHub Pages | 仅部署任务可写 Pages 和签发 OIDC 令牌 |
| 每日北京时间 02:30 或手动运行 Acceptance Evaluation | 长耗时 Track B/C、证据匹配、只读审计、经验召回、报告显示 | 仓库只读 |
| 在 main 手动触发 Deploy Production | 核实目标版本属于当前 main 的历史，进入 production 环境并走 SSH 部署 | 读取仓库和 Packages |

## 一次提交如何上线

```mermaid
flowchart TD
    L[lint] --> T[test 后端]
    L --> R[recovery 数据库恢复]
    L --> F[frontend 前端]
    L --> B[pages_build 静态构建与实玩]
    T --> C[compose 双镜像集成]
    R --> C
    F --> C
    C -->|推送 main 或版本标签| I[publish 发布镜像]
    C -->|仅手动 CI| V[verify_images 导入验证]
    C --> P[pages 发布静态站]
    B --> P
```

[CI 工作流](../.github/workflows/ci.yml)允许静态站构建与服务测试并行。Pages 仅在推送 `main` 且 `pages_build` 和 `compose` 都通过后部署。镜像另走 [Release Images](../.github/workflows/release.yml)，两者分别核实发布结果。单独推送 `master` 不会更新 Pages。[定时验收](../.github/workflows/acceptance.yml)和[生产部署](../.github/workflows/deploy.yml)各自独立。

## 方舟密钥防护

- 本地用 `pre-commit install` 启用提交检查，或在 `git add` 后运行 [`sh scripts/check_ark_keys.sh`](../scripts/check_ark_keys.sh)。检查范围是 Git 暂存快照，包含只暂存了部分修改的文件。`make lint` 和 CI 的首个检查使用相同规则。CI 只能阻止后续构建和发布，无法收回已经推送的内容。
- 后端豆包客户端可读取 `DOUBAO_API_KEY` 或 `ARK_API_KEY`，训练与检索验证脚本读取 `DSV4FLASH_API_KEY`。按实际调用方注入环境变量。只提交空值或占位符模板，禁止把密钥写入前端、日志、工单或测试样例。
- 如已推送，在火山方舟撤销泄露的密钥，核查异常用量和账单。仍有调用时，单独配置新密钥并重启使用它的服务。确认旧密钥失效后，在 GitHub 的 Secret scanning 中以 Revoked 关闭对应告警。删除当前文件或分支后，历史提交和已有副本仍可能含有旧值。

## 从失败位置排查

1. **静态检查**。Python 3.12、Ruff 0.17.7。执行 `python -m scripts.check_docs` 验证仓库内文档引用、[现行模块导航](README.md)和[历史索引](archive/README.md)，再执行 `make lint`、`bash -n scripts/deploy_remote.sh` 和 `go run github.com/rhysd/actionlint/cmd/actionlint@v1.7.9 -shellcheck=""`。Go 使用 1.25。前端在 Node.js 22 执行 `npm ci --legacy-peer-deps`、`npm run lint` 和 `npm run build`。
2. **测试**。[CI 主套件](../.github/workflows/ci.yml)跳过 `test_b_full_acceptance.py` 和 `test_c_acceptance_verification.py`。[专项验收](../.github/workflows/acceptance.yml) 单独运行这两个文件，并检查报票与追问、分席记忆、试算与截断、角色级策略送达、换边评估和断点恢复。两套流水线都使用模拟模型，云模型对战单独运行。JUnit 文件分别保留 7 天和 14 天。核对 skipped 及原因，空缺数据不能作为模型质量通过的证据。
3. **恢复**。CI 在专用 PostgreSQL 16 实例运行 `python -m scripts.reliability_smoke`。仅对本机可创建临时库的测试实例设置 `RELIABILITY_DATABASE_URL`。脚本创建和清理独立数据库，验证并发、进程接管、顺序快照和 ACK 丢失。消息确认在这一项中模拟。
4. **容器集成**。先检查 [Codespaces](../DEPLOY.md#github-codespaces) 配置、脚本语法及合并后的 Compose 文件，无需创建云端开发空间。使用 Ubuntu 24.04，升级 runner 前先核实当前锁定的 Playwright 对 Chromium 的系统支持。构建两份带 revision 标签的镜像。独立项目 wolfci 启动 PostgreSQL、Redis、Nginx、前端、两个 API、两个 Match Worker 和一个 Analysis Worker。模型固定为 fake。通过 `scripts.compose_smoke --recreate-ci` 完成一局并强制重建应用容器。保留数据卷，核对同一访客、快照、游标和逐条评分，另一个访客仍须收到 404。仅在专用 CI 项目运行此参数。Chromium 延迟提交发言，确认等待回执时不会把旧输入框当成下一轮。另验证入座、旁观、断网重载、丢失确认和导出，还会丢弃一帧增量消息，检查客户端能从上一条已应用的游标恢复。失败先看步骤与容器状态，结束自动清理容器。Kafka 和 Grafana 通过[单独演练](../DEPLOY.md#无密钥演练)核验。
5. **镜像交接**。推送或手动触发的集成任务用 docker save 导出已通过测试的两个镜像及 ID，保留 2 天。[发布任务](../.github/workflows/release.yml)按本次运行的 artifact ID 下载、导入、比对两个镜像 ID 和 revision，构建与导入都固定在 Ubuntu 24.04，避免不同存储驱动对镜像 ID 定义不一致。仅推送且校验全部吻合后才登录 GHCR。过期后重跑整条 CI。镜像是 Linux runner 的原生架构，未做多架构发布。

在本机按部署指南启动演练项目后，可以单独重放浏览器检查。仅对独立模拟环境执行。

```bash
cd frontend
npm ci --legacy-peer-deps
npx playwright install chromium
export WEB=http://127.0.0.1:18080 EXERCISE=fake
node scripts/quick-smoke.mjs
node scripts/offline-smoke.mjs
node scripts/model-smoke.mjs
node scripts/long-review.mjs
```

长复盘测试通过浏览器虚拟时钟模拟七分钟的分析任务，检查仍能自动完成且停止轮询。实际耗时取决于分析进程与模型。

## 在线单机版

[交互架构图](https://wxhfy.github.io/AIwerewolf/architecture/)由[单文件源码](architecture/system-architecture.html)复制到 `dist/architecture/index.html`。和演示视频一样，它在生成游戏资源摘要后加入发布目录。只更新图解不会改变游戏离线版本。运行 [Pages 浏览器测试](../frontend/site/architecture-smoke.mjs)时会核对禁用脚本后的首屏总图、深链接、故障表、源码文件、手机布局和离线清单。修改图时让单文件内的两张图分别与 [README 分层图](assets/system-layers.svg) 和 [数据流图](assets/system-overview.svg) 保持一致，测试会逐字核对。

[在线游玩](https://wxhfy.github.io/AIwerewolf/) · [七人选段](https://wxhfy.github.io/AIwerewolf/#/demo/replay) · [流水线](../.github/workflows/ci.yml)

- 仓库设置的 Pages 来源为 GitHub Actions。只有 main 推送能使用 github-pages 环境发布，PR、手动 CI 和版本标签只检查站点。镜像上传和 Pages 发布互相独立。更新失败时先看对应任务，已发布站点继续服务。回退可通过回退变更再推送 main 走同一流程。
- 页面复用大厅和牌桌，构建时替换网络适配器。[Worker](../frontend/site/worker.js) 运行 [JavaScript 快速桌](../frontend/site/quick/game.js)。浏览器无需 Python 环境。构建限制压缩前的 Worker 体积不超过 48 KiB。无外部模型调用、跨设备同步、实时模型房、后台评分或服务器授权能力。
- [实机演示](https://wxhfy.github.io/AIwerewolf/demo/)将[入座与历史回放](assets/moon-village.mp4)和[夜谈与追问](assets/council.mp4)单独复制到 `dist/demo/`。构建时先生成游戏离线清单，再复制视频和播放器。播放器按需加载，打开游戏不会下载视频。换片时同步检查 README 封面、章节时间、字幕和片尾分数。
- [最后一枚警徽](https://wxhfy.github.io/AIwerewolf/demo/branches/)把[固定十人局](../frontend/site/demo/branches.js)、规则和图片内联到独立页面，打开后可离线操作，不读取玩家存档。构建时放在离线清单外，游戏大厅不会预加载。变更第六版策略后，用[样例回归](../frontend/site/branches-smoke.mjs)核对发言、传徽顺序和最终改票。
- 浏览器用 IndexedDB 保存访客编号、随机种子、策略版本、操作和牌桌快照，保留最近创建的 20 局。跨标签写入时再次比对版本，重复指令不重复推进。旧事件无法复现时保留已有记录。对局簿索引使用本地存储，笔记、播放位置、未确认动作和草稿按标签页保存。同一浏览器配置文件会共享存档，清站点数据或退出隐私会话可能丢失。单机数据由玩家控制，不用于可信排名或训练。
- [进村画面](../frontend/site/index.html)先内联追狼灯阵，再内联大厅和牌桌样式，主脚本与规则并行加载。进度条统计小游戏、样式、大厅、规则四项就绪信号。大厅挂载后即可看图鉴、解谜、选座，正在点灯的玩家可以继续玩。规则未就绪时确认入座或旁观会进入可取消的等待，取消不创建存档。慢网等待与对局执行分别计时，加载中断可重试。
- [差分测试](../frontend/site/quick/parity.py)将同一局的种子、阵容、策略版本、玩家选择和发言分别交给 [Python QuickTable](../backend/application/matches/quick.py) 和按正式 Worker 压缩配置打包的浏览器实现。每次选择前和终局都核对快照，额外比对存档事件字段顺序。默认覆盖四种人数、旁观、随机身份、指定身份和十个策略版本。第三版加入问票，第四版让好人警长与守卫核对发言和翻牌证据。第五版加入人物性格、狼队密议和多轮追问。第六版增加票前对质与查杀迟报回应，第七版加入狼队发金水，第八版识别完整报验。第九版让八、九人局的自动狼队独立抽取金水战术及参与者。第十版支持当面反问报验人，保留旧版本的回答和原有存档。[同牌对照](game/quick-table.md#同一副牌怎样比较)按阵营和座位分别检查胜负。[票前实玩用例](../frontend/site/hearing-smoke.mjs)固定同一发牌，对照引用与跳过后的放逐票，并验证断网恢复与开票前保密。[实玩用例](../frontend/site/roleplay-smoke.mjs)验证密议刷新、白天兑现战术、追问改口和开票对照。[首日对照](../frontend/site/quick/debate-check.mjs)固定九人村民局种子 0 到 99，分别检查问票回应，以及只改变质疑或力保时其余席位的投票和首日放逐结果。[离线实玩](../frontend/site/debate-smoke.mjs)检查断网刷新、草稿和回听。改规则可用 `python -I -S site/quick/parity.py --seeds 0:32` 扩大样本。失败时根据首个差异和输入修正，避免覆盖已有存档。
- Pages 校验在独立的 Python 标准库环境运行，普通桌不加载模型客户端。终局时用 [Track B 回放器](../backend/eval/game_replay.py)枚举每天决定结果的轮次中所有合法改票，再用 [牌桌试算](../frontend/components/table/ballotReplay.ts)逐项核对可选目标、票权合计、出局、加赛、再次平票与白痴翻牌。还从有合法替代票的决定轮各取一例，优先选会触发加赛的改动，比较原投和改投两路直到终局的每条公开事件及胜方。仅测试进程读取这些对照数据。
- 静态包只带快速桌 12 张座位头像和历史选段 7 张人物小像。[图片构建](../frontend/site/art.mjs)生成 40 像素预览和 288 像素头像，标题与场景也附带预览。规则就绪后加载大厅高清图和菜单字形子集。首次进入大厅时，等首屏画面就绪或最多 5 秒后开始离线安装。
- [构建脚本](../frontend/site/build.mjs)把离线资源分成 `seats.pack`、`cast.pack` 和 `sky.pack` 三组，保留原文件供在线开局。[离线安装](../frontend/site/sw.js)最多同时进行四项下载。首次安装按组低优先级请求，各自校验 SHA-256，拆分后按原路径缓存。某组损坏或不可用时，只补齐该组的文件，其他组可以先完成。若最后一组延迟后失败，空闲的下载位置会重新参与补传，仍共用四项并发上限。支持 `AbortSignal.timeout` 的浏览器给整包 120 秒，单文件 45 秒，单文件失败后重试一次，限时 90 秒。升级或刷新恢复同版未完成的安装时，优先复用逐项校验通过的文件。[缓存测试](../frontend/site/cache-smoke.mjs)覆盖单包延迟、等长损坏、旧缓存混入过期文件和离线重开。
- 进度显示已经保存的文件数。游戏菜单可用后可以先开局，大厅出现「已可离线游玩」后支持断网重开。升级时先关闭旧标签页再打开，避免进行中的对局更换规则。若浏览器收回存储，请联网重载。
- 自行部署到子目录时保留末尾斜杠，启用 HTTPS 或本机回环地址。生产后端仍按下节单独配置。

在根目录准备 Python 3.12、Node.js 22，再运行下列命令。静态产物只有 `frontend/site/dist/`。本地验证使用和 GitHub Pages 一样的子路径。

```bash
cd frontend
npm ci --legacy-peer-deps
npm ci --prefix site
python -I -S site/quick/parity.py
npm run build --prefix site
npx playwright install chromium
webroot=$(mktemp -d)
mkdir "$webroot/AIwerewolf"
cp -R site/dist/. "$webroot/AIwerewolf/"
python site/serve.py "$webroot" &
server=$!
export WEB=http://127.0.0.1:18789/AIwerewolf/ WEB_TIMEOUT_MS=90000
curl -fsS --retry 5 --retry-connrefused "$WEB" -o /dev/null
npm test --prefix site
node scripts/replay-perf.mjs
node scripts/quick-smoke.mjs
kill "$server"
```

[本地测试服务器](../frontend/site/serve.py)只监听回环地址，允许浏览器同时请求引擎、页面和离线资源。静态站测试覆盖慢网、禁用 HTTP 缓存后离线重开与检查首屏无 Python 请求、断网重试、跨访客隔离、昼夜切换、减弱动画、窄屏评分排版与离线解谜。回放测试记录逐步播放与切速的中位耗时、P95，并检查切速时是否重复解析历史消息。不同机器的毫秒数只用于同环境对比。

## 配置部署

- 容器包名为 `ghcr.io/<owner>/aiwerewolf-backend` 和 `ghcr.io/<owner>/aiwerewolf-frontend`，标签为 `sha-<40 位小写提交号>`。版本推送还会写入版本标签。主流程不更新 latest。发布两个包分两次完成，部署前检查两个包和同次集成结果。标签能被覆盖，需要强制不可变时应按 registry digest 制定额外的发布策略。
- 配置 production 环境和审批规则。变量 `DEPLOY_PATH` 指向远端已准备好的目录。Secret 为 `DEPLOY_HOST`、`DEPLOY_USER`、`DEPLOY_SSH_KEY`、`DEPLOY_KNOWN_HOSTS`。最后一项必须填写从可信渠道核实、与主机名匹配的完整 known_hosts 记录。Actions 的 GITHUB_TOKEN 需有对应包读取权。部署用户应能使用系统安装的 Docker Compose 插件。
- 先备份数据库。目标目录须有匹配版本的 Compose 文件、Nginx 配置与受控环境配置，基础依赖镜像须已就绪。工作流不更新远端文件，不管理 Kafka、日志栈或跨机编排。不要把 exercise 配置用于生产。
- 在 [部署工作流](../.github/workflows/deploy.yml) 选择 main，填入完整 SHA 标签。[远端脚本](../scripts/deploy_remote.sh) 临时登录，拉取应用镜像，核对两者 revision，禁止启动时重建或重新拉取镜像，等待迁移和容器就绪，然后通过实际映射端口检查 ready。临时登录目录在脚本退出时清理。
- 失败时先核实迁移结果和运行中各实例版本。检查[迁移与回滚](architecture/operations.md#迁移与回滚)，确认数据库兼容后才能选用先前通过的 SHA。部署失败不会自动回滚数据。健康检查也不能代替一局完整验收。
