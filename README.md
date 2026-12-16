# Tracker Battery Tools

检测 **VIVE Tracker（1.0 / 2.0 / 3.0）**、**Tundra Tracker** 等 SteamVR 追踪设备的实时电量，
带低电量告警。做成桌面应用：点开即用，不用装 Python、不用开浏览器标签页。

![界面预览](docs/screenshot.png)

## 应用版（推荐）

* 安装包：从 [Releases](../../releases) 下载 `TrackerBattery-Setup.exe`，双击安装
* 安装向导是**单窗口**：可以直接改「安装位置」，也可以点「浏览…」挑文件夹，
  另外两个勾选框控制是否创建桌面 / 开始菜单快捷方式
* 安装向导本身支持 **中文 / English / 日本語 / 한국어** 四种语言，右上角点一下即时切换，
  **默认英文**（选择会记住，下次运行沿用）
* 默认装到 `%LOCALAPPDATA%\TrackerBattery\`（普通权限即可写，不需要管理员），
  装过一次后再运行安装包会自动沿用上次的目录
* 如果程序正在运行，安装向导会提示先关闭，确认后自动结束进程再覆盖安装
* 程序是 onedir 结构（`TrackerBattery.exe` + `_internal/`），**整个文件夹**可以拷到别的电脑或 U 盘直接用

![安装向导](docs/setup.png)

> 1.3.8 起安装向导换成深色简约的自绘界面：右上角语言胶囊、圆角输入框与按钮、
> 实时进度条与状态文字，完成后弹窗可选「Finish」或直接「Launch app」启动。
> 上面列的全部功能与交互流程保持不变。

行为说明：

* 双击后约 2 秒弹出应用窗口（无地址栏、无标签页）
* 再点一次不会开第二个后台服务，只是再开一个窗口指向同一份数据
* **关掉窗口后进程自动退出**（界面停止心跳约 75 秒后清理）
* 运行日志：`%LOCALAPPDATA%\TrackerBattery\last_run.log`
* **界面支持中文 / English / 日本語 / 한국어**：设置面板顶部「语言」里点一下即时切换，
  选择存进 `settings.json`，下次打开还是这个语言
* **软件内更新**：设置面板底部「软件更新」会检查最新版本（读仓库根目录的 `latest.json`），
  有新版就提示更新说明，点「前往 Booth 下载」会打开浏览器跳到 Booth 商品页

前提：先启动 SteamVR、追踪器开机并配对。追踪器的电量是经由 SteamVR 上报的，
SteamVR 没运行时窗口会直接提示「SteamVR 未运行」。
**不需要连接头显** —— 头显只是 SteamVR 里的另一台设备，不参与电量上报。

## 免头显模式（已内置，每次启动默认关闭）

> 对应设置面板里的 **「免头显模式」** 开关：开着就是下面这套流程，
> 关掉就只在你自己的 SteamVR 起来之后读电量（比如你本来就会戴头显）。
>
> **这个开关不会被记住**：每次打开软件都是关闭的，需要用时再手动打开。
> 关掉软件时会自动还原被改过的 SteamVR 配置，不会在你下次正常戴头显时留下假头显。

**直接双击桌面图标就行**，不用管 SteamVR 开没开。启动流程：

1. 先看 `vrserver.exe` 在不在
2. 不在就按需改两项 SteamVR 配置，再用 `vrstartup.exe` 完整启动 SteamVR
3. 等核心和设备就绪再开电量窗口
4. **你关掉窗口，临时启动的 SteamVR 会一并关闭**（真头显接上在用时不关）

### 为什么以前读不到

SteamVR 默认 `steamvr.requireHmd = true`（见 `resources/settings/default.vrsettings`）。
**没有头显时它会卡在"等待头显"，设备系统根本不会初始化** —— 表现就是：

- `vrserver.exe` 明明在跑，OpenVR 也能 init 成功
- 但设备列表永远是空的，日志里 `Driver lighthouse has no suitable devices`
- 而且直接单独启动 `vrserver.exe` 会卡死在初始化（日志停在 web server 启动之后）

所以免头显读电量必须做两件事：

| 配置 | 值 | 作用 |
| --- | --- | --- |
| `steamvr.requireHmd` | `false` | 不再强制要求头显 |
| `driver_null.enable` | `true` | 塞一个占位头显（`Null Model Number`），设备系统才继续跑 |

改动前的配置会备份成 `<SteamVR安装目录>\config\steamvr.vrsettings.tb-backup`；
如果这两项本来就是目标值（比如你已经手动设过），程序不会再动它，也不会还原。

实测效果（本机，未接任何头显）：

```
14 台设备：1 个占位头显 + 11 个追踪器 + 2 个基站
  VIVE Tracker 3.0 MV  100% / 97% / 95% / 96% / 98%
  Tundra Tracker        99%（其余几台稍后陆续上报）
```

### 电量数字有延迟，不是坏了

- **VIVE Tracker**：连上就能读到，几秒内
- **Tundra Tracker**：属性要等设备通过无线包上报，通常 **1～2 分钟**才从 `--` 变成数字
- 窗口每 1.5 秒自动刷新，不用手动点

### 安全设计

- 关窗收尾前会先看**有没有真头显接上**（模型名不是 `Null Model Number`）：接上了就绝不动 SteamVR，免得把你正在玩的 VR 崩掉
- 退出时只关「自己启动的」那个 SteamVR，你原本开着的绝不碰
- 本来就开着 SteamVR 时，这步自动跳过

不想要这个行为就加参数：

```bash
TrackerBattery.exe --no-headless   # 只连已经在运行的 SteamVR，不自己去拉
```


## 跟随 SteamVR 自动开关（已默认开启）

后台有个轻量守候进程，随开机启动，专门盯 `vrserver.exe`：

| SteamVR | 电量窗口 |
| --- | --- |
| 启动 | 自动弹出 |
| 关闭 | 自动收走（同时停掉数据服务） |

- 你戴头显、开 SteamVR，电量窗口自己就出来了，不用再去点图标
- 玩完关 SteamVR，窗口跟着消失，不会留一个孤零零的窗口报错
- **你自己手动关掉窗口**时，本轮 SteamVR 期间不会重新弹出来（关就是关），下次开 SteamVR 才再弹

### 界面里的开关（推荐）

右上角 **齿轮按钮 → 设置面板**（iOS 风格的弹出卡片，点空白处或 `Esc` 关闭）里收了四组设置：

- 面板是**贴着齿轮弹出的**：右缘跟齿轮右缘对齐、往下 10px，并从齿轮所在的位置放大展开（缩小回到齿轮里收回去）
- 顶栏那张状态胶囊的文字一变（「连接中…」→「已连接 · N 台设备」），齿轮会横向挪一点，面板跟着滑过去，始终贴着它
- 窗口下方放不开时面板自动翻到齿轮上方；上下都挤就限高滚动。窗口尺寸变化或页面滚动也会重新摆位（滚动时直接收起，不留一个飘着的面板）
- 打开期间齿轮保持高亮并轻微转 30°，提示面板是它拉出来的

| 设置 | 作用 |
| --- | --- |
| **免头显模式** | 没接头显时用空头显拉起 SteamVR，追踪器照样能被枚举、读到电量；关掉就只在你自己的 SteamVR 起来之后再读 |
| **SteamVR 悬浮面板** | 在 SteamVR 底栏放一个 Tracker Battery 图标，戴上头显点开就能看电量 |
| **随 SteamVR 自动开关** | SteamVR 启动时自动弹窗、关闭时自动收走，并写入开机自启 |
| **电池读取频率** | 多久向 SteamVR 读一次电量：1.5s / 5s / 15s / 暂停 |
| **主题色调** | 浅色 / 深色 / 跟随系统 |

- 「随 SteamVR 自动开关」和两个基站开关存在 `%LOCALAPPDATA%\TrackerBattery\settings.json`，下次开窗继续生效；
  **「免头显模式」不落盘**，每次启动都是关闭的
- 读取频率和主题存在 `localStorage` 里（`tb_rate` / `tb_theme`），下次开窗沿用
- 打开「免头显」时如果 SteamVR 没跑，后台会就地用空头显把它拉起来（面板里会显示「正在以空头显方式启动…」，冷启动最多等 75 秒，设备枚举完才有数据）
- 窗口关掉后进程还会活一小会儿（等心跳超时），这期间再点图标会复用旧进程 —— 这种情况会先把免头显复位成关闭，不会「上次开了、这次还开着」
- 关掉「免头显」只是不再自动拉起 SteamVR；已经由本程序拉起的空头显会话会被收走，接真头显时不会被动
- 面板下方还会实时显示 SteamVR / 头显 / 后台守候三项状态，开关实际有没有生效一眼能看出来
- 拨一下立即生效（后端在 `/api/settings` 上切换），面板打开期间每 2.5 秒同步一次状态

文件方式的开关仍然保留：

| 双击 | 作用 |
| --- | --- |
| `启用跟随SteamVR.bat` | 开启（写开机自启 + 立即启动守候） |
| `取消跟随SteamVR.bat` | 关闭（停守候 + 删开机自启） |
| `查看跟随状态.bat` | 看 SteamVR / 数据服务 / 守候 / 自启 四项状态 |

命令行等价写法：

```bash
TrackerBattery.exe --daemon          # 启动守候（常驻，无窗口）
TrackerBattery.exe --daemon-stop     # 停止守候
TrackerBattery.exe --autostart install   # 开机自启（就是 --daemon）
TrackerBattery.exe --autostart remove    # 取消自启
TrackerBattery.exe --status              # 查看状态
TrackerBattery.exe --daemon --poll 5     # 改检测间隔（默认 3 秒）
```

守候进程每 3 秒查一次 `vrserver.exe`（走 Toolhelp 快照，不起子进程，几乎不耗资源）。
检测到启动后约 3 秒内弹窗。状态变化都会写进 `%LOCALAPPDATA%\TrackerBattery\last_run.log`。

## SteamVR 悬浮面板（戴上头显也能看）

设置面板里打开 **「SteamVR 悬浮面板」** 后，SteamVR 底栏会多出一个 Tracker Battery 小图标，
点开就是一块单列电量面板，不用摘头显、也不用切回桌面：

- 顶部筛选胶囊与软件本体一致：**全部 / 追踪器 / 基站 / 手柄 / 头显**，**全部排最左且默认选中**，
  用仪表盘激光指针点击即可切换；面板语言跟着软件设置走（改语言后约 2 秒内自动重绘）
- 每行：设备名、序列号（弱化灰字），右侧大号电量数字（Bahnschrift 细体）+ 短胶囊电量条；
  追踪器在前，手柄 / 头显 / 基站依次在后，最多显示 8 台，多出来的在右下角标「还有 N 台 · 摇杆上下滚动」
- 设备超过 8 台时，**手柄摇杆上下推就能滚动列表**（推一格翻 3 行），右侧有一根细滚动条表示当前位置，
  切分类自动回到顶部；这是靠 overlay 的 `SendVRDiscreteScrollEvents` 标志把摇杆映射成滚动事件实现的
- 追踪器**充电中**显示蓝色数字，低于 20% 显示红色数字 + 「电量偏低」；右上角有红点提示；底栏图标也会变红
- **基站视图**：显示名称、蓝牙地址和状态（运行中 / 休眠中 / 状态未知 / 连接失败），
  每行状态文字左侧有 **唤醒 / 休眠** 两个按钮。不可用的动作置灰；点击后按钮高亮、状态变「切换中…」，
  成功后立刻更新并重新扫描，失败则短暂显示红色「连接失败」。数据与控制都走软件本体的蓝牙扫描 / 电源接口
- 每 2 秒刷新一次，数据不变也会定期重传刷新「更新于」时间；面板高度随设备数量和筛选自动收缩

实现方式就是 OpenVR 的 **Dashboard Overlay**（和 OpenVR Space Calibrator 那种底栏菜单同一套机制）：
软件以 `VRApplication_Overlay` 身份拉起一个独立的面板进程，用 Pillow 把界面画成 RGBA 位图，
通过 `SetOverlayRaw` 交给 SteamVR 合成。面板进程在工作时自动写 `overlay.pid`，
SteamVR 关闭时会收到 `VREvent_Quit` 自己退出；软件开着时每隔 5 秒检查一次，
SteamVR 一起来就把面板拉起来。**开关状态存在 `settings.json`，下次启动保持**。

> 面板进程由软件拉起，所以要在软件运行期间使用；关掉软件不影响已经打开的面板，直到 SteamVR 关闭。
> 日志在 `%LOCALAPPDATA%\TrackerBattery\overlay.log`。

## 命令行版（不用窗口）

双击 `run.bat`，或：

```bash
python tracker_battery.py                 # 浏览器仪表盘，默认 http://127.0.0.1:8765/
python tracker_battery.py --cli           # 命令行打印一次电量报告
python tracker_battery.py --watch 3       # 命令行每 3 秒刷新
python tracker_battery.py --mock          # 演示模式（假数据，不需要 SteamVR）
python tracker_battery.py --port 9000 --app --no-browser
```

| 参数 | 说明 |
| --- | --- |
| `--port` | 网页服务端口，默认 8765 |
| `--interval` | 后端缓存/刷新间隔秒，默认 1.5 |
| `--cli` | 输出一次电量表格后退出 |
| `--watch SEC` | 命令行持续刷新 |
| `--mock` | 使用演示数据 |
| `--app` | 用 Edge/Chrome 的 app 模式开独立窗口 |
| `--no-browser` | 不自动打开浏览器 |

桌面应用 exe 也支持参数：`--mock` 演示数据、`--no-window` 只起服务、`--selftest 5` 自检。

## 依赖

* Python 3.9+（源码方式）；exe 方式不需要
* `pip install openvr`（Python 的 OpenVR 绑定，本机已安装）
* `pip install pillow`（只有 SteamVR 悬浮面板用：把面板画成位图；打包版已内置）
* SteamVR（已检测到 `C:\Program Files (x86)\Steam\steamapps\common\SteamVR`）
* 窗口用 Edge / WebView2 承载（系统自带，无需安装）

**必须先启动 SteamVR**：追踪器是通过 SteamVR（vrserver）上报电量的，
所以要先启动 SteamVR、追踪器开机并配对成功，再打开本工具。

## 界面说明

* 环形仪表显示每台设备电量：绿（≥50%）/ 黄（20–50%）/ 红（<20%）/ 蓝（充电中）/ 灰（未上报）
* 卡片底部是品牌标识：**VIVE**（蓝色三角标）/ **Tundra Labs**（青绿符号）/ **VALVE**（金色胶囊标，Valve 出品的头显和手柄用）+ 厂商名；
  认不出品牌的设备不显示图标
* 顶部卡片统计：**已连接设备数 / 分类数 / 最低电量 / 低电量台数**
* **已连接设备数、最低电量、低电量始终按全场设备算，不随筛选变化**；
  第二张卡跟着筛选走：追踪器 / 基站 / 手柄 / 头显时显示对应台数，切到「**全部**」时
  自动展开成「设备分类」——`N 追踪器 · N 基站 · N 手柄 · N 头显` 四项并排
* 低于 20% 的设备会在页顶弹出告警条，并列出是哪几台
* 每张卡底部的迷你曲线是该设备本次运行期间的电量变化（可用来观察耗电速度）
* 刷新间隔可切 1.5s / 5s / 15s / 暂停（会被记住），快捷键 `R` 立即刷新，`Ctrl+Q` 退出软件
* 筛选：**全部 / 追踪器 / 基站 / 手柄 / 头显**，**「全部」在最左，打开时默认选中「全部」**
* 筛选**不做持久化**：每次打开都固定在「全部」，不会被上次的选择（或浏览器里的残留值）盖掉
* 卡片排序：追踪器排最前，其次手柄、基站、头显 —— 基站不会再把追踪器挤到后面
* 顶部统计口径：台数 / 最低电量 / 低电量是全局的（跟着筛选变的只有第二张卡）；低电量告警同样基于全部设备
* 基站卡片和追踪器卡片的**底部排版完全对齐**（进度条、页脚同一水平线）：
  基站没有电量曲线，但那块空间仍然占位（`visibility:hidden` 而非 `display:none`），
  所以卡片高度与追踪器一致，四张并排时页脚不会一高一低
* **基站卡片不显示电量**（它插电工作，本就没有电池）：环里换成扫描波图标，
  运行中为绿色脉动、休眠中为灰色静止；状态统一由卡片中部的胶囊显示
  （**运行中 / 休眠中 / 状态未知 / 待扫描 / 切换中**），右上角只标类型
* **基站卡片可单独控制每台的电源（唤醒 / 休眠）**，参考 OVR Lighthouse Manager：
  通过蓝牙 LE 直接对基站下指令，**不依赖 HTC Vive / Valve Index 头显**。卡片底部右侧有两个
  胶囊按钮 ——「唤醒」让电机运转、「休眠」让电机待机（省电、减少磨损、消除高频噪音）；
  左侧是实时电源状态（运行中 / 休眠中 / 待扫描）。基站型号自动识别：
  - **V2 基站**（HTC Vive 2.0 / Valve Index）：服务 `00001523-…-785feabcd124`、特征 `00001525-…`，
    写 `0x01` 唤醒、`0x00` 休眠
  - **V1 基站**（HTC Vive 一代）：写句柄 `0x0035`，`0x1200` 永久唤醒、`0x1201` 60 秒自动休眠
  - 通过基站序列号（`LHB-…`）把 OpenVR 枚举到的基站和 BLE 广播里的基站对上
  - 基站卡片编号（#01、#02…）按列表顺序连续编号，同一批基站每次刷新编号不变
* **关于「运行中 / 休眠中」的可信度**（重要）：
  V2 基站固件（型号 1004、固件 `R:2.2.9259382`）**不提供任何可读的电源状态**——
  电源特征 `00001525` 只有 write 权限，读回恒为 `0x00`；`00001524` 读回的是射频信道；
  私有服务里那个 48 字节可读块在休眠 / 运行两种状态下逐字节相同；广播里也没有状态位。
  因此状态只有两个来源：
  1. **本工具自己下发的唤醒 / 休眠命令**（写方向可靠，结果会持久化到 `base_state.json`）
  2. **SteamVR 的枚举结果**——能被 SteamVR 枚举到的基站一定在运行（休眠的基站不会被枚举）

  这意味着：如果你用**别的途径**（SteamVR 自己的电源管理、手机 App、直接拔插电源）改变
  基站开关，本工具可能显示滞后，直到你在这里点一次唤醒/休眠。此时显示「状态未知」而不是
  猜一个值——宁可承认不知道，也不给假状态。
* **蓝牙服务枚举有重试**：Windows 上同一个基站连接 4 次可能分别返回 6/6/4/5 个服务，
  缺的正好是电源服务。枚举不到时会断开重连再试，避免「一键唤醒 4 台、只显示 2 台运行中」
* **扫描有互斥和短期记忆**：界面每 12 秒触发一次扫描，而单次扫描要十几秒，
  并发扫描会互相抢蓝牙射频导致状态忽有忽无；现在同一时刻只跑一路扫描，其余请求复用结果。
  另外记住最近 90 秒内扫到过的基站，偶发漏扫不会让卡片凭空消失
* **蓝牙独立扫描到的基站单独列出**：即使某台基站没被 SteamVR 枚举（比如刚用免头显模式
  拉起、还没建立追踪），只要它在蓝牙广播范围内，就会作为独立卡片列在「基站」筛选里，
  右上角标签显示「基站 · 蓝牙」以区别于 SteamVR 枚举到的基站。这样**完全脱离 SteamVR
  也能管理全部基站**的开关机。
* **基站控制完全不依赖 SteamVR**：蓝牙扫描是独立于 SteamVR 的常驻任务，即使 SteamVR
  完全没运行、`/api/devices` 返回空，只要电脑蓝牙扫到基站，就会把基站渲染出来并支持
  唤醒/休眠/一键休眠；写入指令直接走 BLE，不经过 SteamVR/OpenVR。此时顶部横幅会提示
  「蓝牙已发现 N 台基站，可直接控制」，而不是误报「无法连接 SteamVR」。
* **一键休眠全部基站**：在「基站」筛选下，筛选栏右侧会出现一个橙色的「一键休眠」按钮，
  一次把蓝牙扫描到的所有基站全部休眠（省电、减少磨损、消除高频噪音）；完成后显示休眠
  成功的台数并自动刷新各卡片状态。仅在该筛选下显示，切到其它筛选自动隐藏。
* 基站卡片 footer 的品牌 logo（如金色 VALVE 标）已表达品牌，因此**不再重复显示厂商名文字**
  （如 "Valve Corporation"），避免视觉上的文字重复；无品牌 logo 的蓝牙独立基站则保留
  「基站 2.0 / 1.0」型号信息。
* 筛选栏只剩筛选 + 更新时间；**外观切换（主题色调）和电池读取频率都收进了右上角的设置面板**，连同两个 SteamVR 开关（免头显模式 / 随 SteamVR 自动开关）
* **追踪器被拿起来移动时，卡片边框会呼吸发光，顶部另起一个「运动中」提示**
  —— 电量/充电徽章照常显示，两者互不占用（充电中同时运动也能都看到）；停下来约 3 秒后消失
* SteamVR 的 `Null Model Number` 占位头显会自动隐藏（它没有电量，显示出来只会占位置）

### 品牌图标

四个品牌的 logo 都已内联进 `ui.html`（base64 透明 PNG），不依赖任何外部文件，打包成 exe 也能直接用。

* VIVE / Tundra 的原图是 900×371 横版（图形 + 文字），只裁出**图形部分**，去掉文字，放进 96×96 画布
* Valve 的原图是 512×512 带大量留白的胶囊标，裁出 414×132 后按宽高比出图（显示 42×14）
* SlimeVR 的 logo 是紫色简笔画笑脸（`^^` 眼 + 笑弧 + 右侧轮廓），从官网 logo 里只裁出**笑脸图形**
  去掉 "SlimeVR" 文字，透明底出图 49×26（显示 32×17，与 Tundra 同 17px 高，保持尺寸一致）
* 匹配规则看 `model + manufacturer`：含 `tundra` → Tundra Labs 标；含 `slime` → SlimeVR 笑脸标；
  含 `vive` / `htc` / `valve` → VIVE 三角标（所以 Valve 的基站、Index 头显也用 VIVE 标）
* 金色 VALVE 胶囊标（`.brand.valve`）的样式与数据还留在文件里，只是 `display:none` 不启用，
  想切回去改一行 `brandOf()` 即可
* 浅色主题下 VIVE 的浅青在白底上偏淡，单独加了 `filter:brightness(.88) saturate(1.3)` 压深一点；
  SlimeVR 的紫色笑脸同样加 `filter:brightness(.88) saturate(1.15)` 让白底下更清晰
* 尺寸：VIVE 19×17、Tundra 26×17、SlimeVR 32×17、Valve 42×14，都和 11.5px 的厂商名垂直居中对齐；
  厂商名过长时自动省略，不会把图标挤掉

### 启动 / 退出动画

* **启动（极简流光）**：窗口打开后先显示一段启动画面：没有图标，画面正中只有 `Tracker Battery Tools` 字标
  淡入上浮、字距由宽收窄，一道淡蓝高光从左到右扫过文字；下方依次出现「正在读取设备…」（随界面语言）和一条细线，
  线内有一小段蓝色流光往复。首屏数据到达后（最短展示约 0.8 秒，最多等 2.6 秒兜底）启动画面淡出，
  主界面的标题、统计卡、筛选栏、卡片区依次上浮淡入；入场动画只在打开时播一次，之后的数据刷新只更新数字，不会重播
* **退出**：设置面板底部固定有「**退出软件**」按钮（快捷键 `Ctrl+Q`）。点击后设置面板收起，主界面整体
  轻微上浮、模糊并淡出，约 0.4 秒后关闭窗口；同时用 `POST /api/quit` 通知后台进程立即退出，休眠基站不用再等
  75 秒心跳超时
* 如果页面是在普通浏览器标签页里打开（浏览器不允许脚本关窗），会改由桌面端把窗口关掉并退出；
  直接点窗口右上角 × 关闭时浏览器会立刻销毁窗口，此时由系统自带的窗口关闭动画生效，页面内无法插入退场动画
* 系统开启了「减弱动态效果」（`prefers-reduced-motion`）时，动画会跳过，只保留必要的显示 / 隐藏

### 外观：iOS 风格 + 白天/夜晚

整体按 iOS 视觉语言做的：系统字体（SF / PingFang）、白色或 `#1C1C1E` 大圆角卡片、
系统色（`#34C759` / `#FF9500` / `#FF3B30` / `#007AFF`，深色用 `#30D158` / `#FF9F0A` / `#FF453A` / `#0A84FF`）、
iOS 分段控件与开关。滚动条也统一成跟随主题的细胶囊（透明轨道、无上下箭头、悬停加深）。

右上角三段「浅色 / 深色 / 自动」：

| 选择 | 行为 |
| --- | --- |
| 浅色 | 固定浅色（`#F2F2F7` 底 + 白卡） |
| 深色 | 固定深色（纯黑底 + `#1C1C1E` 卡） |
| 自动 | 跟随系统外观，系统切换时实时跟随（默认） |

选择会记在 `localStorage` 里，下次打开沿用。主题值在 `<head>` 里就用内联脚本设好，
所以不会出现"先白闪一下再变深色"。

### 刷新不闪烁是怎么做的

旧版每次轮询都 `grid.innerHTML = ...` 整块重建，配合卡片的入场动画，看起来一直在抖。
现在改成**按设备序列号复用卡片节点**的增量更新：

* 卡片只建一次，之后只改数字文本、环的 `stroke-dashoffset`（带 CSS 过渡）、进度条宽度
* 数据没变化时，DOM 一个节点都不动 —— 用 `MutationObserver` 实测：连续 6 次轮询，`childList` 变化 **0 次**
* 电量变化才记曲线点（旧版每次轮询都灌一个点，曲线会被无意义地填满）

### 数字口径

* 顶部「已连接 · N 台设备」与统计卡的设备数是同一份数据（都已排除占位头显）
* 「追踪器」按 `ETrackedDeviceClass_GenericTracker`（值 3）统计，基站是 `TrackingReference`（值 4）

## 实现原理

通过 OpenVR 运行时读取追踪设备的属性：

```
IVRSystem::GetFloatTrackedDeviceProperty(deviceIndex, Prop_DeviceBatteryPercentage_Float)
IVRSystem::GetBoolTrackedDeviceProperty (deviceIndex, Prop_DeviceProvidesBatteryStatus_Bool)
IVRSystem::GetBoolTrackedDeviceProperty (deviceIndex, Prop_DeviceIsCharging_Bool)
IVRSystem::GetDeviceToAbsoluteTrackingPose(...).vVelocity / vAngularVelocity
```

基站的「运行中 / 待机」来自 `IVRSystem::GetTrackedDeviceActivityLevel`：
返回 `k_EDeviceActivityLevel_Standby(3)` 视为待机，其余视为运行中；读不到时按「在线即工作」处理。
「持续供电」的判断很直接 —— 基站断电后会从 SteamVR 设备列表里消失，**能枚举出来就说明已通电**。

「运动中」就是靠最后这一项判定的：线速度 > `0.12 m/s` 或角速度 > `1.0 rad/s` 即视为在动
（纯旋转时线速度可能是 0，所以两个条件都要看）。静止时实测速度在 `0.00–0.06 m/s`
之间的噪声水平，不会误报。命中后保持 2 个采样周期（约 3 秒），避免提示一闪而过。

电量以 0.0–1.0 浮点返回，乘以 100 即为百分比；同时读取
`Prop_ModelNumber_String` / `Prop_SerialNumber_String` / `Prop_ManufacturerName_String`
来区分 VIVE Tracker 与 Tundra Tracker。设备分类来自 `GetTrackedDeviceClass`
（4 = 追踪器，2 = 手柄）。

程序以 `VRApplication_Utility` 身份初始化，不会抢占渲染、不影响正在运行的游戏。
界面是一个本地 HTTP 服务（随机端口，仅 127.0.0.1 可访问）渲染的单页。

## 常见问题

**提示「SteamVR 未运行」**
先启动 SteamVR（或 SteamVR 已启动但 `vrserver.exe` 未起来，等它初始化完成），然后点「刷新」。
程序会先检查 `vrserver.exe` 进程，避免误启动 SteamVR。

**某台设备显示「未上报 / --」**
说明该设备没有实现 `Prop_DeviceBatteryPercentage_Float`。常见情况：
VIVE Tracker 1.0 部分固件、某些第三方/虚拟追踪器（如 SlimeVR 虚拟 tracker）、
以及用 USB 线连接而非 dongle 无线连接的设备。这属于设备侧限制，不是工具问题。

**Tundra 电量一直是同一个数值**
SteamVR 对第三方追踪器的电量属性刷新频率较低（通常几十秒到数分钟才更新一次），
插着充电线时也常常报 100%。想看趋势就拉长观察卡片底部的曲线。

**窗口太大 / 太小**
窗口尺寸会被 Edge 记住，下次沿用；界面里可用 `Ctrl` + `+` / `-` 缩放。

**端口被占用 / 想看有没有在跑**
`%LOCALAPPDATA%\TrackerBattery\instance.json` 记录了端口；删掉它即可强制新起一个服务。

**想改低电量阈值**
修改 `tracker_battery.py` 里的 `LOW_BATTERY = 0.20`（0.20 即 20%），
以及 `ui.html` 脚本开头的 `var LOW = 20;`，再用下面的命令重新打包。

## 文件

* `tracker_battery.py` —— 主程序：OpenVR 读取、HTTP 服务、命令行模式
* `vr_overlay.py` —— SteamVR Dashboard 悬浮面板（Pillow 渲染 + OpenVR Overlay）
* `app.py` —— 桌面应用入口（单实例、窗口、看门狗、跟随 SteamVR 的守候进程、日志）
* `ui.html` —— 仪表盘界面（无外部依赖，品牌 logo 以 base64 内联；可直接双击预览，预览时为演示数据）
* `assets/make_icon.py` —— 生成 `icon.ico` / `icon.png`
* `启用跟随SteamVR.bat` / `取消跟随SteamVR.bat` / `查看跟随状态.bat` —— 守候开关
* `免头显看电量.bat` —— 不开头显、不开 SteamVR 界面直接看电量
* `run.bat` —— 源码方式启动（没有 exe 时用）
* `dist/TrackerBattery/` —— 打包产物（onedir 结构：`TrackerBattery.exe` + `_internal/` 依赖目录）
* `installer/` —— 安装器：`setup.spec` 把整个 `dist/TrackerBattery` 内嵌成单文件 `TrackerBattery-Setup.exe`

## 从源码构建

依赖：Python 3.9+、`pip install openvr bleak pyinstaller`。

```bash
# 1. 主程序（onedir，产物在 dist/TrackerBattery/）
python -m PyInstaller TrackerBattery.spec --noconfirm

# 2. 安装包（可选，产物在 installer/dist/TrackerBattery-Setup.exe）
cd installer
python -m PyInstaller setup.spec --noconfirm
```

> **为什么是 onedir 而不是 onefile**
> 早期用 `--onefile`，单文件会在启动时把依赖解压到临时目录，部分机器上会报
> `Failed to start embedded python interpreter`。改成 onedir 后依赖常驻 `_internal/`，
> 不再有自解压环节。安装包仍是一个 exe，用户侧无差别。

## 发版与软件内更新

软件内置「检查更新 + 跳转 Booth 下载」，下载入口指向 Booth。因为 Booth 的下载链接
需要登录 + 已购买、无法匿名自动下载，所以「下载」这一步交给用户在 Booth 完成：

* 版本信息放在仓库根目录的 **`latest.json`**，软件「检查更新」时读它：
  `https://raw.githubusercontent.com/skear-real/lighthouse-tracker-battery-tools-none-hmd/main/latest.json`
* `latest.json` 三个字段：
  * `version`：最新版本号（和 `app.py` 的 `APP_VERSION` 比数字大小，如 `1.4.1`）
  * `booth_url`：Booth 商品页链接，用户点「前往 Booth 下载」时用系统浏览器打开
  * `notes`：更新说明，显示在界面「软件更新」区
* 发版流程：改 `app.py` + `installer/setup.py` 的 `APP_VERSION` → 在 Booth 后台更新文件 →
  改仓库里的 `latest.json`（version 写新号、booth_url 指到当前商品页、notes 写说明）→ push 到 main
* 检查走 raw.githubusercontent.com，无需 token、无 API 限流；国内网络较慢时已做 8 秒超时 +
  静默降级，查不到就跳过、不打扰用户

## 文件校验

当前版本安装包（`TrackerBattery-Setup.exe`）：

| 项 | 值 |
| --- | --- |
| 版本 | 1.1.1 |
| 大小 | 42,847,627 字节 |
| MD5 | `cfd082b7234c00570da8e1be7acb5544` |

内嵌主程序 `TrackerBattery.exe`：

| 项 | 值 |
| --- | --- |
| 大小 | 4,087,047 字节 |
| MD5 | `39971b40c425c0d6ad66f6d4a578e2fc` |

校验方法（Windows）：

```powershell
Get-FileHash .\TrackerBattery-Setup.exe -Algorithm MD5
```

> **注意**：PyInstaller 的 onefile 模式会把构建时间戳写进包里，所以
> **同一个版本的安装包每次构建出来的 MD5 都会不同**。上表的 MD5 只对应
> 本仓库 Releases 里发布的那个具体文件；你自己从源码构建时数值一定不一样，
> 这不代表文件有问题。判断内容是否一致请比对内嵌主程序的 MD5。

