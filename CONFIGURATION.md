# 配置与设计

## 设计分层

消息入口接收真实平台身份；模型提取意图和结构化字段；确定性执行器核对角色、对象、版本和授权；外部回执决定结果。组织配置不替代单次审批。未知结果进入人工核查，避免重复发送。

## 文件分工

- config.local.json：连接凭据、模型、部署许可及旧事项功能开关。
- organization.local.json：管理员、群、联系人及征集接收人。
- runtime.local.json：复制 runtime.example.json 后修改，控制排期、会议名称、角色与后台调度。未填写的字段继承示例默认。修改后重启。
- agent_rules.json：模型业务说明及征集默认资料，必须与执行参数一致。不得在文字说明中赋予历史授权。

## runtime 参数

| 路径 | 含义与限制 |
|---|---|
| meetings.*.name | 各内置流程的会议显示名，可修改；键 decision/hr/operations/collection 是内部流程标识 |
| meetings.*.aliases | 预留别名列表，目前尚未全面接入语义和SQL查询，不宣称生效 |
| meetings.decision.owner | 当前组织已核验负责人姓名；不能填空后启用议题汇总 |
| meetings.decision.minimum_minutes | 议题会议最小时长，正整数 |
| meetings.decision.minutes_per_agenda | 每项议题分钟数；总时长取最小值与议题乘积的较大值 |
| planning.workdays | 可排星期，0周一至6周日 |
| planning.windows | 可排时间窗口，开始/结束使用HH:MM |
| planning.latest_end | 默认最晚结束；会议明确约束优先 |
| planning.step_minutes | 候选开始时间搜索间隔，必须为正整数 |
| planning.max_duration_minutes | 会议时长校验上限 |
| planning.conflict_scope | all检查实际参会人；priority只检查priority_people，后者不代表完整冲突检查 |
| planning.priority_people | priority模式下的重点人员名单 |
| planning.external_required_people | 外部会议标题到必到人员列表的映射，默认为空 |
| roles.report_leader | 事项报告领导接收人的平台ID；缺失明确报错，不按示例姓名猜测 |
| policy.utc_offset_hours | 提报周期时区偏移；其他模块仍有UTC+8假设，当前仅支持统一北京时间部署 |
| policy.cycle_weekday / cycle_hour | 提报周期起点，星期0—6、小时0—23 |
| policy.deadline_days_before / deadline_hour | 截止点为目标周周一减指定天数，再加指定小时 |
| reports.current_week / previous_week | 周报星期、小时、分钟；统计范围分别为当周与上周 |
| timers.* | 各后台路径独立开关，全部默认false；开启前需验证对应流程内部周期 |

## 外部排期依赖

BU不是普遍组织流程。本项目将其视为可选外部排期材料；默认关闭 external_dependency、external_fallback。当前旧执行器内部询问时点仍有周日逻辑，因此不要将启用开关理解为任意周期已支持。external_dependency描述字段用于部署说明，尚不驱动旧执行器。超时回退需后续完成独立执行器迁移后才能开放。

## 已知迁移边界

本轮已连接上述排期、议题时长、角色及调度开关消费者，但会议别名、任意审批级数与顺序、全部旧定时周期尚未全面配置化；旧提示词、嵌入SQL和模板可能仍使用原内置会议类别。不要直接把运行候选版称为通用生产产品。新部署应先测试完整流程，再逐项开启后台路径。

建议先保持timers全false，配置身份、规则及排期窗口，在隔离环境验收手动流程。未完成迁移的参数不会用文档掩盖。
