# Ale AI 助手 0.1.16：离线安装包

这个包不需要联网。里面已经放好：Python 3.12.10、全部依赖 wheel（sherpa-onnx、onnxruntime、opencv、rapidocr 等 20 个）、
SenseVoice 语音模型（228 MB）、NVDA 插件（0.1.16）。

## 怎么装

1. 先退出 NVDA（NVDA+Q，选退出）。
2. 把本压缩包解压到一个普通目录（不要直接放在压缩包里运行）。
3. 双击 `Install-Offline.cmd`，等它显示“安装完成”。
4. 重新启动 NVDA。

## 安装程序做了什么

- 保留 `%APPDATA%\nvda\ale-ai\config.json` 和 `consent.json`；
- 其余全部删除（旧 Python、旧依赖、旧模型、截图、日志、备份）；
- 从 `payload\stt` 整份拷贝新的语音服务（python + vendor + models + 脚本）；
- 删掉 `%APPDATA%\nvda\addons\aleAI` 再重新解压插件；
- 自检：模型大小、依赖能否导入。

不比较、不替换、不合并——就是删掉再拷。

## 没有 API Key 怎么办

如果 `config.json` 不存在（全新安装），启动 NVDA 后按 `NVDA+Ctrl+空格` 打开设置，填 DeepSeek API Key。
之前的 Key 也保存在 `%USERPROFILE%\.ale-ai\key.txt`，安装向导会优先读它；离线安装不读，需要手动填。

## 想用图形界面安装

同一目录下的 `AleAI-Setup.exe` 是原来的在线安装器（需要联网下载依赖和模型）。
离线场景请用 `Install-Offline.cmd`。
