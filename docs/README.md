# 月隐村系统设计与文档

[![三种牌桌如何运行、确认和恢复进度](assets/system-layers.svg)](architecture/README.md)

浏览器单机桌将动作保存在本机。自托管快速桌由 API 按版本确认，模型房则由后台任务持续推进。模型只能提出行动，规则引擎决定结果。下局能否参考上一局的建议，还要经过独立审核。

[各层实现与故障处理](architecture/README.md) · [交互总图](https://wxhfy.github.io/AIwerewolf/architecture/) · [用一张票核对事件](architecture/walkthrough.md)

第一次来可以[直接入座](https://wxhfy.github.io/AIwerewolf/)，也可以先看[两局实机选段](https://wxhfy.github.io/AIwerewolf/demo/)。本页按当前代码组织，线上版本以 [Actions](https://github.com/wxhfy/AIwerewolf/actions) 中最近一次成功的 Pages 部署为准。

[模型房自主决策](agents/AUTONOMOUS_DECISIONS.md)说明哪些选择由玩家决定，以及如何验证模型没有被程序改票。

## 先选运行环境

| 想验证什么 | 入口 | 能看到的结果 |
| --- | --- | --- |
| 玩、看、断网续局 | [Pages](CI_CD.md#在线单机版) | 本地策略和本机存档。七人选段展示按历史事件重算的席位分 |
| 无密钥跑完后台 | [Codespaces](../DEPLOY.md#github-codespaces) | 私有环境内新建模拟模型局，终局和报告可核对同一席位 |
| 演练故障和观测消息 | [本机容器](../DEPLOY.md#无密钥演练) | 多进程、数据库、Redis、Kafka、Grafana |
| 评估真实模型 | [自托管配置](../DEPLOY.md#基础栈与真实模型) | 另配推理服务。逐局检查调用、执行证据、评分覆盖和学习资格 |

## 跟着一局读代码

- [交互架构图](https://wxhfy.github.io/AIwerewolf/architecture/)首屏展示系统全貌，向下可读六条流程与故障处理。每一步可打开实现，也可[下载单文件](architecture/system-architecture.html)离线看图。
- [从一次追问到正式计票](architecture/walkthrough.md)用固定种子重现 5 号改变投票意向的过程，逐步对照 Python 和 JavaScript。
- [数据表与提交边界](architecture/storage.md)按一局的 ID 找到决策、快照、报告和发件箱，判断中断后哪些结果已经保存。

## 各模块的现行说明

| 模块 | 从这里读 | 要核对的问题 |
| --- | --- | --- |
| 玩法与角色 | [玩家指南](game/quick-table.md) · [角色扩展](../backend/engine/roles/README.md) | 哪些角色能抽到，谁能看到夜间行动 |
| 前端与产品 | [前端实现与排查](../frontend/README.md) · [产品范围](game/prd.md) · [验收矩阵](game/REQUIREMENTS.md) | 横排牌桌、窄屏、昼夜、暂停、回看、断线和不同访客 |
| 服务端 | [系统架构](architecture/README.md) · [接口和持久化](architecture/BACKEND_SKELETON.md) | 命令何时生效，状态归谁，事件从哪里续传 |
| Agent | [运行流程](agents/AGENT_HARNESS_V2.md) · [记忆](agents/COGNITIVE_MEMORY.md) · [角色策略](agents/WEREWOLF_STRATEGY.md) | 模型当时能看见什么，如何得到合法动作 |
| 模型接入 | [模型适配](agents/MODEL_NEUTRAL_AGENT.md) · [兼容性验证](agents/MODEL_COMPATIBILITY_EVAL.md) | 客户端能力、时限与真实调用证据 |
| 项目验收 | [四项评分准则](architecture/rubric.md) | 评审权重、失误定位、实验方法和证据边界 |
| 评分与学习 | [Track B/C](architecture/track-b-c.md) | 区分席位分、决策分、报告质量、候选经验与实际采用 |
| 运维 | [部署手册](../DEPLOY.md) · [故障处理](architecture/operations.md) · [脚本目录](../scripts/README.md) | 如何识别超时、旧版本、重试、接管和投递失败 |
| 协作与交付 | [协作分工](architecture/COLLABORATION.md) · [CI/CD](CI_CD.md) · [变更记录](../CHANGELOG.md) | 核对测试范围、镜像和对应提交的发布状态 |

## 更新约定

修改行为时，在上表对应的说明里更新事实、限制和验证方法。其他页面只保留简述和链接。版本变化记入变更记录，旧实验与已退出使用的方案放入[历史索引](archive/README.md)。在 `docs/` 下新增现行文档时，将入口补到本页。归档文档需在开头注明「历史材料」，并在历史索引中指向现行说明。在仓库根目录运行 `python -m scripts.check_docs` 检查相对链接、标题锚点、导航入口和归档标识。命令是否可用、运行结果是否符合预期仍需相应环境实测。
