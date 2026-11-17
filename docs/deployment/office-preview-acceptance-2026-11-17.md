# Office 排版预览修复：隔离验收与待授权上线

> 历史 Office-only 候选未上线，现已按用户要求由 [Office与跨平台路径合并候选](office-path-combined-acceptance-2026-11-17.md) 取代。旧NAS包已标记 superseded，旧部署入口拒绝上线；请仅审阅并授权新的合并版本。

日期：2026-11-17（America/Los_Angeles）。独立分支 `codex/office-preview-fidelity`。**开发、构建、隔离验收及回滚演练已完成，尚未替换在线业务容器。**

## 修复结果

Office 视觉预览由“提取文字、竖线拼接、Pillow 画字”改为隔离 LibreOffice → 私有 PDF → 原 PDFium 页面渲染 → 原用户动态水印。PDF 和普通图片保持原有渲染参数，补充进程内 PDFium 锁，避免多线程调用 PDFium。文字提取仍保留，只能通过原有 copy 授权入口访问。

重点原件 `A座走道 - 中庭 卫生间工程.xlsx`：164333 字节，SHA-256 为：

```text
c67776d3a841034f5df3ead930abd6b4727d9a4edc55fdbd5181122d8b0e4833
```

原件实际有 **48 张工作表**。旧文本预览仅提取前30表，显示49页；新预览完整保留48表、共66个实际打印页面。**首张“工程项目报价汇总表”恢复为1页**，可见合并表头、单元格边框、列宽和金额列；66页是整本48表的页数，不是把一张汇总表拆成66页。每表有独立页码范围和折叠目录。

已实际查看重点 Excel、宽表、真实 Word 合同和嵌套表格样本的 PNG。真实 DOCX 从2页文字拼接变为5个排版页；真实 DOC 样本为11页和5页；真实 XLS 样本为17页和27页。字体使用 Noto CJK/Liberation，接近原排版但不能承诺与 Windows 专有字体逐像素一致。

| 主要页面 | 修复前 | 修复后 |
|---|---|---|
| 重点Excel汇总表 | [文字拼接图片](D:/程序/office-preview-evidence-20261117/excel-before.png) | [排版和表格恢复](D:/程序/office-preview-evidence-20261117/excel-after.png) |
| 真实Word合同 | [文字拼接图片](D:/程序/office-preview-evidence-20261117/word-before.png) | [原页面段落排版](D:/程序/office-preview-evidence-20261117/word-after.png) |
| 合成宽表 | — | [横向分列页面](D:/程序/office-preview-evidence-20261117/wide-after.png) |
| 合成嵌套合同 | — | [页眉页脚和嵌套表格](D:/程序/office-preview-evidence-20261117/nested-word-after.png) |

## Excel 分页与金额保护

- 已有打印区域和页面样式继续使用；通过只保留当前表的临时副本逐表导出，避免 LibreOffice 把其他隐藏/已设打印区域的表重复带入 PDF。
- 未设打印区域时，按实际非空内容和合并范围确定区域，排除仅有格式的远端空白单元格；超宽内容在临时副本采用横向、必要时A3和横向多页，避免把全部列缩成无法阅读的细字。当前表显示具体处理说明，不改原件。
- XLSX 在临时 XML 副本中将公式替换为**原文件缓存值**，保留样式、行列和其他资源；XLS 按 BIFF 缓存值冻结公式。导入后校验数字与原缓存一致；不调用重算，不将转换结果写回业务价格。
- 合成 `1+2`、原缓存 `999` 的测试保留999，并明确提示缓存可能过时。缺失或错误缓存、导入数字不一致均停止转换；不会静默采用新计算值。
- 超200页不截断，不自动修改明确设置的打印区域；返回可解释错误，要求核实原软件打印设置。

## 安全边界与资源

新增服务只处理私有任务副本，**不挂载整套原件、数据库、应用密钥或 Docker API**。原件由现有受控读取函数验证 SHA 后复制为任务输入；转换器加载只读副本，完成后删除任务输入，保留受限私有缓存。

| 项目 | 实际配置/结果 |
|---|---|
| 官方组件 | Debian 签名仓库 LibreOffice 25.2.3.2、python3-uno；独立镜像构建，未在现有容器安装 |
| 运行用户 | 1000:10，非 root |
| 网络 | `network_mode: none`；实测不能连接 NAS LAN 或公网 |
| 权限 | 只读容器根、cap_drop ALL、no-new-privileges，无发布端口 |
| 资源 | 2 CPU、2GiB RAM、128 PID；单任务；临时目录768MiB、noexec/nosuid |
| 实测峰值 | cgroup memory.peak 1056894976 字节，约1008MiB；目标冷转换约39秒 |
| 缓存访问 | 4用户已缓存预览约0.1–0.2秒，生成不同水印 |
| 上限 | 输入40MiB、200页、64工作表、200000单元格、30000行/256列、解压200MiB、单输出100MiB、总PDF缓存1GiB |
| 时间 | 单转换最多90秒；限时1秒演练约1.2秒终止，确认剩余 LibreOffice 进程为0 |
| Web等待 | 最多2个线程等待15秒，其余返回202重试页面；5秒自动刷新，避免4个业务线程同时长期阻塞 |
| 宏和链接 | UNO MacroExecutionMode=NEVER_EXECUTE、UpdateDocMode=NO_UPDATE；外部资源关系和危险外部字段拒绝，普通超链接只形成静态画面；网络禁用作为额外边界 |

缓存标识包含源SHA、扩展名、转换器构建指纹和参数。构建指纹涵盖转换代码、LibreOffice、字体及包版本；基础 PDF 没有用户水印，不设任何公开 URL。每次请求仍执行来源SHA、预览授权、3分钟凭证和用户动态水印。原下载函数未改动。

## 验收记录

| 检查 | 结果 |
|---|---|
| Office/权限/JWT/NAS专项 | **65项通过** |
| 真实/合成转换与视觉证据 | **41项通过**，覆盖XLSX/XLS/DOCX/DOC、公式缓存、合并、宽表、空白尾部、Word页眉页脚/嵌套表格、PDF/图片和并发水印 |
| Word图片 | 真实DOCX原包1个嵌入媒体；生成PDF检出15个图片对象，未丢失嵌入图片 |
| 加密/损坏/外部资源/页数/大小 | 按预期明确拒绝，无原件或文本回退 |
| 来源完整性 | 11条真实原件路径（9个不同SHA）均保持不变；HTTP下载7个注册样本均与原SHA一致 |
| 隔离 HTTP | 新版29/29、回滚旧版29/29、恢复新版29/29；七大菜单、预览图片、原件下载哈希通过 |
| 预览/复制/下载隔离 | 预览用户可获水印PNG；copy/download403，猜测PDF路径404；其他用户、撤销授权、来源SHA改变仍被拦截 |
| 原业务/Linux扩展回归 | 候选801项与旧镜像787项出现完全相同的5 failures/93 errors，无新增失败。主要为缺失 framework-086 gold资料、企业演练目录/Docker CLI及Windows桌面助手用例；未改动这些业务逻辑或伪造通过 |
| 数据库迁移 | `makemigrations --check --dry-run`：No changes detected；未执行 migration，未改在线数据库 |
| 在线服务 | 在线 web/proxy/embedding 镜像和原Compose保持；Tailnet登录200、公网匿名302至Access；NAS自身LAN HTTPS证书校验与登录200 |

Windows 当前直连LAN IP的TLS出现EOF，SSH直连LAN也被关闭；NAS自身LAN HTTPS200、Tailnet与公网正常。该现象发生在 Office 尚未上线时，本次未改路由、防火墙、SSH或Caddy，不能宣称 Windows LAN 全链路验收已通过，也不在本次任务中擅改网络配置。

## 实际文件与镜像

- 工作树：`D:\程序\worktrees\cost-database-nas-business`。
- NAS准备及证据：`/volume1/docker/rongke-workbench/office-preview-prep-20261117/`；`evidence/` 保存JSON和带水印PNG。
- 新业务镜像：`rongke-business:office-preview-20261117`。
- 转换镜像：`rongke-office:20261117-v1`，内部 `build-version` 固定本次转换器/字体指纹。
- 镜像大小：新web约417MB，转换镜像约726MB。
- 文件：`Dockerfile.office-preview`、`Dockerfile.nas-office-web`、`compose.nas-office.yml`、`scripts/office_preview/{worker,convert}.py`、`backend/workbench/office_preview.py`，以及预览视图/模板的小范围接入。
- `scripts/deployment/nas_ops.py` 仅增加 Office 覆盖文件标记识别，避免后续维护回退预览镜像。新增 `office_preview_ops.py` 管理准备、部署和回滚。

证据：`acceptance.json`、`resource-safety.json`、`timeout.json`、`original-hashes.json`、`baseline-comparison.json`、`http-{candidate,rollback,restored}.json`。专项日志 `handoff-security-tests.log`；扩展与旧版日志 `regression-tests.log`、`baseline-regression-tests.log`；迁移检查 `migration-check.log`。

## 待授权上线及回滚

**以下部署尚未执行。** 影响范围：新增独立Office服务和私有缓存卷；仅重建业务web。预计工作台短暂中断约10–40秒，Office首次转换显示后台等待页。Caddy、embedding、Tailscale、Cloudflare连接器/Access/公网闸门不变。没有数据库迁移或业务审批。

已准备快照：`office-preview-prep-20261117/rollback-20261117T142350Z`；收据 `deployment-receipt.json` 固定旧web镜像ID和原Compose哈希。旧镜像保留。部署脚本检查在线镜像/Compose未被他人改变，超时或健康失败自动恢复旧web并停止新Office服务。

明确批准部署后，在 NAS 执行：

```bash
python3 /volume1/docker/rongke-workbench/office-preview-prep-20261117/scripts/deployment/office_preview_ops.py deploy --authorized
```

该命令安装完整隔离构建源码至 `office-preview-release/app`，新增 `compose.nas-office.yml` 和 `data/office-preview`，执行三个Compose文件组合的 `up -d --no-build --no-deps web office`。不会运行 migration。通过健康检查后写入 `config/office-preview-installed` 标记。

一键回滚（上线后需要时）：

```bash
python3 /volume1/docker/rongke-workbench/office-preview-prep-20261117/scripts/deployment/office_preview_ops.py rollback
```

回滚仅恢复旧web镜像及原运维脚本、停止Office、移除新增启用标记；不恢复/覆盖数据库、不删除原件或缓存、不影响其他容器。隔离环境已真实演练旧版49页文本预览恢复，再切回新版66页排版预览，均可登录并下载原始字节。

上线后状态/重启：

```bash
cd /volume1/docker/rongke-workbench
docker compose -f compose.nas-business.yml -f compose.nas-cloudflare.yml -f compose.nas-office.yml ps
docker compose -f compose.nas-business.yml -f compose.nas-cloudflare.yml -f compose.nas-office.yml restart office
python3 app/scripts/deployment/nas_ops.py status
```

未来更新应先修改 `office-preview-release/app` 中源码、构建并在隔离副本验证两镜像，再准备新快照和明确批准上线。不要将旧的 app 构建目录当作新Office镜像源码；原业务主目录和既有Demo配置保留。

部署授权后仍需在三个实际入口复测登录、预览/水印、下载、七大模块和容器恢复；Windows LAN客户端连通性需先确认恢复。当前不得把隔离通过称为在线已修复。

实现参考：[LibreOffice宏执行模式](https://api.libreoffice.org/docs/idl/ref/namespacecom_1_1sun_1_1star_1_1document_1_1MacroExecMode.html)、[文档更新模式](https://api.libreoffice.org/docs/idl/ref/namespacecom_1_1sun_1_1star_1_1document_1_1UpdateDocMode.html)、[PDF导出参数](https://help.libreoffice.org/latest/en-US/text/shared/guide/pdf_params.html)。本次没有使用忽略打印设置、将每表强行压为一页的 SinglePageSheets 模式。
