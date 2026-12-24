# 港区实时时钟与昼夜照明

通过 Smart Port Kit 启动外四 `waisi.usda` 或经典港区，默认跟随北京时间（UTC+8）。运行中的旧实例需重新启动 Kit 才能加载新脚本。普通 USD 查看器只显示静态场景。

## 上海实况天气

外四桌面版和默认 WebRTC 服务打开 `waisi.usda` 时自动跟随上海天气。时钟立即按当前日期和时间初始化。后台首次取得有效观测后更新天气，无需等待用户登录或配置大模型。不会为经典演示、Sim2Real、其他引用外四的场景或离线渲染发起查询。

在桌面的 **RTG Control → Environment** 中切换 **Follow Shanghai weather**。手动选择天气、调整雨雪强度或风速会暂停天气跟随，手动调时间只暂停时钟。两项选择在本次会话内独立生效。桌面和管理网页的 Agent 支持以下本机指令，无需模型 API Key。

| 输入 | 场景响应 |
| --- | --- |
| 当前天气 | 显示观测站、观测时间、天气、风速和场景时钟，手动或离线时说明当前状态 |
| 切换到大雨 / 关闭降雨 | 进入手动天气，保留时钟设置 |
| 切换到雪天 / 切换到大雪 / 关闭降雪 | 使用上次雪量、指定雪量或清除降雪，保留时钟设置 |
| 恢复自动天气 | 重新跟随天气，保留已选时间 |
| 跟随上海时间 | 只恢复时钟 |
| 同步上海天气和时间 | 同时恢复自动天气和时钟 |

天气来自 [NOAA Aviation Weather Center 的 METAR 观测](https://aviationweather.gov/data/api/)。优先选上海浦东机场（ZSPD），缺少有效数据时使用虹桥机场（ZSSS）。机场与码头的天气可能有差异，尤其是局地阵雨。场景按[观测中的天气现象与强度](https://aviationweather.gov/help/data/)匹配雨雪档位。强阵雨和强雷阵雨使用暴雨档，强阵雪和强雷阵雪使用暴雪档。雨夹雪保留观测名称，画面优先显示雪。风速影响雨线与雪花漂移，上限为 20 米/秒。实况能见度控制远景雾，雾天不自动开启降雨。冰雹和闪电尚无独立特效。

服务每 10 分钟查询一次，网络异常时 2 分钟后重试。观测时间与查询时间可能不同。无有效数据时保留时钟并显示同步状态。已应用的旧观测超过 90 分钟后撤掉实况天气效果，恢复普通昼夜照明，直到收到新数据。只需服务主机能通过 HTTPS 访问 `aviationweather.gov`。

## 外四雪天

在 **RTG Control → Environment** 点击对应档位即可开启降雪。首次使用“切换到雪天”默认为中雪。**Clear** 会撤掉降雪、积雪和车辙，恢复当前时刻的照明。要重新使用上海观测，勾选 **Follow Shanghai weather** 或输入“恢复自动天气”。

| 档位 | 桌面按钮 | Agent 指令 | 地面表现 |
| --- | --- | --- | --- |
| 小雪 | Light Snow | 切换到小雪 | 潮湿路面保留倒影，出现零星雪斑 |
| 中雪 | Moderate Snow | 切换到中雪 | 积雪连片，车辙里露出深色湿路面 |
| 大雪 | Heavy Snow | 切换到大雪 | 箱顶与路面大面积覆盖，灯光在湿车辙中反射 |
| 暴雪 | Blizzard | 切换到暴雪 | 风雪密集，远处设备轮廓变淡，轮迹部分回填 |

雪量控制覆盖程度，换档后即刻更新，不累计实际雪深。箱顶使用独立材质，保留侧板涂装和箱号。卡车车辙按测绘车道生成，RTG 轮道按运行带生成，不记录每台车的历史轨迹。雪花围绕主视口运动，按地面和箱顶的局部高度网格截断，未对每一根设备横梁做粒子碰撞。水面保持开放。

## 时钟和光照

- 在 **RTG Control → Environment** 勾选 **Follow Beijing time (UTC+8)** 进入实时模式。拖动滑块可固定在任意时刻，重新勾选立即回到当前时间。
- 桌面和 WebRTC 的中文 Agent 支持“把港区时间固定在晚上十点”和“让港区光照跟随北京时间”。对应接口为 `set_time_of_day(hour=22)` 和 `set_time_of_day(hour="auto")`。可通过 `get_scene_status` 查看 `time_follows_clock` 和 `time_of_day_hours`。
- 时钟读取 Kit 主机的系统时间并换算到 UTC+8。每半秒检查一次，分钟变化才更新照明。启动、换场景和视口就绪时主动同步。暂停仿真、调节仿真倍速不影响时钟，休眠恢复后自动追上实际时间。
- 实时模式使用项目外高桥四期测绘原点（东经 121.6457°、北纬 31.3348°），按当天日期和 [NOAA 太阳位置近似算法](https://gml.noaa.gov/grad/solcalc/solareqns.PDF) 计算太阳方位和高度，驱动直射光、云层、天空和环境光。太阳高度从 +3° 降至 −4° 时，路灯平滑增亮到夜间功率，清晨反向渐灭。该模型没有接入现场照度计。
- 外四手动预览也使用当天日照轨迹。外四的 179 盏道路灯、15 盏码头灯和 145 组高杆灯沿用模型灯位。每杆一个向下照射的无阴影光源，灯头材质同步发光。夜间另有 16 台岸桥的 64 盏作业灯。
- 经典港区的手动预览沿用固定 06:00 日出、18:00 日落的演示轨迹。晴天路灯和设备灯在夜晚达到原始功率的 70%。雨雾预设仍保留局部作业照明。外四使用独立的[四档雨天照明与地面积水](rain_modes.md)，首次打开 Rain 时复用经典港区的雨滴分布，保留外四的天空和江面。雨天仍跟随当前时钟，Clear 恢复对应时刻的晴天。
- 时间和模式写入 USD 会话层的 `smartPort:timeOfDayHours` 和 `smartPort:followClock`，不保存到港区源文件。已有时间但缺少模式的旧会话按手动模式保留。

实现位于 `omniverse/scripts/smart_port_time_of_day.py`、`harbor_sun.py`、`harbor_daylight.py` 和 `waisi_streetlights.py`。Kit 的 RTG Bridge 扩展调用 `build_controls` 和 `tick`。测试见 `tests/test_time_of_day.py`、`tests/test_harbor_daylight_usd.py` 和 `tests/test_waisi_streetlights_usd.py`，后两个需要 OpenUSD Python 绑定。

## 外四主视口性能设置

`start_webrtc_balanced.cmd` 默认启用 `--render-profile adaptive`，以 `--fps` 为目标，默认 60 FPS。主视口启动时使用 DLSS 质量档。它保留输出尺寸和间接光照设置，根据 Kit 主视口的渲染帧率逐级调整 DLSS 内部采样分辨率。性能档下远处的箱号、钢缆等细节可能偏软。需要截图或检查细节时可用 `start_webrtc_balanced.cmd --render-profile quality` 锁定质量档。

桌面版在 **RTG Control → Environment → Adaptive DLSS (60 FPS target)** 切换。原先使用 DLSS Auto 时默认勾选，已指定固定档时需手动勾选。取消后恢复先前档位。在 Kit 里另行指定档位会停止自动调整。该选项只影响外四主视口，独立驾驶、产品展示、Sim2Real 等视口保留各自的配置。

`waisi_performance.py` 每半秒检查一次，启动预热 2 秒。连续 3 次低于目标的 90% 才降低一档，换档后等待 1.5 秒。持续有余量时回升。若帧率受上限约束，稳定达到目标的 98% 约 20 秒后尝试回升，失败时逐步延长间隔。主视口处于短待机模式时暂停调节。网络、编码和客户端解码也会影响浏览器播放帧率。

## 外四水面、大气和环境光

外四的 **RTG Control → Environment → Detailed lighting in rain, snow and at night (lower FPS)** 可切换雨雪和夜景采样。默认优先保持操作流畅，勾选后能更清楚地看见远处码头和堆场的光斑。两种模式的灯位、功率和跟钟方式一致。雨雪天或太阳高度低于 +3° 时区分采样设置，通过外四视口的 `omni:rtx:rtpt:lightcache:cached:enabled` 控制。开关只在当前会话内生效。

外四保留近水与远水的几何、水位和泥沙颜色。两块水面共用 `WGQ_Estuary_Water`，由 `waisi_water.py` 在会话层连接 96 米周期的法线贴图，叠加不同方向的长波、短波和风纹。贴图坐标和尾流每秒最多更新 8 次。切换到产品展示等将主视口待机阈值调至 30 帧以内的节能模式时，两者停止更新。水面动画只表现外观，不计算潮位、波浪对船体施力或实时风场。

`waisi_wakes.py` 在 `/World/WaisiRiver` 的两艘拖轮和两艘驳船下生成泡沫网格，隐藏原有静态白点。船位依然由原控制方管理。尾流优先读取船根节点的 `smartPort:speedMps`（Float，米/秒），也可从连续的船位变化估算。没有运动数据的示意船默认按 3.1–4.6 米/秒表现航行状态。要指定停船，可以将速度设为 0。转弯时保留船尾历史轨迹，减速后泡沫逐渐消散。靠泊箱船不参与。没有接入 AIS。

四艘船的动态尾流按批次提交网格、包围盒和纹理坐标。稳态直航的泡沫波形由预计算的谐波分量重建，实际船位变化、转弯和减速依然按轨迹重新计算。每分钟的天空参数一起提交，沿用原有的穹顶材质绑定。

`HarborSky.mdl` 从海平面视角对 1.10–1.52 公里高的云层分四段积分，按密度、光程与太阳方向计算衰减和云体自遮挡。天空穹顶在时间变化时更新，不支持穿云或逐云投射地面阴影。外四从 410 米起叠加低密度距离雾，雾色读取天空的同一组太阳参数。驾驶视口使用相同设置。

`waisi_wear.py` 在船壳局部坐标下铺设按米标定的颜色、法线和粗糙度贴图，锈迹对齐系泊孔，保留水尺和防污漆。20 英尺和 40 英尺货箱的侧板按原型共享贴图，保留屋面、箱号和实例化，同色同规格箱的磨损图样会重复。需要重建纹理时，在有 NumPy、Pillow 的开发环境中运行 `omniverse/scripts/` 下的 `build_estuary_normals.py`、`build_waisi_wear.py` 和 `build_waisi_foam.py`。运行时无需生成。

外四主视口和驾驶视口的 RTX 实时路径追踪使用 4 次反弹上限，半光泽反射的粗糙度阈值为 0.5。每台岸桥门架下增加一块 18 × 16 米的向上漫反射补光面，模拟作业灯照在路面后的暖色反光。它按门架灯强度的 20% 同步调光，仅用于视觉近似。

`waisi_crane_lighting.py` 根据外四 CAD 尺寸布设大梁、门架、小车灯和红色标志灯。普通岸桥的灯跟随对应节点，实例化预览在更新照明时同步位置。灯光亮度、色温和位置用于视觉模拟，未经现场照度标定。`waisi_horizon.py` 在原有远景陆地上延续物流园建筑轮廓，加入船窗、园区窗光和夜间环境补光。新增建筑位于测绘作业区之外，仅作示意，归入驾驶碰撞索引已排除的装饰组。

使用带 OpenUSD 绑定的 Python 运行 `tests/test_waisi_water_usd.py`、`tests/test_waisi_wakes_usd.py`、`tests/test_waisi_wear_usd.py` 和 `tests/test_waisi_crane_lighting_usd.py` 可检查水面材质与几何、转向和停船、材质绑定、夜间发光、远景范围、灯位跟随和会话隔离。

## 经典港区光照与历史验证

Clear weather uses `omniverse/materials/HarborSky.mdl`, a lightweight analytic
approximation with a blue zenith, pale horizon haze, low-sun warmth, twilight
and night radiance. It is an artistic model, not a spectral atmosphere solver.
The renderer-owned Hosek-Wilkie function returned black after live source
updates during testing. The replacement uses only MDL math and color functions.
Each source revision gets an immutable content-hashed module under
`outputs/daylight_realism/mdl_cache`, avoiding replacement of a compiled module.
The dome retains its material binding and the shader handles Z-up coordinates.
Only the MDL supplies the dome radiance; the previous cloud PNG is used by the
headless fallback path. Rain and fog release the analytic binding and retain
their weather textures. Rendering uses per-light visibility and a 512-pixel,
one-sample dome bake, with no animated volumetric clouds.

Live testing corrected the initial 21:05 fix: attenuating both the procedural
material and dome power crushed the sky to black. Procedural sky brightness
now comes from its radiance curve at a constant dome multiplier; the texture
fallback alone uses the 0.3% late-night strength. Night has a faint blue-gray
gradient and twilight retains horizon glow. Port lamp power remains independent.
The current running app was updated through its Script Editor during validation.

`harbor_daylight.py` adds a single distant-water quad below the existing harbor
surface, extending 40 km in each horizontal direction. Calm distant shading
uses water's 1.333 IOR and lower roughness; near-water normal amplitude is reduced.
The intent is to remove the finite sea-mesh edge and reflect the sky near the
horizon. Near-water normal amplitude is 0.35 to reduce repetitive distant waves.
The earlier forced light-visibility and mesh-light diagnostic settings are no
longer applied.

The extension lives outside this repository at
`D:/Software/kit-app-template/source/extensions/smartport.rtg_bridge/smartport/rtg_bridge/extension.py`.
The before/after source and original SHA256 are in `outputs/time_of_day/`.
`tmp/prepare_time_panel.py` is a one-time migration script for the original
Day/Night layout; it deliberately stops if the layout differs.

Run `verify_time_of_day.py` with `runpy.run_path(..., run_name='__main__')`
inside Kit to reload the project weather code, capture midnight, sunrise, noon
and sunset, check weather switching and root-layer stability, then restore the
previous weather and hour. It records native FPS separately from the displayed
estimate including existing frame generation, with a 140 FPS sampled target.
This verification changes the live weather temporarily and does not save the
stage. It must be run when live scene operation is authorized.

2026-10-22 code-only validation after the 21:05 report: the weather/time
regression suite passed 78 tests (one pre-existing HUD test deselected).
Five native-USD integration tests passed separately under Kit's Python,
checking binding persistence, weather handoff, lamp restoration, stable geometry
counts, night shader selection without duplicate attenuation, immutable module
revisions and unchanged root-layer contents. Live captures and measured native
and frame-generated FPS are recorded in `outputs/time_of_day/validation.json`.

## 2026-10-23 云层与全天色彩更新

`HarborSky.mdl` 新增四层平滑噪声的高空云层。方向投影使云随距离缩小，接近地平线时融入薄霭；白天使用白色边缘和冷灰云底，低太阳角度渐变为暖色，日落后渐变为暗淡云影。夜间天空基底亮度进一步降低。

云层随0–24小时时间条缓慢改变分布；使用周期相位保证0点和24点一致。天空昼夜混合区由太阳高度 -3..6度扩展为 -6..12度，使晨昏变化更柔和。太阳运动仍是场景用的简化24小时轨迹，不是指定经纬度、日期的天文模拟。

没有新增体积云、网格、阴影光源或逐帧计算。云层只在时间或天气切换导致天空材质变化时，随1024分辨率环境贴图一起烘焙；不会投射逐块云影。雨/雾继续使用原有预设。

`verify_cloud_sky.py` 固定视角采集5:30、7:00、12:00、17:30、18:30、21:00、0:00、24:00；实景预览和性能报告位于 `outputs/cloud_sky/`。验证后恢复原天气、时间和视角。
