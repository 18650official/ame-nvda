# Ale AI 助手 0.1.16：离线安装（图形界面）

这个包不需要联网。里面已经放好：Python 3.12.10、全部依赖（sherpa-onnx、onnxruntime、opencv、rapidocr 等 20 个）、
SenseVoice 语音模型（228 MB）、NVDA 插件（0.1.16）。

## 怎么装

1. 先退出 NVDA（NVDA+Q，选择退出）。
2. 把本压缩包完整解压到一个普通文件夹（不要直接在压缩包里双击）。
3. 双击 `AleAI-Setup.exe`，按向导走：欢迎 → 使用协议 → 填 API Key → 安装 → 完成。
4. 在最后一页点“启动 NVDA”。

向导是标准 Windows 窗口，NVDA 可以正常朗读；协议内容、隐私选项、API Key 都在向导里填。

## 安装程序做了什么

- 保留 `%APPDATA%\nvda\ale-ai\config.json` 和 `consent.json`；
- 其余全部删除（旧 Python、旧依赖、旧模型、截图、日志、备份）；
- 从 `payload\stt` 整份拷贝新的语音服务（python + vendor + models + 脚本）；
- 删掉 `%APPDATA%\nvda\addons\aleAI` 再重新解压插件；
- 自检：模型大小、依赖能否导入、语音服务能否启动。

不比较、不替换、不合并——就是删掉再拷。

## 没有 API Key 怎么办

向导里有“稍后填写”选项；装好后按 `NVDA+Ctrl+空格` 打开设置填 API Key。
之前的 Key 也保存在 `%USERPROFILE%\.ale-ai\key.txt`，向导会自动读出来。
