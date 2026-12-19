# matisse 无线局域网与蓝牙移植交接

2026-11-13。当前完成硬件清点、AP 侧只读诊断入口和蓝牙协议基础；
尚未证明无线子系统上电、固件启动、扫描、联网或配对。仓库名仍为
`ios-sweet`，本次实机目标是 **matisse / MT6983**，不能按旧 SM7150
或 MT6768 的寄存器、固件和传输协议启动。

## 2611 实测：PMIF 空闲沉降中止，2612 补丁待重编

2611（源码 `fea6b67`，patch0227）已实测并恢复完整 64 MiB `boot_a`（手动 fastboot
83.25 s），独立 Recovery 读回 67,108,864 B 的 SHA256 与备份
`c4b70dafb0b8a69ce59f6a246c7bab5412827c80306dde6113cc483b9ec707d8` 一致，
保存结果复核 25/25 项通过（`review2611-results.json` SHA256
`0744a051260ce0c9eb9c5b75af0d45111d88dd7339db49597bb507c52e446934`）。

本次产生 80 条新标记（build `0x2611`，31 条 bring-up 标记），前 9 次只读成功
（`1c001e04=0x12`、`1f34=0xde0001fd`、`1f38=0xde0001fc`、SID4 `0x0b=0x63`、
`1bcd=0x0`、`1f2c=0xc`、`1bd1=0x0`、`1d07=0x0`、`1b3f=0x4`），随后在步骤 2
以 `result=-7`（协议错）、`failed_address=0x1c0158a8`、`last_pmif_status=0x28441`
提前中止，未执行任何 PMIC 目标写入，也未进入步骤 10/11 或映射 CONN 页面；
全部 7 个 AP 映射正常释放。

原因：`0x28441` 表明 PMIF FSM 已回到空闲态（`bits[3:1]=0`），但 `s_busy`（bit 17，
`0x20000`）尚未完全回落，旧 `pmif_wait()` 把该过渡态当成协议错误立即退出。
`0228-matisse-pmif-idle-settling.patch` 与 `xnu/wireless/mt6983_conninfra_bringup.c`
改为在原有 256 次轮询与截止时间预算内继续等待 `healthy_idle()`，错误/禁用位
仍立即中止。对应单元测试全部通过（含 settling=3 通过与 settling=256 超时用例）。
因本机磁盘空间耗尽，2612 本地 CLT 构建中途中断，尚未产出 2612 内核/镜像，
也未执行 2612 实机测试；清理本地空间后需重新编译 2612 并实测步骤 10/11。

## 2610 实测：电源域上电，2611 修正可读性检查

2610 已实测并恢复完整 64 MiB `boot_a`，独立读回 SHA256 与备份一致。
三次 PMIC 目标写入均回读匹配，两路 MON 从 `00` 变为 `03`；这表示
控制/监测寄存器发生变化，不等于测量了电压。两组全局电源 ACK 均到位，
PWR 达到 `0xc000000d`，pinmux、保护解除命令和 AP2CONN HCLK 已执行。

本次在步骤10超时：`0x10001c9c = 0xfe00fffe` 的 bit1 仍为1。原厂
`BUS_PROT_IGN` 不等待这个 clear ACK，可读性检查仅要求 RX bit0 和
TX bit12 清零。2610 额外等待 bit1/另一保护位，是移植代码过严的检查。
patch0227 改回原厂条件，保留其他位的原始记录，并用模拟故障回归验证；
2611 本地构建中。2610 未访问 CONN 页面，没有时钟检测或 IP 版本结果。

## 2610 公共域上电实现

新增 `mt6983_conninfra_bringup.{c,h}`、`sweet_conninfra_bringup.c` 和
patch0226；用 `sweetconnboot=1` 单次启动。按固定原厂路径启用 SID4
VRFIO18/VCN13、设置接口 pinmux，等待 MT6983 genpd 的两组全局 ACK，
依次解除保护并切换 AP2CONN HCLK，最后触发新时钟检测并读取 IP 版本。
仅三个 PMIC 目标写：`1f2c=0b`、`1bcd=01`、`1d07=01`；VCN13 选择值
保持现场 `04`。原厂 MFD 的 SWCID 地址为 `0x0b`，只记录读值。

入口先检查平台、冲突客户端和十个 PMIF 配置值；CONN 页面在公共域
上电和保护状态检查完成后才映射。超时/失败停止并保留最后步骤，
由设备复位结束实验。事件493..505覆盖步骤、写前/写后、回读和终态。
离线模拟正常共155条启动记录，时钟检测四次共164条，不超170条容量。
本地 CLT 完整内核构建通过，安装文件与最终链接文件相同；真实 Mach-O
指令确认构建号 `0x2610` 及调用链。镜像 SHA256 为
`1044ed762b7eb5afaebda6709dcb544bbd46ef1afa9b9f979d7a7c50150f1d2c`。
本候选尚不加载固件，也不代表 WLAN 扫描、联网或蓝牙配对已可用。

## 已核实硬件

证据为 Recovery 现场 FDT，SHA256
`a8ce3472ca39dfc128c8ad3f83c100806ba71578f7f275c422cda72c5f2df71b`。
原始 FDT、报告和固件只放忽略目录
`research/matisse/20261113-wireless/`，不提交设备转储。
本次清点没有打开无线字符设备、加载模块或读写无线 MMIO。

| 项目 | 现场声明 |
| --- | --- |
| Wi-Fi | `mediatek,wifi`，AP MMIO `0x18000000 + 0x700000` |
| Wi-Fi 中断 | SPI 554 / 569，即 GIC INTID 586 / 601 |
| BT | `mediatek,bt`，BGF / Conninfra 内部控制器 |
| BT 中断 | SPI 555 / 570 / 556，即 INTID 587 / 602 / 588 |
| BTIF | `0x1100c000 + 0x100`；APDMA TX `0x11301400 + 0x80`、RX `0x11301480 + 0x80` |
| BTIF 中断 | SPI 234 / 226 / 227，即 INTID 266 / 258 / 259 |
| BTIF 时钟 | `btifc`、`apdmac`，提供者 `syscon@11036000`，索引 10 / 33 |
| 固件 flavor | Wi-Fi 和 BT 的 `flavor_bin` 都是字符串 `_t` |

现场保留区必须在 XNU 的内存分配及 DMA 映射计划中排除，不能因为
Android 声明了 `no-map` 就假定 XNU 已采用相同边界：

| 用途 | 地址与大小 | 半开区间 |
| --- | --- | --- |
| Conninfra 总保留区 | `0x8f800000 + 0x800000`，8 MiB | `[0x8f800000, 0x90000000)` |
| Conninfra `emi-addr/size` | `0x8f800000 + 0x7e0000` | `[0x8f800000, 0x8ffe0000)` |
| SCP 共享区 | `0x8ffe0000 + 0x20000` | `[0x8ffe0000, 0x90000000)` |
| Wi-Fi 专用 DMA 池 | `0xbe000000 + 0x1400000`，20 MiB | `[0xbe000000, 0xbf400000)` |
| GPS EMI（相邻但独立） | `0x7fc00000 + 0x100000` | `[0x7fc00000, 0x7fd00000)` |

Wi-Fi 的 `memory-region` 实际指向上述 20 MiB DMA 池；Wi-Fi 自身
`emi-addr=0` 并不表示物理地址为零，也不能当作一块空闲内存。

## 原厂参考与地址空间

Conninfra 和 BT 参考固定为
[MiCode/MTK_kernel_modules `c66b3c9`](https://github.com/MiCode/MTK_kernel_modules/tree/c66b3c9ce7b5c0bc3d72a829f6542200deaa8a9c)，
分支 `rubens-s-oss`。主要依据：

- [MT6983 上电序列](https://github.com/MiCode/MTK_kernel_modules/blob/c66b3c9ce7b5c0bc3d72a829f6542200deaa8a9c/connectivity/conninfra/platform/mt6983/mt6983_pos_gen.c)
  和 [可读性检查](https://github.com/MiCode/MTK_kernel_modules/blob/c66b3c9ce7b5c0bc3d72a829f6542200deaa8a9c/connectivity/conninfra/platform/mt6983/mt6983_consys_reg.c)。
- [BT MT6983 平台](https://github.com/MiCode/MTK_kernel_modules/blob/c66b3c9ce7b5c0bc3d72a829f6542200deaa8a9c/connectivity/bt/mt66xx/include/btif/platform_mt6983.h)、
  [固件与 WMT](https://github.com/MiCode/MTK_kernel_modules/blob/c66b3c9ce7b5c0bc3d72a829f6542200deaa8a9c/connectivity/bt/mt66xx/btif/btmtk_mt66xx.c)、
  [H4 接收](https://github.com/MiCode/MTK_kernel_modules/blob/c66b3c9ce7b5c0bc3d72a829f6542200deaa8a9c/connectivity/bt/mt66xx/btmtk_main.c)。

MiCode 此分支没有完整 SOC7 WLAN 实现；补充参考固定为
[OnePlus MT6983 `a362bee`](https://github.com/OnePlusOSS/android_kernel_modules_oneplus_mt6983/tree/a362bee38655f234d8ba4d5e24ccaa465254aef1)，
主要为 [SOC7 驱动](https://github.com/OnePlusOSS/android_kernel_modules_oneplus_mt6983/blob/a362bee38655f234d8ba4d5e24ccaa465254aef1/vendor/mediatek/kernel_modules/connectivity/wlan/core/gen4m/chips/soc7_0/soc7_0.c)
及其 `include/chips/soc7_0.h`。这能证明该平台代码的寄存器和流程，
不能证明其板级 RF / FEM / NVRAM 参数适用于 matisse。
参考文件 SHA256 分别记录于 `xiaomi-selected-sources.json`、
`oneplus-selected-sources.json` 和 `bt-reference/source-manifest.json`。

WLAN 属于 **SOC7 / Connac 2.x，AXI HIF / WFDMA**。SOC7 源码的
`SOC7_0_CHIP_ID=0x7961` 是代码选择常量，不是本次实机读取的芯片 ID。
必须区分 WLAN 内部 chip address、AXI 窗口偏移和 AP 物理地址：

| 内部地址 | `_HIF_AXI` 窗口偏移 | 以现场基址换算的 AP 地址 |
| --- | --- | --- |
| `0x7c024000`，HOST WFDMA DMA0 | `0x024000` | `0x18024000` |
| `0x54000000`，MCU WFDMA DMA0 | `0x402000` | `0x18402000` |
| `0x55000000`，MCU WFDMA DMA1 | `0x403000` | `0x18403000` |
| `0x830c0000`，MCU bus/remap | `0x400000` | `0x18400000` |
| `0x80020000`，WF top off | `0x4b0000` | `0x184b0000` |
| `0x88000000`，MCU cfg | `0x4f0000` | `0x184f0000` |
| `0x7c000000`，Conninfra | `0x000000` | `0x18000000` |

这些换算来自原厂映射表，尚未用实机读值验证。HOST DMA0 的 AP
基址也由同版本 `coda/soc7_0/wf_wfdma_host_dma0.h` 直接给出；其
SHA256 记录于 `oneplus-host-wfdma-source.json`。不要把 MCU DMA
窗口误作 AP HOST rings，也不可将内部地址直接传给 `ml_io_map`。
参考 AP command TX ring 15、固件下载 TX ring 16；
RX event ring 2，收发描述符和 DMA cache 一致性仍需实际移植。

[hakios-mt6768 `84b0252`](https://github.com/oosexgang/hakios-mt6768/tree/84b025233e7350f3549ec5b8eb330fd74b4602f4)
可参考 iOS 网络接口和设置集成，但其 MT6631、旧 PDMA、1 MiB
Wi-Fi 窗口、STP/WMT 和电源流程不适合直接套到 MT6983。

## 蓝牙协议与真实固件

本平台 `ENABLESTP=FALSE`，BTIF 上是原始 **H4**，没有 STP 包头。
RX 指示字节支持 ACL `02`、SCO `03`、事件 `04`、ISO `05`；ISO
长度取 14 位。WMT FUNC_CTRL 的完整 H4 开启命令为
`01 6f fc 06 01 06 02 00 00 01`，关闭时末字节为 `00`。
对应事件必须精确为 `04 e4 05 02 06 01 00 status`，`status=0`
才表示控制器返回成功；当前没有实机收到过此事件。

MCU 和 BT 固件首先复制到共享 EMI，再解除 BGF MCU reset，不是经
普通串口发送整份固件。外层 EMI 头 48 字节，随后仍包含内层 48 字节
MCU/BT 头。原厂取地址字段的中间两字节作偏移。
离线 `vendor_a.img` 提取的当前 MCU 偏移为 `0`，当前 BT 偏移为
`0x5bc00`。旧源码中已注释掉的 BT `0x100000` 窗口与真实文件不符；
本移植要求调用者明确给出每份镜像的窗口并检查重叠和保留区边界。

校验算法有原厂历史行为：`int32_t` 累加后在符号位出现时，使用
算术右移折叠高 16 位。普通无符号 Internet checksum 在当前 BT
文件上相差 2。`mtk_bt_firmware.c` 用确定的无符号环绕及显式符号
扩展复现文件格式，避免 C 的有符号溢出未定义行为。
十份 MCU/BT 实际文件的校验和全部匹配；九份严格解析通过。
旧 `soc7_0_ram_bt_1a_1_hdr.bin` 为 2,927,044 字节，地址低字节
`0x11` 会被原厂代码丢弃，当前解析器以不支持的地址形式拒绝它。
其校验和匹配也不代表可以加载。结果见忽略目录
`bt-firmware-audit.txt`，全部文件大小和哈希见 `firmware-manifest.json`。

进一步离线核对本机历史 Android 启动日志，原厂明确报告 flavor `_t`，
加载 `soc7_0_ram_mcu_1_t_1_hdr.bin` 和 `soc7_0_ram_bt_1_t_1_hdr.bin`。
随后出现 BGF `0x02060000`、MCU ready `0x1d1e`、WMT 上电成功及
`BT turn on OK`。同一日志也加载 WLAN 的
`soc7_0_ram_wmmcu_1_t_1_hdr.bin` 和 `WIFI_RAM_CODE_soc7_0_1_t_1.bin`。

| 历史 BT 固件组合 | 离线文件字节数 | EMI payload 半开区间 | 日志构建时间 |
| --- | --- | --- | --- |
| `soc7_0_ram_mcu_1_t_1_hdr.bin` | 147,120 | `[0, 0x23e80)` | `20231221180958` |
| `soc7_0_ram_bt_1_t_1_hdr.bin` | 600,360 | `[0x5bc00, 0xee4f8)` | `20231221181153` |

离线文件的头部、偏移、长度和构建时间与日志吻合，各文件 SHA256
已保存；历史日志本身没有加载文件的完整哈希，因此不能宣称当时
加载内容已逐字节验证。证据、26 处日志行号及文件哈希保存在忽略
目录 `historical-firmware-selection.json`，并通过独立复核。

历史 Android EMI 基址是 `0x8e500000`，当前 Recovery FDT 则是
`0x8f800000`；不可照搬历史物理地址。**当前 XNU 没有加载固件或
读取实际 ROM/ECO。** 这组历史证据用于选择后续候选，不能替代当前
控制器验证。

离线提取的实际生产模块 `bt_drv_6983.ko` 进一步证实完整 flavor
字符串会传给 `%s%s_1_hdr.bin`，因此 `_t` 会保留；旧开源参考只取
首字符的疑点已经解决。模块 SHA256 为
`54017e3d9bf6f6c135d747e10cb0a97208d1fcf740a9b0952e2942f24985cf47`。
ELF 字符串、重定位和反汇编证据在
`vendor-module-audit/firmware-selection-evidence.json`。
历史 WLAN ECO 为 E1；这些离线证据不表示当前 Recovery 加载了该
模块，也不表示已经在 XNU 中读到当前 ECO。

## BTIF 主机传输的接入条件

AP 侧 BTIF 主机实现来自另一份固定参考：
[MiCode/Xiaomi_Kernel_OpenSource `270b849`](https://github.com/MiCode/Xiaomi_Kernel_OpenSource/tree/270b84910b941bf75490fccdb5fb2b3021dd7cbf/drivers/misc/mediatek/btif/common)。
六个参考文件及哈希保存在 `btif-host-reference/source-manifest.json`。
原厂默认 TX/RX 都用 8 KiB coherent DMA vfifo；PIO 是已有路径，
实际硬件 FIFO 为 TX 16 字节、RX 8 字节，不能按整包无限写入。

原厂控制流程先完成 Conninfra 上电与 2.4 GHz 预校准，复制 MCU/BT
固件到 EMI，再启动 BGF 并验证 ROM ready `0x1d1e`，最后打开 BTIF。
驱动 ownership、时钟保持和深睡状态也是传输的前提。AP 三寄存器
快照不满足这些条件，当前没有打开 BTIF。

移植时需要保留的硬件语义和退出约束：

- RBR/THR 使用 8 位访问；IIR 读取和 FIFOCTRL 写入共享 `+0x08`，
  不得把读出的 IIR 当作 FIFOCTRL 配置进行通用 read-modify-write。
- TX DMA 和 RX DMA 的清中断语义不同；STOP 与 FLUSH 不能同时设置。
  DMA 停止超时必须返回失败，在确认 DMA 空闲前保持缓冲区和映射。
- 将 ownership 交给固件时，ownerSync 会提前变化；必须等待独立的
  完成事件，不能据此立即关时钟。反向取得 ownership 也有独立确认。
- 接收循环必须有预算和准确的已消费字节数。原厂 RX 计数及停止
  超时返回值存在缺陷；后续以可注入 I/O 的实际 C 测试验证新实现。

具体源文件行号和下一步 PIO 范围保存在忽略目录 `btif-host-audit.md`。
DMA 内存分配、IRQ、时钟和所有权状态机仍需后续硬件接入。

## 本次代码

- `tools/matisse-wireless-inventory.py`：读取 FDT、模块和驱动归属，
  解析 phandle、IRQ 和保留区；不启动控制器。
- `xnu/wireless/mt6983_conninfra.{c,h}`：只读 AP 电源及总线保护状态，
  固定访问 `0x1c001e04`、`0x10001c9c`、`0x10001c5c`。
- `xnu/wireless/sweet_wireless.c`：显式 `sweetconn=1` 且 ADT 同时声明
  `xiaomi,matisse` / `mediatek,mt6983` 才读上述三处；释放映射；
  不映射 Conninfra off-domain、不修改电源、不加载固件。
- `xnu/wireless/mtk_bt_h4.{c,h}`：调用者提供缓冲区的 H4 重组和
  严格 WMT 编解码。错误锁定，必须先重置/排空底层传输再 reset；
  不在错误载荷中搜索新帧。
- `xnu/wireless/mtk_bt_firmware.{c,h}`：纯内存 EMI 头及校验验证，
  不分配 DMA、不映射物理地址、不复制到设备。
- `xnu/wireless/mtk_btif_pio.{c,h}`：由调用者注入 I/O 的预算受限
  传输核心，TX 按 FIFO 状态最多写 16／8 字节，RX 每字节重查
  IIR 并交给 H4 重组。保存确认完成的字节数；I/O 或帧错误锁定
  整个会话，禁止重放完成状态未知的字节。它不配置电源、时钟、
  DMA 或映射；调用者必须先证明 ROM、时钟、ownership、PIO 模式
  和 IRQ 前提。
- `xnu/wireless/mtk_wifi_firmware.{c,h}`：分别解析 Connac v2 的
  36 字节公共尾部、40 字节区域描述和 SOC7 WMMCU 的单个 48 字节头。
  限制区域数、文件边界和 32 位目的地址，拒绝加密与压缩；保留
  NOT_DOWNLOAD 占用文件字节的语义。CRC 和 ECO 只是原始元数据。
- `xnu/patches/0217-matisse-wireless-foundation.patch`：构建和平台入口
  接入；规范源码保存在 `xnu/wireless/`。
- `xnu/patches/0218-matisse-wireless-transport-metadata.patch`：接入
  PIO 与 Wi-Fi 解析器的构建，不增加启动入口或启用硬件；不改变
  已冻结的 2601 镜像。

AP gates open 只能说明这三个 AP 寄存器的快照符合条件；不能说明
Conninfra off-domain 时钟或固件有效。原厂可读性检查需要重置时钟
检测器再轮询；该只读快照故意不替代它。蓝牙解析器 7 项实际 C
ASan/UBSan 测试通过，覆盖分片、合包、截断、错误锁定、ISO、WMT、
超长帧、校验跨符号位、地址和窗口溢出；两个 C 文件通过 iOS16
arm64 单文件交叉编译。完整内核构建、总测试数和实机结果以
`NOTES.md` 最新交接为准；本节不声称已启动无线硬件。

Wi-Fi 解析器另有 8 项实际 C ASan/UBSan 测试及 iOS16 arm64 单文件
编译验证。4 份普通／`_t` RAM 与 WMMCU 缓存固件解析通过。
普通 `_t` 固件的三个非 EMI 区域之后，是 EMI 偏移 `0x4ad400`
长度 `0xb64c0` 和偏移 `0x5f2400` 长度 `0x47ae0` 的两个区域。
WMMCU payload 是文件除去头部后的全部 479,632 字节，偏移
`0x380000`；原厂另写 16 字节日期到 `0x4954e0`，并非第二段固件。
完整元数据与固定参考哈希见忽略目录 `wifi-firmware-audit.json`。
这些地址仍是固件地址或 EMI 偏移，不能作为 AP 物理地址使用；
解析成功也不授予写入权限，不验证 CRC、当前 ECO 或下载传输。

BTIF PIO 另有 7 项实际 C ASan/UBSan 测试，包括全部 26 个 TX 和
22 个 RX I/O 故障点、部分传输、错误锁定、H4 分片、IIR 持续置位
时的预算，以及 TEMT 排空检查。PIO 与 Wi-Fi 新增代码均通过严格
arm64 单文件编译和独立复核；共 43 项定向测试通过。
含 0218 的隔离 2602 完整本机内核构建成功，并核对新增符号；
没有制作或启动 2602 boot 镜像。2601 实机结果见下节。

## 已冻结的 2601 诊断镜像

代码提交 `04417ce`，28/28 定向测试通过，完整本机 CLT 内核构建
成功。尝试用 `gh` 发起 Actions 构建收到 HTTP 422，仓库 Actions
未启用，因此没有新的 CI run。独立复核已确认实际镜像中的内核
10 个有效段、设备树、启动参数和完整分区预期哈希一致。

忽略目录中的 `matisse-wireless2601.img` 为 7,106,560 字节，SHA256
`6cbd8fe31c34fa1a1bc1aa7e6c7850c0c1be53b131af1df18b7899790ee3eb83`。
它保留已验收的显示参数，关闭 GPU、触摸和按键驱动，启用 AP
三寄存器诊断。`ufsrw=0 rootrw=0` 使根文件系统只读，现有 userdata
尾部 4 MiB＋4 KiB 诊断区仍会写入控制台日志和标记。

用户明确同意后已运行该镜像。脚本退出 0，139.18 秒时返回 fastboot，
随后恢复完整 64 MiB `boot_a`。Recovery 独立重读确认 SHA256 为
`c4b70dafb0b8a69ce59f6a246c7bab5412827c80306dde6113cc483b9ec707d8`，
与完整备份一致，`restore_pending=false`。手机目前在 Recovery。
该次确认仅覆盖 2601 及其恢复，已经执行完毕。

新启动标记有 39 条，build ID 为 `0x2601`，已挂载根目录并尝试
执行第二个 init 路径 `/sbin/launchd`；最后标记位于 exec 尝试之前，
不能据此断定具体失败原因。用户看到过文字或错误画面，但不记得内容。

**未取得无线 AP 寄存器值。** 前后持久控制台完全一致，仍是旧 2522，
日志头 `total=689941 / seq=137` 未变化。整个 4,198,400 字节尾部
只有 940 字节变化，全部位于启动标记块。因此本次证明了 2601 启动，
没有证明平台无线入口执行或无线寄存器访问的结果。早期控制台已有
内存缓冲，不能仅用日志线程启动晚解释这次缺失。

这次日志缺失由下述 2603 离线改进处理；上电、固件、扫描、联网与
配对仍未完成。

## 2603 持久标记诊断（已试机并恢复）

代码提交 `864dc9f`。独立复核通过：本机重新打包逐字节复现镜像和
payload；全部 10 个内核加载段、ADT、参数、完整备份和恢复脚本均
核对一致。二进制审查确认实际调用顺序为 mark99 → 无线 → GPU，
且读取前后及映射释放后的标记均已链接。

补丁 `0219-matisse-wireless-persistent-diagnostic.patch` 删除早期平台
入口，将相同诊断移到 UFS `mark99` 之后、GPU 报告之前。此时分区
几何和 DMA 已就绪，UFS 初始化锁已释放；不依赖日志线程或 init。
默认仍禁用，只有 `sweetconn=1` 且 matisse/MT6983 匹配才映射读取。

正常路径占 10 条同步标记，范围 450–456，避开 GPU 的 320–447：

| 代码 | 内容 |
| --- | --- |
| 450 | ABI 1、请求模式 |
| 451 | 跳过原因：模式或板型不支持 |
| 452 | AP / SPM 两处映射成功位 |
| 453 / 454 | 每次读取前的物理地址、读取后的原始 32 位值 |
| 455 | 捕获返回值、状态、有效位与阻塞位 |
| 456 | 成功映射均已释放 |

禁用时不产生标记；不支持时仅入口和原因；映射失败时没有读取和
结果记录。`tools/sweet-marks.py` 校验 ABI、地址、顺序、清理，并按
原始值重算六个阻塞位。入口或读取前标记不能证明完成，缺少后续
记录也不能单独证明 MMIO 故障。即使完整，仍不证明 off-domain
时钟、固件或无线功能。三次读之间有 UFS 持久写，不是原子快照。
标记写入无错误返回，实际持久性仍须试机后验证。

62/62 定向测试通过，其中实际 C 在 ASan/UBSan 下执行；隔离本机
CLT `make install` 成功，全部 11 个无线规范文件与构建副本一致。
没有新的 CI run：此前 `gh` 请求已确认该 fork 的 Actions 未启用。
冻结 2601/2602 保留，2603 在 2602 基础上改变入口、证据保存方式
及本地 build ID。

已打包 `matisse-wireless2603.img`，7,106,560 字节，SHA256
`9698970447d12baf3823f5f697958c630e7a6ad5d1b612f3ac367a5453811a98`。
内核 SHA256
`dc998535d4905288bb6655962f4027ada10deac5e18ec0fafd9c80926c696ea0`。
与 2601 相同冻结 2317 shim，启动参数仅 trial 改为 2603；根只读，
GPU / 输入关闭，仍没有自动返回计时器。只读 preflight 成功，完整
`boot_a` 仍匹配恢复备份。2603 已按用户确认试机并恢复。设备在 120.41 秒返回 fastboot，脚本恢复
完整 64 MiB `boot_a`，独立 Recovery 读取确认哈希为
`c4b70dafb0b8a69ce59f6a246c7bab5412827c80306dde6113cc483b9ec707d8`，
`restore_pending=false`。新标记记录了 PWR `0x12`、RX `0xfe00fffe`、
TX `0xfbfc1080`，状态为 host gates blocked、阻塞位 `0x2f`。控制台
仍是旧 2522；这不影响标记证据。准确 runner、分区哈希和独立复核记录
在忽略目录的 `trial2603-manifest.json`、`independent-restoration.json`
和 `independent-image-runner-review2603.json`。本次确认已消耗，后续
上电或固件试验需要新的具体授权。

## 离线 Conninfra 上电审计

2603 的 `blockers=0x2f` 只表示 AP 侧门控仍关闭。只读 Recovery
sysfs 清点（2026-11-13T08:32:42Z）显示 `mt6363_vrfio18`、`mt6363_vcn13`
及 MT6373 的 VCN/VANT rails 均 disabled、users=0；这是 Recovery 状态，
不能当作 XNU rail ownership 或供电能力证明。现场 FDT 将 conninfra 绑定
到 MT6983 scpsys power-domain，未给 conninfra 直接 clocks/supplies。
历史 Android 日志、固定 Kbuild 与生产 `conninfra.ko` 均确认选择
Linux runtime PM 入口；当前 Recovery 的 provider 二进制及实际绑定未核实。
`co_clock_flag=1` 不单独决定 26/52 MHz：当前频率及 RC/legacy 分支仍需
核实；sysfs 的 microvolts 是 Linux 选择值报告，不能当电压表读数。
源代码和模块重定位的完整证据位于 ignored
`conninfra-power-path-evidence.{json,md}`；genpd 与备用 SPM 的 ACK
地址和解除保护顺序不同，不能混用。
生成的 SPM 序列只是 fallback，且原厂超时、错误覆盖和 rollback 不能直接
复制。完整审计在 ignored `conninfra-power-audit.md`，没有新增 MMIO 或
设备写入。

已实现无 MMIO、无启动 hook 的注入式事务核心
`xnu/wireless/mt6983_conninfra_power.{c,h}`，补丁 0220 只增加源码和
一个构建对象。它没有硬件后端，也没有接入 `SweetWirelessStart`。

调用方必须先证明九项当前前提：板型、经过复核的 XNU provider、PMIC
rail/selector/模式/握手、RC/LG 和 26/52 MHz 时钟、pinmux、secure 权限、
串行独占生命周期、domain-off 且完整保护 ACK 的初始状态、共享票据策略。
缺任一项就在任何回调之前拒绝；这些标志是外部契约，核心不会验证电压
或自动取得所有权，现有 Recovery/历史日志不足以设置它们。

上电依次请求并观察 VRFIO18、VCN13、时钟、pinmux、domain 的私有票据；
关电先建立并确认全部方向的总线保护，再请求 domain-off 并确认，最后
逆序释放自己的 pinmux/时钟/rail 票据。完整 provider 的寄存器顺序、ACK、
settling 和 ownership 均由后端负责，不能拼接 genpd 与备用 SPM 序列。
共享资源即使已启用也必须取得自己的票据，释放不能影响其他使用者。

请求每项只调用一次，接受后必须观察完整完成。失败默认表示可能已生效；
只有明确证明无副作用才允许回滚之前的确认票据。未知完成、保护失败或
关电 ACK 未确认时立即停止，保留依赖并进入 `RECOVERY_REQUIRED`，禁止重试。
首错永久保存，清理错误另记。`held` 是已取得且尚未确认释放的历史账本；
`uncertain` 优先，不能据此盲目再次释放可能已经撤销的票据。

前进与回滚各有独立截止时间和调用预算；每项另有轮询次数上限。跨阶段
检查时间倒退及截止时间加法溢出，静止时钟也不能造成无限等待。回调必须
有界并遵守截止时间，核心无法中断一个阻塞的回调。每阶段最多 1024 次
request/observe、2049 次时间读取。成功只表示 host 上电事务完成，不证明
CONN off-domain 可读、固件执行或 WLAN/蓝牙可用。

75/75 定向测试通过，新增 13 组实际 C ASan/UBSan 测试：逐项请求/观察故障、
清理屏障、共享票据、首错与清理双故障、预算/时钟边界、重入及终态拒绝。
独立复核的 7 个危险源码变体均被测试拒绝。严格 iOS16 arm64 单文件编译及
隔离本机 CLT 完整内核 `make install` 均成功，13 个规范文件与构建副本
字节一致，公开事务入口没有直接 B/BL 调用者。没有新 CI run 或设备操作。
离线产物 `kernel2604.development.sweet` 为 16,808,136 字节，SHA256
`be97e1de29ca227a5be68e66be06fd2906433896cf941d901a7982fefd11f7b1`；
manifest、日志保存在 ignored `research/matisse/20261113-wireless/`。
这只是产物标签：原 UFS build ID 保持 2603，未生成或授权 2604 启动镜像。
下一步接入经过验证的 PMIC/时钟/provider 后端；当前核心不能驱动真实上电。

2605 新增默认关闭的 `sweetconnrc=1`：在 `sweetconn=1`、精确板型检查、
三寄存器 AP 捕获及两映射释放完成后，单独映射 AP `0x1c00c000+16KiB`，
只读一次 `0x1c00d004`，释放后结束。固定 conninfra 与匹配内核 SRCLKEN v1
代码、现场 FDT 均支持此地址和 bit0 定义。bit0 只决定当前 RC/legacy 分支，
不建立 26/52MHz、PMIC 状态、共享所有权或无线就绪。

独立 ABI1 标记 457..461 为入口、映射状态、读前、原始值、释放完成；
旧 450..456 不变。禁用时无标记，错误模式不映射，映射失败不读取。
解码器严格验证顺序、地址、宽度及清理。92/92 测试通过，含新增 7 组
实际 C sanitizer 包装测试和 10 组解码测试；完整本机内核构建成功。
2605 使用新 build ID，保留冻结 2317 shim、只读根及完整恢复备份。
镜像、恢复脚本、10 个加载段、ADT、重新编译的 loader 与完整重打包均已
独立核对通过。用户授权的 2605 试机已完成：97.8 秒返回 fastboot，脚本
恢复完整 64 MiB `boot_a`，独立 Recovery 读取的主机哈希确认与备份一致，
`restore_pending=false`。设备回到 Recovery，Mesa2523 保留。

新标记共 54 条，build ID `0x2605`，无线 15 条标记完整且有释放记录。
RC 原始值为 `0x104014e5`，bit0=1，证明本次采样选择 RC 分支。AP 门控
仍为 PWR `0x12`、RX `0xfe00fffe`、TX `0xfbfc1080`、阻塞位 `0x2f`。
控制台未变化，尾部仅最后标记块有 948 字节变化；证据来自新标记。
本次确认已执行，后续具体硬件试验另行准备；当前仍未启动无线固件。
本版不接入现有 PMIF：该读取路径仍有通道所有权、超时重试和错误状态
问题；后续离线审计补齐的字段与宽度如下，仍未接入实机访问。

后续离线 provider 审计补齐了固定源码和缓存 Recovery 模块中的 MT6363
字段：VRFIO18 的 EN/LP 在 `0x1bcd` bit0/1、VOSEL 在 `0x1f2c`；VCN13
的 EN/LP 在 `0x1d07` bit0/1、VOSEL 在 `0x1b3f`。这些是将来验证的目标，
本轮没有读取或写入 PMIC，不能据此宣称通道所有权或电气时序已建立。

发现原厂两端不一致：连接驱动请求 VCN13 精确 1.35V，而已提取的
MT6363 provider 电压表为 0.9/1.0/1.1/1.2/1.3/1.7/1.8/1.81V，
没有 1.35V。其表格选择接口无法满足该请求；连接驱动忽略此返回值后
仍继续 mode/enable。VOCAL 只是描述元数据，该实现未提供细调操作，
不能凭字段名补出 1.35V。事务头文件中的“reference target 1.35V”仅描述
消费者请求，不能作为实际选择值；上电后端必须先解决有效配置及共享票据。
固定源码、模块表、重定位、反汇编与复现脚本保存在 ignored
`provider-register-audit/mt6363/`，不把 Recovery 报告的 1.3V 当实测电压。

MT6685 父 MFD 的固定源码与缓存模块支持 16-bit 地址、8-bit 值，
DCXO `0x07f4` 可按一个字节观察。但消费方二进制把 bit0=1 解释为 52MHz，
匹配内核 clkbuf v1 源码却打印 26MHz；解释相反。下一步应先保存原始字节
和 bit0，再核实际 provider 行为，不直接从任一端的标签宣称现场频率。

## PMIF 读取事务核心（离线，未接入硬件）

固定内核源码和缓存 `spmi-mtk-pmif.ko` 已共同确认 MT6983 使用
master1 / SWINF2：ACC `+0x880`、RDATA `+0x894`、VLD_CLR `+0x8a4`、
STA `+0x8a8`，基址 `0x1c015000`。原厂超时是 100 毫秒。
新找到的 debug 源码及实际反汇编还确认 STA bit18 为 `err`；普通读取
回调却只检查 FSM 0/6，忽略该位，并在清除 VLD 后直接返回。
错误位的生命周期、清除及单笔命令归属仍未知，不能照搬为成功判据。

新规范模块 `mt6983_pmif_read.{c,h}` 通过注入回调执行单字节目标读取。
补丁 0222 只安装源码和增加一个构建对象；没有映射、真实后端或启动调用。
它与旧 `sweet_spmi.c` 尚未共享通道，故不能同时接入；接入前必须统一所有
AP 客户端的锁、lane owner 与故障状态，并证明其他执行环境的访问约束。
INIT/INF/ARB/MPU、IDLE 或本地 IOLock 均不足以证明这些条件。

入口需要七项明确前提：精确板型、经过复核的 provider、master1、SWINF2、
MPU 权限、独占生命周期和状态/错误语义。每次读取与每个状态检查还须
外部回调明确给出全部 proof 位，以及非零、跨事务不变的 ownership lease。
空结果、未知错误、变化的 lease 均停止。即使 bit18=0，也不能省略该验证。
所有回调须有界；本模块无法中断阻塞回调或自行验证真实硬件所有权。

允许的目标严格限于 MT6363 SID4 的六个 EN/VOSEL/MON 字节
`1bcd/1f2c/1bd1/1d07/1b3f/1d0b` 和 MT6685 SID9 的 `07f4`。
没有 VOCAL 细调、目标写入或自动电压/频率换算。读取事务本身会写 AP
ACC/VLD_CLR，不能称作完全无写的 AP 快照；目前没有对手机执行它。

正常顺序为立即确认初始 IDLE、仅发一次 ACC 读命令、有界等待 FSM6、
读一次 RDATA、再次验证、仅清除自己这次完成、等待最终 IDLE，再公布
低八位。任意 STA err18 直接拒绝，初始非 IDLE 不强清、不等旧事务。
任何事务失败永久封禁本次启动的 lane，保存首错、原始回调错误、失败地址、
有效状态值及命令/数据/清除尝试记录；不重试、不恢复、不创建新 session 绕过。
超时、轮询与总回调预算共同约束运行，静止时钟仍有界；时间倒退、加法
溢出或完成后检查失败均保持输出不变。预算在回调前预留前后时间检查。

源/模块/FDT 证据和复现脚本保存在 ignored
`provider-register-audit/pmif-transport/`。审查也确认部分名为 `dump` 的
原厂函数会操作 monitor 或清除违规记录，不能用于被动观察。未来可先做
严格限定地址的 AP 原始快照，但它也不能生成 ready/owned 结论。

## PMIF AP 被动快照实现与 2606 打包错误

在旧 AP 三寄存器捕获、映射释放及 RC 读取流程结束后，新增默认关闭的
`sweetpmifdiag=1`。它只为 PMIF/MPU 共用页 `0x1c014000+16KiB` 和
master 页 `0x1c800000+16KiB` 建立映射；两页都成功后，按固定顺序读取十个
32 位原始字：PMIF `0x1c015000/5024/5150/53b8/58a8`，master
`0x1c801004/1008/1010/10fc`，以及 MPU `0x1c0159b0`。它不读
MPU_CTRL，不调用 `sweet_spmi_init`，不访问 ACC/RDATA/VLD_CLR、IRQ、monitor，
也不执行任何 PMIC 命令。读取后按逆序释放已成功建立的映射。

新标记 ABI1 使用 464..469：入口、两页映射掩码、每个 PA 的 intent/value、
十位有效掩码与原因、已释放页掩码。没有参数或参数为 0 时完全没有新标记；
不支持模式只记录跳过；任一映射失败不读寄存器。快照只表示按顺序取得的原始
AP 值，不能表示 ready、独占、MPU 许可、PMIC 选择、电压、时钟、固件或无线
功能。STA 原始值可显示 FSM 和 vendor err18 位，但不建立错误归属。

`tools/sweet-marks.py` 现在严格验证 PMIF 十地址、24 条顺序、padding、u32
范围、映射/释放和前置 AP/RC 记录；AP 记录的保留 padding 与未结束 RC 序列
都会使快照保持 incomplete。旧 450..461 语义不变。

真实 C 包装测试与旧 AP/RC 测试共 27 项通过，标记解码测试与旧套件共 41 项
通过；均使用 ASan/UBSan 或独立原始记录 fixture。新补丁 0223 只改快照
wrapper，没有接入 PMIF 命令核心，也没有设备操作。

2606 镜像 `66394dfa3b6ba04620908679d5800533ebf52ee20edc5406f8622c209efe85b1`
已按用户确认试机并完整恢复。设备在 116.21 秒返回 fastboot，独立 Recovery
读回全部 64 MiB 后，主机哈希仍为 `c4b70daf...ec707d8`。

本次发现打包错误：脚本选中了旧 PMIF 核心内核
`83483975f14071ccf0d62e8f796dc4467a063dcc84a316546db77b906b3705f7`
（16,824,800 字节，build ID 2605），没有使用新 CLT 2606 构建输出。
因此虽有 `sweetpmifdiag=1` 参数，镜像内没有这段快照实现。前后无线标记
字节相同，缺少 464..469；本次不构成 PMIF 硬件测试，也不能据此判断硬件
访问失败。旧镜像、脚本和原始证据保留，后续候选将绑定真实构建输出并逐段
验证镜像 payload，使用新的 build ID 2607。

## 镜像身份核验与修正候选 2607

新增主机工具 `tools/matisse-wireless-verify.py`，只接受实际 CLT 构建目录，
固定读取其中 `fakeroot/System/Library/Kernels/kernel.development.sweet`；
没有任意 `--kernel` 或 manifest 输入。工具核对 15 个规范源码副本、UFS
显式 build ID、精确 ADT/命令行，以及从镜像直接解出的完整 SWEETAPP payload。
它用实际构建内核重新生成 payload，逐字节比较，覆盖所有加载段、段表、ADT
和启动参数。错误的 2606 镜像会被拒绝；15 项合成 Mach-O/ADT 测试通过。

此工具验证 payload 身份；linked build-ID 指令、冻结 shim 的实际加载位置、
重链接、ramdisk 和 signature 仍由独立复核确认，不能用源码 define 代替机器码。
修正的 2607 已完成本机 CLT `make install`，内核 16,824,848 字节，SHA256
`c76adf9cd3b11bf0e8ca678a9b0b7a11d45de3dff67d2e92577b4de482e97248`。
构建树与新快照实现一致，UFS mark99 指令中的实际立即数为 `0x2607`。

修正镜像为 `matisse-wireless2607.img`，7,106,560 字节，SHA256
`fbed473b623d9be6100c1b3623faad72967e36794b1d34a0526083e7815160e4`。
完整 payload 与实际 2607 构建产物、ADT、命令行一致；基线 2603 重新打包
字节一致。只读预检确认设备仍为 Recovery、`boot_a` 与完整备份一致。
用户已单独确认该精确镜像并完成试机：96.67 秒返回 fastboot，恢复完整
64 MiB `boot_a`；独立 Recovery `adb exec-out` 在
`2026-11-13T11:14:57.896648+00:00` 读回 67,108,864 字节，主机 SHA256
与完整备份 `c4b70daf...ec707d8` 一致，`restore_pending=false`。设备回到
Recovery，Mesa2523 保留。该次确认已经执行。

2607 新标记共 78 条，唯一 build ID 为 `0x2607`。AP/RC 的 15 条与 PMIF 的
24 条记录均完整，十地址顺序正确，`valid=0x3ff/reason=0`，两个映射释放
掩码为 3。PMIF 原始值如下；这些是顺序快照，读取间有诊断标记持久化。

| 寄存器 | 物理地址 | 原始值 |
|---|---|---|
| PMIF_INIT_DONE | `0x1c015000` | `0x00000001` |
| PMIF_INF_EN | `0x1c015024` | `0x001fbfff` |
| PMIF_ARB_EN | `0x1c015150` | `0x001ebfff` |
| PMIF_CMDISSUE_EN | `0x1c0153b8` | `0x00000001` |
| PMIF_SWINF2_STA | `0x1c0158a8` | `0x00008441` |
| MST_GRP_ID_EN | `0x1c801004` | `0x00000000` |
| MST_OP_ST_STA | `0x1c801008` | `0x00000000` |
| MST_REQ_EN | `0x1c801010` | `0x00000001` |
| MST_DBG | `0x1c8010fc` | `0x00100018` |
| MPU_ALL_RGN_EN | `0x1c0159b0` | `0xfdffffff` |

STA 的固定源码字段为 FSM0、err18=0、sbusy=0、done=1、qfill=0、qfree=8、
qempty=1、qfull=0、req=0、en=1。它证明该次采样时状态机空闲且错误位未置位；
`done` 的有效期和错误归属仍不明，不能解释为本次 PMIC 命令成功，因为这次
根本没有发出命令。其他配置/MPU 字段保留原始值，不从其位图推断 AP 权限。

AP 门控仍为 PWR `0x12`、RX `0xfe00fffe`、TX `0xfbfc1080`，阻塞位 `0x2f`；
RC `0x104014e5` 的 bit0=1。未上电、加载固件、扫描、连接或配对。
完整诊断尾部只有 310 字节变化，全部位于最终标记块；控制台前后逐字相同，
仍为旧 2523。新的无线证据只来自 build2607 标记。独立保存证据审查通过，
报告 `independent2607-results-review.json` SHA256
`ec26c1e96c198d48c078548daae7232d13cce495597e77256a726f80bd95cd3c`，
原始数据和恢复日志仍保存在 ignored 目录。

可供供电控制使用的可信目标读取仍有四个具体缺口：AP SWINF2 与其他执行环境的共享/独占规则；
MPU 位图到 SID4 六字节和 SID9 `07f4` 的访问映射；PMIF/master 时钟保持条件；
完成、err18、no-ack/parity/MPU/timeout 的归属及清除时序。当前启动参数已禁用
已知按键、电池、触摸及 early rail/audit 路径，同步无线入口先于输入初始化，
可排除这些已知 XNU 客户端并发；它不能排除其他执行环境干预同一 SWINF2。
无需停止整个共享 SPMI 总线。DT 与实际模块已经将 local2/index10 指定给 AP；
这足以支持受限的原始读取实验，尚不足以授予严格读取接口的全部证明位。

MPU 快照 `0xfdffffff` 的 bit25=0，而固定 DT 的 region mask 为 `0x02000000`，
Linux probe 会将该位 OR 入现值。这仅是配置差异；缺少 region 到目标权限的
定义，不能把 bit25 命名为允许/拒绝，更不能据此在 XNU 直接写 `0xffffffff`。

## 单次原始 PMIF 读取实验（2608，已完成并恢复）

新增独立 `mt6983_pmif_probe` 和 `sweet_pmif_probe`，默认关闭。显式
`sweetpmifprobe=1` 只尝试 SID9、地址 `0x07f4` 的一字节读取。结果始终是
**UNVALIDATED**：`OBSERVED=1` 仅表示观察到原始握手，返回字节不能用于
选择 26/52 MHz、控制 PMIC 供电或宣布无线就绪。严格的 `mt6983_pmif_read`
及其 `attest/validate` 证明要求保持原样。

板级入口检查 matisse/MT6983、`sweetconn=1`、按键/触摸/电池显式关闭、
early PMIC audit/触摸供电关闭。共享 SPMI 入口用原子状态实现整次启动的
单向通道预约：旧客户端已开始初始化时拒绝实验；实验预约成功后，后续旧
客户端初始化在分配、映射和 MMIO 之前失败。无释放或重新预约路径。
这排除了本地 XNU 客户端，不证明其他执行环境的所有权。

两页映射后，十个配置字必须逐字匹配 2607 观测基线；任一不同只记录并停止，
不修改配置。核心只允许一次 `ACC=0xc90007f4`，只在本次观察到无已知错误的
WFVLDCLR 后读取 RDATA，再正常写一次 VLD_CLR=1 并等待空闲。总时限
100 ms，每个等待最多 256 次轮询；时钟停滞、倒退、溢出及回调错误均停止。
初始非空闲、err18、通道禁用、异常初始队列均拒绝。所有返回路径均永久消耗
该次机会；无强制清除、重试、下一目标、WDATA、PMIC 目标写或供电/时钟/MPU
写入。ABI1 标记 470..479 保留写入意图/返回、原始 RDATA、三个 STA 槽位、
尝试/返回/及时性标志、轮询计数、错误和解除映射结果。

源码、实际模块和 LK 的新增离线核对未找到 MPU region→SID/address 权限表，
也未找到 err18/异步全局错误的完整归属与清除合同。其他执行环境干预同一通道、
串行时钟停止、权限失败或未覆盖的错误仍可能使实验超时或得到无效原始字节。
有限实验用于收集证据；不能将其结果转换为严格接口的权限/健康证明。

2608 已完成本地 CLT 编译、220 项相关测试和独立完整镜像复核，随后获准上机并恢复。
Actions 在 fork 中关闭，本次没有 CI run。镜像与恢复计划如下：

| 项目 | 记录 |
|---|---|
| 镜像 | `matisse-wireless2608.img`，7,110,656 字节 |
| 镜像 SHA256 | `952928b3e4a4044fccdda6c16e7816a32ee58d771c0dc1dacba817ed874b53bd` |
| 实际内核 SHA256 | `46a0b0166d8260b56534349b7731f54184e5db5252b73f7ebe76fde3a5abe3ca` |
| Runner SHA256 | `e72d249fec0af8c5c09e30b31edd44c77e2a96e3f647e905041b2e3bc83ee41d` |
| 完整试验 boot_a SHA256 | `3f876fbb7259a2ec17281d8a4991f020523276e6d79610b42945d45d0c205292` |
| 完整 64 MiB 恢复备份 SHA256 | `c4b70dafb0b8a69ce59f6a246c7bab5412827c80306dde6113cc483b9ec707d8` |

原始文件保存在 ignored `research/matisse/20261113-wireless/`。
只读 preflight 已确认当前 Recovery/slot/分区几何及完整备份基线一致。试验须先
确认上述具体镜像；它会暂写 `boot_a`、写既有 userdata 诊断尾部，并发出一次
PMIF 读命令及正常 VLD_CLR。约 30 秒后用户按电源+音量下返回 fastboot，runner
恢复完整 64 MiB `boot_a` 并核对哈希。当前安装的 Mesa2523 保留；镜像无自动
返回 Recovery 计时器。独立复核不是设备试验结果，WLAN/BT 功能尚未实现。

2608 实测获得新鲜 build 标记 `0x2608`，总标记数从 78 增至 105。
新增 27 条记录完整，单次读命令 `0xc90007f4` 和一次正常清除均返回；结果
`OBSERVED=1`、flags `0x7ffffff`，等待响应与最终空闲各 1 次轮询，回调错误 0。
初始 STA `0x8441`、响应 STA `0x2844d`、最终 STA `0x8441`；响应时 FSM6、
err18=0、sbusy17=1。原始 RDATA 为 **`0x00000006`**，低字节 `0x06`、bit0=0。
这只是未验证的原始握手观察；不能据此确认 PMIC 许可、实际频率或无线就绪。

约 90.5 秒检测到用户返回 fastboot，完整恢复 64 MiB `boot_a`。独立 Recovery
读回于 `2026-11-13T12:01:20.172848+00:00` 校验全部 67,108,864 字节，SHA256
与备份一致，journal `restore_pending=false`。手机留在 Recovery，Mesa2523 保留。
诊断尾部仅 329 字节变化，均在最终 4 KiB 标记区；前 4 MiB 及旧 2523 控制台
不变。AP 阻塞仍 `0x2f`，未启动无线、加载固件或写 PMIC 供电。2608 许可已执行，
下一镜像仍需单独确认。保存证据的独立复核 35 项通过，报告
`independent2608-results-review.json` SHA256
`7582b18694069ea8ca9d16316f3f779442abc2a5a2bfed79390ba8025869a77b`。

频率解释的后续离线核对仍有冲突：实际 clkbuf 与 conninfra 都读取同一个
SID9 父 regmap 的 `0x07f4` bit0，没有取反；前者 bit0=0 打印 52 MHz，后者
选择 26 MHz。实际 conninfra 还忽略 `regmap_read` 返回码，读取失败后的零值
也可能被缓存并打印 26 MHz。因此历史 Android 的频率标签不能验证本次字节，
当前继续保留原始 `0x06`，不指定物理频率。

## 2609 六路 SID4 原始基线（已试机并完整恢复）

本地构建 `63a6539` 增加固定顺序六目标采样，沿用永久 AP 通道预约。
整组共用 100 ms 截止时间，每阶段最多 256 次轮询，任一步失败就停止后续
目标。`sweetpmifsurvey=1` 与旧 probe/diag 互斥；107 条新标记与原有
AP/RC 等 54 条合计 161 条。容量扩大到 170，结构体编译断言保证不超过
单个 4096 字节 UFS 块，解码器也拒绝第 171 条。实际 C 故障注入与
193 组生成记录核对通过，10 个危险代码变体均被拦截。

获用户确认后，镜像 SHA256
`490bfbd1304f4647530639d4df333179018369695fc2d8f3fb650f001aed56c7`
完成上机；新鲜 build `0x2609` 的 161 条标记中，107 条采样记录完整：

| SID4 地址 | 固定 provider 字段 | 原始 RDATA |
|---|---|---|
| `0x1bcd` | VRFIO18 EN/LP | `0x00` |
| `0x1f2c` | VRFIO18 VOSEL | `0x0c` |
| `0x1bd1` | VRFIO18 MON | `0x00` |
| `0x1d07` | VCN13 EN/LP | `0x00` |
| `0x1b3f` | VCN13 VOSEL | `0x04` |
| `0x1d0b` | VCN13 MON | `0x00` |

每路初始/响应/最终 STA 为 `0x8441 / 0x2844d / 0x8441`，响应与最终
空闲各一次轮询，flags `0x7ffffff`；六个读命令和六次正常 VLD_CLR
完成，整组 result=1、completed=6/6、callback_error=0、cleanup=3。
这些仍是 **UNVALIDATED 原始握手观察**。若按已核对的 provider 位表解释，
EN 位均为 0，选择字段分别对应 1.8 V/1.3 V；这不是实际电压测量，也不能
解决原厂 consumer 请求 1.7 V/1.35 V 与 provider 支持表之间的差异。

设备 91.68 秒后返回 fastboot，runner exit0 并恢复完整 64 MiB `boot_a`。
独立 Recovery 读回于 `2026-11-13T12:51:11.512442+00:00` 对全部
67,108,864 字节计算 SHA256，匹配备份
`c4b70dafb0b8a69ce59f6a246c7bab5412827c80306dde6113cc483b9ec707d8`，
`restore_pending=false`。AP gates 仍阻塞 `0x2f`，RC `0x104014e5`。
诊断尾部仅 783 字节改变，全部在最终标记块，控制台仍是旧 2523。
没有 PMIC 目标/供电/时钟/MPU/固件写入，Mesa2523 保留。31 项保存证据
复核通过；报告 `review2609-results.json` 与原始日志保存在 ignored 目录。

用户随后授权本任务继续连续推进和临时设备测试，无需每个小步骤再确认；
仍逐轮验证具体镜像并恢复完整启动分区，继续采用本地构建。

## 下一步与验收点

1. 2607 已取得 AP/RC 和十个 PMIF AP 原始值并完整恢复；host gates 仍关闭
   (`blockers=0x2f`)。2608 已观察到 SID9 的单次原始读取握手及字节 `0x06`；
   2609 已完整采集 SID4 六字段并恢复。接下来对照实际原厂 provider 路径
   推进供电和 Conninfra 上电；权限、时钟及错误归属未知项继续明确记录。
2. 移植 MT6983 Conninfra 供电、PMIC、时钟、复位、bus protect、
   EMI remap/MPU、RF SPI/校准和超时退出。每步核对原厂顺序；
   AP gate 与 off-domain 可读性分开验证。先证明版本寄存器和
   ROM 启动状态，再访问下游无线寄存器。
3. 蓝牙：明确 ECO/flavor 固件对及不重叠 EMI 计划，加载后验证
   BGF ID `0x02060000`、ROM `0x1d1e`，接入 BTIF FIFO、时钟和
   driver/firmware ownership。先实测 HCI Reset / Read Local Version
   与 WMT FUNC_CTRL，再做扫描、ACL、LE 配对及断开/重置恢复。
4. Wi-Fi：验证 SOC7 ID / Conninfra `0x02050100` 和 WFSYS
   `0x02040100`，接入 WFDMA 固件下载、command/event rings、IRQ、
   DMA 生命周期及 cache/barrier；再证明扫描结果来自真实固件。
   随后完成 802.11 认证关联、WPA2 握手、数据收发、DHCP/DNS、
   断线重连及睡眠恢复，最后用实际网络访问验收。
5. iOS：按本机 iOS16 的真实用户态调用恢复 Wi-Fi / 蓝牙控制器
   IOKit/userclient ABI 与异步通知、权限和生命周期。当前没有
   `IOBluetooth` 控制器实现，历史日志中 `IONameMatch=bluetooth`
   匹配不到服务、`bluetoothd` 重复启动。仅注册一个同名空服务
   不能算完成。分别以设置中的真实扫描/连接/配对，以及实际
   传输数据作为最终验收；音频还需要后续 SCO/ISO 和音频路由。
