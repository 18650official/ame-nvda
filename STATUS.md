# 状态清单（更新：0.1.7 升级与卸载）

## 0.1.7 安装器修复（已验证）

- 升级保留 config.json 的所有键、API Key（key.txt 或 config.api.api_key）和聊天记录；新增设置键由插件默认值补齐。
- 在安装向导里新填 API Key 时，同时写入 key.txt 和 config.api.api_key；留空则原 Key 不动。
- 隐私选项（consent.json）会预加载；选项未变化时保留原同意时间。
- Python 目录写版本标记，版本不一致时清空重装。
- wheel 依赖写 install-manifest.json，记录每个包的名称、版本、文件名；指纹不一致时清空 vendor 重新安装；旧版本没有记录时首次升级会重装一次。
- 旧插件备份移到 `%APPDATA%\nvda\ale-ai\backups`，不再留在 addons 目录里被 NVDA 当成第二个插件加载。
- 自动移走 `%APPDATA%\nvda\globalPlugins\aleAI` 旧开发版，删除 `aleAI.disabled` 和旧的 `aleAI.bak-*`。
- 安装完成弹窗询问是否立即重启 NVDA；完成页显示安装后的版本，并提示必须重启。
- 生成 `uninstall.bat` 和 `uninstall.ps1`：删除 addons 里的插件、旧 globalPlugins 副本，可选删除配置、聊天记录、Key 和模型。
- 安装器启动失败会写 `%TEMP%\AleAI-install-crash.log`，避免静默退出。
- 安装包 dry-run 通过，只剩 Hugging Face 主地址超时的网络警告。

# 状态清单（更新：0.1.6 验证码权威识别与上下文清空）

## 已完成并验证

- 验证码权威识别 read_captcha：只框验证码图，原图加红色盲、绿色盲、蓝色盲三种滤镜，各放大 5 倍、对比度 1.3，分四次发给不带系统提示、不带工具、不带历史的新请求；按位投票，返回 text、agree、conflict、diff_positions、votes。
- 验证码决策链：四次一致直接输入；1-2 位不同只复查那几位（verify_char，ocr_scene 保底）；四次完全不同直接刷新验证码。
- 上下文清空：说“清空上下文/缓存/历史记录/对话”等即清空消息、摘要、输入历史和思考记录，长期归档保留；同一句带“识别/输入”等任务时，清完继续做。设置里新增“说清空上下文时自动清空”开关，默认开。
- 当轮截图只保留最近 2 张（prune_images），旧图移出上下文；模型日志新增 ptok/ctok，可量化上下文占用。实测单轮约 23k-25k token。
- 文字验证码规则改为先看结构：0 是闭合椭圆、D 有直边加弧、Y 有单竖、X 是四臂交叉；禁止用“被旋转的 0”解释带直边的形状；两视角一致才输入。
- 本地逐字 OCR：ocr_scene 支持 split=N 或 cells；实测 RapidOCR 对扭曲手写体验证码整串和单字都返回空，因此只作弱参考。
- 安装包：build-installer 现在把 image_ops.py、ocr.py 与 server.py 一起打进负载，install.ps1 复制到 stt 目录；wheel 解析支持 cp3x-abi3，跳过 Python 2 的 pyreadline，修掉 opencv 被误判为“没有 wheel”的阻塞。
- 安装包 dry-run 通过（仅剩 Hugging Face 主地址超时的网络警告，会走 hf-mirror）。
- 单元测试：core 16、image_ops、ocr_cells 4、input_release、scene 5、scene_mapping 9、scene_tools 25，全部通过。
- 实机样本：8QDY 四次独立读数全部正确；SQM9 四次全部正确（旧主模型读成 SOM9）。

## 仍需人工确认

- 在干净机器上跑完整安装包：下载 Python 3.12、wheel、SenseVoice 模型并启动语音服务。
- 真实网站验证码的连续通过率和刷新按钮定位。
- 多显示器、负坐标、DPI 缩放下的截图映射。
- 语音服务孤儿进程清理。
- GitHub Release 资产下载校验。

## 已知限制

- read_captcha 每次 4 个请求，约 4-6 秒；比单次慢，但比填错重试快。
- 本地 OCR 对扭曲手写体验证码基本不可用。
- 视觉模型对个别字符仍可能四次都错；目前靠多数投票和单字复查兜底。
- 截图后 wx.Image 处理在 worker 线程，理论上非线程安全，目前实测可用。
