# 小澜 · DuplexVoice

小澜是 Apple Silicon Mac 上的中文双工语音助手原型。它一边播放回答，一边听你说话。你可以用“嗯嗯”让它继续，也可以用“停一下”打断它，或直接换个问题。

语音识别、话轮判断和九种音色的合成都在本机运行。默认的**本地试音只会复述**。启用 DeepSeek 后，应用才会把确认的文字和上下文发给云端生成回答。

## 安装

已在 Apple M2、16 GB 统一内存、macOS 26.6.2 上测试。需要 Swift 工具链、Git、[uv](https://docs.astral.sh/uv/) 和 Python 3.12。当前依赖在这台机器上使用了 macOS 26 的二进制包，较早版本的系统兼容性尚未验证。首次运行需从 Hugging Face 下载约 4.25 GB 模型文件。

> 本仓库的原创代码采用 [MIT 许可证](LICENSE)。模型权重单独下载，适用各自的许可。默认配置使用的 Jev-Tiny 权重受 CC BY-NC-SA 4.0 非商业条款约束。

```sh
git clone https://github.com/limit-coding/DuplexVoice.git
cd DuplexVoice
uv venv --python 3.12
uv pip install -r requirements.txt
.venv/bin/python download.py
./build.sh
open "$HOME/Applications/小澜.app"
```

下载脚本锁定模型版本并校验大文件的 SHA-256。应用以本机临时签名构建，运行时依赖仓库内的 Python 环境和模型。请保留项目目录，移动后重新执行 `./build.sh`。应用启动时会在内存中生成一小段音频预热模型，麦克风默认关闭。

## 第一次试用

1. 从左侧音色菜单选一种声音，点击「试听」。九种音色均可在本机合成，试听不会进入对话或请求 DeepSeek。应用会记住音色，下一轮回复生效。
2. 点击「开始试音」，允许麦克风。可以说“请帮我看一下明天北京的天气”。本地试音只会复述这句话。尝试在播报中说“嗯嗯”“停一下”或直接换个问题。可按 Esc 结束当前回复，点「结束收音」关闭麦克风。
3. 点击「启用智能对话」，选择「使用终端中的 DEEPSEEK_API_KEY」，或手动输入 API Key 并启用。看到「智能对话」后，点击「开始对话」，或直接发文字。比如“用三句话讲讲彩虹为什么有颜色”。切换模式会结束收音并清空上下文。手动输入仅当次有效。选择终端方式后，应用只记住这个选择，每次启动用 `/bin/zsh -lic` 加载用户的 shell 启动配置并读取 `DEEPSEEK_API_KEY`。切回本地试音可关闭。
4. 如果看到「耳机模式」，系统语音处理未能启动，应用会自动使用普通麦克风，请戴耳机防止回声。如果没有音频输入，在「系统设置 → 隐私与安全性 → 麦克风」核对权限。如果自动停顿过多，先用耳机对比外放。切换输入输出设备后如有提示，再次开启收音。

## 运行方式与边界

SwiftUI + AVAudioEngine 负责采集、系统语音处理（含回声消除）和可中断播放。16 kHz 单声道音频通过匿名管道传给 Python，每包 32 ms。Swift 播放器在音频真正播完时回传序号。应用没有监听本地网络端口，也不主动保存录音、密钥或对话历史。应用需保留在运行状态，最小化窗口不会中断已开启的收音。

- Silero VAD 连续 3 帧判断有人声时暂停播报，约 384 ms 尾静音后开始最终转写。如 Silero 不可用则回退到能量检测。实际延迟还包含设备缓冲和模型计算。
- Qwen3-ASR 以普通话为主，约 1.5 秒开始尝试临时字幕，之后每约 2 秒滚动重识别，句尾重新识别确认。临时字幕不会发送给 DeepSeek。单次连续发言上限 90 秒，建议使用短句。
- Jev-Tiny 对片段尾部最多 8 秒估计话轮完成概率，低于 0.48 时适当延长等待。这是原型阈值。附和和停止用转写后的独立短语规则判断，未做专门的声纹、多人场景或语义打断训练。
- Qwen3-TTS 默认使用 Vivian，可选 Serena、傅叔、Dylan、Eric、Ryan、Aiden、Ono Anna 和 Sohee。用 `.venv/bin/python -m scripts.voices` 可预先生成九段试听音频，保存在本机的 `examples/voices/`。DeepSeek 回复按标点与长度切分，每段约每 320 ms 音频输出一块。端上模型共用一个 MLX 工作线程，语音检测和播放可并行运行。取消时丢弃在途推理结果，已提交到硬件的一次计算可能仍会完成。
- 云端使用 [DeepSeek 官方接口](https://api-docs.deepseek.com/zh-cn/)，模型名为 `deepseek-flash`，关闭思考，采用 SSE。只在启用后提交确认的文字和最近最多 16 条上下文。被打断时只有已完整播出的短句写入助手历史。屏幕仍可显示已生成文字和「已打断」标记。云端调用可能产生费用。
- 「识别与判断」统计最终 ASR 与 Jev 耗时，包含等待本机推理线程的时间。「首段语音」统计提交文本到第一段音频生成，云端模式包含等待 DeepSeek 的时间。两者均不代表用户停口到实际听见声音的完整延迟。
- 当前为手动开启持续监听的桌面原型，无唤醒词、工具执行或长期记忆。

## 验证

在项目根目录执行。单元测试不需要模型、麦克风或 API Key。完整语音测试还需要已下载的模型、macOS 的 Tingting 语音和 ffmpeg。

```sh
.venv/bin/python -m unittest discover -s tests -v
.venv/bin/python scripts/smoke.py
check_dir=$(mktemp -d)
swiftc -swift-version 5 Sources/AudioIO.swift tests/Playback.swift -o "$check_dir/playback"
"$check_dir/playback"
```

模型冒烟测试用 macOS 的 Tingting 生成输入，需安装 ffmpeg，模拟音频播放回执，不打开麦克风。Swift 音频测试向默认输出设备提交全零 PCM。两者均不能测量真实房间中的扬声器回声。

## 模型来源与许可


- [mlx-community/Qwen3-ASR-0.6B-4bit](https://huggingface.co/mlx-community/Qwen3-ASR-0.6B-4bit)，Apache 2.0。
- [FunAudioLLM/Qwen-Audio-3.1-Jev-Tiny](https://huggingface.co/FunAudioLLM/Qwen-Audio-3.1-Jev-Tiny)，权重为 CC BY-NC-SA 4.0，仅供符合许可的非商业使用。
- [mlx-community/Qwen3-TTS-12Hz-0.6B-CustomVoice-4bit](https://huggingface.co/mlx-community/Qwen3-TTS-12Hz-0.6B-CustomVoice-4bit)，Apache 2.0。
