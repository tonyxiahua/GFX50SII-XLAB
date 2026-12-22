# GFX50S II XLAB 固件 · 项目交接

## 概述

在 R23 RC1（原厂 2.12，800T 红色光晕）基础上继续做 XLAB 版固件。原来生成 R19 到 R23 的完整工作目录、原厂 DAT 和旧包都已不在（机主 2026-12-20 确认），所以以 R23 试机 ZIP 为底，用 `xlab/pack.py` 拆包、改记录、重新打包。

规则：只在电脑和模拟器上开发、验证。不写存储卡，不接真机。真机试拍由机主自己做。

## 2026-12-22 · SD 卡实机对照准备

机主已确认机身 2.12，使用 R23 能正常开机和拍摄。此为机主反馈，未指明具体卡、包摘要和录像表现。沿用现有卡，无需重装。下一步先确认照片能保存和回放，再用 1080/29.97P 录约 10 秒 STD，停录和机内回放正常后才测 8T。若视频模式没有 8T，保留 STD 原片与菜单情况即可。尚无 2656×1494 29.97p 10-bit 4:2:2 真机固件。本轮开发没有写实体卡或连接相机。

- 本机将 827 条记录按原布局重新封装，三件文件及 ZIP 与发布版逐字节一致。`tools/check_card.py` 分别核对 ZIP 和解包目录。Unicorn 对照加载器、记录池和内存一致。最新 `out/movie-arm` 仅用 R23 包运行 `movie-mode` 与 `movie-film`，两个画面分别匹配既有 FHD 列表和 CineStill 800T 菜单。未在机身上另行验证这份重建包。
- 不能直接移植模拟模式。R23 记录写入范围不包含当前 ARM 代码及计数器。模拟时钟、MOVDC 宽度字段、已编码数据通道都是模拟器独有的实现。尚无原机等价路径的证据。
- 见 [SD 录像对照](docs/SD-VIDEO-CHECK.md)。单段检查用 `python3 -IB tools/check_camera_movie.py --json 文件名.MOV`。两段用 `python3 -IB tools/compare_camera_movies.py --json STD.MOV 8T.MOV`，也可双击 [Mac 对照入口](tools/compare_camera_movies.command) 选择包含 `01-STD` 与 `02-8T` 的本地目录。只读取 MOV 副本。校验解码格式、首帧标志、逐帧时序、音轨信息及画面序列，单独标记已知模拟文件。当前 149 项 Python 测试通过。
- [开发记录](docs/VIDEO-DEVELOPMENT.md#十七从模拟器转到机主试拍)说明为何只靠文件摘要无法比较效果。待取得机主原片和开停、回放记录，再核实 FHD 录制与选片兼容性。8T 实际成像、传感器读出及真机 4:2:2 均未验证。

## 2026-12-22 · 2656×1494 29.97p 模拟机内 ARM 编码

本轮目标是在 2.12 模拟相机内保留 10-bit 4:2:2，并在 ARM 端生成 H.264。
使用 `record.py --arm-422`，模拟器由新补丁构建到 `out/movie-arm`。默认录制命令仍保留已有的 Mac x264 路径。新路径只在模拟器生效，不能用于真机升级。

- 冷启动已录 5 秒和 60 秒，分别从虚拟卡读回 150、1,800 帧。长片音画 60.060 秒，帧号 658–2457，45.33 Mbps。用 `python3 -IB mac-emulator/verify_422.py --commands arm-cold5` 打印复跑命令。整帧校验及精确跳转通过。参见[ARM 实验记录](mac-emulator/examples/movie-arm422.json)。
- 两组帧池均以 7168 字节行距传输打包的 10-bit 4:2:2。RESZ 等比复制，模拟 ARM 核在交帧前编码。私有 0xf122 只运送已生成的参数集和 IDR。两端都不使用 4:2:0 暂存、奇数行回读或主机编码。
- 模拟 CPU 预算改为每个 54 MHz 时钟周期 4 条指令，MOVDC 宽度字段加到 12 位。测试图不是传感器读出。高复杂度画面可能超过 1 MiB 帧包上限，运行会中止。
- 用 `python3 -IB mac-emulator/verify_422.py --commands arm-sweep60` 打印低位复跑命令。移动测试块检查了全部 3,968,064 个位置。1800 帧、46.77 Mbps，FFmpeg 两种 CPU 设置、AVFoundation 和 RESZ 输入均一致。R23 8T 的 `arm-pair` 和 `arm-longpair` 分别在一次开机内连续录两段各 150、1800 帧，第二段时间码分别从 150、1800 接续。停录画面仍沿用 FHD 29.97 标签。未验证 8T 实际成像。
- 新增 `--arm-grain` 48、96、144、192、240 五档，在同一位置逐帧改变彩色颗粒。`arm-grain96-60s` 录满 1800 帧、50.88 Mbps。`arm-grain240-30s` 录满 900 帧、79.97 Mbps。所有颗粒片的动态区域都保留了 877 个亮度码值，两个色度平面各 897 个。用 `python3 -IB mac-emulator/measure_arm422.py --texture-stats runs/arm422/grain240-30s` 可单独复核本机原片。新构建与历史版本通过 `pin.json` 的补丁摘要区分。
- [开发过程与限制](docs/VIDEO-DEVELOPMENT.md#十四把编码移到模拟相机的-arm-核上)记录了首次交帧、两组缓冲、跨页写入偏差和[动态纹理停录排查](docs/VIDEO-DEVELOPMENT.md#十六加多少纹理会先碰到限制)。[单帧测试](mac-emulator/examples/movie-arm422-load.json)在 Unicorn 跑了 16 档，优化前后 14 档 IDR 相同，2 档触发包长限制。单帧结果不能替代持续录制测试。
- 先读[验收方法](docs/TESTING.md#26561494-模拟-arm-内录的独立复核)。`runs/arm422/` 保存本机原片、报告和逐帧记录。样片名以 `arm-` 开头。14 次开机共 16 段，11,040 帧、87,614,853,120 个可见分量、245 次精确跳转。录制时核对 ARM 加载字节与时刻，复核时同时对照码流与源图。2026-12-22 本机 Python 135 项、Rust 9 个目标 735 项通过。
- 旧测试清理移除五个可重建的准备目录、四份重复 MOV 和相应截图，以及一份与交付版逐字节相同的打包暂存 ZIP。合计 1,747,994,884 字节，按逻辑大小计。交付版 ZIP 的 24 份 MOV 保留，压缩包完整性复查通过。另将 29 份重复样片改为 APFS 写时复制，保留原路径。原有 118 段主机 4:2:2 样片逐份重算摘要通过，原厂 DAT 和 R23 ZIP 也与记录相符。两类录像单独统计。
- 下一步在模拟器内核实更复杂画面需要的编码路径。当前 240×240 动态颗粒仅覆盖画面的约 1.45%。实景实时能力、真实 MOVDC 宽度位、原机视频单元能否接受完整色度、传感器读出与物理写卡吞吐均未确认。

## 既有对照 · 2026-12-22 主机编码 10-bit 4:2:2

先读[开发日记](docs/VIDEO-DEVELOPMENT.md)、[录制命令](mac-emulator/README.md#录制可播放的-mov)和[最新逐段记录](mac-emulator/examples/movie-422.json)。`record.py` 和两套验收脚本默认要求 4:2:2。早期 4:2:0 仅用于 `--chroma 420` 对照。不要把两套统计相加。

- 新构建用 `out/movie-rows`。`out/movie-color` 已有彩色颗粒，缺少逐行回读。此前的 `out/movie-plus` 可复现高等级 4:2:2，缺少逐行变动的彩色颗粒。旧 `out/movie-422` 只支持较早的 4:2:2 范围。用 `python3 -IB mac-emulator/verify_422.py --commands u250` 打印复跑命令。Mac 启动本地 x264 子进程，默认按地址配对 Y0L2 和缩放器暂存的下行色度。选 `--packed-422` 同时校验原始下行并回读。模拟相机程序负责三轨封装。输出校验要求每帧的色度行、低位亮度、五位编号、运动、PCM 和时间码均正确。
- 仅 4:2:2 数据为 118 段共 214,890 帧，2,102 次精确跳转。已验证 4032×3024、250 fps，单段 60 秒，15,000 帧。同画幅同帧率下的 6 秒彩色颗粒片平均 302.02 Mbps。3840×2160、250 fps 录满一分钟。1080p60 和 1080p120 各通过两分钟。另有 15 组连续开停。4032×2268、250 fps 的 6 秒彩色颗粒片平均 309.43 Mbps。常规 4K60 灰阶颗粒测得 233.03 Mbps。R23 的 STD 和 8T 视频载荷摘要一致，合成图未验证调色。没有 RAW 读出。未修改原包，未接机身或写卡。
- [成对检验](docs/VIDEO-DEVELOPMENT.md#十相机程序交帧时原先的颜色还在吗)已对照 23 份回读原片和暂存原片，整份 MOV 逐字节相同。常规颗粒限 240 Mbps。`--fine-422` 为单独核验的短片试验，预算 320 Mbps，要求颗粒区的最大误差不超过 2，单帧单平面平均绝对误差不超过 0.1。两处均为实验预算。图表用 `python3 -IB mac-emulator/plot_422.py > docs/movie-422.svg` 更新。
- 本地报告在 `runs/spec-422`。早期 38 份 4:2:0 MOV 已恢复到各自原目录，逐份与原报告摘要匹配。独立可执行文件和构建摘要保留，可再生成的 Cargo release 缓存因磁盘紧张清理过。当前测试的三次磁盘写满均另存失败日志，仅计复跑成功的记录。
- [整帧复核](docs/VIDEO-DEVELOPMENT.md#十二两边都能播放为什么还要核对整幅画面)覆盖 29 段。每帧的 96×4 色块及启用的整块彩色颗粒，全部录像经 FFmpeg 与 AVFoundation 解码，分量摘要一致。6 段历史原片在本机 FFmpeg 9.0.2 默认优化下出现帧号亮度差异。新录制的 1920×1080、2048×1080、2656×1494、2688×1512 默认改用 x264 superfast。比较命令为 `python3 -IB mac-emulator/verify_422.py --full-frame runs/spec-422/simd120`。加 `--reference-cpu` 可复查旧片。不要把关闭优化的结果写成默认解码结果。
- `python3 -IB xlab/tests/test_movie_422.py -v` 检查本机编码与解码依赖。长录建议串行执行。可另跑 `test_movie_422_color.py` 与 `test_movie_422_field.py`，分别检查移动颗粒和全画面编解码。为避免大跟踪记录占满磁盘，回放管道实时压缩，验收前释放虚拟卡，临时目录退出时清理。

## 4:2:0 规格与连续录像 · 2026-12-22

先读[规格研究](docs/MOVIE-LIMITS.md)与[复跑命令](mac-emulator/README.md#探索分辨率与帧率)。以下均为 Mac 模拟器证据。2.12 程序在虚拟卡内封装，输入为合成图和静音，主机 OpenH264 输出 8-bit 4:2:0。没有测试真实传感器、编码器或存储卡。

- 3840×2160 64 fps、2560×1440 144 fps、1920×1080 250 fps 分别录满一分钟。4K60 动态颗粒的五秒视频流平均 237.42 Mbps。高速档增加模拟 CPU 的每拍指令数。
- 估算上游处理窗口约 2660×1496。原 11 位 DMA 字段可做 1920×1440 4:3 对照。2560×1440 和 2656×1494 均在原时钟下录出 1,800 帧，依赖实验性第 12 位。4:3 比例、物理读出和第 12 位均未得到实机证实。
- 已覆盖同次启动连续录两段。4K64 紧凑帧区在延迟快门后第 2,326 帧丢失 STOP。保留 4 组帧区，把每组扩大到 24 + 20 MiB 后，延迟和常规试验均能停录。
- [跨构建汇总](mac-emulator/examples/movie-limits.json)含 75 次启动、84 段、139,140 帧和 1,469 次精确跳转。其中 48 段使用本阶段最终补丁。构建在 `out/movie-max`，日志和报告在 `runs/spec-probes/`。常规样片按原相对路径压入该目录的 `samples-420.zip`，动态颗粒样片单独保存，均未上传。

## 视频开发交接 · 2026-12-21

`xlab-tools` 从 `4f19b1f` 开始分三步开发。复测先看[录制命令](mac-emulator/README.md#录制-1080p-60-和-120-fps)和[验收方法](docs/TESTING.md#高速模拟录像复测)。

| 提交 | 改动与复核入口 |
| --- | --- |
| `d10ec41` | [回放视频操作](docs/MOVIE.md#早期待机与菜单复查)，核对视频菜单、8T 选片与录像启动请求。 |
| `a99dc4e` | [打通首帧和 29.97 fps MOV](docs/MOVIE.md#首帧与-mov-录制)，修复缓冲区地址切换和音频写回。 |
| `b37bd36` | [打通 1080p 60 和 120 fps](docs/MOVIE.md#1080p-高速录制)，修正高速时序、音轨长度和逐帧时间码，保留原压力测试用于复现故障。 |

[验收记录](mac-emulator/examples/hfr-checks.json)涵盖 20 段模拟录像，共解码 49,170 帧，AVFoundation 精确跳转 323 次。原片和日志只保存在本地。同一启动内的两段连录见上方 12 月 22 日记录。后续按[五个方向](docs/MOVIE.md#五个开发方向)推进。

## 进度

- 2026-12-20：R23 RC1 试机 ZIP 下载到 `input/r23/`，SHA-256 与 `RELEASE.md` 一致。
- 2026-12-20：`xlab/pack.py` 和 `xlab/tests/test_pack.py` 完成。原样重建与 R23 ZIP 逐字节相同；改记录后重新打包可读回。详见 `xlab/README.md`。
- 2026-12-20：按机主要求把未改动的 R23 RC1 三个文件复制到测试卡（卷名 GFX，64 GB，FAT32），读回与本地一致，`tools/check_card.py` 通过（电脑证据）。相机上是否启动、能否拍摄：没有报告。
- 2026-12-20：同样三个文件又复制到第二张测试卡（卷名也是 GFX，128 GB，exFAT），读回一致，`tools/check_card.py` 通过（电脑证据）。相机结果没有报告。模拟器未构建：本机缺 Rust/Cargo、CMake、Ninja 和原厂 DAT。
- 2026-12-20：机主报告 R23 RC1 真机通过测试，可以使用（真机证据，机主口头报告）。没有逐项报告：用的是哪张卡、冷启动按键、800T 选项、光晕四档、强/关/强对比、保存用时。
- 2026-12-20：Mac 模拟器构建成功（`mac-emulator/build/fujimod-emulator`，约 127 MB，`--help` 可运行；18 个改动文件核对通过）。本机 Git 全局要求 LFS 但没装 git-lfs，构建时用 `GIT_CONFIG_COUNT` 环境变量临时跳过 LFS，没改全局配置。还没跑任何场景，缺原厂 DAT。构建目录占约 3 GB，其中 `target/` 可删。
- 2026-12-20：项目从 `~/Documents/GitHub` 搬到 `~/Developer/GFX50SII-XLAB`。原因：`~/Documents` 归 iCloud 同步，磁盘快满时文件被卸载成占位，脚本读出来是空的。
- 2026-12-20：原厂 `GXUP0005.DAT` 到位（机主下载，大小和 SHA-256 与仓库要求一致）。模拟器在新位置重建后跑 `menu`、`film`、`halo` 三个场景，截图摘要和四核指令数与 `mac-emulator/examples/session-checks.json` 完全一致（模拟器证据）。
- 2026-12-20：读 `mac-emulator/images.py` 得知模拟器不执行加载器代码，是在电脑上解开 FFBOOT 后把记录直接写进内存，并且写死了 R23 的 ZIP 和内存摘要。所以它证明不了相机加载器能否解开重新排布的 LZ4 块，也还不能加载改过的包。
- 2026-12-20：读懂 `FFBOOT.BIN` 开头的加载器代码（流程写在 `xlab/README.md`）。新增 `xlab/loader_check.py`：用 Unicorn 执行真实加载器代码，原包、重新排布的包、改过的包、加长的包都解对，写错长度和截断的包被拒绝（电脑证据）。
- 2026-12-20：新增 `xlab/emu.py`：模拟器加载任意 XLAB 包。R23 原包的 `film` 截图与参考摘要一致；测试包 `out/xlab-name-demo.zip`（名称改为 XLAB Film 800T，仅用于验证工具，不发布、不写卡）画面上名称跟着变（模拟器证据）。
- 2026-12-20：旧目录 `~/Documents/GitHub/GFX50SII-XLAB` 已按机主要求删除。
- 2026-12-20 至 12-21：机主提出过视频目标（17:9、提高码率、Open Gate、4K、60fps、4K HDMI 输出、2.7K 30p、1080p 60fps）。当时尚无本机视频链路证据。哈苏 X1D II 50C 的 2720×1530 29.97p 只用作同画幅参考，未验证两机采用相同传感器或读出方式。
- 2026-12-21：模拟器开到取景约 6 秒实际时间，`--save-snapshot` / `--load-snapshot` 可用，恢复后按 MENU 的画面摘要与参考一致（模拟器证据）。模拟器进不了视频模式。
- 2026-12-21：`xlab/` 三个工具、测试和本交接文档提交到仓库。

## 2026-12-21 初次视频复查

机主最新要求是重新探索视频，继续早期调查。基于 `xlab-tools` 分支 `4f19b1f`，本轮仅改模拟器、启动器、测试和说明。只用本地数据，不接机身，不写实体卡。原厂 DAT 和 R23 ZIP 均未修改。

- 已定位模拟器拨杆 `GPIO 7.5`，低为 MOVIE。旧构建停止在通道 4 音频 DMA。补充虚拟静音模型后，原厂 2.12 与 R23 都能进入视频取景、视频设置和帧率列表。两个菜单的截图分别完全一致。
- 原厂四档 FHD 逐一复核，29.97p、25p、24p、23.98p 都能切换并回到对应取景。时序字的变化与标称档位吻合，见 [视频实验](docs/MOVIE.md)。模拟器里能选 R23 的 800T 并回到显示 8T 的视频取景，尚未验证颜色或光晕进入视频。
- 本机保留旧 `mac-emulator/build`，新版使用 `--build out/movie-build`。[复跑命令](mac-emulator/README.md#视频模式)。证据在 `runs/stock-movie*`、`runs/r23-movie*`、`runs/movie-regression-*`。只保留截图与报告，不发布中间镜像。旧版快照与不同外设配置不能混用。
- `movie-probe` 先打开虚拟“无镜头拍摄”，再进入视频全按快门。该探针开启 XP4 队列应答，禁用预制码流。原厂与 R23 各收到 11 条请求，含 4 条 SET_OPTION 和 GO，均为零输入图像帧。原厂延长观察仍为零。证据在 `runs/movie-final-probe*/` 和 [运行摘要](mac-emulator/examples/movie-checks.json)。这是仅观察模式的历史对照。
- 此时尚无可验收的 MOV，后续见下。

## 2026-12-21 首帧和录像

机主要求先解决首帧并录出能播放的 MOV，再沿五个方向开发，帧率方向加试 120 fps。仍只做 Mac 和模拟器。本轮没有改 DAT 或试机包，没有接真机或写实体卡。请先读[视频实验](docs/MOVIE.md)。

- 新构建在 `out/rec-build`，使用[录制脚本](mac-emulator/README.md#录制可播放的-mov)。补齐人脸检测模式 0、4 的完成标志，修正 MOVDC 在开始时锁定当前目的地址，防止首帧纯绿。RESZ 从 10 位打包彩条生成 Y0L2 帧。Mac 上的 OpenH264 读取 3001 提供的帧地址，交还 H.264 数据。模拟音频启用转换写回，避免残留图像数据混入 PCM。
- 原厂 STD 3.003 秒 90 帧，R23 STD 和 8T 各 5.005 秒 150 帧。两轮文件逐字节一致。虚拟机内的固件完成 MOV 封装，`movie_card.py` 从虚拟 FAT32 按原样提取。FFmpeg 全片验证彩条和静音，AVFoundation 独立解码和核验时间戳。三组均为 FHD 29.97p，音轨 48 kHz、双声道、24 位。彩条和静音是模拟输入。没有验证机内原厂编码器。
- 五个方向保留为 800T 视频效果、提高码率、2.7K 30p、1080p 60 / 120 fps、4K / Open Gate。8T 可选，彩条的 H.264 样本和 STD 相同。3003 参数 10 的第二个字 50855936 是码率候选，实际模拟视频约 1.7 Mbps。高分辨率需先查宽度字段、分块及帧缓冲分配。
- 只提高 MOVDC 到 60 或 120 Hz，三秒均为 90 帧。同时提高模拟传感器时序，60 Hz 未启动，120 Hz 送达 19 帧后无 STOP。两次快门各延后两秒，60 Hz 仍未启动，120 Hz 送达 17 帧后无 STOP。均未实现高速录制，不能推断实机上限。证据在 `runs/accept/record-*`、`runs/stress-final/record-*`、`runs/shift-final/record-*` 和[验收摘要](mac-emulator/examples/record-checks.json)。探针对照 `runs/rec11/record-probe` 仍为零帧。
- 旧的 `mac-emulator/build`、`out/movie-build` 不支持录制。新工具不导出卡镜像、固件内存或原始跟踪。只在忽略目录保留本地构建、样片、截图与验收数据。

## 2026-12-21 1080p 60 / 120 fps

按机主要求先打通 60，再处理 120 只送达十几帧的问题。下列结果全部来自 Mac 模拟器。DAT 和 R23 试机 ZIP 未改动，未接相机、未写实体卡、未生成高速刷机包。

- **录制入口**　先读[高速录制命令](mac-emulator/README.md#录制-1080p-60-和-120-fps)和[实验记录](docs/MOVIE.md#1080p-高速录制)。使用 `python3 -IB mac-emulator/record.py --chroma 420 --build out/hfr --dat input/GXUP0005.DAT --fps 120 --frame-id --seconds 120 --out runs/new-test`，改 `--fps 60` 测 60。每次使用新目录。默认仍是 29.97，`--fps 59.94` 单独处理。旧 `out/rec-build` 可录默认档。
- **长录制**　原厂基线两分钟实测 60 档 7200 帧、120 档 14400 帧，逐帧完整，音视频时长和时间码匹配。两档支持 2 至 120 秒。保留的本地构建为 `out/hfr`，每次录制需要几倍于模拟时长的运行时间。
- **证据目录**　`runs/hfr-validation/<配置>-<帧率>-<快门间隔秒数>/` 保存原片、停录画面和报告，`logs/*.av` 是独立的 AVFoundation 验收。长片在两次独立构建中逐字节相同。菜单和探针回归在 `runs/hfr-regression/`，10 个场景的截图都匹配既有基准。目录均由 Git 忽略。
- **对照旧故障**　`--stress-hz 120 --stress-sensor` 只测量，普通和延时两种情况仍可重现 19 和 17 帧无 STOP。录制用 `--fps`。同样延后两秒，整数 60/120 在三秒内分别完成 180/360 帧。避免把全部原因归结为中断。
- **代码入口**　`mac-emulator/movie_profile.py` 定义 2.12 临时内存设置和计时指令，按原值核对。待机后才切换模拟接收器和预览时钟。适配补丁同步 MOVDC、调整模拟 CPU 指令预算、统计首帧至末帧的队列吞吐。每组仍为 60 帧，120 档每组 0.5 秒、24000 个 PCM 样本。整数档的时间码逐帧递增。改上游补丁时同步更新 `pin.json` 的补丁和文件摘要。
- **验证**　原厂 STD、R23 选 8T 均通过一分钟 60/120 档测试，按序读回 3600/7200 个不同画面。R23 STD 与 8T 各录五秒。固件把 MOV 写到虚拟 FAT32，由 `movie_card.py` 原样取出。`movie_checks.py` 用 FFmpeg 检查画面、逐包时间、PCM 和时间码。`check_movie.swift` 通过 AVFoundation 独立解码和逐帧跳转。验收范围见[精简数据](mac-emulator/examples/hfr-checks.json)。
- **边界**　模拟输入是带移动白线的彩条，编号写在缩放之前。音频为静音。Mac 的 OpenH264 编码每一帧，使用额外的模拟 CPU 预算。R23 的菜单选择路径正常，同档 STD 和 8T 的彩条 H.264 摘要相同。没有高速 RAW 读出、实机编码、胶片效果、温升或 HDMI 证据。停录后界面可能回到 29.97。

## 此前的照片开发方向（保留待办）

只在 R23 已经在真机上跑通的接入位置上加功能，不碰视频录制、传感器和 HDMI。胶片模拟保持 R23 现状，不改名。

按顺序做：

1. 取景辅助：更多构图线和遮幅比例（6×7、6×17、1∶1、4∶5）。只画在取景画面上，不影响照片，风险最低，先做。
2. `FFMOD.CFG` 增加开机默认值：默认光晕档位、默认构图线。
3. 800T 光晕可调：颜色、半径、触发亮度。
4. 新的成像效果：颗粒、柔光扩散、暗角、白边、日期印记。原理同光晕，但保存用时只能真机试拍。

每个功能的流程：改记录，`xlab/pack.py` 打包，`xlab/loader_check.py` 通过，`xlab/emu.py` 看画面，再由机主决定是否上真机。改过的包至今没有上过真机。

## TODO

1. 在 4:2:2 条件下已复测长录、双段和动态细节。接下来核对原 MOVDC 尺寸字段、4:3 比例、真实逐行色度格式和读出吞吐。按视频实验表继续 800T 视频效果、码率、2.7K 30p 和 4K / Open Gate。照片方向仍可从构图线和遮幅开始（`0x88c400` 一带是菜单文字）。
2. 查 `FFINIT.BIN`：它怎么读 `FFBOOT.BIN`、长度能否加大、CRC 怎么校验。目前没有读过。
3. 首页和发布说明里的下载链接还指向 `GrauArchive/GFX50SII-800T`。

## 证据入口

- `python3 -IB xlab/tests/test_movie_limits.py`（无需固件，尺寸、缓冲、连续录制、逐段数据）
- `python3 -IB xlab/tests/test_hfr.py`（无需固件，高速时钟、编号、队列、音视频与时间码）
- `python3 -IB xlab/tests/test_record.py`（无需固件，虚拟卡、双快门、逐帧色条、队列时序）
- `python3 -IB xlab/tests/test_movie.py`（无需固件，只测脚本与报告）
- `python3 -IB xlab/pack.py verify input/r23/GFX50SII-2.12-R23-800T-RC1.zip`
- `python3 -IB xlab/tests/test_pack.py`
- `python3 -IB r23/tests/test_update.py`
- `.venv/bin/python -IB xlab/tests/test_loader.py`
- `runs/emu-demo-film/screen.png`（测试包截图）
