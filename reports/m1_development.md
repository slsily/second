# M1 本地开发交付

日期2026-12-11。基线95e0ae3e32bf2eb540b827756aa4a8bce2292825；分支research/cbv-selection-v1。原3份未提交实验文档完整保留并合并。未连接服务器、未训练/评价、未推送；本轮本地Commit由Git日志和最终交付给出，避免文档自引用SHA。

最终验收：原95项+新增23项，共118项，同进程正序118/118（11.109秒）、逆序118/118（10.735秒），零失败/错误/跳过。新增范围覆盖用户列出的10类要求，并增加跨槽位缺陷保留、attention/M1拒绝、汇总有界/缓存释放、历史模型拒绝、配对身份不符、真实CarlaRunner配置透传和训练计数/写入故障。旧S1/S2/S2.6/Phase A测试文件未修改；Python3.7语法解析及4份JSON配置检查通过，训练入口--help无需CARLA/Torch即可运行。

新增8个文件：experiments/m1/run.py、experiments/m1/README.md、experiments/m1/configs/{M0_seed0,M0_seed1,M1_seed0,M1_seed1}.json、tests/cbv_audit/test_m1_selection.py、reports/m1_development.md。修改10个既有文件：frea/gym_carla/envs/carla_env.py、frea/carla_runner.py、frea/util/cbv_audit.py、scripts/run.py、AGENTS.md、NOW.md、DECISIONS.md、PLANS.md、experiments/phase1/audit_schema.md、reports/2026-12-10_gpu5_smoke.md。后三轮历史文档合并保留，不覆盖原始数据。运行模型/数据不进入提交。

数学定义、真实调用链、完整参数/目录与服务器命令见[实验协议](../experiments/m1/README.md)。M1仅在原最近车属于当前Ego控制集合时回退到未控子列表的原选择器；找不到时保持原车，默认M0不变。不将它称为有限时域边界带预测的最终方案。

修改生产路径：carla_env.py（最小回退及审计字段）、carla_runner.py（配置透传）、scripts/run.py（默认baseline选项与训练聚合开关）、cbv_audit.py（距离观察复用、有界聚合和回合释放）。未改get_CBV_candidates/find_closest_vehicle源码，未改PPO/GAE/奖励/HJR/Actor/Critic/优化器逻辑或任何原YAML。experiments/m1/run.py仅适配原循环、从头训练/初始化哈希见证/固定HJR/统计；新增4份JSON计划、23项M1测试和协议文档。NOW/DECISIONS/PLANS/Schema记录本轮知识。

已验证：固定外部对象下真实FREA方法可以消除当前Ego的已控遮挡；未控最近车保持原行为；无替代仍维护旧车；多候选取最近、等距保序、严格25m、满槽/频率门控保留、train/eval真实CarlaRunner配置透传、日志开关不改行为/缓存读取次数、跨槽位问题明确不修复。aggregate只计数、无JSONL和高频缓冲，距离缓存回合释放；训练计数器记录原操作而不改返回，写失败显式可见。四组计划共用HJR/Town02/原超参数；历史模型拒绝、同seed初始参数证据不符拒绝。

开发中一次原回归揭示“审计额外读取缓存距离”，已改为复用候选阶段观察，未改原测试规避；另一次新跨槽位fixture缺少Ego注册，修正仅在新测试。保留这些诊断原因，不将测试环境失败作为算法结论。

尚未验证：真实CARLA的M1接管、长程训练稳定性/开销、真实Torch初始参数配对、TM/CARLA完全确定性、模型效果/边界测试收益。服务器的95e0ae3冒烟只证明M0旧工程链路，不是M1动态验证。本轮不声称四组已训练或M1提高场景质量。

风险：单Ego用于隔离已知跨槽位缺陷，不能推广多Ego；已知背景autopilot/双退出问题保留且可能与M1更频繁接管交互。相同Episode数不等于相同CBV样本/优化次数，必须结合进度计数分析。summary_only非完整审计，训练统计不能送入要求JSONL的严格汇总器。执行前需要批准新SHA同步与资源分配；四组的每个入口实例只处理一个Town，避免跨Town自动继续和初始权重混淆。
