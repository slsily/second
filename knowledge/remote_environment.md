# 远程实验环境

更新：2026-12-08（Asia/Shanghai）。不包含密码或私钥内容。

| 项目 | 配置与职责 |
|---|---|
| 笔记本 | Windows；Codex 本地运行；`D:\work\cug\paper\second`；源码、配置、测试与受版本管理文档的唯一编辑端 |
| 服务器 | `172.25.8.130`；用户 `keyan`；SSH 端口 `26518` |
| SSH 别名 | `frea-cbv-server` |
| 服务器 Git 根目录 | `/home/keyan/WWJ/second` |
| 认证 | 笔记本已有 Ed25519 私钥；文件路径由用户提供，不复制、不打印内容 |
| 服务器任务 | CARLA、训练、评价、原始日志/模型/数据保存、统计与结果整理 |
| 服务器 Codex | 不安装、不依赖 Codex CLI |

## 本轮实测连接状态

裸 `ssh frea-cbv-server` 两次均主机名解析失败；`ssh -G` 未匹配预期用户/端口。不能据此认定用户配置文件损坏；当前执行账户/配置加载范围可能不同，原因尚未查明。

用户随后提供已有密钥文件路径。沿用逻辑别名，通过一次性连接参数补齐既定 HostName、User、Port、IdentityFile、UserKnownHostsFile 后成功连接。保持 BatchMode、IdentitiesOnly、StrictHostKeyChecking=yes；没有创建或修改 SSH 配置、known_hosts、密钥权限。

以下为本轮成功使用的只读连接模板，私钥路径只是现有文件的位置，不含其内容：

```powershell
ssh -o BatchMode=yes -o StrictHostKeyChecking=yes `
  -o UserKnownHostsFile=C:/Users/Administrator/.ssh/known_hosts `
  -o ConnectTimeout=15 -o HostName=172.25.8.130 -o User=keyan `
  -p 26518 -o IdentitiesOnly=yes `
  -i C:/Users/Administrator/.ssh/id_ed25519_keyan_172_25_8_130 `
  frea-cbv-server "cd /home/keyan/WWJ/second && pwd -P && git rev-parse --show-toplevel"
```

受限执行环境最初无法读取已有密钥与主机记录；经工具访问审批后读取既有文件成功。这不是服务器 sudo/root 操作，也没有更改文件 ACL。后续若环境已经正确加载别名，优先使用裸别名；不得自动改写用户 SSH 设置。

## 写入边界与运行前检查

所有主动远程写入仅限上述 Git 根目录的实际目录树。每次运行重新核对物理根目录、目标路径、符号链接、可用资源和已有文件，不以本次核验永久替代运行前检查。

拟将新实验输出放在 `runs/<run_id>/`，该目录已被现有 `.gitignore` 忽略。本轮未创建。未来可包含 manifest、raw、summary、stdout、模型及项目内缓存/临时目录；每次创建唯一运行目录，不覆盖旧结果。模拟器安装、项目解释器、GPU、端口、模型/数据实际路径尚未调查，禁止猜测后启动。

环境目录外仅做必要读取和执行。所有进程潜在的缓存/临时写入必须事先检查；模型加载和统计脚本也可能写缓存。无法确认输出边界则停止。

Git 实测记录见 [同步报告](../reports/2026-12-08_git_sync_audit.md)。
