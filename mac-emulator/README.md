# 在 Mac 上打开一台虚拟 GFX50S II

先用原厂 2.12 看中文菜单，再加上下载的 R23 试机包，对照胶片模拟和拍摄设置。全程用虚拟按键，不需要相机、插卡或机身备份。

本目录是 [FujiMod](https://github.com/justjake/fujimod) 的 GFX50S II 适配源码、补丁和本地启动器。四核 XP4 使用 Dynarmic 运行。脚本按时间发送摇杆和按键事件，最后保存一张 PNG 和一份运行记录。**当前为脚本回放，未提供可以实时点击相机的图形界面。**

**R23 V1.4 每秒 60 帧**　[构建与复验](../xlab/README.md#r23-video-v14-60p)使用 `--sixty`。选择 1080/60P 或 4K/60P，比较 54 MHz 模拟时基、MOVDC0 中断、缩放器和逐帧 10-bit 4:2:2 解码结果。两秒须有 120 个连续输入。[逐项报告](examples/movie-r23-sixty.json)分列虚拟卡当场回放、重启回放、Mac 解码及显示遗漏。图卡时钟为模型输入，无法据此判断传感器及存储卡性能。

**R23 V1.3 与 4K**　按 [UHD 4K 构建与复验](../xlab/README.md#r23-video-v13-uhd-4k)分别为板级模拟器和本地试机包选择 `--uhd`。这组测试从第一项「摄像模式」选帧率，原 FHD 仍可选。[逐片记录](examples/movie-r23-uhd.json)包含全画面、中心诊断、重启读卡和失败实例。合成图卡时钟、虚拟处理器预算及主机软件解码均不代表实体机性能。

**R23 V1.2F 与 V1.2 的录制、整卡重启与屏幕复核**　请按[两份包的构建步骤](../xlab/README.md#r23-video-v12f-与-v12)选择模型。默认构建维持原行为。`--playback` 启用 2.12 播放路径的测量，`--sound` 还可逐采样核对合成麦克风与播放端输出。[录制与回放报告](examples/movie-r23-playback.json)区分即录即放、换卡交叉读取、重启及失败例。完整解码像素由主机提供，未验证实体机的解码器或扬声器。

[视频开发日记](../docs/VIDEO-DEVELOPMENT.md) · [2656×1494 模拟 ARM 内录](#模拟-arm-内录) · [主机编码](#录制可播放的-mov) · [主机 4:2:2 实测](examples/movie-422.json)

[R23 Video V1.1 的菜单复查与录像回放](../xlab/README.md)使用同一个板级模型，但菜单和编码程序来自本地新生成的应用包。以下 `record.py` 的历史参数不会自动写进 SD 启动包。

## 准备

- Apple Silicon Mac，使用原生 arm64 终端。Python 3.9+、Git、Apple 开发工具（Clang、Swift、macOS SDK）、Rust 与 Cargo、CMake、Ninja、Boost 头文件。给构建和临时输出预留数 GB 空间。
- 第一次构建需要联网取得上游源码与依赖。若已准备好同版本 Git 仓库、全部子模块和 Cargo 缓存，见下方离线命令。
- 用于运行的 **GFX50S II 2.12** 原厂文件须自行取得并确认有权使用。请先阅读[厂商固件页面及许可](https://www.fujifilm-x.com/global/support/download/firmware/cameras/gfx50s-ii/)与[项目来源说明](../NOTICE.md)。脚本不自动下载固件。
- 所有输入、构建目录和输出目录都请放在本地磁盘。**不要选相机存储卡或接入真实机身**。启动器拒绝常用的外接卷和设备路径。

## 1　构建一次

以下命令都在仓库根目录执行。先检查工具是否齐全。若使用 Homebrew 管理工具，可按需安装缺少的 CMake、Ninja 和 Boost。Rust 请使用近期稳定工具链。

```sh
uname -m
python3 -V
git --version
xcrun --find clang
swift --version
cargo --version
cmake --version
ninja --version
python3 -IB mac-emulator/build.py
```

构建脚本按 [pin.json](pin.json) 取得指定版本，在独立目录应用 [GFX50S II 适配补丁](patches/gfx50s2-212.patch)，核对清单中的全部文件后用 Cargo 锁定依赖编译。成功后生成 `mac-emulator/build/fujimod-emulator` 和 `build.json`。不修改已有的上游仓库。

此 CLI 不读取上游的大型 3D 模型、RAF 或预设归档。构建只保留这些文件的 Git LFS 指针。相关选项仅用于本次源码提取，不会改动用户的 Git 设置。

如需指定 Boost 位置，让 `BOOST_ROOT` 指向含 `boost/` 或 `include/boost/` 的目录。若编译占用过高可加 `--jobs 2`。已经存在的输出目录不会被覆盖，重试请用新的 `--out`，运行时配套指定 `--build`。

已有完整上游仓库与本地缓存时，可**改用**下面这条命令。只检查源码和补丁可附加 `--prepare-only`，此时不会生成可执行程序。

```sh
python3 -IB mac-emulator/build.py --offline --source "/path/to/fujimod"
```

## 2　看原厂中文菜单

默认位置编译完成后，可以在本地运行 `zsh mac-emulator/demo.command`，在弹窗里选「原厂菜单」和原厂文件。也可以直接复制下面的命令，替换引号里的路径。

```sh
python3 -IB mac-emulator/run.py \
  --dat "/path/to/GXUP0005.DAT" \
  --scene menu --out runs/stock-menu
```

脚本从一份全新的虚拟设置启动，选择简体中文，跳过初始设置，进入图像质量菜单。彩条是模拟输入。运行结束打开 `runs/stock-menu/screen.png`，对照 `report.json` 中的四核指令计数、模拟按键时刻、镜像摘要与截图尺寸。每次换一个新的输出目录。

## R23

若已有[R23 RC1 试机 ZIP](../RELEASE.md)，可在弹窗里选「800T 选表」或「光晕开关」，或运行以下命令。将试机 ZIP 放到本地项目根目录，或将下方文件名改成它的完整路径。这两条仿真命令仍需原厂 DAT。不要把 GitHub 下载的源码 ZIP 传给 `--r23`。

```sh
python3 -IB mac-emulator/run.py \
  --dat "/path/to/GXUP0005.DAT" --r23 GFX50SII-2.12-R23-800T-RC1.zip \
  --scene film --out runs/r23-film

python3 -IB mac-emulator/run.py \
  --dat "/path/to/GXUP0005.DAT" --r23 GFX50SII-2.12-R23-800T-RC1.zip \
  --scene halo --out runs/r23-halo
```

| 场景 | 最后一屏应看到什么 |
| --- | --- |
| `language` | 首次启动的语言选择 |
| `live` | 简体中文设置后的彩条取景 |
| `menu` | 图像质量菜单 |
| `film` | 滚轮中独立的 RA、Fc 和 8T，选框停在 CineStill 800T |
| `halo` | 拍摄设置里的 800T 红色光晕，关、弱、中、强四档 |
| `movie` | 将 STILL/MOVIE 拨到 MOVIE 后的待机画面 |
| `movie-menu` | 进入视频设置 |
| `movie-mode` | 展开 Full HD 帧率选项 |
| `movie-film` | R23 的视频胶片模拟选表，光标停在 8T（需试机包） |
| `movie-probe` | 录像启动诊断，仅观察视频单元请求，不生成视频流，不接受附加键 |

要多走几步，在命令末尾加 `--keys dddo`。以 `halo` 为起点时，这会把光标向下移动三次并确认。`u d l r` 对应上、下、左、右，`o` 确认，`b` 返回，`s` 半按，`q` 为 Q 键，`.` 等待一步。实际参数不含空格，最多 48 步。截图用于人工核对，进程正常退出不等于界面必然正确。

## 视频模式

首次构建可直接用默认路径。已有旧构建时保留它，另选新目录。旧版可以回放原场景，在视频切换时缺少音频 DMA 模型，启动器会提前提示。以下示例利用已有的上游源码、子模块和 Cargo 缓存离线构建。

```sh
python3 -IB mac-emulator/build.py --offline --source mac-emulator/build/reference --out out/movie-build
python3 -IB mac-emulator/run.py --build out/movie-build --dat input/GXUP0005.DAT \
  --scene movie-mode --out runs/stock-movie-mode
python3 -IB xlab/emu.py --build out/movie-build --dat input/GXUP0005.DAT \
  --package input/r23/GFX50SII-2.12-R23-800T-RC1.zip --scene movie-mode --out runs/r23-movie-mode
python3 -IB mac-emulator/run.py --build out/movie-build --dat input/GXUP0005.DAT \
  --scene movie-mode --keys do....s --out runs/stock-movie-25
python3 -IB xlab/emu.py --build out/movie-build --dat input/GXUP0005.DAT \
  --package input/r23/GFX50SII-2.12-R23-800T-RC1.zip --scene movie-film --out runs/r23-movie-film
python3 -IB mac-emulator/run.py --build out/movie-build --dat input/GXUP0005.DAT \
  --scene movie-probe --out runs/stock-movie-probe
python3 -IB xlab/tests/test_movie.py
```

检查 `screen.png` 的选项和选框。`report.json` 中 `movie_audio.completed_blocks` 是静音模型完成的传输块数。`live` 和视频场景的 `timing_words` 仅记录结束时传感器命令模块的两个时序字，可用于对照模式变化。数值不代表实测帧率。

`movie-probe` 在虚拟机设置中打开无镜头拍摄，再模拟全按快门。该场景保留早期的只观察模式，不启用编码器。请查看报告里的 `vpu`，特别是 `go`、`frames_seen` 和 `encoded`。出现计时器不能证明成功录像。详见[视频实验记录](../docs/MOVIE.md)。

## 模拟 ARM 内录

**2656×1494、30000/1001p、10-bit 4:2:2。** 仅用于 2.12 模拟相机的合成画面。Clang 在临时目录编译 ARMv7 源码，模拟相机的第 4 个 ARM 核在交帧前产生 H.264 High 4:2:2 Intra。2.12 应用执行快门启停、三轨 MOV 封装和虚拟卡写入。此选项不启动 x264，也不需要 x264 开发文件。需要上面的构建工具、支持 ARMv7 的 Clang、FFmpeg、ffprobe 和用于复核的 Swift。

```sh
python3 -IB mac-emulator/build.py --out out/movie-arm
python3 -IB mac-emulator/record.py --build out/movie-arm --dat input/GXUP0005.DAT --arm-422 --seconds 5 --out runs/arm-demo
python3 -IB mac-emulator/verify_422.py runs/arm-demo
python3 -IB mac-emulator/verify_422.py --commands arm-minute
```

已缓存上游时，构建可加 `--offline --source mac-emulator/build/reference`。构建与输出目录都要使用新路径。`--arm-422` 自动选定尺寸、帧率、编号和紧凑缓冲区。每段 2–60 秒，可加 `--takes 2`。虚拟卡提取后会删除，留下 MOV、`screen.png`、`report.json` 和 `arm422.sha256`。最后一个文件每帧分别记录 RESZ 输入的可见样本摘要和 ARM 输出的压缩样本摘要，复核时请保留同一目录的全部文件。传录像目录会先对照逐帧记录，再由 AVFoundation 做整幅画面对照和精确跳转。传已收录的单个 MOV 时按[样片索引](examples/movie-arm422.json)核对。

需要验证每个位置的低两位时，加 `--arm-sweep`。它自动选定 `--arm-422`。同样按 30000/1001p 输出，60 秒档共 1800 帧，成片时长 60.060 秒。运行以下命令前保留至少 2 GiB 可用空间。建议串行录制。每个 MOV 的提取上限为 416 MiB，旧主机路径仍为 256 MiB。

```sh
python3 -IB mac-emulator/record.py --build out/movie-arm --dat input/GXUP0005.DAT --arm-sweep --seconds 60 --out runs/arm-sweep-minute
python3 -IB mac-emulator/verify_422.py runs/arm-sweep-minute
```

在 `report.json` 中查看 `media.arm422`。一分钟完整测试应有 `exact_idr_frames = exact_source_frames = 1800`、`exact_samples = 14285030400`、`sweep_checked_sites = 3968064`、`sweep_full_picture = true`。短片只报告实际扫过的范围。任一像素不符、帧号不连续或交付的压缩样本改变都会使验收失败。丢失旁边的逐帧记录后，单独校验 MOV 只能复核文件和画面。

用 `--arm-grain` 给每一帧加一块随 DMA 帧号变化的彩色颗粒，检查纹理加重后的连续交帧。它也自动选择 `--arm-422`，与 `--arm-sweep` 互斥。48 和 96 档支持每段 2–60 秒。144、192 和 240 档为控制虚拟卡文件大小，每段限 2–30 秒。参数是方块的边长，录像始终为 2656×1494。主机的 `--grain-side` 不适用于这条路径。

```sh
python3 -IB mac-emulator/record.py --build out/movie-arm --dat input/GXUP0005.DAT --arm-grain 240 --seconds 5 --out runs/arm-grain-demo
python3 -IB mac-emulator/verify_422.py runs/arm-grain-demo
```

上例应读回 150 帧，`media.arm422.grain_exact_samples` 为 17,280,000。程序从解码帧号重建纹理，逐行核对方块里的 Y、Cb、Cr，同时继续核对整帧。若报 `Incomplete ARM422 capture`，保留报错中的目标帧数、RESZ 任务数、入队数、已编码帧数和 STOP 次数。程序不会补帧或退回主机编码。

要直接统计上例 MOV 中的码值，执行 `python3 -IB mac-emulator/measure_arm422.py --texture-stats runs/arm-grain-demo`。这一步只需 Python 和 FFmpeg。输出包含各平面的取值范围、不同码值数量、低两位的四种取值计数和相邻行对应列的差异。完整复核仍需上面的 `verify_422.py`。两段长录的复跑名为 `arm-grain96-60s` 和 `arm-grain240-30s`。

只测一张图时，用安装了 Unicorn 绑定的 Python 运行 `python3 -IB mac-emulator/measure_arm422.py runs/arm-demo`。输入必须是前面的普通 `--arm-422` 录像目录。它会重放第一帧和多档纹理，在标准输出写出 JSON。可加 `--sides 96 240` 缩小范围。对照[单帧测量](examples/movie-arm422-load.json)与[连续录像](examples/movie-arm422.json)时，以实际录制的帧序列和停录结果判断能否持续。

这条路径仅在模拟器里验证。逐行打包传输用同尺寸的 RESZ 模型，`0xf122` 是模拟器约定的已编码数据通道。模拟 CPU 预算为每周期 4 条指令，MOVDC 宽度字段扩展为 12 位。画面可精确预测的块只写预测模式，其余块写 I_PCM。每帧包最多 1 MiB，复杂画面可能超限。该实验未测试实体传感器、硬件编码器、存储卡或散热，不生成相机升级文件。

## 录制可播放的 MOV

**下文使用主机编码，默认要求 10-bit 4:2:2。** 需要含本次补丁的构建、`cc`、`pkg-config`、支持 10 位输入的 libx264 开发文件、`ffmpeg` 和 `ffprobe`。使用 Homebrew 时可按需安装 `brew install pkgconf x264 ffmpeg`。先在仓库根目录运行下方检查。最后一项含实际编码与独立解码测试，若提示跳过 codec 测试，先补齐本机依赖。

```sh
pkg-config --modversion x264
ffmpeg -version
ffprobe -version
python3 -IB xlab/tests/test_movie_422.py -v
```

有已核对过的 `out/movie-rows` 可跳过构建。前一版 `out/movie-color` 可复现彩色颗粒，缺少打包帧回读。`out/movie-plus` 支持高等级 4:2:2，但不支持彩色颗粒。之前的 `out/movie-422` 可以复现较早的 10-bit 对照，但不具备新画幅和高等级编码支持。全新仓库没有上游缓存时，去掉 `--offline --source mac-emulator/build/reference`。每段测试用一个未使用的输出目录。长片建议串行录制，为 Cargo、模拟器、虚拟卡和解码临时文件留出数 GB 空间。

```sh
python3 -IB mac-emulator/build.py --offline --source mac-emulator/build/reference --out out/movie-rows
python3 -IB mac-emulator/record.py --build out/movie-rows --dat input/GXUP0005.DAT --seconds 3 --out runs/record-stock
python3 -IB mac-emulator/record.py --build out/movie-rows --dat input/GXUP0005.DAT --r23 input/r23/*.zip --out runs/record-r23
python3 -IB mac-emulator/record.py --build out/movie-rows --dat input/GXUP0005.DAT --r23 input/r23/*.zip --film-800t --out runs/record-r23-8t
```

`--seconds` 指每段的目标秒数。常规档默认 5 秒。1920×1080 下，29.97 和 59.94 档接受 2 至 12 秒，整数 60 和 120 档接受 2 至 120 秒。其他分辨率每段最多 60 秒，另受帧率及颗粒选项限制。输出包括从虚拟 FAT32 目录原样读取的 `DSCF0001.MOV`、停录后画面 `screen.png` 和队列、解码、音轨数据 `report.json`。工具只读取临时文件内的虚拟卡，不挂载磁盘。验收失败时不会导出影片。扩展档的时长、缓冲、编号和连续录制见[规格实验](#探索分辨率与帧率)。

4:2:2 验收检查 avcC 与 H.264 SPS 一致性、每个样本的独立 IDR、`yuv422p10le`、10 位亮度台阶、逐行及逐帧交替的 Cb/Cr、画面编号、运动、音视频时长和每个时间码。录制时自动运行 FFmpeg 验收。另用下方 `verify_422.py` 检查原生回放、精确跳转和两套解码输出的一致性。任一环节失败都不能把该片列为通过。

默认录制 FHD 29.97p。输入是带移动标记的模拟彩条，音频为静音。Mac 从固件提交的 Y0L2 取回全部亮度和上行色度，结合缩放时在主机保留的下行色度，用 libx264 逐帧编码。固件控制启停、时间戳和原始 MOV 封装。FFmpeg 仅用于验收。选 `--film-800t` 后应查看停录截图的 8T 标志，模拟彩条不经过胶片调色。

### 一条命令复核整段或连续两段

`verify_422.py` 在 macOS 13 及以上调用两套解码器。复核已有文件不需要固件。给出录制目录时，从报告核准文件名、字节数和摘要，根据帧率自动推算帧数与第二段时间码。给出单个原片时，按 SHA-256 查找[已发表的记录](examples/movie-422.json)，文件改名不影响结果。相同的首段可能对应多个记录键。

```sh
python3 -IB mac-emulator/verify_422.py runs/record-stock
python3 -IB mac-emulator/verify_422.py --full-frame runs/record-stock
python3 -IB mac-emulator/verify_422.py --commands simd120
python3 -IB mac-emulator/verify_422.py --commands u250
python3 -IB mac-emulator/verify_422.py --commands g848
python3 -IB mac-emulator/verify_422.py --commands color120
python3 -IB mac-emulator/verify_422.py --show-samples runs/record-stock
python3 -IB mac-emulator/verify_422.py --commands f120x2
```

`--commands` 只打印录制和复核命令，输入是 JSON 中的 `sessions` 键。默认代入当前构建和全新的 `runs/replay-*` 目录。不同版本的 libx264 可能生成不同字节，新录制请传目录。MOV 声明、码流或解码画面不一致时检查会失败，不会修复或改写原片。

`--show-samples` 会在双解码通过后额外读出前两帧的亮度台阶和逐行 Cb/Cr。结果中 `native` 是原片，`via_420`、`via_8bit` 是仅对取样区临时降采样再恢复的对照。对照值随 FFmpeg 的取样和舍入方式而异，不会写回影片。

默认逐帧比较 FFmpeg 的 yuv422p10le 和 AVFoundation 的 v210。两侧把 96×4 色块和启用的整个彩色颗粒区还原成相同顺序的 10 位分量，再核对两份摘要。已发表片段还要核对历史摘要。单独调用 Swift 只能检查苹果侧。彩色颗粒片请在文件路径前加 `--grain-side 180`、`264` 或 `384`，与录制参数保持一致。

`--full-frame` 会再把每帧全部有效样本逐个计入摘要。默认采用本机 FFmpeg 的 CPU 优化。如需单独检验通用 CPU 路径，显式追加 `--reference-cpu`，它只改变整帧复核中的 FFmpeg 调用，色块、位深、轨道和文件验收保持不变。两者不自动切换。参见[两套解码器的全部有效像素](../docs/TESTING.md#两套解码器的全部有效像素)。

在本机旧原片的帧号轮廓上，FFmpeg 优化路径和苹果解码器曾读到不同的亮度值。新录制默认对 1920×1080、2048×1080、2656×1494、2688×1512 使用 x264 `superfast`，其他尺寸沿用 `ultrafast`。复现旧片时用 `--x264-preset ultrafast`。`--commands` 会填入该次实验所用的预设。这两种预设均输出 10-bit 4:2:2，显式选择 4:2:0 时不接受此参数。

### 录制 1080p 60 和 120 fps

沿用上面的构建。普通录制会自动绘制并校验五位画面编号，下面的 `--frame-id` 可省略。

```sh
python3 -IB mac-emulator/record.py --build out/movie-rows --dat input/GXUP0005.DAT --fps 60 --seconds 12 --out runs/fhd60
python3 -IB mac-emulator/record.py --build out/movie-rows --dat input/GXUP0005.DAT --fps 120 --seconds 12 --out runs/fhd120
python3 -IB mac-emulator/record.py --build out/movie-rows --dat input/GXUP0005.DAT --fps 120 --seconds 3 --frame-id --shutter-delay-ms 2000 --out runs/fhd120-late
python3 -IB mac-emulator/record.py --build out/movie-rows --dat input/GXUP0005.DAT --fps 120 --seconds 120 --frame-id --out runs/fhd120-long
python3 -IB mac-emulator/record.py --build out/movie-rows --dat input/GXUP0005.DAT --fps 59.94 --seconds 3 --out runs/fhd5994
python3 -IB mac-emulator/record.py --build out/movie-rows --dat input/GXUP0005.DAT --r23 input/r23/*.zip --film-800t --fps 120 --frame-id --seconds 60 --out runs/8t120
```

- `--fps 60` 和 `--fps 120` 是整数帧率。`--fps 59.94` 输出 60000/1001，三秒快门间隔对应 180 帧、3.003 秒。
- 60 和 120 均使用非丢帧时间码，每次增加一帧，起点为零。高帧率文件按正常速度播放。若要查看 120 fps 素材的四倍慢动作，可在剪辑软件里以 30 fps 解释素材。
- 4:2:2 自动启用 `--frame-id`。复现 4:2:0 时，只在高速档和扩大尺寸的 29.97p 支持编号。在缩放和编码之前把五位 MOVDC 序号写进测试图。序号包含待机阶段的计数，首帧可以大于零。解码时逐帧读回数字，并检查白线位置和每帧摘要。无编号时，1920 宽的白线每 240 帧循环。
- `--shutter-delay-ms 2000` 让两次快门都延后两秒，切换时钟的时刻保持不变。可对照旧压力测试中延迟后 120 Hz 只送达 17 帧的情况。
- 高速档从正常待机开始，按输入版本和内存原值核对后，在本次虚拟应用内存调整帧率、音频、编码参数与封装计时。停录后界面可能显示 29.97。工具没有新增相机菜单，也不生成刷机包。数字表示模拟时间，运行耗时取决于 Mac。
- 查看 `report.json` 的 `vpu.measured_full_hz`、`vpu.stop_seen`、`media.fps`、`media.decoded_frames`、`media.timecode_samples` 和 `media.motion_steps`。前 40 帧的测量另存为 `measured_queue_hz`。详见[高速实验](../docs/MOVIE.md#1080p-高速录制)。

无需 DAT 或模拟器即可重验已有样片。`movie_checks.py` 使用 FFmpeg 检查模拟彩条和三条轨道。`check_movie.swift` 使用 Mac 自带的 AVFoundation 独立核验可播放性、全部视频时间戳、时间码轨和音轨长度。Swift 脚本的参数依次为帧率、预期帧数、一个或多个同规格的本地文件。

```sh
python3 -IB mac-emulator/movie_checks.py --fps 120 --frames 360 --frame-id runs/fhd120-late/DSCF0001.MOV
swift mac-emulator/check_movie.swift 60 720 runs/fhd60/DSCF0001.MOV
swift mac-emulator/check_movie.swift 120 1440 runs/fhd120/DSCF0001.MOV
swift mac-emulator/check_movie.swift 120 14400 runs/fhd120-long/DSCF0001.MOV
swift mac-emulator/check_movie.swift 120 7200 runs/8t120/DSCF0001.MOV
python3 -IB xlab/tests/test_hfr.py
```

### 探索分辨率与帧率

沿用上面的本机构建。下面是可复跑的实验命令，已完成的时长与实测结果以[4:2:2 验收数据](examples/movie-422.json)为准。

```sh
python3 -IB mac-emulator/record.py --build out/movie-rows --dat input/GXUP0005.DAT --size 1920x1440 --fps 29.97 --frame-id --compact-buffers --seconds 60 --out runs/original-width
python3 -IB mac-emulator/record.py --build out/movie-rows --dat input/GXUP0005.DAT --size 2656x1494 --fps 29.97 --frame-id --compact-buffers --seconds 60 --shutter-delay-ms 2000 --out runs/window-minute
python3 -IB mac-emulator/record.py --build out/movie-rows --dat input/GXUP0005.DAT --size 2656x1494 --fps 29.97 --frame-id --compact-buffers --seconds 5 --takes 2 --out runs/window-pair
python3 -IB mac-emulator/record.py --build out/movie-rows --dat input/GXUP0005.DAT --size 3840x2160 --fps 60 --frame-id --grain-side 512 --seconds 5 --out runs/uhd-grain
python3 -IB mac-emulator/record.py --build out/movie-rows --dat input/GXUP0005.DAT --size 3840x2160 --fps 60 --grain-side 848 --seconds 5 --compact-buffers --out runs/uhd-233
python3 -IB mac-emulator/record.py --build out/movie-rows --dat input/GXUP0005.DAT --size 3840x2160 --fps 64 --compact-buffers --seconds 60 --shutter-delay-ms 2000 --out runs/uhd-64
python3 -IB mac-emulator/record.py --build out/movie-rows --dat input/GXUP0005.DAT --size 2560x1440 --fps 144 --frame-id --seconds 60 --shutter-delay-ms 2000 --out runs/qhd-144
python3 -IB mac-emulator/record.py --build out/movie-rows --dat input/GXUP0005.DAT --fps 250 --frame-id --seconds 60 --out runs/fhd-250
```

新的 4:2:2 构建可以试更高的 AVC 等级。以下三组命令各自生成 MOV，随后用同一个校验程序核对全部文件。

```sh
python3 -IB mac-emulator/record.py --build out/movie-rows --dat input/GXUP0005.DAT --size 3840x2160 --fps 120 --compact-buffers --seconds 3 --out runs/uhd120
python3 -IB mac-emulator/record.py --build out/movie-rows --dat input/GXUP0005.DAT --size 4032x2268 --fps 250 --compact-buffers --seconds 6 --out runs/wide250
python3 -IB mac-emulator/record.py --build out/movie-rows --dat input/GXUP0005.DAT --size 4032x3024 --fps 29.97 --seconds 3 --out runs/tall43
python3 -IB mac-emulator/verify_422.py runs/uhd120 runs/wide250 runs/tall43
```

### 对照交帧时的逐行回读

默认在 RESZ 暂存下行色度。选 `--packed-422` 时只留地址、尺寸、行距及每个下行的校验值。在 VPU 收到 Y0L2 后重新访问 MOVDC 打包帧中的下行，核对源行未变再送出色度。只支持当前无畸变、1:1 的录像缩放配置，显式选择旧构建或 4:2:0 均会拒绝。报告中的 `counters.packed_readback` 记录本次启动累计核对的帧和行、最多同时挂起的帧数及每帧行校验值字节数。两个模式都使用本机 libx264。

```sh
python3 -IB mac-emulator/verify_422.py --commands read60
python3 -IB mac-emulator/verify_422.py --commands readPair
python3 -IB mac-emulator/verify_422.py --commands readU120
python3 -IB xlab/tests/test_movie_422_source.py -v
```

### 检查高速下的 10-bit 彩色颗粒

在 `3840x2160`、`4032x2268`、`4032x3024` 上可以将合成图中一个方块的 Y、Cb 和 Cr 全部改为逐帧逐行变化的 10-bit 数据。60 档边长 384，120 档 264，240 和 250 档 180。前三档每段最多 8 秒，250 档每段 6 秒。这个测试默认请求固定 QP 14，要求独立校验每帧整块的三个分量。需要本地 C 编译器。高码率片需要足够空间存放虚拟卡和解码临时文件。

```sh
python3 -IB mac-emulator/record.py --build out/movie-rows --dat input/GXUP0005.DAT --size 3840x2160 --fps 120 --grain-side 264 --seconds 5 --out runs/color-120
python3 -IB mac-emulator/record.py --build out/movie-rows --dat input/GXUP0005.DAT --size 4032x3024 --fps 250 --grain-side 180 --seconds 6 --out runs/color-250
python3 -IB mac-emulator/verify_422.py --show-samples runs/color-120 runs/color-250
python3 -IB xlab/tests/test_movie_422_color.py -v
python3 -IB xlab/tests/test_movie_422_field.py -v
```

### 细颗粒的高码率对照

`--fine-422` 只用于上述 10-bit 动态彩色测试，最长六秒。它请求 QP 3，并把三分量的单样本误差上限收紧到 2，任一画面中每一平面的平均绝对误差上限收紧到 0.1，连续一秒的视频载荷限制为 320 Mbps。常规颗粒仍使用 240 Mbps 的试验预算。两者均保留逐行色块、分辨率、时钟、IDR、音轨和时间码检查。码率随图案和 x264 版本变化。当超出所选限制或画质未达标时停止，不能作为成功片段交付。

```sh
python3 -IB mac-emulator/verify_422.py --commands fine120
python3 -IB mac-emulator/verify_422.py --commands fine250
python3 -IB mac-emulator/verify_422.py --commands fineWide
python3 -IB mac-emulator/verify_422.py --commands u250long
python3 -IB mac-emulator/verify_422.py --commands peaklong
python3 -IB mac-emulator/record.py --build out/movie-rows --dat input/GXUP0005.DAT --size 3840x2160 --fps 120 --seconds 5 --grain-side 264 --packed-422 --fine-422 --out runs/fine-120
python3 -IB mac-emulator/verify_422.py runs/fine-120
python3 -IB xlab/tests/test_movie_422_fine.py -v
```

### 规格选项速查

| 选项 | 用法 |
| --- | --- |
| `--size` | 默认 1920x1080。完整列表见 `record.py --help`，4:2:2 结果见[开发日记](../docs/VIDEO-DEVELOPMENT.md)。宽幅测试使用合成输入和扩展后的模拟寄存器。 |
| `--fps` | 64 仅用于 UHD，144 仅用于 QHD，4:2:2 可在扩展画幅试 120 / 240 / 250。旧 4:2:0 仍受 Level 5.2 限制，250 只用于 FHD。每个组合都受每组 60 帧、时间码及音频样本数约束。 |
| `--seconds` | 64 档需 15 的倍数，144 档需 5 的倍数，250 档需 6 的倍数。这三档默认分别为 15、5、6。扩展分辨率和 240 / 250 每段最多 60 秒。原尺寸的 29.97 和 59.94 仍限 12 秒。实际快门间隔见报告。 |
| `--frame-id` | 4:2:2 默认启用。旧 4:2:0 对照使用以下三项时要显式添加。 |
| `--compact-buffers` | 大图仅使用原两块帧缓冲区域。2048×1080 沿用原描述符，更大画面会复用存储，存在写入覆盖风险。长录优先用默认独立缓冲。3840×2880 与 4032×3024 放不下四组，只接受独立缓冲。 |
| `--grain-side` | 180 / 264 / 384 只用于上面的 4:2:2 彩色试验。还可为 UHD 60 增加边长 512 / 768 / 848 像素的动态灰阶噪声块，最多分别录 20 / 10 / 8 秒。UHD 64 可用 512 录 15 秒。4:2:2 对高活动块按单段时长调整量化，录制报告中记录 `texture_qp_offset`。 |
| `--packed-422` | 在交帧时回读打包帧中的下行色度，检查每行未被覆盖。省去跨阶段保存整帧下行色度的额外拷贝，增加一次源读取。 |
| `--fine-422` | 仅用于边长 180 / 264 / 384 的彩色颗粒，启用上面的精度和码率检查。 |
| `--takes 2` | 同一启动中依次录两段，首段停录到再次按下快门间隔 8.3 个模拟秒。两段均通过检查才导出。每段时长相同，第二段延续时间码。 |

独立复核时，第一段默认首个时间码计数为零。第二段从上一段的结束计数继续。下面 29.97 档五秒有 150 个时间码。59.94 档每两帧使用一个计数。

```sh
python3 -IB mac-emulator/movie_checks.py --size 3840x2160 --fps 60 --frames 300 --frame-id --grain-side 512 runs/uhd-grain/DSCF0001.MOV
python3 -IB mac-emulator/movie_checks.py --size 2656x1494 --fps 29.97 --frames 150 --frame-id --first-label 150 runs/window-pair/DSCF0002.MOV
swift mac-emulator/check_movie.swift 29.97 150 --size 2656x1494 --first-label 150 runs/window-pair/DSCF0002.MOV
swift mac-emulator/check_movie.swift 64 3840 --size 3840x2160 runs/uhd-64/DSCF0001.MOV
python3 -IB xlab/tests/test_movie_limits.py
```

### 仅复现 4:2:0 历史对照

当前脚本保留旧构建的回放入口。要复验早期 29.97、高速和扩展尺寸实验，可依次选择 `out/rec-build`、`out/hfr` 或 `out/movie-max`。三者都不提供逐行 10-bit 4:2:2。新构建也能跑旧对照，但录制和复核命令均须明确选择 `--chroma 420`。在 Swift 中把它放在尺寸和初始时间码之后、文件名之前。压力探针 `--stress-hz` 不生成 MOV，不能指定色度选项。

```sh
python3 -IB mac-emulator/record.py --chroma 420 --build out/movie-rows --dat input/GXUP0005.DAT --fps 60 --seconds 3 --frame-id --out runs/legacy-check
python3 -IB mac-emulator/movie_checks.py --chroma 420 --fps 60 --frames 180 --frame-id runs/legacy-check/DSCF0001.MOV
swift mac-emulator/check_movie.swift 60 180 --chroma 420 runs/legacy-check/DSCF0001.MOV
```

### 60 与 120 Hz 压力测试

以下命令保留原先的故障对照，输出测量数据。录制高速 MOV 请用上面的 `--fps`，两组参数互斥。

```sh
python3 -IB mac-emulator/record.py --build out/movie-rows --dat input/GXUP0005.DAT --seconds 3 --stress-hz 60 --out runs/record-60
python3 -IB mac-emulator/record.py --build out/movie-rows --dat input/GXUP0005.DAT --seconds 3 --stress-hz 120 --out runs/record-120
python3 -IB mac-emulator/record.py --build out/movie-rows --dat input/GXUP0005.DAT --seconds 3 --stress-hz 60 --stress-sensor --out runs/record-both60
python3 -IB mac-emulator/record.py --build out/movie-rows --dat input/GXUP0005.DAT --seconds 3 --stress-hz 120 --stress-sensor --out runs/record-both120
```

前两次只缩短模拟 MOVDC 的 10 位输出周期。后两次同时缩短模拟传感器的周期，保持活动时段占一帧的四分之一。均保留固件的帧率设置和音频时基。输出 `stress.json`，记录队列中最早一批图像的实际到达间隔，以及完整会话的帧数。未启动或未停录的过程也保留测量数据和画面，分别以 `no_go` 或 `no_stop` 标出。若已启动却没有帧，则记录 `no_frames`。在最后两条命令加 `--stress-delay-ms 2000` 并换用新目录，可将两次快门同时延后两秒。该实验不导出高速影片。详见[首帧与帧率验证](../docs/MOVIE.md)。

## 仿真范围和隐私

- 本次适配包含控制输入、机型和应用启动配置、XP4 外设、帧时序与 JPEG 观测。上游版本和修改清单见 [pin.json](pin.json)。计算时基可以影响快门行为，`movie-probe` 和录制脚本会全按虚拟快门。
- `images.py` 在本地检查输入，准备 64 MiB 合成 NOR、启动交接参数和虚拟卡，再预装应用段。原厂路径预装 10 段，R23 路径预装 11 段。需要原厂文件 `GXUP0005.DAT` 共 50,197,040 字节，SHA-256 为 `550b683473d6d6d54b18bd7c8c94aaa022bc6dda99c451ad790e1c211a104c29`。
- 这里没有执行真实的 SD 冷启动、物理 DDR 初始化、镜头动作或传感器曝光。界面可运行不证明实机安全，也不证明照片中的光晕效果。完整夜景回放的输入和私有拍摄测试环境不在本仓库。
- 运行时临时镜像位于新建输出目录内。正常退出后清理。`--keep` 会额外保存 `private.snap`，中断进程也可能留下临时文件。它们包含固件内容，**不要上传到 GitHub 或附在 Issue 里**。排错请仅提供系统版本、场景名和删除本机路径后的报错。
- 若编译或 JIT 运行被系统策略阻止，先停在电脑端排查工具链和本地权限。不要为运行示例关闭系统安全保护。

[验证记录](../docs/TESTING.md) · [上游许可证](LICENSE) · [回首页](../README.md)
