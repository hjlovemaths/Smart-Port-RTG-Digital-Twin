"""Shared device identities for the production map and administrator Agent."""
import re


TYPES = {
    "RTG": ("rtg", "场桥 RTG"), "QC": ("sts", "岸桥 STS"),
    "ITK": ("itk", "内集卡 ITK"), "OTK": ("otk", "外集卡 OTK"), "AIV": ("aiv", "无人运输车 AIV"),
}

_ID = r"(H\d{3,5}|[\u4e00-\u9fff][A-Z][A-Z0-9-]{3,9}|[A-Z][A-Z0-9-]{4,10})"
_PREFIX = r"(?:设备|场桥|岸桥|桥吊|龙门吊|内集卡|外集卡|集卡|无人车|车辆|RTG|STS|QC|ITK|OTK|AIV)?"


def command(text):
    """Only a whole viewing command may switch the shared viewport."""
    text = re.sub(r"\s+", "", text.upper()).rstrip("。！!？?吧")
    text = re.sub(r"^(?:请)?(?:帮我|给我)?", "", text)
    match = re.fullmatch(
        r"(?:(?:把|将)?(?:视角|镜头|画面))?(?:切(?:换)?到|切换至|聚焦到?|定位到?|跟随|跟踪|查看|看看|看一下|打开)"
        + _PREFIX + _ID + r"(?:的?(?:视角|镜头|画面))?(?:[，,]?并跟随它?)?", text)
    match = match or re.fullmatch(_PREFIX + _ID + r"的?(?:视角|镜头|画面)", text)
    if match and not re.fullmatch(r"RTG\d{1,3}", match[1]):
        return "follow", match[1]
    match = re.fullmatch(_PREFIX + _ID + r"(?:是(?:啥|什么)(?:设备)?|在哪(?:里|儿)?|的位置|的?信息)", text)
    if match:
        return "lookup", match[1]


def devices(monitor):
    for key, row in monitor.rows.items():
        if row['model'] in TYPES and not row.get('offSurface'):
            yield key, row


def resolve(monitor, identifier, *, follow=False):
    needle = identifier.strip().casefold()
    matches = [(key, row) for key, row in devices(monitor)
               if needle in (key.casefold(), row['name'].casefold())]
    if not matches:
        raise ValueError(f"当前没有 {identifier} 的生产点位，设备可能已离线。")
    if len(matches) > 1:
        raise ValueError(f"{identifier} 对应多个设备，请指定完整标识，如 {matches[0][0]}。")
    key, row = matches[0]
    if follow and not monitor.select(key):
        raise ValueError(f"{identifier} 已离线。")
    return dict(device_id=row['name'], monitor_key=key, type=TYPES[row['model']][1],
                site=row.get('site'), slot=row.get('slot'), following=follow,
                held=(row.get('info') or {}).get('trackingState') == 'held')


def reply(monitor, action, identifier):
    try:
        result = resolve(monitor, identifier, follow=action == 'follow')
    except ValueError as exc:
        return str(exc)
    name = f"{result['type']} {result['device_id']}"
    location = result['slot'] or result['site'] or ''
    location = str(location).replace('Yard_', '').replace('quay', '码头前沿')
    answer = f"已切换并跟随{name}" if result['following'] else name
    if location:
        answer += f"，位置为 {location}"
    if result['held']:
        answer += "（定位暂缺，保留上次位置）"
    return answer + "。"
