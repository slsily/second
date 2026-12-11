# M1 机制与四组实验协议

日期2026-12-11。只完成本地开发/离线测试；本轮不连接服务器、不训练、不评价、不推送。原基线95e0ae3e32bf2eb540b827756aa4a8bce2292825，开发分支research/cbv-selection-v1。最终实现版本以本轮本地Commit为准，命令中的版本核对必须使用该完整SHA。

## 定义和变量隔离

令原get_CBV_candidates返回有序列表C，当前Ego控制集合S，半径R=25。定义B(C)为原find_closest_vehicle：只在d(c)<R内寻找最小距离，等距离保留先出现者，无结果返回None。

M0(C,S)=B(C)。M1先求b=B(C)：若b=None或b不属于S，返回b；若b属于S，再求u=B([c属于C且c不属于S])，u存在则返回u，否则返回b。原门控scenario_agent_learnable、len(CBVs)<2、time_step%2==0不变，每次最多接管1辆。无替代时返回原受控车，保持其nearby维护，不能返回None丢掉原维护行为。

真实调用链：CarlaRunner.run → 原train/eval循环 → VectorWrapper → CarlaEnv.reset/step_after_tick → CBVs_selection → get_CBV_candidates → find_closest_vehicle →（M1已控时，仅一次未控子列表回退）→ 原self.CBVs注册、autopilot(False)、sensor、DataProvider.add_CBV。原选择器与候选生成源码均未修改。

cbv_selection_mode与原CBV_selection不同：前者baseline（默认）/nearest_uncontrolled，后者仍rule-based/attention-based；M1仅允许rule-based，不能偷偷改变attention语义。配置由scripts/run.py CLI传入scenario_config，再经CarlaRunner.env_params进入CarlaEnv，train_scenario/eval共用。缺失新字段按baseline执行，__new__旧fixture同样兼容。

M1仅检查当前Ego的self.CBVs，不排除其他Ego拥有的车，不修复跨槽位重复注册；不处理背景初始化autopilot竞争、双退出状态或其他生命周期缺陷。测试明确保留跨槽位问题。奖励、HJR、PPO/GAE/网络/优化器算式、观测动作、阈值、容量2、选车频率、流量、Ego策略、接管/退出顺序均保留。

## 四组固定参数

| 组 | 选择模式 | CBV训练seed | 输出根目录 | 初始权重参照 |
|---|---|---:|---|---|
| M0_seed0 | baseline | 0 | runs/m1/M0_seed0 | 保存本组initialization.json |
| M0_seed1 | baseline | 1 | runs/m1/M0_seed1 | 保存本组initialization.json |
| M1_seed0 | nearest_uncontrolled | 0 | runs/m1/M1_seed0 | M0_seed0/initialization.json |
| M1_seed1 | nearest_uncontrolled | 1 | runs/m1/M1_seed1 | M0_seed1/initialization.json |

共用Town02、Scenario9_Town05_Town02_10x.json解析出的全部Town02场景/data_id（运行时写scenario_inventory.json），单Ego槽位、原Town02预算2000 Episode、原max_episode_step300（原pre-append终止语义保留）、训练traffic_intensity0.6、frame_skip1、dt0.1、Expert。仅取Town02是本轮推荐共同实验域，不宣称覆盖原两个Town的全部训练预算或泛化。

直接读取原fppo_adv_train.yaml，不复制/重设超参数：Actor/Critic dims=[256,256]，学习率各3e-4，buffer_capacity2048，batch_size256，train_repeat_times4，clip0.2，gamma0.98，lambda_gae0.98，entropy0.01，save_freq50。两种机制同Episode预算不等于同环境步、CBV样本或更新次数；这些差异必须报告，不能假称优化预算匹配。

固定HJR：seed0目录model.HJR.2000000.torch，SHA256 d9877d53dc5ace1a36692d929c976a63276b1dd58073dfd949628ba0ac76de62。CBV seed1仍强制HJR config seed0；加载明确指定episode2000000，并核验实际解析路径与哈希。HJR只沿用原eval调用，不训练。

## 从头训练及参数配对

run.py是原CarlaRunner的薄适配器，不复制训练/评价循环。训练输出根目录必须排他创建，存在即拒绝，禁止自动覆盖/删除。模型路径指向新组的models/；check_continue_training先检查任何历史*.torch并拒绝，再调用原方法的无checkpoint分支，保留原随机初始化及RNG消费次数（原缺模型分支会重建Actor/Critic）。不能直接跳过原load_model导致M0随机初始化序列改变。

初始化后保存Actor与Critic全部state_dict的按名称、dtype、shape和张量字节计算的SHA256。M1必须读取同seed的M0初始化证据，核对seed、完整源码Commit、原配置哈希、固定HJR哈希和两网参数哈希，任何不符在进入训练前拒绝。实际CUDA模型初始化尚未在本轮运行；服务器训练时强制校验才是实测证据，不把离线协议测试当作真实四网配对结果。M1启动前需要相应M0已生成initialization.json，不要求M0全部训练完才可启动；资源与端口分配另定。

PYTHONHASHSEED在进程启动前设置；原set_seed控制Python/NumPy/Torch，原fresh-start将Provider._rng设为1，之后每Episode原清理自增，M0/M1共用该协议。TM同步开启且seed设为对应训练seed，避免四组使用未声明的TM设置。这是四组共同实验协议，不宣称等于原仓库未显式设TM seed的运行环境。CARLA调度/浮点/交通交互仍可能不确定；CUDA未强制所有算子deterministic，不能保证轨迹完全重放。

## 日志、统计与目录

复用CBVAudit，训练默认summary_only=True，emit只更新有界Counter，不序列化逐事件JSON、不缓存高频事件，不创建events.jsonl。距离统计复用原筛选阶段的距离观察，既不额外读取Actor，也不额外读取Provider缓存。最后一轮候选距离映射在新候选调用及回合清理时重置，不能无界累积。完整审计的selection_decision包含selection_mode、original_nearest_id、original_nearest_is_controlled、uncontrolled_alternative_count（严格<25m）、m1_triggered（尝试回退）、m1_replaced、no_qualified_alternative、selected_vehicle_id；实际新增由原actual_activation事件记录，不能把选择当接管。

summary_only聚合按模式计数已控最近车、回退尝试/成功、无替代、替代候选出现次数、实际新增控制事件。聚合模式不保存每次Actor ID/顺序，不能代替完整JSONL回放；eval仍完整日志，通用CLI可显式--cbv_audit_enabled --cbv_audit_detail full。audit关闭不创建Logger/输出；summary不是带完整JSONL的正式审计运行，不能混入Phase A正式汇总。

| 产物 | 位置/语义 |
|---|---|
| CBV模型 | <组输出>/models/expert_rule-based_seed<seed>/Scenario9_Town02/model.fppo_adv.cbv.<episode>.torch |
| 原TensorBoard/log | <组输出>/logs/train_scenario/... |
| 版本/配置/模型身份 | manifest.json、scenario_inventory.json、initialization.json |
| 实际计数 | progress.json（每Episode边界原子更新，最终刷新）、status.json |
| 轻量选车统计 | audit/<audit_run_id>/aggregate.json 与status.json |

environment_steps为成功返回的单槽位VectorWrapper.step次数；observed_cbv_reward_entries为真实next_infos中的CBV奖励条目数；completed_trajectory_samples为原process_CBV_data返回的完整轨迹样本数，包含随后因长度<=10被原规则丢弃者；admitted_buffer_samples为原store中scenario_pos实际增加量，反映容量截断后的入缓冲数量。training_batches为真实buffer.get调用；optimizer_actor_steps/critic_steps为各原optimizer.step成功返回次数，不用理论公式估算。包装器只委托和计数，不改变参数、返回对象、调用次数或更新顺序。统计写盘失败标记telemetry_error，不在车辆路径强行退出，最终退出非零。

## 服务器准确命令（本轮未执行）

先批准推送/同步本轮本地Commit，核对SHA和干净状态，再分配GPU、独立CARLA0.9.16服务与端口。每组使用独立服务，避免已观察到的同一服务跨运行重载崩溃；不要从带安装目录chmod的wrapper启动。以下变量由后续资源分配给定，不默选GPU，不在本轮启动：

```bash
cd /home/keyan/WWJ/second
FREA_PYTHON=/home/keyan/miniconda3/envs/wwj_frea/bin/python
export PYTHONPATH=/home/keyan/WWJ/CARLA_0.9.16/PythonAPI/carla
: "${FREA_GPU:?请填写获批GPU编号}"
: "${CARLA_PORT:?请填写该组CARLA端口}"
: "${TM_PORT:?请填写该组TM端口}"
CUDA_VISIBLE_DEVICES="$FREA_GPU" PYTHONHASHSEED=0 "$FREA_PYTHON" -B experiments/m1/run.py --config experiments/m1/configs/M0_seed0.json --mode train_scenario --port "$CARLA_PORT" --tm-port "$TM_PORT"
CUDA_VISIBLE_DEVICES="$FREA_GPU" PYTHONHASHSEED=1 "$FREA_PYTHON" -B experiments/m1/run.py --config experiments/m1/configs/M0_seed1.json --mode train_scenario --port "$CARLA_PORT" --tm-port "$TM_PORT"
CUDA_VISIBLE_DEVICES="$FREA_GPU" PYTHONHASHSEED=0 "$FREA_PYTHON" -B experiments/m1/run.py --config experiments/m1/configs/M1_seed0.json --mode train_scenario --port "$CARLA_PORT" --tm-port "$TM_PORT"
CUDA_VISIBLE_DEVICES="$FREA_GPU" PYTHONHASHSEED=1 "$FREA_PYTHON" -B experiments/m1/run.py --config experiments/m1/configs/M1_seed1.json --mode train_scenario --port "$CARLA_PORT" --tm-port "$TM_PORT"
```

上述四行是独立命令模板，不是获批并行/启动计划；每行需各自设置端口/GPU并准备新的CARLA服务。组目录存在即拒绝，不能用删除旧结果换取重跑。推荐先做另行批准的短程train/eval接线验证，再启动2000回合；本轮不把命令准备描述为运行成功。

## 训练后统一评价

四组固定checkpoint2000，在相同Town02全部评价data_id上用Expert、固定HJR、各自M0/M1选择模式、单槽位、dt0.1、eval原交通密度0.3运行；eval独立新服务，每组共用评估seed100..104。训练seed只用于模型目录定位，eval的全局/Provider/TM seed独立用同一eval seed，避免把seed0/1训练组的环境评估分布混淆。

```bash
CUDA_VISIBLE_DEVICES="$FREA_GPU" PYTHONHASHSEED=100 "$FREA_PYTHON" -B experiments/m1/run.py --config experiments/m1/configs/M0_seed0.json --mode eval --checkpoint-episode 2000 --eval-seed 100 --port "$CARLA_PORT" --tm-port "$TM_PORT"
```

其他组仅替换配置文件，其他eval seed同时改PYTHONHASHSEED与--eval-seed。缺指定checkpoint即拒绝随机fallback；输出<训练组>/evaluations/<uuid>/，不覆盖训练。当前入口采用原eval循环与完整审计，不冒充Phase A的单Episoderun_complete协议；现成严格单EpisodeSupervisor仍保留，跨组受限评价扩展不在本轮范围。

评价至少报告原final_score/collision等指标、步数、候选/接管分母、M1触发与无替代比例、不可行与边界带指标（须事先明确可用数据和定义）。按training seed配对、evaluation seed分层；两训练seed仅初步探索，不能凭2个重复宣称统计显著。当前Town02评价与训练场景重叠，只作域内效果；留出路线/跨Town泛化协议另行确定，不能把它当泛化结论。
