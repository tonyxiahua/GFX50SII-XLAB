# GFX50S II 2.12 · Mali-V61 硬件视频源码（`V1.2F-HW24`）

本目录包含 GFX50S II 2.12 真机已验证的 Mali-V61 硬件视频解锁源码与确定性打包脚本。详细硬件原理、芯片物理边界与真机实测数据见 [docs/R23-HW-VIDEO.md](../../docs/R23-HW-VIDEO.md)。

## 文件结构

- [hooks.S](hooks.S)：ARMv7 汇编钩子（Mali-V61 编码/码率/RC3/原生 All-Intra、XP4 14-bit `F-Log`/`HLG` `0x021a3b08`、Row 28 50P 与 Row 28C 59.94P 传感器时序、`0x02389a18` VOB `Y=4, H=4` 修正、4:3/3:2 Open Gate 几何与帧池、主屏/EVF/顶置肩屏 `DOTLCD` 帧率同步）。
- [session.c](session.c)：5 行正交菜单状态映射、防呆安全限幅、`Slot 8` SPI 寄存器动态更新（全程保持 `r16=0x0c` 12 行顶部 OB）、8 槽帧池切换与 `hw24_mov_parse` 原生 H.265 机内硬解回放修复。
- [menu.S](menu.S)：视频设置第 3/3 页 5 行独立菜单参数分发（`0x7f5..0x7f9`，保留 R23 原有 `0x7f4` 800T 光晕开关）。
- [build.py](build.py)：基于本地 R23 RC1 与原厂 2.12 DAT 的确定性打包脚本。

## 构建与校验

需自备本地原厂 `input/GXUP0005.DAT`、基线 `input/r23/GFX50SII-2.12-R23-800T-RC1.zip`、LLVM/LLD（`clang`、`ld.lld`、`llvm-objcopy`、`llvm-nm`）与已构建的模拟器目录：

```sh
PATH="/opt/homebrew/opt/lld/bin:/opt/homebrew/opt/llvm/bin:$PATH" \
  python3 -IB xlab/hw_video/build.py --out out/hw24/GFX50SII-212-R23-HW24.zip
.venv/bin/python -IB xlab/loader_check.py out/hw24/GFX50SII-212-R23-HW24.zip
```

预期输出摘要（两次重建逐字节一致）：

- ZIP SHA-256：`cb5cbbb49d1f7017823c785dfeccc68e2698456447c89d7843f23f8ab08ec3a3`
- 记录数：`887`，记录池：`318,736 / 337,756` 字节，LZ4 压缩块：`183,948 / 197,028` 字节
- 代码：`3,404` 字节，菜单逻辑：`168` 字节
