# S2 旁路审计开发与离线验收

日期：2026-12-08（Asia/Shanghai）；状态：本地实现完成，等待用户审查，S2未提交、未推送、未部署服务器。

## 1. S1 保护与 Git

开工核验：`research/phase1-s1-characterization`，HEAD `f5bf5c81963e60a9520396447e23641e5844f55a`，恰好15个已知未跟踪文件，无tracked/staged差异，Git身份已有配置，无未知文件。按用户原文执行两个独立本地提交：

- `88821b1a8580304f78eb2988a078271e3b886ec5` — `docs: establish CBV research workflow and audit plan`，11个文档。
- `53c20f82b7da2e09ff5ee16e4509a4652ebd9d51` — `test: characterize baseline CBV selection and lifecycle`，S1三份测试代码与Schema。

从上述S1 HEAD创建 `research/phase1-s2-observability`。main和服务器不变；本轮不连接服务器、不修改remote/Git身份配置、不push。S2全部留工作区，运行SHA目前仍是S1提交，不能把未提交实现称为已冻结实验版本。

## 2. 插桩对应关系

原位置以S1提交源码为准；当前行号因插桩变化，使用方法名定位。所有观察点默认由get_audit()返回None关闭。

| 文件/原方法位置 | 原逻辑 | 记录位置与已有数据 | 增加API读取/顺序影响 |
|---|---|---|---|
| utils.py:513 get_CBV_candidates | 全局池，去自身/达标，距离→车道→交互→阻挡 | raw池前后、每个原分支和最终池；ID、原距离、真实首个排除理由、已有注册集合 | 无额外CARLA查询；距离表达式只计算一次并保存局部变量，原continue顺序不变 |
| utils.py:316 find_closest_vehicle | strict < 更新最近者 | 每次原distance计算后记录扫描顺序、距离、更新前min值 | 不重排、不额外计算距离，不改变return |
| carla_env.py:197 CBVs_selection | 原gate、原选择器、已有membership、新接管 | gate、final_selection、新分支入口、原autopilot返回后、注册完成后、已控跳过 | 不重选、不跳过已控者；原控制集合赋值与命令不变 |
| DataProvider:442 add_CBV | BVs→CBVs | 原迁移前/后snapshot，所有已有Ego归属及slot映射 | 仅读Python字典，不改归属，重复注册照常发生 |
| carla_env.py:231 reset | 建场景、生成背景、选CBV、warmup | 场景已创建后绑定episode/config/slot，reset事件 | 不增加world.tick/snapshot；仍允许原reset早接管 |
| route_scenario.py:150/167 | 生成未激活背景；<50m开启autopilot | 原生成注册完成后；原True命令和unactivated移除后 | 仅记录原命令，不移除已控车来修复竞争 |
| ScenarioManager:73 get_update | 由已有timestamp更新，策略控制后背景激活 | 使用已有timestamp建立before_tick上下文 | 无snapshot读取，原调用顺序不变 |
| AdvBehaviorSingle:86 update_behavior | 原CBV动作转换/apply_control | 原apply_control返回后记录持续控制事件 | 不替换动作、不记录伪造控制权 |
| carla_env.py:623/636/703 | 原flags，先truncated后terminated | 清理入口复制已计算flags，原分支入口和已执行sensor/autopilot动作后 | 不重新判断退出条件，保留双真时行为 |
| DataProvider:811 remove_actor_by_id | 原apply_batch销毁请求后移出本地池 | 请求前；保存同一次apply_batch已有返回，提取response actor_id/error | 调用次数和本地清理顺序不变；不查询Actor是否已销毁 |
| CarlaEnv.clean_up / scripts.run finally | 原回合清理/原运行异常处理 | 原清理后flush；finally close并记录runner是否正常返回 | 批量I/O仅安全边界；不吞原异常；close自身失败受保护 |

新增模块 `frea/util/cbv_audit.py`：安全观察方法、缓冲、会话/episode身份、最终状态、离线验证。测试loader只新增该真实模块加载，S1两份test文件原样保留。

## 3. 默认关闭、输出与故障

CLI新增 `--cbv_audit_enabled`（store_true/default=False）、`--cbv_audit_max_buffer`（默认100000事件），未修改任何YAML或算法配置。开启后输出 `runs/cbv_audit/<run_id>/events.jsonl` 与 `status.json`；已有/runs/忽略规则覆盖。路径在开始与实际写边界解析，限制在仓库runs且不能通过已有symlink逃逸。

关闭：不构造日志器、不分配UUID、不建目录/文件；只保留getter和if分支的CPU开销，无额外候选计算/Actor读取。开启：UUID使用OS熵，不消费Python/NumPy策略RNG。每条事件立即JSON序列化为独立字符串，不保存Actor引用；序列化CPU成本计入微基准。

缓冲满、JSON无效、元数据观察、路径或写盘失败不会向控制流程抛审计异常。首次stderr输出CBV_AUDIT_FAILED；healthy/error_count/first_error/dropped_events持续可检测；失败运行不能出具完整数据结论。缓冲不自动在决策路径落盘，达到上限即标记失效；不暗中删字段或重跑控制。需要更长回合时先评估事件预算并经批准调整缓冲。

原算法异常仍按原方式传播；attempt无success表示未观察到接管完成，不伪造失败或成功。run_end.execution_completed与审计healthy分开。status写失败时，即使JSONL看似有footer也不能通过校验。无fsync、无断电持久性保证；突然终止无footer应判无效。

## 4. Schema 与恢复能力

实际字段、类型、时机、来源、null语义见 [Schema](../experiments/phase1/audit_schema.md) 顶部S2节。raw/各规则passed或excluded/control_state_checked/final_selection/actual_activation分开；owner与control标签不会变成新增过滤。

借助selection_id/candidate_call_id，可以恢复原候选顺序、最近扫描、已有控制状态、选择返回、是否进入新注册分支、是否重试、实际注册结果。归属记录保留所有已注册Ego，unknown slot不强配；destroy多重归属时不捏造唯一Ego。

验证器检查：run/schema/连续seq、头尾、status闭合、持久化数量、pool长度、候选漏斗各层输入与有序first-failure对账。离线工具 `tools/cbv_audit/summarize.py` 输出各层总数、未控投影、排除原因、新接管、选中已有车、槽位等；不是Oracle或因果收益统计。

## 5. 测试结果

最终测试集：S1 16项原样回归 + S2 23项审计测试，共39项。最终正序39/39通过（1.516秒），同进程逆序39/39通过（1.380秒），零失败、零错误、零跳过。测试环境为既有Python3.12.16、NumPy、six、标准库unittest，无安装或环境配置变更。

双模式同输入比较返回值、候选有序ID、选择ID、各阶段控制/注册/传感器集合、autopilot与apply_control及清理调用序列、原异常类型/消息。覆盖：四种退出标志组合、reset、阈值/等距/道路/交互/阻挡、已控遮挡、跨槽位、控制调用异常、malformed cleanup异常、写盘失败。另验证默认关闭无实例/I/O/ID、无新增缓存读取或tick、RNG不变、序列和episode稳定、缓冲多批次无丢失、溢出/序列化/status失败、损坏/截断/漏斗不符拒绝、销毁返回带error而不声称销毁。

S1两份测试文件未修改；stubs.py仅增加cbv_audit真实模块加载。未运行tools/test_min_distance.py（需真实CARLA并生成Actor）。脚本CLI的opt-in属性用AST核验；未导入真实runner启动仿真。

实际CarlaEnv.clean_up已增加双模式对照：原清理调用序列一致，事件确实在该边界落盘，Ego清除后仍使用清理前安全保存的ID关联原episode。离线汇总工具也有独立测试。S2不暂存，最终工作区16个已跟踪文件修改、5个新增文件；旧Schema和项目状态按S2授权增补，S1历史保留。

## 6. 性能与完整性实测

方法：固定Ego与两辆候选，真实候选方法，5轮×1000调用。S1参考从Git精确读取完整utils模块在内存执行，仅用于计时对照，不复制/重写算法；正常测试调用当前仓库文件。可复现工具：`tools/cbv_audit/benchmark_offline.py`。

| 模式 | 每调用中位数 | 5轮范围 |
|---|---:|---:|
| S1 Git参考 | 14.084µs | 13.888—14.706µs |
| S2关闭 | 14.107µs | 13.845—14.293µs |
| S2开启 | 173.864µs | 170.925—174.906µs |

关闭/参考约1.002倍，范围重叠，不能宣称精确0.2%效应或零开销。开启/关闭约12.325倍，增加约159.76µs/候选调用，是明显相对开销；未删减字段。getter单独循环约64ns/次，另一次工具冒烟约43ns，均属本机微基准。不能据此推断CARLA实时性。

每轮1000候选调用写出16002事件（含run边界），最后一轮JSONL 14,128,951字节，批量close/写入约11.74ms（不含后续离线验证）。5轮数据均通过完整性校验；原始数据保留ignored runs。参考样本：`runs/cbv_audit/056ee94b1bad45da9e147fcf3f1091d9/events.jsonl`，配套status需一起保留。汇总验证raw3000、各规则后2000、未控投影2000、实际接管0，不能把2000称为接管。

工具另做100调用×1轮冒烟：1602事件，开启约171.16µs、关闭13.53µs，批量close约2.88ms。该单轮不替代五轮测量。测试临时目录仅清理本测试自己创建的文件，未删除既有数据或上述微基准日志。

开发中修正的测试/工具问题：基准Git源码解码明确UTF-8；一次新增测试插入位置导致NameError已修正；旧微基准footer缺后加的可选execution_completed时汇总改用null，不修改原始文件。生产选择/控制规则未为测试通过而改变。

## 7. 局限与下一步

- reset/after_tick frame_id不可安全得到，记null；before_tick用原timestamp，不能用旧帧代替当前帧。
- is_initialized是本run观测到的背景激活完成，不是动力学稳定或真实autopilot状态；其他Ego/未知背景来源保持null。
- 只有命令与API返回，没有真实控制仲裁或Actor销毁确认。S1达标零向量语义仍未验证。
- 部分失败尝试只有入口事件；原异常不被审计吞掉或补跑。审计完整与实验成功分开。
- 模型/资源哈希、服务器Python/CARLA、缓存/输出路径预检仍需S3准备；当前run_start不是完整实验manifest。
- 未验证自然事件频率、多候选覆盖、A/A、A/B、Oracle Gap或预测价值；已控遮挡和跨槽位等原行为均保留。
- 单进程同步缓冲；强制终止可能丢内存事件。多进程/多线程、长回合缓冲预算与原生运行开销需另验。

结论：已具备提交审查与制定服务器短程日志验证方案的离线条件。尚不具备本轮直接同步/启动条件：S2未提交、未推送，需用户审阅批准冻结SHA与同步，再完成环境/资源/路径预检并批准短程配置。显著开启开销应列为短程验收重点。
