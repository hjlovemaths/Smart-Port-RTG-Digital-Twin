"""Local, read-only Waisi queries and allowlisted viewer actions."""
import re
import time
import unicodedata

from . import production_containers, production_devices, production_overview


TOOL = 'query_production_scene'
HELP = (
    '直接输入箱号就能查位置并聚焦。只想查位置时说“只查 TCKU7341695 在哪”。\n'
    '查箱　120733 是哪个箱？定位刚才那个箱子\n'
    '堆场　3C 堆有多少箱？定位 3C 堆 07 贝\n'
    '设备　场桥在线率、哪些场桥有故障、H220 在做什么、跟随 H220\n'
    '船舶　有哪些船在港？国强在哪个泊位？查看国强贝位\n'
    '视图　打开设备地图、切到俯视、显示电子围栏、打开场桥标签、箱层显示到 3 层、全景复位\n'
    '分析　打开实时分析、查看道路通行、场桥任务汇总、生产报表目录'
)
_TABS = {'全局总览':'home','首页':'home','堆场专题':'yard','船舶专题':'ships',
         '生产仿真':'sim','电子报表':'reports','实时分析':'analysis'}
_TOOLS = {'道路通行':'road','道路通行情况':'road','历史回溯':'history','历史轨迹':'history',
          '场景显示':'settings','显示选项':'settings','快捷搜索':'search','全景复位':'home','恢复全景':'home'}
_LABELS = {'场桥':'RTG','岸桥':'QC','船舶':'SHIP','内集卡':'ITK','外集卡':'OTK',
           '无人车':'AIV','人员':'WORKER','堆高机':'ECH'}
_LABELS.update({k:k for k in list(_LABELS.values())})
_ON = ('显示','打开','开启','启用')
_OFF = ('隐藏','关闭','关掉')
_SWITCH = '|'.join(_ON+_OFF)


def _view(text):
    if re.search('别|不|取消|禁止|无需',text):
        return
    target = re.sub(r'^(?:带我去|打开|查看|进入|切换到|切到|回到|返回|显示|调出)','',text)
    if target in _TABS:
        return dict(kind='tab',tab=_TABS[target])
    if target in _TOOLS:
        return dict(kind='tool',tool=_TOOLS[target])
    m = re.fullmatch(r'(?:切换到|切到|切换为|切换|进入|改为)?(2D|3D|俯视|斜视)(?:图|角|模式|视角)?',text)
    if m:
        return dict(kind='view',top=m[1] in ('2D','俯视'))
    m = re.fullmatch(rf'({_SWITCH})(?:设备地图|港区地图)',text)
    if m:
        return dict(kind='map',enabled=m[1] in _ON)
    m = re.fullmatch(rf'({_SWITCH})(?:共享画面)?(?:的)?(?:电子)?围栏(?:图层|显示)?',text)
    if m:
        return dict(kind='fences',enabled=m[1] in _ON)
    m = re.fullmatch(rf'({_SWITCH})(.+?)的?(?:设备)?标签',text)
    if m and m[2] in ('所有','全部','设备'):
        return dict(kind='label',model='all',enabled=m[1] in _ON)
    if m and m[2] in _LABELS:
        return dict(kind='label',model=_LABELS[m[2]],enabled=m[1] in _ON)
    if re.fullmatch(r'(?:显示|恢复|打开)(?:全部|所有)(?:箱层|层|集装箱)|箱层(?:显示)?全部',text):
        return dict(kind='layers',limit=9)
    if re.fullmatch(r'隐藏(?:全部|所有)?(?:箱层|集装箱)',text):
        return dict(kind='layers',limit=0)
    m = re.fullmatch(r'(?:把|将)?(?:堆场)?(?:箱层|集装箱)?(?:只)?(?:显示|调|调整|设置)(?:至|到|为)?(?:前|第)?([1-6一二三四五六])层(?:箱|集装箱)?',text)
    if m:
        return dict(kind='layers',limit=int(m[1].translate(str.maketrans('一二三四五六','123456'))))


def command(prompt,monitor,previous='',*,browser=False):
    if not monitor or not isinstance(prompt,str) or not 0<len(prompt)<=512:
        return
    text = re.sub(r'\s+','',unicodedata.normalize('NFKC',prompt)).upper().rstrip('。?!.吧吗呢')
    text = re.sub(r'^(?:请问|请|麻烦)?(?:你可以|你能不能|你能|可以|能不能)?(?:帮我|给我)?','',text)
    if text in ('帮助','助手帮助','你能做什么','做什么','有哪些功能','你有什么功能','外四助手','外四帮助','功能列表','你会什么'):
        return dict(help=True)
    if action:=_view(text):
        return dict(action=action)
    if request:=production_containers.command(prompt,previous):
        return dict(container=request)
    if re.fullmatch(r'(?:查看|查询)?(?:当前|现在)?(?:哪些场桥有(?:故障|异常)|场桥(?:故障|异常)(?:清单|列表|情况)?|故障场桥有哪些)',text):
        return dict(faults=True)
    device=re.fullmatch(
        r'(?:查一下|查询|查|查看|看看)?(?:场桥|岸桥|内集卡|外集卡|集卡|AIV|设备)?'
        r'(H[0-9]{3,5}|[\u4e00-\u9fff][A-Z][A-Z0-9]{5,6})的?(?:当前|现在|实时)?'
        r'(?:是否在线|在线|状态|运行状态|任务|作业|在(?:干嘛|做什么|执行什么任务)|有故障|车速|速度|配载|位置在哪[里儿]?)',text)
    if device:
        return dict(status=device[1])
    if request:=production_overview.command(text,monitor):
        return dict(overview=request)
    if browser and (request:=production_devices.command(text)):
        return dict(device=request)


def _equipment(status,cmd):
    if status.get('link')!='subscribed':
        return dict(text='实时设备数据未连接。')
    rtgs=status.get('yardCranes') or []
    if 'faults' in cmd:
        if not rtgs:
            return dict(text='暂时没有场桥数据。')
        rows=[r['name']+'（'+'、'.join(r['faults'])+'）' for r in rtgs if r.get('faults')]
        details='、'.join(rows[:20])+('等' if len(rows)>20 else '')
        return dict(text=f'当前有 {len(rows)} 台场桥上报异常。'+details if rows else '当前未收到场桥故障或异常上报。')
    name=cmd['status']
    groups=(rtgs,status.get('quayCranes') or [],(status.get('fleet') or {}).get('vehicles',[]))
    found=[r for group in groups for r in group if r['name']==name]
    if len(found)!=1:
        return dict(text=f'未找到 {name} 的唯一设备记录。')
    row=found[0]
    parts=[name,{True:'在线',False:'离线'}.get(row.get('online'),'在线状态未知')]
    if row.get('block'):
        parts.append(row['block']+' 堆'+(f" {row['bay']:02} 贝" if row.get('bay') else ''))
    if row.get('place'):
        parts.append(row['place'])
    if row.get('ship'):
        parts.append('作业船舶 '+row['ship'])
    if row.get('speed') is not None:
        parts.append(f"估计车速 {row['speed']:.1f} km/h")
    if row.get('load'):
        parts.append(('推定配载' if row.get('estimated') else '配载')+row['load'])
    if row.get('online') is not False:
        task=row.get('task')
        parts.append('任务类型待确认' if task in (None,'未知','其它') else '当前任务为'+task)
    parts.extend(row.get('faults') or [])
    return dict(text='，'.join(parts)+'。')


def resolve(monitor,cmd):
    """Run off the Kit thread. No USD access, movement or remote-model call."""
    if cmd.get('help'):
        return dict(text=HELP)
    if getattr(getattr(monitor,'replay',None),'active',None):
        return dict(text='正在回放作业。请先退出回放，再查看实时数据或切换视图。')
    if 'container' in cmd:
        result=production_containers.resolve(monitor,cmd['container'])
        reply=dict(text=result['text'],box=result['box'])
        if result['focus'] and result['slot'] and result['box']:
            reply['action']=dict(kind='box',slot=result['slot'],box=result['box'])
        return reply
    if 'overview' in cmd:
        return production_overview.resolve(monitor,cmd['overview'])
    if 'status' in cmd or 'faults' in cmd:
        return _equipment(monitor.status(),cmd)
    if 'device' in cmd:
        mode,name=cmd['device']
        if mode=='lookup':
            return dict(text=production_devices.reply(monitor,mode,name))
        try:
            device=production_devices.resolve(monitor,name)
        except ValueError as exc:
            return dict(text=str(exc))
        if device['held']:
            return dict(text=f'{name} 暂无实时定位。')
        return dict(text='',action=dict(kind='device',key=device['monitor_key']))
    return dict(text='',action=cmd['action'])


def native_result(monitor,reply):
    """Apply only viewer state on the Kit thread, after checking identity again."""
    text=reply['text']
    action=reply.get('action')
    if not action:
        return text
    if getattr(getattr(monitor,'replay',None),'active',None):
        return '正在回放作业，未切换视图。'
    kind=action['kind']
    if kind in ('box','yard'):
        slot=action['slot']
        yard=monitor.stacks.yards.get(slot[:2]) if monitor.stacks else None
        if not yard or (len(slot)>2 and int(slot[2:4]) not in yard.bays):
            return text+'该场位暂无场景标定。'
        if kind=='box' and monitor.stacks.stock_number(slot)!=action['box']:
            return '箱位已变化，请重新查询。'
        monitor.pending=None
        if len(slot)==2:
            monitor.highlight=None
            monitor.yard_frame=(slot,(.05,.08,.9,.8),'top',())
        else:
            monitor.yard_frame=None
            monitor.highlight=(None,slot,time.monotonic()+90.,(.05,.08,.9,.8),True,action.get('box'))
        return text+'已请求聚焦。'
    if kind in ('ship','shipBays','device'):
        ok=monitor.select(action['key'],ship_top=kind!='device')
        return text+('已请求定位。' if ok else '当前已无有效定位。')
    if kind=='fences':
        monitor.show_fences=action['enabled']
    elif kind=='layers':
        monitor.layer_limit=action['limit']
    elif kind=='label' and monitor.hud:
        labels=monitor.label_kinds
        target=frozenset(_LABELS.values()) if action['model']=='all' else {action['model']}
        monitor.label_kinds=labels|target if action['enabled'] else labels-target
    elif action.get('tool')=='home' or action.get('tab')=='home':
        monitor.select('overview')
    else:
        return text+'请在网页查看器的助手中打开此面板。'
    return '已更新共享视图。'


def validate(args):
    question=args.get('question')
    if set(args)!={'question'} or not isinstance(question,str) or not 0<len(question.strip())<=160:
        raise ValueError('请输入一条外四生产查询。')
    return dict(question=question.strip())


def read(monitor,args):
    """Model fallback may read a summary. It cannot send a viewport action."""
    cmd=command(validate(args)['question'],monitor,browser=True)
    if not cmd or 'action' in cmd or 'help' in cmd:
        raise ValueError('仅支持查询当前箱位、堆区、船舶、设备或围栏状态。')
    if 'device' in cmd:
        cmd['device']=('lookup',cmd['device'][1])
    text=resolve(monitor,cmd)['text']
    return dict(summary=text or '该问题需要在查看器中操作。')
