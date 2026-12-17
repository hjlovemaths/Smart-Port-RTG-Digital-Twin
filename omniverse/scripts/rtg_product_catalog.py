"""Display data for the 48 sensors in the HIT RTG design, V0.0.2.

Locations are design references, not survey measurements of the local USD.
Left/right are viewed from the electrical room towards the power room.
The equipment schedule and individual sensor sections agree on C3 and
L6–L11 models, unlike the mounting list. The C25/C26 section also resolves
the mounting list's "26C" typo. Do not mix in IDs from the other RTG photo.
"""

REGIONS = [
    dict(id='trolley', name='小车架', description='从小车底部俯看堆场，测量箱堆高度并跟踪吊具姿态。'),
    dict(id='spreader', name='吊具', description='从四角观察箱角和导板，测量吊具与目标箱之间的距离。'),
    dict(id='beam', name='大梁', description='两端天线提供大车位置和航向，门腿上方的相机俯看集卡车道。'),
    dict(id='electrical', name='电气房侧', description='从不同高度观察集卡、箱体、扭锁和车道周围的人员。'),
    dict(id='power', name='动力房侧', description='横梁上的相机读取地面贝位刻度线，辅助大车定位。'),
    dict(id='wheels', name='大车两端', description='四组相机与激光雷达观察行车方向，识别跑道线和障碍物。'),
]

_ZOOM = '海康威视 DS-2CD7A87EWDV3-XZS/ZJ'
_WIDE = '海康威视 DS-2CD2T47E(D)WDV3-L'
_DOME = '安讯士 P3925-R M12'
_HAP = 'Livox HAP (TX)'
_MID = 'Livox MID-70'
_PAVO = '星秒科技 PAVO2-LS-50H'
_RTK = '北斗星通 M66UGH-Lite'


def _device(point, region, kind, name, model, location, description):
    return dict(id=point, region=region, kind=kind, name=name, model=model,
                location=location, description=description)


DEVICES = [
    _device('L1', 'trolley', 'lidar3d', '堆场扫描激光雷达', _HAP,
            '小车架底部前端正中，靠动力房侧',
            '沿小车行进方向扫描箱顶，测量各排堆高，并与相机配合识别两个相邻的 20 尺箱。'),
    _device('L2', 'trolley', 'lidar3d', '堆场扫描激光雷达', _HAP,
            '小车架底部后端偏左，靠电气房侧',
            '小车后退时扫描当前贝和相邻贝，测量堆高，检查吊具或所吊箱体与周围箱堆的间距。'),
    _device('L3', 'trolley', 'lidar3d', '箱位扫描激光雷达', _HAP,
            '小车架底部右后角，与 C1 同架',
            '沿大车方向扫描箱堆，结合 C1 的图像定位目标排，检查相邻贝的高层堆箱。'),
    _device('C1', 'trolley', 'camera', '箱位识别摄像头', _ZOOM,
            '小车架底部右后角，与 L3 同架',
            '拍摄箱顶和箱间缝隙，结合 L3 的点云识别箱位，区分单个长箱和两个 20 尺箱。'),
    _device('L4', 'trolley', 'lidar3d', '箱位扫描激光雷达', _HAP,
            '小车架底部左前角，与 C2 同架',
            '从小车前端扫描目标排和相邻贝，结合 C2 的图像测量箱堆位置和高度。'),
    _device('C2', 'trolley', 'camera', '箱位识别摄像头', _ZOOM,
            '小车架底部左前角，与 L4 同架',
            '从左前角拍摄箱顶，结合 L4 的点云识别箱位和箱间缝隙，辅助判断是否为双箱。'),
    _device('L5', 'trolley', 'lidar3d', '吊具测距激光雷达', 'Livox AVIA',
            '小车架底部中央，正对吊具中心',
            '扫描吊具轮廓，测量起升高度和姿态变化，为防摇控制提供数据。'),
    _device('C3', 'trolley', 'camera', '吊具姿态摄像头', _ZOOM,
            '小车架底部中央，与 L5 分开安装',
            '俯看吊具，跟踪偏移和旋转，与 L5 及 IMU1 配合，为防摇和精确着箱提供姿态数据。'),

    *[
        _device(f'C{n}', 'spreader', 'camera', '着箱对位摄像头', _DOME,
                f'吊具{corner}，小车方向导板外侧',
                f'观察{corner}与目标箱角的水平偏差，辅助着箱对位，同时检查吊具下方人员和箱门状态。')
        for n, corner in [(4, '左后角'), (5, '右后角'), (6, '右前角'), (7, '左前角')]
    ],
    *[
        _device(f'L{n}', 'spreader', 'lidar2d', '着箱测距激光雷达', _PAVO,
                f'吊具{corner}，{axis}方向导板内侧',
                f'沿{axis}方向扫描下方箱体，测量{corner}与目标箱位的高度差，辅助判断吊具与邻箱的间距。')
        for n, corner, axis in [
            (6, '左后角', '大车'), (7, '左后角', '小车'), (8, '右后角', '小车'),
            (9, '右后角', '大车'), (10, '右前角', '小车'), (11, '左前角', '小车'),
        ]
    ],
    _device('IMU1', 'spreader', 'imu', '惯性测量单元', 'ACEINNA MTLT305D',
            '吊具上方的新增机柜内',
            '测量吊具的加速度和角速度，结合视觉与激光数据估算偏转角和摆动趋势。'),

    _device('RTK1', 'beam', 'rtk', 'RTK 定位天线', _RTK,
            '非拖链侧大梁，靠电气房的一端',
            '接收北斗、GPS 等卫星信号，将大车位置换算到堆场坐标系，配合 RTK2 确定航向。'),
    _device('RTK2', 'beam', 'rtk', 'RTK 定位天线', _RTK,
            '拖链侧大梁，靠动力房的一端',
            '与斜对角的 RTK1 配合，利用北斗、GPS 等卫星信号估算大车航向和相对跑道中心的偏移。'),
    _device('C8', 'beam', 'camera', '集卡定位摄像头', _WIDE,
            '电气房侧，拖链侧门腿上方',
            '从拖链侧俯看车道，识别集卡位置、车顶号和带箱数量，检查作业区内是否有人。'),
    _device('C9', 'beam', 'camera', '集卡定位摄像头', _WIDE,
            '电气房侧，非拖链侧门腿上方',
            '从另一端补充 C8 的视野，识别反向驶入的集卡、车顶号和车道内人员。'),

    _device('C22', 'electrical', 'camera', '车道识别摄像头', _ZOOM,
            '电气房侧大车内侧中央，离地 9.8 m',
            '俯看车道，读取车顶号和地面贝位号，识别箱型并检查作业区内是否有人。'),
    _device('C23', 'electrical', 'camera', '外侧监控摄像头', _WIDE,
            '电气房侧大车外侧中央，离地 9.8 m',
            '覆盖外侧黄线、梯子和大车两端，识别电气房外侧的人员和障碍物。'),
    _device('C10', 'electrical', 'camera', '箱体检查摄像头', _ZOOM,
            '电气房侧鞍梁内侧最左端，离地 4.35 m',
            '从左端观察箱体侧面，与同排相机配合检查箱体残损、箱门朝向和开闭情况。'),
    _device('C11', 'electrical', 'camera', '箱体检查摄像头', _WIDE,
            '电气房侧鞍梁内侧中间偏左，离地 4.35 m',
            '以广角视野拍摄箱体和车板，补充相邻相机的画面，辅助检查箱体残损。'),
    _device('C12', 'electrical', 'camera', '箱号识别摄像头', _ZOOM,
            '电气房侧鞍梁内侧中间偏右，离地 4.35 m',
            '作业对象为 20 尺箱时，读取箱侧的箱号和 ISO 代码，并检查箱型与箱体残损。'),
    _device('C13', 'electrical', 'camera', '箱号识别摄像头', _ZOOM,
            '电气房侧鞍梁内侧最右端，离地 4.35 m',
            '作业对象为 40 或 45 尺箱时，读取箱侧的箱号和 ISO 代码，并检查箱型与箱体残损。'),
    _device('C25', 'electrical', 'camera', '贝位定位摄像头', _WIDE,
            '电气房侧理货室门框正上方，大车中央',
            '观察地面贝位刻度线，为大车在电气房一侧的定位提供视觉参照。'),
    _device('S1', 'electrical', 'microphone', '现场拾音器', '海康威视 iDS-2MC4108NP-T',
            '电气房内侧理货室顶部，离地 4.35 m',
            '采集车道附近的现场声音，供远控人员听取。音频不参与感知算法计算。'),
]

for _n, _side, _feet in [(14, '最左端', '40 或 45'), (15, '中间偏左', '20'),
                         (16, '中间偏右', '20'), (17, '最右端', '40 或 45')]:
    _mount = f'电气房侧平衡梁内侧{_side}，离地 1.6 m'
    _beside = _n in (14, 17)
    DEVICES.extend([
        _device(f'C{_n}', 'electrical', 'camera', '车板监测摄像头', _WIDE if _beside else _ZOOM,
                f'{_mount}，与 L{_n} 并排' if _beside else f'{_mount}，在 L{_n} 上方',
                f'观察 {_feet} 尺箱与车板的分离情况，结合 L{_n} 检查扭锁和车头位置，识别集卡被带起的风险。'),
        _device(f'L{_n}', 'electrical', 'lidar3d', '车板测距激光雷达', _MID,
                f'{_mount}，与 C{_n} 并排' if _beside else f'{_mount}，在 C{_n} 下方',
                f'测量 {_feet} 尺箱与车板之间的距离，配合 C{_n} 检查扭锁及起升时箱体是否脱离车板。'),
    ])

DEVICES.append(_device('C26', 'power', 'camera', '贝位定位摄像头', _WIDE,
                       '动力房侧大车横梁，距中心向左 2 m',
                       '识别动力房一侧的地面贝位刻度线，为大车定位提供另一侧的视觉参照。'))

for _n, _end in [(18, '电气房侧左端'), (19, '电气房侧右端'), (20, '动力房侧右端'), (21, '动力房侧左端')]:
    DEVICES.extend([
        _device(f'C{_n}', 'wheels', 'camera', '大车防撞摄像头', _WIDE,
                f'{_end}警报灯上方，离地 4.65 m',
                f'观察行驶方向的人员和障碍物，配合 L{_n} 判断距离。识别跑道黄线，为大车纠偏提供参照。'),
        _device(f'L{_n}', 'wheels', 'lidar3d', '大车防撞激光雷达', _MID,
                f'{_end}车轮护罩上方，离地 1.3 m',
                f'扫描车轮前方的障碍物，测量距离，补充 C{_n} 在近地面区域的视野。'),
    ])
