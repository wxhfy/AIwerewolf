# 月隐村文档导航

| 想做的事 | 从哪里开始 | 如何确认 |
| --- | --- | --- |
| 入座或旁观 | [项目首页](../README.md) · [快速桌](game/quick-table.md) | 走到第一夜，记下一条线索后刷新 |
| 理解设计 | [产品说明](game/prd.md) · [验收矩阵](game/REQUIREMENTS.md) | 分别用玩家、观众和另一访客观察同一局 |
| 本机跑通模型房 | [部署指南](../DEPLOY.md) | 先完成无密钥演练，再选择真实供应商 |
| 改前后端 | [架构](architecture/README.md) · [交互图](architecture/system-architecture.html) · [接口与状态](architecture/BACKEND_SKELETON.md) | 从页面动作找到对应的确认点和测试 |
| 检查 Agent | [决策与学习](architecture/track-b-c.md) · [记忆](agents/COGNITIVE_MEMORY.md) · [Harness](agents/AGENT_HARNESS_V2.md) | 区分当时可见信息、最终执行动作、报告审批和策略来源 |
| 故障定位 | [运维手册](architecture/operations.md) | 查对局 ID、队列、租约、重试与投递 |
| 合并与交付 | [CI/CD](CI_CD.md) · [协作边界](architecture/COLLABORATION.md) · [更新记录](../CHANGELOG.md) | 对应 SHA 的验收、镜像 ID 和部署结果分开查看 |

## 按目录查找

- [game](game/) 汇总玩法、产品约定与验收矩阵。
- [architecture](architecture/) 保留系统边界、接口、恢复流程和 Track B/C 实现。
- [agents](agents/) 汇总模型、角色记忆、策略和兼容性设计。
- [archive](archive/) 保留早期规划和实验记录。当前上线步骤以 [CI/CD](CI_CD.md) 为准。
- [脚本目录](../scripts/README.md) 区分常用命令和离线研究。早期 Track B 报告需本地生成，未随源码发布。

## 研究与历史材料

[模型中立设计](agents/MODEL_NEUTRAL_AGENT.md)、[策略笔记](agents/WEREWOLF_STRATEGY.md)、[模型兼容评测](agents/MODEL_COMPATIBILITY_EVAL.md)记录各自专题。[早期系统设计](archive/SYSTEM_AND_AGENT_DESIGN.md)、[生产规划](archive/PRODUCTION_PLAN.md)、[工程基线](archive/上线工程基线.md)、[模型验收目标](archive/ENGINEERING_GATES.md)、[2026 年 9 月模型验证](archive/MODEL_VALIDATION_2026-09-20.md)、[GLM 验证记录](archive/MODEL_VALIDATION_GLM.md)保留原始背景。涉及当前实现或测试状态，以本版代码、上述操作手册和对应运行记录为准。
