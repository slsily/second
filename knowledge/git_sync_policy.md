# Git 同步与实验版本规则

## 唯一开发端与版本身份

笔记本 `D:\work\cug\paper\second` 是源码、配置、测试和受跟踪文档的唯一编辑端；服务器 `/home/keyan/WWJ/second` 是实验执行端。服务器统计脚本如需开发，也在笔记本编写、测试、经批准同步。服务器新生成的原始数据与摘要属于实验输出，不直接改写受跟踪报告。

实际运行源码的完整 Commit SHA 是唯一代码版本身份；分支名、时间戳、实验目录名不能替代 SHA。相同 SHA 不保证环境、ignored 模型或配置覆盖参数相同，所以另记 tree、工作区状态、配置/模型/资源哈希与依赖信息。存在未解释的源码修改时不能作为正式对照实验。

## 标准流程与权限

1. 本地核对目录、Git 根目录、分支、HEAD 和工作区；获批后在独立分支开发，不覆盖作者基线。
2. 本地完成相应静态检查和不依赖 CARLA 的测试，审阅差异。记录检查限制。
3. 给用户呈现具体修改和测试结果；经确认后才提交、推送。不得在文档授权下推断拥有 Git 发布权限。
4. 向用户明确服务器待同步完整 SHA；同步前只读核对根目录、当前 HEAD、分支、remote、tracking、tracked/untracked 状态及是否有运行任务依赖当前 checkout。
5. 获批同步后，只从个人 origin 获取指定版本。远程 Git fetch/checkout/fast-forward 均会写仓库，执行前检查路径、干净状态、目标 SHA 与 ancestry。可快进才使用经批准的快进方式；分叉或失败则停止分析。不自动 merge/rebase/stash，不使用强制选项。
6. 同步完成重新核对 HEAD、tree、工作区、关键配置/模型哈希，锁定该 checkout，禁止在实验运行中切换代码。
7. 获批后运行对应实验，将原始数据、命令、manifest 和摘要保存在唯一 `runs/<run_id>/` 下。原始数据保留服务器，不擅自删除。
8. 用已有 SSH 通道只读回传白名单摘要、manifest 和必要报告至本地唯一接收目录；核对 SHA-256、文件大小、run_id、源码 SHA、完成标志及统计分母，再人工审阅纳入本地 `reports/` 或 `experiments/`。不回传密钥、环境秘密或批量模型。
9. 文档/摘要纳入 Git 前检查 ignore 规则，显式暂存获批文件；不使用批量强制添加。再次经确认后提交推送。

## 脏工作区与冲突

检查 tracked staged/unstaged、untracked，另分类 ignored 的缓存、模型和实验输出。干净的 `git status` 不证明 ignored 资源未变化。保留现有日志与模型，不能通过清理换取干净状态。

服务器出现受跟踪修改：只读查看 diff、记录来源和影响，停止同步及正式实验，交用户决定；不把服务器变成第二开发端。本地出现用户未提交修改：保留，不覆盖；计划变更须与其区分。两端分叉：报告双方 SHA、merge-base 与差异，不自动解决。

## 当前 remote 与建议（未执行）

两端 origin 均为 `https://github.com/slsily/second.git`；均未配置命名 remote `upstream`。本地 main 跟踪 origin/main；服务器 main 未配置 tracking。命名 remote upstream 与分支 tracking 是两个概念。

建议经用户确认后将作者 `https://github.com/CurryChen77/FREA.git` 配为只用于获取/核对的 upstream；不向作者 remote 推送。服务器 main 可另经确认建立 origin/main tracking；即使建立，实验仍指定完整 SHA。本轮不执行任何配置更改。
