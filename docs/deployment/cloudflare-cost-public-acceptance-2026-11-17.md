# 融科工作台 Cloudflare 公网验收

日期：2026-11-17（America/Los_Angeles）。公网服务已启用，已完成真实 Access 邮箱验证和 Django 管理员/普通账号验证。**当前为部分验收通过；手机蜂窝、真实未授权邮箱及公网报价导出仍未全部完成，不能宣称全面验收。**

## 实际接入

入口：<https://cost.ban-butterfly.top/>。先使用指定邮箱完成 Cloudflare Access，再使用 NAS 工作台账号登录。邮箱验证不会自动授予 Django 业务权限。

链路为 Cloudflare HTTPS/Access → costdata Tunnel → NAS cloudflared → `http://127.0.0.1:8912` Caddy → Waitress/Django。没有新增 NAS 入站端口或路由器映射。

- NAS：`/volume1/docker/rongke-workbench`；独立连接器 Compose：`cloudflared/compose.yml`，项目 rongke-cloudflared，容器 cost-cloudflared，镜像 `cloudflare/cloudflared:2026.11.0`。
- 实际应用 Compose：`compose.nas-business.yml` 加 `compose.nas-cloudflare.yml`。web 镜像 `rongke-business:cloudflare-prep-20261117`。
- 已存在的 cost 路由经本次核对，精确指向 `http://127.0.0.1:8912`，Host 为 cost 域名。本次没有重复创建 DNS 或路由。DNS 控制台为代理 Tunnel 记录，目标 costdata；区域记录数为 68，准备阶段为 67。
- Tunnel UUID：`188847e5-c1b3-4be1-a9e8-9894082e9a8a`。源站 Protect with Access 已启用，团队 nexus-vscode，AUD 仅为 cost 应用。
- Access 应用 cost：仅关联 cost-Authorized-Users，一条 Allow/Emails 规则，仅 `gordonparker753@gmail.com`。无 Everyone、Bypass 或 Service Auth；应用与策略会话为 8 小时。
- 用户批准“开始外网验收”后开启 `config/cloudflare-access.json` 的 enabled。issuer、AUD 与唯一邮箱保持原值；Django 独立验签仍然启用。关闭前配置保存在 `config/cloudflare-access.before-public-20261117.json`。
- 新 Tunnel Token 只在 NAS `cloudflared/private/tunnel.token`，0600；容器使用 token-file，没有 Token 环境变量或明文参数。报告、Git、验收脚本不含 Token、JWT、密码或业务文件内容。

本次未改其他 DNS、MX/SPF/DKIM/DMARC、Workers 或 Access 应用，未修改 Windows 主分支、正式数据库、原件或 8899/8891 端口。

## 实测结果

| 项目 | 结果及边界 |
|---|---|
| 公网 DNS/TLS | 公网地址 104.21.73.124、172.67.190.7；系统证书校验通过；curl 匿名请求 302 到 Access |
| Access 授权邮箱 | 用户在 Chrome 完成真实邮箱验证码验证，随后进入 Django 登录页 |
| 两层认证 | 只有 Access Cookie 时，业务请求仍进入 Django 登录；管理员真实登录成功 |
| 管理员公网只读 | **27 项通过**：七大菜单、合同编号查询、价格查询、指标页面、五类文档预览及水印图、六类原件 SHA-256 下载校验、独立 Django 登录要求、Secure/HttpOnly 会话 |
| 原件类型 | XLSX、XLS、PDF、DOCX、DOC 预览和下载通过；DWG 授权下载通过，原生 CAD 预览仍未提供 |
| 普通账号公网 | 经用户单独授权创建一次性验收账号。真实登录成功；仅一份 PDF 的预览获准，下载与系统管理均 403。**4 项通过** |
| 验收账号收尾 | nas-public-acceptance-20261117 已停用、密码不可用，唯一资料规则已撤销。保留审计及撤销规则，没有删除真实账号或原件 |
| 匿名/伪造请求 | 六种 Python 自动化请求被 Cloudflare 403 拦截，无业务内容；curl 与浏览器显示 Access 登录。没有把边缘 403 误称为完整邮箱策略测试 |
| 源站绕过 | loopback cost Host 缺 JWT 返回 403；原有隔离 42 项验签、权限、Host 重写等测试保持为隔离测试证据 |
| 容器恢复 | 公网配置下 docker restart cost-cloudflared 后 healthy、ready=200；restart unless-stopped。此前真实进程故障恢复约 2.05 秒通过。没有为本次测试重启整台 NAS |
| 原入口回归 | LAN 8911 与 Tailnet 8443 的 HTTPS、管理员登录、七大菜单、PDF 大小及 SHA-256、4 客户端并发价格读取全部通过 |
| 数据 | 数据库 integrity_check=ok；业务记录保持，增加的仅为用户明确授权的测试账号/资料授权与正常会话/安全审计。未批准任何真实业务、未执行 schema migration |
| 报价及 Excel 导出 | 新 Host 的隔离副本 HTTP 测试已通过；当前在线库无报价草稿，本次没有在在线库新增报价。**真实公网导出尚未验证** |
| AI | 本地 BGE 沿用已部署服务；外部 AI 按用户选择继续未配置，本次未宣称外部 AI 公网运行通过 |
| 未授权邮箱 | 白名单配置、匿名拒绝与伪造 JWT 拒绝已验证；**尚无第二个真实邮箱完成身份验证后的拒绝证据** |
| 手机蜂窝 | Pinky 返回无连接手机；**尚未完成蜂窝实测**，桌面公网访问不替代该项 |

普通账号修改前生成 SQLite Backup API 一致性备份：`cloudflared/private/before-public-reader.sqlite3`，0600。不要将该备份覆盖在线库；撤销账号已单独完成。

## 日常运维

以下命令均在 NAS 执行。公网已经获准上线；早期 `cloudflare_ops.py start` 专用于“新 Token 且无公开路由”的准备阶段，**不用于当前公网维护**，也不要伪造无路由记录来启动。

```bash
cd /volume1/docker/rongke-workbench/cloudflared
python3 cloudflare_ops.py validate-token
python3 cloudflare_ops.py status
docker compose -f compose.yml up -d --no-build
docker compose -f compose.yml stop
docker compose -f compose.yml restart cloudflared
docker compose -f compose.yml ps
curl -f http://127.0.0.1:20241/ready
```

不要输出 docker inspect 的完整 Env、完整 Compose 配置、Token 文件或浏览器 Cookie。更新连接器应先确定官方版本、保留旧镜像和文件、复核 Access 与唯一 cost 路由，再修改固定镜像版本并 `up -d --no-build`，随后做匿名拦截、授权登录和原入口回归。不要盲目跟随 latest。

应用状态、备份和恢复沿用既有 NAS 运维脚本与上一轮验收文档：

```bash
cd /volume1/docker/rongke-workbench
python3 app/scripts/deployment/nas_ops.py --help
python3 app/scripts/deployment/nas_ops.py status
docker compose -f compose.nas-business.yml -f compose.nas-cloudflare.yml ps
```

本次没有改变备份或恢复机制。真实数据库恢复仍须单独批准；恢复演练继续使用隔离副本。

## 关闭公网与回滚

优先只关闭 cost，不改变 LAN/Tailnet。下列操作不恢复数据库，也不删除业务资料。

```bash
python3 - <<'PY'
import json,os
from pathlib import Path
p=Path('/volume1/docker/rongke-workbench/config/cloudflare-access.json')
d=json.loads(p.read_text());d['enabled']=False
q=p.with_suffix('.json.new');q.write_text(json.dumps(d));q.chmod(0o600);os.replace(q,p)
PY
docker compose -f /volume1/docker/rongke-workbench/cloudflared/compose.yml stop
```

随后在 Cloudflare 中只移除 costdata 的 `cost.ban-butterfly.top` 路由和对应 cost DNS 记录；保留 Access 应用以便故障分析，勿改其他服务。若确需回退应用镜像与 Caddy，使用准备报告的 `cloudflare_rollout.py rollback`，它不会覆盖在线数据库。

## 验收证据与剩余配合

NAS 证据目录：`cloudflared/reports/`。新增 `public-nas-receipt.json`、`cloudflare-cost-public-read-20261117.json`、`cloudflare-cost-public-reader-20261117.json`、`cloudflare-cost-public-anonymous-20261117.json`、内网回归报告与本报告。准备阶段收据为历史状态，不能代替本次公网收据。

测试脚本位于工作树 `scripts/deployment/cloudflare_public_read_acceptance.py` 和 `cloudflare_public_reader_acceptance.py`；只从当前 Windows 用户专用临时目录读取认证信息，不接收命令行凭据。验收临时凭据在收尾删除，不提交 Git。

剩余：连接手机后关闭 Wi-Fi 与 Tailscale/WARP 等私网通道，以蜂窝网络测试；本人输入验证码。另需可控的非白名单邮箱完成真实身份拒绝验证。公网报价导出应使用明确允许的隔离验收数据，不能为了验收批准或改写真实报价。
