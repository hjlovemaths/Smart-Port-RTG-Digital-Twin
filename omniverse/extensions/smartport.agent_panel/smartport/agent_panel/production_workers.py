"""Local, read-only personnel queries for the production administrator."""
import math
import re
import time
from datetime import datetime, timedelta, timezone


_PEOPLE = r'(?:作业人员|工作人员|现场人员|人员|工人|员工|职工|作业工人)'
_ID = r'[\w·.-]{1,64}'
_HELP = '可输入“全港有多少人”“人员列表”“工号 W001 在哪里”“查询工人 张三”或“H220 附近 50 米有多少人”。'
_CLOCK = timezone(timedelta(hours=8))
_PAGE = 10


def command(prompt):
    """Keep personnel requests separate from model prompts and device commands."""
    text = re.sub(r'\s+', '', prompt).rstrip('？?。!！吧吗呢')
    text = re.sub(r'^(?:请问|请)?(?:帮我|给我)?(?:查询一下|查一下|查询|查看|找一下|查找|找找|看看|显示|查|找)?', '', text)
    text = re.sub(r'^(?:当前|现在|目前|实时|整个|全港区|全港|外四港区|港区内?|码头|现场|在线|在场|所有|全部|的)+', '', text)
    page = re.search(r'第([0-9]{1,4})页$', text)
    if page:
        text = text[:page.start()]
    text = text.strip('，,：:')
    if (re.fullmatch(rf'(?:{_PEOPLE}的?)?(?:总人数|人数|(?:一共|共有|有)?(?:多少|几)(?:位|名|个)?(?:人|{_PEOPLE}))(?:在港区|在场|在线|在岗)?', text)
            or re.fullmatch(rf'{_PEOPLE}的?(?:数量|总数|有多少|多少)', text)):
        return 'count', '', 1
    if re.fullmatch(rf'(?:有哪(?:些|几位)|有谁|列出)?{_PEOPLE}(?:的?(?:列表|名单|清单|信息|详情|位置|定位|分布|查询|情况|有哪些|在哪(?:里)?))?|有谁|有哪些人|谁在岗', text):
        return 'list', '', max(1, int(page[1])) if page else 1
    near = re.fullmatch(rf'(?:设备|场桥|岸桥|车辆)?(H\d{{3,5}})(?:周围|附近|周边)(\d{{1,4}})(?:米|m)(?:内|范围内)?(?:有多少人|有几个人|有哪些人|{_PEOPLE}|的{_PEOPLE})', text, re.I)
    if near and int(near[2]):
        return 'near', near[1], int(near[2])
    lookup = re.sub(r'(?:的?(?:人员信息|实时位置|位置|定位|信息|详情|在哪(?:里|儿)?|在哪里工作|是谁))$', '', text)
    lookup = re.sub(rf'^{_PEOPLE}(?:查询|信息|定位|位置)?[：:]?', '', lookup)
    match = re.fullmatch(rf'(工号|姓名|名字|班组|部门|岗位|单位)[为是：:]?({_ID})', lookup)
    if match:
        return {'工号':'number', '姓名':'name', '名字':'name', '班组':'team', '部门':'department',
                '岗位':'role', '单位':'company'}[match[1]], match[2], 1
    if re.match(_PEOPLE, text) and re.fullmatch(_ID, lookup):
        return 'person', lookup, 1
    if re.fullmatch(r'[\u4e00-\u9fff·]{2,5}(?:在哪(?:里|儿)?|的(?:位置|人员信息))', text) and lookup not in (
            '设备', '场桥', '桥吊', '岸桥', '集卡', '船舶', '主控台', '堆场', '停车场', '集装箱', '吊具', '无人车'):
        return 'name', lookup, 1
    if '工号' in text or re.search(_PEOPLE, text):
        return 'help', '', 1


def _identity(info):
    who = info.get('name') or '姓名未提供'
    if info.get('number'):
        who += '（工号 ' + info['number'] + '）'
    return ' · '.join(filter(None, (who, info.get('role'), info.get('team'), info.get('department'),
                                    info.get('company'))))


def _line(row):
    stamp = datetime.fromtimestamp(row['timestamp'], _CLOCK).strftime('%H:%M:%S')
    return f"{_identity(row['info'])} · X {row['x']:.1f} m，Y {row['y']:.1f} m · {stamp}"


def query(monitor, action, value, arg):
    """Reply only from unexpired, on-surface records, without moving the viewport."""
    layer = getattr(monitor, 'worker_layer', None)
    summary = getattr(layer, 'summary', None) or {}
    state = summary.get('state')
    if action == 'help':
        return dict(text=_HELP)
    fields = ('name', 'number') if action == 'person' else (action,)

    def matches(info):
        return any(info.get(k, '').casefold() == value.casefold() for k in fields)

    def unlocated():
        if action not in ('name', 'number', 'person'):
            return []
        return [_identity(info) for info in layer.directory(time.time()) if matches(info)]

    if state != 'live':
        if state == 'invalid':
            entries = unlocated()
            if entries:
                return dict(text='仅有人员资料，位置未核实，无法确认是否在场。\n' + '\n'.join(entries[:_PAGE]))
            invalid = {'time':'均缺少可识别的定位时间', 'age':'定位已过期或时钟偏差过大',
                       'coordinate':'经纬度缺失或越界', 'offline':'设备离线或定位无效'}
            if summary.get('reason') in invalid:
                return dict(text=f"收到 {summary['total']} 条记录，{invalid[summary['reason']]}，无法确认现场人数或位置。")
        reason = {'pending':'正在查询人员定位', 'error':'IECS 人员定位查询失败', 'empty':'人员接口未返回记录',
                  'invalid':'当前没有有效的地面定位', 'stale':'人员定位已过期'}.get(state, '当前会话未启用人员定位')
        return dict(text=reason + '，暂时无法确认现场人数或位置。')
    rows = layer.records(time.time(), with_profiles=action != 'count')
    if not rows:
        return dict(text='人员定位已过期，请等待更新。')
    if action == 'count':
        return dict(text=f'全港当前有 {len(rows)} 个有效人员定位点。未定位人员不计入统计。')
    if action == 'near':
        devices = [r for r in monitor.rows.values() if r['name'].casefold() == value.casefold()
                   and not r.get('offSurface') and r.get('good') and r.get('info', {}).get('trackingState') != 'held']
        if len(devices) != 1:
            return dict(text='无法确认该设备的唯一实时位置。')
        device = devices[0]
        rows = [r for r in rows if math.hypot(r['x']-device['x'], r['y']-device['y']) <= arg]
        scope = f'{device["name"]} 场景中心 {arg} 米内'
    elif action != 'list':
        missing = unlocated()
        if missing:
            located = [_line(r) for r in rows if matches(r['info'])]
            lines = located + [entry+' · 位置未核实' for entry in missing]
            header = '有多条匹配记录，请用工号区分。' if len(lines)>1 else '仅有人员资料，无法确认是否在场。'
            return dict(text='\n'.join([header, *lines[:_PAGE]]))
        if not any(r['info'].get(k) for r in rows for k in fields):
            return dict(text='当前定位记录缺少对应人员资料，无法按该字段查询。')
        rows = [r for r in rows if matches(r['info'])]
        scope = '匹配到'
    else:
        scope = '全港'
    if not rows:
        return dict(text='当前没有匹配的有效人员定位，无法据此确认现场无人。')
    if len(rows) == 1 and action != 'list':
        return dict(text=_line(rows[0]), key=rows[0]['key'])
    rows.sort(key=lambda r: (r['info'].get('number', ''), r['info'].get('name', ''), r['key']))
    start = (arg-1)*_PAGE if action == 'list' else 0
    if start >= len(rows):
        return dict(text=f'当前只有 {len(rows)} 个有效人员定位点，没有这一页。')
    heading = f'{scope} {len(rows)} 个有效人员定位点'
    if action in ('person', 'name'):
        heading += '，请用工号区分'
    if len(rows) > _PAGE:
        heading += f'，显示第 {start+1} 至 {min(len(rows), start+_PAGE)} 条'
        if action == 'list' and start+_PAGE < len(rows):
            heading += f'，可输入“人员列表第{arg+1}页”'
    return dict(text='\n'.join([heading, *map(_line, rows[start:start+_PAGE])]))
