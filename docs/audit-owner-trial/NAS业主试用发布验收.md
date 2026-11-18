# 融科工程造价工作台 NAS 业主试用发布验收

## 发布结论

`rongke-business:owner-trial-20261118` 已通过隔离验收，并于 2026-11-18 01:01（PST）切换至 NAS 线上 Web。容器健康检查、LAN 和 Tailnet 登录页、Cloudflare Access 匿名跳转均通过，未触发回滚。业主公网认证后的业务访问待现场确认。[上线收据](evidence/activation-receipt.json)镜像以已完成 74 项等价审计的 `01aace5` 业务镜像为基础，原样叠加当前线上已部署的 `2858ef7` 登录修复。对镜像内 515 个后端文件做 SHA-256 比对，候选与业务基线只相差这 6 个认证文件，6 个均与当前线上一致。本轮没有改动业务代码、业务审批数据或 Windows 工作树。

| 用途 | 镜像标签 | 镜像 ID |
| --- | --- | --- |
| 试用候选 | `rongke-business:owner-trial-20261118` | `sha256:f55ee0785e1a838670620d113a9c039a92a2a6f1a4b595ddcaf9999fd5774c22` |
| 切换前线上版本及回滚点 | `rongke-business:cloudflare-login-only-2858ef7` | `sha256:0ded4b11d638d69935cf9ce4f9595ebd5ef0d38f31160552692ec4dd8f19d5b1` |

## 验收记录

沿用 [74 项逐项对照表](../audit-last-stage/features.csv)。62 PASS、4 IMPROVED、2 PLATFORM_REPLACEMENT、2 INTENTIONALLY_DISABLED、0 REGRESSION、4 UNVERIFIED。

| 证据 | PASS | FAIL | SKIP | XFAIL |
| --- | ---: | ---: | ---: | ---: |
| 已验收业务基线 NAS 自动化，包括导入及解析套件 | 1122 | 0 | 3 | 0 |
| 业主试用候选范围权限自动化 | 10 | 0 | 0 | 0 |
| 业主试用候选真实 Chrome 冒烟 | 18 | 0 | 0 | 0 |
| 业主试用候选隔离恢复演练 | 7 | 0 | 0 | 0 |

- Chrome 分别使用隔离管理员、普通员工和受限账号。覆盖价格搜索、报价编制入口、框架协议台账、供应商驾驶舱、系统设置、员工首页与待处理、真实「卫生间」目录导航、获授权 PDF 页面渲染、其他原件预览拒绝和仅预览账号下载拒绝。[Chrome 记录](evidence/browser-results.json)
- 专项自动化复核了工单继续办理、独立审核、供应商准入、员工待处理与权限撤销。Office 高保真预览、报价导入导出及原件下载哈希沿用已验收业务基线证据。[新增自动化](evidence/owner-trial-targeted-tests.log) · [业务验收报告](../audit-last-stage/Windows与NAS功能等价验收报告.md)
- 隔离库上的迁移检查退出为 0。恢复演练验证了损坏副本返回 503、恢复后原件索引和已保存报价仍在、容器重启后 SQLite 完整。候选读取原件的挂载为只读。[恢复记录](evidence/recovery.json)
- 在线备份通过 SQLite 完整性及外键检查，已记录 SHA-256。最终预检确认旧镜像、候选镜像、Compose 文件和原有辅助容器均与收据一致。解析两套 Compose 后，唯一差异是 Web 的镜像及其构建来源。Compose dry-run 只规划 Web，随后查验原 Web 容器 ID、启动时间和镜像。[发布收据](evidence/owner-trial-receipt.json)

## 试用限制

| 编号 | 仍需的证据或操作 |
| --- | --- |
| 37 | 项目方提供同一协议版本的真实签署件与补充件、供应商台账、批准规则和价格发布记录、工程量原件、独立复核及归档件。 |
| 48 | 业主提供现行正式授权文件，确认事项、审批顺序、岗位组、授权代理和回避规则。 |
| 72 | 业主用现有已授权账号，在公网正式入口完成认证后验证工作台和已获权限的业务资料。本轮候选运行于隔离网络。 |
| 74 | 线上 Web 已切换并通过发布检查。线上回滚未触发，隔离恢复演练已通过。 |

37 和 48 仍可作为业主试用范围的已知限制。试用反馈记录模块、角色、发生时间、复现步骤、预期及实际结果。截图只保留必要区域，隐去合同金额、原件正文、账号凭据和令牌等信息。独立部署交付包安排在业主试用结束后。

## 上线与回滚

以下为本次已获授权的发布流程，回滚步骤保留供故障时使用。

1. 在 `/volume1/docker/rongke-workbench` 运行 `python3 owner-trial-20261118/owner_trial_prepare.py verify`，核对当前线上镜像、候选镜像、Compose 校验和、备份和保留容器 ID。发现漂移即停止并重新核对。使用同一脚本的 `database_backup` 函数在试用目录内创建上线时点的私有 SQLite 快照，再核查完整性、外键和哈希。原件仍使用现有只读挂载。
2. 原子替换 `compose.nas-office.yml` 为已校验的 `owner-trial-20261118/planned-compose.nas-office.yml`，保留原文件属性。按现有三个 Compose 文件顺序执行，以预检通过的本地镜像仅重建 Web，不拉取或构建镜像。

   ```sh
   docker compose --project-directory /volume1/docker/rongke-workbench -p rongke-business \
     -f compose.nas-business.yml -f compose.nas-cloudflare.yml -f compose.nas-office.yml \
     up -d --wait --wait-timeout 150 --no-build --pull never --no-deps web
   ```

3. 核对 Web 镜像完整 ID、Docker 健康状态及 `/ops/health/`，检查 LAN、Tailnet 和公网入口表现，并比对 Office、反向代理、BGE、Cloudflare Tunnel 容器 ID。业主使用现有授权账号验收公网实际业务访问。线上验收限定为查询与访问，业务写入验证在隔离库完成。
4. Web 启动、健康检查或业务冒烟出现阻断时，原子恢复回滚目录保存的 `compose.nas-office.yml`，核对旧标签仍指向上述回滚镜像，再用同一条 Compose 命令只重建 Web。核对旧镜像 ID、健康状态和原入口。常规回滚保留当前数据库与发布期间的全部业务记录。数据库快照用于单独的数据故障恢复，覆盖正式库需另行授权。

此次切换无数据库迁移。保留现有数据库、业务原件、运行目录、权限、Cloudflare 策略和线路。试用阶段保留两代镜像和备份。
