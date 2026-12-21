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
