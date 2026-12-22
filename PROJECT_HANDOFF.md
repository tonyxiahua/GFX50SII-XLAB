# GFX50S II XLAB 固件 · 项目交接

## 概述

在 R23 RC1（原厂 2.12，800T 红色光晕）基础上继续做 XLAB 版固件。原来生成 R19 到 R23 的完整工作目录、原厂 DAT 和旧包都已不在（机主 2026-12-20 确认），所以以 R23 试机 ZIP 为底，用 `xlab/pack.py` 拆包、改记录、重新打包。

规则：只在电脑和模拟器上开发、验证。不写存储卡，不接真机。真机试拍由机主自己做。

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
- 2026-12-20 至 12-21：机主提出过视频目标（17:9、提高码率、Open Gate、4K、60fps、4K HDMI 输出、2.7K 30p、1080p 60fps）。结论：没有任何一项拿到可行的证据。原厂规格是 Full HD 1920×1080，29.97p / 25p / 24p / 23.98p，50 Mbps，MOV / H.264；同一块传感器的其他相机最高做到 2.7K 30p（哈苏 X1D II 50C）和 1080 60i（宾得 645Z），没有 4K 先例（公开资料推断）。这部分调查已停止，不再继续，细节不保留在仓库里。
- 2026-12-21：模拟器开到取景约 6 秒实际时间，`--save-snapshot` / `--load-snapshot` 可用，恢复后按 MENU 的画面摘要与参考一致（模拟器证据）。模拟器进不了视频模式。
- 2026-12-21：`xlab/` 三个工具、测试和本交接文档提交到仓库。

## 当前任务 · 2026-12-21 再次接手

机主最新要求是重新探索视频，覆盖上面“调查已停止”的决定。基于 `xlab-tools` 分支 `4f19b1f`，本轮仅改模拟器、启动器、测试和说明。只用本地数据，不接机身，不写实体卡。原厂 DAT 和 R23 ZIP 均未修改。

- 已定位模拟器拨杆 `GPIO 7.5`，低为 MOVIE。旧构建停止在通道 4 音频 DMA。补充虚拟静音模型后，原厂 2.12 与 R23 都能进入视频取景、视频设置和帧率列表。两个菜单的截图分别完全一致。
- 原厂四档 FHD 逐一复核，29.97p、25p、24p、23.98p 都能切换并回到对应取景。时序字的变化与标称档位吻合，见 [视频实验](docs/MOVIE.md)。模拟器里能选 R23 的 800T 并回到显示 8T 的视频取景，尚未验证颜色或光晕进入视频。
- 本机保留旧 `mac-emulator/build`，新版使用 `--build out/movie-build`。[复跑命令](mac-emulator/README.md#视频模式)。证据在 `runs/stock-movie*`、`runs/r23-movie*`、`runs/movie-regression-*`。只保留截图与报告，不发布中间镜像。旧版快照与不同外设配置不能混用。
- `movie-probe` 先打开虚拟“无镜头拍摄”，再进入视频全按快门。仅此场景开启 XP4 队列应答，禁用预制码流。原厂与 R23 各收到 11 条请求，含 4 条 SET_OPTION 和 GO，均为零输入图像帧。原厂延长观察仍为零。证据在 `runs/movie-final-probe*/` 和 [运行摘要](mac-emulator/examples/movie-checks.json)。下一步查首帧提交条件（3003 后还没看到 3001）。
- 尚无可验收的 MOV。不要把菜单项、HDMI 图标、模拟时钟或上游预置编码尺寸当成实机能力。2.7K、4K、60p、Open Gate、17:9、高码率和 4K HDMI 均无新增可行性证据。

## 此前的照片开发方向（保留待办）

只在 R23 已经在真机上跑通的接入位置上加功能，不碰视频录制、传感器和 HDMI。胶片模拟保持 R23 现状，不改名。

按顺序做：

1. 取景辅助：更多构图线和遮幅比例（6×7、6×17、1∶1、4∶5）。只画在取景画面上，不影响照片，风险最低，先做。
2. `FFMOD.CFG` 增加开机默认值：默认光晕档位、默认构图线。
3. 800T 光晕可调：颜色、半径、触发亮度。
4. 新的成像效果：颗粒、柔光扩散、暗角、白边、日期印记。原理同光晕，但保存用时只能真机试拍。

每个功能的流程：改记录，`xlab/pack.py` 打包，`xlab/loader_check.py` 通过，`xlab/emu.py` 看画面，再由机主决定是否上真机。改过的包至今没有上过真机。

## TODO

1. 视频方向先核对 1080p 录像启动、帧描述和编码参数，再考虑其他规格。照片方向仍可从构图线和遮幅开始（`0x88c400` 一带是菜单文字）。
2. 查 `FFINIT.BIN`：它怎么读 `FFBOOT.BIN`、长度能否加大、CRC 怎么校验。目前没有读过。
3. 首页和发布说明里的下载链接还指向 `GrauArchive/GFX50SII-800T`。

## 证据入口

- `python3 -IB xlab/tests/test_movie.py`（无需固件，只测脚本与报告）
- `python3 -IB xlab/pack.py verify input/r23/GFX50SII-2.12-R23-800T-RC1.zip`
- `python3 -IB xlab/tests/test_pack.py`
- `python3 -IB r23/tests/test_update.py`
- `.venv/bin/python -IB xlab/tests/test_loader.py`
- `runs/emu-demo-film/screen.png`（测试包截图）
