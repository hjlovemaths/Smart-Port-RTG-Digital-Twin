# RTG Control 四档雨天

在 Smart Port Kit 的 **RTG Control → Environment** 点击 **Rain**，用 **Rain amount** 选择 Light / Moderate / Heavy / Torrential 四档。**Clear** 恢复晴天。已运行的旧版 Kit 需要重启一次加载项目脚本。

也可在桌面或网页版的 Smart Port Agent 直接输入「切换到雨天」「切换到小雨」「切换到中雨」「切换到大雨」「切换到暴雨」或「关闭降雨」。这些单独的操作在 Kit 本机执行，无需模型 API Key。「切换到雨天」沿用上次雨量，首次默认为中雨。提问和多步请求仍走模型，IECS 调度助手的权限不变。

## 外四港区

在 `waisi.usda` 中，默认跟随[上海天气与时钟](time_of_day.md)。手动更换天气会暂停天气同步，输入「恢复自动天气」即可重新开启。选择天气不会暂停北京时间，也不会取消手动固定的时刻。下雨时可拖动时间条看黄昏或夜景，晚上点击 Clear 仍是晚上。雨量越大，直射光越弱、天空越阴、路灯和岸桥作业灯的白天补光越强。夜间沿用夜景灯位和功率。需要看远处灯光细节时可勾选 **Detailed lighting in rain and at night (lower FPS)**。

建议先试 **15:00、大雨**，在靠泊集装箱船旁沿岸桥车道平视，离地约 1.2 米。低角度能同时看清门架倒影、未积水的沥青颗粒和水洼边缘。切到中雨会露出更多路面，暴雨会扩大积水并让倒影更模糊。21:00 可观察堆场高杆灯和船窗反光。

要复现岸桥截图的相机位置，可在外四 Kit 的 Script Editor 运行以下代码。相机只在本次会话中存在，原相机不移动。

```python
import omni.usd
from omni.kit.viewport.utility import get_active_viewport
from pxr import Gf, Usd, UsdGeom

stage = omni.usd.get_context().get_stage()
viewport = get_active_viewport()
previous_camera = viewport.camera_path
with Usd.EditContext(stage, stage.GetSessionLayer()):
    camera = UsdGeom.Camera.Define(stage, "/World/KitDaylight/RainQuayView")
    camera.CreateHorizontalApertureAttr(36.)
    camera.CreateVerticalApertureAttr(20.25)
    camera.CreateFocalLengthAttr(26.)
    camera.CreateClippingRangeAttr((.07, 65000.))
    camera.MakeMatrixXform().Set(Gf.Matrix4d().SetLookAt(
        Gf.Vec3d(950.47089, 338.71829, 1.26),
        Gf.Vec3d(944.00431, 343.57867, .65), Gf.Vec3d.ZAxis()).GetInverse())
viewport.camera_path = camera.GetPath()
# 返回原镜头时执行 viewport.camera_path = previous_camera
```

## 路面与倒影

外四和经典港区在 Kit RTX 下都使用 `RainPavement.mdl`。路面保留原有颜色贴图和 UV。按世界坐标采样多尺度噪声，分出潮湿、浸润和浅积水区域。积水采用折射率 1.333 的菲涅耳反射和 GGX 粗糙度，视角、天空、设备和灯光改变时倒影随场景变化。水洼位置固定，面积和粗糙度随档位变化。没有计算排水、水深或轮胎摩擦。

干、湿材质在会话中分别保留。雨天用临时子层切换铺装及标线绑定，部分悬空标线临时降至路面上方 2–4 毫米，切回晴天即撤销。不会改写港区源文件。降雨集中在当前视口周围，雨区之外仍有湿地材质、阴云和距离雾。远距离俯瞰时雨线不明显。

## 外四集装箱

堆场与船上共用的 20 英尺、40 英尺标准箱有六种涂装。雨天会降低箱顶漆面的粗糙度，保留压筋、磨损和原有涂装。波纹侧板增加薄水膜反光、细水珠和从上梁向下延伸的水痕。靠近侧板，斜对天空或高杆灯观察最明显。可用 `build_waisi_wear.runoff()` 重新生成切线空间法线贴图。

水痕是静态表面细节，随雨量改变强度。箱顶动态水花仅覆盖降雨区内参与落点计算的堆场等箱顶，船载箱共用湿漆材质。门锁、角件和独立导入的其他箱型保留原材质。共享箱型没有逐箱计算上层遮雨。

## 经典港区照明

雨天开启路灯和动态作业 RTG 的下照灯，另外两台 RTG 保持关闭。
雨天每根三头路灯只保留中间一盏实际光源，灯具模型保留；夜晚恢复全部光源和原曝光。
雨天实际路灯光源限制在观察区域周围 70 米内，随雨区移动刷新，减少远处灯光的渲染开销。
使用独立阴云全景作为天空、漫射照明和反射来源，避免雨天出现蓝天和晴天硬阴影。
四档保留中性环境光；密度、湿润程度和能见度继续区分档位。

## 两个港区的雨滴与水花

| 档位 | 累计雨滴 | 新增雨层雨线长度 | 下落速度 |
|---|---:|---:|---:|
| 小雨 | 100 | 0.18–0.38m | 5.5m/s |
| 中雨 | 350 | 0.24–0.52m | 6.5m/s |
| 大雨 | 850 | 0.32–0.70m | 8m/s |
| 暴雨 | 2000 | 0.42–0.92m | 9.5m/s |

雨线为细尾交叉面片，最多 8000 个三角形。每滴独立下落，雨线前端到达接触面后裁切，
尾端完全落下后才回收，修复整批提前回收导致的“悬空”。启用雨层合并为一个动态网格，
更新上限 60Hz，使用 NumPy 连续点缓冲上传并合并 USD 变更通知。
地面和集装箱箱顶共用一个水花网格：最多 128 个水花、2048 个三角形、30Hz 更新；
包含扩散水圈和短促弹起的小水滴，0.28 秒后完全消退，不留下静止白点。
近景还包含细雨滴的微小接触水圈，与可见雨线的落点共用同一个水花池。
使用现有距离雾，禁用可能在 RTX Real-Time 2.0 下不透明的雨天全屏遮罩。

外四按测绘路面、轮胎带、码头和海面高度计算落点，读取可见箱位的朝向、箱型和高度缩放。
经典港区箱顶按附近可见集装箱及 WeatheredTop 的世界包围盒顶部计算。每条受风偏移的雨滴轨迹
只命中最高的支撑面，箱内和堆叠间隙不重复生水花。箱体布局改变时最多每 0.5 秒刷新
缓存，相机移出 10 米跟随网格时重算。雨区朝视线前方偏移最多 14 米，覆盖观察中的箱顶。
这是平顶高度近似，不增加 PhysX 碰撞体或流体模拟；未实现吊机结构、斜面和竖直箱壁的遮雨。

经典港区的阴云全景可用 `python omniverse/scripts/build_rain_sky.py` 重建。外四使用昼夜系统中的 `HarborSky.mdl`。

## 经典港区热加载

在 Kit Script Editor 执行（不保存、清空或重开场景）：

```python
import runpy
rain_preview = runpy.run_path(r"D:/dnt/project/Smart Port RTG Digital Twin/omniverse/scripts/preview_rain_effects.py")
rain_preview["reload_rain_effects"]()
```

重载器绕过 Kit 的旧模块缓存，只重载无未保存修改的天气资产，并应用当前档位。

## 经典港区帧率验证

```python
import asyncio
rain_test = asyncio.ensure_future(rain_preview["benchmark_rain_effects"]())
```

固定视角和视口尺寸，约 70 秒依次测试晴天与四档雨天，结束恢复原天气。
结果在 `tmp/rain_benchmark.json`；可在 Script Editor 用 `rain_test.result()` 查看结果或异常。
不要同时启动多个测试。

当前设备使用 4 倍帧生成，HUD 的显示 FPS 不等于原生 FPS。报告分别记录
原生渲染 FPS、含帧生成的显示 FPS、应用帧耗时与采样最低值，不更改帧生成设置。
150+ 是否满足必须以当前视角、灯光、分辨率和后台负载实测为准，不能由几何预算保证。

新版固定视角验证入口为 `omniverse/scripts/verify_rain_realism.py`，在 Kit Script Editor 用
`runpy.run_path(绝对路径, run_name="__main__")` 运行。默认每档预热 3 秒、采样 6 秒，
采样后再保存截图，校验相机姿态、分辨率以及天气退出时的材质和灯光恢复。
结果位于 `outputs/rain_realism/performance.json`；截图与采样区间分离。

## 2026-10-19 验证记录

用户将目标调整为 140+ FPS，并要求保留当前效果。固定视口 1343×585、RTX 5060、
现有 4 倍帧生成下，中雨显示 FPS 中位数 146.0、采样最低 144.6；小雨中位数 148.0。
大雨和暴雨仍有低于 140 的采样，贴近箱顶等其他视角也不能保证 140+。
这些数字是固定视角的显示帧率，不是原生渲染帧率或所有视角的最低保证。

v15 修复切换档位时重复显示已合并原始雨层的问题，已加载到当前应用；
当前保留中雨。地面与箱顶接触均有运行时计数，场景根层未被测试改写。
恢复校验在应用下一个天气预设前检查，以免把夜晚主动隐藏雨层误判为恢复失败。
雨效相关测试 57 项通过；排除了已有、与雨效无关的 HUD 按钮测试。
