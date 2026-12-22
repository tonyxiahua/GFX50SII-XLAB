# 验证记录 · R23 RC1

我们把「程序能运行」「画面出现了想要的效果」和「相机可以稳定拍摄」分开记录。2026-12-22 机主已确认 GFX50S II 2.12 用 R23 正常开机和拍摄。机内录制、回放、效果和长期稳定性仍需分项验证。

## 可以从仓库复跑

| 要检查什么 | 在项目根目录执行 | 依赖 |
| --- | --- | --- |
| 升级格式、损坏输入、边界和摘要一致性 | `python3 -IB r23/tests/test_update.py` | Python 3.9+ |
| 90,802 组亮区取舍和计算预算 | `python3 -IB r23/tests/test_budget.py` | Python 与 C11 编译器 |
| 24 组合成输入与输出摘要 | `python3 -IB r23/tests/test_vectors.py` | Python 与 C11 编译器 |
| 重编译 10,852 字节 ARM 光晕函数 | `python3 -IB r23/tests/verify_kernel.py` | 本轮使用 Apple Clang 21.0.0，其他版本的机器码可能不同 |
| ARM 上运行合成图并与参考实现比对 | `python3 -IB r23/tests/test_arm.py` | Unicorn 2.1.4 Python 绑定 |
| 查看试机包内容 | [直接下载并解压](INSTALL.md) | R23 RC1 试机 ZIP，无需旧版 |
| 可选开发验证 | [从已知旧包重建](../r23/README.md) | 一组指定旧包，仅用于复核 |
| 在 Mac 上运行相机菜单 | [构建和启动](../mac-emulator/README.md) | 原厂 2.12 DAT。8T 示例还要有 R23 ZIP |
| 检查视频时序、时间码和帧编号 | `python3 -IB xlab/tests/test_hfr.py` | Python 3.9+，无需固件 |
| 模拟录制 1080p60 / 120 MOV | [录制和独立验收](../mac-emulator/README.md#录制-1080p-60-和-120-fps) | 新版构建、原厂 DAT、FFmpeg。单独复验样片可用 Swift |
| 在模拟 ARM 上录制 2656×1494 29.97p | [模拟 ARM 内录](../mac-emulator/README.md#模拟-arm-内录) | Clang、原厂 DAT、新构建、FFmpeg、ffprobe 和 Swift |
| 单独执行 ARM 编码入口及越界反例 | `python3 -IB xlab/tests/test_arm422_codec.py` | Clang、FFmpeg、Unicorn Python 绑定，无需固件 |
| 核对 R23 根目录与已有 `FFDB` 文件夹共存时的处理 | `python3 -IB xlab/tests/test_check_card.py` | 仅在临时目录生成测试文件，不接触实体卡 |
| 核对普通卡上的录像副本与模拟录像的区别 | [SD 录像对照](SD-VIDEO-CHECK.md) · `python3 -IB xlab/tests/test_camera_movie.py` | 只读本机文件，实文件用例需 FFmpeg 和 ffprobe |
| 核对 STD 与 8T 的原片比较、改封装和重复拷贝 | `python3 -IB xlab/tests/test_camera_pair.py` | 实文件用例需 FFmpeg 和 ffprobe |

## 首次使用的文件检查

R23 RC1 试机 ZIP 解压后只有两件启动文件和一份配置。启动时使用机身现有的 2.12 数据。旧包只用于开发者在电脑上重新生成同一份 ZIP。已在空目录解包，按正常复制步骤重新读取三项并核对完整摘要。这一步不接相机，不能证实其他机身的冷启动表现。

## Mac 模拟器的独立复核

本次使用本机已有的上游 Git 对象、子模块和依赖缓存，从新目录应用补丁并重新编译。Apple Silicon Mac 上跑过三条路径。原厂场景到达中文图像质量菜单，R23 的两个场景分别显示独立的 8T 选项、关弱中强四档。两个 R23 场景和原开发程序输出的 PNG 逐字节相同。[三次运行记录](../mac-emulator/examples/session-checks.json)列出四核指令数与截图摘要。

测试使用命令行启动。尚未在另一台干净的 Mac 上核对首次联网获取全部依赖或文件选择弹窗。本机编译完成，Cargo 同时提示上游依赖 `proc-macro-error2 2.0.1` 在未来的 Rust 版本可能不兼容。

### 高速模拟录像复测

2026-12-21 从固定上游版本离线重建，核对 28 个适配文件。六个 Rust 模块的 360 项测试通过。Python 的 `test_movie.py`、`test_record.py` 和 `test_hfr.py` 共 31 项通过。原厂菜单、R23 选片与光晕、视频帧率菜单、R23 视频 8T、两个启动探针及 25 / 24 / 23.98 三档切换共 10 张截图均匹配原有摘要。

两次独立构建各自冷启动，20 组录像逐字节一致，含原厂基线的 1080p 60 / 120 fps 一分钟和两分钟各两组。最终构建的 49170 帧经 FFmpeg 与 AVFoundation 各自完整解码，另有 323 次精确跳转。取一份临时副本，仅把第 1202 个时间码值改成前一个，保持时长、帧数和画面不变，两套校验都在第 1202 帧报错。其他场景与限制见[高速实验](MOVIE.md#1080p-高速录制)和[验收摘要](../mac-emulator/examples/hfr-checks.json)。

### 尺寸与连续录像复测

2026-12-22 核对 29 个适配文件，七个 Rust 模块的 543 项测试与 Python 的 55 项单元测试通过。模拟器菜单和只观察启动的探针画面摘要仍与高速版本一致。常规 29.97p 录出 90 帧、3.003 秒。

[4:2:0 阶段的实测表](MOVIE-LIMITS.md)和[逐段验收](../mac-emulator/examples/movie-limits.json)覆盖 84 段、139,140 帧，分开记录构建和失败对照。另取一次 1080p120 双段实验的第二段，给验证器错误的起始计数 0。FFmpeg 脚本和 Swift 校验均在第 1 帧拒绝它，使用计数 360 后通过。逐段记录包括视频负载与完整 MOV 的 SHA-256。原片只保存在本地。

### 逐行色度与低位亮度

2026-12-22 从固定上游重新提取源码，核对全部 29 个修改文件。七个 Rust 模块的 546 项测试通过。包含 Unicorn 依赖的虚拟环境运行 `.venv/bin/python -IB -m unittest discover -s xlab/tests`，加入颗粒预算、连续录制和视频载荷对照后 67 项通过。Python 单测覆盖构建版本、旧编码器误用、输入截断、时间码、色度、亮度和输出目录清理。使用本机 x264 0.165.3222、FFmpeg 9.0.2 和 macOS 27.0。FFmpeg 在验收阶段解码，模拟器内的相机程序已经完成原片封装。

```sh
python3 -IB -m unittest discover -s xlab/tests -p 'test_movie*.py'
python3 -IB xlab/tests/test_record.py
python3 -IB xlab/tests/test_hfr.py
python3 -IB mac-emulator/movie_checks.py --fps 60 --frames 300 runs/f60/DSCF0001.MOV
swift mac-emulator/check_movie.swift 60 300 runs/f60/DSCF0001.MOV
```

上例假定使用[录制脚本](../mac-emulator/README.md#录制可播放的-mov)以 `--fps 60 --seconds 5 --out runs/f60` 生成样片。`test_movie_422.py` 中的真实编码测试需要本机 C 编译器和 x264 开发文件。缺少依赖会显示跳过，不能作为该编码测试已通过的证据。用旧 4:2:0 文件、降采样、8 位量化、等长替换第 74 帧作反例，详见[开发日记](VIDEO-DEVELOPMENT.md)与[验收数据](../mac-emulator/examples/movie-422.json)。

### 高等级 4:2:2 复核

2026-12-22 在独立源码树加入外部编码器的等级选择与单次启动管道管理。离线重新应用补丁，核对 30 个文件。七个 Rust 模块的 548 项测试通过。菜单与只观察探针的屏幕文件保持逐字节一致。显式选用 4:2:0 的 29.97p 三秒对照大小及 SHA-256 与旧构建相同，默认检查拒绝这份文件。包含本机编码测试的 Python 全套 76 项通过。

```sh
.venv/bin/python -IB -m unittest discover -s xlab/tests
python3 -IB mac-emulator/verify_422.py --commands u250
python3 -IB mac-emulator/verify_422.py --commands wide250
python3 -IB mac-emulator/verify_422.py --commands four43
```

按打印出的第一条命令生成新样片，再执行第二条命令。只检查已下载的原片时，将原片路径直接传给 `verify_422.py`。脚本按字节摘要匹配样片，自动算出第二段的起始时间码，执行 FFmpeg 与 macOS 13+ AVFoundation 检查。结果统计见[开发日记](VIDEO-DEVELOPMENT.md#在-mac-上录出了什么)。读回的逐段数据含编码等级、IDR 帧数、主机额外色度开销和输入队列的实测节拍。相同的录制可以得到字节相同的文件，文件总数按录制次数统计。

### 运动彩色样本与边缘复核

在 `out/movie-color` 版本，七个 Rust 模块通过 549 项测试，本地 Python 通过 83 项。此前的 55 份 4:2:2 原片用加强后的双解码检查重新通过。依赖为本地 C 编译器、libx264、pkg-config、FFmpeg，以及支持 v210 解码的 macOS 和 Swift 工具链。

```sh
python3 -IB xlab/tests/test_movie_422_color.py -v
python3 -IB xlab/tests/test_movie_422_field.py -v
python3 -IB mac-emulator/verify_422.py --show-samples runs/f60
python3 -IB mac-emulator/verify_422.py --commands color120
```

`--show-samples` 在完整验收后显示前两帧，包含临时降采样和舍入对照。全幅检验覆盖 4032×2268 和 4032×3024 的行尾、行间填充与最后一行，仅验证编解码器。实际 MOV 中逐帧检查的是彩条、编号、运动、逐行标记、细线与启用的动态颗粒。彩色颗粒的每个分量均按 10-bit 读数，记录于 `color_grain`。逐帧原生色块的误差另见 `max_chroma_error`。所有数据见[逐段报告](../mac-emulator/examples/movie-422.json)。

### 原打包帧回读和高码率档

`out/movie-rows` 的七个 Rust 模块通过 551 项测试，带本机编解码依赖运行 Python 全套 106 项通过。回读用例覆盖末行、最后一对像素、行间无效数据、数据截短、有效行被覆盖及地址范围异常。Python 的额外测试在编码器进程中验证了末尾色度截断和高位异常。另按报告逐条重建录制参数，核对同一文件的时间码起点及重复录制签名。新构建仍可用默认暂存方式。GitHub 图表来自已发布的分量数据，运行 `python3 -IB mac-emulator/plot_422.py > docs/movie-422.svg` 可重新生成。

```sh
python3 -IB xlab/tests/test_movie_422_source.py -v
python3 -IB xlab/tests/test_movie_422_fine.py -v
python3 -IB mac-emulator/verify_422.py --commands readPair
python3 -IB mac-emulator/verify_422.py --commands fine120
```

对 `fine120` 的原片直接运行常规检查，预期在码率处停止。加上 `--fine-422` 后必须同时满足更严格的分量误差与对应的码率预算。另将 `color120` 原片作为高精度档复查，码率在预算内，仍因分量误差被拒绝。两条验收路径均禁止回退到 4:2:0。

```sh
python3 -IB mac-emulator/movie_checks.py --size 3840x2160 --fps 120 --frames 600 --grain-side 264 runs/fine-120/DSCF0001.MOV
python3 -IB mac-emulator/movie_checks.py --size 3840x2160 --fps 120 --frames 600 --grain-side 264 --fine-422 runs/fine-120/DSCF0001.MOV
```

### 两套解码器的全部有效像素

[本轮开发记录](VIDEO-DEVELOPMENT.md#十二两边都能播放为什么还要核对整幅画面)保留了一个反例。两套解码器都能读完整片，标记也都正确，帧号轮廓的亮度仍可能不同。以下命令只读原片。把目录换成实际录制目录或已发表的 MOV 文件即可复查。

```sh
python3 -IB xlab/tests/test_movie_422_decode.py -v
python3 -IB xlab/tests/test_movie_422_compat.py -v
python3 -IB mac-emulator/verify_422.py --commands simd120
python3 -IB mac-emulator/verify_422.py --full-frame runs/replay-simd120
```

`--commands` 仅生成命令。如需复录，先执行它打印的录制命令，随后用第四行做整帧检查。以下是保留本地历史片段时的对照顺序。

| 调用 `python3 -IB mac-emulator/verify_422.py` 时追加的参数 | 本机预期结果 |
| --- | --- |
| `runs/spec-422/stock` | 全部轨道、逐帧编号与 96×4 色块通过 |
| `--full-frame runs/spec-422/stock` | 本机 arm64 FFmpeg 9.0.2 默认设置与苹果解码不一致，明确报错 |
| `--full-frame --reference-cpu runs/spec-422/stock` | 显式使用 FFmpeg 通用 CPU 路径，全部有效像素一致 |
| `--full-frame runs/spec-422/simdStock` | 同样编号，更新编码预设后默认解码一致 |

默认的取样比对覆盖每帧色块和完整的动态彩色方块。整帧复核再核对所有可见样本。每帧按 Y、Cb、Cr 排列，行间无填充，恰好读出宽 × 高 × 4 字节。解码后流式计算摘要，检查样本总字节数，无需存下整段未压缩影像。位深不同、色度缺失、数据截断或摘要不同都不能通过。旧片上的差异可能因 CPU 或 FFmpeg 版本变化。上表最后两行各是独立试验。

在[数据文件](../mac-emulator/examples/movie-422.json)中，`recordings.*.probe_sha256` 给出有效取样区摘要。`validation.full_frame.samples` 只列接受了整帧检查的片段。这里的 `sha256` 是 FFmpeg 通用 CPU 解码与 AVFoundation 的共同结果，`host_default_sha256` 为 FFmpeg 默认 CPU 设置的另一次解码。两者都与 MOV 文件摘要、压缩视频载荷摘要分开记录。首帧对照位于 `validation.full_frame.first_frame`，只用于定位差异。

**复现帧号差异图。** 第一行只读 JSON 即可重绘。后两条从本机 MOV 读出第一帧，分别按 FFmpeg 默认和 `-cpuflags 0` 解码，打印各平面不同的分量数和位置。默认解码结果受版本和硬件影响。行列从零开始，`blocks` 中每项为方格列、行和不同的 Y 数量。

```sh
python3 -IB mac-emulator/decoder_map.py > docs/decoder-422.svg
python3 -IB mac-emulator/decoder_map.py --measure runs/spec-422/f60/DSCF0001.MOV
python3 -IB mac-emulator/decoder_map.py --measure runs/spec-422/simd60/DSCF0001.MOV
```

### 从 GitHub 重新检出后能录出同一份文件吗

在同一台 Mac 上，从远端重新检出 [`bb269ef`](https://github.com/tonyxiahua/GFX50SII-XLAB/commit/bb269ef1ac720b4b659f46c81edf9913b211dccb)。用这份检出中的 `verify_422.py --commands` 按记录键生成录制命令，切换到新检出的录制脚本和空的输出目录。复用本机已有的 2.12 输入、模拟器可执行文件和编码依赖。另在新目录应用仓库补丁，核对了 30 份源文件与已测试构建的摘要。此处没有在另一台电脑上重新编译。

| 记录键 | 复录内容 | 帧数 | 文件字节数 | 整份 MOV 的 SHA-256 前 16 位 |
| --- | --- | ---: | ---: | --- |
| `simd60` | 1080p60 · 新预设 | 300 | 7,855,616 | `8f1edec4079eb5fa` |
| `simd120` | 1080p120 · 新预设 | 600 | 8,818,688 | `a285fd06ebc32396` |
| `read60` | 1080p60 · 回读下行色度，旧预设 | 300 | 8,820,736 | `5b4abc1a0668b909` |
| `fine60` | UHD60 · 彩色颗粒，QP 3 | 300 | 195,625,984 | `922a38fdf4a431d9` |

四组各录五秒。对照使用完整 SHA-256，四份文件与[原始记录](../mac-emulator/examples/movie-422.json)逐一匹配。复录用于验证步骤，不再计入样片总数。整帧核验时，`read60` 显式指定 `--reference-cpu`，其余三份使用默认设置。以下以 `simd120` 为例。第一行打印复录步骤，第二行实际录制，请先准备好[本地构建与输入](../mac-emulator/README.md)并使用不存在的输出目录。用原片路径复核时，工具先按完整摘要在记录中找到对应的试验。

```sh
python3 -IB mac-emulator/verify_422.py --commands simd120
python3 -IB mac-emulator/record.py --build out/movie-rows --dat input/GXUP0005.DAT --chroma 422 --size 1920x1080 --fps 120 --seconds 5 --x264-preset superfast --out runs/replay-simd120
shasum -a 256 runs/replay-simd120/DSCF0001.MOV
python3 -IB mac-emulator/verify_422.py --full-frame runs/replay-simd120/DSCF0001.MOV
```

### 2656×1494 模拟 ARM 内录的独立复核

先按[构建命令](../mac-emulator/README.md#模拟-arm-内录)生成 `out/movie-arm`。以下命令中，`--commands` 只打印录制与复核两条命令，需要再执行它们。纯编码测试会在缺少 Unicorn 时跳过，请检查结尾的跳过计数。

```sh
python3 -IB xlab/tests/test_movie_arm422.py
python3 -IB xlab/tests/test_movie_arm_sweep.py
python3 -IB xlab/tests/test_arm422_codec.py
python3 -IB xlab/tests/test_arm422_load.py
python3 -IB mac-emulator/verify_422.py --commands arm-minute
python3 -IB mac-emulator/verify_422.py --commands arm-sweep60
python3 -IB mac-emulator/verify_422.py --commands arm-grain240
```

**检查内容**　录制目录中的 `arm422.sha256` 为每帧保留压缩前和压缩后两份记录。复核时同时核对模拟构建、打包尺寸与行距、源帧和队列序号、卡上每个压缩样本、Y/Cb/Cr 全画面、三条轨道及精确跳转。60 秒移动测试在解码后另算每帧的低位图案和边界。短片报告若把局部覆盖改成全幅，复核也会失败。[测试数据](../mac-emulator/examples/movie-arm422.json)单独统计。已发布摘要的单个 MOV 可以匹配文件、视频载荷与整帧参考。重建逐帧输入证据需要原录制目录。

**故障测试**　[独立 ARM 测试](../xlab/tests/test_arm422_codec.py)向编码入口输入另一幅图，包含全零行、奇偶行极值、末行变化和无效填充。两次使用同一槽，解码结果须逐分量等于原始的三个平面。地址、格式、行距错误或画面不可压缩时，入口必须拒绝交付旧帧及不完整帧。此项不计入 MOV 总帧数。

**提高纹理复杂度**　用 `--arm-grain 240` 复跑 5 秒，检查 150 个源帧摘要和 150 张卡上 IDR，再逐行重算 17,280,000 个方块内分量。运行 `python3 -IB mac-emulator/measure_arm422.py runs/arm-demo` 可从普通测试图的第一帧重新测量 [16 档负载](../mac-emulator/examples/movie-arm422-load.json)。需要前述普通录像目录、Clang、Unicorn 及 FFmpeg。单帧测试把 ARM 指令数和包大小分别列出。对相同的起始 DMA 编号，普通图及五档动态纹理的首帧输入和压缩样本摘要必须分别匹配。只执行编码函数不会测试队列、停录或存储。

**打包边界**　[编解码测试](../xlab/tests/test_arm422_codec.py)在三种起始相位和最右宏块逐位改变左侧预测值、32 个块内分量、块外分量和填充。另比较 400,000 组五字节的 H.264 转义结果。若编译器或指令选择发生变化，还要在模拟相机内重录并执行整帧核对。单独在 Unicorn 通过不足以排除跨页写入造成的差异。

**2026-12-22 复录**　对最新的 `out/movie-arm` 构建执行 `--commands arm-grain96` 打印的两条命令。两秒的 MOV、逐帧源图和 IDR 记录均与优化前逐字节相同。60 帧、9 次精确跳转通过。另用同一构建复录原来的主机 `--packed-422` 两秒对照，文件与上一版相同，色块最大偏差为 1 个码值。该对照不计入 ARM 结果。将待提交内容单独导出后重跑，Python 135 项通过，30 秒片的纹理计数与开发目录相同。Rust 的 9 个测试目标共 735 项通过。

## 本轮开发时的记录

下面的数据取自[阶段验收记录](../r23/tests/results.json)。真实照片、完整快照、机身备份和原始启动包未上传，因此下载仓库后不能直接复跑下面全部场景。

- **版本一致性**　四个支持的旧版本在电脑上生成了逐字节相同的 R23 ZIP。Python 3.9.6 和 3.12.16 各做过 36 项检查。输入文件未被覆盖。
- **引导**　电脑上分开核对了启动展开与进入应用后的行为。模拟启动第二阶段记录到 0 次 NOR 编程，模拟 NOR 前后摘要相同。这个观察不覆盖原厂系统运行期设置保存、异常断电或物理闪存。
- **图像处理**　ARM 函数和标量参考实现比对了 43 组整帧，另做了 84 组位置、亮度编码和档位检查。22 种胶片模拟检查了相关选表字段。
- **拍摄程序**　共读回 62 张模拟 JPEG，包括同一会话的强、关、强、关、强。三种快门各模拟四次单拍，机械和电子前帘使用 54 MHz 的模拟时序。输入为预先解码的场景或合成信号，部分图像路径由仿真环境提供。
- **光晕对照**　以同一张夜景为输入，比较输出的同一位置，避免手持机位和自动曝光变化。数据见[本轮改动](../r23/CHANGELOG.md)。这组对照可说明给定输入的输出变化，不证明 R23 实拍必定触发。

## 还没有证据的部分

R23 在实体 GFX50S II 上的冷启动成功率、真实传感器与 ISP 数据、红晕出现率、保存延迟、连续使用的稳定性和异常恢复均待确认。其他版本的机主样片不能替代本版。不能据此推算变砖概率或宣称与 CineStill 800T 实物胶片一致。

如果愿意报告结果，请使用[试拍反馈模板](../.github/ISSUE_TEMPLATE/feedback.md)。只提供必要的版本和现象，发生故障时不用为复现再冒险。
