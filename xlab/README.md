# XLAB 打包工具

把现有的三文件试机包（R23 RC1 或之后的 XLAB 版本）拆成可编辑的补丁记录，再打回去。只在电脑上运行：不联网、不访问设备、不写存储卡。Python 3.9+，无第三方依赖。

在仓库根目录运行。试机 ZIP 放在 `input/` 下，输出放在 `out/` 下，这两个目录都不会进入 Git。

```sh
python3 -IB xlab/pack.py info   input/r23/GFX50SII-2.12-R23-800T-RC1.zip
python3 -IB xlab/pack.py verify input/r23/GFX50SII-2.12-R23-800T-RC1.zip
python3 -IB xlab/pack.py unpack input/r23/GFX50SII-2.12-R23-800T-RC1.zip out/r23-tree
python3 -IB xlab/pack.py pack   out/r23-tree out/rebuilt.zip
python3 -IB xlab/tests/test_pack.py
```

## 包的结构

- `FFINIT.BIN`：加载器。偏移 `0x4784` 存 `FFBOOT.BIN` 的长度和 CRC-32，工具只改这 8 个字节。
- `FFBOOT.BIN`：固定 230,400 字节。前 33,372 字节是启动头，偏移 `0xc08` 存加载地址、压缩长度、记录池长度。之后是一段 LZ4 块。
- 记录池：一串「地址、长度、数据、补齐到 4 字节」，以全零的一条结束。每条记录在开机时写进 2.12 的应用内存。R23 有 827 条。

## 解开后的目录

- `records/<地址>.bin`：每条记录一个文件。`records/00892400.bin` 就是 800T 光晕函数，与 `r23/format/halation.hex` 相同。
- `manifest.json`：记录顺序和来源摘要。新增记录时在这里加一行。
- `layout.csv`：原包的 LZ4 排布。记录没改时用它重建，结果与原包逐字节相同。记录改过后工具自己重新排布。
- `head.bin`、`FFINIT.BIN`、`FFMOD.CFG`：原样保留。

## 另外两个工具

```sh
.venv/bin/python -IB xlab/loader_check.py out/some-build.zip --against input/r23/GFX50SII-2.12-R23-800T-RC1.zip
python3 -IB xlab/emu.py --dat input/GXUP0005.DAT --package out/some-build.zip --scene film --out runs/some-build-film
.venv/bin/python -IB xlab/tests/test_loader.py
```

- `loader_check.py`：用 Unicorn 执行 `FFBOOT.BIN` 开头的真实加载器代码（两段 LZ4 解压和写记录的循环），核对它留下的内存。需要 `.venv`（`python3 -m venv .venv && .venv/bin/pip install unicorn==2.1.4`）。
- `emu.py`：在 Mac 模拟器里运行任意 XLAB 包。场景和按键与 `mac-emulator/run.py` 相同，需要原厂 DAT 和已构建的模拟器。

## 加载器做什么（读 `FFBOOT.BIN` 开头的代码得出）

1. `0x05000000`：把第二阶段代码用 LZ4 解到地址 0，在 `0x1f000` 留一个跳到 `0x05000400` 的钩子，然后进入第二阶段代码。
2. `0x05000400`：从机身闪存读入 9 段原厂程序，逐段做 FNV-1a 校验，不符就停机（只认 2.12 的原因）。清零 4 段，再解开几段原厂压缩数据。
3. `0x05000704`：把记录池用 LZ4 解到 `0x06400000`，长度必须与包头 `0xc10` 完全相等。
4. `0x05000820`：逐条写记录。地址必须在 `0x20000` 到 `0x0423c000` 之间。
5. 改写 `0x598` 一个字，撤掉钩子，回到第二阶段代码。

包头 `0xc00` 起：第二阶段代码地址、长度、记录块地址、压缩长度、记录池长度，然后是四个表的条数和表本身。

## 大小限制

| 限制 | R23 用量 | 上限 | 说明 |
| --- | ---: | ---: | --- |
| 压缩后的记录 | 196,589 | 197,028 | 工具重新排布后同样内容只占 177,544，多出约 19 KiB |
| 记录池 | 304,988 | 未知 | 加载器按包头长度解压，没有写死上限。超过 R23 用量要加 `--allow-larger-pool`；在加载器代码上试过，真机没试过 |
| `FFBOOT.BIN` | 230,400 | 未知 | 长度记在 `FFINIT.BIN` 里。加大后 `FFINIT.BIN` 是否照读没有查过，工具固定用 230,400 |

## 证据范围

电脑上验证过：

- 原样重建与 R23 试机 ZIP 逐字节相同。
- 真实加载器代码（Unicorn）解开原包、重新排布的包、改过的包、加长的包，结果与记录逐字节一致；长度写错或被截断的包被它拒绝。
- `emu.py` 跑 R23 原包的 `film` 场景，截图与仓库参考摘要一致；把名称改成「XLAB Film 800T」的测试包，画面上名称跟着变。

没有验证过：`FFINIT.BIN` 的行为（内存初始化、读卡、CRC）、真机冷启动、任何改过的包在真机上的表现。模拟器从已装入的程序开始，不执行加载器。

## R23 Video V1.4 60P

[试录说明](../docs/R23-60P.md) · [逐帧证据及失败记录](../mac-emulator/examples/movie-r23-sixty.json) · [机主回执](../docs/R23-FIELD-REPORT.md)

在项目根目录执行，依赖同 V1.3。模拟器、ARM 包、菜单和试录都选 `--sixty`。依赖已缓存时，可在首条命令加 `--offline --source mac-emulator/build/reference`。每次新建输出目录。编译缓存、镜像和长片会同时占用数 GB 内置盘空间。

```sh
python3 -IB mac-emulator/build.py --sixty --out out/movie-sixty
model=out/movie-sixty
pkg=out/GFX50SII-212-R23-Video-V1.4-60P.zip
python3 -IB xlab/video/build.py --sixty --build "$model" --out "$pkg"
python3 -IB tools/check_card.py --video-sixty "$pkg"
.venv/bin/python -IB xlab/loader_check.py "$pkg" --against input/r23/GFX50SII-2.12-R23-800T-RC1.zip
python3 -IB xlab/video/check_menu.py --sixty --package "$pkg" --build "$model" --out out/check-sixty
```

可先查 `--case fhd60 --case uhd60 --case fhd2398 --case canceltohd`。`--existing` 重新检查已有输出。比对补丁、可执行文件、启动记录、按键、整屏摘要和选项像素。不同工具链的构建须先复核差异。

```sh
run_sixty_trial() {
    local folder="$1"
    shift
    python3 -IB xlab/video/replay.py --sixty --build "$model" --package "$pkg" --out "out/$folder" "$@"
}
run_sixty_trial control-fhd --stock --same-session --sound --shutter-delay-ms 137 --same-session-delay-ms 1000 --reboot
run_sixty_trial fhd60 --fhd --same-session --sound --shutter-delay-ms 1500 --same-session-delay-ms 1000 --reboot
run_sixty_trial uhd60 --same-session --sound --shutter-delay-ms 1500 --same-session-delay-ms 1000 --reboot --play-delay-ms 2250
run_sixty_trial fhd60-ten --fhd --seconds 10 --settle-options --same-session --sound --shutter-delay-ms 1500 --same-session-delay-ms 1000
# Expected failures at the normal recording budget. Do not discard the logs.
run_sixty_trial uhd60-five --seconds 5 --settle-options --same-session --sound --shutter-delay-ms 1500 --same-session-delay-ms 1000 --write-settle-ms 5000
run_sixty_trial uhd60-ten --seconds 10 --settle-options --same-session --sound --shutter-delay-ms 1500 --same-session-delay-ms 1000
# CPU comparisons only. Keep the initial silent lead-in failure separate.
run_sixty_trial uhd60-fast-five-first --seconds 5 --settle-options --same-session --sound --shutter-delay-ms 1500 --same-session-delay-ms 1000 --fast-diagnostic
run_sixty_trial uhd60-fast-five --seconds 5 --settle-options --same-session --sound --shutter-delay-ms 137 --same-session-delay-ms 1000 --fast-diagnostic
run_sixty_trial uhd60-fast-ten --seconds 10 --settle-options --same-session --sound --shutter-delay-ms 1500 --same-session-delay-ms 1000 --fast-diagnostic
run_sixty_trial fhd60-pair --fhd --pair --last-take --shutter-delay-ms 1500
run_sixty_trial uhd60-pair --pair --last-take --shutter-delay-ms 1500
run_sixty_trial fhd60-slow --fhd --reject-timing 29.97 --shutter-delay-ms 1500
run_sixty_trial uhd60-slow --reject-timing 25 --shutter-delay-ms 1500
run_sixty_trial fhd60-over --fhd --reject-overflow --shutter-delay-ms 1500
run_sixty_trial uhd60-over --reject-overflow --shutter-delay-ms 1500
python3 -IB tools/check_r23_video.py --sixty --signal out/fhd60/DSCF0001.MOV out/uhd60/DSCF0001.MOV
python3 -IB tools/check_playback.py --require-422 --require-audio out/fhd60/DSCF0001.MOV out/uhd60/DSCF0001.MOV
```

- 单用 `--sixty` 选 4K/60P，加 `--fhd` 选 1080/60P，加 `--uhd 29.97` 选 V1.4 的 4K/29.97P。`--stock` 做普通对照。`--return-fhd` 先选 4K/60P 再改回普通 FHD。两档 60P 默认 160 Mbps、2 秒、全画面。`--pair` 的独立录制试验采用静音输入，核对两次录制间的帧号和时间码。加 `--last-take` 检查第 3/3 页的实际结果画面。
- 快门、菜单等待和 PLAY 延时只用于复现实验，单位为模拟毫秒。`--same-session` 在同一次开机中回放。`--reboot` 从原虚拟卡重新启动，默认回放 CPU 预算为 1，增加 `--reboot-budget 4` 可与录制预算对齐。`--fast-diagnostic` 仅研究双倍 CPU 预算，未用于正式的每秒 60 帧录制证据。
- 用 `tools/check_r23_video.py --sixty --fhd --first-trial` 或 `--sixty --uhd --first-trial` 检查两段原片，第一段普通 1080/29.97P，第二段 160 Mbps、2 秒、60P。带入已知模拟片应返回 2。`python3 -IB tools/check_optical_60.py FILE.MOV` 检查实拍[屏幕计时条](../tools/sixty_clock.html)的 2、5 或 10 秒文件，核对每 60 个间隔和首尾总时差。此检查需要稳定高刷新屏幕，不能单独测定精确帧率。

## R23 Video V1.3 UHD 4K

[试录说明](../docs/R23-UHD.md) · [模拟与反例](../mac-emulator/examples/movie-r23-uhd.json)。仅用内置盘的新目录。本地输入为 2.12 DAT 和 R23 RC1 ZIP。需要 LLVM、LLD、Rust、CMake、Ninja、Python 3.9+、Unicorn、FFmpeg 及其开发库、pkg-config 和 Swift。已有固定仓库、子模块和 Cargo 缓存时为第一条命令增加 `--offline --source mac-emulator/build/reference`。

```sh
python3 -IB mac-emulator/build.py --uhd --out out/movie-uhd
pkg=out/GFX50SII-212-R23-Video-V1.3-4K.zip
python3 -IB xlab/video/build.py --uhd --build out/movie-uhd --out "$pkg"
python3 -IB tools/check_card.py --video-uhd "$pkg"
.venv/bin/python -IB xlab/loader_check.py "$pkg" --against input/r23/GFX50SII-2.12-R23-800T-RC1.zip
.venv/bin/python -IB -m unittest discover -s xlab/tests -v
python3 -IB xlab/video/check_menu.py --uhd --package "$pkg" --build out/movie-uhd --out out/check-4k
```

菜单复验可先指定 `--case uhd30 --case cancel-uhd --case selected`。保留截图后可追加 `--existing` 复核。检查整图摘要、程序包、模拟器版本、按键记录和各行文字。二进制版本不同时应另行核对来源和画面。

```sh
run_uhd_trial() {
    local take="$1"
    shift
    python3 -IB xlab/video/replay.py --package "$pkg" --build out/movie-uhd \
        --out "out/$take" --same-session --sound --reboot "$@"
}
run_uhd_trial uhd-30 --uhd 29.97
run_uhd_trial uhd-25 --uhd 25 --play-delay-ms 1000
run_uhd_trial uhd-24 --uhd 24
run_uhd_trial uhd-2398 --uhd 23.98
run_uhd_trial uhd-back --return-fhd --shutter-delay-ms 2000
run_uhd_trial uhd-pair --uhd 29.97 --pair
run_uhd_trial uhd-120 --uhd 29.97 --limit 120 --grain 144
run_uhd_trial uhd-5 --uhd 29.97 --seconds 5 --limit 160 --grain 192 --settle-options
run_uhd_trial uhd-10 --uhd 29.97 --seconds 10
run_uhd_trial uhd-manual --uhd 29.97 --seconds 5 --manual --shutter-delay-ms 2000
run_uhd_trial uhd-5-30 --uhd 29.97 --seconds 5 --settle-options --shutter-delay-ms 2000
run_uhd_trial uhd-5-25 --uhd 25 --seconds 5 --settle-options --shutter-delay-ms 2000 --play-delay-ms 1000
run_uhd_trial uhd-5-24 --uhd 24 --seconds 5 --settle-options --shutter-delay-ms 2000
run_uhd_trial uhd-diagnostic --uhd 29.97 --policy dc --grain 3840 --shutter-delay-ms 1000
python3 -IB xlab/video/replay.py --package "$pkg" --build out/movie-uhd --out out/uhd-reject \
    --uhd 29.97 --reject-overflow --limit 160
python3 -IB xlab/video/playback.py --package "$pkg" --build out/movie-uhd \
    --movie out/uhd-30/DSCF0001.MOV --out out/uhd-pause --pause
python3 -IB tools/check_r23_video.py --uhd --signal out/uhd-30/DSCF0001.MOV
python3 -IB tools/check_playback.py --require-422 --require-audio out/uhd-30/DSCF0001.MOV
swiftc -O mac-emulator/check_movie.swift -o out/check-4k-movie
out/check-4k-movie 29.97 60 --size 3840x2160 --full-frame out/uhd-30/DSCF0001.MOV
```

- `--settle-options` 在第三页的每次 OK 前多停 2.5 个模拟秒。在 5 秒和 160 Mbps 组合去掉该参数，可复现停在菜单没有进入录像的反例。25P 去掉额外播放等待，可复现面板节奏异常。
- 比对 AVFoundation 输出的 `v210 full SHA-256` 与 FFmpeg 报告的 `planar_sha256`。Swift 输出中的 `v210 planar SHA-256` 用于局部样本。中心诊断片要在 `--full-frame` 后追加 `--dc-decoded-sha256` 和 FFmpeg 解码摘要。`--require-422` 的全画面检查会拒绝该片。
- `--reject-overflow` 的通过条件是明确拒绝且卡上没有 MOV。测试使用合成图案和音频，不访问实卡。4K 的实际传感器读出、卡速和硬件回放能力仍然未知。

下面的 23.98P 五秒片和 29.97P 十秒压力片用于复现失败，逐条执行。前两条命令应以失败退出，检查对应目录的 `failure.json` 和已导出的 MOV。保持同一文件，导入新虚拟卡再比较模拟处理速度。默认冷启动速度的失败仍需保留。`--record-budget` 只是独立对照。

```sh
run_uhd_trial uhd-2398-long --uhd 23.98 --seconds 5 --settle-options --shutter-delay-ms 2000
run_uhd_trial uhd-stress --uhd 29.97 --seconds 10 --grain 192 --limit 160
for take in uhd-2398-long uhd-stress; do
    python3 -IB xlab/video/playback.py --package "$pkg" --build out/movie-uhd \
        --movie "out/$take/DSCF0001.MOV" --out "out/$take-import"
    python3 -IB xlab/video/playback.py --package "$pkg" --build out/movie-uhd \
        --movie "out/$take/DSCF0001.MOV" --out "out/$take-record-budget" --record-budget
done
```

## R23 Video V1.2F 与 V1.2

先读[使用范围和失败样例](../docs/R23-PLAYBACK.md)。两份 ZIP 只能各自完整使用。构建前准备 2.12 DAT、RC1、LLVM 和 Python 的 Unicorn，输入位置与下方 V1.1 相同。保留原来的 `out/movie-arm` 构建。虚拟相机即时及冷启动回放另需 `pkg-config`、libavcodec、libavutil、ffmpeg、ffprobe。命令从源码根目录执行，所有输出须选择内置盘上的新路径。

```sh
base=input/r23/GFX50SII-2.12-R23-800T-RC1.zip
fhd=out/GFX50SII-212-R23-Video-V1.2F-1080.zip
wide=out/GFX50SII-212-R23-Video-V1.2-2656.zip
python3 -IB xlab/video/build.py --build out/movie-arm --out "$fhd" --fhd
python3 -IB xlab/video/build.py --build out/movie-arm --out "$wide" --playback
python3 -IB tools/check_card.py --video-fhd "$fhd"
python3 -IB tools/check_card.py --video-v1-2 "$wide"
.venv/bin/python -IB xlab/loader_check.py "$fhd" --against "$base"
.venv/bin/python -IB xlab/loader_check.py "$wide" --against "$base"
```

不选 `--fhd`、`--playback` 或 `--uhd` 时，构建工具继续生成 V1.1。首次准备模拟器可按下节构建 `out/movie-arm`。模型可在有上游缓存时附加 `--offline --source mac-emulator/build/reference`。下列 `--sound` 包含 `--playback` 模型，录制来自合成信号，解码像素由 Mac 上的 libavcodec 提供。不要把模拟器放进启动包。

```sh
model=out/movie-stereo
python3 -IB mac-emulator/build.py --sound --out "$model"
.venv/bin/python -IB xlab/video/replay.py --build "$model" --package "$fhd" \
  --out out/test-off --fhd --stock --same-session --sound --reboot
.venv/bin/python -IB xlab/video/replay.py --build "$model" --package "$fhd" \
  --out out/test-fhd --fhd --same-session --sound --reboot
.venv/bin/python -IB xlab/video/replay.py --build "$model" --package "$wide" \
  --out out/test-2656 --same-session --sound --reboot
.venv/bin/python -IB xlab/video/playback.py --build "$model" --package "$wide" \
  --movie out/test-2656/DSCF0001.MOV --out out/pause-2656 --pause
tools/check_playback.command --require-422 --require-audio \
  out/test-fhd/DSCF0001.MOV out/test-2656/DSCF0001.MOV
```

- `--same-session` 在同一次开机里按回放键。`--sound` 将 400 和 600 Hz 的测试波形及采样编号送到模拟麦克风输入。逐个比对 PCM 和播放器的串行输出。对合成信号，片头连续补零会使该项失败。片头偏移和剩余样本数保存在失败报告中。
- `--reboot` 将同一虚拟卡镜像作为唯一介质，启动另一进程。第二次播放后重新遍历 FAT 链，要求 DCIM 中的原文件名和内容摘要均未改变。对同次回放过的录制，还要比对解码图像、屏幕显示顺序及启用时的声音样本。原生读取和播放代码运行在 2.12 应用中，未模拟完整上电流程、实物 SD 信号、扬声器和硬件解码性能。
- 在 `--same-session --sound --reboot` 后再加 `--pair --seconds 5 --limit 160 --grain 240 --policy ex`，录两段独立短片。录完在原启动里播放最新一段，分别从同一份卡镜像冷启动选回前一段和最新一段。缩略图预读会同时遇到两个文件的封面，正片逐帧比对只允许命中选定的文件。任何一段缺少开头的测试音都会保留失败报告。
- 独立的 `playback.py` 将已知模拟 MOV 放进新建的虚拟卡，适合换包交叉读片。仅 `--pause` 检查暂停恢复，`--partial` 抓播放中画面。默认冷启动每个参考时钟允许执行一条指令。`--record-budget` 仅供定位问题，把虚拟 CPU 调到试录时的四倍预算。该结果单独记录。
- 压力复现时将 `--seconds 10 --limit 160 --policy ex --grain 240` 传给 `replay.py`，先只加 `--same-session --sound`，再单独冷读。用 `--shutter-delay-ms 50` 只移动模拟快门，不移动菜单及输入源。两秒的 2656 默认档也可另加该偏移作负例。切勿据此推测真人应在某个毫秒点按键。
- 结果在 `report.json`。单独的 `failure.json` 只用于诊断。不要用失败或半途截屏的报告证明全片通过。对比[汇总证据](../mac-emulator/examples/movie-r23-playback.json)时先核对模型版本、ZIP 和 MOV 摘要。

## R23 Video V1.1 的构建和回放

这是供机主在本机编译、核对的实验分支。先读[试录条件和已知限制](../docs/R23-VIDEO.md)。原来的 `pack.py` 默认仍拒绝超过 RC1 的记录池。V1.1 在固定原包和所有改动地址的内容都通过检查后，才允许有限增加。构建时不访问设备。

需要按[模拟器准备说明](../mac-emulator/README.md)在内置盘准备指定的 2.12 DAT、原 R23 RC1 ZIP 和已验证构建树。另需 Clang、LLD、LLVM 的 `llvm-nm` 和 `llvm-objcopy`、Python 3.9+、Unicorn、ffmpeg、ffprobe。下列命令在仓库根目录执行。已有 `out/movie-arm` 时跳过第一行。若目录不同，在构建和回放时均显式给出 `--build`。

```sh
python3 -IB mac-emulator/build.py --out out/movie-arm
pkg=out/GFX50SII-212-R23-Video-V1.1.zip
base=input/r23/GFX50SII-2.12-R23-800T-RC1.zip
python3 -IB xlab/video/build.py --out "$pkg"
.venv/bin/python -IB xlab/loader_check.py "$pkg" --against "$base"
python3 -IB tools/check_card.py --video-v1-1 "$pkg"
.venv/bin/python -IB -m unittest discover -s xlab/tests -v
```

工具链差异可能改变链接结果。验包工具核对本轮交付版本的全部字节。只要摘要不同，之前的回放记录就不能直接用于该构建。勿修改原包的校验规则来消除差异。

### 核对原生菜单

V1.1 的录像程序与 V1 逐字节相同。主页面、展开选项和末行提示分别使用不同文字。编译时同时输出 `code_sha256`、`menu_sha256`。原版 RC1 验包不加参数，旧 Video V1 使用 `--video-v1`，V1.1 使用 `--video-v1-1`。

[菜单复查工具](video/check_menu.py)读取[核对过的截图摘要及按键](../mac-emulator/examples/movie-r23-menu.json)，依次从 ZIP 冷启动，保存原图与报告。它会检查展开列表每行的文字区域是否可见，再比较整张截图摘要。运行时请保留足够内置盘空间。只查一个画面可加 `--case bitrate`、`--case duration` 或 `--case detail-120`。下方第二条命令只回读存档。

```sh
python3 -IB xlab/video/check_menu.py --package "$pkg" --out out/v11-menu
python3 -IB xlab/video/check_menu.py --package "$pkg" --out out/v11-menu --existing
```

### 从同一 ZIP 驱动机身应用

回放使用未占用的输出目录，每次启动都从 ZIP 提取记录。加载器另由上面的 Unicorn 检查。保留 `screen.png`、`report.json` 和 MOV，退出时清除临时镜像。模拟板仍需选择合成 4:2:2 输入、宽度和计时模型。传给模拟板的运行时改动表为空，回放还会核对没有动态写入、主机编码命令或旧码流通道回执。

```sh
python3 -IB xlab/emu.py --package "$pkg" --dat input/GXUP0005.DAT --build out/movie-arm --scene movie-menu --keys '....dddddddddddddddd.......' --out out/v11-start
python3 -IB xlab/video/replay.py --package "$pkg" --out out/v11-off --stock --pair
python3 -IB xlab/video/replay.py --package "$pkg" --out out/v11-pair --pair
python3 -IB xlab/video/replay.py --package "$pkg" --out out/v11-mid --limit 120 --seconds 5 --grain 144
python3 -IB xlab/video/replay.py --package "$pkg" --out out/v11-long --limit 160 --seconds 10 --policy ex --grain 240
python3 -IB xlab/video/replay.py --package "$pkg" --out out/v11-manual --seconds 5 --manual --grain 240
python3 -IB xlab/video/replay.py --package "$pkg" --out out/v11-center --limit 120 --policy dc --grain 240 --pair
python3 -IB xlab/video/replay.py --package "$pkg" --out out/v11-dc --limit 160 --policy dc --grain 240
python3 -IB xlab/video/replay.py --package "$pkg" --out out/v11-overflow --reject-overflow
python3 -IB xlab/video/replay.py --package "$pkg" --out out/v11-recover --recover-overflow
python3 -IB tools/check_r23_video.py --signal --limit 160 out/v11-long/DSCF0001.MOV
python3 -IB tools/check_r23_video.py --first-trial --signal out/v11-off/DSCF0001.MOV out/v11-pair/DSCF0001.MOV
```

命令行 `--policy auto`、`ex`、`dc` 对应「自动」「全画面」「仅中心」。报告中的 `EX` 表示全画面，`DC160` 等表示中心预览及其边长。

用相同按键比较原版与 V1.1 的胶片选项时，`xlab/emu.py --flat` 固定预览背景，排除移动白线。省略此项时保留默认动态彩条。场景可换为 `movie-film` 或 `halo`。

```sh
python3 -IB xlab/emu.py --dat input/GXUP0005.DAT --build out/movie-arm --package "$base" --flat --scene film --out out/v11-old-film
python3 -IB xlab/emu.py --dat input/GXUP0005.DAT --build out/movie-arm --package "$pkg" --flat --scene film --out out/v11-new-film
cmp out/v11-old-film/screen.png out/v11-new-film/screen.png
```

### 第二个解码器

在 Mac 上用 AVFoundation 读取 v210，并逐帧核对时间戳、音频、时间码和精确跳转。EX 同时检查合成色块，完整解码摘要应与回放报告中的 `planar_sha256` 一致。DC 预览的外围已经改变，必须提供从 FFmpeg 取得的整幅解码摘要。两端一致只说明两种解码结果一致。第二段的时间码起点等于第一段帧数，可在 `--full-frame` 前加 `--first-label 60`。超限恢复用例的 `DSCF0002.MOV` 在前一次失败后从 1 开始，使用 `--first-label 1`，并从 `out/v11-recover/report.json` 取第一个且唯一的解码摘要。

```sh
swiftc -O mac-emulator/check_movie.swift -o out/check-v11
out/check-v11 29.97 60 --size 2656x1494 --full-frame out/v11-pair/DSCF0001.MOV
digest=$(python3 -IB -c 'import json; print(json.load(open("out/v11-dc/report.json"))["recordings"][0]["planar_sha256"])')
out/check-v11 29.97 60 --size 2656x1494 --full-frame --dc-decoded-sha256 "$digest" out/v11-dc/DSCF0001.MOV
```

[V1.1 模拟结果](../mac-emulator/examples/movie-r23-menu.json) · [旧 V1 记录](../mac-emulator/examples/movie-r23-video.json) · [现场试录和回退](../docs/R23-VIDEO.md)
