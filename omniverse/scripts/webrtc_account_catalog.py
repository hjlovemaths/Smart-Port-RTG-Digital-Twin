"""Roles offered by the WebRTC account manager and their supported devices."""

ACCOUNT_PROFILES = {
    role: dict(role=role, label=label, device_id=device_id, device_name=device_name)
    for role, label, device_id, device_name in (
        ('admin', '管理员', None, None),
        ('viewer', '观众', None, None),
        ('driver', '集卡司机', 'TRUCK_01', '01 号集卡'),
        ('rtg_driver', 'RTG 司机', 'RTG_PRIMARY', '主 RTG'),
        ('rtg06_driver', 'RTG 司机', 'RTG_06', 'RTG06'),
        ('sts_driver', 'STS 司机', 'STS_01', 'STS01 岸桥'),
        ('iecs', 'IECS 调度员', None, None),
        ('sim', 'SIM 调试员', None, None),
        ('sim2real', 'Sim2Real 仿真员', None, None),
        ('product', '产品展示', None, None),
    )
}
