# 文档渲染窗口用到的第三方组件

这份清单回答一个问题：`viewer/` 里的每一个二进制从哪来、是哪个版本、怎么核对。
目标机器可以是空的——渲染窗口不需要联网，也不需要系统里预装任何东西，
除了 Windows 自带的 .NET Framework 4.x（Windows 10/11 内置）。

## 1. 运行环境

| 组件 | 版本 | 来源 | 说明 |
| --- | --- | --- | --- |
| .NET Framework | 4.8（系统自带） | Windows | `AleAIDoc.exe` 用 `csc.exe` 编译，`/target:winexe` |
| Microsoft Edge WebView2 Runtime | 158.0.4370.x | 微软官方 | 渲染引擎；系统没有时由安装程序静默安装 |

WebView2 运行时是**系统级共享运行时**（和 Edge 一起分发）。安装程序的处理顺序：

1. 先查注册表 `{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}`（HKLM 机器级、HKCU 用户级都查）；
2. 已有就跳过；
3. 没有就用安装包自带的离线安装器（`MicrosoftEdgeWebView2RuntimeInstallerX64.exe`，
   微软签名，`/silent /install`，按当前用户安装，不强制管理员）；
4. 在线安装器没有自带离线文件时才去
   `https://go.microsoft.com/fwlink/?linkid=2124701` 下载，并校验数字签名必须是
   Microsoft Corporation 才执行。

## 2. 编译期 SDK（已提交进仓库）

`viewer/vendor/webview2/` 来自 NuGet 包：

```
包名：Microsoft.Web.WebView2
版本：1.0.4370.26
地址：https://api.nuget.org/v3-flatcontainer/microsoft.web.webview2/1.0.4370.26/microsoft.web.webview2.1.0.4370.26.nupkg
SHA256：1C0DACAC84B70109B3FD42F90C53A0BA942ABC3A87590D7A4E0CCD86E4A06CF4
文件：
  lib/net462/Microsoft.Web.WebView2.Core.dll     (703,328 B)
  lib/net462/Microsoft.Web.WebView2.WinForms.dll  (38,752 B)
  runtimes/win-x64/native/WebView2Loader.dll     (195,424 B)
```

重新获取同样的文件：

```powershell
curl.exe -sSL -o wv2.nupkg "https://api.nuget.org/v3-flatcontainer/microsoft.web.webview2/1.0.4370.26/microsoft.web.webview2.1.0.4370.26.nupkg"
Get-FileHash wv2.nupkg -Algorithm SHA256   # 应为 1C0DACAC…
```

## 3. 界面组件（已提交进仓库，`viewer/web/vendor/`）

全部是 MIT / BSD 许可的前端库，构建时用 npm 取 dist 文件，运行时不联网：

| 文件 | 组件 | 版本 | 用途 |
| --- | --- | --- | --- |
| `markdown-it.min.js` | markdown-it | 14.1.0 | Markdown → HTML（允许内联 HTML） |
| `purify.min.js` | DOMPurify | 3.1.7 | 消毒模型写出来的 HTML，挡掉脚本 |
| `katex.min.js` / `katex.min.css` / `fonts/*.woff2` | KaTeX | 0.16.11 | 数学公式（行内 `$…$`、独立 `$$…$$`） |
| `auto-render.min.js` | KaTeX contrib | 0.16.11 | 正文里自动找公式 |
| `highlight.min.js` | highlight.js | 11.10.0 | 代码块高亮（common 语言集） |
| `hljs-theme.css` | highlight.js github-dark | 11.10.0 | 深色代码配色 |

复现下载（开发机需要 npm）：

```powershell
npm install --no-audit --no-fund markdown-it@14.1.0 katex@0.16.11 dompurify@3.1.7 @highlightjs/cdn-assets@11.10.0
```

## 4. 我们自己的产物

`viewer/dist/` 由 `viewer/build-viewer.ps1` 生成，不进版本库（`.gitignore`），
安装程序打包时会自动编译一次：

```
AleAIDoc.exe                       约 40 KB，源码 viewer/src/*.cs
Microsoft.Web.WebView2.Core.dll    来自上面的 NuGet 包
Microsoft.Web.WebView2.WinForms.dll
WebView2Loader.dll
web/                               界面资源（index.html / app.js / app.css / vendor）
```

`installer/build-installer.ps1` 会把整个 `viewer/dist` 压成 `viewer.zip` 放进安装包，
安装到 `%APPDATA%\nvda\ale-ai\viewer\`。
