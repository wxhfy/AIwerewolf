# 月隐村前端

[文档导航](../docs/README.md) · [本机启动](../README.md#在本机启动服务) · [产品范围](../docs/game/prd.md) · [玩法验收](../docs/game/REQUIREMENTS.md)

修改牌桌前，先分清页面使用哪个数据源。自托管版运行 Next.js，Pages 使用静态构建，二者共享大厅与牌桌组件。服务版连接非默认 API 地址时，构建和启动都要设置相同的 `BACKEND_ORIGIN`，见 [Next.js 重写规则](next.config.js)。

## 从页面找代码

| 用户入口 | 数据和操作 | 维护入口 |
| --- | --- | --- |
| 首页入座、旁观 | [大厅](app/page.tsx)选择人数和身份，快速桌推进到下一个选择点。牌桌根据已收到的事件播放 | [快速桌状态](components/table/useTable.ts) · [操作面板](components/table/TurnActions.tsx) · [播放控制](components/table/usePlayback.ts) |
| 自托管模型房 | [建房](app/arena/page.tsx)后，由服务端推进。[观战页](app/room/%5Bid%5D/play/page.tsx)接收已提交快照 | [直播](hooks/useRoomStream.ts) · [共用牌桌](components/table/MatchBoard.tsx) |
| 模型局终局与复盘 | [终局面板](components/review/MatchScores.tsx)按座位显示分数。[完整报告](app/games/%5Bid%5D/report/page.tsx)可按得分排名 | [报告状态](hooks/useReviewStatus.ts) · [评分口径](../docs/architecture/track-b-c.md) |
| 七人历史选段 | [固定回放](app/demo/replay/page.tsx)只播放[收录的历史记录](lib/demoReplayData.ts)。不可用选段推算整局票数 | [静态路由](site/entry.jsx) · [视频章节](site/demo/) |

## 刷新、断线和切换访客

- **服务版快速桌**通过 [HTTP](components/table/transport.ts) 发出带版本的操作。回执丢失时可按原版本重试，读取到更新的快照后才清除对应待确认操作和草稿。发送期间旧输入框可能仍在页面上，等待它可用再发下一条。
- **模型观战**区分直播快照序号和画面播放位置。暂停不停止 Worker。增量缺少前一帧时，从最后已应用的游标重连并读取完整快照。看到终局时分析可能仍在运行，页面会逐步拉长查询间隔。达到查询上限后可点「重新读取」。
- **服务版身份**由 [访客接口](lib/viewer.ts) 确认。复制 URL 到另一浏览器不会授予读取权限。同一配置文件下的标签可能共用访客身份。若需要测试另一位访客，应使用独立浏览器上下文。
- **Pages** 在[构建时](site/build.mjs)切换为[本机存档](site/store.js)和[规则 Worker](site/worker.js)。[离线缓存](site/sw.js)保存静态资源，对局数据由 IndexedDB 保存。缓存未完成时不能保证断网刷新成功。单机局不产生服务端评分。

## 进村与牌桌动效

- [图片构建](site/art.mjs)用 Sharp 从原图生成预览，标题、场景和头像随页面样式即可显示。原图按既有布局覆盖小图。新增人物或场景时同步核对[慢网测试](site/art-smoke.mjs)，避免用角色身份选择头像。
- [静态入口](site/index.html)由构建脚本内联[点灯与进度](site/arrival.js)和[首屏样式](site/arrival.css)。首个 Worker 交给 [store](site/store.js) 接管，用户取消等待只撤销本次排队。静态资源离线缓存另行计数。服务版继续由 API 开局。
- [角色图鉴](components/table/RoleBook.tsx)和[村口推理](components/table/VillageCases.tsx)都可独立使用。图鉴从现有身份和人数配置选择，谜题答案由浏览器测试独立穷举核验。
- [逐字发言](components/table/Speech.tsx)使用高亮范围隐藏未读部分，音效由 [Web Audio](components/table/sound.ts) 合成。发言、等待和转场的视觉变化不写入对局状态。测试包含慢网、断开重试、键盘、减少动态效果和静音。

## 核对一次界面改动

1. [人物小像](components/table/Portrait.tsx)按公开人物展示。进桌后检查未公开席位、横排布局、[笔记](components/table/Journal.tsx)和窄屏票型。对照[玩家指南](../docs/game/quick-table.md)核对当前身份能看到什么。
2. [全局过场](components/table/Scene.tsx)和[镜头样式](components/table/scene.css)控制转场。分别检查整桌夜色、晨光、跳过动画、跨章节切换和系统减少动态效果。历史选段要单独检查。
3. 在[独立模拟环境](../docs/CI_CD.md#从失败位置排查)走完入座、断网重连和终局。核分时按同一局的席位找到玩家 ID，再比对复盘榜单和个人详情。「玩家 1」代表一号位，排名第一可能是另一席。
4. 按[静态版验证步骤](../docs/CI_CD.md#在线单机版)从项目子路径打开站点，等离线就绪后断网刷新，再开一局。不要用开发服务器替代离线验证。
