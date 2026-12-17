# Smart Port 集装箱素材库

[离线图册](index.html)可切换 20 尺和 40 尺，点击图片查看大图。[总览图](Overview.png)按相同比例展示 6 款 20 尺箱。

| 箱型 | 20 尺 | 40 尺 | 主要外观 |
| --- | --- | --- | --- |
| 普通干货箱 | [USDC](dry_20ft.usdc) | [USDC](dry_40ft.usdc) | 蓝色波纹钢板，双开门及四根锁杆 |
| 冷藏箱 | [USDC](reefer_20ft.usdc) | [USDC](reefer_40ft.usdc) | 白色隔热板，端面制冷机组，风机护网和控制面板 |
| 危险品箱 | [USDC](dangerous_20ft.usdc) | [USDC](dangerous_40ft.usdc) | 红色干货箱，菱形火焰标牌和橙色标牌 |
| 罐式箱 | [USDC](tank_20ft.usdc) | — | 蓝色骨架，白色罐体，爬梯、检修步道及阀门 |
| 开顶箱 | [USDC](open_top_20ft.usdc) | [USDC](open_top_40ft.usdc) | 橙色围板，敞口，木质底板与系固环 |
| 框架箱 | [USDC](flat_rack_20ft.usdc) | [USDC](flat_rack_40ft.usdc) | 绿色端架直立，铰链、斜撑和木质平台 |

## 取用

- **单个模型**可将相应的 `.usdc` 单独复制到项目，在 Omniverse 中添加引用。每个文件的默认根节点是 `/Container`，材质与标识均内置。
- **整套浏览**可直接打开 [SmartPort_Containers.usdz](SmartPort_Containers.usdz)。本地开发使用 [Collection.usda](Collection.usda)，它通过相对路径引用同目录下的 11 个模型。
- **Blender 编辑**可打开 [SmartPort_Containers.blend](SmartPort_Containers.blend)。11 个集合均带有资产标记及预览，可从资产浏览器的「当前文件」拖入。需要单独修改实例时，可选中实例，按 F3 搜索「使实例独立化」（Make Instances Real）。
- **模型索引**见 [catalog.json](catalog.json)，包含文件名、示例箱号、宽长高、预览路径及合集陈列位置。

## 坐标与标注

采用米制、Z 轴向上，原点位于箱底中心。X 轴为宽，Y 轴为长，箱门或主标识端朝 −Y，冷藏机组在 +Y 端。20 尺和 40 尺箱长分别为 6.058 米和 12.192 米，宽 2.438 米，高 2.591 米，均沿用项目箱角孔位。

所有 11 个模型均有四个朝下开口的底角件（`LowerFittings`）。车板锁头对准箱底 Z = 0 处的四个孔位，X 坐标为 ±1.1295 米，Y 坐标为 ±2.9265 米（20 尺）或 ±5.9925 米（40 尺）。底面长圆孔宽 63.5 毫米、长 124 毫米，长轴沿 Y，孔心至内腔顶面深 106 毫米。顶角件（`UpperFittings`）使用相同的水平孔位。

箱号为演示数据，门端、顶部及两侧使用相同字高。开顶箱和框架箱将顶部箱号放在端梁，罐式箱使用独立号牌。USD 中的标字是可隐藏的 `ContainerNumber` 网格。更改 `smartPort:containerNo` 元数据不会自动改写几何字形。

本库为独立静态视觉素材。危险品标志为示意，未关联实际装载信息。未绑定物理、识别或停机逻辑，也未替换现有堆场资产。

## 重新生成

1. 用装有 NumPy 及 OpenUSD Python 绑定的项目环境执行 `python omniverse/scripts/build_container_kit.py`。
2. 在项目根目录用 Blender 5.1 执行 `blender --background --factory-startup --python-exit-code 1 --python omniverse/scripts/render_container_kit.py`。默认重新渲染各款图片并保存合集。几何和材质未变时，可追加 `-- --reuse` 复用现有单款预览。
