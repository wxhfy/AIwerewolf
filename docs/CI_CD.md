# GitHub 构建、验收与发布

工作流位于 [.github/workflows](../.github/workflows)。查看 [Actions 运行记录](https://github.com/wxhfy/AIwerewolf/actions) 时先核对分支和提交号。定时验收成功只涵盖验收子集。

| 触发 | 实际执行 | 可写权限 |
| --- | --- | --- |
| 目标为 main 的 PR、手动运行 CI | 静态检查 → 后端测试、PostgreSQL 恢复、前端构建 → 双镜像集成 | 仓库只读 |
| 推送 main 或版本标签 vX.Y.Z | 同一套检查通过后，交接已测试的镜像给 Release Images | 只有发布任务可写 Packages |
| 每日北京时间 02:30 或手动运行 Acceptance Evaluation | 长耗时 Track B/C、证据匹配、只读审计、经验召回、报告显示 | 仓库只读 |
| 在 main 手动触发 Deploy Production | 核实目标版本属于当前 main 的历史，进入 production 环境并走 SSH 部署 | 读取仓库和 Packages |

## 从失败位置排查

1. **静态检查**。Python 3.12、Ruff 0.17.7。执行 `make lint`、`bash -n scripts/deploy_remote.sh` 和 `go run github.com/rhysd/actionlint/cmd/actionlint@v1.7.9 -shellcheck=""`。Go 使用 1.25。前端在 Node.js 22 执行 `npm ci --legacy-peer-deps`、`npm run lint` 和 `npm run build`。
2. **测试**。PR 主套件跳过三个长耗时文件，文件清单以 [CI](../.github/workflows/ci.yml) 为准。[定时验收](../.github/workflows/acceptance.yml) 单独运行这些文件及关键证据测试。JUnit 文件分别保留 7 天和 14 天。核对 skipped 及原因，空缺数据不能作为模型质量通过的证据。
3. **恢复**。CI 在专用 PostgreSQL 16 实例运行 `python -m scripts.reliability_smoke`。仅对本机可创建临时库的测试实例设置 `RELIABILITY_DATABASE_URL`。脚本创建和清理独立数据库，验证并发、进程接管、顺序快照和 ACK 丢失。消息确认在这一项中模拟。
4. **容器集成**。使用 Ubuntu 24.04，升级 runner 前先核实当前锁定的 Playwright 对 Chromium 的系统支持。构建两份带 revision 标签的镜像。独立项目 wolfci 启动 PostgreSQL、Redis、Nginx、前端、两个 API、两个 Match Worker 和一个 Analysis Worker。模型固定为 fake。检查并发开局、断点续流、终局和复盘，再用 Chromium 检查入座、旁观、断网重载、丢失确认、双用户和导出。失败先看步骤与容器状态，结束自动清理容器。Kafka 和 Grafana 通过[单独演练](../DEPLOY.md#无密钥演练)核验。
5. **镜像交接**。推送触发的集成任务用 docker save 导出已通过测试的两个镜像及 ID，保留 2 天。[发布任务](../.github/workflows/release.yml)按本次运行的 artifact ID 下载、导入、比对两个镜像 ID 和 revision，全部吻合后才登录 GHCR。过期后重跑整条 CI。镜像是 Linux runner 的原生架构，未做多架构发布。

在本机按部署指南启动演练项目后，可以单独重放浏览器检查。仅对独立模拟环境执行。

```bash
cd frontend
npm ci --legacy-peer-deps
npx playwright install chromium
export WEB=http://127.0.0.1:18080 EXERCISE=fake
node scripts/quick-smoke.mjs
node scripts/offline-smoke.mjs
node scripts/model-smoke.mjs
```

## 配置部署

- 容器包名为 `ghcr.io/<owner>/aiwerewolf-backend` 和 `ghcr.io/<owner>/aiwerewolf-frontend`，标签为 `sha-<40 位小写提交号>`。版本推送还会写入版本标签。主流程不更新 latest。发布两个包分两次完成，部署前检查两个包和同次集成结果。标签能被覆盖，需要强制不可变时应按 registry digest 制定额外的发布策略。
- 配置 production 环境和审批规则。变量 `DEPLOY_PATH` 指向远端已准备好的目录。Secret 为 `DEPLOY_HOST`、`DEPLOY_USER`、`DEPLOY_SSH_KEY`、`DEPLOY_KNOWN_HOSTS`。最后一项必须填写从可信渠道核实、与主机名匹配的完整 known_hosts 记录。Actions 的 GITHUB_TOKEN 需有对应包读取权。部署用户应能使用系统安装的 Docker Compose 插件。
- 先备份数据库。目标目录须有匹配版本的 Compose 文件、Nginx 配置与受控环境配置，基础依赖镜像须已就绪。工作流不更新远端文件，不管理 Kafka、日志栈或跨机编排。不要把 exercise 配置用于生产。
- 在 [部署工作流](../.github/workflows/deploy.yml) 选择 main，填入完整 SHA 标签。[远端脚本](../scripts/deploy_remote.sh) 临时登录，拉取应用镜像，核对两者 revision，禁止启动时重建或重新拉取镜像，等待迁移和容器就绪，然后通过实际映射端口检查 ready。临时登录目录在脚本退出时清理。
- 失败时先核实迁移结果和运行中各实例版本。检查[迁移与回滚](architecture/operations.md#迁移与回滚)，确认数据库兼容后才能选用先前通过的 SHA。部署失败不会自动回滚数据。健康检查也不能代替一局完整验收。
