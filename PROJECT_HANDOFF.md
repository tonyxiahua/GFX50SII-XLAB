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

## 开发方向（2026-12-21 定）

只在 R23 已经在真机上跑通的接入位置上加功能，不碰视频录制、传感器和 HDMI。胶片模拟保持 R23 现状，不改名。

按顺序做：

1. 取景辅助：更多构图线和遮幅比例（6×7、6×17、1∶1、4∶5）。只画在取景画面上，不影响照片，风险最低，先做。
2. `FFMOD.CFG` 增加开机默认值：默认光晕档位、默认构图线。
3. 800T 光晕可调：颜色、半径、触发亮度。
4. 新的成像效果：颗粒、柔光扩散、暗角、白边、日期印记。原理同光晕，但保存用时只能真机试拍。

每个功能的流程：改记录，`xlab/pack.py` 打包，`xlab/loader_check.py` 通过，`xlab/emu.py` 看画面，再由机主决定是否上真机。改过的包至今没有上过真机。

## TODO

1. 做开发方向第 1 项。先读 R23 里画构图线和遮幅的记录（`0x88c400` 一带是它们的菜单文字），弄清线条数据的格式。
2. 查 `FFINIT.BIN`：它怎么读 `FFBOOT.BIN`、长度能否加大、CRC 怎么校验。目前没有读过。
3. 首页和发布说明里的下载链接还指向 `GrauArchive/GFX50SII-800T`。

## 证据入口

- `python3 -IB xlab/pack.py verify input/r23/GFX50SII-2.12-R23-800T-RC1.zip`
- `python3 -IB xlab/tests/test_pack.py`
- `python3 -IB r23/tests/test_update.py`
- `.venv/bin/python -IB xlab/tests/test_loader.py`
- `runs/emu-demo-film/screen.png`（测试包截图）
