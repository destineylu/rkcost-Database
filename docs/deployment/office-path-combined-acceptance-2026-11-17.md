# Office 高保真预览与跨平台路径显示：合并验收

日期：2026-11-17（America/Los_Angeles）。分支 `codex/office-preview-fidelity`，在此前 Office 提交 aeff6d1 基础上合并路径展示修复。**用户明确批准后，合并版本已于2026-11-17约16:01–16:08 UTC完成受控上线及重启回归。**

## 本次合并内容

新增 `backend/workbench/document_display.py`，使用 `ntpath.basename` 和纯路径对象统一识别 Windows、POSIX、混合分隔符及UNC路径。此工具只生成显示标签，不参与文件访问、来源身份或授权判断。

已覆盖：资料库列表、正文检索结果、合同检索与文件夹标签/提示、在线预览与后台等待页标题、复制文字页面、原件下载文件名、供应商附件名称。登记清单导出的路径展示列也使用相对位置，保留原列顺序和其他数据。已知来源根目录仅显示项目相对位置；无法可靠识别的绝对路径只显示文件名。重名文件保留各自资料编号及可识别的相对目录。

数据库中的历史 `original_path`、索引和权限身份仍保留原值。未批量替换 `D:\程序\database`，未修改来源映射、SHA验证、权限计算、审批或价格逻辑。原下载函数仍读取经过来源验证的原始字节，仅修改 Content-Disposition 中的文件名标签。

Office视觉预览继续使用此前已验收的隔离 LibreOffice → 私有PDF → PDFium → 用户动态水印。文字提取保留在copy授权入口，转换失败没有文本或原件下载回退。

## 指定真实文件与截图

| 文件 | 视觉结果 | 来源SHA-256 |
|---|---|---|
| B座卫生间增加插座工程技术标准.doc | 3页；逐页查看正文、缩进、段落及第3页材料表格，标题仅为文件名 | `9a9ef43692bf12e8208b24d899efc71e02824909cc36a4f3d5085592c99e417c` |
| A座走道 - 中庭 卫生间工程.xlsx | 48张工作表/66页，首张报价汇总表1页，合并表头、边框、金额列保留；目录显示页码范围 | `c67776d3a841034f5df3ead930abd6b4727d9a4edc55fdbd5181122d8b0e4833` |

实际浏览器截图（隔离站点，均已查看）：

| 页面 | 修复前 | 合并修复后 |
|---|---|---|
| 指定DOC第1页 | [历史路径及文字拼接](D:/程序/office-path-evidence-20261117/b-standard-before-browser.png) | [清晰文件名与排版](D:/程序/office-path-evidence-20261117/b-standard-browser.png) |
| 指定DOC第2/3页 | — | [第2页正文](D:/程序/office-path-evidence-20261117/b-standard-page2-browser.png)、[第3页材料表格](D:/程序/office-path-evidence-20261117/b-standard-page3-browser.png) |
| Excel汇总 | [旧文本预览](D:/程序/office-path-evidence-20261117/excel-summary-before-browser.png) | [表格与合并表头](D:/程序/office-path-evidence-20261117/excel-summary-browser.png) |
| 资料库/正文检索 | — | [文件名、相对目录和重名编号](D:/程序/office-path-evidence-20261117/library-browser.png) |
| 复制文字 | — | [正确的文件名标题](D:/程序/office-path-evidence-20261117/copy-page-browser.png) |

浏览器使用独立的临时Chrome实例，通过SSH标准输入输出连接隔离HTTP站点，在保留Cookie安全标志的情况下模拟NAS入口的Host/Origin；使用保留的 `.invalid` 测试域名并显式拦截重定向。未改变Windows网络、证书信任或用户浏览器配置，没有关闭证书验证。截图不是公网或线上已更新的证明，真实入口仍需授权上线后复测。

## 最终测试结果

| 验收 | 结果 |
|---|---|
| 路径/Office/权限/JWT/NAS专项 | **72/72通过**。含Windows/POSIX/混合分隔符、UNC、中文、重名、下载头、复制页和存储身份不变 |
| 转换、真实页面及异常样本 | **44/44通过**。包含指定DOC、原Excel、XLS/DOCX、Word嵌套表格/页眉页脚/图片、缓存公式、超宽表和异常文件 |
| 合并版隔离HTTP | **66/66通过**，包含七大菜单、8个注册样本的预览/水印/下载SHA、文件名与路径隐私、资料库和复制页、两份重点文件检索 |
| 旧版回滚 | **32/32通过**，验证可重新登录、七大菜单和原件下载；旧版预览与历史标题问题按预期恢复 |
| 再恢复合并版 | **66/66通过**，再次确认排版和路径展示修复生效 |
| 实际Chrome | 两份重点文件预览、DOC三页、复制页和资料库均截图核实；用户名/时间水印正常，无历史绝对路径标题 |
| Linux/业务扩展 | 811项运行结果为5 failures/93 errors，**失败清单与未修改旧镜像完全一致，无新增失败**。缺失gold资料、企业演练环境、Docker CLI与Windows桌面助手用例仍未修复；不能宣称全套811项全绿 |
| 原有展示测试调整 | 旧断言要求页面/导出出现NAS绝对目录，现按本任务改为文件名/相对位置，同时验证原始台账路径未改写 |
| 数据库迁移 | `makemigrations --check --dry-run`：No changes detected；未运行migration |

权限回归继续覆盖登录、资料范围、独立preview/copy/download、预览凭证绑定用户/会话/3分钟有效期、撤销后立即拒绝、动态水印、缓存PDF不公开，以及Cloudflare JWT与公网闸门。没有放宽任何已有授权。

## 数据与资源证明

- NAS在线库与隔离库的 **5979条来源身份**（id、original_path、asset_id）完整摘要一致：`f013fd466e8b615c0bbe52f6c277722534c416e0d72ab6bc44aca536bdaad296`。历史Windows路径仍作为来源身份保留。
- 抽查12条真实原件路径，SHA全部不变；HTTP原件下载与入库SHA一致。没有更改真实资料、正式价格或审批状态，没有重新OCR或迁移历史数据。
- 复用已验收的 `rongke-office:20261117-v1`：LibreOffice 25.2.3.2、非root 1000:10、network none、无发布端口、只读根、cap_drop ALL/no-new-privileges、2核/2GiB、单任务90秒上限；仅挂载私有/jobs，不挂载整套原件或密钥。
- 合并验收观察到峰值内存1052012544字节，约1GB。缓存、公式冻结、打印区域/宽表安全分页及后台202等待策略保持此前实现。

## 当前在线状态与边界

上线前在线web镜像与原Compose哈希均未变化；经用户明确授权，现已安装合并镜像及Office启用标记。旧Office-only包位于 `office-preview-prep-20261117`，已放置 `SUPERSEDED_BY_OFFICE_PATH` 标记，旧入口拒绝部署；两项只允许合并上线。

只读入口基线：NAS本机LAN HTTPS验证200；Windows访问Tailnet登录200，Cloudflare匿名302进入Access。**Windows直连LAN仍出现原有TLS握手异常**，这一问题在候选尚未上线时已存在；本次没有更改Caddy、SSH、Tailscale、路由或防火墙，也不能把NAS本机LAN正常等同于Windows LAN全链路通过。

## 实际交付与一次部署范围

- 新web镜像：`rongke-business:office-path-preview-20261117`。
- Office镜像：`rongke-office:20261117-v1`；原Office-only web镜像未上线。
- NAS合并准备目录：`/volume1/docker/rongke-workbench/office-path-prep-20261117`。
- 证据：该目录 `evidence/`，以及 `release-tests.log`、`final-extended-tests.log`、`release-visual-tests.log`、`http-{combined,rollback,restored}.log`、`migration-check.log`。
- 回滚快照：`office-path-prep-20261117/rollback-20261117T152230Z`；收据 `deployment-receipt.json` 保存旧web镜像ID、原Compose哈希及运维脚本。

**已获得本次受控上线授权并执行。** 上线仅替换web镜像、增加Office服务和私有缓存，初次部署命令约8.5秒完成；大型Excel首次转换可能后台等待约一分钟。Caddy、embedding、Tailscale、Cloudflare连接器和Access策略均保持。

本次已执行的首次安装命令（已有发布目录时不要重复执行）：

```bash
python3 /volume1/docker/rongke-workbench/office-path-prep-20261117/scripts/deployment/office_preview_ops.py deploy --authorized
```

脚本先检查快照后的在线镜像/Compose未变化，安装源码到 `office-preview-release/app`，配置 `compose.nas-office.yml` 和 `data/office-preview`，执行组合Compose的 `up -d --no-build --no-deps web office`，健康失败自动恢复旧web。无数据库迁移命令。

回滚仅撤回本次web与Office服务：

```bash
python3 /volume1/docker/rongke-workbench/office-path-prep-20261117/scripts/deployment/office_preview_ops.py rollback
```

不覆盖数据库，不删除原件或现有卷，不停止其他服务。恢复旧web意味着撤回两项展示修复；新缓存及证据保留，不暴露无水印PDF。授权部署后再复测三个真实入口、七大模块、两份重点原件、水印/权限及容器恢复。


## 已上线验收补充

- 上线及主动重启后，`rongke-business-web-1`、`rongke-business-office-1`均healthy；restart策略为unless-stopped。Caddy、embedding、Cloudflare及Tailscale容器未重建。未运行数据库迁移。
- 线上HTTP **70/70通过**；重启后再次 **70/70通过**。包含管理员登录、七大菜单、8份真实Office文件的排版页面/带水印PNG/原件下载SHA/文件名/资料库/复制文字，以及未登录访问preview/image/download/text的302拦截。
- Tailnet真实HTTPS证书验证、管理员登录、Secure会话、七大菜单、PDF下载SHA，以及4客户端共8次并发价格查询全部通过，重启后复测亦通过。Windows curl曾握手失败，但Python默认可信TLS客户端完整测试通过。
- NAS本机LAN入口证书验证200。Windows直接LAN此前握手异常仍未解决，不能宣称全客户端LAN验收通过。NAS本机直接解析Tailnet域名也出现DNS失败；Windows Tailnet测试正常，未修改系统DNS。
- Cloudflare curl匿名请求302至Access；Python默认User-Agent请求403。本轮没有可用的旧Access登录会话，**未重新完成公网授权邮箱登录后的业务和手机蜂窝验收**，不将边缘拦截视为完整公网验收。
- 线上5979条(id, original_path, asset_id)与上线前隔离副本逐条相等，SQLite只读quick_check为ok。8份原件下载SHA全部一致；没有修改原件、审批或业务价格数据。登录会话及预览/下载审计由应用正常产生。
- 实际线上Chrome页面经私有SSH中继取图，仍由生产Caddy/应用处理，非公网登录证据。已查看指定DOC第3页材料表格及Excel汇总截图；DOC共3页，Excel48张工作表66页、汇总表1页，动态用户名/时间水印正常。第一次取图被主动重启打断，完整重跑通过，最终截图均为重启后版本。
- 线上空闲采样：Web约154.3MiB、Office约9.2MiB；Office上限2CPU/2GiB，与隔离转换峰值约1GB区分。未在生产压测资源极限。
- 线上截图/报告保存在 `D:/程序/office-path-live-20261117`，并归档到NAS准备目录 `evidence/live/`。包括 `http-production.json`、`http-production-after-restart.json`、`tailnet-acceptance.json`、`browser-acceptance.json`、`public-gate.json`及`live-source-identity.json`。

线上视觉证据：[DOC材料表格](D:/程序/office-path-live-20261117/b-standard-page3-browser.png)、[Excel汇总](D:/程序/office-path-live-20261117/excel-summary-browser.png)。

日常启动（NAS部署根目录）：

```bash
docker compose -f compose.nas-business.yml -f compose.nas-cloudflare.yml -f compose.nas-office.yml up -d --no-build --no-deps web office
docker compose -f compose.nas-business.yml -f compose.nas-cloudflare.yml -f compose.nas-office.yml logs --tail=100 web office
```

回滚继续使用前述 `office_preview_ops.py rollback`，仅恢复旧Web并停止Office，不恢复数据库，不删除缓存。首次安装脚本不是未来版本更新入口，已有发布目录时须准备新候选和新快照。
