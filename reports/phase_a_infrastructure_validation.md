# Phase A 最小运行基础设施与离线验收

日期：2026-12-09，Asia/Shanghai。仅笔记本开发；未连接服务器、启动CARLA、训练、正式评价、提交、推送或创建分支。本轮不冻结S2。

## 结果与证据边界

已实现一个父进程监督一个受限FREA评价子进程的工具链。原有59项回归与新增33项测试共92项，最终同进程正序、逆序均通过，零跳过。测试使用真实Logger和假评价子进程；真实CARLA依赖、模型、地图、RPC和原评价器完整运行仍待服务器工程冒烟，不能将这些离线结果当成CARLA性能、确定性或研究收益证据。

当前分支research/phase1-s2-observability，HEAD为53c20f82b7da2e09ff5ee16e4509a4652ebd9d51。开工16个tracked修改、7个新增，无暂存，全部保留。最终16个tracked修改、13个新增，无暂存。当前源码仍脏，正式入口主动拒绝运行；必须经用户审查、批准提交/推送并同步明确的新SHA后使用。

## 本轮文件范围

新增6个文件：

- experiments/phase1/run_supervisor.py：独立父进程、受限计划准备、运行和验收。
- experiments/phase1/evaluate_once.py：精确单data_id入口、原循环边界包装、清理及最终状态桥接。
- experiments/phase1/run_contract.py：协议、身份、RSS、哈希、原子发布、严格实验验收。
- tests/cbv_audit/fake_evaluation_child.py：真实Logger的离线进程故障夹具。
- tests/cbv_audit/test_run_infrastructure.py：33项测试。
- reports/phase_a_infrastructure_validation.md：本报告及后续启动方案。

合并修改既有9个文件：frea/util/cbv_audit.py（仅可选run_id及合法性检查）；tools/cbv_audit/summarize.py（严格实验入口及明确的文件诊断模式）；AGENTS.md、NOW.md、DECISIONS.md、OPEN_QUESTIONS.md、PLANS.md、task_plan.md、experiments/phase1/audit_schema.md（本轮规范、状态、决策和契约）。前两个在开工时已是未跟踪文件，不能误称它们是本轮首次创建。

本轮没有更改原六处生产插桩、scripts/run.py、stubs.py、S1/S2/S2.6原测试、YAML或原算法。原S2/S2.6差异仍保留在工作区，不把它们重新归属为Phase A修改。

最终全部tracked修改：AGENTS.md、DECISIONS.md、NOW.md、OPEN_QUESTIONS.md、PLANS.md、experiments/phase1/audit_schema.md、frea/gym_carla/envs/carla_env.py、frea/gym_carla/envs/utils.py、frea/scenario/scenario_definition/adv_behavior_scenario.py、frea/scenario/scenario_definition/route_scenario.py、frea/scenario/scenario_manager/carla_data_provider.py、frea/scenario/scenario_manager/scenario_manager.py、notes.md、scripts/run.py、task_plan.md、tests/cbv_audit/stubs.py。

最终全部新增：上述6个本轮文件，加frea/util/cbv_audit.py、reports/s26_audit_correctness_validation.md、reports/s2_observability_validation.md、tests/cbv_audit/test_audit_correctness.py、tests/cbv_audit/test_audit_observability.py、tools/cbv_audit/benchmark_offline.py、tools/cbv_audit/summarize.py。

## 最小架构与信任边界

父进程生成UUID，排他创建runs/phase1/<run_id>/；旧目录即使为空也拒绝。先计算代码/配置/模型身份，再排他写入并fsync manifest.json，失败不启动子进程。manifest包含running状态、启动时间、完整Commit、工作区状态、运行计划、输入哈希、模型标识和命令，后续不改写为成功。

使用subprocess.Popen启动当前解释器的evaluate_once.py，stdin关闭，stdout/stderr独立线程以有界二进制块持续排空，主线程处理总/阶段超时与RSS。父进程保存流失败后仍排空，错误粘性保留，拒绝成功。终态只接受一次，run_id不符或不合法协议直接拒绝。父进程等待实际退出、EOF和捕获线程结束后关闭/fsync文件，再保存supervisor_result.json。

Linux使用start_new_session=True；超时且leader仍存活、PGID=PID时才TERM本次进程组，必要时KILL。不会结束外部CARLA/其他任务。若leader已退出且管道未EOF，归属不再猜测，报告拒绝而不清理未知后代。Windows只用Popen原始HANDLE终止直接子进程，用于本机离线测试；不声称已覆盖Windows进程树管理。

子进程不实现成功标记写入；父进程也检查是否已出现非法的子进程标记。这里只有协作与程序职责边界，未增加OS隔离，不能防止恶意同权限进程篡改文件。

所有运行写入限定在已解析的仓库runs目录；子进程HOME/USERPROFILE、XDG各目录、TMP/TEMP、MPL、Torch、CUDA、Numba缓存在进程环境内重定向到本run的runtime目录；Python使用-B。输出与缓存沿用runs的Git忽略。外部CARLA服务是独立进程，其日志/隐式写入边界仍需单独预检，不能由本子进程环境替其保证。

## 单Episode与data_id

真实链路为OnceRunner（继承CarlaRunner）→原CarlaRunner.run→原scenario_parse→精确四元组过滤→原ScenarioDataLoader→边界包装→super().eval。没有复制任何评价循环、选车、动作或指标算法。

原scenario_parse仅筛Scenario/Route，且会移除已有eval_records中的data_id；Route12可含多个data_id。因此入口在真实解析结果中精确匹配Town/Scenario/Route/data_id，结果必须恰好1项。再核对loader.constant_config_lists与reset实参；第二次reset被拒绝。独立新输出目录避免旧评价记录使目标被跳过。评价完成后还核对logger.eval_records对应Town的键恰好是指定data_id。

受限max_steps约束实际VectorWrapper.env.step调用次数。原RouteScenario.get_running_status在ScenarioManager追加本步record前使用len(record)>=max_running_step；所以任务max_steps=N设置受限实例的max_episode_step=N-1，并在包装器拒绝第N+1次step。1、2、130步已通过调用上述两个真实基线方法验证。通用CarlaRunner和原配置的默认300未变。若原循环不能正常在预算内结束，则拒绝，不伪造自然完成。

首轮支持Expert/fppo_adv_eval/HJR、rule-based、1槽位、seed0、frame_skip1、dt0.1；不做通用调度。初始、Episode、清理和总超时分别180/180/60/480秒。原eval内部结束后cleanup顺序仍由原代码执行；受限入口最后执行Provider全局清理，异常时分开尝试环境和Provider清理并记录失败。

模型准备器按已核对原load_model的最高数字episode规则识别FPPO-Adv与HJR检查点。FPPO-Adv类name=fppo_adv，文件为model.fppo_adv.cbv.<episode>.torch。运行时包装torch.load核对真正加载的文件在manifest且哈希匹配，保持原加载调用及参数；缺模型/随机初始化fallback拒绝。至少必须观测到两个实际加载的检查点。准备器不导入CARLA或加载模型，只读元数据并生成独立计划文件；未核验服务器现有模型。

## Logger桥接、验收和文件

CBVAudit仅增加可选run_id；未传仍走原UUID接口，关闭审计不创建Logger。没有新增线程或观察者回调。评价和所有同步审计生产者/清理完成后close，读取最终内存status；任何error/drop或未关闭导致子进程非零退出，并在stdout给出FREA_RUN_MESSAGE终态。专用main通过sys.exit(main())返回，不依赖普通atexit中的sys.exit。

关闭后事件即使无法更新旧healthy磁盘文件，其不健康内存快照仍进入终态/非零退出；父进程另捕获CBV_AUDIT_FAILED及INVALIDATION_NOT_PERSISTED报警。所有写通道都失效的故障已注入：旧status确实仍healthy，但运行仍被拒绝。最终快照后入口不再调用FREA或Logger；当前仅支持现有同步审计生产路径，不扩展到未来任意后台审计线程。

run_complete只在以下检查全部通过后生成：manifest/目录/run_id、版本/配置/模型身份可核验；子进程0且明确完成；1回合、1..max_steps；四元组吻合；阶段RSS记录齐全；内存/磁盘Logger healthy且closed，error/drop/buffer均0；无INVALID；JSONL尾换行、起止/footer、event_seq、漏斗完整；results.pkl与records.pkl存在；必要文件关闭后计算SHA256。

成功文件使用同目录排他pending写入、flush/fsync，再hard-link原子且不覆盖发布。pending保留，不是成功标记；不支持hard-link/发布失败即拒绝。本协议避免半写标记，未承诺跨文件系统或断电后的通用事务保证。缺少成功标记始终拒绝。审计关闭仅生成execution_complete.json，不生成audit目录或run_complete。

父进程保存manifest.json、stdout.log、stderr.log、rss.jsonl、supervisor_result.json；开启时audit/<run_id>/events.jsonl、status.json；原评价输出位于evaluation/。关闭后的必要文件全部纳入成功标记artifacts哈希，runtime缓存排除。失败时最佳努力保存rejection.json；即使失败原因文件无法保存，没有成功标记也不能误判成功。

tools/cbv_audit/summarize.py CLI默认接收运行目录并调用严格验收，还拒绝offline-test。为保留原23项S2回归，summarize(jsonl)兼容API和--audit-file-only仍提供文件诊断；明确scope=audit-file-diagnostic及experiment_accepted=false。其历史complete字段仅指JSONL文件完整，不能进入正式实验统计。

## RSS与离线测试

父进程约每秒采样父/子当前RSS与monotonic运行时间；Linux读/proc/<pid>/statm，Windows使用进程HANDLE和GetProcessMemoryInfo，不安装依赖。阶段点包括reset_after、episode_end、flush_after、global_cleanup_after；父进程记录接收时RSS，另保存子进程在阶段发送时的child_rss_at_emit_bytes。进程退出或不可读取为null，不能作零RSS解释。单次工程冒烟不能证明无内存泄漏。

新增33项：27项监督/契约测试与6项入口边界测试。覆盖用户要求的15种情形：正常、非零退出、异常终止、超时、无终态、run_id不符、Logger不健康、JSONL截断、INVALID、manifest失败不启动、父日志写入失败仍排空、发布失败、旧目录复用、0回合、close后失效。另覆盖所有持久化通道失效、退出0但内存无效、序号缺口、配置/产物篡改、审计关闭标记区别、缺少成功标记、原子不覆盖、offline拒绝进入正式汇总、计划准备/缺模型、单data_id/重复/二次reset/额外step，以及真实原方法的pre-append边界。

大量输出故障用stdout/stderr合计超过12MB，父写入持续失败仍观察到子进程退出0和末尾终态，但拒绝成功。所有临时文件只在runs/phase-a-test-*（原回归沿用s2-test/s26-test）专用目录中创建，TemporaryDirectory仅清理自身；未删除原实验数据。

最终同进程正序/逆序均为92项，零失败、零错误、零跳过；分组为S1 16、S2 23、S2.6 20、Phase A 33。使用既有Python3.12.16、-B、stdlib unittest；运行源码另按Python3.7语法解析。未安装依赖、未进行真实CARLA导入/运行兼容性验证。CLI --help可在无CARLA环境调用。git diff --check通过；S1两份测试及所有YAML无diff。

最终同进程实测：正序92/92，约9.156秒；逆序92/92，约9.047秒。7个相关Python文件通过3.7语法解析；这不代表已在服务器Python3.7及其真实依赖上运行通过。

开发期间新测试曾因Popen Mock误拦Git子进程、py_trees外部Enum stub缺失而失败；仅修正新测试的Mock隔离，未修改原测试或基线算法使其通过。

## 服务器第一轮准确命令与前置条件（未执行）

必须先经用户审查批准本地提交/推送，服务器同步批准的完整新SHA；本报告中的旧HEAD不能代替新代码版本。随后只读核验：物理根目录=/home/keyan/WWJ/second、Git SHA/干净状态、资源/端口无冲突、已有FREA解释器与CARLA兼容版本、模型/地图齐全、所有输出目标非外部符号链接。不得结束/干扰其他CARLA任务。

本轮没有连接服务器，尚无证据给出已有解释器或CARLA安装目录。下面的python表示已核验并激活的既有FREA环境解释器；不能直接换成猜测的系统Python。CARLA服务启动及日志/缓存路径需另行批准和确认，本工具不启动CARLA。确认当前获批服务可用后，在服务器工程根目录执行：

```bash
python -B experiments/phase1/run_supervisor.py --prepare-plan runs/phase1_smoke_off.json
python -B experiments/phase1/run_supervisor.py --prepare-plan runs/phase1_smoke_on.json --audit-enabled
python -B experiments/phase1/run_supervisor.py --plan runs/phase1_smoke_off.json
python -B experiments/phase1/run_supervisor.py --plan runs/phase1_smoke_on.json
```

准备命令拒绝覆盖旧计划；计划存在时使用新的获批名称，不删除旧数据。模型缺失时准备直接报错，不能回退随机模型。默认地图Town02、Scenario9、Route12、data_id80，两次各最多1回合/130实际环境步；先OFF后ON串行，总计最多2回合。任一失败/超时/身份不符/磁盘不足/资源冲突立即停止整个方案，不继续下一轮，不杀外部CARLA。

父进程输出实际run目录。对ON的目录执行：

```bash
python -B tools/cbv_audit/summarize.py runs/phase1/<实际ON-run_id>
```

OFF只检查execution_complete；ON必须有run_complete且严格汇总通过。保留全部原始运行目录、两份计划、SHA及模型/配置哈希、机器/依赖与CARLA版本和启动命令；日志摘要回传笔记本后再核验归档。

开关运行时间仅作工程开销观察，应报告父elapsed及RSS、步数、实际Episode/事件数量；两次顺序运行存在加载、缓存与场景噪声，不能将耗时差当作纯Logger开销。候选/接管轨迹必须先观察和定位差异；未建立共享前缀/随机源控制，不能仅因轨迹相同就宣称严格A/A。Python/NumPy/Torch按原set_seed处理，PYTHONHASHSEED在子进程启动前设置；Provider初始_rng独立seed1、正常清理会递增，未新增设置；TM seed未控制。首次冒烟不要求自然出现多候选，零候选必须作为有效分母保留。

## 下一步与未解决边界

具备本地离线工具链的待审查条件，不宣称已经通过CARLA验证。下一轮最小任务是批准提交/指定SHA同步与服务器资源预检，再独立批准上述OFF/ON短程工程冒烟。现有随机性、非当前入口的销毁路径覆盖、长程RSS趋势、可移植归档/跨SHA汇总、共用见证与研究机会损失证据仍未解决，但不扩入这轮最小基础设施；它们也不被表述为已验证事实。
