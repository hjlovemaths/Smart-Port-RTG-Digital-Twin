"""Local production questions. Return presentation requests, never call a camera or a device."""
import re
import unicodedata


_MODELS = {
    'RTG': ('场桥', '轮胎吊', '龙门吊', 'RTG'),
    'QC': ('岸桥', '桥吊', 'STS', 'QC'),
    'ITK': ('内集卡', '内部集卡', 'ITK'),
    'OTK': ('外集卡', '外部集卡', 'OTK'),
    'AIV': ('无人运输车', '无人车', 'AIV'),
    'SHIP': ('船舶', '船只', '船'),
}
_ALIAS = {word: k for k, words in _MODELS.items() for word in words}
_ALIAS.update({'集卡':'trucks','内外集卡':'trucks','设备':'all'})
_TYPE = '(?:'+'|'.join(sorted(_ALIAS,key=len,reverse=True))+')'
_OPEN = r'打开|进入|查看|看看|看一下|显示|调出|切换到'
_GO = r'定位到?|聚焦到?|切到|切换至|跳转到|'+_OPEN
_ASK = r'(?:查询|查一下|查查|查看|看看|看一下|告诉我|统计一下|统计)?'
_WHEN = r'(?:现在|当前|目前|实时|今天|此刻)?'
_COUNT = r'(?:一共|总共|共|总计|还)?有?(?:多少|几)(?:台|辆|艘|条|个|只)?'
_BLOCK = r'(?:堆区|堆场|箱区)?([0-9A-Z]{2})(?:号)?(?:堆场|堆区|箱区|堆|区)?'
_BAY = r'(?:第)?(\d{1,2})(?:号)?贝(?:位)?'
_POS = r'(?:在(?:哪|几)(?:个|号)?泊位|靠在哪(?:个|号)?泊位|在哪[里儿]?|的?泊位(?:在哪[里儿]?|是多少|信息|号)?|的?位置)'


def _compact(value):
    return re.sub(r'\s+', '', unicodedata.normalize('NFKC', str(value or '')).upper())


def _ships(monitor, status):
    # The optional device display name is the Chinese name. Use the original
    # monitor key even when different calls share an English or Chinese name.
    devices = {d[0]:d for d in status.get('devices',()) if d[1]=='SHIP'}
    cards = status.get('ships') or {}
    rows = {k:v for k,v in (getattr(monitor,'rows',None) or {}).items() if v.get('model')=='SHIP'}
    for key in sorted(cards.keys() | devices.keys() | rows.keys()):
        d, row, card = devices.get(key,()), rows.get(key,{}), cards.get(key,{})
        info = row.get('info') or {}
        cn = info.get('vslCnname') or (d[15] if len(d)>15 else '')
        en = card.get('english') or info.get('vesselEnName')
        code = row.get('name') or (d[2] if d else key.split('/')[-1])
        names = {_compact(n) for n in (cn,en,code,info.get('vslEnname')) if n}
        absent = row.get('offSurface') or (len(d)>12 and d[12]=='off_surface')
        yield key, cn or en or code, names, card, absent


def command(prompt, monitor=None):
    """Match one whole request. Never infer a ship from an arbitrary device ID."""
    t = _compact(prompt).rstrip('。!?.吧呢吗')
    if not t or len(t)>128 or re.search(
            r'不要|别|不准|取消|禁止|无需|暂不|关闭|隐藏|切换到[23]D|设置|报表|任务|人员|回放|历史|模拟|仿真|船舶结构|船图|导入|上传|昨天|昨日|明天|上周',t):
        return None
    t = re.sub(r'^(?:请问|请)?(?:帮我|给我|麻烦)?','',t)
    if re.fullmatch(_ASK+_WHEN+r'(?:(?:全港|港区|码头|全场|全局)的?(?:运行|生产|作业|设备)?(?:概览|概况|情况|怎么样|现状|状态|汇总)|(?:全港|港区)总览)',t):
        return {'topic':'overview'}
    m = re.fullmatch(rf'(?:{_OPEN}){_WHEN}(?:在港)?({_TYPE})(?:的)?(?:设备)?(?:列表|清单|卡片|面板|目录)',t)
    if m and _ALIAS[m[1]] in _MODELS:
        return dict(topic='list',model=_ALIAS[m[1]])
    q = re.sub('^'+_ASK+_WHEN+r'(?:全港|港区|码头)?','',t)
    if re.fullmatch(rf'(?:在港|在泊|靠泊)?(?:的)?(?:船舶|船只|船)(?:的)?(?:有哪[些几]艘?|名单|数量|有多少艘?|有几艘?|情况|列表|清单|都有哪些)|'
                    rf'(?:在港|在泊|靠泊)?(?:有?哪些|哪几艘|{_COUNT})(?:在港|在泊|靠泊)?的?(?:船舶|船只|船)(?:在港|在泊|靠泊)?|'
                    r'(?:在港|在泊)(?:船舶|船只|船)',q):
        return dict(topic='ships')
    if re.fullmatch(rf'(?:电子)?围栏的?(?:状态|数量|情况|{_COUNT}(?:有效|生效)?|生效情况|有效数量)|'
                    rf'{_COUNT}(?:生效|有效)?(?:的)?电子围栏(?:生效|有效)?',q):
        return dict(topic='fences')

    # Remove only explicitly recognised count/status phrases. Scope can span
    # several categories without accepting mixed instructions or abbreviations.
    types = rf'{_TYPE}(?:(?:、|和|及|与|,){_TYPE})*'
    m = re.fullmatch(rf'(?:在线|离线|在港)?({types})的?{_WHEN}(?:在线|离线|在港)?(?:状态统计|状态|情况|台数|数量|统计|总数|在线率(?:是多少)?|{_COUNT})(?:在线|离线|在港)?',q)
    m = m or re.fullmatch(rf'(?:在线|离线|在港)?{_COUNT}(?:在线|离线|在港)?的?({types})(?:在线|离线|在港)?',q)
    if m:
        models = []
        for word in re.split('、|和|及|与|,',m[1]):
            k = _ALIAS[word]
            if k=='SHIP':
                return dict(topic='ships') if m[1]==word else None
            if k=='all':
                models.extend(_MODELS.keys()-{'SHIP'})
            elif k=='trucks':
                models.extend(('ITK','OTK'))
            else:
                models.append(k)
        return dict(topic='fleet',models=[k for k in _MODELS if k in models])

    m = re.fullmatch(rf'{_BLOCK}的?{_WHEN}(?:(?:库存|箱量|存箱量?|在场箱)(?:情况|是多少|多少)?|{_COUNT}(?:集装)?箱子?)',q)
    if m:
        return dict(topic='stock',slot=m[1])
    m = re.fullmatch(rf'(?:{_GO}){_BLOCK}(?:的?{_BAY})?',t)
    if m and (m[2] or re.search('堆|箱区|区$',t)):
        return dict(topic='yard',slot=m[1]+(m[2].zfill(2) if m[2] else ''))

    # Explicit berth questions can be answered even when no call matches.
    # A bare "定位…" requires an exact live ship name to avoid intercepting
    # other commands such as camera tools, truck plates or container numbers.
    m = re.fullmatch(rf'(?:船舶|船名)?(.+?){_POS}',q)
    if m and '泊位' in q:
        name = m[1].strip('「」“”"')
        if not re.search(r'H\d{3,5}|[A-Z]{4}\d{7}|[0-9A-Z]{2}\d{4}',name):
            return dict(topic='shipInfo',name=name)
        return None
    m = re.fullmatch(rf'({_GO}|查询)?(?:船舶|船名)?(.+?)(?:的?(船舶专题|船舶详情|贝位详情|贝位|贝图|泊位|位置|在哪[里儿]?))?',t)
    if not m or not (m[1] or m[3]):
        return None
    name = m[2].strip('「」“”"')
    if re.fullmatch(r'H\d{3,5}|[A-Z]{4}\d{7}|[0-9A-Z]{2}\d{4}|[\u4e00-\u9fff][A-Z][A-Z0-9]{5,6}',name):
        return None
    if not any(name in aliases for _,_,aliases,_,_ in _ships(monitor,{})):
        return None
    if m[3] in ('泊位','位置','在哪','在哪里','在哪儿') or m[1]=='查询':
        topic = 'shipInfo'
    else:
        topic = 'shipBays' if m[3] and '贝' in m[3] else 'ship'
    return dict(topic=topic,name=name)


def _directory(status, model):
    field = {'RTG':'yardCranes','QC':'quayCranes'}.get(model)
    source = status.get(field) if field else (status.get('fleet') or {}).get('vehicles')
    if source is None:
        return None
    return [r for r in source if field or r.get('model')==model]


def _fleet(model, rows):
    name = _MODELS[model][0]
    if rows is None:
        return name+'暂无统计'
    online = sum(row.get('online') is True for row in rows)
    offline = sum(row.get('online') is False for row in rows)
    unknown = len(rows)-online-offline
    unit = '台' if model in ('RTG','QC') else '辆'
    scope = '在港' if model=='OTK' else '清单'
    result = f'{name}{scope} {len(rows)} {unit}'
    if rows:
        result += f'，在线 {online}，离线 {offline}' if online+offline else '，在线状态未上报'
        if unknown and online+offline:
            result += f'，状态未知 {unknown}'
        if online+offline and model!='OTK':
            result += f'，在线率 {online/len(rows):.0%}'
    return result


def _fleet_summary(status, models):
    groups = {k:_directory(status,k) for k in models}
    lines = [_fleet(k,rows) for k,rows in groups.items()]
    if len(groups)>1 and all(rows is not None for rows in groups.values()):
        rows = [r for group in groups.values() for r in group]
        online = sum(r.get('online') is True for r in rows)
        unknown = sum(r.get('online') is None for r in rows)
        info = f'所查清单共 {len(rows)} 台设备'
        if len(rows)>unknown:
            info += f'，确认在线 {online} 台'
        if unknown:
            info += f'，{unknown} 台状态未知'
        lines.insert(0,info)
    return '。'.join(lines)


def _reply(text, **action):
    return dict(text=text+'。',action=action) if action else dict(text=text+'。')


def resolve(monitor, command):
    """Read a single viewer snapshot. The caller applies any resulting action."""
    if monitor is None:
        return _reply('当前未连接生产监视')
    status = monitor.status() or {}
    if status.get('replay') or status.get('link')=='replay':
        return _reply('当前仅显示回放任务，退出回放后可查看实时总览')
    topic = command['topic']
    if topic=='fences':
        f = status.get('fences')
        if not f or f.get('state') not in ('ok','error') or not f.get('updated') or any(
                f.get(k) is None for k in ('total','active','enabled')):
            return _reply('电子围栏数据未接入或已过期，暂时无法确认有效数量')
        state = '显示' if f['enabled'] else '隐藏'
        note = '上次成功读取的' if f['state']=='error' else ''
        bad = f'，其中 {f["rejected"]} 条无法解析' if f.get('rejected') else ''
        return _reply(f'{note}电子围栏共 {f["total"]} 条，当前有效 {f["active"]} 条{bad}，共享画面已{state}')
    if status.get('link')!='subscribed':
        return _reply('实时设备数据尚未连接，暂时无法确认')

    if topic in ('stock','yard'):
        slot = command['slot']
        block = slot[:2]
        yard = (status.get('yards') or getattr(monitor,'yards',{}) or {}).get(block)
        if not yard and block not in (status.get('rtgAreas') or []):
            return _reply(f'当前未找到 {block} 堆')
        yard = yard or {}
        if topic=='stock':
            if yard.get('count') is None:
                return _reply(f'{block} 堆暂无库存数据')
            source = '上次同步' if yard.get('failed') or yard.get('stale') else '库存'
            teu = f'，折合 {yard["teu"]} TEU' if yard.get('teu') is not None else ''
            return _reply(f'{block} 堆{source} {yard["count"]} 箱{teu}')
        if yard.get('mapped',0) is None or status.get('layers') is None or slot[2:]=='00':
            return _reply('该堆区或贝位暂无可用的三维定位')
        bay = f' {slot[2:]} 贝' if len(slot)==4 else ''
        return _reply(f'定位到 {block} 堆{bay}',kind='yard',slot=slot)
    if topic=='fleet':
        return _reply(_fleet_summary(status,command['models']))
    if topic=='list':
        model=command['model']
        return _reply(f'打开{_MODELS[model][0]}列表',kind='fleet',model=model)

    ships = list(_ships(monitor,status))
    active = [name for _,name,_,card,_ in ships if card.get('state')=='靠泊']
    known = isinstance(status.get('ships'),dict) and all(s[3].get('state') in ('靠泊','离泊') for s in ships)
    ship_count = f'当前在港 {len(active)} 艘船' if known else '在港船舶数量待确认'
    if topic=='overview':
        return _reply(_fleet_summary(status,[k for k in _MODELS if k!='SHIP'])+'。'+ship_count)
    if topic=='ships':
        return _reply(ship_count+('，包括'+'、'.join(active[:20])+('等' if len(active)>20 else '') if active else ''))
    matches = [s for s in ships if command['name'] in s[2]]
    if len(matches)!=1:
        return _reply('有多艘船同名，请提供完整英文船名或船舶代码' if matches else '当前未找到对应船舶')
    key,name,_,card,absent = matches[0]
    if absent or card.get('state')=='离泊':
        return _reply(f'{name} 已离泊或无场内定位')
    berth = card.get('berth')
    desc = f'{"约在" if card.get("estimatedBerth") else "在"} {berth} 号泊位' if berth else '泊位待确认'
    if card.get('tier'):
        desc += '，'+('估计为' if card.get('estimatedTier') else '')+card['tier']
    if card.get('start') is not None:
        desc += f'，偏离 {card["start"]} 米'
    if topic=='shipInfo':
        return _reply(f'{name}{desc}')
    return _reply(f'{name}{desc}',kind=topic,key=key)
