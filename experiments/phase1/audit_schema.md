# Phase 1 审计数据契约（S1 草案）

日期：2026-12-08；schema_version：`phase1-cbv/0.1-draft`。
本文件定义未来 S2 数据，不包含日志实现，不表示已经产生服务器实验数据。

## 1. 证据单位与记录形态

建议未来输出 UTF-8 JSONL，一行一个不可变事件；每条包含公共字段与所属 event_type 的字段。manifest 保存配置、资源和版本；事件通过 run_id 关联。不存在的字段与未知值不能混淆：固定公共键保留，未知用 null 并给 unknown_reason；尚未执行的阶段用 not_evaluated，不能当作通过或排除。禁止 JSON NaN/Infinity；不存活 Actor 引用。

event_type 取 `run_start / selection_gate / candidate_snapshot / selection_result / activation_attempt / activation_result / lifecycle / cleanup_result / run_end / audit_error`。空候选也必须有 gate/candidate summary；没有通过 gate 的事件不能统计为零候选。

## 2. 必需公共字段

| 字段 | 类型 | 定义与产生时机 | null 规则 |
|---|---|---|---|
| schema_version | string | 每条事件的契约版本 | 不允许 |
| run_id | string | 运行前创建的唯一身份；关联 manifest，不用它替代代码 SHA | 不允许 |
| event_seq | integer >=0 | 进程内递增序号；每次捕获事件分配 | 不允许，不得重复 |
| event_type | string enum | 捕获点的事件类型 | 不允许 |
| scenario_id | integer | 解析后的实际场景 ID，运行配置确定后写入 | 无场景的 run/error 事件可 null 并说明；候选事件不允许 |
| route_id | integer/string | 配置中的路线身份，保留原始类型 | 同上；不能仅靠 data_id 推断 |
| data_id | integer/string | 当前配置记录的 ID；必须和配置文件哈希联合解释 | 同上 |
| frame_id | integer | 捕获时已知 CARLA world frame，不额外 tick 获取 | reset 前/不可得可 null，注明来源和原因 |
| env_step | integer >=0 | 当前环境步，和 frame_id 分开 | 无环境的事件可 null |
| sim_time | number | 已有仿真时间戳，单位秒 | reset 前/未知可 null |
| phase | string enum | pre_reset/reset/before_tick/after_tick/cleanup/run | 不允许 |
| env_id | integer/string | 当前环境槽位 | 全局运行事件可 null |
| ego_id | integer | 当前 Ego Actor ID，运行内身份 | Ego 尚未创建或全局事件可 null |
| selection_id | string | 一次选择入口身份；关联 gate、候选、选择与接管 | 非选择相关事件可 null |
| candidate_call_id | string | 真实调用 get_CBV_candidates 的身份 | gate 未通过或非候选事件可 null |
| unknown_reason | string/null | 字段未知或不可观测的原因 | 无未知值可 null；unknown 状态须非空 |

Actor ID 只在 run 内有效。跨运行配对还需 actor_spawn_key（槽位/生成序号/蓝图/初始状态身份），不能直接比较数字 ID。

## 3. 候选、选择、接管字段

| 字段 | 类型 | 定义与产生时机 | null 规则 |
|---|---|---|---|
| candidate_id | integer | 当前逐车记录的 Actor ID；候选快照/状态/选择关联 | summary/无车辆事件可 null |
| candidate_distance | number >=0 | 原代码计算的 Ego/车辆中心三维距离，单位 m；不是 bbox 最近距离 | 该检查未执行或无候选可 null，不为日志额外查询 |
| radius | number >0 | 当前调用实际搜索半径 | 非选择事件可 null；候选事件不允许 |
| candidate_stage | string enum | actor_pool/owner_projection/base_exclusions/distance/lane/interaction/stuck/uncontrolled_projection/strict_distance_projection/qualified_shadow | 非逐候选事件可 null |
| stage_result | string enum | pass/excluded/not_evaluated/unknown；当前阶段已有原计算的结果 | 非逐候选事件可 null |
| exclusion_reason | string enum/null | 第一个真实排除分支：self_ego/reached_goal/distance_gt_radius/opposite_lane_sign/no_interaction/blocked_by_old_cbv | 未排除、未执行可 null；unknown 不能写成通过 |
| ineligibility_reasons | array[string] | 旁路标签：already_controlled_current/controlled_other_slot/outside_owner/owner_unknown/background_unactivated/distance_equal_radius/invalid_snapshot | 无标签用 []；不冒充基线排除规则 |
| owner_ego_ids | array[integer] | 从现有注册池读取的全部归属；多重归属也保留 | 未知可 null 并说明；无归属用 [] |
| actor_role | string enum | ego/bv/cbv/reached_goal/unknown；同时保留各集合 membership，角色可冲突 | 无车辆可 null |
| is_controlled | boolean/null | 当前 Ego 的 self.CBVs 在该捕获点是否含该车；仅注册状态 | 未能读取可 null；不是实际控制权证明 |
| is_controlled_any_slot | boolean/null | 所有可见槽位的 CBVs 是否包含该车 | 无全局快照可 null |
| is_initialized | boolean/null | 本契约指已完成背景激活：有 owner 背景生成证据且不在其 unactivated_actors 中 | 其他 Ego、未知归属或缺生成记录必须 null；不能只凭不在列表就置 true |
| selected_vehicle_id | integer/null | 原选择器实际返回 ID；在选择器返回时记录 | 明确返回 None 时为 null；另用 selection_status 区分未执行 |
| selection_status | string enum | not_run/returned_none/returned_actor/error | 非选择事件可 null |
| gate_pass | boolean/null | 原 learnable/数量/偶数步 gate 的实际结果 | 非选择事件可 null |
| gate_skip_reasons | array[string] | not_learnable/full_slots/odd_step；可有多个 | 通过时 [] |
| selection_method | string | 原配置 rule-based/attention-based | 未指定可 null；选择事件必须有 |
| activation_success | boolean/null | 原新增分支完成关闭 autopilot 指令、传感器注册和 DataProvider 注册的可观测结果 | 未尝试（含已控返回）为 null；失败为 false、完整为 true；不代表真实 TM 仲裁成功 |
| activation_status | string enum | not_attempted_existing/not_attempted_none/attempted/completed/failed/unknown | 非接管事件可 null；结合 success 消除歧义 |
| candidate_order | array[integer] | 原候选返回顺序；不排序或去重后伪称原顺序 | 非摘要事件可 null；空候选 [] |
| stage_ids / stage_counts | object | 各真实漏斗阶段有序 ID 与长度；旁路投影使用不同键 | 非摘要事件可 null；缺阶段 not_evaluated，不能写零 |

重要：原样漏斗为全局池→去自身/本 Ego 达标旧 CBV→距离→车道→交互→阻挡。owner、未受控、初始化、严格距离属于额外状态投影；不改变真实输入或候选顺序。

N_alt 为 gate 通过时，原返回列表中不在当前 self.CBVs 且距离严格小于半径的集合，仅对应 rule-based 的替代新增分支条件。Q_shadow 另加背景归属、全槽位未控、初始化等约束，是待冻结的实验合格集合。attention 不强套严格距离过滤。两者非空不能证明发生了实际接管。

## 4. 生命周期、autopilot 与退出

| 字段 | 类型 | 定义与产生时机 | null 规则 |
|---|---|---|---|
| lifecycle_event | string enum | spawned_unactivated/cbv_registered/autopilot_command/apply_control/reached_goal/exit_flags/sensor_stopped/sensor_destroyed/released_bv/actor_destroy_requested/cleanup_complete | 非生命周期事件可 null |
| autopilot_state | string enum | commanded_on/commanded_off/observed_on/observed_off/unknown | 有车但无法观察时写 unknown；非车辆事件可 null |
| autopilot_state_source | string enum | command/verified_runtime_observation/unknown | 和 state 配对；命令不能自动升级成 observed |
| autopilot_command | boolean/null | 原 set_autopilot(enabled) 的参数 | 没有相关命令为 null |
| command_source | string | 真实发命令函数与源码位置 | 无命令可 null |
| tm_port | integer | 指令所用 Traffic Manager 端口 | 无指令或未知可 null |
| state_before / state_after | object | 当前/所有槽位 CBVs、BVs、reach_goal、unactivated、sensor 与 actor_pool membership | 缺失项为 null 并说明，不以 Mock state 当真实仿真观测 |
| terminated / truncated | boolean/null | 本次真实退出标志，保留双真 | 非退出事件或计算失败可 null |
| exit_reasons | array[string] | collision/reached_goal/scenario_stopped/no_interaction/blocked；保留计算证据 | 未触发 []，无法计算则 null |
| cleanup_order | array[string] | 实际执行分支和动作顺序，区别判断入口和成功处理 | 非清理事件可 null |
| final_disposition | string enum | still_cbv/released_bv/reached_goal_bv/destroy_requested/unknown | 无车辆可 null；发销毁命令不直接等于确认销毁 |
| actual_control_owner | string enum | cbv_policy/traffic_manager/unknown | 无可信运行时证据为 unknown；本 S1 的 stub 不能证明它 |

## 5. 运行 manifest 与一致性校验

manifest 至少含运行完整 SHA、作者 baseline_sha、tree_sha、分支、工作区状态、配置文件路径/哈希/解析后参数、模型哈希、依赖/地图/CARLA 版本、种子与 TM 设置、固定步长、frame_skip、槽位数、完整命令、输出根路径、开始结束时间和退出状态。未获批运行不生成真实 manifest。

候选 stage_counts 必须等于 stage_ids 长度；下一层是上一层的有序子序列；first-failure 排除数可逐层对账。选择 None、已有 CBV 返回和新增成功分开计数。run_end 标注事件总数/丢失/写入错误/完整性；缺 footer、缺 seq、重复或未知 schema 不得作为有效零事件运行。相邻帧不当作独立统计样本。

## 6. S1 原样行为证据与复现

仅新增三份测试代码和本文件；原来的 11 个 Markdown 保留原内容，不在本轮扩展其他文件。分支 `research/phase1-s1-characterization`；参考 HEAD `f5bf5c81963e60a9520396447e23641e5844f55a`；测试尚未提交，不能当作该 SHA 已包含这些测试。

运行要求：Python >=3.11（使用 unittest.TestCase.enterContext），真实 NumPy 与 six；无需 pytest、Torch、Gym 安装或 CARLA。默认 python 当前为3.7.4，不作为本套测试解释器。已使用现有 Python3.12.16，无安装/升级环境。

```powershell
& 'C:/Users/Administrator/.codex/skill-envs/academic-writing/Scripts/python.exe' -B -m unittest discover -s tests/cbv_audit -v
```

不带该绝对路径时，也可用满足要求的既有解释器执行同样 unittest 命令。`-B` 避免生产树和测试树产生字节码。模块 loader 用 importlib 加载整个真实文件，不提取源码、不复制算法；临时替代外部 imports/构造边界，退出后恢复替代模块名，真实 NumPy 延迟导入保留。

| Case | 固定输入 | 观察结果（确定性外部对象下的真实方法调用） | 源码 |
|---|---|---|---|
| 1 | 24.999/25/25.001m | 候选保留前两者；最近选择与新注册只发生在24.999m | utils.py:get_CBV_candidates:513、find_closest_vehicle:316；carla_env.py:CBVs_selection:197 |
| 2 | A/B同为10m，交换池插入顺序，每次重复3次 | 候选保持池顺序；总选最先出现者 | utils.py:513、316 |
| 3 | A=5m已控、B=10m未控，当前仅一辆CBV | 返回A；选择器只调用一次，无B接管、无新传感器或autopilot命令；B更近时可接管作为对照 | carla_env.py:197；DataProvider.add_CBV:442 |
| 4 | 第二Ego=20m，其CBV=5m | 另一Ego及其CBV均可见；可将该车同时注册到两个Ego的CBVs集合 | utils.py:513；carla_env.py:197；DataProvider.add_CBV:442 |
| 5 | reset生成未激活A=5m，warm_up=0，后续真实manager.get_update | reset先False→挂传感器→world设置；后续apply_control→True；CBV仍注册，unactivated移除 | CarlaEnv.reset:231；RouteScenario.initialize_actors:150、activate_background_actors:167；ScenarioManager.get_update:73；AdvBehaviorSingle.update_behavior:96 |
| 6 | 已接管A碰撞且scenario.running=False | 两标志实际均True；先清理传感器并恢复BV，后terminated取不到对象，不发actor销毁；重复清理无重复动作。只有terminated的对照会发销毁 | carla_env.py:_get_CBVs_terminated:623、_get_CBVs_truncated:636、_remove_and_clean_CBV:703、_remove_CBV_sensor:691 |
| 7 | 新接管A，连续2次策略动作，再单独截断和重入 | BVs→CBVs，apply_control两次，退出恢复BV，退出后不再发策略动作，可重新选入；达标奖励标记和隔离terminated-only清理另测 | AdvBehaviorSingle.update_behavior/convert_actions；CarlaEnv.CBVs_selection/_get_scenario_reward/_remove_and_clean_CBV；DataProvider集合迁移 |

额外对照覆盖 gate 三条件、车道 junction OR、达标旧车排除/阻挡及50m严格边界。source_provenance 测试校验所执行 code object 的真实文件路径。

### 测试开发中的失败及解释

- 首次导入隔离错误：全量恢复 sys.modules 意外移除 NumPy 扩展，导致后续导入错误。仅修改 stubs 的模块恢复范围，未改生产代码。
- 初始达标后车预期不完整：B距旧达标A为5m时，真实阻挡过滤返回空。改为断言该实际结果，并将B移到旧A之外15m作对照；不是跳过原阻挡函数。
- 达标A会出现在其自身的 reach_goal 集合，随后完整 truncated 计算可能对自身计算零向量夹角。stub 拒绝发明 CARLA 零向量语义，因此该额外路径未完整验证；达标清理测试显式输入 truncated=False，仅确认隔离 terminated-only 分支，不声称真实达标后必然仅terminated。

尚未验证：真实CARLA/TM控制仲裁与实际销毁确认；上述零向量语义；自然路线事件率、多候选覆盖、A/A、A/B、Oracle Gap、边界带机会损失、预测/生命周期优化收益。旧工具 tools/test_min_distance.py 需要真实CARLA并生成车辆，不在本轮授权下运行；未发现可直接复用的离线原有单元测试。

S1 支持进入待批准的 S2 默认关闭旁路日志开发：目标是观测原样行为与实际频率，不能在插桩中附带修复。S1 不授权远程部署或仿真实验。

### 本轮最终验收记录

- 标准命令：16个测试全部通过，0失败、0错误、0跳过（最终标准运行约0.377秒）。这是特征测试通过，不表示被测原行为已修复。
- 导入隔离复核：同一Python进程先正序再逆序，各16个测试全部通过（约0.753/0.267秒），用于验证先前模块隔离错误已消除；不是CARLA确定性实验。
- 正序轮运行时 code-object 追踪：真实 get_CBV_candidates 35次、find_closest_vehicle 24次、CBVs_selection 17次、reset 1次、initialize_actors 1次、activate_background_actors 3次、get_update 1次、update_behavior 4次、_remove_and_clean_CBV 5次；还执行了真实DataProvider迁移/销毁方法。计数属于整个测试轮，不是自然场景事件率。
- `git diff HEAD --exit-code` 与 staged diff 均为空；没有生产代码或既有受跟踪文件修改。旧11个文档SHA-256与开工时完全一致。
- 工作区：旧11个文档+本轮4个文件，共15个未跟踪文件；无提交、推送、stash、reset、clean，无服务器连接或实验。分支已按用户授权创建，HEAD未变化。
- 原有 tools/test_min_distance.py 未运行，原因是需要真实CARLA且会生成Actor；未发现其他与本改动相关的安全离线原有单元测试。没有安装pytest、修改依赖或创建日志工具。
