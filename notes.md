# 本轮证据记录

日期：2026-12-08；本文件是本轮事实索引，长期规则以 AGENTS 与 knowledge 为准。

| 证据 | 结果 | 限制 |
|---|---|---|
| 本地 pwd / rev-parse / status / remote / branch -vv | 根目录正确，main@f5bf5c8，tree 5265fe8，初始干净，origin/main tracking | 未执行 fetch，不代表远程服务最新 tip |
| 远程相同 Git 检查 | /home/keyan/WWJ/second，main，同完整 SHA/tree，干净，仅 origin | 不是模型、依赖、ignored 数据一致性核验 |
| 远程 git config 与 untracked/diff 检查 | 无 main tracking，无非忽略未跟踪文件，staged/unstaged diff 均空 | ignored 输出未枚举/删除 |
| 本地文档搜索 | 请求的根文档、knowledge/reports 等未发现 | 不覆盖已有 README |
| 远程 maxdepth=3 项目知识文档搜索 | 未发现指定名称/knowledge Markdown | 不宣称检查了仓库外的文档 |
| SSH 初始失败 | 裸别名未解析；显式参数受限环境首次无密钥访问 | 经审批使用已有密钥/known_hosts 后连接成功，无配置修改 |
| 源码定位 | utils:316/480/493/513；carla_env:197/231/353/623/636/703；route_scenario:150/167；scenario_manager:73 | 沿用前轮静态审计，动态问题未验证 |

本轮没有运行单元测试、CARLA、训练、评价或统计既有 pickle。全部新增内容为本地 Markdown。前轮作者基线与文献核对作为历史审计结果保留，本轮未重新开展文献检索。

## S2追加证据

用户明确批准后本地两次提交88821b1/53c20f8，S2分支research/phase1-s2-observability。S2实现后最终测试总数39，正逆序均通过；原S1两个test文件未改，仅stubs加载日志模块。字段与验证结论详见reports/s2_observability_validation.md；旧段落“本轮没有运行单元测试”指建档轮。

微基准：5×1000次真实候选调用，S1参考14.084µs、关闭14.107µs、开启173.864µs，范围与限制已披露。每轮16002事件完整，原始数据ignored runs保留，无服务器运行。未开展边界带收益或Oracle实验。

## S2.6证据

原39项源码不变，新20项专项通过；完整正逆序59/59通过。step通过真实env调用上下文提供，缺失null；批量API请求/返回原样记录；关闭后INVALID/status/JSONL多路径失效。20回合缓存归零、跨回合候选ID不重复。12个旧实验文件哈希不变。全存储拒绝写入时只保证内存/stderr明确失败，不保证旧文件独立判错。详见reports/s26_audit_correctness_validation.md。
