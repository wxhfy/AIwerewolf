# 接口与状态变更

## 先识别访问者

`GET /api/v1/me` 返回 user_id 和 kind。未配置认证的环境以随机 HttpOnly Cookie 区分访客，服务端按摘要解析身份。启用认证后主体来自认证上下文。浏览器调用需保持相同站点和 Cookie，脚本使用同一个 HTTP 客户端。新的无痕上下文应看不到原有对局。房间、直播、命令、分析和导出都检查归属。旧无主房由可信本机工具生成短期一次性绑定票，普通链接不会自动认领。

## 按顺序检查接口

| 入口 | 成功点 | 重试或重连 |
| --- | --- | --- |
| POST /api/v1/tables | 保存种子、模式、初始投影，服务端绑定浏览器与主体 | 创建新局与重放动作是两种操作 |
| POST /api/v1/tables/{id}/moves | 按 revision 校验选项后条件更新 | 同一版本同一操作返回已确认结果。不同操作 409，非法选项 422 |
| GET /api/v1/tables/{id}/stream | 返回当前访问者的一帧 SSE 投影 | 有限响应，下一次操作后重新读取 |
| POST /api/rooms | 持久化模型房，确认拥有者 | 只支持 AI 模式，重复创建可能得到多个房间 |
| POST /api/rooms/{id}/prepare | 确定出场角色，写初始状态和检查点 | 同一房间并发准备返回同一局 |
| POST /api/rooms/{id}/start | 提交可领取的对局任务 | 同一局重复启动不新增执行任务。返回成功时尚未完局 |
| GET /api/matches/{id}/stream?table=true | 按序读取持久化快照 | 取 Last-Event-ID 和 after_seq 较大值之后的记录。先读完尾帧再结束 |
| POST /api/v1/matches/{id}/commands | 校验调用者、指令 ID、期望序号和控制状态 | 重发原请求沿用 command_id，改变内容必须重新决定 |
| GET /api/v1/matches/{id}/analysis | 返回任务状态、评分覆盖、版本、层级和学习标记 | 分别检查 job.status、trace_gaps、learning_status |
| GET /api/games/{id}/reviews/status 或 /reviews/html | 前者返回可用性和审核状态，后者展示报告 | 生成延迟时查看任务重试时间。能查看报告不表示学习通过 |

## 提交与失败窗口

1. Match Worker 通过数据库竞争领取，领取轮次递增。对局进程使用当前角色可见信息获取动作，校验后将该步的记录与记忆一起提交。写回时校验持有者、轮次及租约。快照、事件和检查点按批提交后才唤醒读者。
2. 终局事务同时更新房间、胜负、任务、分析调度和内部 Outbox。分析进程可核对漏调度，在独立领取令牌下执行。临时故障按 retry_at 退避，达到上限后保留失败记录。配置错误需先修复原因。
3. Kafka Relay 可选。完局和分析事件以对局分区，外部确认后才标为已发布。进程在 ACK 后退出可能造成重复投递。消费者按 event_id 去重。
4. 快照是按权限投影得到的结果。玩家、旁观者、模型角色、离线审计工具看到的内容不同。不能把主持人原始记录直接当作 Agent 输入或离线公开资源。

[运行与故障手册](operations.md) · [验收矩阵](../game/REQUIREMENTS.md) · [CI/CD](../CI_CD.md)
