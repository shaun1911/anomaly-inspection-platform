# AIP 工位客户端（WinForms / .NET Framework 4.8）

## 运行

1. 双击 `AipStation.exe`（Windows 10/11 自带 .NET Framework 4.8，无需安装运行时）。
2. 顶部填：
   - 服务器：`http://<服务端IP>:8100`
   - 令牌：管理端「设置 → 接入」生成
   - 站位：如 `S1`
   - 编码：如 `VPTXDF-18B955-CP`
   - 批次：留空自动用 `B-yyyyMMdd`
3. 点「连接 / 换型」，状态栏显示已连接、模型版本、ROI、阈值；**多区域产品会显示「N 块区域」**。
4. 取图：
   - 「打开图片」手动选一张；
   - 或「选择监听目录」后点「监听目录」，新图落盘自动判定。
5. 结果显示 OK / NG / 灰区、分数、决策。多区域时明细行按区域列出
   （如 `z1 OK 0.120 · z2 NG 0.810`），任一区域 NG 则整件 NG；复核/误判上报针对
   导致该结论的那个区域的结果。
6. 「复核判 OK / NG」：直接调服务端复核（写审计）。
7. 「误判上报」：选现场结论、理由、备注，提交到后台「误判上报」队列。

## 结果文件（INI，上位机读）

客户端可以直接写上位机要读的 INI，格式与现场旧的 NocodeRoi 客户端**一致**，上位机不用改。

**开启**：顶部「INI 输出」选一个目录（留空 = 不写，演示时不落垃圾文件）。同排还能设：

| 项 | 说明 |
|---|---|
| 编码 | `Utf8NoBom` / `Utf8Bom` / `Utf16LEBom` / `Gbk`，必须与上位机读法一致 |
| 保留天 | 按每天文件名里的 `yyyy-MM-dd` 清理，`results.ini` 与不规则文件名不动 |
| 等图(ms) | 等图片写完的最长时间（见下） |

**产物**：每天一个 `<yyyy-MM-dd>.ini`，另有一个 `results.ini`（所有结果滚动保留，超 15 KB 从头丢整段，
给只读"最新一条"的读取方）。

```ini
[AI Nocode Test Result VPPASF-10849-CP12345678]
VSN=VPPASF-10849-CP12345678
Result=NG
ROI_1=OK
ROI_1_Response=Classification: OK;0.12000;1.0
ROI_2=NG
ROI_2_Response=Classification: NG;0.81000;0.0
```

约定：

- **VSN = 图片文件名（去扩展名）**，同一天内同件号重跑会**替换那一段**，不追加重复段；
- `Result` 是整件结论：任一区域 NG → NG；**灰区也写成 NG**（宁可拦下让人看一眼，复核在后台做）；
- 第三段 `1.0/0.0` 是平台判定，第二段是原始分数，便于追溯；
- 行尾是 CRLF（旧客户端是 LF，内容与段结构一致；标准 Windows INI 读取器都能读）；
- 读到与设置不符的 BOM（比如文件是 UTF-16、设置是 UTF-8）会**报错并跳过写入**，不会把文件写乱；
- INI 写失败不影响判定与复核，错误会显示在结果明细里。

## 等图（防半张图）

相机/扫描枪通常先建文件再写内容。客户端处理前会等：**文件非空，且大小与修改时间连续 150 ms 不变**
（时长可在顶部「等图(ms)」改，默认 60 秒）。

- 文件在处理前被清理工具删掉 → **直接跳过，不写任何结果**（避免凭空一条错误记录）；
- 等超时 → 写一条 `Result=NG` / `ROI_1_Response=ERROR: FileNotReady`，让上位机不至于一直空等，
  同时在界面显示"取图超时"。

## PLC 接入

支持两种协议（`PLC 设置` 里切换）：

| 协议 | 说明 |
|---|---|
| **Modbus RTU** | 串口：COM、波特率、校验、数据位、停止位、从站号 |
| **Siemens S7** | 网口：IP、Rack、Slot（Sharp7，MIT） |

### 信号约定

| 信号 | 方向 | 地址示例（Modbus / S7） |
|---|---|---|
| Ready | 客户端→PLC | 线圈 0 / `DB1.DBX0.0` |
| Trigger | PLC→客户端 | 线圈 1 / `DB1.DBX0.1` |
| Busy | 客户端→PLC | 线圈 2 / `DB1.DBX0.2` |
| Done | 客户端→PLC | 线圈 3 / `DB1.DBX0.3` |
| Error | 客户端→PLC | 线圈 4 / `DB1.DBX0.4` |
| Result | 客户端→PLC | 保持寄存器 100 / `DB1.DBW2` |
| Ack | PLC→客户端 | 线圈 5 / `DB1.DBX0.6`（写完结果等确认） |
| Reset | PLC→客户端 | 线圈 6 / `DB1.DBX0.7`（清报警） |
| Recipe | PLC→客户端 | 保持寄存器 110（当前配方号） |
| RecipeAck | 客户端→PLC | 线圈 7（换型完成） |

结果码：`0=OK`、`1=NG`、`2=灰区`、`3=错误`。

### 触发流程

```
PLC Trigger 上升沿
  → 客户端 Ready=false, Busy=true
  → 等待相机把新图写入监听目录（超时 CameraTimeoutMs）
  → 裁 ROI、推图判定
  → 写 Result 结果码
  → Done=true，等待 PLC Ack（2s 超时；Ack 地址留空则只脉冲 300ms）
  → Done=false, Busy=false, Ready=true

PLC 换型：
  Recipe 号变化 → 按「配方映射」找编码 → 调 /station/config 换型
  → RecipeAck 脉冲

```

相机触发由 PLC/相机硬件完成；客户端负责“触发后取图 + 判定 + 回写结果”。

### 地址格式

- Modbus RTU：线圈/保持寄存器均填十进制地址（0 基）；
- S7：`DB1.DBX0.0`（位）、`DB1.DBW2`（字）、`M0.0`、`I0.0`、`Q0.0`。

### 限制

- Ack/Reset/Recipe 已接入；配方映射用 `1=CODE;2=CODE` 配置；
- 未在真实 PLC 上联调（开发环境无串口/PLC），上线前必须做信号级测试；
- 共享令牌、配置文件明文保存。

## 配置

首次运行后在 exe 同目录生成：

- `station-config.json`：服务器、令牌、站位、编码、批次、监听目录；
- `plc-config.json`：协议、串口/S7 参数、信号地址。

## 构建

```powershell
powershell -ExecutionPolicy Bypass -File .\build.ps1        # 出 exe + zip
powershell -ExecutionPolicy Bypass -File .\build-tests.ps1  # 落盘逻辑自检（48 项）
```

产物：`release\AipStation.exe`、`Sharp7.dll`、`release\AipStation-client.zip`。
`build-tests.ps1` 只编译 `Outputs.cs` + `FileReady.cs` + 测试入口，不需要界面/PLC 依赖，
可以在构建机上跑（覆盖 INI 覆盖写/编码 BOM/15KB 滚动/按日清理/等图三种结局）。

## 边界

- 第一版不接相机 SDK（相机写文件到监听目录）、不做离线队列/离线推理；
- 推理、阈值、版本选择全部以服务端返回为准；
- INI 由本客户端写，格式与旧客户端一致；CSV 明细与本地去重尚未做（下一批）；
- Sharp7 为 MIT 许可，见 `vendor\Sharp7-LICENSE.txt`。
