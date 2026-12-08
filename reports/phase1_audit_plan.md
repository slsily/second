# Phase 1：CBV 候选集全链路审计实施计划

版本日期：2026-12-08。状态：设计待确认，未实施。原则：先证明原样 FREA 的行为，再讨论修复与算法；本轮仅 Markdown，不创建以下代码、测试、配置或输出目录。

## 1. 目标、非目标与证据层级

目标是量化候选来源、筛除、状态与实际接管之间的差异，证明关键控制路径，并确定自然配置是否存在足够的合格多候选比较机会。不得通过扩大半径、提高交通密度、重排候选或自动跳过已受控候选制造基线机会。

Phase 1 不开发预测模型、奖励或新选择器，不修复当前可疑行为，不开展 Oracle 分叉。若原样行为测试发现问题，记录事实与影响；修复需要另提变更并与原样基线分开实验。

证据分层：源码路径 → 无 CARLA 原样调用测试 → 短程动态事件轨迹 → 多路线统计。前一层不能替代后一层。原作者基线为 `f5bf5c81963e60a9520396447e23641e5844f55a`；插桩实现若获批会使用新 Commit，必须同时记录运行 SHA 与参考基线 SHA。

## 2. 事件单位与候选集合

必须同时记录世界 frame、环境 time_step、调用序号与 phase(reset/step)。当前选择每偶数环境步、受控数 <2 且 scenario_agent_learnable 才进入；frame_skip 使环境步不等于仿真帧。区分外层选择函数调用、通过 gate、实际候选函数调用、非空返回、有效返回车辆、新增接管六个分母。满额/奇数步的跳过不能算零候选。

| 名称 | 定义 | 是否原样过滤 |
|---|---|---|
| P0 actor_pool | DataProvider 全局 Actor 池的有序 ID 序列 | 来源，不等于 world.get_actors 全世界对象 |
| P_owner | 通过 scenario_actors/egos 映射标记当前 Ego 的 BVs/CBVs/达标旧 CBVs；另列其他槽位、其他 Ego、未知 | 仅归属投影；不能先过滤它再称基线行为 |
| C0 | P0 去当前 Ego 与当前 Ego 的 CBVs_reach_goal | 是，实际起点 |
| C1 distance | C0 排除中心三维 distance > radius，保留等于 | 是 |
| C2 lane | C1：若目标点或 Ego 任一不在 junction，则排除与目标 lane_id 异号者 | 是；准确使用 OR，非完整道路拓扑判断 |
| C3 interaction | C2 通过原 check_interaction(90,180) | 是 |
| C4 stuck | C3 通过原 check_CBV_BV_stuck(12m,15°) | 是，原函数最终返回列表 |
| U | C4 中不在当前 self.CBVs 的车辆 | 状态投影；原选择器没有先筛它 |
| D_strict | C4 中距离严格 <radius 的车辆 | rule-based 二次距离可选集合；attention 不套用该限制 |
| N_alt | gate 通过时，U ∩ D_strict | 若分别被 rule-based 返回则能进入新增分支的替代候选；不是原代码已经遍历的集合 |
| Q_shadow | N_alt 中归属当前 Ego 的背景车、所有槽位均未受控、背景激活完成，且状态有效的车辆 | 待冻结的实验合格集合；仅旁路标记，不能误称原代码条件 |
| selected | 原选择器真实返回的一个 ID 或 None | 原样行为，不替换为上述集合的最优 |
| new_control | selected 非空且原代码实际进入新注册分支并完成各步骤 | 实际结果，记录尝试与完成，不能仅凭 N_alt 非空推断 |

漏斗 C0→C4 保持原顺序及 first-failure continue 语义。P_owner、U、D_strict、Q_shadow 是正交投影，分别记数量/ID，不把它们拼成原代码不存在的线性漏斗。同车 owner 可能多重归属，必须记录 owner_set 和一致性异常；未知角色不得强行分配。

排除理由：self_ego、reached_goal、distance_gt_radius、opposite_lane_sign、no_interaction、blocked_by_old_cbv。状态不合格理由另列：already_controlled_current、controlled_other_slot、outside_owner、owner_unknown、background_unactivated、distance_equal_radius、invalid_or_missing_snapshot。严格等于按源码浮点实际比较；另输出原始距离与距阈值差，不用 epsilon 偷改行为。

## 3. 模块契约：输入、输出与字段

| 模块 | 输入与观察点 | 输出 | 必须字段 / 验收 |
|---|---|---|---|
| M0 运行身份 | 已批准配置、Git、模型/资源、进程与输出预检 | runs/<run_id>/manifest.json；本地/远程复核摘要 | schema_version、run_id、code_sha、baseline_sha、tree_sha、工作区状态、配置文件/解析参数/哈希、模型哈希、依赖/CARLA/地图版本、seed/TM seed与同步、dt、frame_skip、槽位、命令、开始/结束、退出码、是否完整 |
| M1 gate 与归属 | CBVs_selection 入口、原 gate 各谓词、DataProvider 的已有池/注册信息 | gate_event、ownership 投影 | env_id、ego_id、owner_set、role、active_cbv_ids_current/all_slots、time_step/frame、phase、gate_pass、skip_reason（可多项）、candidate_call_id；不因审计新增候选调用 |
| M2 候选漏斗 | get_CBV_candidates 原计算的中间量与分支 | candidate_event（摘要+逐车证据） | P0/C0..C4 的有序 IDs 与 count，first_reject_stage/reason，已计算的距离、road/lane/junction、相对角、ego_length、阻挡旧 CBV ID、阈值；未执行的检查记 not_evaluated |
| M3 选择与接管 | 原选择器返回前后、原 membership 判断、接管各调用 | selection_event、control_attempt/control_complete | method、candidate_order、selected_id、selected_already_controlled、N_alt/U/Q_shadow IDs、是否进入新分支、autopilot 命令、sensor 注册、DataProvider 迁移前后；遮挡机会条件见下 |
| M4 背景初始化/控制权 | reset、initialize_actors、activate_background_actors、update_behavior、原 set_autopilot/apply_control 位置 | 同车有序 lifecycle_event | actor/owner、unactivated membership、BVs/CBVs/reach_goal membership、phase、command、来源函数、pre/post、seq；autopilot_commanded 与 actual_owner 分开，后者无法证实时记 unknown |
| M5 退出/清理 | 原 terminated/truncated 计算后及清理前后 | exit_event、资源状态快照 | 两标志及各触发原因、处理先后、CBV 是否 pop、sensor stop/destroy、autopilot 指令、DataProvider 集合、actor_pool 存在、实际 actor alive（只有已有安全快照时）、final_disposition/unknown |
| M6 完整性与汇总 | 审计 JSONL 与 manifest（不需 CARLA/模型） | summary.json、summary.md、完整性错误清单 | 分层漏斗、gate/候选/选择/接管分母、N_alt≥2/Q_shadow≥2、遮挡事件、初始化冲突、双退出标志、unknown/missing/drop 数；逐层对账及运行完整性 |

每条记录公共字段：schema_version、run_id、event_seq、env_id、ego_id、actor_id（若适用）、world_frame、env_step、sim_time、phase、event_type、candidate_call_id/selection_id。按实际可观察字段记录，不能用墙钟时间决定策略行为。JSON 不允许 NaN；异常值保留 validity 与原因。运行结束有 footer/完成标志，异常结束/丢事件必须显式标记，不能作为有效零事件报告。

### 插桩无行为影响约束

- 默认关闭；启用路径通过未来独立审计入口的进程级参数控制，不修改现有 YAML 或 scripts/run.py 默认行为。具体实现另审。
- 复用原代码已经读取/计算的值，只拷贝 ID 与必要标量；不额外 tick、调用策略、采样 RNG、改候选顺序或重算 CARLA 查询。额外状态读取若不可避免必须单列，并纳入无影响验证，不能假称零开销。
- 为记录原因，不得对已被 continue 排除的车辆继续计算后续规则。多原因分析只能基于离线充分快照或明确的诊断模式，不能污染原样路径。
- 不保存活 Actor 引用到异步队列；只保存不可变快照。写入/序列化开销要统计，观察步内耗时变化。
- 日志失败不替换选择结果、不补跑选择；记录审计失效并令验收失败，不能静默丢弃后给出通过结论。默认关模式无输出。缓冲区满/写盘失败的运行终止策略在接入远程前明确；安全停止由获批外层执行器处理，不临时更改核心控制流程。

## 4. 三类关键行为的验证设计

### 已受控候选遮挡

固定 gate 已通过、当前 CBVs={A}、有序 candidates=[A,B]，A=5m、B=10m，B 未受控。调用真实 find_closest_vehicle 得 A，再调用真实 CBVs_selection：不新增 B、不会重选第二近车辆。记录 existing_selected=true、N_alt={B}、new_control=false。

对照 [B,A] 的不同距离结果仍为 A；令 A 距离大于 B 时应新增 B。等距另测顺序依赖。真实遮挡机会事件定义为 gate_pass ∧ selected∈self.CBVs_pre ∧ |N_alt|≥1 ∧ 未新增，不将“存在未受控”直接解释为损失边界带收益。是否机会损失由 Phase 2 回答。

### 背景初始化与控制归属

构造 reset 中选中的 A 同时属于 unactivated_actors，接管调用 autopilot(False)；后续 activate_background_actors 在 A<50m 时调用 autopilot(True)，并移出 unactivated。记录完整调用顺序、CBV 集合仍含 A 与后续 apply_control。断言的是指令竞争路径，不能只靠 Mock 声称 CARLA 实际控制结果。

对照背景已激活、距恰好50m、跨入50m，以及未选中背景车。动态阶段需记录同帧/相邻帧指令顺序、控制命令和可用真实状态；CARLA 未提供可信 autopilot getter 时不编造状态值。

### 双退出与清理

构造 terminated/truncated 四种组合，并对 reach_goal 成员、普通碰撞、actor_pool 存在/不存在、sensor 存在/不存在分别测试。双真时按原代码先 truncated，弹出 A 并恢复背景；terminated 后取不到 A，销毁路径可能跳过。精确断言集合迁移与调用次数，验证前置变量/传感器条件。

“未销毁”不自动等于泄漏：可能是恢复普通 BV 的语义；先提出实际状态与预期退出原因之间的差异，再由用户决定修复规范。额外检测已移除对象重复清理和跨槽位池不一致。

## 5. 本地回归用例（全部待实现）

| ID | 用例 | 原样预期 / 验收 |
|---|---|---|
| T01 | 距离 24.999 / 25 / 25.001m | 候选保留前两者，rule-based 只可选择第一者；使用可控坐标，另测含 z 的中心距离 |
| T02 | 等距 [A,B] 与 [B,A] | 同顺序重复稳定；换顺序换最先选中者，不误称独立于顺序 |
| T03 | 最近 A 已控，第二近 B 未控 | A 返回；不新增 B、不重选；日志给出遮挡机会 |
| T04 | 多候选，最近 B 未控 | 原调用顺序完成 B 接管，新增至多一辆 |
| T05 | gate 的三谓词与 reset/step | disabled、满两辆、奇数步不调用候选；reset 通过时记录 phase；区分跳过与空池 |
| T06 | junction OR 条件/车道符号 | 四种 junction 组合，异号只在两者均 junction 时不被该分支排除；不得改成 AND |
| T07 | 交互与阻挡边界 | 距离/角阈值的 ≥ 与 > 和原 continue 次序；记录 first-failure，不执行后续查询 |
| T08 | reset A 未激活，后续距<50m | False→True 指令可重现，A membership 原样保留；不先修复 |
| T09 | 背景50m及已完成激活 | 恰好50m不激活、严格内激活，已激活车不重复处理 |
| T10 | terminated/truncated 00/01/10/11 | 原处理顺序、销毁/释放、传感器与注册池变化准确；11 不被测试“修正” |
| T11 | 两个 Ego、其他 Ego Actor、owner未知/多重 | 全局池可见性如实保留；归属标签不改变实际候选 |
| T12 | returned None/空候选/已有达标CBV | 空池与25m-only返回None不同；达标旧CBV排除与普通截断后可重入分别记录 |
| T13 | rule-based 与 attention 分支 | 不给 attention 强加 <25m；用 stub encoder 验证真实返回与注册路径 |
| T14 | logger 关/开 | 相同快照下候选序列、选中、注册/清理调用及 RNG 状态相同；关闭无日志 |
| T15 | JSONL 完整、缺行、重复、截断、未知字段 | 汇总对账/版本校验；不完整不报通过、不报零事件 |
| T16 | frame_skip/槽位映射与幂等事件编号 | frame 与 env_step 分开、按 Ego/回合关联；不把跨运行 Actor ID 当同一车 |

测试必须调用真实基线函数/方法，依赖用作用域受控的轻量 CARLA/DataProvider/传感器 stub；不抄一份待测算法来证明自身。优先 Python 标准库 unittest，不新增全局依赖。若复杂模块导入使 stub 不可靠，先报告依赖问题，获批后使用项目环境，不擅自安装或改核心接口。最小阶段不运行 CARLA，不做网络调用。

## 6. 汇总与统计口径

- 按 Town/Scenario/Route/data_id/配置哈希/seed/槽位数/策略分组，报告独立运行、回合、路线以及各事件分母。
- 每次候选调用：|Cj| = |Cj+1| + 本阶段 first-failure 排除数；有序子序列保持；ID 不重复。P0 与 self/达标移除需可对账。
- 分别统计 N_alt≥2、Q_shadow≥2、多候选返回但无合格替代、仅已控、仅等25m、归属/初始化不明及遮挡机会，不把它们合并为“多候选”。
- 同一交互相邻帧高度相关；同时报告原始调用次数和按回合/交互窗口聚合的事件，聚合间隔待先导数据冻结。未来置信区间以路线/回合聚类，不将每帧当独立样本。
- 成功运行、失败/截断运行、日志不完整运行分开；自然流量与诊断配置分开；零事件路线完整报告。未覆盖 Town/Scenario 不外推。
- 汇总不加载模型、不执行 CARLA、不动态执行日志内容；只读原始记录，输出至本次唯一运行子目录。回传 summary.json/md 与 manifest、SHA-256 清单，原始日志留服务器。

## 7. 实施顺序与验收门槛

| 步骤 | 范围 | 验收 | 批准与停止条件 |
|---|---|---|---|
| S0 | 本轮文档与两端只读核验 | 同 SHA/tree；文档具备规则、未知项、字段与下一步 | 已完成；文档未提交 |
| S1 | 本地原样行为测试+schema 契约 | T01–T13 核心分支可重现；不改 production 源码，无 CARLA；实际通过/跳过/依赖限制透明 | 等待批准分支和列明测试文件；完成即停供审阅 |
| S2 | 本地默认关闭 observer、核心最小钩子、汇总器 | T14–T16 通过；每层对账；不改调用次数/顺序或 RNG；输出完整性与失败策略明确 | 另提逐文件 diff；不附带修复或调参 |
| S3 | 提交、推送、服务器指定 SHA 同步 | 用户批准后执行；两端清洁源码、同 SHA、模型/配置哈希齐备 | 不自动同步；任何分叉/不明修改停止 |
| S4 | 只读环境预检后批准短程实验 | 确定 CARLA/解释器/GPU/端口/路径边界与资源；唯一 run_id | 启动需另批地图、路线、seed、步数/回合、资源与停止条件 |
| S5 | 小规模日志开关对照 | 先以同设置重复估计噪声；序列、选中、接管/退出和评价差异在预注册容差内；报告首次分歧与耗时 | 超容差/日志丢失/越界风险即停止，不扩大评价 |
| S6 | 分层候选覆盖采样 | 分母完整、N_alt/Q_shadow 可比较事件可追溯，报告零事件与覆盖盲区 | 样本预算按先导事件率另批；不得自动启动大规模 |
| S7 | 评估能否进入 Phase 2 | 多候选有实际覆盖且重放条件可信；不足则调查时机/覆盖限制或缩小研究范围 | 无证据不开发预测算法；先讨论研究问题 |

短程历史路线仅为复验候选：`Scenario9_Town05_Town02_10x.json` 的 data_id80/Route12。Town 映射、Expert 策略、模型、完整配置和运行限额在运行前重核。本轮不给出可直接启动的实验命令。

## 8. 预计代码文件（未创建、未修改）

| 文件 | 后续目的 | 最早步骤 / 验收 |
|---|---|---|
| tests/cbv_audit/stubs.py | 有作用域隔离的 Actor/DataProvider/map/sensor stub | S1；调用真实方法，无真实 CARLA/网络 |
| tests/cbv_audit/test_baseline_selection.py | T01–T07、T11–T13 的原样选择与归属测试 | S1；原行为失败路径也作为证据，不修复 |
| tests/cbv_audit/test_baseline_lifecycle.py | T08–T10、T12 生命周期测试 | S1；精确断言指令顺序/最终集合 |
| tests/cbv_audit/test_audit_contract.py | 字段、对账、损坏记录契约测试 | S2；不完整运行不能通过 |
| experiments/phase1/audit_schema.md | 字段类型、缺失值和 schema_version 契约 | S1；由本计划收敛，无可执行工具 |
| frea/util/cbv_audit.py | 默认关闭 observer 与不可变事件序列化 | S2；无 RNG/控制调用，记录失败可观测 |
| frea/gym_carla/envs/utils.py | 在原计算处捕获候选漏斗值 | S2；不重算、不重排、不改变分支 |
| frea/gym_carla/envs/carla_env.py | gate、选择返回、接管与清理观察点 | S2；行为与关闭模式一致 |
| frea/scenario/scenario_definition/route_scenario.py | 背景创建/激活观察点 | S2；记录指令，不改初始化 |
| frea/scenario/scenario_manager/scenario_manager.py | 必要的行为更新/背景激活时序标记 | S2；已有观察点足够则不改 |
| tools/cbv_audit/summarize.py | 离线 JSONL 汇总、对账与摘要 | S2；不依赖 CARLA、模型或 pickle 执行 |
| tools/cbv_audit/run_audit.py | 未来显式启用审计与运行 manifest 的独立入口 | S2 后另审；不改原 CLI 默认，不包含自动安装/清理/同步 |

不改既有 YAML、原始选择策略、奖励或控制生命周期语义，不修改 .gitignore 或安装依赖。本表不是开发授权；用户批准的阶段/路径才可实施。未来若需新增 __init__.py 或其他辅助文件，应在实施前列入范围。

## 9. 下一轮最小任务

建议仅批准 S1：在笔记本新建独立分支 `codex/phase1-cbv-audit`，新增上表前三个测试文件和 `experiments/phase1/audit_schema.md`，优先证明已受控遮挡、25m、reset autopilot 指令竞争、双退出和跨槽位可见性；运行无需 CARLA 的本地测试并提交审阅结果。其余测试作为 S1 内按依赖可完成的扩展，任何未覆盖项明确列出。

不修改 FREA production 文件、不实现 observer、不提交推送、不连接服务器启动实验。S1 完成后由用户决定是否批准 S2 插桩开发；不得把一次测试授权扩展为完整 Phase 1 实验授权。
