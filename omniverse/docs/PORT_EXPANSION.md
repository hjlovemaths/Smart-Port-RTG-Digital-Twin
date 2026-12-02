# 八场港区演示场景

堆场按场景 X 坐标从大到小编号。每个场保留 1C–4C 的贝位编号，
跨场使用“场号 + 贝位”定位，例如 5 号场的 `3C/002`。
`yard_inventory.port_demo.json` 保存 8 场的演示库存快照。第 5 场保留生成时的
`yard_inventory.live.json` 库存，并在没有实时箱堆的 1C、2C 追加模拟箱。
另外 7 场各自生成模拟库存。第 5 场的现有箱堆继续通过实时库存路径渲染。

`port_expansion_demo.usdc` 在主场景叠加各场的模拟箱堆。
第二艘货船复用现有大船的船体和甲板。箱体直接使用堆场模型的尺寸，
在船体货区按原模型箱距重新生成模拟贝、排、层，预留驾驶楼通道和船首船尾设备区。
`vessl(1).json` 提供模拟箱量，甲板 420 箱、舱内 630 箱。STS_04–07 对应第二艘货船。

在仓库根目录生成数据和图。提供船图原文件时可同时更新第二艘船的结构数据。

```powershell
python omniverse/scripts/build_port_expansion.py --inventory --map
python omniverse/scripts/build_port_expansion.py --vessel-source 'D:/path/to/vessl(1).json'
```

使用可导入 `pxr` 的 Python 重建 USD 覆盖层。

```powershell
python omniverse/scripts/build_port_expansion.py --scene
```

## IECS 全港仿真

在 IECS 工作台打开「模拟调度」，点击「启动仿真」。单票可以选择流程及相应的来源场、
目标场、岸桥、交接车道和尺型。船舶演示采用 20 尺箱，堆场和闸口也支持 40 尺箱。
24 场场景中的「全港联动（26 单）」包含从 4 个泊位卸至 1–16 号场的 16 单，以及从
17–24 号场转至 1–10 号场的 10 单。每台岸桥、每台 RTG 和每台内集卡都参与交接。
第 4 号泊位的货船采用 STS01 泊位的船型，由 STS13–16 作业。
「基础联动（8 单）」仍可演示原有八场流程。如已有任务，先复位本轮仿真。

全港联动分批放行，每台内集卡完成交接并回到停车位后放行下一台。道路、车道、箱位和设备
分别预约，遇到冲突时等待放行。RTG06–24 的初始停位分布在各场不同的贝位，复位可恢复
这些停位并清除会话层中的仿真作业和箱位变动。

Agent 使用 `control_iecs` 的 `port_full` 发布全港联动，单票通过 `submit`、
`port=true` 及相应设备参数提交。该工作流在「模拟调度」中运行，生产库存按只读方式使用。
