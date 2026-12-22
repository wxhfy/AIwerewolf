# 月隐村前端

[文档导航](../docs/README.md) · [本机启动](../README.md#在本机启动服务) · [产品范围](../docs/game/prd.md) · [玩法验收](../docs/game/REQUIREMENTS.md)

修改牌桌前，先分清页面使用哪个数据源。自托管版运行 Next.js，Pages 使用静态构建，二者共享大厅与牌桌组件。服务版连接非默认 API 地址时，构建和启动都要设置相同的 `BACKEND_ORIGIN`，见 [Next.js 重写规则](next.config.js)。

## 从页面找代码

| 用户入口 | 数据和操作 | 维护入口 |
| --- | --- | --- |
| 首页入座、旁观 | [大厅](app/page.tsx)选择人数和身份，快速桌推进到下一个选择点。牌桌根据已收到的事件播放 | [快速桌状态](components/table/useTable.ts) · [操作面板](components/table/TurnActions.tsx) · [播放控制](components/table/usePlayback.ts) |
| 自托管模型房 | [建房](app/arena/page.tsx)后，由服务端推进。[观战页](app/room/%5Bid%5D/play/page.tsx)接收已提交快照 | [直播](hooks/useRoomStream.ts) · [共用牌桌](components/table/MatchBoard.tsx) |
| 模型局终局与复盘 | [终局面板](components/review/MatchScores.tsx)按座位显示分数。[完整报告](app/games/%5Bid%5D/report/page.tsx)可按得分排名 | [报告状态](hooks/useReviewStatus.ts) · [评分口径](../docs/architecture/track-b-c.md) |
| 七人历史选段 | [播放器](app/demo/replay/page.tsx)读取[警徽迷局](lib/demoReplayData.ts)公开事件与终局重算分。第三夜暂停猜枪，回退或跳过均不改写原局 | [静态路由](site/entry.jsx) · [章节测试](site/phase-smoke.mjs) |

## 从数据源到画面

```mermaid
flowchart TB
    Local[Pages 构建别名] --> Store[store.js]
    Store <-->|推演| Worker[规则 Worker]
    Store <-->|存取| IDB[(IndexedDB)]
    Store --> Table[useTable]
    Quick[服务版快速桌] -->|一次一帧| HTTP[transport.ts] --> Table
    Table --> Board[MatchBoard]
    Room[模型房长连接] --> Stream[useRoomStream] --> Board
    Board --> View[按播放位置截取可见事件]
    View --> Log[记事、票型与场景]
    View -->|到达末端| Act[展示当前行动或终局]
```

[静态构建](site/build.mjs)把 `transport` 和 `viewer` 指向 [store.js](site/store.js)。[服务版](components/table/transport.ts)沿用 HTTP。若同一操作仅在 Pages 复现，先查[两套规则的对照](../docs/architecture/walkthrough.md#两个运行时怎样保持一致)，再看画面。模型房的[直播协议](../docs/architecture/BACKEND_SKELETON.md#订阅模型牌桌)另有一套重连机制。

| 进度 | 谁推进 | 回看会怎样 |
| --- | --- | --- |
| `revision` | 快速桌每接受一次玩家操作推进一版，一次可产生多条事件 | 回看不撤销已经提交的票 |
| `seq` | 模型房直播接收端应用一帧后保存的快照序号 | 播放暂停时仍可接收新帧 |
| `cursor` | [播放控制](components/table/usePlayback.ts)按速度、暂停、跳转改变可显示的事件条数 | 可以后退。[牌桌](components/table/MatchBoard.tsx)用 `events.slice(0, cursor)` 重算票型、出局和查验 |

修改[狼队密议](components/table/PackCouncil.tsx)、[发言](components/table/Speech.tsx)或[记事](components/table/Journal.tsx)时，用已收到终局的对局回到首夜，确认没有提前展示未来票型。打字、音效、昼夜切换只更新呈现，不发送玩家动作。

## 可选模型席

只有自托管「入座」在 [能力查询](components/table/transport.ts) 明确返回 `model_opponent=true` 时才展示邀请项。用户勾选后，建桌请求带 `model_opponent: true`。快照中 `model_opponent` 为空或含 `seat`、`decisions`、`fallbacks`。浏览器只展示已确认计数，服务端选择模型并保存决定。Pages 使用本地实现，不发送能力请求。见[服务端配置](../DEPLOY.md#邀请一个模型玩家)与[浏览器契约测试](scripts/mixed-smoke.mjs)。

## 刷新、断线和切换访客

- **服务版快速桌**通过 [HTTP](components/table/transport.ts) 发出带版本的操作。回执丢失时可按原版本重试，读取到更新的快照后才清除对应待确认操作和草稿。发送期间旧输入框可能仍在页面上，等待它可用再发下一条。
- **模型观战**区分直播快照序号和画面播放位置。暂停不停止 Worker。增量缺少前一帧时，从最后已应用的游标重连并读取完整快照。看到终局时分析可能仍在运行，页面会逐步拉长查询间隔。达到查询上限后可点「重新读取」。
- **服务版身份**由 [访客接口](lib/viewer.ts) 确认。复制 URL 到另一浏览器不会授予读取权限。同一配置文件下的标签可能共用访客身份。若需要测试另一位访客，应使用独立浏览器上下文。
- **Pages** 在[构建时](site/build.mjs)切换为[本机存档](site/store.js)和[规则 Worker](site/worker.js)。[离线缓存](site/sw.js)保存静态资源，对局数据由 IndexedDB 保存。缓存未完成时不能保证断网刷新成功。单机局不产生服务端评分。

## 进村与牌桌动效

```mermaid
flowchart TD
    HTML[收到首段 HTML] --> Game[正文显示追狼灯阵]
    Game --> Style[样式就绪]
    HTML -->|预加载| JS[主脚本就绪]
    Style --> App[挂载大厅]
    JS --> App
    HTML --> Worker[启动规则 Worker]
    App --> Start[大厅与规则都可用]
    Worker --> Engine[规则就绪并由主脚本接管]
    JS --> Engine
    Engine --> Start
    Start --> Play[可以开局]
    Start --> Art[大厅高清标题、背景与菜单字形]
    Art -->|首屏就绪或等待满 5 秒| SW[首次后台校验离线清单]
    SW -->|完成安装并接管页面| Ready[可以离线重开]
```

Pages 的 [esbuild 配置](site/build.mjs)把 `react` 和 `react-dom` 映射到 `preact/compat`，中文文案直接按 UTF-8 打包。主脚本 gzip 后限 64 KiB，规则 Worker 未压缩限 48 KiB。两项均由构建时检查。Next.js 服务版继续使用 React。两端共用的弹窗在浏览器绘制前打开，让首个 Escape 可以关闭弹窗。

首段 HTML 同时预加载主脚本并启动规则 Worker。若规则先于正文到达，入口暂存就绪或错误信号，主脚本接管同一个 Worker。用[分段响应测试](site/first-packet.mjs)扣住正文，核对提前就绪、失败重试和首次入座的启动次数。

进度条按点灯、样式、大厅、规则四个信号计数，每项四分之一。主脚本就绪是挂载大厅的前提，不额外占一格。用户提前进入大厅时仍可能在等规则。排查慢网可分别看[入口测试](site/entry-smoke.mjs)、[规则延迟](site/slow-start.mjs)和[离线升级](site/cache-smoke.mjs)。

[规则加载器](site/store.js)收到 Worker 就绪信号后派发 `moon-ready`。大厅挂载前先显示灯阵，规则仍在加载时使用内联预览。高清图和字体不阻塞开局。[静态入口](site/entry.jsx)在首次大厅启动时给画面最多 5 秒的优先加载时间，再注册 Service Worker。已受控的标签页和直达牌桌的访问跳过这段等待。[缓存脚本](site/sw.js)按摘要复用旧资源，等旧页面关闭后才切换版本。进度条到 100% 时离线安装可能仍未完成。

大厅按钮与印章用 [menu.woff2](public/moon/menu.woff2)，牌桌保留完整的 [hand.woff2](public/moon/hand.woff2)。菜单书法文字变化时，从 `frontend/public/moon` 用 FontTools 和 Brotli 重新生成，遵循 [OFL](public/moon/OFL.txt)。

```bash
python -m fontTools.subset hand.woff2 --text="月隐村八人九十二入座旁观开局中" --flavor=woff2 --output-file=menu.woff2
```

- [图片构建](site/art.mjs)用 Sharp 从原图生成预览，标题、场景和头像随页面样式即可显示。原图按既有布局覆盖小图。新增人物或场景时同步核对[慢网测试](site/art-smoke.mjs)，避免用角色身份选择头像。
- [静态入口](site/index.html)由构建脚本内联[追狼灯阵与进度](site/arrival.js)和[首屏样式](site/arrival.css)。首个 Worker 交给 [store](site/store.js) 接管，用户取消等待只撤销本次排队。静态资源离线缓存另行计数。服务版继续由 API 开局。
- [角色图鉴](components/table/RoleBook.tsx)和[村口推理](components/table/VillageCases.tsx)都可独立使用。图鉴从现有身份和人数配置选择。浏览器测试独立穷举三道辨狼谜题的答案。
- [一票翻案](components/table/BallotCases.tsx)提供四道匿名首轮票型题，只在本页上试改一张票。两种题型之间可来回切换，关闭弹窗后重置。题型切换、错解、加赛和警长票见[快速桌验收](scripts/quick-smoke.mjs)。
- [逐字发言](components/table/Speech.tsx)使用高亮范围隐藏未读部分，音效由 [Web Audio](components/table/sound.ts) 合成。发言、等待和转场的视觉变化不写入对局状态。测试包含慢网、断开重试、键盘、减少动态效果和静音。

## 核对一次界面改动

1. [人物小像](components/table/Portrait.tsx)按公开人物展示。进桌后检查未公开席位、横排布局、[笔记](components/table/Journal.tsx)和窄屏票型。对照[玩家指南](../docs/game/quick-table.md)核对当前身份能看到什么。
2. [全局过场](components/table/Scene.tsx)和[镜头样式](components/table/scene.css)控制转场。分别检查整桌夜色、晨光、跳过动画、跨章节切换和系统减少动态效果。历史选段要单独检查。
3. 在[独立模拟环境](../docs/CI_CD.md#从失败位置排查)走完入座、断网重连和终局。核分时按同一局的席位找到玩家 ID，再比对复盘榜单和个人详情。「玩家 1」代表一号位，排名第一可能是另一席。
4. 按[静态版验证步骤](../docs/CI_CD.md#在线单机版)从项目子路径打开站点，等离线就绪后断网刷新，再开一局。不要用开发服务器替代离线验证。
