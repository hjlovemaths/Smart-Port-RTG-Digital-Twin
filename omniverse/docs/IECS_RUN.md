# 启动 IECS

在网页管理员会话中打开「IECS 账号」，设置调度员账号。该账号从
`/login` 登录后进入 `/iecs?spectator=1`，可看港区画面并操作 IECS 工作台。
点击「启动仿真」后选择流程并提交订单。「任务与载箱」中每条订单的「聚焦」可定位到指定订单。
也可在 Agent 输入「聚焦第 4 条任务」或「聚焦 IECS-00004」。外车还在候场时镜头先对准闸外候场点，入场后跟随该车。
继续前会检查场景，
「更早事件」按数据库顺序翻页。工作台运行在 Kit 的场景会话中，刷新页面可继续查看同一轮仿真。
港区画面下方居中的 Agent 输入框可用中文查询进度、箱位和设备状态，或切换到当前作业及指定集卡视角。
点击输入框上方的 Settings，填写公网 HTTPS 模型接口、模型名称和 API Key。
模型配置与对话随 IECS 当前登录会话保存。切换服务商时，请填写新服务商的 Key。
派单及流程控制使用工作台已有入口。

## 真实 IECS 调度

登录 IECS 工作台，选「真实 IECS 调度」并点「开启接入」。操作员继续使用
同一网页的三维画面和视角控制。真实模式由外部 IECS 下发设备任务和车辆
报到，数字港区执行动作并回传阶段，面板显示设备编号、箱号、实际归属和
收发消息。未完工的模拟任务需要先完成或复位。接入期间原模拟派单被锁定。

开启真实模式后，可在「数字场景速度」选择 1×、5×、10× 或 20×。倍率只作用于
数字设备与集卡的运动和仿真计时，IECS 心跳、报文时间戳、许可及回执仍按实际时钟。
展开「IECS 收发报文」可按方向查询本轮最近 100 条业务报文，查看请求与响应正文、
实际收发时间和 HTTP 状态。勾选「包含心跳」可同时查看最近 30 条心跳。报文随
本轮接入保留在内存中，关闭接入后清空。

首版在当前 6.6 船图上用 STS_01、主 RTG 和一辆指定内集卡作业。每轮接一条
20 尺卸船任务，源位须为 STS_01 可达的顶层结构箱，目标须为场景可达的
空闲第 1 排第 1 层。任务用 `oisVlocation` 绑定实际船图编号，以
`soaTcntrPos` 指定场箱位，支持 `3C0111`、`3C/001/R1/T1` 等格式。
当前船图是结构示意箱，三维箱号由 IECS 指令绑定。集卡在 Kit 路网中行驶，
IECS 在靠岸和靠场时分别发送粗停和精停确认。持续运行业务时需另接车队接口。
20 尺单箱固定放在集卡靠车头的前仓。岸桥与 RTG 的集卡停位按前仓校准，
集卡驶入堆场后，RTG 在目标贝位取箱、横移及落箱。
进出岸桥时按车道方向选择引桥，并根据当前场景中的岸桥支脚和车身包络检查路线。
候选通道受阻时改走其他可用引桥，全部受阻时在当前安全位置等待。

### 外高桥 Kit 接入

打开 `Waigaoqiao_Kit.usda`，在 IECS 工作台选「真实 IECS 调度」→「开启接入」。
每轮核验一条 40 尺 `DSCH` 卸船单，源箱位和目标样例见工作台。桥吊使用配置的
`STS01` 至 `STS16` 对应的数字设备，场桥使用 `RTG06`，目标为其 `1C46` 的可达空闲地面排位。
内集卡按 `SMARTPORT_IECS_TRUCK_NUMBER` 选择外高桥停车位 1–12，车辆类型设为 `ITK`。
本地可用 `python services/iecs_test_peer.py` 走协议闭环，配置了令牌时传入 `--token`。

现场接入前在启动 Kit 的 PowerShell 中设置下方设备编号、监听 IPv4、允许的来源 IPv4、
IECS 回调源地址和双方约定的 `X-IECS-Token`。外高桥非环回联调要求令牌以及各端实际 IPv4。
IECS 投递到 Twin 的 `/process`，Twin 回调 IECS 的 `/process` 和 `/landBoxApply`。
外高桥 RTG `215` 报文标记坐标无效，现场经纬度须用独立的设备遥测来源校验后接入。
业务来报写入数字孪生影子库，数字设备动画与虚拟落箱由 Kit 会话驱动。

### 同步数字孪生库存和设备姿态

外部系统向网页服务发送 `POST /api/admin/shadows/digital-twin/sync`。在 Kit 启动环境设置
`SMARTPORT_TWIN_SHADOW_TOKEN`，调用方使用 `Authorization: Bearer <令牌>`。事件示例：

```json
{"source":"tos","event_id":"inventory-109","sequence":109,
 "containers":[{"id":"PORT-BOX-109","container_no":"TEST0000001","yard":"1C","bay":46,"row":2,"tier":1,"size_ft":40}],
 "devices":[{"id":"RTG_06","position_m":[100,250,0],"frame":"waigaoqiao-enu-m"}]}
```

同一来源可用 `sequence` 防乱序。同一事件重传须保持内容相同。移箱时以相同 `id` 上报新箱位，
离场时上传 `remove_container_ids`。20 尺箱使用奇数贝，40 尺箱使用偶数贝。设备在只有轴值时
可提交 `axes_m` 和对应坐标系。管理员「影子系统」默认打开仿真库存，可切换查看数字孪生数据。

### 本机跑一单

默认数字设备入口为 `http://127.0.0.1:48731/process`，IECS 回调服务为
`http://127.0.0.1:48732`。开启接入后，在项目目录运行本地联调端：

```powershell
python services/iecs_test_peer.py
```

该脚本用面板给出的一个可用箱位走完整 HTTP 协议。运行过程可点「聚焦作业」。
任务结束后关闭接入，再次开启即可重跑。关闭会恢复数字场景，外部联调的事件
保存在 `outputs/iecs/external.sqlite3`。在收到拒绝许可或通信故障时，画面
停在当前状态，操作员可确认「结束本轮并恢复场景」，上游指令应独立核对。

### 本机 AIV 单票联调

用 `start_webrtc_balanced.cmd` 或 `start_webrtc_headless_2k.cmd` 启动旧版演示场景时，默认启用 AIV 模式。
外高桥 `Waigaoqiao_Kit.usda` 默认启用 ITK 模式，启动前可通过 `SMARTPORT_IECS_VEHICLE_TYPE` 显式配置。
工作台「真实 IECS 调度」开启接入后，运行 `python services/iecs_test_peer.py --pilot`。
脚本先核对三台设备编号，再走 AIV 报文流程。AIV 模式默认将 `STS01`、`RTG05`、
`AIV01` 映射到场景的 STS_01、主 RTG（5 号场）和 AIV 1。默认 ITK 模式沿用原路径。

首轮接一票 20 尺卸船入堆。车辆侧处理双向心跳 `410/411`、作业下发和回执
`412/413/414`、状态上报 `418`、两端对位 `425/427/419/428` 与作业结果 `417/414`。
本地联调端根据车辆的到位回报转发岸桥和 RTG 的对位确认，仍须等两台吊机各自放行。
路线、速度与坐标沿用 Kit 数字场景。现场地图下发、交通管控和实体设备控制需要分别联调。

### 工作台主动派单到边缘设备

双击项目根目录的 `start_iecs_device_services.cmd`，会分别打开 STS01、RTG05 和 AIV01 三个窗口。
也可以在三个 CMD 中分别运行以下命令。

| 设备 | 本机端口 | 启动命令 |
| --- | --- | --- |
| STS01 | 48743 | `python -u services/iecs_device_service.py STS01` |
| RTG05 | 48744 | `python -u services/iecs_device_service.py RTG05` |
| AIV01 | 48745 | `python -u services/iecs_device_service.py AIV01` |

三个窗口显示边缘设备已启动后，在网页「真实 IECS 调度」中点「开启边缘设备接入」，
再点「派发卸船任务」。工作台 IECS 分别向三个设备的 `/process` 下发指令。设备进程
维护各自的工单及状态，向工作台的 48736 端口主动回报。网页「IECS 收发报文」汇总两个
方向，场景按回执推进一票 20 尺卸船入堆。每个 CMD 只显示本设备的报文和 HTTP 回执。

在 `omniverse/config/iecs_edge_devices.json` 的 `devices` 中登记新编号和独立端口，
即可用同一个命令启动更多 STS、RTG 或 AIV 实例，例如登记后运行
`python -u services/iecs_device_service.py RTG06`。工作台下次开启边缘接入时读取清单，
能汇总已登记设备的心跳。本轮卸船的场景映射使用 STS01、RTG05 和 AIV01。

旧版外部 IECS 联调沿用「开启接入」和 `iecs_test_peer.py --pilot`。使用旧版独立报文
转发窗口时，设备命令须带 `--relay`，再启动 `iecs_test_peer.py --pilot --device-services`。

### 配置实际联调端

在启动 Kit 的 PowerShell 会话中配置，以下为变量名及含义。

| 环境变量 | 默认值 | 用途 |
| --- | --- | --- |
| `SMARTPORT_IECS_BIND` | `127.0.0.1` | Twin 监听及回执通告 IPv4 |
| `SMARTPORT_IECS_PORT` | `48731` | Twin 设备入口端口 |
| `SMARTPORT_IECS_CALLBACK` | `http://127.0.0.1:48732` | IECS 回调服务 HTTP(S) 源地址 |
| `SMARTPORT_IECS_PEER` | 回调地址的 IPv4 | 允许投递到 Twin 设备入口的来源 IPv4 |
| `SMARTPORT_IECS_QC` | `STS_01` | 实际 IECS 使用的桥吊编号 |
| `SMARTPORT_IECS_RTG` | `RTG` | 实际 IECS 使用的 RTG 编号 |
| `SMARTPORT_IECS_VEHICLE` | `ITT-001` | 实际 IECS 使用的车辆编号 |
| `SMARTPORT_IECS_VEHICLE_TYPE` | 外高桥 Kit 为 `ITK`，旧版 WebRTC 演示场景为 `AIV` | 可选 `AIV` 或 `ITK`，AIV 模式的默认设备编号为 STS01、RTG05、AIV01 |
| `SMARTPORT_IECS_TRUCK_NUMBER` | `1` | 车辆编号对应的场景集卡，1–20 |
| `SMARTPORT_IECS_TOKEN` | 空 | 双方约定的可选 `X-IECS-Token` 请求头 |

多数请求走 `POST /process`。设备消息回调到预配置的 IECS 服务，
桥吊放箱申请用独立的同步 `POST /landBoxApply`。本轮协议顺序如下。

1. IECS 下发桥吊 `114`，Twin 回 `115`。IECS 用 `120` 报到，数字集卡驶向岸边。
2. 岸桥交接点就绪后，IECS 用 `123` 报粗停，Twin 回 `126`、`117`。IECS
   再用同一引导序号报精停，桥吊取箱并向 IECS 申请 `173` 放箱许可。
3. 放箱及抬升完成后，Twin 用 `116` 分别上报可驶离和已执行。收到 `211` RTG
   任务及 `219` 车辆报到后，集卡载箱驶往指定贝位。
4. RTG 用 `220/221/214` 完成对位，`234/235` 确认 RTG 换贝后执行落箱。
   Twin 用 `213` 上报实际落位，单独发送 `225` 放行并等待 `226`，再让空车归位。

桥吊 `129` 和 RTG `215` 周期上报，RTG 经纬度沿用当前港区演示坐标。实际接入
应先确认双方编号、箱位编码、对位报文、回调响应及坐标标定。此功能使用 Kit 内的
数字设备，运行只有场景会话状态，重启后需重新联调。实机 PLC 和 TOS 关单属于独立接口。

## 模拟调度

### 单票作业复盘

- 在「任务与载箱」点击订单右侧的「复盘」，或在「单票作业复盘」输入订单号、选择模拟或真实联调来源并查询。相同订单号在复位或重启后可能再次使用，默认查询最新记录，可在「记录批次」切换同一编号的历史记录。
- 时间线以建单时刻为零点，使用调度器的仿真秒。派车前排队、派车后累计等待以及每段已记录的等待分别显示。旧记录可查看已保存的派车、交接、完工等事件，细分等待原因须由新版记录产生。每次查看最近 240 条单票事件。
- 工作台 Agent 可询问「复盘 IECS-00001，告诉我它在哪一步等待，并打开时间线」。管理员 Agent 也可按订单号在对话中查询。
- 有遥测采样的时间线节点会显示「设备遥测」。遥测来自数字场景，包含作业阶段、等待原因、集卡位置和估算速度、箱子归属及交接时可用的设备轴位。长时段按每 60 实际秒分段，拖动滑块可查看不同采样点。
- 遥测保存在 `outputs/iecs/order_evidence.sqlite3`。现行复盘只采集数值，既有数据库中的历史画面保留。重启 Kit 后生效。

「混合作业（5 单并行）」会一次提交五种标准流程。也可以连续提交单个流程。
同一时刻最多派出 5 辆车，共用 STS_01 和 RTG。路线、作业车道或设备冲突时，
车辆就地或在闸外候场，条件满足后自动继续。订单完成事件记录派车到完工的
仿真耗时及其中的等待时间，暂停期间不计入仿真耗时。

默认 `smart_port.usda` 的 6.6 船图使用可达的 20 尺结构箱进行演示，
岸桥及 RTG 吊具匹配到 20 尺。网页账号访问通过现有登录服务鉴权。

## Kit 原生面板

在已打开 `smart_port.usda` 的 Kit 中打开 Window → Script Editor，执行：

```python
import runpy
launch = runpy.run_path(r'D:/dnt/project/Smart Port RTG Digital Twin/omniverse/scripts/iecs_launch.py')['launch']
iecs = launch()
```

IECS 面板采用英文显示，提供五种标准流程和混合作业、暂停、继续、复位、1/5/10/20 倍率、
聚焦任务。点击流程提交一单，系统按可用车辆数量派车。
Mixed Workload 同时提交卸船、装船、进场落箱、提箱出场、场内转栈五单。
空闲内部车辆按距离选车。
外车使用 EXT 独立资源，进场任务从载箱车开始，出场任务载箱通过闸口。

统一入口按绝对路径加载新增模块，避免 Kit 导入缓存导致找不到文件。
重复执行 `launch()` 只显示现有面板，不重置任务。需要加载新代码并清空演示时，
明确执行 `iecs = launch(restart=True)`。这不是断点恢复：应用重启后不恢复旧任务。
Check Scene 检查箱子身份、位置、尺寸、朝向、载箱归属以及贝位元素；
Resume 在检查失败时拒绝继续，不擅自修复或清空现场。

按钮对照：Ship to Yard=卸船入场，Yard to Ship=堆场装船，
Gate In / Drop Box=外车落箱，Gate Out / Pick Box=外车提箱，
Yard Transfer=转栈，Mixed Workload=混合作业；Pause/Resume/Reset Demo
分别是暂停/继续/复位，Focus Task 聚焦当前任务。

本机接口：GET `http://127.0.0.1:48730/health` 和 `/state`；POST `/command`。
提交 JSON 示例：`{"action":"submit","flow":"unload","request_id":"demo-001"}`。
其他流程为 `load`、`gate_in`、`gate_out`、`transfer`。
控制 action 为 `mixed`、`pause`、`resume`、`speed`（value=1..20）、`reset`。
HTTP 202 表示已入队；结果和拒绝原因从 `/state` 的 events 获取。
同一 request_id 在本次会话内幂等。

事件和最近快照写入 `outputs/iecs/iecs.sqlite3`。
重启当前版本建立新的演示会话，尚不恢复执行中的任务；历史事件保留。
可通过 `iecs.close()` 关闭，恢复本次场景会话前的车辆状态。

当前已实现的是运动学演示版：01–20 真正移出/返回原停车位，编号随车。
Ship to Yard 使用 STS_01 的机械轴与吊具。6.6 场景使用顶层结构箱，
旧场景可继续从 `Model/ShipContainer179` 取箱。流程包括抬升净空、对准、下降、锁定、
带箱提升、横移到集卡、放箱、解锁和吊具抬升；收到动作完成后才放行车辆。
它使用场景箱位和现有吊具。每轮同一船箱只分配给一个订单，复位后可重演。
卸船入场同时接入主 RTG 的大车、小车、吊具升降与绳索：抬升净空、
对准集卡、下降锁箱、提升、横移至空闲箱位、落箱解锁并抬升。
目标位按场景实际可见库存检查，遇占用自动寻找空闲地面箱位。
岸桥装箱后沿当前车道方向到下一路口离场；折线路口使用连续圆滑转弯。
其他流程仍使用独立模拟库存，没有 PLC 反馈。
系统按路线预留通行空间。互不冲突的路线可同时放行，重叠路线等候。
路线为明确的有向折线，尚未进行重型车辆转弯扫掠或精确场景障碍验证；
不能把本版运行结果当作真实设备安全验证。

验收命令：

```powershell
python -m pytest tests/test_iecs_core.py -q -p no:cacheprovider
& 'D:/Software/kit-app-template/.packman/chk/python/3.12.13+nv3-windows-x86_64/python.exe' tmp/run_sts_usd_tool.py omniverse/scripts/verify_iecs_scene.py
```
# Real Yard to Ship demo

After reloading the IECS Python module, use **Reset Demo**, then **Yard to Ship**.
The adapter selects an accessible row-1 top-level 40ft container in the primary
RTG corridor. The real RTG puts it on the trailer; lane-directed transport takes
it to STS_01; the real STS places it on the existing ShipContainer179 stack.
No substitute container is spawned. All movement stays in a reversible session
layer, without changing the production inventory JSON. This is a single-order
kinematic demonstration, not a production vessel stow plan or full collision
planner. Mixed Workload reuses the vacated ship slot after unloading.

Gate In creates a declared incoming cargo instance on the external trailer at
the gate, then the real RTG unloads it into an unoccupied yard slot. Gate Out
and Yard Transfer select existing accessible top-level row-1 cargo, using the
real RTG to load the truck. Departed external cargo is hidden only after exit.
All of these are reversible visual demos, without production inventory writes.

Headless verification: run `verify_iecs_load.py` with the project's USD runtime.

