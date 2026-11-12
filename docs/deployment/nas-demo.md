# 融科工程造价工作台：Docker / NAS 独立演示版

## 适用范围

本交付仅使用合成演示数据，不是 8886 正式系统部署脚本。
不会读取或装载 Windows D 盘的合同原件、正式数据库、8899 预览数据库或本机 API 密钥。
不启动 OCR，不下载模型，不自动批准任何业务事项。

## 环境要求

- 支持 x86_64 Linux Docker Engine 与 Docker Compose v2 的 NAS。
- 建议四核、4GB 以上内存及持久卷；容器默认内存上限 2GB。
- 首次构建需要获取官方 Python 镜像、依赖及 Noto 中文字体；离线 NAS 可预构建后导入镜像。
- 当前 Docker Compose 配置已静态验证；尚未在本机 Docker Engine 实际启动镜像。

## 独立演示

经演示环境安装授权后，由运维在项目根目录执行：

    docker compose -f compose.nas-demo.yml config
    docker compose -f compose.nas-demo.yml build
    docker compose -f compose.nas-demo.yml up -d
    docker compose -f compose.nas-demo.yml ps

默认只监听 NAS 主机 127.0.0.1:8909。局域网不能直接通过 NAS IP 访问该端口。
首次启动时生成账号 nas-demo-admin，初始密码随机产生且只存于私有数据卷
/data/private/initial-login.txt（0600）。管理员从 NAS 可信容器管理工具内读取，
登录后应立即修改密码。不要公开该文件、容器数据卷或数据库。

初始化脚本只生成两份标为合成资料的 Word 协议、独立 SQLite 数据库、全文检索索引。
用户 AI 偏好和评价仅存在演示数据库中。AI 默认关闭，不附带任何真实模型密钥；
如需模型问答，管理员必须手动配置已授权的模型，并告知用户数据发送范围。

## 安全、远程访问

端口仅发布到 loopback。远程展示需要经过受控的 HTTPS 反向代理、Tailscale
或其他身份认证网关。不应改成公网 0.0.0.0:8909 绑定。

HTTPS 代理需明确指定 RONGKE_NAS_PUBLIC_ORIGIN=https://demo.example.com
与 RONGKE_NAS_TRUST_PROXY=1；代理必须剥离客户端原始 X-Forwarded-Proto，
再从可信代理设置该头，并验证精确 Host 和 CSRF。未经用户批准不可配置远程入口。
不能直接复用 Windows 8899 域名、密钥或数据卷。

## 持久化、备份、更新

- rongke-nas-demo-data 是唯一的持久数据卷，容器根文件系统为只读。
- 备份数据库时应停止写入，或使用 SQLite 的 backup API 创建一致性备份。
- 备份数据卷需要加密保存并定期验证恢复。包含会话秘钥、登录凭据和索引的卷不能公开共享。
- 更新应先备份持久卷，在隔离环境做迁移、回归和回滚预演。
- 删除该卷将删除演示用户和数据；不要在需要保留历史时执行 down -v。

## 与正式部署的区别

正式 NAS 交付另需真实原件映射及 SHA256 校验、用户与项目授权初始化、
HTTPS/SSO、业务数据库迁移与备份、文件来源和权限审计、可靠性和容量测试。
本演示容器不会触碰真实资料或代替上述业务批准。
