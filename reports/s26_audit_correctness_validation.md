# S2.6 审计正确性修复与回归

日期：2026-12-08；仅笔记本工作区修改。分支 research/phase1-s2-observability，HEAD仍为53c20f82b7da2e09ff5ee16e4509a4652ebd9d51；未冻结、提交、推送、连接服务器或启动CARLA。

## 根因与修复

| 问题 | 根因 | 修复与保留行为 |
|---|---|---|
| P2-1 | env_step在选择时bind刷新，原环境之后自增；before_update只刷新frame/time，持续控制继承旧步数 | 环境调用manager时仅在审计开启分支显式传递当前步数；manager的可选参数默认None。after_tick/退出/清理从当前env读取，缺失为null。reset不继承旧episode的step/frame/time。不新增tick或状态查询 |
| P2-2 | 只插桩remove_actor_by_id，漏掉VectorWrapper→DataProvider.clean_up_after_episode的apply_batch_sync及最终clean_up同类路径 | 在原构造batch处收集相同Actor ID，在原API调用处记录单条批量请求、数量、返回/原RuntimeError异常。原is_alive遍历、API次数、超时吞掉/其他异常重抛、本地池清理及seed更新顺序不变 |
| P2-3 | close写健康status后仍可emit；丢失只更新内存，二次close直接返回 | 关闭后事件/观察调用明确失效、报警且不再分配上下文；粘性INVALID + unhealthy status + JSONL尾部三级持久化路径。验证器拒绝INVALID，重复close不恢复健康；正常重复close/flush幂等 |

manager的 `get_update(timestamp, scenario_action, audit_env_step=None)` 仅增加可选审计参数。关闭审计仍按原两个实参调用；原场景行为更新和背景激活顺序未变。未修改选择、autopilot、退出判断、训练/评价算法或YAML。

## 请求与销毁语义

每次API调用有唯一destroy_request_id及single/batch标签；一批N辆只产生一条请求事件，不重复拆成N条单车请求。已经经单车原路径从pool移除的车辆不再进入下一批，审计不额外去重/隐藏真实请求。返回事件与请求共用ID。批量响应含error仍只是请求返回；日志不宣称车辆已在CARLA销毁。

当原调用RuntimeError包含time-out，原代码继续清理，审计记录异常；其他RuntimeError仍重抛。ValueError等原先未捕获的异常也仍传播，只有请求而没有返回事件是明确的未完成证据。观察方法异常经审计guard处理，不阻止原API或原清理。

## 关闭与存储故障边界

正常close后：文件可验收、重复close不增事件。非法关闭后调用：dropped/error状态明确；成功创建INVALID后标记永不自动撤销，文件内容为空也拒绝。创建标记及修改status都失败时，还尝试追加无法被当作正常footer解析的失效尾部。部分落盘也不会伪造健康事件序列。

所有写通道同时被存储拒绝时，软件不可能保证更改既有健康文件。此情况有专门故障注入：不向FREA抛审计异常，healthy=False、invalidation_persisted=False、stderr明确报警；但旧文件单独交给summarize仍可能通过，因为该工具无法读取未持久化的内存状态。这一物理限制不能用测试通过掩盖。冻结验收若要求覆盖该情形，必须增加外层运行监督/失败证据；本轮不擅自扩大生命周期或开发服务器执行器。

## 新增20项专项测试

`tests/cbv_audit/test_audit_correctness.py`，调用真实生产方法和审计模块，外部依赖沿用S1 fixture。

| 分组 | 数量 | 覆盖 |
|---|---:|---|
| P2-1 | 5 | 真实step_before_tick连续0/1/2；manager缺上下文为null；env无time_step为null；真实reset不沿用99/旧帧；after_tick/退出/清理刷新 |
| P2-2 | 6 | 实际多Actor批量ID/数量/响应；单车后批量不重复；审计失败不改清理；timeout/fatal/其他异常双模式；全局clean_up；空batch与无client |
| 内存 | 2 | 成功回合后全部映射归零；20回合反复复用Ego ID，cache与buffer回收、历史事件完整、请求/候选call ID不重用 |
| P2-3 | 7 | 正常/重复close；粘性marker与summary拒绝；旧status仍健康但marker存在；status回退；JSONL回退；全写失败显式报警/有界错误样本；关闭后钩子不改控制或增长上下文 |

新增专项开发中发现首回合Fixture重复注册相同ID使缓存命中旧对象；修复仅在新测试首轮复用setUp的Fixture，随后各轮均由真实Provider清理，未改生产算法或原39项测试。另为内存回收后ID唯一性加入run级candidate_call_seq，避免回合计数归零造成不同回合合并。

## 实际运行结果

使用既有Python3.12.16，`-B`，标准库unittest；不安装依赖。测试临时文件均在本测试专用的 `runs/s2-test-*` / `runs/s26-test-*`，TemporaryDirectory仅清理自身目录。

| 运行 | 数量 | 结果 | 时间 |
|---|---:|---|---:|
| 原S1 | 16 | 全通过，零跳过 | 0.476s |
| 原S2 | 23 | 全通过，零跳过 | 1.247s |
| 新专项 | 20 | 全通过，零跳过 | 0.875s |
| 完整正序 | 59 | 全通过，零跳过 | 2.414s |
| 同进程完整逆序 | 59 | 全通过，零跳过 | 2.413s |

以上177次测试执行全部零失败、零错误。既有runs/cbv_audit下12个实验文件执行前后SHA-256完全一致。原S1两份测试和原S2 23项测试源码未修改。旧S2微基准未重跑，约160µs增量不能当作本轮改动后的新测量。

## Logger内存生命周期

| 信息 | 创建/写入 | 释放/保留 | 原因 |
|---|---|---|---|
| contexts | reset/bind/boundary，当前Ego/episode标量上下文 | 原Provider完成全局回合清理后clear；close也clear | 多槽位结束前保留，批量请求需归属/episode证据；不存活env引用 |
| selections / candidate_calls | 当前回合选择/候选调用 | episode_end/close clear | 不是运行历史仓库 |
| actor_owners | spawn/register时ID列表 | 单车原pool移除后retire；batch结束/close clear | 响应落入缓冲后不需长期保留；不声称真正销毁 |
| background / initialized | spawn/原背景激活时ID对 | 单车retire及全回合结束/close clear | 只需要当前回合的初始化证据 |
| event_seq / candidate_call_seq / destroy_request_seq | run级标量序号 | 整个run保留 | 跨回合唯一性，非无界历史映射 |
| buffer | 事件立即序列化为字符串，无Actor引用 | 成功flush清空；失败时有界保留 | 最多max_buffer条，不是按字节硬限额；失败缓冲供诊断，不能当有效数据 |
| failure状态 | first_error、标量计数、最多8条invalidation_errors | run内保留 | 明确失败且错误样本不随关闭后多次调用无界增长 |

20回合验证每次结束contexts/owners/selections/calls/background/initialized/buffer均为0，历史事件与跨回合ID可完整校验。这证明特定确定性路径的缓存回收，不是进程RSS稳定或大规模CARLA内存测量。

## 本轮文件范围与判断

代码修改仅4处既有文件：frea/util/cbv_audit.py、carla_env.py、scenario_manager.py、carla_data_provider.py；新增专项测试1份。增补Schema、NOW/DECISIONS/OPEN_QUESTIONS/PLANS/task_plan/notes及本报告，保留原S2所有修改。没有改S1测试、原S2测试、utils选择逻辑、CLI、YAML或模型。

建议进入修复后冻结前复审，本轮不执行冻结。常规与部分存储故障路径的三个P2已覆盖；若冻结要求“所有存储写入同时失败时，单靠旧日志也必须自动拒绝”，当前单进程文件机制不能满足，需用户确认外层失败验收方案。

最终Git复核：16个tracked修改、7个新增，无staged内容；相对开工新增仅专项测试与本报告，其余保留原S2修改并增补获批内容。语法、编码、Markdown链接与git diff --check通过，无YAML变更；未提交、推送或切换分支。
