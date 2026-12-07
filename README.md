# WeCom Office Agent

企业微信会议与事项管理 Agent。Python 3.11+，Windows 为主要运行平台。

## 状态与边界

开源发布候选版：包含会议提报、排期、人工审批、发布、日程同步和事项跟进代码。历史内部运行结果不等同于本公开版本验收。当前未宣称生产可用；组织规则仍有迁移工作，详见 RELEASE_CHECKLIST.md。

## 安装

```powershell
python -m venv .venv
.\.venv\Scripts\python -m pip install -r requirements.txt
Copy-Item config.example.json config.local.json
Copy-Item organization.example.json organization.local.json
Copy-Item agent_rules.example.json agent_rules.json
```

填写模型与机器人凭据、真实管理员/群标识和组织规则；不要直接使用示例名单或历史日期。角色配置 workflow_roles 使用真实平台用户标识。企业微信 CLI 需另行安装与授权，设置 WECOM_CLI_EXE 为可执行文件绝对路径，并单独核对文档、通讯录及日程权限。机器人消息权限不等于文档权限。

```powershell
.\.venv\Scripts\python preflight.py
.\.venv\Scripts\python app.py
```

启动可能触发已配置的定时业务，首次仅使用测试机器人、测试群和测试表。不要同时运行两份同一机器人。

## 离线验证

```powershell
python -m unittest test_preflight test_action_plan test_execution_receipt test_context_values
python tools/check_public_tree.py
```

这些检查不调用真实企微或模型，不代表消息送达及完整业务链验收。其他历史测试需要进一步迁移和验证，不应直接在真实运行目录递归执行。

## 数据与恢复

本仓库不提供历史数据库和真实配置。运行数据在程序目录产生；停止进程后成套备份 SQLite、表格关联状态和本机配置。不要删除未知执行结果后重试。任务的版本、授权和回执共同决定是否完成。

## 贡献与许可

提交前执行离线检查，使用虚构数据复现问题。不要提交密钥、通讯录、业务日志或授权文件。详见 CONTRIBUTING.md、SECURITY.md。代码权属与第三方许可清单待维护者确认；本候选版尚未授予开源许可证，不应直接作为已正式开源版本分发。

## 新部署授权

先阅读 DEPLOYMENT_POLICY.md。deployment_authorized 默认 false；审阅本地规则后才可显式设为 true。此开关不替代单次动作审批。公开规则无原组织长期授权，历史周期和执行器假设仍需迁移验收。

## 设计与参数适配

阅读 [CONFIGURATION.md](CONFIGURATION.md) 了解设计分层、参数含义和当前边界。复制 `runtime.example.json` 为 `runtime.local.json`，修改后重启。后台任务全部默认关闭。会议名称、议题时长与负责人、工作日和排期窗口、人员冲突范围、报告接收角色已有执行代码读取；别名、任意审批链和部分历史定时仍在迁移，详见配置文档。

本次配置更新：普通征集周期、群提醒星期、新部署提醒时间、询问间隔、会议默认时长及两级审批接收人已有对应执行代码。审批级数仍固定，非法修改会在启动前拒绝。详细限制见 CONFIGURATION.md。
