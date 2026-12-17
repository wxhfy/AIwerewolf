# 月隐村交付范围与验收

这份矩阵列出当前版本需要验证的行为和回归入口。实际通过情况以对应提交的测试记录为准。入口差异见[产品说明](prd.md)，规则与玩法见[快速桌指南](quick-table.md)。

## 先按入口验收

| 场景 | 操作与成功信号 | 不能发生的情况 | 回归入口 |
| --- | --- | --- | --- |
| 单机规则兼容 | 同一种子、策略版本和已确认操作下，每步核对可见身份、选项顺序、事件与胜负 | 只比最后赢家，或升级时覆盖无法重演的存档 | [逐步核对](../../frontend/site/quick/parity.py) · [对照结果](../../frontend/site/quick/parity.mjs) |
| 单机首次加载 | 冷启动可玩追狼灯阵，未互动时自动进村，已互动可继续。提前入座可取消。等离线安装完成后断网刷新、查验和新开局 | 大厅高清素材抢占规则请求、规则就绪即宣称可离线、缓存演示视频 | [灯阵](../../frontend/site/entry-smoke.mjs) · [素材](../../frontend/site/art-smoke.mjs) · [慢网](../../frontend/site/slow-start.mjs) · [离线](../../frontend/site/cache-smoke.mjs) |
| 单机存档 | 同一访客在两个标签页提交不同查验目标，先确认的结果保留。刷新可读，另一个浏览器打不开该局 | 后提交的动作覆盖原结果，或单机玩法调用后端 API | [单机流程](../../frontend/site/smoke.mjs) |
| 画面与过场 | 桌面九人横排，手机分行。昼夜镜头不同，整桌底色与文字随之切换。可跳过、用 Esc 退出或开启减弱动态效果 | 动画阻塞行动、身份由画像泄露、票数或评分挤出席位 | [昼夜与窄屏](../../frontend/site/phase-smoke.mjs) · [快速桌](../../frontend/scripts/quick-smoke.mjs) |
| 历史展示 | 七人选段支持逐步、按章节和直达终局。第三夜试选、回退、跳过均不改变终局七席重算分。演示视频使用另一局历史录像 | 提前露出身份、后续原话或枪击结果，将练习选择写回对局 | [真实事件摘录](../../frontend/lib/demoReplayData.ts) · [章节与选择验收](../../frontend/site/phase-smoke.mjs) |
| 大厅附加互动 | 离线仍可操作，在同一大厅关闭弹窗后可继续，普通入座与旁观可正常使用 | 需要额外网络请求或必须完成互动才能开局 | 单机版测试集，见下方命令 |
| 快速桌行动 | 8、9、10、12 人配置与[人数表](quick-table.md#选哪张桌)一致。九人预言家只见自己的身份，确认后只有一条本人查验记录。旁观可见全员身份 | 伪造身份、提交未提供的目标、看到不属于自己的私人信息 | [快速桌规则](../../tests/test_quick_table.py) · [可见信息](../../tests/test_table_projection.py) |
| 性格与夜谈 | 同一人物跨身份保留性格，不同人物面对相同质疑的反击、记仇权重不同。狼队可先密议再投票，活着的队友按约悍跳或掩护 | 身份由性格泄露、指派敌方、密议等于提交夜袭、普通玩家获得私聊、重试重复执行 | [行为与权限](../../tests/test_table_roleplay.py) · [断网完整实玩](../../frontend/site/roleplay-smoke.mjs) |
| 模型决策参考 | 已确认的当夜队友投票可供下一位活狼参考，公开追问可核对自己前一次发言 | 私聊出现在公开对话、跨夜带入提议、把模型建议当成已执行 | [模型输入与隔离](../../tests/test_public_discussion.py) |
| 当面对质 | 每天自由发言时可首问一次、再追问两次，可换人，提问者保留最后发言。断网刷新保留草稿。改投可被追问，终局能回到原话 | 重试生成第二次问答、提前公开他人线索、把加赛当作改票、提前显示票型 | [指令与视角](../../tests/test_table_debate.py) · [离线实玩](../../frontend/site/debate-smoke.mjs) · [首日对照](../../frontend/site/quick/debate-check.mjs) |
| 票型与回放 | 验证警长 1.5 票、放逐加赛、白痴翻牌、白狼王打断。结算后从点名发言和计票跳回原处，核对当时的人数和票数 | 把 12 号当成 2 号，回看前一轮却带出后续投票，或切换倍速重复解析全部点名记录 | [引擎](../../tests/test_engine.py) · [长局回放](../../frontend/scripts/replay-perf.mjs) |
| 自托管断网 | 在生产构建中断网刷新已缓存的牌桌，保留草稿。模拟 429 和回执丢失，重连后动作只生效一次 | 待确认动作被当作已落库，重复发言或查验结果重复出现 | [离线与重试](../../frontend/scripts/offline-smoke.mjs) |
| 模型房与恢复 | 7–12 名 AI 参赛。准备名单后确认开局。丢弃一帧再重连，画面应与完整快照一致。暂停播放后后端仍可推进 | 缺帧后拼错时间线，投票尚未收齐就公布部分结果 | [模型局](../../frontend/scripts/model-smoke.mjs) · [事件流](../../tests/test_stream_frames.py) · [投票调度](../../tests/test_vote_scheduling.py) |
| 房间与访客 | 原访客可读，其他访客读房间、事件流、分析、报告和导出均得到 404。本机绑定只能领取一次 | 复制链接转移归属，旧房自动归给首位访客 | [跨访客](../../tests/test_player_isolation.py) · [本机绑定](../../tests/test_local_room.py) |
| 模型终局与评分 | 对照终局、复盘状态接口和 HTML 报告的席位、姓名、分数。模拟局明确提示仅供演练，学习状态为 `blocked` | 把等待分析当成 0 分，把模拟局建议带入真实对局 | [模型局](../../frontend/scripts/model-smoke.mjs) · [报告显示](../../tests/test_review_display.py) · [经验准入](../../tests/test_track_c_recall.py) |

## 快速桌接口核对

只适用于自托管。使用同一个客户端保留浏览器 Cookie。实现见 [HTTP 路由](../../backend/interfaces/http/tables.py)和[对局服务](../../backend/application/matches/table_service.py)。

1. `POST /api/v1/tables` 传入 `mode`（`play` 或 `watch`）、`count` 和可选的 `role`。成功返回 201 和 `id`。服务端决定种子。九人局指定守卫应返回 422。
2. `GET /api/v1/tables/{id}/stream` 返回一次有限的 SSE 快照，事件类型为 `table`。读取 `revision`、可见事件和 `prompt.options`。首个版本为 0，事件序号从 1 连续递增。未获授权的客户端得到 404。
3. `POST /api/v1/tables/{id}/moves` 使用刚取得的 `revision`、选项 ID 作为 `option`，发言时另传 `speech`。发言选项中有 `ask:3` 时，可用它向 3 号问票，无需传发言。一次提交写入公开提问和带 `pledge` 座号的回答，下一步仍为 `TALK`。V5 支持带非空发言的 `press:3` 首问或追问。问题带 `addressed`，初次回复有 `pledge`，后续回复有 `retort`，均为座号。狼队的 `plot:2`、`bluff:6:3` 或 `cover:1` 产生私有 `whisper`，直到单独提交 `attack:2` 才投票。只使用当前快照提供的选项。成功返回版本，再读取快照。非法动作返回 422。同一版本同一动作可重试，返回当前版本。不同动作冲突返回 409。
4. 对比操作前后的事件前缀。若规则变化导致旧历史无法一致重放，应拒绝覆盖并保留旧记录。Pages 在本机执行同类检查，冲突由页面提示，未发出上述 HTTP 请求。

## 执行回归

先按[项目首页](../../README.md)准备 Python 和前端依赖。在仓库根目录执行快速桌、角色和玩家隔离回归。使用测试临时库，勿指向正在游玩的存档。

```bash
env -u AIWEREWOLF_SQLITE_PATH .venv/bin/python -m pytest \
  tests/test_role_registry.py tests/test_engine.py tests/test_quick_table.py \
  tests/test_table_roleplay.py tests/test_public_discussion.py tests/test_table_debate.py tests/test_table_projection.py tests/test_player_isolation.py tests/test_local_room.py \
  tests/test_stream_frames.py tests/test_vote_scheduling.py tests/test_review_display.py
```

以下浏览器命令从 `frontend/` 执行。先安装 Chromium。静态版使用已构建并提供 HTTP 访问的 Pages 目录，构建与服务路径见 [CI 工作流](../../.github/workflows/ci.yml)。自托管命令使用[无密钥演练](../../DEPLOY.md#无密钥演练)的独立实例。测试会创建对局，切勿指向线上服务。

```bash
npx playwright install chromium

# 本机静态版，先按工作流安装 site 依赖并启动本地静态站点
WEB=http://127.0.0.1:18789/AIwerewolf/ npm test --prefix site
WEB=http://127.0.0.1:18789/AIwerewolf/ node scripts/replay-perf.mjs

# 本机容器演练，使用生产构建和模拟模型
WEB=http://127.0.0.1:18080 node scripts/quick-smoke.mjs
WEB=http://127.0.0.1:18080 node scripts/offline-smoke.mjs
WEB=http://127.0.0.1:18080 EXERCISE=fake node scripts/model-smoke.mjs
```

## 验收边界

- 存档、重试和回放测试不覆盖多真人联机、匿名跨设备找回或永久存储。自托管断网检查不保证后台会停下。
- 历史选段、模拟局和少量固定种子不能证明真实模型的推理质量、角色平衡或长期胜率。回放耗时只统计脚本定义的 React 更新区间。
- 评分依据与跨局经验准入见[算法说明](../architecture/track-b-c.md)。持久化、任务恢复、事件投递和服务健康检查见[运维手册](../architecture/operations.md)。本机演练不能替代跨机容灾和容量验证。
