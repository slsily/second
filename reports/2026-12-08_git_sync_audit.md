# 两端 Git 同步核验报告

日期：2026-12-08（Asia/Shanghai）。检查对象为笔记本与指定 SSH 服务器，没有修改 Git 配置、历史或远程工作区。

## 核验结果

| 字段 | 笔记本 | 服务器 |
|---|---|---|
| Git 根目录 | D:/work/cug/paper/second | /home/keyan/WWJ/second |
| 当前分支 | main | main |
| 完整 HEAD | f5bf5c81963e60a9520396447e23641e5844f55a | f5bf5c81963e60a9520396447e23641e5844f55a |
| 完整 tree | 5265fe8ef5b55c6ba33578c4dbcd027a015b812d | 5265fe8ef5b55c6ba33578c4dbcd027a015b812d |
| 初始 status --porcelain=v1 -uall | 空 | 空 |
| origin fetch/push URL | https://github.com/slsily/second.git | https://github.com/slsily/second.git |
| 命名 remote upstream | 无 | 无 |
| main tracking | origin/main | 未配置 |

两端 HEAD 与 tree 一致，检查时没有受跟踪修改或非忽略未跟踪文件；服务器额外执行 staged/unstaged diff --quiet 均成功。结论限于 Git 管理版本；未比较依赖环境、CARLA 安装、模型、ignored 数据和未执行的浮动远程 tip。

本轮本地新增工作流文档之后，HEAD 没有变化，但工作区含待审阅 Markdown；服务器没有同步这些未提交文档。不能把“HEAD 相同”误解为本轮结束时两端所有工作区文件相同。

## SSH 过程

1. 既有别名直接连接两次失败于主机名解析；没有到达服务器。
2. 只读解析显示当前执行进程未加载预期别名配置。用户提供现有密钥文件位置。
3. 显式连接参数首次因本地密钥访问及既有主机记录不可见而失败；没有禁用主机校验。
4. 经工具访问审批后使用既有密钥与 known_hosts 成功执行只读 Git 核验；未使用 sudo/root、未修改本地 SSH 配置或服务器文件。

## 配置建议（未执行）

经确认后可在两端配置 `upstream=https://github.com/CurryChen77/FREA.git`，仅获取/核对作者代码。服务器 main 的 origin/main tracking 可另行配置。二者均不是本轮已执行动作；后续实验仍必须指定完整 Commit。

## 本轮文档交付

- `AGENTS.md`：长期研究、开发、远程、审批和可复现性边界。
- `knowledge/remote_environment.md`：环境、SSH 实测状态、职责与路径。
- `knowledge/git_sync_policy.md`：版本同步、脏工作区与结果回传规则。
- `NOW.md`、`DECISIONS.md`、`OPEN_QUESTIONS.md`、`PLANS.md`：状态、决策原因、问题与阶段门槛。
- `reports/phase1_audit_plan.md`：下一阶段字段、模块、测试和文件范围。
- `task_plan.md`、`notes.md`：本轮过程与证据索引。

全部文件在本地创建；没有修改原作者 README、源码、配置、模型或 ignore 规则，也没有提交、推送或创建分支。

## 交付验证

11 个新文件均为 Markdown，未发现替换字符或失效的相对 Markdown 链接；受检查的 AGENTS、环境记录、审计计划路径未命中 ignore 规则。tracked/staged diff 均为空，HEAD 未变化。无代码测试或仿真运行；这不是 Phase 1 工具已通过验收的结论。
