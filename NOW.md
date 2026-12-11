# 当前状态

## M1 本地实现（2026-12-11）

基线95e0ae3，新分支research/cbv-selection-v1，原3份未提交实验文档保留并合并。M0默认不变；M1仅对当前Ego已控最近车回退一次未控子列表，复用原严格<25m最近选择器，无替代保留维护，未修其他生命周期问题。训练/评价透传cbv_selection_mode，CBVAudit提供无高频JSONL的聚合训练模式，重用距离观察、不额外读状态。

4份配置和复用原循环的experiments/m1/run.py准备完毕：Town02、单Ego、2000Episode、原超参、固定seed0 HJR；独立空模型目录拒绝resume，同seed初始Actor/Critic哈希强制与M0配对。统计实际步数、CBV轨迹/入缓冲样本和真实优化器step。统一eval seed独立于训练seed。真实M1/CUDA初始化配对及四组训练未运行，不能声称算法收益。见experiments/m1/README.md与reports/m1_development.md；本轮仅本地提交，不推送/同步/训练。

本地最终验证：原95+新23项，正序/逆序各118/118，零跳过；Python3.7语法、JSON与diff检查通过。Git新Commit包含本轮代码/配置/测试及合并文档，完整SHA由Git日志/最终交付记录。

## GPU5 OFF/ON 工程链路已通过（2026-12-10）

受限入口初始化RPC120秒/之后恢复15秒的修复已按批准提交、推送并同步，完整SHA95e0ae3e32bf2eb540b827756aa4a8bce2292825，tree f9e29d4a906a7123c9bfed63533ec78a7b1679ff；95项正/逆序均通过。成功OFF run42101bfae1f142a9997ec39bcf996e1b完成1回合129步并获execution_complete；成功ON run1515d8a4400840c8a02bb0a32ab00f1a在全新CARLA服务完成1回合124步并获run_complete，正式汇总/哈希验收通过。两次final_score0.95、collision_rate0；并非严格A/A，步数不同、TM seed未控制。

同一服务连续执行时的ON run751dc63b34da4ab19053409124749b17仍在120秒切图等待失败，服务退出Signal11；该运行无成功标记且排除统计。独立服务的重试ON健康、closed、error/drop=0，1548条审计事件。63次候选获取的返回池为0辆44次、1辆16次、2辆3次；后3次每次只有1辆未受控且<25m、已初始化车辆，最近车已受控导致跳过新增控制，自然运行复现遮挡路径。未出现至少2辆未受控候选的A/B事件，不证明边界测试机会收益。

36份结果/日志/成功标记已回传runs/receipts/rpc120-95e0ae3并逐文件SHA256校验，原数据留服务器。本轮自建CARLA服务均已按已知归属清理；成功ON服务在评价验收后SIGTERM未及时退出，最终清理为SIGKILL，与评价成功状态区分记录。服务器保持源码干净；本地新增的后验结果仅更新文档，未再次提交/推送。详见reports/2026-12-10_gpu5_smoke.md最新结果。

## 已批准初始化RPC修复（2026-12-10）

用户明确批准evaluate_once的地图初始化RPC120秒、结束恢复原15秒，补测试后提交推送同步并继续GPU5实验。实现仅包装受限入口的原_init_world；不修改通用CarlaRunner或YAML，正常/异常/中断路径均恢复15秒。Signal11根因仍未解决，本次修改只提高初始化等待预算；后续结果以新Commit运行日志为准。

冻结验证：原92项与新增3项正/逆序各95/95通过，零跳过，diff --check通过。提交范围仅受限入口、对应测试、NOW/DECISIONS和本轮失败/修复报告。后续真实结果另行记录，不在本次提交内自引用SHA。

## Town02 已就绪后的重试（2026-12-10）

用户先要求启动GPU5 CARLA0.9.16、查询地图并切换Town02；独立RPC切换成功，耗时55.27秒，原服务PID2278045。随后授权继续实验，预检确认地图为Town02、GPU5可用、服务器SHA7bafa588且干净。本次OFF run_id=3a89d6c05ee347e9a5e39785122d024d仍在原load_world(Town02)的15秒RPC等待中失败，0回合/0步，ON未执行，无成功标记。

重要新增证据：本轮工具未停止既有CARLA服务，但失败后PID2278045已不存在，stdout有Signal11。不能再按“仅延长超时”处理；先暂停提出的受限入口120秒超时修复，优先定位服务端重新加载地图时的崩溃。原始11份文件已回传runs/receipts/3a89d6c05ee347e9a5e39785122d024d并逐文件核对SHA256。服务器源码仍干净，无修改/提交/同步；本地仅更新未提交文档。见reports/2026-12-10_gpu5_smoke.md最新补充。

## GPU 5 首轮工程冒烟（2026-12-10）

用户确认模型下载完成并授权使用最后一张卡。服务器在冻结SHA 7bafa588dbca4f313aababa15a761ea0e91e2a2e执行准备/启动与OFF尝试，GPU UUID核验为物理5号卡。真实CarlaRunner导入通过，已检测并哈希FPPO-Adv2000/HJR2000000检查点；尚未进入实际模型加载。OFF运行de9722d8dd2e42d7897cce995d61c1be在原CarlaRunner.load_world(Town02)的15秒RPC等待中失败，0 Episode、0 step，监督器拒绝，无成功标记，ON未执行。一次不改源码的有界启动参数验证仍读回默认Town10HD_Opt，因此未追加评价。

本轮自建CARLA/等待进程已退出，2000/2001/2002/8000端口释放；未干扰其他任务。服务器源码/配置未修改，Git干净。14份初始证据及2份后续日志已回传笔记本runs/receipts/de9722d8dd2e42d7897cce995d61c1be，逐文件SHA256核验。报告见reports/2026-12-10_gpu5_smoke.md。下一步应独立测量RPC加载Town02的耗时及就绪状态，再决定是否需要受限入口的超时配置；不把当前超时归因为模型或算法错误，不声称完成OFF/ON对照。本轮文档未提交/推送。

## Phase A.1 冻结与同步授权（2026-12-09）

用户已批准将此前S2、S2.6、Phase A的29个文件集成为一个Commit，推送现有研究分支，并在服务器指定仓库干净且无本项目任务时按明确SHA快进同步；允许只读资源预检，不授权启动CARLA/评价。冻结前清单与16修改+13新增完全一致，Git身份已配置，数据/模型/资源/凭证未纳入清单。同步前服务器实测main/f5bf5c81963e60a9520396447e23641e5844f55a、工作区干净、无可见本项目实验或CARLA进程。

集成提交标题为feat: add supervised CBV audit experiment infrastructure。本文件随集成Commit冻结；最终SHA、推送/同步结果与资源预检以本轮交付和Git日志为准，不在提交内循环引用自身SHA。下方Phase A及更早的未提交/未授权描述均为历史状态。发生分叉、未知修改或运行任务时停止，不自动rebase/覆盖。

冻结复核：92项同进程正序、逆序均通过，零跳过。服务器只读预检发现本仓库无所需FPPO-Adv/HJR checkpoint，不能直接开展OFF/ON；不得从其他工程擅自复制/链接。已有解释器为/home/keyan/miniconda3/envs/wwj_frea/bin/python（3.11.18），元数据为CARLA client0.9.16、Torch2.4.1、NumPy1.24.4、Gym0.23.1。CARLA安装同时有0.9.13/0.9.16，应匹配0.9.16且仍须核验服务启动写入边界。2000/2001/2002/8000端口快照未见监听，六张4090均有其他任务占用；不据此认定有获准独占GPU。磁盘可用约7.9TiB、内存available约209199MiB，均仅为检查时快照。预检没有启动仿真或导入真实CARLA/Torch运行链路。

Town02资源与0.9.16 Shipping二进制已确认存在。现有CarlaUE4.sh包含对安装目录二进制的chmod，违反本项目仓库外禁止修改边界；本轮仅读取，未执行。后续CARLA启动应避开该wrapper，并先核验直接执行二进制时Saved/日志/缓存全部进入本仓库的方案，未核验前不启动。

## Phase A 最新状态（2026-12-09）

最小本地运行工具链已实现，未运行CARLA。Supervisor独占目录、持续排空双管道、分阶段/总超时、RSS与严格验收；受限入口复用原CarlaRunner.run/eval并精确过滤Town02/Scenario9/Route12/data_id80，单Episode最多130次env.step。原检查在append之前，受限任务的原max_running_step配置为129，不修改通用默认值。Logger仅增加可选run_id，最终内存健康在清理后桥接到退出码与终态消息。

分支/HEAD仍为research/phase1-s2-observability / 53c20f82b7da2e09ff5ee16e4509a4652ebd9d51。原S2/S2.6未提交修改全部保留；不冻结、不提交/推送、不同步服务器。正式入口拒绝脏代码，离线假进程明确标识offline-test。当前证据与后续命令见 [Phase A报告](reports/phase_a_infrastructure_validation.md)。下一步是用户审查，再批准提交/同步及服务器资源预检，最后启动短程工程冒烟；不是严格A/A或研究收益证据。

## S2.6 最新状态（2026-12-08）

三个审计P2已完成常规/部分故障路径修复：真实步数传递与null边界；正常/最终批量销毁请求；关闭后粘性持久化失效。回合审计缓存在原Provider清理成功后释放。原16+23项不变，新增20项，完整正逆序各59/59通过。见 [S2.6报告](reports/s26_audit_correctness_validation.md)。

分支/HEAD保持research/phase1-s2-observability / 53c20f8；全部修复未提交、未推送、未连接服务器。等待复审，不在本轮冻结。全存储不可写时仅内存/stderr可报警，旧文件不能独立证明失败，验收限制已明确披露。

## S2 最新状态（2026-12-08）

当前分支 `research/phase1-s2-observability`；HEAD `53c20f82b7da2e09ff5ee16e4509a4652ebd9d51`。文档提交 `88821b1` 与S1提交 `53c20f8` 已按用户授权本地保存，未push。S2代码、测试与文档留在工作区未提交；服务器本轮未连接，最近核验仍为作者f5bf5c8，不将旧核验冒充本轮状态。

S2默认关闭日志、插桩、JSONL/status验证、离线汇总与微基准工具已实现。测试集39项（S1 16+S2 23），正逆序各39/39通过；记录见 [S2报告](reports/s2_observability_validation.md)。开启候选方法微基准约174µs/次，对照关闭14µs，明显相对开销已披露，不推断CARLA实时影响。下一步仅待用户审查，不同步服务器、不启动实验。

以下保留前轮状态作为历史记录；其“当前”字样指前轮。

更新：2026-12-08（Asia/Shanghai）。

## 当前阶段

Phase 0 静态基线审计已完成；本轮完成远程工作流建档与 Phase 1 详细计划。Phase 1 工具、单元测试、仿真实验均未开始，等待用户确认。

## Git 状态

| 端 | 分支 | 实测 HEAD | 实测 tree | 检查时状态 |
|---|---|---|---|---|
| 笔记本 | main | f5bf5c81963e60a9520396447e23641e5844f55a | 5265fe8ef5b55c6ba33578c4dbcd027a015b812d | 文档写入前干净；本轮新增 Markdown 待提交 |
| 服务器 | main | f5bf5c81963e60a9520396447e23641e5844f55a | 5265fe8ef5b55c6ba33578c4dbcd027a015b812d | 干净，无未提交/非忽略未跟踪文件 |

两端受跟踪代码版本一致；不代表 ignored 模型、数据、依赖环境一致。两端仅 origin、无 upstream；服务器 main 无 tracking。本轮文档仅在笔记本，尚未提交/推送/同步。

## 已验证事实

- 前轮已核对本地与作者同 SHA 的文件树一致，作为维护版本基线；并非确认 2024 论文环境。
- 候选函数可保留已受控车辆和恰好 25m 车辆；rule-based 选择严格 <25m。
- 当前代码缺少同槽位、未初始化背景车辆的显式候选排除。候选池是 DataProvider 全局池。
- 清理先处理 truncated、再处理 terminated；reset 选车早于后续背景激活，存在待动态验证的交互路径。
- 本轮已有密钥与主机记录的显式 SSH 参数连接成功；裸别名在当前进程未成功解析。

## 历史实验（用户提供，未独立复验）

Town02 / Scenario9 / Route12 / data_id80：130 步、66 次候选调用、64 次零候选、2 次单候选、无多候选；两次日志开关对照一致；A/B 未触发。只可作为线索，不能推广；需找回配置、源码 SHA、模型哈希与原始记录。

## 未解决与下一步

参见 [开放问题](OPEN_QUESTIONS.md)。下一轮最小任务是获批后在笔记本独立分支建立无 CARLA 的原样行为测试和审计字段契约；不同时修复策略，不启动服务器实验。详细路径与验收见 [Phase 1 计划](reports/phase1_audit_plan.md)。
