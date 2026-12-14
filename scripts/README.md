# 月隐村脚本导航

日常启动见[项目首页](../README.md)。这里保留容器、CI、应用和验收用例直接调用的入口。其余工具按用途分目录，以下命令从仓库根目录运行。

## 常用入口

| 任务 | 入口 | 注意事项 |
| --- | --- | --- |
| 查看本地历史局 | `python -m scripts.view_local_room --help` | 首次绑定和再次打开使用同一浏览器 |
| 本机单局 | `python -m scripts.siliconflow_match --help` | 实际开局涉及外部模型，请先核对账户价格 |
| 检查存档评分 | `python scripts/audit_decisions.py --help` | 只读 SQLite，核对执行事件、票权和评分 |
| 容器联调 | `python -m scripts.compose_smoke --help` | 仅用于[隔离演练](../DEPLOY.md)，会创建一局 |
| 并发与恢复 | [reliability_smoke.py](reliability_smoke.py) | 在专用 PostgreSQL 测试实例执行，见[验收说明](../docs/CI_CD.md) |
| 镜像启动和部署 | [docker-entrypoint.sh](docker-entrypoint.sh) · [deploy_remote.sh](deploy_remote.sh) | 由容器或部署工作流调用 |

## 离线研究工具

| 目录 | 用途 | 从哪里开始 |
| --- | --- | --- |
| [evaluation](evaluation/) | 抽取决策机会、标注、重算、检查评分链路 | `python scripts/evaluation/run_pipeline.py --list` 列出九个阶段 |
| [experiments](experiments/) | 对局实验、角色统计、消融、策略对照 | `python scripts/experiments/run_game_experiment.py --help` |
| [reports](reports/) | 汇总对局、排行榜、复盘和静态页面 | [汇总输入和输出](reports/leaderboard_common.py) |
| [retrieval](retrieval/) | 检索、重排和命中分析 | [检索评估](retrieval/eval_retrieval.py) |
| [strategy](strategy/) | 策略采集、翻译、补充、知识库管理 | `python scripts/strategy/manage_knowledge.py --help` |
| [training](training/) | 历史向量模型微调实验 | 先核对脚本内的本地模型路径、GPU 和输出位置 |
| [legacy](legacy/) | 已替代的晋升工具、旧版基准、一次性修复和演示材料 | 仅用于复现历史流程。当前策略维护入口为 [promote.py](promote.py) |

## 更新旧命令

例如，评分流程入口 `run_pipeline.py` 现位于 `scripts/evaluation/run_pipeline.py`。文件名和数据目录沿用原有约定。找不到旧工具时可运行 `find scripts -name run_pipeline.py`，替换最后的文件名即可。

部分研究脚本会访问外部服务、生成训练材料或改写本机数据。先核对所需数据和输出路径。部分历史实验依赖未随仓库发布的模型、样本或脚本，详情见[评分与经验回流](../docs/architecture/track-b-c.md)。日常验收从上方常用入口开始，无需运行全部历史工具。
