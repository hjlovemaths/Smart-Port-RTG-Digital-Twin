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

打开 `waisi.usda` 或 `Waigaoqiao_Kit.usda`，在 IECS 工作台选「真实 IECS 调度」→「开启接入」。
每轮核验一条 40 尺 `DSCH` 卸船单，源箱位和目标样例见工作台。桥吊使用配置的
`STS01` 至 `STS16` 对应的数字设备。默认从当前场景选择可见、可达且有空箱位的场桥。
`waisi.usda` 的默认路线使用 `RTG_1D`，目标为 `1D048/R1/T1`。
可用 `SMARTPORT_IECS_RTG` 指定其它已标定的场景设备，工作台会显示实际设备和箱位。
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
`http://127.0.0.1:48732`。

在 `waisi.usda` 或 `Waigaoqiao_Kit.usda` 的工作台点「真实 IECS 调度」→「开启接入」后，
可双击项目根目录的 `start_iecs_visual_test.cmd`。脚本根据工作台当前给出的设备和箱位派一票，
上一票完成后，关闭接入再开启即可重跑。脚本读取本机环境变量 `SMARTPORT_IECS_TOKEN`，并保留终端进度和结果。

也可在项目根目录的 PowerShell 窗口运行同一脚本。

```powershell
.\start_iecs_visual_test.cmd
```

该脚本用面板给出的一个可用箱位走完整 HTTP 协议。运行过程可点「聚焦作业」。
任务结束后关闭接入，再次开启即可重跑。关闭会恢复数字场景，外部联调的事件
保存在 `outputs/iecs/external.sqlite3`。在收到拒绝许可或通信故障时，画面
停在当前状态，操作员可确认「结束本轮并恢复场景」，上游指令应独立核对。

### 本机三维五单联动

单人运行五单时，用项目根目录的 `start_iecs_high_fps.cmd` 启动 Kit，再用 IECS 账号登录工作台。
此入口为 IECS 预留一条主视频流，固定三维视口与视频均为 1920×1080，使用 DLSS 质量档，默认请求 60 FPS，关闭三个公共观众流。
要使用原来的帧率上限，可运行 `.\start_iecs_high_fps.cmd --fps 120`。工作台上的「视频呈现」显示浏览器实际呈现帧率和接收分辨率。
需要管理员和观众同时看画面时，可使用原来的 `start_webrtc_balanced.cmd`。

打开 `waisi.usda`，在 IECS 工作台选「真实 IECS 调度」→「开启五单接入」。
界面列出五组设备及各自的船箱位和堆场目标。五组均就绪后，双击项目根目录的
`start_iecs_visual_5_test.cmd`，或在根目录运行 `.\start_iecs_visual_5_test.cmd`。
脚本一次提交五票 40 尺卸船任务，五组共用本机回调端口 `48732`。

五组使用 `STS_01` 至 `STS_05`、`WQ-ITT-01` 至 `WQ-ITT-05`，分别对应
`RTG_1D`、`RTG_1B`、`RTG_1A`、`RTG_1E`、`RTG_1F`。五票在同一场景内调度，遇到冲突路段
或停车场通道占用时按顺序放行。五单模式默认 10×，可在「数字场景速度」调整。
可在「任务与载箱」点任一票的「聚焦」。全部完成后关闭接入，再开启即可重跑。

### 76 台边缘设备五类作业联测

**共享 2K 画面**可从项目根目录运行 `start_webrtc_2k_jobs.cmd`。它会打开外高桥场景，启动 76 台数字设备并等待作业指令。使用 admin 登录 `http://127.0.0.1:8011/`，主画面目标为 2560 × 1440、60 FPS。需要同时操作 IECS 时可在 `http://localhost:8011/` 用调度员账号登录，观众流目标为 30 FPS。两个地址使用独立登录会话。等设备就绪后执行 `start_iecs_edge_76_jobs.cmd`，无需再点开启接入。共享版和专用版使用相同的服务端口，一次启动其中一种即可。

共享作业入口使用 Fabric 渲染动态实例、DLSS 质量档及简化的二次照明。排查显卡兼容性时，可以在启动命令后加 `--usd-scene-delegate`。主画面、调度员视频和三维动作更新分别计时。判断卡顿时请同时查看帧间隔与实际动作更新。

作业用车沿用停车区的车体原型。20 尺 RTG 吊具保留中央滑轮架，只收回两侧伸缩段。视觉绳径为 RTG 60 毫米、STS 80 毫米，不改变载荷、设备行程和交接高度。

**IECS 专用画面**按以下步骤启动。

1. 双击 `start_iecs_high_fps.cmd` 或其桌面快捷方式，以 IECS 账号登录。在外高桥工作台选择「真实 IECS 调度」→「76 台五类作业接入」。等 16 台桥吊、30 台 RTG、20 台 ITK 和 10 台 AIV 在线。Kit 关闭时也可运行 `start_iecs_high_fps.cmd --start-edge-jobs` 打开工作台并等待派单。
2. 双击项目根目录的 `start_iecs_edge_76_jobs.cmd`。这个脚本作为 IECS 调度方，通过每台设备的 HTTP 端口下发任务，并监听设备主动发来的回调。仅打开网页时，设备保持待命。
3. 在工作台查看各单的箱号、进度、设备及阶段。脚本结束时会输出完工单数和回报完工的设备数，并将逐单报告写入 `outputs/iecs/edge_jobs/<批次号>.json`。重新运行脚本会发起新一批测试。

观察流畅度时，在全港和聚焦工单两个视角分别看「三维动作更新」和「帧间隔 P95」。前者只计入姿态发生变化的帧，车辆停等时可能偏低。P95 越小，慢帧的间隔越短。「视频呈现」可能包含重复帧。IECS 专用质量档保留设备模型和输出分辨率，减少间接光反弹次数与反射计算量，关闭运动模糊和景深。首次派单或路网计算代码变更后会重新计算路线缓存。

20× 作业也使用上述入口，无需调整画质或并发单数。派单后，工作台会预先计算停车场出口及返场分段的冲突范围，并在「正在准备交接箱模型」阶段分帧加载交接箱和外集卡。未获准进场的外集卡保持隐藏，不占用闸口。评估运行中的卡顿时，从首车实际移动后开始取样，单独记录作业准备耗时。

默认批次共 34 单。下表中的作业码来自本项目的桥吊、RTG 和 AIV 接口手册。

设备端口与三维场景并行启动。工作台按实际贝位预先计算默认批次的路线，派单时复用起终点一致的路段。若立即运行脚本，面板会显示当前准备阶段。派单后，两列场内集卡可以沿停车场的两条同向车道驶出，分别汇入园区道路。同道跟车保留 5 米间距，倒车入位、交叉和并道时按实际占用让行。返场路线有安全候车点时，车辆先开到入口上游，再申请进入倒车区。在它驶回的途中，停车场可继续发车。「已接单待出车」显示仍在起点等待的车辆和原因，各任务行显示对应的等待详情。

| 流程 | 单量 | 设备与交接顺序 |
| --- | ---: | --- |
| 卸船入场 | 8 | 桥吊卸船 → 场内车转运 → RTG 入堆，作业码 `DSCH` |
| 堆场装船 | 8 | RTG 提箱 → 场内车转运 → 桥吊装船，作业码 `LOAD` |
| 外车进场落箱 | 2 | 外集卡带箱到场 → RTG 收箱，RTG 作业码 `16` |
| 外车提箱出场 | 2 | 外集卡到场 → RTG 装车 → 外集卡出场，RTG 作业码 `02` |
| 场内转栈 | 14 | 源 RTG 提箱（`61`）→ 场内车转运 → 目标 RTG 落箱（`62`） |

工作台初始停车场和作业时使用同一份混编车队名单。设备管理里的名称优先，未填写名称时使用编号。每轮派单使用同一组名称完成任务、回报和确认。名称要能唯一识别设备，批次中途改名在下一批生效。

查询本机 `http://127.0.0.1:48672/state` 的 `devices`，按 `machNo`、`machType`、`port` 发送报文。岸桥类型为 `QC`，场桥为 `RTG`，场内车为 `ITK` 或 `AIV`。例如 STS_01 命名为 H101 后，派单的 `machNo` 和 `soaStsId` 都用 H101。内部 `id` 用于路线、工单和端口映射，保留原始调度槽位。

设备端按 JSON 接收 `POST /process`。桥吊下发、接单、执行反馈分别用 PID 114、115、116，RTG 用 211、212、213，ITK 和 AIV 都用 412、413、417。IECS 分别用 146、229、414 确认设备回报。卸船放箱由桥吊向 IECS 的 `/landBoxApply` 申请许可。场内车上报到位后，还须上报状态 8，调度才把车辆工步记为完工。外集卡使用独立的外车编号和 `OTK` 车型，本地闸口事件由联测模拟。业务网关和三维显示使用的 `/state`、批次登记接口属于本项目的联测管理接口。

这套配置连接本机数字堆场。首次派单时，20 辆带车头 ITK 和 10 辆蓝色无车头 AIV 都从东南停车场的划线车位出发。外集卡从东南径六路经园区道路驶入目标箱区登记的集卡作业车道，到位后启动 RTG 工步。出场和进场均沿测绘车道行驶，避开其他箱区的作业道和灯杆通道。车辆在 1× 时以测绘路线长度和车速曲线计时，直线限速 8 m/s，转弯、倒车和停靠按路线减速。长距离行驶可能持续数分钟。报告记录各段行程的模拟秒数。

卸船单按船舶和船位号提取船上现有的顶层 20 尺箱。堆场提箱按箱区、贝、排、层提取现有库存。吊具闭锁时原位腾空，吊具、集卡前箱座和落位沿用这一只箱的模型和涂装。装船单把箱叠放在指定船位，入堆单落到指定空位。外车进场落箱由外车自带 20 尺箱。演示对库存的变动写入临时场景层，重新打开场景即可还原。

岸桥作业点位于码头连续标线路段，进出路口留给转弯车辆。发给 AIV 的 PID 412 在 `taskList` 中携带 `roadPlanning` 路径点和 `curWorkPosition`，本批 20 尺单箱使用前箱位（1）。涉及岸桥的工单同时携带 `qcWorkLaneNo`，按海侧起算的 1–6 号车道与岸桥交接。每段路径包含起点、终点和必要的途中点，各点使用经度、纬度。岸桥下六条车道均为面海向左的单行道，所有岸桥任务下发的 `parkingDir` 均为 `L`。

卸船入场、装船、场内转栈和外车进场落箱时，场景确认吊具锁箱并把箱子提升至安全高度后，空车即可申请离开交接位。吊机继续运箱、落箱和收起吊具。外车提箱出场仍需等场桥完成装车。联测网关通过 `/jobs/clearances` 按批次和工步提供离车许可。未收到许可时，车辆等吊机完工再离开。整单完成仍需核实吊机完工、场内车返场或外车出闸。报告中的 `truck_cleared_at` 和 `departure_started_at` 分别记录调度收到提前放行许可和开始派发离场任务的时刻，实际起步还需等待车辆读回与道路放行。

从 3M、3N 场桥旁自西向东返场的场内车 可以使用三条同向车道。派单时按各条已校验路线的预计行程和正在返场的车数选道，每辆在途车计入 5 秒排队代价。报告中返场工步的 `return_lane` 取值 `direct`、`middle`、`outer` 分别对应内、中、外车道。未经过这段路的车辆沿原路线行驶。三条车道按实测转弯路线汇入停车场入口，倒车区有车时仍需等待。

岸桥卸箱后的空车和从岸桥取箱的载箱车共用引桥出口。岸桥车道为单向，按行驶方向选择可接入的引桥。远处的堆场路口或停车场暂时不放行时，车辆可先申请通过引桥，到桥后有足够直线空间的路段候车。如果前方暂时只够驶出作业位，到达临时停车点后会单独重试引桥。对向占道、交接位被占或没有安全并道空隙时仍会让行。

工作台在后台计算首批出车的转弯冲突区和岸桥绕行路线。绕行保留原定桥口，车辆驶过变道点、原队列已散或旁道被占时会丢弃本次计算结果。可在本机网关 `/state` 的 `job_layout.quay_returns` 中按返场工步号查阅空车实测值。岸桥局部坐标系中，`planned_x` 和 `crossing_x` 是计划和实际首次越过 Y = 700 米断面时的横坐标。`elapsed_s` 是返场工步开始到越过断面的仿真秒数，`wait_s` 只累计这段路上有等待原因且未行驶的仿真时间。`last_wait` 记录最后一次等待原因，可能随路况改变。

前方有安全空间时，车辆可先驶离装卸车道，在校验过的直线路段候车。车辆只预约已获准驶入的路段。两车都还在让行线前时，优先让更接近并道区的车通行，避免远处排队车辆占用下一路口。越线后保持原有路权。同向车按车身外缘保留 5 米间距，狭窄对向通道和倒车区继续按实际占用放行。

脚本默认最多并发执行 24 单，仍会核对设备、箱位和车道占用。工作台的「执行中」包含已接单等候通行的任务，「实际行驶」显示当前与本轮峰值车数。道路预约随行驶工步申请并释放，交接完成的设备可接下一票。每条工单的「聚焦」跟随该票当前操作设备，未派单时定位到指定车辆或设备。

岸桥下六条车道从海侧向陆侧编号。第 1、2、5、6 车道按桥吊可达性和路径分配交接，第 3、4 车道用于通行。工作台显示本单实际交接车道，并把相同编号用于岸桥下发和回执。设备被占用的卸船单可先派空车从停车位驶至合适的路口旁支路候车位，放行后再驶往交接车道。东、中、西候车点均避开路口和主通行车道。选择候车路线时比较直达时间，绕行较远的工单保持直达。

岸桥出发的车辆遇到前方车辆时，会提前尝试在同一行车方向的其他实测车道绕行，并重新申请路权。换道及行驶均继续检查车身扫掠和跟车间距。车辆在允许换道的区域变道，沿岸桥车道向左驶离，从路口转入返程路线。附近车辆和本车位置都没有变化时，复用上次搜索结果。如果没有满足路面、设施和车辆净空的路径，仍须等待。

AIV 和外集卡的车头顶灯显示调度状态。等派车、等待放行或到位待交接时亮黄灯，行驶和执行交接时亮绿灯，无任务时熄灭。

工单和三维标签读取设备管理的登记编号。联测用的 76 个协议接入编号仍保持原有端口映射。车辆接入与已有档案持久绑定，名册缺员时才补建；同一台车在场景里只显示一套登记标签。

默认本机网关为 `http://127.0.0.1:48672`，端口 48901–48916 对应桥吊，48917–48946 对应 RTG，48947–48976 对应 AIV。需要自定义任务时，可在项目根目录的 PowerShell 中运行下列命令。第一条只导出清单，编辑后用第二条派单并保存结果。

```powershell
python -X utf8 services/iecs_edge_orders.py --print-manifest | Set-Content -Encoding utf8 jobs.json
.\start_iecs_edge_76_jobs.cmd --manifest jobs.json --report result.json
```

### 76 台边缘设备同步运动测试

在 `waisi.usda` 的 IECS 工作台选择「真实 IECS 调度」→「76 台往返压测」。
这一项测试 16 台桥吊、30 台 RTG 和 30 辆水平运输车的指令并发与姿态回读。
如果正在使用五单入口，先完成并关闭该轮接入，再开启联测。

每台设备各有一个本机 HTTP 端口。所有设备收到启动指令后使用同一起始时刻，
桥吊和 RTG 同时做大车、小车和吊具往返，30 辆集卡在各自的实测铺装路段往返。
联测默认 10×。工作台按设备类型显示在线和运行数，并从各设备端口持续读取状态。
通常每秒采样一轮 76 台设备，面板显示最近一轮回读成功数和耗时。可切换数字场景速度，点击「结束边缘联测」释放联测端口并恢复场景。
观察运动流畅度时，看工作台的「三维动作更新」和帧间隔 P95。前者统计 Kit 每秒实际提交了多少次新姿态，后者反映较慢帧的间隔。「视频呈现」统计浏览器呈现视频帧的频率，其中可以包含相同画面。
本测试使用本机模拟边缘端和临时场景设备，独立于卸船工单与库存。

从关闭的 Kit 一步启动工作台并开始联测，可在项目根目录运行：

```powershell
.\start_iecs_high_fps.cmd --start-edge-fleet
```

仅测边缘通信时，可运行下面的命令。它在独立的临时端口启动同样的 76 台设备，
按 10 倍速运行 30 秒，逐台检查回读结果后退出。

```powershell
.\start_iecs_edge_76_test.cmd --port 0 --first-device-port 0 --speed 10 --seconds 30
```

默认监测入口为 `http://127.0.0.1:48670/state`。设备端口分别为 `48801–48816`（`STS01–16`）、
`48817–48846`（`RTG01–30`）和 `48847–48876`（`AIV01–30`）。可在单台端口的 `/state` 查看状态和轴值或行程。

### 本地 15 台设备调度模拟

在项目根目录运行 `start_iecs_simulation.cmd`。总调度和 15 台边缘服务会一起启动，
以 HTTP JSON 报文模拟 20 尺卸船入堆。运行 `start_iecs_simulation.cmd --demo 5`
可预先提交 5 票示例订单，任务结束后总调度继续监听。按 `Ctrl+C` 停止。

各设备在 `127.0.0.1` 的独立端口监听 `/process`，并向总调度回报接单、对位、放箱
和完工。场景编号对应 `waisi.usda` 中的本机设备，报文编号沿用模拟协议定义。
派单时两种编号都可用。端口由 `omniverse/config/iecs_edge_devices.json` 配置。

| 场景设备 | 报文编号 | 本机端口 |
| --- | --- | --- |
| IECS 总调度 |  | `48736` |
| STS_01 | STS01 | `48743` |
| STS_02 | STS02 | `48746` |
| STS_03 | STS03 | `48747` |
| STS_04 | STS04 | `48748` |
| STS_05 | STS05 | `48749` |
| RTG_1D | RTG01 | `48750` |
| RTG_1B | RTG02 | `48751` |
| RTG_1A | RTG03 | `48752` |
| RTG_1E | RTG04 | `48753` |
| RTG_1F | RTG05 | `48744` |
| WQ-ITT-01 | AIV01 | `48745` |
| WQ-ITT-02 | AIV02 | `48754` |
| WQ-ITT-03 | AIV03 | `48755` |
| WQ-ITT-04 | AIV04 | `48756` |
| WQ-ITT-05 | AIV05 | `48757` |

启动后可从另一个 PowerShell 窗口提交和查询订单。

```powershell
$iecsUrl = 'http://127.0.0.1:48736'
$iecsHeaders = @{}
if ($env:SMARTPORT_IECS_TOKEN) {
    $iecsHeaders['X-IECS-Token'] = $env:SMARTPORT_IECS_TOKEN
}
Invoke-RestMethod "$iecsUrl/health" -Headers $iecsHeaders
Invoke-RestMethod "$iecsUrl/orders" -Method Post -Headers $iecsHeaders -ContentType 'application/json' -Body '{}'
$iecsOrder = @{
    container = 'DEMO0000001'
    source = 'SHIP-01'
    target = 'YARD-01'
    qc = 'STS_02'
    rtg = 'RTG_1B'
    vehicle = 'WQ-ITT-02'
} | ConvertTo-Json
Invoke-RestMethod "$iecsUrl/orders" -Method Post -Headers $iecsHeaders -ContentType 'application/json' -Body $iecsOrder
(Invoke-RestMethod "$iecsUrl/orders" -Headers $iecsHeaders).orders
(Invoke-RestMethod "$iecsUrl/devices" -Headers $iecsHeaders).devices
Invoke-RestMethod "$iecsUrl/messages" -Headers $iecsHeaders
```

提交时可省略任意字段。总调度会为省略的箱号和箱位生成示例值，并为省略的设备选择可用实例。
设备忙碌或离线时，指定了该设备的订单会排队等待。通信故障时，总调度会记录失败原因并暂停分配该票涉及的设备，直至重启模拟。
如需独立启动各设备，在各自终端运行 `python -u services/iecs_device_service.py STS01`
并替换设备编号，再运行 `python -u services/iecs_scheduler.py` 启动总调度。
使用令牌时，调用终端、设备和总调度均使用相同的 `SMARTPORT_IECS_TOKEN`。

这一模式独立于 Kit 运行，订单状态保存在内存中。三维设备动作可通过上文的 Kit 真实 IECS 接入验证。
旧场景的工作台主动派单模式也使用 48736，与本机总调度分开运行。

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

