# cost.ban-butterfly.top：Cloudflare 接入准备与待授权清单

> 本文件保留开放前的历史状态。用户随后已批准“开始外网验收”；公网当前状态与验收结果以 [公网验收报告](cloudflare-cost-public-acceptance-2026-11-17.md) 为准。

日期：2026-11-17（America/Los_Angeles）。**非公网准备、Tunnel 实际连接及故障自动恢复已通过；尚未发布 DNS/Tunnel 路由。用户已明确确认轮换并安全写入新 Token，Cloudflare 控制台显示 Healthy、1 个连接器、无路由。公网开放与外网验收仍等待单独明确授权。**

## 实际准备状态

- NAS 根目录仍为 `/volume1/docker/rongke-workbench`，现有数据库、原件、BGE 和 Tailscale 继续使用原卷，未重复迁移业务数据或执行 schema migration。
- Windows 工作树 `D:\程序\worktrees\cost-database-nas-business`，独立分支 `codex/cloudflare-cost-preparation`，基线 `6079b5f`。Windows 主分支、8886 正式库、8899/8891 端口未改动。
- 新应用镜像 `rongke-business:cloudflare-prep-20261117` 已通过隔离测试后更新到现有 `rongke-business-web-1`；原镜像保留以便回滚。proxy/BGE 与原有两条入口继续健康。
- Caddy 的 loopback 8912 已支持精确的 `cost.ban-butterfly.top` Host，并传递 HTTPS 语义；没有新增面向外网的 NAS 监听端口。
- Django 已加入精确 Host 与 `https://cost.ban-butterfly.top` CSRF 来源；保持 Secure/HttpOnly Cookie、标准 CSRF、现有 Django 账号及文件权限，不会根据 Cloudflare 邮箱自动登录 Django。
- **源站公网闸门 `config/cloudflare-access.json` 的 `enabled` 当前为 `false`**。无论是否持有 Django 会话，新域名在源站都拒绝访问。
- 闸门启用后，只有签名、RS256、固定 issuer、固定 AUD、有效期、app 类型和指定邮箱全部通过的 Access JWT 才进入 Django 登录/业务层；伪造邮箱头无效。Cloudflare 请求若被错误改写为 Tailnet/LAN Host 也会被阻止。
- Caddy 日志已过滤 JWT、Cookie、Authorization 和 Access client secret；非秘密 canary 测试证明 JWT 头不会进入日志。cloudflared 仅 warn 日志，不开启 debug。

## Cloudflare 已核查的事实

| 配置 | 核查结果 |
|---|---|
| Tunnel | `costdata`，UUID `188847e5-c1b3-4be1-a9e8-9894082e9a8a`；新 Token 启动后控制台核查为 Healthy、1 个连接器、2026.11.0、无路由 |
| Access 应用 | 已保存的 `cost`，目标精确为 `cost.ban-butterfly.top`，全路径 |
| 策略 | `cost-Authorized-Users`，只有一条 Allow，Include 为一个指定邮箱；未发现 Everyone、Bypass 或 Service Auth 放行 |
| 应用会话 | 已将本应用从 24h 改为 **8h**，保存后重新读取确认；全局会话和其他应用未修改 |
| Access Cookie | 已为本应用开启 **HttpOnly**，保存后重新读取确认 |
| 团队 | `https://nexus-vscode.cloudflareaccess.com`；NAS 实际获取到 2 个公开签名键 |
| AUD | 从该应用的其他设置读取，已用于源站精确校验；AUD 是公开应用标识，不是 Tunnel Token |
| 同名 DNS | 精确查询未发现 `cost.ban-butterfly.top` 记录 |
| DNS 基线 | 控制台共 67 条记录；根域名、www、devspace 记录保持原状；没有保存任何 DNS、MX、TXT、SPF、DKIM、DMARC 变更 |
| Workers 路由 | 该 zone 页面显示未配置任何 Workers 路由；未新增或修改任何 Worker/规则 |
| 缓存规则 | Cache Rules、缓存响应规则均 0 个生效；旧版 Page Rules 为 0。保留应用的 no-store/private 响应，外网验收仍须检查文件和登录页不产生共享缓存命中 |

DNS/Access 可能被其他操作者改变，所以真正发布之前仍必须重新核查冲突和策略。仅启用 Access 应用并不等于已经发布 Tunnel/DNS。

## 独立 cloudflared 项目

目录：`/volume1/docker/rongke-workbench/cloudflared`。项目名 `rongke-cloudflared`，容器名 `cost-cloudflared`，Compose 文件 `compose.yml`。

- 官方镜像 `cloudflare/cloudflared:2026.11.0`，从 Windows 官方仓库拉取后离线导入 NAS。实际版本已执行 `--version` 验证；官方镜像 ID 为 `sha256:41c38225ed72eb65a0c644f02c522f7a8c5e34f2a71568f0b763573ad47fd9f4`。
- 容器已运行并达到 **healthy**，实际 `/ready` 为 200；只使用用户确认已轮换的新 Token。
- 使用 host 网络、非 root UID 1000/GID 10、只读根、全部 capability 删除、禁止提权、内存/进程限额与轮转日志。
- 准备了 `unless-stopped` 与官方 `cloudflared tunnel ready` 健康检查。metrics 仅计划绑定 `127.0.0.1:20241`。
- 使用 `--token-file /run/secrets/tunnel.token`，Token 不进入参数值、Docker 环境变量、Compose 插值、Git 或报告。

私密 Token 文件：

`/volume1/docker/rongke-workbench/cloudflared/private/tunnel.token`

权限为 0600，父目录 0700。用户已确认在 Cloudflare 控制台对 **costdata** 轮换并写入新 Token，文件权限、所有者、结构和 Tunnel 归属检查通过；旧 Token 没有读取、保存或启动。以后再次轮换时，可在自己的交互式 NAS SSH 终端运行隐藏输入脚本：

```bash
python3 /volume1/docker/rongke-workbench/cloudflared/cloudflare_token_input.py
```

脚本不接受 Token 参数、不回显输入，只接受目标账户与 costdata Tunnel 的 Token，并由 NAS 私有文件保存凭据；保存完成不会启动容器或添加路由。用户只需回复“已轮换并写入”，不要在聊天中提供 Token。

后续运维命令（NAS 上）：

```bash
cd /volume1/docker/rongke-workbench/cloudflared
python3 cloudflare_ops.py validate-token
python3 cloudflare_ops.py status
python3 cloudflare_ops.py stop
```

启动有两个额外前提：用户明确确认已轮换，以及执行前 30 分钟内重新确认 costdata 无公开路由。由执行者在完成这些检查后记录，再启动：

```bash
python3 cloudflare_ops.py confirm-rotation
python3 cloudflare_ops.py record-no-public-routes
python3 cloudflare_ops.py start
```

后两份记录不是在线 Cloudflare API 验证的替代品；不要为绕过前提而直接运行记录命令。连接器在无路由状态连接 Cloudflare，不会自动创建 DNS，但仍需检查控制台无他人新增路由。本次已在启动前重新确认无路由，并记录了用户明确的轮换确认；真实连接、健康及进程故障恢复均已通过。

## 已完成的验收

| 验收 | 结果 |
|---|---|
| Windows 回归 | 61 项安全、文件权限、业务范围与全文授权测试通过 |
| NAS Linux 候选镜像 | 98 项结算流程、供应商驾驶舱、路径授权、JWT 与 NAS 安全测试通过 |
| 新域名隔离 HTTP 链路 | **42 项通过**；实际经过独立 Caddy → 新镜像 Waitress/Django，模拟 Cloudflare TLS 卸载与 JWT |
| Access 错误条件 | 缺失/伪造/过期/错误 issuer/AUD/邮箱/类型/算法、签名键不可用均拒绝；已有 Django 会话不能绕过缺失 JWT 或未授权邮箱 |
| 二次登录 | 正确隔离 JWT 后显示 Django 登录；未登录不能进入业务；隔离管理员与普通账号分别真实 POST 登录成功，Secure/HttpOnly Cookie 保持 |
| 新域名业务 | 七大模块、造价指标、合同编号检索、XLS/XLSX/PDF/DOC/DOCX 的预览及水印图片、下载 SHA、DWG 授权下载、报价及 Excel 导出通过 |
| 新域名上传 | 合成 XLSX 经 multipart 上传成功并保持 pending；没有批准真实原件或业务记录 |
| 普通账号隔离 | 已授 PDF 可预览，但原件下载和系统管理均 403 |
| 原有入口 | 更新前后均实际验证 LAN 8911 和 Tailnet 8443 的 HTTPS 证书、管理员登录、七大菜单、PDF 下载 SHA；4 客户端并发价格查询也通过 |
| 上线状态 | 三个原有业务容器均 healthy，公网 Host 无 JWT 返回 403；原 Tailnet Host 仍可正常登录，Cloudflare Host 重写绕过返回 403 |
| 回滚演练 | 独立环境恢复旧镜像与旧 Caddy 配置后，原 Tailnet Host 仍有登录页，cost Host 不承载 Django 登录或业务；之后停止测试容器 |
| 数据一致性 | 主业务表数量保持，数据库完整性 ok；差异只涉及登录会话和安全审计，没有新业务审批或 schema migration |
| Token/连接器 | 新 Token 私密文件检查通过；控制台 Healthy、1 个连接器、无路由，Docker healthy，`/ready=200`，metrics 仅监听 127.0.0.1 |
| 连接器自动恢复 | 对已核实为本次容器、同 UID 的 cloudflared 进程执行 SIGKILL；容器未重建，RestartCount 从 1 增至 2，新进程约 **2.05 秒**恢复 `/ready=200`，三个业务容器 ID 均保持不变 |

隔离测试只在 NAS 内部创建新的 SQLite Backup API 副本和私有运行目录，原件只读复用；合成签名私钥仅用于该隔离 WSGI 进程，没有进入在线信任配置。测试容器已停止。**没有把这些测试当作真实 Cloudflare 邮箱登录或公网验收。**

证据目录：`cloudflared/reports/`。包括 `preparation-receipt.json`、`connector-recovery.json`、`isolated-origin-complete.log`、`linux-candidate-tests-final.log`、`isolated-rollback.json`、`origin-install.log`。隔离 42 项 JSON 在 `cloudflared/acceptance-20261117/logs/cloudflare-isolation.json`。报告不含 Tunnel Token、JWT 或密码。

## 公网开放的最终待授权变更

以下目前 **尚未执行**。新 Token 及无公开路由的连接健康检查已完成，接下来仍须取得明确公网授权才能进行：

1. **仅为 cost 新增公开路由及 DNS**：`costdata` → `cost.ban-butterfly.top`，服务类型 HTTP，源站 `http://127.0.0.1:8912`；Host 必须保持/固定为 `cost.ban-butterfly.top`。对应独立代理 CNAME 指向 `188847e5-c1b3-4be1-a9e8-9894082e9a8a.cfargotunnel.com`。不建立任何其他主机名、路径通配符、SSH/RDP/NAS 管理服务路由。
2. **为该 Tunnel 主机名开启源站侧 Protect with Access**：required=true，团队 nexus-vscode，AUD 仅为 cost 应用；保留最终拒绝规则，不增加 Everyone/Bypass。Django 的独立校验仍保留作为第二道源站防线。
3. **开启 NAS 的 cost 专用公网闸门**：仅把 `config/cloudflare-access.json` 的 enabled 改为 true；固定 issuer/AUD/邮箱列表不扩大。策略与 NAS 邮箱列表必须一致。此动作与公开路由共同构成对外开放，不能提前执行。
4. **执行外网验收与失败回滚**：真实授权/未授权邮箱、管理员/普通账号、文件与导出、Tunnel 重启恢复、原 LAN/Tailnet 回归；手机蜂窝网络和需要本人处理的身份验证由用户配合。失败时仅撤销本次 cost 新增路由/DNS并关闭专用闸门，不触碰其他服务。

## 应用维护与回滚

有效应用 Compose 为主文件加覆盖文件：

```bash
cd /volume1/docker/rongke-workbench
docker compose -f compose.nas-business.yml -f compose.nas-cloudflare.yml ps
docker compose -f compose.nas-business.yml -f compose.nas-cloudflare.yml logs --tail 100 web proxy
python3 app/scripts/deployment/nas_ops.py status
```

`nas_ops.py` 通过 `config/cloudflare-origin-installed` 标记继续使用已经验证的新镜像覆盖配置，避免后续维护意外恢复旧入口。未来应用更新仍先备份并检查待迁移状态；不得在未经授权时实际执行数据库 migration。

上线前备份位置由 `cloudflared/last-origin-rollback.txt` 记录，当前为 `cloudflared/rollback-20261117T100048163250Z`，包含旧 Caddy、旧镜像 ID 和一致性数据库备份。旧镜像仍保留。执行 origin 回滚：

```bash
python3 /volume1/docker/rongke-workbench/cloudflared/candidate/scripts/deployment/cloudflare_rollout.py rollback
```

此命令只停止 cost 连接器、恢复先前运行镜像和 Caddy、关闭 cost 公网闸门并取消活动覆盖标记；**绝不把备份数据库覆盖回在线库**，因此不会丢失更新期间的真实业务变化。准备源码和测试收据保留。若将来已发布 DNS/路由，还需在本次授权范围内撤销仅 cost 新增项；不 reset Tailscale、不删除其他容器/卷、不修改其他 Access 应用或全局安全策略。

## 当前剩余事项

- Token 轮换、私密文件配置、真实连接 Healthy 与进程故障自动恢复均已完成；不要把凭据提供确认视为公网开放批准。
- 明确批准以上仅 cost 的公网变更后，才能进行真实 Cloudflare 邮箱与蜂窝外网验收；当前外网并未开放。
- Cloudflare 会终止用户 TLS 并传输经授权的业务请求；公开后属于新增外部数据处理路径。
- 独立邮箱白名单与 Django 资料授权是两层控制；增加邮箱也必须同步 NAS 白名单，并为对应人员配置合适的工作台账号权限。
- 原生 DWG/DXF 预览仍属前一轮已说明的未完项，本次没有引入 CAD 转换器；授权下载保留。外部 AI 按此前选择继续未配置。

实现依据：[Cloudflare token-file](https://developers.cloudflare.com/cloudflare-one/networks/connectors/cloudflare-tunnel/configure-tunnels/run-parameters/#token-file)、[源站 Access 校验](https://developers.cloudflare.com/cloudflare-one/networks/connectors/cloudflare-tunnel/configure-tunnels/origin-parameters/#access)、[JWT 验证](https://developers.cloudflare.com/cloudflare-one/access-controls/applications/http-apps/authorization-cookie/validating-json/)。
