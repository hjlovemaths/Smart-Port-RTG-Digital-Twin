# Smart Port RTG Digital Twin

智慧港口 RTG（轮胎式集装箱门式起重机）数字孪生项目。项目以 Blender 维护视觉源模型，以 OpenUSD/Omniverse 组织港区场景和实时渲染，支持 RTG／岸桥作业演示、PLC/TwinState 数据驱动、箱区库存同步及中文 AI Agent 交互，并提供 Isaac Sim 物理与传感器原型。

## 当前功能与文档

| 功能 | 当前能力 | 详细说明 |
|---|---|---|
| 中文 Agent | 启动显示面板，DeepSeek／兼容 API，38 个受限运行接口 | [接口清单与口令](omniverse/docs/AGENT_INTERFACES.md)、[API 配置](omniverse/extensions/smartport.agent_panel/docs/README.md) |
| 视角控制 | 港区、RTG、岸桥、贝位与跟随视角，小车平台下方正下视广角预设 | [相机参数](omniverse/docs/AGENT_INTERFACES.md) |
| 外四全港漫游 | 8011 生产监视支持自由飞行、步行巡检、地图飞越和自动巡航 | [漫游操作和限制](omniverse/docs/MQTT_READONLY.md#全港漫游) |
| 设备与作业 | RTG 三轴、20／40 英尺吊具、岸桥轴运动与联锁、任务查询、作业演示和 IECS 流程 | [岸桥控制](omniverse/docs/sts_control.md)、[IECS 运行](omniverse/docs/IECS_RUN.md) |
| AIV 路径规划 | 双击 `open_aiv_planning.cmd`，在外四路网上选车、点选目的地、封路和运行十车演示 | [操作与验证](omniverse/docs/AIV_PLANNING.md) |
| AIV 船岸联运 | 双击 `open_aiv_transfer.cmd`，演示 STS_01 卸船、AIV001 运输、RTG_1D 落箱和空车返场 | [单车卸船联运](omniverse/docs/AIV_PLANNING.md#单车卸船联运) |
| AIV 多车联运 | 双击 `open_aiv_fleet_transfer.cmd`，同时调度 4 辆 AIV、2 台岸桥和 2 台 RTG，卸船 4 只 40 尺箱 | [四车并发卸船](omniverse/docs/AIV_PLANNING.md#四车并发卸船) |
| AIV 动态调度与大规模优化 | 双击 `start_iecs_high_fps.cmd`，在 IECS 网页选择「AIV 调度」。可操作外四实景车队，或对比百车千票的两种派车策略 | [网页操作](omniverse/docs/IECS_RUN.md#AIV-动态调度中心)、[算法和验证](omniverse/docs/AIV_PLANNING.md#大规模调度优化) |
| 实时数据与库存 | PLC／任务消息转 TwinState，按最新有效任务箱区图校准库存并重绘 | [实时服务](services/README.md)、[库存与对位说明](omniverse/docs/RTG_LIVE_DIAGNOSTICS.md) |
| 第三方 ZMQ 控制 | 5515 接收 RTG 运动指令，5516 发布参数与结果；可选箱面防撞、锁箱联锁及 PhysX 抓放箱 | [启动、协议与客户端](omniverse/docs/RTG_PLC_ZMQ.md)、[最新控制命令核对](omniverse/docs/RTG_PLC_COMMAND_AUDIT.md) |
| 环境与画面 | 跟随北京时间昼夜变化、按太阳高度自动开关路灯、手动预览、四档雨天、雾天、海面与船舶运动、WebRTC | [时间与光照](doc/time_of_day.md)、[雨天](doc/rain_modes.md)、[雾天](doc/fog_modes.md) |
| 集卡驾驶员 | 独立驾驶员登录，01号集卡键盘驾驶、内外跟随视角、碰撞停车与落海复位 | [账号与驾驶操作](omniverse/docs/TRUCK_DRIVER.md) |
| RTG驾驶员 | 独立RTG登录，140°下视跟随、F调视野、V切视角和键盘轴控制；可与集卡同时操作 | [RTG账号与操作](omniverse/docs/RTG_DRIVER.md) |
| STS驾驶员 | STS_01独立登录、视角及键盘轴控制 | [STS账号与操作](omniverse/docs/STS_DRIVER.md) |
| RTG 产品展示 | 独立 Omniverse RTX 视图，整机环绕、区域导航与 48 台设备介绍 | [浏览 RTG 220](#rtg-产品展示) |
| Sim2Real | RTG220 PhysX 抓放箱、STS 船型扫描和防撞回放、RTG 实时堆场扫描、AIRS 视频识别、AISS 安全感知、GMSS 大车行走安全、CPGS 岸桥集卡引导、AMLS 自动抓放箱 | [抓箱仿真](#sim2real-抓箱仿真) · [船扫仿真](#sim2real-船扫仿真) · [堆场扫描系统](#sim2real-堆场扫描系统) · [AI 视觉识别系统](#sim2real-ai-视觉识别系统) · [AI 安全感知系统](#sim2real-ai-安全感知系统) · [大车行走安全系统](#sim2real-大车行走安全系统) · [集卡定位与引导系统](#sim2real-集卡定位与引导系统) · [自动抓放箱系统](#sim2real-自动抓放箱系统) |
| Isaac Sim | 可显式启用的物理原型、RTX LiDAR 与点云采集；需要对应运行环境 | [物理说明](omniverse/docs/RTG_ISAAC_PHYSICS.md)、[雷达排障](omniverse/docs/RTG_LIDAR_TROUBLESHOOTING.md) |

设备运动与作业演示作用于数字场景。Agent 不向 PLC／RCMS 下发真实设备控制命令；实时模式接收外部数据来驱动画面。

## RTG 产品展示

运行 `start_webrtc_balanced.cmd`，在[本机登录页](http://localhost:8011/login)使用「产品展示」角色登录，自动进入 [RTG 220 展示页](http://localhost:8011/product)。管理员可从港区菜单进入「产品展示」，也可在「账号管理」里创建或修改该角色账号。展示账号只可浏览，不占用驾驶员视频流，也没有港区操作权限。

拖动模型环绕，滚轮或双指缩放，双击空白处复位。点击整机引线或「子系统」选择小车架、吊具、大梁、电气房侧、动力房侧或大车两端。点击点位编号或侧栏列表查看型号、位置和用途。在设备近景中，鼠标放在三维画面上，向下滚动至默认倍率的 60% 即自动返回所属子系统。「单独查看」可隐藏其他结构，便于观察设备背面。「环绕」自动旋转镜头，「补光」增强环境光。按 Esc 逐级返回。

独立视口引用本地外四 RTG220 CAD 和原材质。为展示小车底部，仅在临时场景将吊具下移 5 m 并调整钢丝绳。按香港 HIT 设计 V0.0.2 适配 25 台摄像头、19 台激光雷达、2 个 RTK 定位天线、1 个 IMU 和 1 个拾音器。编号和分组见[点位目录](omniverse/scripts/rtg_product_catalog.py)。安装区域依据设计文档，传感器外形和[对应到本地模型的坐标](omniverse/scripts/rtg_product_model.py)用于展示，不作为现场标定数据。

产品视口通过 DLSS 性能模式重建并输出 2560×1440 的 MJPEG 画面，关闭插帧。拖动、缩放和环绕时目标为 30 帧/秒，实际帧率受显卡负载和网络带宽影响。镜头静止约 1 秒后，每秒仅发送约 2 帧。

港区主视口沿用原启动参数。无窗口服务启用 RTX 节能模式时，产品页会暂时把港区画面的空闲阈值缩短至 30 个无变化帧。港区画面有变化时照常渲染，释放产品视口后恢复原阈值。此调整仅写入运行时会话，不修改场景文件。

展示页独占一个私有 RTX 视口，停止请求 10 秒后释放。切换浏览器会话前可退出登录。升级服务后重启 Kit 加载新路由。可在独立无窗口 Kit 进程中用 `--exec` 运行[渲染检查](tests/kit_rtg_product_smoke.py)，核对渲染分辨率、实际图像尺寸和整机及 C21 环绕时的去重帧率。

## Sim2Real 启动方式

只做仿真时，双击 [start_sim2real.cmd](start_sim2real.cmd)，在[本机登录页](http://localhost:8011/login)使用 Sim2Real 仿真员或管理员账号。登录后直接进入工作台。专用模式通过 HTTP 提供各模块的原分辨率画面，按需创建 RTX 视口，省去常驻的完整港区、共享 WebRTC 画面和旁观视频流。

需要其他角色、港区联动或实时堆场时，使用 [start_webrtc_balanced.cmd](start_webrtc_balanced.cmd)。两个入口默认共用 8011 端口，切换前请保存作业并关闭原 Kit 服务。可在 `.cache/webrtc-headless/latest.json` 查看本次启动的进程号和日志路径。

若提示“服务器可提交内存不足”，请在运行 Kit 的电脑上查看任务管理器的“性能 → 内存 → 已提交”。上限减去已提交量是系统剩余可提交内存。关闭闲置的仿真页面和高内存程序，等余量恢复到 6 GiB 以上再重连。磁盘可用空间与可提交内存余量是两个不同的数值。

## Sim2Real 抓箱仿真

在 Omniverse 中直接打开 [`omniverse/scenes/sim2real_rtg220.usda`](omniverse/scenes/sim2real_rtg220.usda)，或运行 [`open_sim2real_scene.cmd`](open_sim2real_scene.cmd) 打开 Smart Port Omniverse。按时间轴播放即可查看随场景提供的默认 PhysX 轨迹。

场景取自外四 `waisi` 的 4C／015 贝位，复用 RTG220 的 CAD 大车、小车、20 尺吊具、钢丝绳、R03 现有箱垛、现有集卡和实测车道。RTG 大车全程固定，集卡全程停在车道上。小车沿同贝位移动，吊具负责取箱、起升和落箱。小车停稳后，余摆幅、摆速、箱体水平速度和对位偏差连续达标 0.30 秒即开始落箱。可切换场景中的 `Overview` 和 `Sway` 相机。

外四集卡和 AIV 的黄色车板锁头按箱底四个长圆孔布置。车辆的 `deckLocks` 变体可选 40 尺、20 尺居中、前位及后位，Sim2Real 识别车道按工况调整锁座。箱底和箱顶采用同一组孔心，尺寸见[集装箱模型说明](omniverse/assets/resource/container/SmartPort_Kit/README.md)。固定大车抓箱回放在最终下降前补偿抓取偏差，等待小车方向的箱心误差小于 4 mm、速度小于 5 mm/s。锁头和角孔用于几何对位，PhysX 仍按车板承载面计算接触，未模拟扭锁旋转和锁紧受力。

重建时使用 Kit Python 运行 `omniverse/scripts/build_waisi_vehicle_fittings.py` 更新车板锁头，运行 `omniverse/scripts/build_waisi_container_fittings.py` 更新共享箱体。重建外四标识时也会同步更新箱体。

在 Smart Port Omniverse 的「RTG220 抓放仿真」面板中可调箱重、转运绳长、摆动阻尼、风速风向、小车和吊具速度。点击「求解并播放」后，本机 Isaac Sim 在独立进程中计算，随后将轨迹写入当前 USD 会话并播放。Windows 安装位置默认为 `D:/isaacsim`，可使用 `SMARTPORT_ISAAC_SIM_ROOT` 指定其他路径。PhysX 使用刚体和等效绳索约束计算箱体摆动及车板接触。风沿大车方向导致偏移超过锁具对位容差时，面板会提示调整风场参数。

启动港区浏览器服务后，Sim2Real 仿真员登录进入 `/sim2real`，管理员也可从港区菜单进入「抓箱仿真」。网页接收同一 USDA 场景在独立 Omniverse RTX 视口生成的画面流，提供修改参数、求解、播放、暂停、复位和切换相机的控制。大车与集卡保持固定。一个登录会话持有控制权，其他获授权会话可以观看。

同一登录会话以最近激活的工作台页面为准。切换系统会停止旧画面的取帧，等 RTX 回读和视口清理完成后再加载下一画面。其他登录会话仍在观看抓箱时保留共享画面。最后一位观看者切走后，返回抓箱会重新加载场景。Windows 可提交内存不足 6 GiB 或旧视口回收超时时，服务会暂缓加载新场景。运行中余量低于 3 GiB 时，服务优先停止最新打开的仿真画面。待内存恢复后可重新连接。

切换回归测试见 [浏览器测试](tests/sim2real-workbench.test.cjs)、[会话与画面测试](tests/test_sim2real_stream_gateway.py) 和 [独立 Kit 渲染测试](tests/kit_sim2real_switch_smoke.py)。在独立的无窗口 Kit 中通过 `--exec` 运行渲染测试。设置 `SMARTPORT_SWITCH_WAISI=1` 可同时加载外四港区主画面。测试进程结束后会自行退出。

在网页中选择「出箱节奏」或「阵风 2 m/s」，点击「一键对比」即可查看相同工况下开关防摇的三维回放、停车余摆曲线和作业耗时。详见[抓箱防摇对比与指标说明](omniverse/docs/SIM2REAL_SWAY.md)。

## Sim2Real 单机运镜

AI 视觉识别、AI 安全感知、大车行走安全、集卡定位与引导、自动抓放箱在进入子功能或切换单机机位时自动播放约 5 秒的运镜。远景用青色圆圈标出安装点，随后环绕至中景，同时展示相机与作业对象。中景短暂停留后直接淡入实时画面。可点「跳过运镜」直接查看，也可在视频下方点「重看运镜」。更换同一机位的工况和暂停后恢复均不重复播放。大车随车俯视、作业全景和四角联屏直接显示。

运镜期间暂缓本次仿真和图像识别。外景使用 RTG220 的 CAD 吊具和绳系。RTG 相机直接复用 Product 的相机模型、连接件、安装坐标和朝向，随小车、吊具和伸缩端梁同步移动，不另加支架。Product 的安装点是按外四机型适配的展示坐标。

进入识别画面时，按 Product 的相机编号匹配对应侧的标定画面。C3 俯视画面保留原版 CAD 吊具，通过两端的绿色标记测量偏角。箱角和间距检测继续使用各自的检测模型与标靶。船侧防撞展示岸桥 CAD 自带的 104 号相机，滑触线防撞展示仿真观察位，读数来自激光测距。

## Sim2Real AI 视觉识别系统

以 Sim2Real 仿真员或管理员登录，在工作台选择「AI视觉识别系统」，也可打开 [AIRS 工作台](http://localhost:8011/sim2real#airs)。集卡在独立的外四 RTG220 仿真车道循环驶入、停靠和驶离。切换功能、相机或样本后重新开始。暂停只冻结本页画面和读数，不暂停港区。

| 功能 | 机位 | 读数 |
|---|---|---|
| 集卡车号识别 | 电气房侧拖链、非拖链门腿上方 C8、C9，平台中部 C22 | 驾驶室车顶号 |
| 集装箱箱号识别 | 20 尺默认 C12 箱侧，40 / 45 尺默认 C13 箱侧，均可切至 C22 箱顶 | 箱号、校验结果及 ISO 代码 |
| 集装箱类型识别 | 默认按箱长选 C12 或 C13，也可切换 C11、C12、C13 | 读取 ISO 代码并检查菱形标牌，区分普通、冷藏、危险品、罐、开顶、框架六类仿真箱 |
| 集装箱箱门打开识别 | 吊具左端 C4、C7，右端 C5、C6 | 箱门朝向、开度、取证机位、E201 仿真停机 |

在「集装箱箱号识别」中点击「C22 箱顶」可从上方复核箱号。切换尺寸和样本会保留顶视，点击「C12 箱侧」或「C13 箱侧」可返回侧视。C22 和集卡车顶号识别共用同一机位，车辆按不同停车点停靠。箱顶读码是对香港 HIT 轮胎吊算法详细设计 V0.0.2 第 5.15 节侧面检测的扩展，利用第 5.14 节的 C22 箱顶视野。标记位于封闭箱的箱顶、罐箱顶部号牌、开顶箱和框架箱的端梁上。两个视角独立读码，不会用箱侧结果填补箱顶读数。

箱型检测的汇总表列出 C12、C13，详细章节列出 C11、C12，工作台保留三者。相机位姿按外四模型调整，C8、C9 取车顶局部视野。20 尺可选全部样本，40 尺无罐箱，45 尺普通箱由 40 尺模型沿长度方向拉伸。箱侧和顶部字牌、补光仅在独立 USD 会话中添加。

「集装箱箱门打开识别」使用 20、40、45 尺普通箱，可选左端或右端装门。默认勾选「循环摆动」，集卡驶入时箱门已经打开 3°，停稳后在 3° 和设定的最大开度（默认 24°）之间往复摆动。回到 3° 时仍显示「已打开」。若手动设为 0° 至 3°，门扇保持该角度。取消勾选可测试 0° 至 60° 的固定开度。四角相机共享一个仿真场景，主机位持续传送 1600×900 视频，另外三路以 960×540、目标 6 帧/秒持续检测。算法利用相机标定，沿两扇门的银色上沿取样，排除锁杆缺口，依据边缘对比度判别门端及开角。角度设置只改变模型，识别器只接收 JPEG、机位和帧号。该方法依赖仿真门扇包边和固定停车点。

任一机位测得开度大于 3° 时触发 E201，仿真集卡保持停止，视频和门扇演示继续。选择「关闭」或改变设置可重新巡检。全程未超限的集卡在检测结束后驶离，未确认门端时继续等待。查看另一端时，右侧实时更新取证机位的局部画面，主画面只标注本机位检测到的门扇。报警仅作用于本次仿真，不向 PLC 或实际设备发送指令。

Omniverse RTX 以 1600×900、目标 15 帧/秒输出 MJPEG。后台从同一视频流抽帧，按车道平面校正透视，匹配仿真字模并验证箱号校验位。识别器只接收画面、功能与相机标定，不读取样本名、箱号属性或车辆位置。右侧放大图取自标注帧，实时画面上的最近识别框在车辆移动时可能略有滞后。模板匹配度是最低单字符相关分数，不能据此推算现场准确率。标牌仅用于仿真演示，不判断实际货物，不发出设备指令。

同一时间一个登录会话使用 AIRS 视口。停止轮询 6 秒后释放。新版本需重启 Kit 浏览器服务以注册接口。像素测试见 [OCR 测试](tests/test_sim2real_airs_ocr.py) 和 [箱门检测测试](tests/test_sim2real_airs_door.py)，可在独立无窗口 Kit 进程中用 `--exec` 运行 [RTX 全机位测试](tests/kit_sim2real_airs_smoke.py)。

## Sim2Real AI 安全感知系统

以 Sim2Real 仿真员或管理员登录，选择「AI安全感知系统」，也可直接打开 [AISS 工作台](http://localhost:8011/sim2real#aiss)。选择功能后切换相机、吊具尺寸和仿真工况。例如在「集装箱底锁检测」中先选「残留 1 个底锁」，等箱体抬高后查看左右两端计数，再选「无残锁」对照。

堆场和车道相机编号取自香港 HIT 后 8 台轮胎吊算法功能详细设计 V0.0.2 的传感器映射表，镜头位置、视野和停车点按外四 RTG220 模型调整。船侧单独采用外四 STS_08 岸桥船扫机位。

| 功能 | 文档章节 | 相机和判读方法 |
|---|---|---|
| 作业区域人员检测 | 5.5 | C18、C21 看拖链侧，C19、C20 看非拖链侧，C23 看电气房外侧，C8、C9、C22 看车道，C4–C7 看吊具下方。用安全帽和工装位置估算人数与坐标。 |
| 车头防砸 / 导板防压 | 5.11、5.12 | 车头侧视按箱长选择 C15、C16（20 尺）或 C14、C17（40、45 尺），检查 40 cm 水平间距。切换至导板后用 C4–C7 检查横向错位和纵向间隙。 |
| 集卡防吊起 | 5.17 | 同一组按箱长选取的侧视相机。观察抬升 20 cm 和悬停期间的车板位移与箱板分离情况。仿真中车板上移超过 3.5 cm 时提示随箱抬升。 |
| 集卡双箱防撞 | 5.9、5.30 | 按相邻箱防刮蹭实现。C4–C7 在下降过程中测量两只 20 尺箱的端面投影间隙，重叠时提示落箱干涉。 |
| 集装箱底锁检测 | 5.18 | 20 尺用 C15 和 C16，40、45 尺用 C14 和 C17。箱体抬升约 50 cm 后同步检查两端四角，显示 0–4 个底锁，发现残锁提示 E204。 |
| 防异常提起双 20 尺箱 | 5.21 | C8、C9、C22 看车道，C1、C2 看堆场。检查蓝色箱顶中间的成对端梁和接缝，区分单个长箱与两个短箱。 |
| 导板卡箱与开闭锁异常 | 5.20、5.22 | C4–C7 看当前箱角。抓箱后露孔或放箱后锁孔仍被遮挡时提示异常。单个视角无法区分导板卡住和不完全开锁。C3 复核吊具水平偏角。 |
| 防打保龄系统（堆场） | 5.6、5.30 | 小车架 C1、C2 看堆场，吊具 C4–C7 近看箱角。分别测量当前侧的邻排和邻贝间距。任一间距小于 20 cm 且吊具低于对应箱顶上方 50 cm 时，停止仿真升降。 |
| 防打保龄系统（船侧） | 泰兴虹桥方案 4.5、外四岸桥 CAD | STS-104 取自 STS_08 海侧小车架的 104 号船扫相机。识别船舶 02 第 17 贝向海侧运行方向上的箱顶，邻贝间距小于 20 cm 时同时考虑第 19 贝。以最高相关箱顶加 50 cm 为安全高度，低于该高度时禁止仿真小车运行。 |

两项防打保龄均演练 20 尺空吊具。紫色、青色和绿色成对标记分别安装在吊具端梁、邻排和邻贝箱顶。识别器用每对标记在图像中的像素距离和 1.60 m 标定间距换算深度，结合镜头参数计算间距和高差。特征不全时暂停动作，切换工况重新演练。20 cm 和 50 cm 为仿真设定。HIT 第 5.30 节的激光雷达保护和船扫的雷达数据不参与视频判读。

每个工况只在独立 USD 会话内设置模型和运动。前端播放 1600×900 的 RTX MJPEG，识别器从同一视频流抽取 JPEG，使用相机标定、尺寸和抓放作业类型。底锁额外读取同一时刻对端相机的 960×540 画面。切换机位或工况后清空旧帧和结果，视频中断或特征不全时等待读数。识别框对应最近的识别帧，运动时与实时帧可能有少量偏差。停止轮询 6 秒后释放视口。

识别采用针对仿真资产标定的视觉规则，依赖固定停车范围、角件与导板涂装、反光条、荧光绿安全帽和橙色工装。除底锁外，读数仅代表当前视角。系统不接入真实摄像头、激光雷达、PLC 或称重数据，不触发设备停机。仿真测试结果不能代表现场识别精度。

## Sim2Real 大车行走安全系统

以 Sim2Real 仿真员或管理员登录，选择「大车行走安全系统」，或打开 [GMSS 工作台](http://localhost:8011/sim2real#gmss)。切换机位或工况会重置当前演练。点击「暂停画面」冻结浏览器里的图像和读数。「恢复实时」回到当前进度，停止轮询 6 秒后视口释放，再次打开会重新开始。

在「大车纠偏」或「大车防撞」中点击「随车俯视」，也可在实时播放时按 **V** 切换视角。C18、C19 从电气房侧上方看，C20、C21 从动力房侧上方看。镜头位于大车轮组与 RTG 中线之间，朝行驶方向斜向下看，跟随大车前进、横移和转向。侧区机位稍靠后，便于观察车旁人员。

选择 C18 和「前方行人」，点击「重新开始」可观察车轮逐渐接近行人并减速。切换视角保留行程，原识别相机和测距继续工作。切回「识别视角」可查看检测框和跑道线。选择「前方无障碍」可观察完整行程。

外四 RTG220 在独立的 4C 仿真场景行驶，识别机位、跑道和判定分区参考香港 HIT 轮胎吊算法详细设计 V0.0.2 第 5.2–5.4 节。识别机位为 1600 × 900，随车俯视为 1280 × 720，均为 Omniverse RTX 视频，目标 15 帧/秒。一次演练最长行驶 14 m，满速取 2 m/s。

| 功能 | 传感器与操作 | 仿真响应 |
|---|---|---|
| 大车纠偏 | C18、C19 看电气房侧，C20、C21 看动力房侧。选择「向动力房偏 80 mm」，观察黄线、横向偏移和四台马达的速度变化。 | 从视频拟合两条跑道黄线，用动力房内侧前后两路激光计算航向和偏移。偏移超过 50 mm 启动差速纠偏，回正后同速。超过 100 mm、测距中断或黄线校验失败时停车。 |
| 大车防撞 | 拖链侧 C18、C21 和非拖链侧 C19、C20 分别配同号 L18–L21。可选择行人、近处工具箱、近距闯入和净空。 | 端部保护区宽 2 m。距防撞面 16–5 m 从全速减至 30%，5–4 m 从 30% 减至 0%，4 m 以内含边界触发抱闸急停。 |
| 大车防撞侧区 | C23 看电气房外侧，C8、C9、C22 看内侧。切换夹道与车道人员工况。 | 外侧 1 m、内侧夹道 1 m 和集卡车道 2.75 m，沿大车方向各长 18 m。区域内检出人员时发出仿真缓停指令。 |
| 滑触线防撞 | 拖链侧或非拖链侧跟随视角显示滑触线和激光光束。选择「两端间距不一」检查单端越限。 | 任一端读数小于 770 mm 或大于 1070 mm，或测距信号缺失，大车速度限制为 0%。 |

HIT 文档指出图纸给出的 430 mm 结构净空与激光报警区间存在冲突。演练在独立模型上把激光标称读数设为 920 mm，按射线与滑触线表面的交点测距，未将图纸净空作为测距值。两个观察视角只显示三维场景，不参与激光判定。

每次只演练所选机位及其配套传感器。视频检测使用当前 MJPEG 帧、相机标定和仿真目标的涂装特征。端部点云由 CPU 射线扫描演练人员或工具箱的 USD 几何生成，未扫描港区其他物体。结果只控制独立场景中的大车，不连接实际设备或 PLC，不代表现场准确率。可用独立 Kit 进程运行 [RTX 工况测试](tests/kit_sim2real_gmss_smoke.py)。

## Sim2Real 集卡定位与引导系统

以 Sim2Real 仿真员或管理员登录，选择「集卡定位与引导系统」，或打开 [CPGS 工作台](http://localhost:8011/sim2real#cpgs)。外四 STS_08 岸桥支持 1、2、5、6 号作业车道，车号可选 Y100 和 XK100，箱位可选前 20 尺、后 20 尺及 40 尺。默认自动演示进场、前进、倒车微调、停车确认和完工驶离，也可逐项查看引导屏。

前 20 尺把箱子装在靠近驾驶室的半段，后 20 尺装在车尾半段，40 尺占满整板。集装箱随车辆转向和进退。STS_08 的小车和原装 CAD 吊具位于所选车道上方，吊具按箱长伸缩，在引导期间保持高位。

实时播放时按 **V** 或点击画面上方的视角按钮，在岸桥俯视和司机侧视之间切换。岸桥运镜从整机转至同时展示联系梁相机和车道的中景，再过渡到 26 米高的标定俯视画面。司机侧视从驾驶室外的中景直接过渡到驾驶位。选择「引导到位」可让车停稳后持续查看。海侧和陆侧各有前后两组对称的三维引导屏，司机从驾驶位看向所在车道一侧的屏幕。车顶号在驾驶室顶部前缘，从司机左侧向右排字。切换视角不会重置车辆，定位和车号识别始终取自俯视相机。暂停时先点击「恢复实时」再切换。

| 工况 | 屏显示例 | 字色 |
| --- | --- | --- |
| 车辆未到 | 远控作业无关人员禁入 | 白色 |
| 岸桥待机 | 远控系统待机请注意安全 | 白色 |
| 引导中 | 2车道Y10040尺箱引导中 | 红色 |
| 引导到位 | 2车道引导到位Y100请勿移动 | 橙色 |
| 作业完成 | 2车道作业完成Y100请驶离 | 绿色 |
| 故障 | 故障暂停作业 | 红色 |

独立 Omniverse RTX 俯视相机持续输出 MJPEG。算法从同一路视频读取车顶号，按四个箱顶反光标记测量偏差。车号与任务一致、前后和横向偏差均在 ±5 cm 内、偏转在 ±0.5° 内，且连续至少 3 帧、持续至少 0.45 秒满足条件，才确认到位。自动模式到位 4 秒后模拟完工。以上为仿真判定阈值，现场精度尚未验证。屏显及信号灯仅用于演示，未接入现场设备。

参考 [识别与状态测试](tests/test_sim2real_cpgs.py)、[视频流测试](tests/test_sim2real_cpgs_stream.py) 和 [Kit 实景渲染测试](tests/kit_sim2real_cpgs_smoke.py)。

## Sim2Real 自动抓放箱系统

在 Sim2Real 仿真员或管理员工作台选择「自动抓放箱系统」，或直接打开 [AMLS 工作台](http://localhost:8011/sim2real#amls)。可选 RTG220 堆场第 1 至 4 层、内集卡、外集卡，支持 20 尺和 40 尺箱。切换相机保留当前作业，更改任务参数或点击「重新开始」会重新定位。

| 功能 | 默认画面 | 观察要点 |
| --- | --- | --- |
| 目标检测与作业规划 | 作业全景 | C3 实测目标和吊具位置，规划大车、小车和水平转角，完成对位后保持高度 |
| 自动抓放控制 | C3 俯视 | 复核四角偏差、减速下降，抓箱闭锁后带箱起升，放箱开锁后空吊具升起 |
| 自动着箱控制 | C4 至 C7 四角联屏 | 点击任一格放大查看角孔与锁头，点击「四角联屏」返回。单机运镜结束后继续原作业 |

四角联屏和 C3 俯视统一按车头在左显示。上排为 C7、C6，下排为 C4、C5。左列看车头端，右列看车尾端。选择「内集卡」和「抓箱」即可观察车头、箱顶及四角的相对位置。

吊具采用项目 RTG220 的 20 尺与 40 尺 CAD 端点，保留伸缩梁、锁头和原吊绳连接点。C3 位于小车下方，C4 至 C7 随吊具伸缩，均使用 Product 的相机模型与安装位置。四角检测画面保留原有的仿真标定和 128° 水平视场角，以便同时看清锁头与角孔。现场标定值需单独测量。

堆场每层默认最多尝试 3 次，车道默认 1 次，均可改为 1 至 3 次。选择导板卡住、压导板、压锁头或叠偏，会在第一次接近时模拟异常。达到上限后停机并保留结果。有剩余次数时抬升、复位异常工装、重新对位并再次下降。正常完成后保持 5 秒再循环。暂停只冻结当前页面。

独立 USD 舞台复用 RTG220 资产和堆场箱角线。C3 从实时 RTX 视频测量目标，首层放箱读取地面 L 形箱角线，抓箱和堆叠读取箱顶角件，集卡放箱读取锁座。每轮先确定目标，作业期间持续测量吊具位姿，吊具标记丢失时暂停。司机选择的监视频道不影响 C3 检测。下降档位由[离线 Q 学习策略](omniverse/scripts/sim2real_amls_policy.py)选择，另按预计制动距离限速。起升、四角接触、锁具与故障均为仿真模型，未接现场设备。画面中的阈值是演示判定条件，不能据此推算码头实际成功率。

参考[像素与流程测试](tests/test_sim2real_amls.py)、[策略复训和制动测试](tests/test_sim2real_amls_policy.py)、[视频和权限测试](tests/test_sim2real_amls_stream.py)及 [Kit 渲染测试](tests/kit_sim2real_amls_smoke.py)。

## Sim2Real 多源融合定位系统

以 Sim2Real 仿真员或管理员打开 [MSPS 工作台](http://localhost:8011/sim2real#msps)，选择外四 RTG220 的定位任务。更换目标会从当前位置继续，选择「重新演练」从初始位置出发。视口使用独立的 USD 会话，演练不写入港区或原抓箱动画。

| 任务 | 目标精度 | 仿真内容 |
| --- | --- | --- |
| 大车 RTK 定位 | ±5 cm | 按两副天线的安装基线合成观测，融合地面贝号与箱角线，每 100 ms 估计大车位置、横向偏移和航向偏角，减速并微动至 013、015 或 017 贝。 |
| 堆场贝位号识别辅助定位 | ±5 cm | 视口直接引用外四车道侧原有的 `/World/OtherSingleBayLabels_Yard_4C` 网格和材质。将原网格投影到俯视图，按字形识别 13、15、17，结合 4C 测绘贝中心计算位置。识别输入为 USD 字形投影，不包含 RTX 画面中的光照与阴影。卫星延迟或中断时剔除卫星数据，模拟主电源失电时停车，仅保留备用相机的粗定位。 |
| 小车定位 | ±20 mm | 模拟绝对值编码器反馈，选择 R02 至 R05 为目标。外四 CAD 中的 L23、L24 毫米波定位雷达作为独立测距对照。 |
| 起升定位 | ±60 mm | 使用模拟绝对值编码器闭环调高，L5 激光测距独立校验。可选 9、11、13 m，吊具空载。 |

大车以 015 贝为原点，向 013 贝为正。小车以门架中心为原点，向动力房为正。起升取吊具接触面的场景高度。图表展示最近 100 次采样的定位值与场景真值之差，虚线为方案目标。传感器观测、信号故障与备用供电均为模拟，未接入实车、现场视觉模型或点云。编码器按方案建模，外四原装配中尚未确认独立编码器型号。

## Sim2Real 堆场扫描系统

Sim2Real 仿真员或管理员登录后打开[堆场扫描系统](http://localhost:8011/sim2real#yard-scan)。专用模式进入本页时加载[外四堆场](omniverse/scenes/sim2real_yard.usda)，使用场景中保存的箱位和设备状态，离开后回收视口。完整港区模式直接读取 `waisi.usda` 当前会话中的实时作业状态。可以先选任务再选 RTG，也可以在同一台 RTG 上切换三项任务。

1. 在 Omniverse 总览中点击箱区标记，也可以按设备号或箱区搜索。仅列出场景中可见、有导轨标定的 RTG。选车后自动扫描，不发送行走、起升或 PLC 控制指令。
2. 大车所在的最近奇数贝为当前物理槽，前后各取一个相邻槽，边界处仅显示存在的槽。点击堆高列或切换明细贝位，查看各排顶层箱号、箱型、层数、堆高和箱顶中心的场景东、北、高坐标。40 尺箱跨两个槽，共用箱号与中心坐标。地面回波标为「空位」，无有效回波标为「未测得」。
3. 「跟随」查看整机。集装箱扫描和 7 层超高检测的跟随画面中，青色射线从 L2～L5 雷达连到各自的部分有效回波，关闭「叠加点云」仍可查看射线。「C1 后右」「C2 前左」切换小车下视相机，「点云」可拖动旋转。「暂停扫描」冻结本次采样，不暂停港区作业。重新开始后读取最新状态。切换模块或隐藏页面时停止请求。

**堆场7层超高检测** 以各槽位的最高有效回波减去该处地面标高，精确到毫米。默认展示实测最高堆垛所在贝的剖面，右侧可切换贝位。当前贝或邻贝有回波达到 17.600 m，系统就显示 7 层报警并冻结本次仿真。未收到回波的槽位单列为未测得。若场景参考高度已超限却无回波，则暂停并提示复核，单独区分于雷达报警。

点击「演练 7 层超高报警」，系统复制当前库存样本，放入高 18.137 m 的七层标准箱堆垛并将虚拟 L4 对准箱顶，重新采样点云。点击「复位并重新扫描」后重新读取港区库存。演练不改写 USD，不向实际设备或 PLC 发送停机指令。准确率超过 99% 和漏检率为 0 是方案目标，未做现场验收。

**首层箱角线检测** 默认选择可检测的空位，可在「目标箱位」切换当前贝及邻贝的各排。用独立俯视相机拍摄整个槽位，「四角特写」裁取同一幅 RTX 图像的四个区域，「整位俯视」展示交点和中心。检测在原场景 `Yard_<箱区>_Corners` 黄色标线的俯视投影上进行，按每像素 4 mm 拟合 L 形线段的交点。四角齐全时输出矩形中心的场景东、北、高坐标及相对测绘中心的平面偏差。偏差达到 30 mm 提示超限。箱位已占用或角线不全时清空中心坐标。偏差仅用于比较仿真标线与测绘中心，未验证现场相机精度。

完整港区模式下，扫描视口复用港区 RTX 引擎，使用独立的临时相机，不切换主视角。专用模式下，扫描视口独立创建和释放 RTX 引擎。同一时间一个登录会话使用扫描视口。停止请求 6 秒后其他会话可接管，20 秒后关闭空闲视口。

机位取自外四 RTG 总装转换的 `Waigaoqiao_RTG_CAD_mm.usdc`。C1 和 C2 分别位于小车架底部后右、前左，仿真光心取机身前端面。L2–L5 按 CAD 安装方向对当前堆垛包围盒进行 120° × 25° 采样，保留可见箱顶及空槽地面的首回波。仅计算扫描范围内堆垛间的遮挡。箱号读取场景标记，不执行视频 OCR。相机视场、光心和雷达采样均为仿真设定，未验证现场重复精度。

## Sim2Real 船扫仿真

Sim2Real 仿真员或管理员登录后选择「船扫仿真」，也可直达 [船扫工作台](http://localhost:8011/sim2real#ship-scan)。选择 STS_08～11 和可达的贝位，点击「重新扫描」。默认按「全船宽往返扫描」运行。

1. 大车移到指定贝位，停稳前不采集回波。选择 40 尺大贝时也使用 **20 尺吊具**。
2. 大车保持不动，小车从陆侧扫至海侧，减速至零后返回陆侧。两程都采样，共用一个海侧折返点，零速样本记在回程起点。雷达沿大车方向为 ±10°，沿小车方向为 ±60°（总计 120°）。
3. 回到起点后停止采集。若选「往返扫描后对排下放」，回程完成后才按作业排对位、下降。空吊具可在此时伸至 40 尺，闭锁带箱时保持 20 尺。

在「作业视图」「激光点云」「相机识别」之间切换可查看同一时刻的数据。拖动进度条后可导出截至该帧的 PLY 点云和 CSV 轮廓、速度、净距记录。点云坐标单位为米，X 正向朝海，Y 沿大车正向，Z 以甲板为零点。

「作业视图」根据岸桥的 `sts:servingVessel` 关联，显示所选岸桥、船舶和船上集装箱。背景保留外四场景的海面、码头地面、轨道和车道标线。当前 STS_08～11 共同服务 Vessel_02，作业贝位随岸桥而变。激光束和回波仅在采样期间可见，停扫后可在「激光点云」中查看累计结果。

默认「流畅 · WebGL 2」在浏览器绘制从 USD 提取的网格，根据相邻采样位置连续移动岸桥、小车、吊具和视角。点云、识别结果和仪表保持 4 Hz。播放条的「全屏」可把绘制区域扩展到 1920×1080。浏览器无法使用 WebGL 2 时自动切换至「原生 · RTX」。

流畅模式共用四台岸桥的 CAD 结构，按实测雷达安装位置定位，简化小零件和集装箱表面细节。更换配载或模型后，在带有 USD 和 NumPy 的 Kit Python 环境运行 `omniverse/scripts/build_sim2real_ship_usd.py`，刷新 `omniverse/web/smartport-ship-usd.bin`。若当前船舶与网格包不符，页面会切回原生视图。

- 「全景」从海侧斜上方俯看整台岸桥和作业贝位，随大车移动。
- 「作业近景」跟随小车查看吊具、扫描扇面和落点，同时保留完整长臂。
- 「雷达机位」从海侧平台下方查看 110 号雷达和 104 号相机的 CAD 安装结构。

「原生 · RTX」使用独立的 Omniverse 视口，逐帧预取 1280×720 画面。浏览器暂存本次连续播放的去程画面。回程独立采样，只有同一次扫描、同一视角、吊具和小车姿态相同且回波完全一致时才复用已渲染的画面。首次播放速度取决于显卡负载。视口空闲 30 秒后自动释放，下一次需要渲染时会重新加载。回放数据按登录会话隔离，30 分钟未请求原生画面或缓存被替换后，点击「重新扫描」即可恢复。

| STS_08 示例 | 观察结果 |
| --- | --- |
| 默认 17 小贝 | 大车对准 17 贝，小车往返 81.2 米，回到陆侧后结束 |
| 选择 18 大贝 | 按 18 贝中心扫描，吊具保持 20 尺，可识别相邻的 17 和 19 小贝箱 |
| 「软着陆示例」 | 目标为跨 17 和 19 贝的 40 尺箱，按 18 大贝对位，往返后空吊具伸至 40 尺，在箱顶减速着陆 |
| 往返扫描后对排下放，17 小贝、07 排 | 邻贝箱堆高于空位，下降提前停止 |
| 「低空防撞示例」 | 闭锁带箱，锁面高 10 m，按 1 m 防撞余量限制横移并停车 |

模块参考泰兴虹桥技术方案第 4.5 节，按请求独立读取 `waisi.usda` 的配载及小车架 110 号 EMX-1、104 号相机机位，预计算后回放。雷达按 4 Hz 对场景包围盒求首回波，剔除被吊具或吊箱遮挡的射线，保留已扫轮廓。相机用模型标签与视场投影模拟识别。模拟 PLC 按开闭锁切换保护高度，计算当前贝及邻贝净距、小车与下降限速。视场角、制动和减速区均为仿真设定，未经现场标定。计算不修改当前舞台，不占用抓箱推流控制权，也不向设备发送指令。

## 项目定位

本项目不是单纯的三维模型查看器，而是一套面向港口自动化设备的数字孪生基础平台，目标是把 RTG、集装箱、车辆、堆场环境和实时设备数据组织成同一个可扩展系统。

- **Blender**：视觉资产源文件，负责建模、材质和基础动画。
- **OpenUSD / Omniverse**：数字世界与高真实感渲染中心，负责资产组合、场景分层、光照、天气和实时画面。
- **Isaac Sim / ROS2**：后续物理仿真、传感器模拟、设备控制和消息通信层。
- **WPF**：面向操作员的桌面控制中心和业务界面，而不是高精度模型的第二份维护端。
- **AI Agent**：通过 Omniverse 面板用中文查询任务、设备与库存，切换相机、控制数字设备及调用仿真流程；接口限定在项目提供的 38 个工具内。智能调度优化、异常分析和故障预测仍属于后续方向。

## WPF 项目的定位

WPF 客户端负责数字孪生系统的“操作台”：显示实时状态、作业任务、告警、趋势、设备参数和控制入口，并与后端或 ROS2 网关交换业务数据。

高精度三维画面建议由 Omniverse 渲染后，以实时视频流方式接入 WPF。这样 WPF 不需要再次导入整套 USD/OBJ 高精度模型，也不用承担 RTX 渲染和场景同步；它只需要显示视频流，并在画面周围叠加设备状态、按钮、报警和任务信息。控制命令从 WPF 发往控制服务/ROS2，设备状态再回传到 WPF 和 Omniverse，二者共享同一份实时数据。

```text
PLC / 传感器 / 作业系统
          │
          ▼
  数据服务 / ROS2 网关
      ┌───┴───────────────┐
      ▼                   ▼
Omniverse / Isaac Sim     WPF 客户端
场景、仿真、RTX 渲染       状态、告警、任务、控制
      │                   │
      └── 实时视频流 ──────►│
```

现有 OBJ 方案可以保留为离线、低配或断流时的轻量备用视图，但不建议让 WPF 同时维护一套与 Omniverse 重复的高精度模型和动画逻辑。

## 六步实施路线

以下顺序来自 `doc/智慧港口数字孪生平台方案总结.pdf`，并结合当前工程状态进行了落地说明。

1. **安装 Omniverse 开发环境**：准备 Omniverse/Kit、OpenUSD 和 RTX 运行环境。当前已完成。
2. **创建第一个 USD 场景**：建立可组合的场景入口、环境层和资产层。当前入口为 `omniverse/scenes/smart_port.usda`，已完成基础搭建。
3. **导入 RTG 模型**：从 Blender 导出 USD，确定中间 RTG 为正式动态设备，左右两台作为静态背景；大车、小车、吊具、绳索和大车附件的基础动画校验已经完成，碰撞代理和正式物理关节仍待完善。
4. **实现白天、夜晚、雨雾环境**：已有昼夜与时间控制、道路及设备照明、四档雨天、雾天和海面运动；继续完善不同渲染负载下的性能预算与传感器一致性。
5. **接入 ROS2 控制**：把大车、小车、吊具、集装箱和传感器状态映射到 ROS2 Topic/Service/Action，并建立 WPF 到控制网关的命令与状态闭环。
6. **扩展 AI Agent 智能调度**：Omniverse 面板已支持中文问答及 38 个运行接口，覆盖视角、设备、任务、库存、仿真与环境；后续完善调度优化、故障预测与异常诊断。

## 当前 RTG 资产

- 中间 RTG：`RTG_PRIMARY_DYNAMIC`，作为正式动态 RTG。
- 左右 RTG：`RTG_STATIC_LEFT`、`RTG_STATIC_RIGHT`，作为静态场景模型。
- 动作控制器：大车 `ANIM_CTRL_RTG_GANTRY_TRAVEL`、小车 `ANIM_CTRL_RTG_TROLLEY_TRAVEL`、吊具 `ANIM_CTRL_RTG_HOIST_VERTICAL`。
- 地面静态集装箱不进入导出资产，后续由实时数据实例化；吊运箱、卡车载箱和船上集装箱保留。

## 快速开始

1. 在 Omniverse 中打开 `omniverse/scenes/smart_port.usda`。
2. 场景通过 payload 加载 `omniverse/assets/rtg/RTG_Model.usdc`。
3. 天空、太阳光和海面材质位于 `omniverse/scenes/environment.usda`。
4. 修改 Blender 模型后，先运行 `omniverse/scripts/configure_rtg_roles.py` 修复 RTG 角色和层级，再运行 `omniverse/scripts/export_usd.py` 重新导出。
5. `omniverse/scenes/rtg_simready.usda` 负责非破坏性的 SimReady 元数据和动态绳索覆盖。

如果希望场景加载后自动看到之前的海面波浪和船舶晃动效果，请使用
`omniverse/scripts/launch_isaac_sim_project.py` 启动；该启动器默认开启海面运动。
需要静态场景或传感器采集时，加上 `--disable-sea-motion`。

## 使用中文 Agent

Smart Port Composer 和 Isaac Sim 项目启动器会自动加载 `smartport.agent_panel` 并显示
视口悬浮界面：底部中央输入，右下角显示返回和历史记录。可从
**Window > Smart Port Agent** 隐藏或重新显示；仅在其他
Kit 应用中打开 USD 文件时，还需要手动启用此扩展。

1. 打开 `omniverse/scenes/smart_port.usda`。
2. 点击输入区的 **Settings**，填写 **Chat Completions URL**、**Model** 和 **API Key**。项目预填的
   DeepSeek 地址为 `https://api.deepseek.com/chat/completions`，模型为 `deepseek-flash`；
   可按实际账号配置修改模型，也可接入兼容 Chat Completions 的服务。
3. 点击 **Save URL / Model** 保存地址和模型，关闭设置窗口，在视口底部中央输入中文后点击 **Send**。
   API Key 仅保留在当前会话，也可在启动前设置 `DEEPSEEK_API_KEY`；
   `SMARTPORT_AGENT_API_KEY` 的优先级更高。

面板按钮保持英文，助手默认用简体中文回答；只有明确要求其他语言时才切换。
中文字体与字符集在应用启动时加载，更新扩展后需完整重启 Kit 一次。
如果仍看到问号，请确认 Windows 已安装 SimHei（`C:/Windows/Fonts/simhei.ttf`），
并从应用启动时加载扩展，不能只在已启动的窗口中热加载字体。

| 想做的事 | 可直接输入的中文口令 |
|---|---|
| 平台下方正看吊具和箱顶 | 从小车架平台下面正着往下看吊具和箱顶，使用广角并跟随小车。 |
| 扩大下视范围 | 保持平台下方正下视，把视野角调到 130 度。 |
| 查询任务 | 查看当前 RTG、岸桥和 IECS 任务及阶段。 |
| 查询箱区 | 查看 4C41 贝位的箱区图、每排层数和库存来源。 |
| 移动数字 RTG | 将 RTG 在 5 秒内移动到 4C03 贝位中心。 |
| 移动数字岸桥 | 将 STS_04 的小车移动到 5 米，完成后报告位置。 |
| 启动数据驱动 | 启动本机 TwinState receiver，接收 PLC 数据驱动 RTG。 |
| 启动无 PLC 仿真 | 启动 RTG 虚拟仿真。 |
| 查询接口 | 列出当前可以调用的接口和参数。 |

运动和任务启动会弹出 **Confirm / Cancel**。接口返回 `running` 或 `moving`
表示已启动，是否到达需要继续查询设备或操作状态。小车平台下方预设
`target=trolley, view=under_trolley` 默认水平视野为 110 度，可调整到 30～140 度，
随大车／小车移动，起升不会改变相机安装高度。

实时模式需要先运行下文的 Twin Service；Agent 的“启动 TwinState receiver”只负责
Kit 内接收器。无 PLC 仿真和 TwinState 驱动会占用同一套 RTG，切换前应明确停止
当前驱动。完整参数和运行条件见 [Agent 接口清单](omniverse/docs/AGENT_INTERFACES.md)。

## 运行与调试指令

第三方主动控制数字 RTG 时，使用 [ZMQ PLC 接口](omniverse/docs/RTG_PLC_ZMQ.md)：
先运行 `python services/rtg_plc_zmq_service.py`，再在 Kit 启动
`rtg_plc_scene_driver.start_rtg_plc_driver()`。第三方以 PUB 连接 5515 发指令，
以 SUB 连接 5516 订阅参数；默认端口方向按本项目需求，与原文档相反。
此入口与下文外部 PLC/TwinState 数据接收模式分别使用，运动前需申请控制合。

以下 Python 指令需要在 Omniverse Kit 的 Script Editor 中执行，并且应先打开
`omniverse/scenes/smart_port.usda`。模拟任务和实时 PLC 接收器会写入同一套
RTG 会话层变换，二者不要同时运行。

### 脚本入口速查

| 文件 | 在哪里运行 | 用途 | 是否直接运行 |
|---|---|---|---|
| `omniverse/scripts/rtg_simulation_driver.py` | Omniverse Kit Script Editor | 启动虚拟任务、随机仿真库存和 RTG 动画 | 是，用 `exec(open(...).read())` |
| `omniverse/scripts/rtg_isaac_physics.py` | Isaac Sim Script Editor | 显式启用 RTG 刚体、碰撞代理、三条物理关节和线性驱动 | 是，先打开场景再执行 |
| `omniverse/scripts/rtg_lidar_fleet.py` | Isaac Sim Script Editor | 创建 L1-L24 共 24 路 RTX LiDAR 并导出合并点云 | 是，建议冻结 RTG 后执行 |
| `omniverse/scripts/rtg_twin_state_receiver.py` | Omniverse Kit Script Editor | 接收真实 TwinState、驱动场景并维护真实库存 | 是，用 `exec(open(...).read())` |
| `omniverse/scripts/rtg_viewport_only_livestream.py` | Omniverse Kit Script Editor | 启动跟随 RTG 的 viewport-only WebRTC 画面 | 是，加载与启动命令必须一次执行 |
| `services/rtg_twin_service.py` | 项目根目录 PowerShell | 订阅 PLC/RCMS，向 Omniverse 发布 TwinState | 是，用系统 Python |
| `omniverse/scripts/generate_yard_inventory.py` | 项目根目录 PowerShell | 生成仿真随机库存或空的真实库存缓存 | 是，用系统 Python |
| `omniverse/scripts/yard_inventory.py` | 由上述脚本自动导入 | 库存模型、原子保存、任务结算 | 否 |
| `omniverse/scripts/rtg_task_state_machine.py` | 由仿真器和接收器自动导入 | LOAD/UNLOAD/SWITCH 状态机 | 否 |
| `omniverse/scripts/rtg_live_control.py` | 由接收器自动导入 | RTG 大车、小车、吊具和伸缩吊具控制 | 否 |

### 吊具上侧面 L6-L13 雷达扫描

启动器提供一个只启用吊具四周 8 个雷达的低负载模式。L6-L13 按四个侧面布置为
四个角点加四个侧面中点，安装点使用吊具/提升架局部坐标，因此会随吊具运动；
启动时会在返回状态中打印 `anchors`、`positions`、`installationSides` 和
`orientationsWXYZ` 供检查。每个雷达独立朝吊具内侧并向下倾斜 35°，覆盖箱顶和
箱体上部侧面，同时减少吊具结构遮挡。
采集函数默认按雷达串行启用 GMO 输出，避免 8 个 OS1 高分辨率渲染产品同时抢占
RTX/FIF 资源；最终仍会合并为一个世界坐标点云文件。

PowerShell 单行启动：

```powershell
& "D:\isaacsim\python.bat" "D:\dnt\project\Smart Port RTG Digital Twin\omniverse\scripts\launch_isaac_sim_project.py" --load-live-inventory --enable-rtg-lidar-spreader --freeze-rtgs --rtg-bay "3C/002" --lidar-config OS1 --lidar-variant OS1_REV7_128ch10hz512res --lidar-far-range 60
```

Isaac Sim 进入界面后按 Play，再在 Script Editor 一次执行下面的整段代码。它会
采集 L6-L13 各 1 帧，并将世界坐标点云合并成一个文件组：

```python
import asyncio

async def capture_spreader_lidar():
    try:
        result = await capture_rtg_lidar_fleet_pointcloud(
            timeout_frames=300,
            warmup_frames=20,
            min_scans=1,
            output_frame="world",
            output_stem="rtg_spreader_L6_L13",
            reset_accumulation=True,
            hold_pose=False,
            serial=True,
        )
        print("合并点云采集完成:", result)
    except Exception as error:
        print("点云采集失败:", repr(error))

asyncio.ensure_future(capture_spreader_lidar())
```

合并结果位于 `outputs/rtg_pointcloud/` 下的
`rtg_spreader_L6_L13_world.ply`、`.pcd` 和 `.npy`。其中 PLY/PCD/NPY 是同一份
世界坐标点云的三种格式；每个雷达的单独文件也会同时保留，便于排查安装位置。

### 常用运行模块 Python 命令速查

下面每个 Python 代码块都应在 Kit Script Editor 中**整块一次执行**。不要先单独
执行 `exec(...)`，再在下一次执行中调用启动函数；不同执行可能使用不同临时作用域。
除特别说明外，都应先打开 `omniverse/scenes/smart_port.usda`。

| 模块 | 是否需要手工启动 | 启动后常用命令 |
|---|---|---|
| 无 PLC 仿真任务 | 是 | `publish_simulated_task(...)`、`get_simulation_status()`、`stop_simulation()` |
| PLC/TwinState 实时接收 | 加载脚本后自动启动 | `get_latest_state()`、`get_yard_inventory_status()`、`stop_live_driver()` |
| 手柄/键盘远程手动 | 是 | `get_gamepad_manual_status()`、`stop_gamepad_manual_mode()` |
| viewport-only WebRTC | 是 | `restore_kit_ui()`；浏览器打开 `http://localhost:8011` |
| C01-C33 虚拟相机 | 创建后可点击绿色标记 | `open_rtg_virtual_camera(n)`、`save_rtg_virtual_camera_layer()` |
| 真实 RTSP 相机弹窗 | 创建虚拟相机时自动启动 | `stop_rtg_camera_popup()` |
| 吊具四宫格模型相机 | 手动模式会自动管理 | `stop_rtg_model_camera_grid()` |
| RTG/集装箱/车辆信息面板 | 实时接收器内部自动管理 | 无需加载旧 popup 脚本 |
| 库存、状态机、实时运动控制 | 仿真器或实时接收器自动导入 | 不应直接执行模块文件 |

无 PLC 仿真任务：

```python
exec(open(r"D:/dnt/project/Smart Port RTG Digital Twin/omniverse/scripts/rtg_simulation_driver.py", encoding="utf-8").read())
start_simulation()
```

PLC/TwinState 实时模式先在项目根目录 PowerShell 启动桥接服务：

```powershell
python services\rtg_twin_service.py --config services\rtg_twin_service.config.json
```

然后在 Kit Script Editor 加载实时接收器；该脚本会自动调用
`start_live_driver("127.0.0.1", 48700)`：

```python
exec(open(r"D:/dnt/project/Smart Port RTG Digital Twin/omniverse/scripts/rtg_twin_state_receiver.py", encoding="utf-8").read())
```

手柄或键盘远程手动模式：

```python
exec(open(r"D:/dnt/project/Smart Port RTG Digital Twin/omniverse/scripts/rtg_gamepad_manual_control.py", encoding="utf-8").read())
start_gamepad_manual_mode()
```

viewport-only WebRTC（默认 1920x1080、60 FPS）：

```python
exec(open(r"D:/dnt/project/Smart Port RTG Digital Twin/omniverse/scripts/rtg_viewport_only_livestream.py", encoding="utf-8").read())
start_viewport_only_livestream()
```

C01-C33 虚拟场景相机：

```python
exec(open(r"D:/dnt/project/Smart Port RTG Digital Twin/omniverse/scripts/rtg_virtual_cameras.py", encoding="utf-8").read())
create_rtg_virtual_cameras()
open_rtg_virtual_camera(1)
```

真实 RTSP 相机弹窗也可单独启动（例如没有先创建虚拟相机时）：

```python
exec(open(r"D:/dnt/project/Smart Port RTG Digital Twin/omniverse/scripts/rtg_camera_popup.py", encoding="utf-8").read())
start_rtg_camera_popup()
```

吊具四宫格模型相机通常由远程手动模式自动打开。独立调试命令为：

```python
exec(open(r"D:/dnt/project/Smart Port RTG Digital Twin/omniverse/scripts/rtg_model_camera_grid.py", encoding="utf-8").read())
import omni.usd
start_rtg_model_camera_grid(omni.usd.get_context().get_stage())
```

`rtg_live_control.py`、`rtg_task_state_machine.py`、`yard_inventory.py` 以及当前
RTG/集装箱/车辆点击信息面板都由上层运行模块负责加载。正常运行时不要再手工执行
`rtg_device_info_popup.py`、`rtg_container_info_popup.py` 等旧的独立 popup 服务，
否则可能产生重复选择监听或重复窗口。

推荐按以下二选一流程运行：

```text
仿真：打开 smart_port.usda
  -> 在 Script Editor 执行 rtg_simulation_driver.py
  -> 调用 publish_simulated_task(...)

真实：PowerShell 启动 services/rtg_twin_service.py
  -> 打开 smart_port.usda
  -> 在 Script Editor 执行 rtg_twin_state_receiver.py
```

### 1. 发布模拟作业任务

没有 PLC 数据时，可使用模拟驱动完整调试箱区渲染、集卡进出、吊具抓放和
LOAD、UNLOAD、SWITCH 三种作业状态机：

```python
try:
    stop_live_driver()
except NameError:
    pass

exec(open(r"D:/dnt/project/Smart Port RTG Digital Twin/omniverse/scripts/rtg_simulation_driver.py", encoding="utf-8").read())
start_simulation()
```

`exec(...)` 加载脚本后不会连接 PLC；`start_simulation()` 创建仿真更新循环，
并自动读取 `omniverse/data/yard_inventory.sim.json`。重复执行脚本会先停止
旧仿真，避免两个更新循环同时控制 RTG。调用 `start_simulation()` 后会立即
显示随机箱区，不需要先发布任务；控制台应输出 `stacks=62`、
`containers=574`。

出箱：从 `3C/063` 的第2排第4层抓箱并放到集卡：

```python
publish_simulated_task(
    work_type="UNLOAD",
    start_pos="3C6324",
    bay_map="441000",
    container_size=20,
    container_no="SIM-UNLOAD-001",
)
```

进箱：从集卡抓箱并放到 `3C/063` 的第2排第1层：

```python
publish_simulated_task(
    work_type="LOAD",
    end_pos="3C6321",
    bay_map="401000",
    container_size=20,
    container_no="SIM-LOAD-001",
)
```

翻箱：从第2排第3层移动到第5排第1层：

```python
publish_simulated_task(
    work_type="SWITCH",
    start_pos="3C6323",
    end_pos="3C6351",
    bay_map="441000",
    container_size=20,
    container_no="SIM-SWITCH-001",
)
```

位置格式为“堆场 + 贝号 + 排 + 层”，例如 `3C6324` 表示
`3C/063，第2排，第4层`。常用调试命令：

```python
get_simulation_status()   # 查看当前状态机阶段和任务
clear_simulated_task()    # 清除当前模拟任务
stop_simulation()         # 停止模拟驱动
```

### 2. 订阅 PLC 和任务消息

实时链路为：

```text
PLC ZMQ :5515 + task/runinfo ZMQ :7065
  -> services/rtg_twin_service.py
  -> TCP 127.0.0.1:48700（每行一个 TwinState JSON）
  -> omniverse/scripts/rtg_twin_state_receiver.py
  -> RTG、箱区、集卡和状态机
```

先在项目根目录的 PowerShell 中启动桥接服务：

```powershell
python services\rtg_twin_service.py --config services\rtg_twin_service.config.json
```

然后在 Kit Script Editor 中启动实时接收与模型驱动：

```python
try:
    stop_simulation()
except NameError:
    pass

exec(open(r"D:/dnt/project/Smart Port RTG Digital Twin/omniverse/scripts/rtg_twin_state_receiver.py", encoding="utf-8").read())
```

`exec(...)` 会自动调用 `start_live_driver()`，连接 `127.0.0.1:48700`，
并读取 `omniverse/data/yard_inventory.live.json`。无需再手工调用一次
`start_live_driver()`；只有停止后重启或修改地址时才需要调用它。

调试命令：

```python
get_latest_state()             # 查看最近一帧 PLC + 任务快照
apply_latest_state_once()      # 手工重放最近一帧
get_yard_inventory_status()    # 查看模式、同步状态、统计和已结算任务
reload_yard_inventory()        # 重载本地缓存；真实模式仍保持待同步
stop_live_driver()             # 停止 TCP 接收和场景更新
start_live_driver("127.0.0.1", 48700)  # 停止后重新启动
```

如果业务系统能导出一份与库存 JSON 同结构的权威全场快照，在 Script Editor
中调用：

```python
synchronize_live_yard_inventory(
    r"D:\path\authoritative_inventory.json"
)
```

只检查服务的数据转换而不持续运行：

```powershell
python services\rtg_twin_service.py --once
python services\rtg_twin_service.py --once --plc-json path\to\Yard_PLC_RTG_220.json --task-json path\to\Yard_TaskInfo_RTG_220.json
```

跳板机主动拉取、消息落盘和 WPF 调试端口说明见
[`services/README.md`](services/README.md)。

### 3. 全场持久化箱区库存

仿真和真实库存使用完全隔离的文件：

- `omniverse/data/yard_inventory.sim.json`：固定随机种子的虚拟库存，只由
  `rtg_simulation_driver.py` 使用。
- `omniverse/data/yard_inventory.live.json`：真实链路的本地缓存，初始为空，
  绝不加载随机箱子。

两份快照都覆盖 1C-4C 的全部 314 个逻辑贝位，记录箱子的尺寸、高度、类型和
来源任务。Omniverse 将当前模式的库存恢复到
`/World/LiveContainers/YardInventory`；任务执行期间仅使用临时工作箱区和
车辆对象。

真实模式每次启动都将本地文件视为可能过期的缓存：

- 任务带有合法 `bayMap` 时，先用权威箱区图校准本次作业贝位，再允许结算。
- 同一任务后续补发或修正箱区图、逐箱高度时，也会更新对应库存与现场渲染；
  `000000` 会清除该贝位的旧箱子。任务六位图表示各排数量，逐箱高度以
  `baySlotHeights` 为准；缺少逐箱高度时沿用有效数据或默认层高。
- 缺少 `bayMap` 时标记为 `PENDING`，保留现场并阻止错误库存写入。
- 跨贝 `SWITCH` 还需要 `targetBayMap`，或先同步一份权威全场快照。
- 快照损坏、源箱不匹配或写盘失败时降级并限频告警，不会让 Kit 驱动崩溃；
  写盘失败会同时回滚内存事务。

成功任务按 `taskId` 幂等结算：

- `LOAD`：向目标排层增加箱子。
- `UNLOAD`：从源排层移除箱子。
- `SWITCH`：将源箱移动到目标排层，可跨贝位。

结算采用原子文件替换。失败、取消或无法定位源箱时不会修改库存，也不会清除
任务现场。任务成功后只清理集卡、吊起箱和临时工作箱区，持久箱区继续保留。

需要重新生成可复现的随机初始快照时，在项目根目录运行：

```powershell
python omniverse\scripts\generate_yard_inventory.py --mode random --seed 20260729
```

省略 `--output` 时固定写入
`omniverse/data/yard_inventory.sim.json`，不会覆盖真实库存。

生成空的真实库存缓存：

```powershell
python omniverse\scripts\generate_yard_inventory.py --mode empty --output omniverse\data\yard_inventory.live.json
```

这条命令会覆盖真实库存缓存，只应在初始化或明确需要重置测试数据时执行。

可分别用 `SMART_PORT_SIM_INVENTORY_PATH` 和
`SMART_PORT_LIVE_INVENTORY_PATH` 指定库存文件。两种模式不接受同一个
通用默认变量，避免误把随机仿真库存接入真实链路。

### 4. 创建和打开 RTG 虚拟相机

加载虚拟相机工具：

```python
exec(open(r"D:/dnt/project/Smart Port RTG Digital Twin/omniverse/scripts/rtg_virtual_cameras.py", encoding="utf-8").read())
```

只在当前会话创建 C01-C33；创建时会把 Cxx 标签贴近绿色标记，并自动开启
绿色标记点击后的真实 RTSP 摄像头弹窗：

```python
create_rtg_virtual_cameras()
open_rtg_virtual_camera(1)
```

创建完成后直接点击任意绿色 Cxx 标记即可打开对应摄像头画面。无 UI 或需要
单独管理弹窗时，可使用 `create_rtg_virtual_cameras(start_camera_popup=False)`；
也可用 `align_labels=False` 跳过标签对齐。

切换其他相机：

```python
open_rtg_virtual_camera(12)
open_rtg_virtual_camera(33)
```

将相机永久保存到 `omniverse/scenes/rtg_virtual_cameras.usda`：

```python
save_rtg_virtual_camera_layer()
```

该层已经由 `smart_port.usda` 组合，保存后重新打开或重新加载场景即可自动得到
C01-C33。需要重建当前会话相机时可再次调用 `create_rtg_virtual_cameras()`；
清理当前会话生成的相机使用 `cleanup_rtg_virtual_cameras()`。

### 5. 启动 viewport-only WebRTC 画面

IECS 账号单人运行五单联动或 76 台五类作业时，双击 `start_iecs_high_fps.cmd`，在 `http://localhost:8011/` 登录。
这个入口将主视频流分配给 IECS，固定三维视口与视频均为 1920×1080，使用 DLSS 质量档，默认目标为 60 FPS。可在工作台查看实际播放帧率和接收分辨率。
选择「真实 IECS 调度」→「76 台五类作业接入」后，按[五类作业联测说明](omniverse/docs/IECS_RUN.md#76-台边缘设备五类作业联测)派单。
五票联调步骤见[本机三维五单联动](omniverse/docs/IECS_RUN.md#本机三维五单联动)。
测试 16 台桥吊、30 台 RTG 和 30 辆车同时运动时，在「真实 IECS 调度」选择「76 台边缘联测」。参见[76 台边缘设备同步运动测试](omniverse/docs/IECS_RUN.md#76-台边缘设备同步运动测试)。

**多账号 1080p 启动**　保存场景并关闭当前 Kit 后，运行根目录的
`start_webrtc_balanced.cmd`，管理画面为 `1920×1080`，目标帧率为 60 FPS。
浏览器打开 `http://localhost:8011/`。外四共享主视口默认使用自适应 DLSS，从质量档启动，按持续渲染帧率在质量、平衡、性能三档之间调节。输出分辨率固定，材质异步加载，关闭景深、运动模糊与插帧。其他场景沿用质量档。
需要固定画质时运行 `start_webrtc_balanced.cmd --render-profile quality`，也可指定 `balanced` 或 `performance`。传入 `--render-profile scene` 可使用场景保存的 RTX 设置。详见[外四主视口性能设置](doc/time_of_day.md#外四主视口性能设置)。
集卡司机使用独立的 `1920×1080 @ 30 FPS` 画面；RTG、STS司机保持 `1280×720 @ 20 FPS`。帧率为目标值，集卡面板显示实际接收分辨率与帧率。

**无窗口 2K 启动（避免 Windows 标题栏导致 2560×1421）：**

先保存场景并关闭当前 Kit，然后双击项目根目录的
`start_webrtc_headless_2k.cmd`。它使用 `--no-window` 在后台打开
`outputs/waigaoqiao_blender/Waigaoqiao_Kit.usda`，自动启动 `2560×1440 @ 60 FPS` 的
WebRTC 服务。浏览器打开 `http://localhost:8011` 后自动连接 2K 视频流，
页面只显示画面，隐藏网页标题、连接按钮与白色外边距。
双击根目录的 `open_port_view.cmd` 可通过 Edge 独立画面窗口打开；
两个 WebRTC 入口都读取 `omniverse/config/project.json` 的 `webStage`。运行原有装卸演示时，可用 `start_webrtc_balanced.cmd --stage omniverse/scenes/smart_port.usda`。

外高桥场景沿用原网页账号。RTG 驾驶页和 RTG06 驾驶页共用 1C46 的 RTG06，可操作三轴，并对 40 尺示范箱执行仿真闭锁和开锁。岸桥驾驶页可在 STS_01 侧操作船上的 20 尺和 40 尺演示箱。集卡驾驶页使用外高桥路面和 01 号集卡，集卡停在岸桥交接位时可接箱。

在 IECS 工作台点击「启动仿真」，选择「场内转栈」提交 40 尺箱任务。第一次提交把 1C46 第 3 排的箱移到 01 号集卡，第二次提交把箱放回原位。全港车辆调度、船岸到堆场路线和现场 IECS 接入仍需标定。

在普通浏览器窗口中按 `F11` 可隐藏标签页和地址栏。
需要原连接控制栏时，打开 `http://localhost:8011/?controls=1`；
纯画面入口可用 `?resolution=1920x1080` 显式选择 1080p。
Agent 输入框和返回区仍显示在推流画面中。本地没有 Kit 窗口；需要本地窗口时，
退出该后台实例，再使用原来的 Composer 启动入口。
WebRTC 模式默认隐藏黄色选中轮廓，鼠标仍可切换视角和点选对象。
网页底部的 Agent 输入框使用浏览器原生文本输入，支持中文输入法；
Settings 直接打开网页设置弹窗，中文文本通过同源接口交给 Kit 主线程。
API Key 不会通过查询接口返回，也不会保存到浏览器或项目文件。

HTTP / 信令 / 视频端口分别保持 `8011 / 49100 / 47998`。
启动器发现 HTTP 或信令端口被占用时会停止，不会强制关闭已有 Kit 或丢弃未保存场景。
运行记录位于 `.cache/webrtc-headless/latest.json`，其中包含 PID、日志和就绪状态路径。
已准备好的命令可用 `python omniverse/scripts/launch_kit_webrtc.py --dry-run` 检查。
自定义 Kit 安装位置可设置 `SMARTPORT_KIT_ROOT`，或传入 `--kit-root`。

**在已打开的 Kit 中启动：**

打开 `smart_port.usda` 后，在 Kit Script Editor 中将下面两行一起选中并一次执行：

```python
exec(open(r"D:/dnt/project/Smart Port RTG Digital Twin/omniverse/scripts/rtg_viewport_only_livestream.py", encoding="utf-8").read())
start_viewport_only_livestream()
```

Script Editor 的不同执行可能使用独立临时作用域，因此不能只在一次执行中加载脚本，
再在下一次执行中单独调用 `start_viewport_only_livestream()`；否则会出现
`NameError`。启动成功后，在浏览器或 WPF WebView2 中打开
`http://localhost:8011`。

默认流规格为 `1920x1080 @ 60 FPS`。viewport-only 模式会隐藏 Kit 面板和
Viewport 页签栏，固定完整 1080p 捕获区域，并保留原生鼠标视角操作、滚轮缩放、
RTG 跟随以及点击 RTG、集装箱和车辆打开信息面板的功能。鼠标调整后的相对视角
会在 RTG 移动时继续保持。

按 `Ctrl+Shift+F12` 可退出 viewport-only 模式并恢复 Script Editor、Stage、
Property 等 Kit 窗口，也可以在仍可执行 Python 时调用：

```python
restore_kit_ui()
```

如需测试 120 FPS，可在启动时显式覆盖：

```python
exec(open(r"D:/dnt/project/Smart Port RTG Digital Twin/omniverse/scripts/rtg_viewport_only_livestream.py", encoding="utf-8").read())
start_viewport_only_livestream(target_fps=120)
```

120 FPS 会增加 WebRTC 编码压力；任务面板文字或堆场细线发糊时，应优先使用默认
60 FPS。当前脚本默认允许网页动态调整分辨率，`start_viewport_only_livestream_2k()`
请求 `2560×1440`。窗口模式仍可能受 Windows 可用客户区尺寸限制；需要完整的
2K 画面时使用上方无窗口启动入口。更换启动方式前先断开网页连接并关闭已有 Kit，
避免旧的 primary stream 占用端口或返回 `NVST_R_BUSY`。

## 目录

- `blender/`：Blender 源模型。
- `omniverse/`：可直接打开的 Omniverse/OpenUSD 内容工程。
- `omniverse/extensions/smartport.agent_panel/`：Agent 面板、接口目录和运行适配。
- `services/`：PLC／任务消息接入与 TwinState 发布服务。
- `tests/`：业务、库存、Agent 和 USD 场景回归测试。
- `doc/`：智慧港口数字孪生平台方案文档。
- `tmp/`、`outputs/`：本地诊断、预览和采集结果，已从 Git 忽略；日志、缓存及 Python 字节码同样不提交。

结合[方案 PDF](doc/智慧港口数字孪生平台方案总结.pdf)，工程已有视觉资产、USD 场景、
数据驱动、作业演示与 Agent 交互。后续重点是完善物理吊装验证、ROS2 闭环与业务系统集成。

| PDF 阶段 | 当前状态 | 还需要做 |
|---|---|---|
| 1. RTG 模型转 USD | 已完成 | 整理生产级模型层级 |
| 2. SimReady RTG | 物理原型已搭建 | 已有质量、三条 Prismatic Joint、Drive、限位和可逆激活脚本；碰撞代理和完整吊装验证待完成 |
| 3. 港区环境 | 演示级已完成 | 已有白天/夜晚、道路灯、RTG 横梁灯、四档雨天和雾天效果；还需统一物理与传感器环境 |
| 4. Isaac Sim + ROS2 | 部分开始 | 已有可显式启用的 Isaac Physics 原型；ROS2 控制、状态回传和传感器仿真待接入 |
| 5. AI Agent | 中文问答及 38 个运行接口已接入 | 调度优化、故障诊断、预测维护 |
| 展示端 | 尚未正式接入 | WPF/Unity/Web 与数字孪生数据联动 |

## 最优先：把 RTG 做成 SimReady 设备

建议先做一台标准 RTG：

- 清理模型里重复的 39 组控制器，仅保留一套正式 RTG。
- 将模型拆成：
  - `Gantry`：大车及门架
  - `Trolley`：小车
  - `Hoist`：吊具升降系统
  - `Spreader`：吊具
  - `Payload`：被吊集装箱
- 建立三个主要移动关节：
  - 大车：Y 轴 Prismatic Joint
  - 小车：X 轴 Prismatic Joint
  - 吊具：Z 轴 Prismatic Joint
- 为关节设置行程、最大速度、加速度、阻尼和急停限制。
- 添加简化碰撞体、质量、重心和惯量。
- 添加吊具锁箱/解锁状态，集装箱不能再依靠“显示/隐藏动画”模拟装卸。
- 车轮、卷筒和滑轮旋转可以后做；它们主要影响视觉，不是第一阶段控制闭环的必要条件。

现有运动分析见 [RTG_ANIMATION_ANALYSIS.md](omniverse/docs/RTG_ANIMATION_ANALYSIS.md)。

## 第二步：完成一次完整装卸循环

在接 ROS2 之前，先在 Isaac Sim 内部完成手动控制：

1. 大车移动到目标贝位。
2. 小车移动到集装箱上方。
3. 吊具下降。
4. 对位并锁箱。
5. 起升集装箱。
6. 大车/小车移动。
7. 下降、解锁并放箱。
8. 验证碰撞、限位和急停。

这是后续 ROS2、实时数据和 AI Agent 的共同基础。这个循环没有打通，直接做 AI 调度意义不大。

## 第三步：接入 ROS2 和实时状态

建议先定义一套稳定接口：

- 控制命令：大车速度、小车位置、吊具高度、锁箱/解锁、急停。
- 状态数据：三个机构的位置和速度、吊具状态、载荷、限位、故障码。
- ROS2 标准数据：
  - `/joint_states`
  - `/tf`
  - `/rtg/command`
  - `/rtg/status`
  - `/rtg/alarm`
  - `/spreader/lock`
- 为以后真实 PLC 数据预留 ROS2 与 OPC UA/MQTT 的适配层。
- 加入时间戳和设备 ID，保证真实港口状态能稳定映射到数字世界。

## 第四步：实时生成集装箱

你已经把地面的静态箱子移除了，这是正确方向。后续需要：

- 建立一个轻量化集装箱 USD 原型。
- 使用 USD Instance/Point Instancer 批量生成。
- 数据字段包含箱号、尺寸、颜色、堆场贝位、层高、状态和目标位置。
- 根据实时堆场数据增删或移动实例。
- 被吊箱从实例系统切换到独立刚体，落箱后再归还实例系统。

这能显著降低 RTX 5060 8GB 的显存压力。

## 第五步：环境与性能

目前已有白天天空、太阳光、夜间照明和较真实的海面：

- [environment.usda](omniverse/scenes/environment.usda)
- [天空纹理](omniverse/materials/textures/day_harbor_sky_360.png)
- [海面法线纹理](omniverse/materials/textures/harbor_water_normal.png)

已有四档雨天、雾天、湿地表面效果与天气控制，详见
[雨天说明](doc/rain_modes.md)和[雾天说明](doc/fog_modes.md)。后续继续完善：

- Payload 按区域加载。
- 重复 RTG、车辆、集装箱使用实例。
- 为远处港区建立 LOD 或代理模型。
- 建立性能预算：显存、帧率、启动时间和场景对象数量。

建议以 RTX 5060 8GB 为基准，先保证实时模式稳定达到约 30 FPS，并给系统和后续传感器留出显存空间。

## 第六步：传感器和 AI

传感器建议按最小闭环逐步增加：

- 吊具俯视相机：箱角和锁孔对位。
- 载荷/称重传感器。
- 大车、小车和起升限位。
- 防碰撞距离传感器。
- 后续再增加激光雷达、OCR 和箱号识别。

中文 Agent 已能调用现有运行接口；后续智能能力按以下方向推进：

- 第一阶段：规则调度，作为基准。
- 第二阶段：RTG 作业路径与任务排序优化。
- 第三阶段：视觉对位和异常检测。
- 第四阶段：电机、制动器、钢丝绳等故障预测。
- 第五阶段：调度 Agent 与维护 Agent 协同。

## WPF 项目的定位

PDF 写的是 Unity/Web，但你的 WPF 项目也可以继续使用。建议：

- Omniverse/Isaac Sim 负责三维场景、物理仿真和传感器。
- ROS2 或服务层负责实时数据。
- WPF 负责设备状态、报警、任务列表、趋势图和操作界面。
- 三维画面优先使用 Omniverse 视频流或远程渲染，不建议再把整个高精度港区转成 OBJ 塞进 WPF。

最合理的下一项工作是：**提取一台标准 RTG，建立大车、小车、吊具三个可控制关节，并在 Isaac Sim 中完成一次手动吊箱循环。**完成这一步后，再接 ROS2。
更详细的 Omniverse 工作流见 [`omniverse/README.md`](omniverse/README.md)。



PLC / TOS / 任务系统
        ↓
RTG Twin Service
        ↓
Omniverse Extension
        ↓
RTG / 集卡 / 箱区实时渲染

AI 智能体
        ↘
         任务规划 / 风险预警 / 翻箱建议 / 可视化解释
