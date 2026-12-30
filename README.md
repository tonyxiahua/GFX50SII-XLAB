# GFX50S II XLAB · Mali-V61 真机硬件视频套件 & 800T 固件扩展

**面向 Fujifilm GFX50S II（原厂固件 2.12）的深度逆向与实机验证固件扩展**

在完整保留 R23（22 种胶片模拟、CineStill 800T 红色光晕与取景辅助）的基础上，我们直接反汇编并解锁了 GFX50S II 机身内置的 **ARM Mali-V61 硬件编解码器**、**X-Processor 4 14-bit 硬件 ISP 曲线**、**IMX161 中画幅传感器 50P / 59.94P 物理读出** 与 **4:3 / 3:2 满幅 Open Gate 管线**——全部功能不限时长、无需外挂软件编码、静态拍照 100% 保持原厂无影响，并已全部通过 **GFX50S II 实体机身实拍与机内原生回放验收（`DSCF9556–9627.MOV`）**。

> **免责与合规声明**：本项目为非官方技术研究与源码仓，不包含任何原厂固件文件（`GXUP0005.DAT`）、引导包（`FFINIT.BIN` / `FFBOOT.BIN` / `FFMOD.CFG`）或测试视频原片。使用自构建固件存在风险，请先备份数据并阅读 [安装与风险](docs/INSTALL.md) 及 [来源与许可](NOTICE.md)。

---

## 一、实机菜单与参数总览（`V1.2F-HW24`）

切至 **MOVIE → 视频设置 → 第 3/3 页**，提供 **5 行完全独立、直觉排序的原生中文/英文菜单**，内置组合防呆保护，零裁切原生渲染：

![GFX50S II R23 Hardware Video V1.2F-HW24 实机 5 行菜单与参数总览](docs/images/hw24-menu-overview.png)

| 行号 | 菜单项 | 可选档位（全部已通过 GFX50S II 实体机实拍与机内回放验收） | 核心工程说明 |
| :---: | --- | --- | --- |
| **01** | **视频编码** | `H.264 (原厂 8-bit)` ｜ **`H.265 10-bit (Main 10)`** | 解锁 Mali-V61 10-bit HEVC 硬编，**同步解禁机内原生 10-bit 硬解回放** |
| **02** | **视频码率** | `50M` ｜ `100M` ｜ `150M` ｜ `200M` ｜ **`200M 全帧内 (GOP=1)`** | 原生码率表扩展 + `RC_MODE=3` + 双编码全帧内（H.265 实测 179M / H.264 实测 164M） |
| **03** | **帧率格式** | `原厂帧率 (24/25/30P)` ｜ **`50P`** ｜ **`59.94P (1080p 60P)`** | 突破原厂 30P 封锁；50P 支持 16:9 与 4:3 Open Gate；59.94P 零紫红/零底边重复 |
| **04** | **画幅比例** | `16:9 (1920×1080)` ｜ **`4:3 满幅 Open Gate (1920×1440)`** ｜ `3:2 中画幅 (1920×1280)` | 充分利用 44×33mm 中画幅传感器全高，帧池重排 + 机内原生回放适配 |
| **05** | **色彩曲线** | `胶片模拟 (22 种)` ｜ **`F-Log (真 14-bit XP4 硬件曲线)`** ｜ **`HLG (BT.2020 硬件曲线)`** | 直接切换 NOR 出厂标定 14-bit ISP Gamma/3D LUT，仅视频档生效、拍照 100% 隔离 |

### 取景 OSD 与顶置肩屏（Sub-LCD）实时同步

挂钩 `DOTLCD` 与实时取景 OSD 分发器（`0x020d7cd0..0x020d8970`、`0x0382e250`），切换 **50P** 或 **59.94P** 后主屏、EVF 与顶置肩屏即时同步显示 `[FHD 50]` / `[FHD 59.94]` 与对应码率：

![实时取景 HUD 与顶置肩屏 50P / 59.94P 同步展示](docs/images/hw24-liveview-hud.png)

---

## 二、我们的核心开发内容与硬件架构

![GFX50S II X-Processor 4 与 Mali-V61 硬件管线、规格提升及实锤物理边界](docs/images/hw24-pipeline.svg)

从最初的模拟器探索转向 **原厂 2.12 固件全链路深度反汇编** 后，我们逐项攻克并实机打通了以下 **6 项核心底层技术**：

1. **解锁 ARM Mali-V61 `H.265 10-bit (Main 10)` 硬编与机内原生硬解回放**
   - 打通 `0x02335880` 编码器选型与 10-bit `Y0L2` 管线，使实拍画面从原厂 8-bit（256 级）跃升至真 **10-bit（实测 1,024/1,024 全色阶）**；
   - 解除 `0x011acbb4` / `0x03f0b678` / `0x040b4484` 机内回放限制，录完无需导电脑，**10-bit H.265 与 4:3/3:2 满幅素材均可在相机屏幕直接回看**。
2. **原生 `200M` 高码率与双编码真 `All-Intra (GOP=1)` 全帧内录制**
   - 同步挂钩 `0x0233f450` / `0x0233f5c0` / `0x0233f44c`（`RC_MODE=3`）与 `0x023410d8` / `0x0233f73c` / `0x023161d0`（`P_FRAMES=0`、MakerNote 同步），在 H.265 10-bit 与 H.264 8-bit 两条路径均实现逐帧独立 I 帧 / IDR 帧录制。
3. **激活真 14-bit XP4 硬件 `F-Log` 与 `HLG (BT.2020)` ISP 曲线**
   - 挖掘出 GFX50S II NOR 闪存内出厂完好保留的 **F-Log 14-bit Gamma 表（`#9/#10`）+ 3D LUT** 及 **HLG 14-bit Gamma + BT.2020 矩阵**；
   - 在全机唯一实时取景/录像 ISP 曲线入口 `0x021a3b08` 精准注入，直接改写 460–542 字节 XP4 硬件寄存器表，完全绕开 SD 卡保存限制，同时严格判断物理拨杆状态（**拍照模式强制归零，100% 不影响静态拍摄**），并同步写入 HLG `bt2020 / arib-std-b67` VUI 与 MOV `colr` 元数据。
4. **突破传感器 30P 封锁：打通真物理 `50.000P`（支持 4:3 Open Gate）与 `59.94P (60P)`**
   - 启用 IMX161 传感器 `Row 28`（满幅 50.000P）与定制 `Slot 8 / Row 28C`（740 行窗口 59.94P）读出，配合 `0x024f3254` 上游 `VMAX` 与非丢帧时间码修正；
   - 通过 `0x02389a18`（`hw_vob_epilogue`）将 59.94P 三路硬件光学黑电平（VOB）窗口精准移至 **`Y=4, H=4`（第 4–7 行）** 并保留 `Slot 8 reg 0x0016 = 0x0c`（12 行真实顶部 OB 行），彻底根治 60P 偶发紫红偏色、亮天顶边爆绿与底边行重复三大顽疾。
5. **中画幅 `4:3 (1920×1440)` Open Gate 与 `3:2 (1920×1280)` 满幅内录**
   - 重建 `8` 槽位输入/输出帧池表与行距对齐参数，注册 Open Gate 机内解码表面与缩放步幅，实拍 **4:3 Open Gate 10-bit H.265 50P（100M）** 与 **4:3 All-Intra（179M）** 全部稳定通过。
6. **实锤 GFX50S II 芯片物理边界（告别盲目试错）**
   - 通过反汇编 XP4 `RESZ`（`0x012e30b0`）、`MOVDC`、HDMI 2.0 TX（`0xFFF7B000`）与闪存全部 4 套 Mali-V61 微码（`0x02c60000..0x02d40000`），给出确定性硬件定论：
     - **机内分辨率**：本仓库的 `V1.2F-HW24` 最高 `1920×1440`。单路 `MOVDC` 的宽度寄存器只有 11-bit（`≤ 2048px`），但后续试验版（`HW25` 起，源码尚未放进本仓库）用 `MOVDC0 + MOVDC1` 各写半幅再拼接，已在真机录成 **2.7K：`2688×1512` 与 `2688×1120`**，29.97P（见 [硬件视频指南](docs/R23-HW-VIDEO.md) 第三节）。24 帧以上没有真 4K：传感器视频读出最宽约 `2752` 列；
     - **机内色度上限 = `10-bit 4:2:0`**：Mali-V61 `HEVCENC` 微码明确声明仅支持 `Main / Main 10 4:2:0`，真 **10-bit 4:2:2** 需走机身原生 **HDMI 2.0 洁净输出**（XP4 私有 `0x080402`）接外录机；
     - **H.264 仅支持 `8-bit`**：Mali-V61 `H264ENC` 硬件不支持 10-bit，10-bit 内录须使用 H.265 Main 10。

---

## 三、GFX50S II 实体机实拍验收摘要（`DSCF9556–9627`）

以下均为 **真实 GFX50S II 机身写入实体 SD 卡、实拍并机内回放 + 电脑 FFmpeg 全帧零错误校验** 的代表样本（完整记录见 [docs/R23-HW-VIDEO.md](docs/R23-HW-VIDEO.md)）：

| 实机样本 | 编码与色深 | 分辨率与帧率 | 实测码率 / 帧结构 | 色彩曲线与画质体检 | 机内回放 |
| --- | --- | --- | --- | --- | :---: |
| `DSCF9626.MOV` | **H.265 10-bit** | `1920×1080` **59.94P** | `80.46 Mbps` (12s / 720f) | **真 14-bit F-Log**，亮天顶边零紫红/零爆绿，`U=0.500/V=0.500` | 通过 |
| `DSCF9627.MOV` | H.264 8-bit | `1920×1080` **59.94P** | `100.57 Mbps` (22s / 1,320f) | 胶片模拟，0 重复帧，0.000s 音画漂移，`Y_min=0.000` | 通过 |
| `DSCF9618.MOV` | **H.265 10-bit** | **`1920×1440` (4:3) 50.000P** | `100.29 Mbps` (15s / 750f) | 满幅 Open Gate，实测 **1,024/1,024 真 10-bit 色阶** | 通过 |
| `DSCF9619.MOV` | **H.265 10-bit** | **`1920×1440` (4:3) 29.97P** | **`178.98 Mbps` All-Intra** | 逐帧独立 `pict_type=I`，无紫边、0 错误 | 通过 |
| `DSCF9617.MOV` | **H.265 10-bit** | `1920×1080` 29.97P | **`141.53 Mbps` All-Intra** | 逐帧独立 `pict_type=I`，18s / 540f 稳定保存 | 通过 |
| `DSCF9623.MOV` | H.264 8-bit | `1920×1080` 29.97P | **`164.44 Mbps` All-Intra** | **真 HLG (`bt2020/arib-std-b67`)**，逐帧 IDR | 通过 |
| `DSCF9620–9621` | **H.265 10-bit** | `1080p` & `4:3 1440` | `150M` 档（34s / 8s） | **真 14-bit F-Log** 扁平宽容度灰片，0 错误 | 通过 |

---

## 四、保留的 R23 基础能力（拍照与取景 100% 继承）

- **22 种胶片模拟**：完整保留原厂 19 种，并增加 `REALA ACE`、`FORTE CHROME` 与 `CineStill 800T`（独立槽位，不占用原厂胶片模拟）。
- **800T 红色光晕（Halation）**：选中 CineStill 800T 后，可在「拍摄设置 → 第 2 页 → 800T 红色光晕」选择关 / 弱 / 中 / 强（开机默认关，作用于 L 4:3 8256×6192 JPEG）。
- **四项取景辅助**：在「设置 → 屏幕设置」末页提供 OSD 叠加、构图辅助线、宽幅遮幅与透明 HUD。

---

## 五、源码结构、构建与单元测试

核心硬件视频源码全部沉淀在 [`xlab/hw_video/`](xlab/hw_video/README.md)，零本机路径硬编码，支持确定性逐字节重建（需自备原厂 2.12 `GXUP0005.DAT` 与 R23 RC1 基础包，并安装 LLVM `clang` / `ld.lld` / `llvm-objcopy`）：

```sh
# 1. 从源码构建 V1.2F-HW24 试机包（输出 ZIP 与本地 SD 实机包逐字节 SHA-256 一致）
.venv/bin/python -IB xlab/hw_video/build.py \
  --base input/r23/GFX50SII-2.12-R23-800T-RC1.zip \
  --dat  input/GXUP0005.DAT \
  --out  out/hw24/GFX50SII-212-R23-HW24.zip

# 2. 运行全套单元测试（覆盖 ARM 汇编/C 编译、钩子对齐、无路径泄漏、打包器与视频校验，共 301+ 项）
.venv/bin/python -IB -m unittest discover -s xlab/tests -v
```

核心文件导航：
- **硬件视频源码**：[`xlab/hw_video/hooks.S`](xlab/hw_video/hooks.S) · [`session.c`](xlab/hw_video/session.c) · [`menu.S`](xlab/hw_video/menu.S) · [`build.py`](xlab/hw_video/build.py) · [`xlab/hw_video/README.md`](xlab/hw_video/README.md)
- **详细文档与记录**：[硬件视频指南与真机 UAT 全表](docs/R23-HW-VIDEO.md) · [项目完整交接记录](PROJECT_HANDOFF.md) · [安装与风险](docs/INSTALL.md) · [来源与许可](NOTICE.md)
- **单元测试与工具**：[`xlab/tests/test_hw_video.py`](xlab/tests/test_hw_video.py) · [`xlab/pack.py`](xlab/pack.py) · [`xlab/loader_check.py`](xlab/loader_check.py) · [`tools/check_card.py`](tools/check_card.py)

---

## 六、历史开发阶段归档索引

<details>
<summary>展开查看早期阶段记录（Mac 全机模拟器、主机/ARM 软件 10-bit 4:2:2 与 R23 RC1 资料）</summary>

在转向原厂 Mali-V61 真机硬件视频管线之前，项目经历了完整的 Mac 四核 XP4 模拟器搭建与软件 4:2:2 编解码探索阶段（以下仅限 Mac 模拟器验证，不代表真机硬件能力）：

- **R23 Video V1.4（模拟器 60P 4:2:2）**：[60P 指南](docs/R23-60P.md) · [逐片记录](mac-emulator/examples/movie-r23-sixty.json)
- **R23 Video V1.3（模拟器 UHD 4K 4:2:2）**：[4K 指南](docs/R23-UHD.md) · [逐片记录](mac-emulator/examples/movie-r23-uhd.json)
- **R23 Video V1.2F / V1.2（模拟器 1080 / 2656 回放）**：[回放指南](docs/R23-PLAYBACK.md) · [逐片记录](mac-emulator/examples/movie-r23-playback.json)
- **Mac 模拟器与早期开发日记**：[Mac 模拟器指南](mac-emulator/README.md) · [从首帧全绿到逐行验收 4:2:2](docs/VIDEO-DEVELOPMENT.md) · [早期录像故障与规格研究](docs/MOVIE.md) · [4:2:0 规格上限研究](docs/MOVIE-LIMITS.md)
- **R23 RC1 光晕与发布资料**：[R23 变更与实测](r23/CHANGELOG.md) · [测试范围](docs/TESTING.md) · [R23 发布说明](RELEASE.md)

</details>
