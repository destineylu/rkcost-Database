# 融科工程造价工作台 NAS 部署与验收记录

验收日期：2026-11-16 至 2026-11-17（America/Los_Angeles）。状态：**NAS 真实资料独立副本已运行；基础业务可用，外部 AI、原生 CAD 预览和整机重启验收仍有明确待办。** 不是正式金额或历史候选的重新批准。

## 实际入口与架构

- 局域网：<https://192.168.8.159:8911/>。使用本部署独立的 Caddy 内部 CA；浏览器首次使用前需信任该 CA。测试客户端已显式加载该 CA 并验证证书，通过真实登录。没有向 Windows 系统证书库安装任何证书。
- Tailnet：<https://nanjia-nas.tail449d27.ts.net:8443/>，解析到 NAS 的 Tailscale 地址 `100.108.16.51`。使用 Tailscale HTTPS 证书，Windows 与应用内浏览器已实际访问；仅 Tailnet 内可达。未启用 Funnel。
- 不使用 `https://100.108.16.51:8911/`；IP 与域名证书不能随意互换。
- NAS 根目录：`/volume1/docker/rongke-workbench`。Windows 开发代码、原件及 8886 正式数据库保持原状。
- 独立工作树：`D:\程序\worktrees\cost-database-nas-business`，分支 `codex/nas-business`，应用提交 `ac2ce47`，源代码基线 `f90e321`。未合并主分支。

请求路径：局域网 HTTPS → Caddy 8911 → Docker 内网 Waitress/Django 8080；Tailnet HTTPS 8443 → 现有 Tailscale Serve → NAS loopback 8912 → Caddy → Waitress。BGE 8081 仅在容器网络可达，不发布主机端口。UGOS 原有 80/443 不受影响。

| 组件 | 实际镜像/容器 | 运行方式 |
|---|---|---|
| Django | `rongke-business:f90e321-nas1` / `rongke-business-web-1` | Python 3.12、Django 5.2.18、Waitress 3.0.2，4 线程，非 root |
| HTTPS 代理 | `caddy:2-alpine` / `rongke-business-proxy-1` | 已验证 Caddy 2.11.9；管理 API 关闭 |
| BGE | `ghcr.io/ggml-org/llama.cpp:server` / `rongke-business-embedding-1` | build 12429 / commit 9fba51d2c；本地已验证 GGUF，512 维，3 CPU 线程 |
| Tailscale | 原有 `tailscale` | 原容器保留，`/var/lib/tailscale` 持久化；增加独立的 Tailnet Serve 8443 |

应用镜像 ID：`sha256:e59fba7eef25be2c1c894d19120768806feada87e7d868354d272766ac92eb2f`。BGE 镜像 ID：`sha256:29bada7eca7fa9d7f29172ccc0018c17a6288c5c705ff804addcedb040229268`。Caddy 镜像 ID：`sha256:5813f7eb9b94fac4970f9f576695fe1ed1d53d41586fd3eaa350caf7c4627d9c`。后续构建更新会产生新的应用 ID，应保留更新前镜像用于回滚。

## 持久化与安全边界

| NAS 目录 | 用途 |
|---|---|
| `app/` | 独立代码与 Dockerfile，构建上下文排除真实资料、数据库和密钥 |
| `compose.nas-business.yml` | 独立 Compose 项目 `rongke-business` |
| `data/database/` | `registry.sqlite3`、初始化标记、私有初始登录文件；独立可写绑定 |
| `data/runtime/` | 现有证据、上传隔离区、全文/语义/报价索引、运行状态；独立可写绑定 |
| `originals/` | 完整业务原件副本，应用中只读挂载 |
| `config/` | 新会话/语义密钥、SHA 验证路径映射、Caddyfile；应用只读挂载 |
| `logs/` | 应用轮转日志、Caddy 访问日志、验收 JSON；Docker JSON 日志亦限额轮转 |
| `models/` | 原 BGE 模型副本，只读挂载，无 Windows 可执行程序或旧服务密钥 |
| `proxy-data/`、`proxy-config/` | 内部 CA、证书和代理状态 |
| `backups/` | 一致性数据库备份、运行资料及配置归档、SHA256 清单 |
| `restore-drills/` | 独立恢复演练；不会覆盖在线数据库 |
| `reports/` | 构建、迁移、验收、恢复及最终收据 |

所有业务容器以 UID 1000/GID 10 运行，只读根文件系统、删除全部 Linux capabilities、禁止提权、限制内存与进程。应用和 BGE 有健康检查；全部三个容器均设置 `unless-stopped`。主目录和私有配置目录权限为 0700，密钥和初始登录文件 0600。应用不持有 Docker socket。

使用精确 Host、Django 标准 CSRF 校验、HTTPS Secure/HttpOnly 会话 Cookie、8 小时会话期限和独立 Cookie 名称。只有内网代理可以访问 WSGI，因此应用仅在该边界信任代理的 HTTPS 标记。Caddy 会覆盖该标记。HSTS 仅 300 秒；有意不启用 includeSubDomains/public preload，部署检查对这两项作有说明的静默处理。`check --deploy` 无其他问题。

SQLite 3.46.1 支持迁移过来的 FTS5 索引格式；采用 IMMEDIATE 事务和 30 秒等待，适合当前轻量办公室使用。实测两个入口各 4 客户端并发、8 次价格查询全部 200，约 0.5–1.1 秒。未做大规模并发写入容量认证；多人持续写入时应另行规划 PostgreSQL 迁移。

## 真实资料迁移与分类

仅打开 Windows `tmp/uiux/registry-preview.sqlite3` 的只读连接，以 SQLite Backup API 生成一致性副本。没有打开或操作 Windows `runtime/registry/registry.sqlite3`。

- 原件：**3,933 份，9,152,011,884 字节**。
- 运行资料/索引：**919 份**；迁移文件合计 **4,852 份，12,105,695,222 字节**，另有数据库快照。
- 原件及原生 Excel 来源引用：**6,983 条全部找到 SHA-256 匹配副本，缺失 0**。
- NAS 落盘后逐文件复核：数量、大小、SHA-256 全部一致；源快照 SHA-256 为 `7abc6ffaba548d580a946dc5cb49e564b32c34df4799e6be5b6a3cdb1e7fef0a`。
- 数据库 `integrity_check=ok`，外键错误 0，初始化前所有表数量与源快照一致。验收后业务表数量仍一致；差异仅在新管理员、会话和安全审计表。
- 保存原始身份路径、授权身份和原始 SHA；通过只读路径映射定位 Linux 副本，没有改写来源身份或审批。
- 未迁移 Windows API 私钥、语义服务密钥、桌面助手、旧运维配置及旧备份。NAS 会话密钥与语义鉴权密钥重新生成。
- 未执行 OCR、历史合同金额复核、价格审批或真实业务发布。

| 业务基线 | 数量/状态 |
|---|---|
| 原件内容身份 / 来源引用 / 证据 | 3,642 / 5,979 / 21,823 |
| 供应商 | 135 |
| 历史合同台账 | 464：355 confirmed 归集、49 pending、60 unidentified；归集状态不等于金额已批准 |
| 历史候选合同 | 1,491 |
| 历史合同金额状态 | 294 extracted、131 missing、13 multiple、12 sheet_only、14 unclear，均保留原状态 |
| 原生 Excel 完整候选 / 缺字段候选 | 6,960 / 14,183 |
| 旧 Excel / PDF 价格入库记录 | 4,282 / 11,601；入库不代表批准 |
| 合同版本 | 5：3 个真实 candidate、2 个明确命名为模拟的 confirmed 协议 |
| 价格发布记录 | 2，**全部 simulation_only**；真实正式价格查询为 **0**，现有正式查询会排除模拟价格 |
| 既有报价草稿 / 工单 / 结算草稿 | 9 / 52 / 6，原分类与状态不变 |

这是一份真实资料预览库的完整副本，同时保留源库本来就有的模拟记录；不能将其中模拟已发布价格当作真实成交或正式核准价格。

## 验收结果

| 范围 | 实测结果 |
|---|---|
| 登录及七大菜单 | 工作台、查价与分析、工程报价、框架协议结算、供应商看板、资料中心、系统管理：局域网和 Tailnet 两条路径均真实登录并全部 200 |
| 合同名称/编号与全文查询 | 编号、吊顶、质保金查询通过；全文索引 19,397 段、11,256,854 字符，质保金命中 5 段 |
| Excel/PDF/Word | `.xlsx/.xls/.pdf/.docx/.doc` 实际原件预览页、带水印 PNG 与原件下载通过；下载 SHA 与来源一致 |
| 图纸 | DWG 授权下载及哈希通过；**原生 DWG/DXF 在线渲染未实现**，不会以无权限原件代替预览 |
| 价格、造价指标、框架、供应商 | 页面与框架汇总/协议台账通过；供应商驾驶舱数据接口实际返回 200、约 135KB JSON。没有批准真实记录 |
| 报价及导出 | 恢复演练副本创建合成报价与手工子目，导出 Excel；另起容器后草稿仍在、再次导出 200（27,767 字节） |
| 上传 | 恢复副本上传合成 XLSX，处于 pending，未生成已批准原件身份，未审批真实数据 |
| 文件权限 | 匿名、无授权角色、无范围下载、预览授权不含下载授权、跨站 CSRF 和非法 Host 拦截通过 |
| 本地语义 | NAS BGE 返回 512 维；“吊顶维修”对相关/无关文本分数约 0.667/0.340；12 条真实价格候选完成本地语义排序，remote_called=false |
| 外部 AI | **按用户明确选择，先保持未配置**；未进行联网分析验收。旧 Windows 密钥没有复制，没有把真实资料发送到新服务 |
| 自动恢复 | 强制终止本次部署的应用进程后，Docker 自动重启，RestartCount 实际增为 1，健康状态恢复；后续重新创建容器亦保留数据 |
| NAS 开机恢复 | UGOS `docker_serv.service` enabled；原 Docker 单元由 UGOS 管理，不另改全局 systemd。**未进行整机重启** |
| 备份/恢复 | 数据库一致性检查、约 3GB 状态归档、SHA 清单、恢复到全新目录、恢复库完整性和后续业务写入验证通过 |

验证汇总：Windows 合成权限/业务/全文范围及 NAS 安全回归 **44 项通过**；NAS Linux 容器内合成结算、供应商、路径授权回归 **81 项通过**；NAS 真实读取验收 **37 项通过**；恢复隔离副本验收 **52 项通过**。网络登录、并发查询及故障恢复另有独立收据。最终详细 JSON 在 NAS `reports/final-receipt.json`，不含密码。Linux 回归发现并修复了授权路径重复规范化导致的误拒绝，允许、拒绝和即时撤权测试均已通过。

原全文索引中预先存在 1 个 error、1 个 hash_mismatch 和 1,028 个 no_text 状态，均原样保留；没有用新 OCR 填补扫描件。迁移文件 SHA 不一致为 0，这些索引状态不代表传输损坏。

## 管理员与日常运维

唯一启用账号：`nas-admin`。原 14 个账号身份、权限关联和历史审计保留，但均禁用，且密码改为不可用；旧会话已清除。初始密码只保存在 NAS：

`/volume1/docker/rongke-workbench/data/database/initial-login.txt`

管理员通过可信 SSH/NAS 文件管理工具私下读取，首次登录后在“修改密码”中设置自己的密码。NAS 自助改密遵守至少 12 位及弱密码校验。不要把该文件内容粘贴到聊天、工单或日志。使用系统管理中的角色与资料授权逐个启用/创建人员，不默认给予原件下载、导出或 AI 读取权限。

以下命令在 NAS SSH 会话中执行：

```bash
cd /volume1/docker/rongke-workbench
python3 app/scripts/deployment/nas_ops.py status
python3 app/scripts/deployment/nas_ops.py start
python3 app/scripts/deployment/nas_ops.py stop
python3 app/scripts/deployment/nas_ops.py backup
python3 app/scripts/deployment/nas_ops.py update
```

`backup` 会短暂停止 web 以保证运行文件与数据库一致，结束后自动恢复；应在合适窗口运行。`update` 会先备份、构建，再检查迁移状态；若存在待执行 schema migration 则停止，不擅自更改后续正式运行数据库。只有确认无待迁移时才更新服务。代码从独立分支同步到 `app/` 后再运行。不要执行 `down -v` 或清理现有 Docker 数据。

已验证备份目录：`backups/20261117T074526Z/`。包含 `registry.sqlite3`、`state.tar`、`SHA256.json`。原件在只读 `originals/`，另有初始 `business-copy.tar` 和逐文件哈希清单；日常状态备份不重复打包 9GB 原件。应把不可变原件、状态备份、模型和代码归档一起复制到独立备份介质；当前同卷备份不能防止整卷故障。

恢复默认只允许**全新**演练目录，绝不覆盖在线库：

```bash
python3 app/scripts/deployment/nas_ops.py restore \
  --backup /volume1/docker/rongke-workbench/backups/20261117T074526Z \
  --target /volume1/docker/rongke-workbench/restore-drills/new-drill
```

最终演练目录为 `restore-drills/acceptance-final-20261117`。恢复文件不直接当作线上切换；真正恢复在线业务应另行授权，先停止写入并保留当前版本。

排障：`docker compose -f compose.nas-business.yml ps` 与 `docker compose -f compose.nas-business.yml logs --tail 100 web proxy embedding`。Tailnet 入口：`docker exec tailscale tailscale serve status`。停止本次 Tailnet 入口仅使用 `docker exec tailscale tailscale serve --https=8443 off`，不要 reset 其他服务。

## 尚需处理或授权

1. **外部 AI 专用配置（本轮按用户选择暂不配置）**：以后启用时，提供授权的 API 地址、模型名；把新密钥私下写入 NAS `config/ai.env`，形如 `RONGKE_NAS_AI_KEY=...`，权限 0600。在系统模型设置中填写环境变量名 `RONGKE_NAS_AI_KEY`，保存正确 endpoint/model，再只重建 web 容器。不要复用旧开发密钥，也不要把密钥贴到聊天。提供新配置后再验证分析、供应商 AI 和问答。
2. **局域网 CA 信任**：公钥证书在 `proxy-data/caddy/pki/authorities/local/root.crt`。安装到客户端系统证书信任属于用户要求单独授权的系统安全配置，本次未执行；也可直接使用已验证的 Tailnet HTTPS 域名。
3. **整机重启验收**：需在合适窗口授权重启 NAS，验证 UGOS 启动 Docker、容器和 Tailscale Serve 自动恢复；当前仅容器进程故障/重建恢复已实测。
4. **原生 CAD 在线预览**：需要额外的安全转换/渲染组件和格式兼容验证；当前只能授权下载 DWG，PDF 版图纸可以在线预览。
5. **真实业务启用**：管理员审核人员权限与数据范围；历史候选金额仍需原有业务流程确认。将此隔离副本转为正式 NAS 主库，以及未来 schema 迁移或覆盖恢复，应另行授权。
6. **独立介质备份**：尚未指定另一存储目标，本次不擅自向其他服务器复制合同资料。公网免 Tailscale HTTPS 仍为后续工作，未开放公网入口。

实现依据参考：[Django 部署检查](https://docs.djangoproject.com/en/5.2/howto/deployment/checklist/)、[Waitress 代理信任配置](https://docs.pylonsproject.org/projects/waitress/en/stable/arguments.html)、[Tailscale Serve](https://tailscale.com/docs/features/tailscale-serve)、[Caddy TLS 选项](https://caddyserver.com/docs/caddyfile/options)。本报告的通过结果以实际执行收据为准。
