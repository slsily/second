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
