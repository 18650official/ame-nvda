# 1.1.0：待打包清单（PDF 双视口 + 渲染器改动）

- 编写日期：2026-12-07
- 版本号：`addon/manifest.ini` = **1.1.0**
- 上一发布版：0.1.16；0.1.17 / 0.1.18 / 0.1.19 是内部构建，**从未发布**
- 目标：在这个版本里一次性把渲染器和 PDF 都发出去

## 1. 这一版相比 0.1.16 多了什么

| 改动 | 文件 | 影响面 |
| --- | --- | --- |
| PDF 双视口（左原页、右文字） | `stt/pdfdoc.py`、`stt/pdfworker.py`、`viewer/*` | 新能力 |
| 渲染器自己的看图会话（三段图 → Markdown） | `stt/pdfvision.py` | 新能力 |
| 公式转 TeX（符号表 + `$...$` / `$$...$$`） | `stt/pdfdoc.py` | 新能力 |
| 逐页校对（raw/apply/revert，`edited/` 优先） | `viewer/*`、`tools.py` | 新能力 |
| 文字查找（`document_view(find)` 与窗口内 Ctrl+F） | `viewer/web/app.js`、`tools.py` | 新能力 |
| 一页一屏 + 底部实体翻页栏 | `viewer/*` | 交互定稿 |
| `read_pdf` 工具 + 规则 86–89 | `addon/…/tools.py`、`prompts.py` | 新能力 |
| 文档渲染窗口（Markdown/Office） | `viewer/*`、`stt/docmd.py` | 新能力 |
| 分栏宽度（拖拽 / `‹ ›` / 快捷键 / `pane`） | `viewer/web/*`、`viewer/src` | 新能力 |
| 窗口不再把 PDF/Office 当文本读 | `viewer/src/AleAIDoc.cs` | 修错 |
| 解析进程随窗口退出 | `stt/pdfworker.py` | 修错 |
| 安装器共享文件夹路径修正 | `installer/install.ps1` | 修错（已在 0.1.16 补丁里） |

## 2. 现在的部署状态（本机）

### 阅读区：一页一屏

- 文字区只渲染**当前这一页**，页码就是 PDF 页码，前端不再推断“读到哪一页”；
- 缓存半径仍是 3（上一页 / 这一页 / 下一页），翻页秒切并自动补下一页；
- 底部固定栏：`上一页 | 第 N 页 / 共 M 页 | 下一页`，首页/末页分别禁用；
- 页码只在两处出现：左侧原页的标题条、底部翻页栏（顶栏不再重复）；
- 跳到远处（孤岛）仍然清空重建三页，消抖 500 毫秒；
- `Ctrl+F`：本页高亮查找，`Enter`/`Shift+Enter` 上下跳，`Esc` 关闭；
  本页没有则查已转写过的页并跳过去。
### 看图转写（渲染器自己的会话）

- 扫描页不再走本地 OCR，而是把这一页按 300dpi 渲出来，切成三段
  （上 40%、中 40%、下 40%，相邻重叠 10%），每段 **1280 宽、PNG 无损**，
  带上 `（P209.a）` 这样的编号一起发给视觉模型；模型回 Markdown（公式 `$...$` /
  `$$...$$`），渲染器存进 `<work>\vision\<文件摘要>\0209.json`，这一页以后都用它。
- 会话由 `stt/pdfvision.py` 维持：只保留最近两页的文字当上下文，不重发旧图。
- 失败（没 key、断网、模型抽风）自动退回本地 OCR，窗口上会写原因。
- 实测：一页三段 **4.5–5.5 秒、约 2.9k token**；三页九张 **16.5 秒**。
  1280×730 刚好躲开传输层的长图降采样（1280×1825 的整页会被缩到 1090×1554）。
- 配置：`config.json` 的 `api.api_key` / `api.vision_model`（默认 `deepseek-chat`，
  `deepseek-flash` 是推理模型，会把 token 烧在思考上，别用）。

### 插图坐标（模型指位置，我们裁图）

模型没法“生成图片”，所以约定它只**指位置**：遇到 Markdown/TeX 表达不了的图，
输出一行 `![图 7.1.1](shot:<那张图的哈希>:左,上,右,下)`。解析器拿到后：

1. 用哈希在**本次上传的那三张图**里找到原图（`pdfvision.VisionSession.uploads`）；
2. 按坐标裁下来，四周放 2% 余量，存成 `<work>\images\fig-p0209-1.png`；
3. 把那行标记改写成 `![图 7.1.1](images/fig-p0209-1.png)`，再交给窗口渲染。

闸门（默认值在 `FigureManager` 里）：一页最多 3 张；每张至少 120×120 像素；
单张面积不超过该段图的 55%；一页所有插图合计不超过 75%；哈希对不上就明说
“没有取到”，不做任何猜测。提示词里另有一层约束：**只有理工科的示意图、
函数图、电路图、位域表、有图号/图注的图才截**，漫画、照片、装饰插图、
英语课本配图一律不截——宁可不截。

**扩边规则**（模型框常常只框住“看得清的内容”，实测第 209 页的圆被切了顶）：

- 左右各放 10% 的边；
- 上面放 10%，再往上吸到第一条空白行（上限 30% 框高），把图形顶部补回来；
- 框贴着段上边界时额外多探半个框（图压在段接缝上）；
- 下面**不放边**：图注和正文紧跟其后，放边会把整段话吞进来；只有下面确实是空白
  （≥70% 的行无墨迹）才扩 10%；
- 裁图从**整页图**上裁（不是从段上裁），所以扩出去的部分不会被段边界截断。


实测第 209 页：模型把图 7.1.1 的有向图框了出来，裁出 436×306 PNG，
正文里那一行变成了可朗读的 `![图 7.1.1]`，NVDA 会念“图 7.1.1，图片”。

| 位置 | 内容 | 部署方式 |
| --- | --- | --- |
| `%APPDATA%\nvda\addons\aleAI` | 0.1.19，含 `read_pdf` | `install-dev.ps1` |
| `%APPDATA%\nvda\ale-ai\viewer` | 34 个文件，`AleAIDoc.exe` 含 `/api/pdf*` | 手工 `Copy-Item viewer\dist\*` |
| `%APPDATA%\nvda\ale-ai\stt` | `pdfdoc.py`、`pdfworker.py` 等 | 手工拷贝 |
| `D:\Dev\Rust\ALE\ame-nvda\stt` | 侧车实际运行位置（`config.json` 指向这里） | 仓库 |

注意：`document_viewer.find_viewer_exe()` 的查找顺序是
**`%APPDATA%\nvda\ale-ai\viewer` → 插件目录 → 仓库 `viewer\dist`**。
所以只改仓库不部署 `viewer` 目录，用户拿到的还是旧 exe（这次就踩了这个坑，
`/api/pdfopen` 回 404）。

## 3. 打包前必须做的事

1. `addon/manifest.ini` 版本已改 0.1.19；确认 `changelog`（如果 manifest 里有）同步。
2. **离线包要补 `pypdfium2` 的 wheel**。`stt/requirements.txt` 已加，但
   `installer\build-installer.ps1` 的 wheels 清单是手写的，需要把
   `pypdfium2-5.15.2-*.whl`（含 `pypdfium2_raw`，里面是 pdfium.dll，约 8 MB）
   下载到离线包的 `downloads` 目录。
3. `$script:ServerModules` 已加 `pdfdoc.py`、`pdfworker.py`（已确认在列表里）。
4. `viewer.zip` 由 `build-installer.ps1` 重新从 `viewer\dist` 打包，先跑
   `viewer\build-viewer.ps1`。
5. 跑 `installer\build-installer.ps1 -Check` 做 dry-run。
6. 安装脚本、`build-installer.ps1` 必须是 **UTF-8 BOM**；编辑后检查前三个字节
   `EF BB BF`（这两个文件今天已经被编辑器删过一次 BOM）。

## 4. 已知缺口（不阻塞打包，但要写进 release notes）

- 扫描件插图还没接“让大模型框出插图再截图”那条路；文字版的页面位图能提取。
- 单页 PDF 交给大模型在线识别没接。
- 书上页码 ≠ PDF 页序时，只“把两个数都报出来”，没有“问一次记住”。
- 目录页 OCR 有点线噪声（“……131”），交给助手整理。
- 扫描页一页 5–8 秒；i3-2310M 那档机器会更慢，目标是把整页 OCR 收敛到视口范围。
- 复杂表格（位域表、跨页表）仍会散成段落。

## 5. 打包命令（照抄即可）

```powershell
cd D:\Dev\Rust\ALE\ame-nvda
powershell -NoProfile -ExecutionPolicy Bypass -File viewer\build-viewer.ps1
powershell -NoProfile -ExecutionPolicy Bypass -File build.ps1
powershell -NoProfile -ExecutionPolicy Bypass -File installer\build-installer.ps1 -Check
powershell -NoProfile -ExecutionPolicy Bypass -File installer\build-installer.ps1
```

产物：`aleAI-0.1.19.nvda-addon`、`AleAI-Setup.exe`。

**离线整包**目前还没有专门的构建脚本，是 `offline-build\` 里手工组装的
（`install-offline.ps1` + `payload\` + `downloads\`；0.1.16 那次补丁的 recipe 在
`_probe\patch_offline.ps1`）。这一版要重做时，除了替换 `payload\aleAI.nvda-addon`
和 `viewer.zip`，还要把 `pypdfium2` 的 wheel 放进 `downloads\`，否则空机器上
`read_pdf` 会因为缺 pdfium 直接失败。建议顺手把这一步写成脚本，别再手工拼。
