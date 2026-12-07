# 第三方组件与许可证

本仓库分两块，许可不同：

| 范围 | 许可证 | 文件 |
| --- | --- | --- |
| `addon/`（NVDA 插件，与 NVDA 同进程运行） | GPL-2.0-or-later | [`LICENSE`](LICENSE) |
| `stt/`、`viewer/`、`docs/` 及将来抽出的独立内核 | MIT | [`LICENSE-MIT`](LICENSE-MIT) |

理由：NVDA 本体是 GPLv2，插件在同一进程里 `import` 它的模块，按 GPLv2 的解释构成衍生作品；
而侧车（Python 服务）和阅读窗口（C#）是独立进程、只通过本地 socket / 命令行通信，不构成链接。
详见 [`docs/EXTRACTION-ANALYSIS.md`](docs/EXTRACTION-ANALYSIS.md)。

## 打包/运行时用到的第三方组件

| 组件 | 用途 | 许可证 |
| --- | --- | --- |
| NVDA | 宿主（插件部分） | GPL-2.0 |
| Python 3.12 embeddable | 侧车运行时 | PSF License |
| sherpa-onnx | 本地语音识别 | Apache-2.0 |
| SenseVoice 模型（sherpa-onnx-sense-voice-zh-en-ja-ko-yue-2024-07-17） | 语音识别模型 | 见模型仓库（FunAudioLLM/SenseVoice） |
| onnxruntime | 推理运行时 | MIT |
| RapidOCR（rapidocr-onnxruntime） | 本地 OCR | Apache-2.0 |
| OpenCV（opencv-python） | 图像处理 | Apache-2.0 |
| pypdfium2 / PDFium | PDF 解析与渲染 | BSD-3-Clause / Apache-2.0（含 PDFium 的 BSD 条款） |
| NumPy | 数值计算 | BSD-3-Clause |
| Pillow | 图像 | MIT-CMU |
| PyAudio | 音频采集 | MIT |
| markdown-it | Markdown 渲染 | MIT |
| KaTeX | 公式渲染 | MIT |
| highlight.js | 代码高亮 | BSD-3-Clause |
| DOMPurify | HTML 清洗 | MPL-2.0 OR Apache-2.0 |
| Microsoft Edge WebView2 Runtime | 阅读窗口内核 | Microsoft 软件许可条款 |
| Microsoft Edge WebView2 SDK（.NET） | 宿主 API | Microsoft 软件许可条款 |

## 说明

- 本仓库**不包含** NVDA 的源代码，也不复制其虚拟缓冲区、对象模型等实现；
  与 NVDA 的交互只通过公开的 Python API（插件内）或本地进程间通信。
- 语音模型与 OCR 模型体积较大，随离线安装包分发，不在 git 仓库里。
- 如果要把本项目发布到 NVDA 官方插件商店，插件部分必须保持 GPL 兼容。
