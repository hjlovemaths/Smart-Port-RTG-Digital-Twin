"""On-demand aggregate reports. OAuth and raw rows stay in the collector."""
from collections import Counter
from datetime import datetime, timedelta, timezone
import json
import math
import re
import time
from uuid import uuid4

if __package__:
    from . import iecs_quay_tasks as iecs, port_device_tasks as tasks, port_vessel_data as vessels, port_workers
else:
    import iecs_quay_tasks as iecs
    import port_device_tasks as tasks
    import port_vessel_data as vessels
    import port_workers

CLOCK = timezone(timedelta(hours=8))
TASKS = {'getQuayCraneTask':'QC', 'getAllQuayCraneTask':'QC', 'getRTGTask':'RTG',
         'getAllRTGTask':'RTG', 'getVTask':'ITK', 'getAllVTask':'ITK'}
PLAN = 'getAnalysisOperationYearPlanComMessage'
SHIFT = 'getOperationDayNightMessage'
METHODS = set(TASKS) | {PLAN, SHIFT, 'getCNTR', 'getWorker', 'getEFence', 'getTaskID',
                        'getTaskStatus', vessels.VESSEL, vessels.STRUCTURE, vessels.PICTURE}
LIMIT = 200


def parameters(method, target='', timestamp=''):
    if method not in METHODS or not isinstance(target,str) or not isinstance(timestamp,str):
        raise ValueError
    if method=='getTaskID':
        if not re.fullmatch(r'[A-Za-z0-9_-]{1,32}',target) or not re.fullmatch(r'\d{13}',timestamp):
            raise ValueError
        return dict(machNo=target,timestamp=timestamp)
    if timestamp:
        raise ValueError
    if method in TASKS:
        if not target and method.startswith('getAll'):
            return {}
        if re.fullmatch(r'[A-Za-z0-9_-]{1,32}',target):
            return dict(machNo=target)
    elif method=='getTaskStatus':
        if target and tasks.task_id(target)==target:
            return dict(TID=target)
    elif method=='getCNTR':
        if re.fullmatch(r'[A-Z0-9_-]{1,16}',target):
            return dict(Block=target)
    elif method in (vessels.STRUCTURE,vessels.PICTURE):
        if re.fullmatch(r'[\w .-]{1,64}',target) and target.strip():
            return {'vslEnname' if method==vessels.STRUCTURE else 'vslCnName':target}
    elif not target:
        return {}
    raise ValueError


def text(value):
    return str(value).strip()[:100] if type(value) in (str,int,float) else ''


def records(data):
    if isinstance(data,dict):
        data = next((data[k] for k in ('rows','records','list','data') if isinstance(data.get(k),list)),[data])
    if not isinstance(data,list) or not all(isinstance(r,dict) for r in data):
        raise ValueError
    return data


def number(v):
    if isinstance(v,bool):
        return None
    try:
        x = float(str(v).strip().replace(',','').rstrip('%'))
        return x if math.isfinite(x) and abs(x)<1e18 else None
    except (TypeError,ValueError):
        return None


class Report:
    def __init__(self, method, target):
        self.source = ' · '.join(filter(None,('生产监视', method, target,
            datetime.now(CLOCK).strftime('%Y-%m-%d %H:%M:%S 北京时间查询'))))
        self.pages = []

    def page(self, title, columns, rows, *, unit='', kind='table'):
        rows = list(rows)
        if not rows:
            return
        visible = rows[:LIMIT]
        series = []
        if kind!='table':
            total = sum(r[1] for r in visible)
            if kind=='pie' and (not total or len(rows)>LIMIT or any(r[1]<0 for r in rows)):
                kind = 'chart'
            for label,value in visible:
                series.append(dict(label=str(label), value=value, detail='',
                                   share=value/total if kind=='pie' else None))
        self.pages.append(dict(revision=uuid4().hex,view='dataset',production=True,source=self.source,
                               title=title,columns=columns,rows=visible,unit=unit,format=kind,
                               series=series,input_rows=len(rows),truncated=len(rows)>LIMIT))

    def distribution(self, title, values, unit='条', *, pie=False):
        counts = Counter(v or '未上报' for v in values)
        self.page(title,['类别','数量'],counts.most_common(),unit=unit,kind='pie' if pie else 'chart')

    def result(self, summary):
        if not self.pages:
            return dict(summary=summary,report=None)
        for page in self.pages:
            page['summary'] = summary
        first = self.pages[0]
        return dict(summary=summary,report=dict(first,reports=self.pages))


def task_report(report, method, rows, target):
    model = TASKS[method]
    detail = []
    for r in rows:
        device = text(r.get('machNo'))
        if not device or (target and device.upper()!=target.upper()):
            raise ValueError
        status = text(r.get('taskStatus'))
        op = text(r.get('oisOpstatus'))
        if model=='ITK':
            state = {**tasks.TRUCK_STAGES,'0':'未执行','8':'已执行','9':'待取消',
                     '10':'取消中','11':'已取消','99':'异常'}.get(status,status)
        else:
            state = {'0':'未执行','1':'执行中','2':'可驶离'}.get(status,status)
        item = tasks._item(model,r,state)
        size = item.get('size','')
        if size=='20*2' or (size=='20' and (item.get('secondSize')=='20' or item.get('workflow')=='双箱吊')):
            size='双20'
        detail.append([device,item['type'],state or '未上报',vessels.STATES.get(op,op),size,
                       item.get('workflow'),item.get('target') or item.get('to'),item.get('id')])
    title = {'QC':'岸桥','RTG':'场桥','ITK':'车辆'}[model]
    report.distribution(title+'任务状态',(d[2] for d in detail),pie=True)
    report.distribution('设备任务量',(d[0] for d in detail))
    report.distribution('作业类型',(d[1] for d in detail))
    report.distribution('任务箱型',(d[4] for d in detail),pie=True)
    if any(d[3] for d in detail):
        report.distribution('TOS 指令状态',(d[3] for d in detail))
    workload = {}
    for device,operation,*_ in detail:
        workload.setdefault(device,Counter())[operation] += 1
    ranked = sorted(workload.items(),key=lambda pair:(-sum(pair[1].values()),pair[0]))
    report.page('设备作业对比',['设备','任务记录','装船','卸船','其他作业'],[
        [device,sum(c.values()),c['装船'],c['卸船'],sum(c.values())-c['装船']-c['卸船']]
        for device,c in ranked])
    report.page('任务明细',['设备','作业','指令状态','TOS 状态','尺寸（尺）','工艺','目标','任务 ID'],detail)
    return f"{title}接口返回 {len(detail)} 条任务记录，涉及 {len(set(d[0] for d in detail))} 台设备，双 20 尺任务 {sum(d[4]=='双20' for d in detail)} 条。"


def yard(report, rows, block):
    bays = Counter()
    sizes = Counter()
    for r in rows:
        bay = text(r.get('bay'))
        if text(r.get('block'))!=block or not bay or not text(r.get('level')) or not text(r.get('row')):
            raise ValueError
        bays[bay] += 1
        sizes[text(r.get('containerSize')) or '未上报'] += 1
    report.page('各贝存箱量',['贝位','箱量'],sorted(bays.items()),unit='箱',kind='chart')
    report.distribution('空重箱占比',({'1':'空箱','2':'重箱','E':'空箱','F':'重箱'}.get(text(r.get('efFg'))) for r in rows),'箱',pie=True)
    report.page('尺寸分布',['尺寸（尺）','箱量'],sizes.most_common(),unit='箱',kind='pie')
    report.distribution('堆层分布',(text(r.get('level')) for r in rows),'箱')
    report.page('贝位明细',['贝位','存箱量'],sorted(bays.items()))
    peak,n = bays.most_common(1)[0]
    return f'{block} 区共 {len(rows)} 箱，分布在 {len(bays)} 个贝位，{peak} 贝存箱最多，共 {n} 箱。'


def ship(report,method,rows,target):
    if method==vessels.VESSEL:
        keys = ('vslEnname','vslCnname','vbtAbthdt','vbtAdptdt','vbtAbthdirect','shipLength','shipWidth','bayNum','vslTotallocation')
        report.page('船舶动态',['船舶代码','船名','靠岸时间','离岸时间','靠向','船长','船宽','贝数','载箱量字段'],
                    ([text(r.get(k)) for k in keys] for r in rows))
        for key,title,unit in [('shipLength','船长对比','米'),('bayNum','船舶贝数','贝')]:
            report.page(title,['船舶',title],[(text(r.get('vslEnname') or r.get('vslCnname')),n)
                        for r in rows if (n:=number(r.get(key))) is not None],kind='chart',unit=unit)
        return f'船舶接口返回 {len(rows)} 条船舶记录。'
    if method==vessels.STRUCTURE:
        detail = []
        for r in rows:
            if r.get('vslEnname') and vessels.norm(r['vslEnname'])!=vessels.norm(target):
                continue
            for bay in r.get('vesselBayDTOS') or r.get('vesselBayDTOs') or ([r] if 'bayNo' in r else []):
                lines = bay.get('vesselRowDTOs') or bay.get('vesselRowDTOS') or []
                tiers = [number(line.get('tierNum')) for line in lines]
                capacity = sum(tiers) if tiers and None not in tiers else None
                detail.append([text(r.get('scheduleId')),text(bay.get('bayNo')),number(bay.get('rowNum')) or len(lines) or None,capacity])
        if not detail:
            raise ValueError
        report.page('船舶结构',['船期','贝号','排数','各排层数之和'],detail)
        report.page('各贝排数',['贝号','排数'],[(d[1],d[2]) for d in detail if d[2] is not None],kind='chart',unit='排')
        return f'查询到 {len(detail)} 条船贝结构记录，层数合计仅反映结构。'
    slots = {}
    for r in rows:
        p = vessels.slot(r.get('vpcLocation'),r.get('vpcSize'),r.get('onDeckFlag'))
        if p and vessels.norm(r.get('voyIefg')) in ('','I'):
            slots.setdefault((p['bay'],p['row'],p['tier']),text(r.get('vpcSize')) or '未上报')
    report.distribution('进口船图各贝箱位',(str(x[0]) for x in slots),'个')
    report.distribution('船图尺寸分布',slots.values(),'个',pie=True)
    report.distribution('舱内与甲板',('甲板' if x[2]>=82 else '舱内' for x in slots),'个',pie=True)
    report.page('船图箱位',['贝','排','层','尺寸'],[list(k)+[v] for k,v in sorted(slots.items())])
    return f'进口船图有 {len(slots)} 个有效唯一箱位，另有 {len(rows)-len(slots)} 条重复、无效或非进口记录。'


def fence_epoch(value):
    """IECS timestamps use seconds, milliseconds or local Shanghai time."""
    if type(value) is float and value.is_integer():
        value = int(value)
    s = text(value)
    if not s:
        return None
    if s.isdecimal() and len(s) in (10,13):
        return int(s)/(1000 if len(s)==13 else 1)
    try:
        dt = datetime.fromisoformat(s.replace('/','-'))
        return (dt if dt.tzinfo else dt.replace(tzinfo=CLOCK)).timestamp()
    except (ValueError,OverflowError,OSError):
        return None


def fence(report, rows, now):
    detail = []
    for row in rows:
        r = {k.lower().replace('-',''):v for k,v in row.items()}
        start,end = (fence_epoch(r.get(k)) for k in ('starttime','endtime'))
        state = ('时间待确认' if start is None or end is None or end<start else
                 '未生效' if start>now else '已过期' if end<now else '有效期内')
        detail.append([text(r.get('efenceno')),state,text(r.get('starttime')),text(r.get('endtime')),
                       '已返回' if r.get('wkt') else '缺失'])
    report.distribution('围栏有效期',(d[1] for d in detail),pie=True)
    report.page('围栏明细',['围栏编号','时间状态','生效时间','结束时间','边界数据'],detail)
    return f'共 {len(detail)} 条电子围栏记录，其中 {sum(d[1]=="有效期内" for d in detail)} 条在有效期内。'


def tos(report, method, data):
    """Keep upstream dimensions, unit and precision. Never total unlike KPIs."""
    title = '全年计划累计完成' if method==PLAN else '昼夜作业效率'
    metrics = []
    skip = re.compile(r'password|secret|token|cookie|authorization|credential|phone|mobile|staff|person|employee|address|工号|姓名|电话|密码|密钥|证件|身份证|^id$|Id$|Code$|No$',re.I)
    dims = {'year','month','date','day','period','workdate','statdate','shift','shiftname','team',
            'companyname','machno','device','name','item','itemname','indicator','indicatorname',
            'indexname','type','unit','unitname','年份','月份','日期','班次','项目','指标','名称','单位'}
    labels = {'yearPlan':'年度计划','plan':'计划','actual':'实际','completed':'已完成',
              'completionRate':'完成率','efficiency':'效率','day':'白班','night':'夜班'}
    def walk(row, path, unit='', depth=0):
        if depth>6 or len(metrics)>20000:
            raise ValueError
        if isinstance(row,list):
            for i,child in enumerate(row,1):
                walk(child, path+[f'第{i}项'],unit,depth+1)
            return
        if not isinstance(row,dict):
            return
        fields = {k:v for k,v in row.items() if not skip.search(k)}
        for k,v in fields.items():
            if k.lower() in ('unit','unitname','单位') and text(v):
                unit = text(v)[:20]
        names = [text(v) for k,v in fields.items() if k.lower() in dims-{'unit','unitname','单位','day'}
                 and text(v) and len(text(v))<=50]
        if names and path and re.fullmatch('第[0-9]+项',path[-1]):
            path=path[:-1]
        path = path+names
        for k,v in fields.items():
            if isinstance(v,(list,dict)):
                prefix = [] if k in ('rows','list','records','data','resultData') else [k[:50]]
                walk(v,path+prefix,unit,depth+1)
            elif k.lower() not in dims-{'day'} and (n:=number(v)) is not None:
                metrics.append([' / '.join(path)[:150] or '汇总',labels.get(k,k[:70]),n,
                                '%' if text(v).endswith('%') else unit])
    walk(data,[])
    if not metrics:
        raise ValueError
    report.page(title,['统计对象 / 周期','指标','数值','单位'],metrics)
    groups = {}
    for key,metric,n,unit in metrics:
        groups.setdefault((metric,unit),[]).append((key,n))
    for (metric,unit), values in groups.items():
        if 2<=len(values)<=LIMIT and len(report.pages)<10 and len({k for k,_ in values})==len(values):
            report.page(metric+'对比',['统计对象',metric],values,kind='chart',unit=unit)
    return f'{title}返回 {len(metrics)} 个指标值。单位和周期按接口原值展示。'


def build(method,target,data,xy, *, timestamp=''):
    if timestamp:
        when = datetime.fromtimestamp(int(timestamp)/1000,CLOCK).strftime('%Y-%m-%d %H:%M:%S')
        target = f'{target} · {when} 北京时间'
    report = Report(method,target)
    if isinstance(data,str) and data.strip().startswith(('[','{')):
        data = json.loads(data)
    if data in ([],{},'',None):
        return report.result('查询成功，本次没有返回记录。')
    if method in ('getTaskID','getTaskStatus'):
        field = 'TID' if method=='getTaskID' else 'completeTip'
        values = data if isinstance(data,list) else [data]
        detail = []
        for value in values:
            if isinstance(value,dict):
                value = next((v for k,v in value.items() if k.lower()==field.lower()),None)
            if type(value)==bool:
                value = str(value)
            if not re.fullmatch(r'[\w .-]{1,64}',text(value)):
                raise ValueError
            detail.append([target,text(value)])
        report.page('任务追溯' if field=='TID' else '任务完成指示',
                    ['设备','任务 ID'] if field=='TID' else ['任务 ID','完成指示（接口原值）'],detail)
        summary = f'返回 {len(detail)} 条记录，{field} 为 {detail[0][1]}。' if len(detail)==1 else f'返回 {len(detail)} 条记录。'
    elif method== 'getWorker':
        sample = port_workers.normalize(data,time.time(),xy)
        valid = len(sample['points'])
        reasons = {'coordinate':'坐标无效','age':'定位过期','time':'时间无效','duplicate':'重复记录',
                   'format':'格式异常','offline':'离线'}
        counts = [('有效定位',valid)]+[(reasons.get(k,'其他'),n) for k,n in sample['rejected'].items()]
        report.page('人员定位质量',['状态','记录数'],counts,kind='chart',unit='条')
        report.page('定位汇总',['状态','记录数'],counts)
        summary = f"返回 {sample['total']} 条人员记录，去重后有效定位 {valid} 条。"
    elif method in (PLAN,SHIFT):
        summary = tos(report,method,data)
    else:
        rows = records(data)
        if not rows:
            return report.result('查询成功，本次没有返回记录。')
        if method in TASKS:
            summary = task_report(report,method,rows,target)
        elif method=='getCNTR':
            summary = yard(report,rows,target)
        elif method=='getEFence':
            summary = fence(report,rows,time.time())
        elif method in (vessels.VESSEL,vessels.STRUCTURE,vessels.PICTURE):
            summary = ship(report,method,rows,target)
        else:
            raise ValueError
    return report.result(summary)


def poll_reports(auth,folder,xy,stop):
    """One serial consumer for the current session, outside MQTT and Kit ticks."""
    request = folder/'agent-report-request.json'
    response = folder/'agent-report-result.json'
    cache = {}
    seen = None
    while not stop.wait(.25):
        try:
            if not request.is_file():
                continue
            job = json.loads(request.read_bytes())
            ident = job.get('id')
            if (not isinstance(ident,str) or not re.fullmatch('[0-9a-f]{32}',ident) or ident==seen
                    or not 0<=time.time()-job['created']<30):
                continue
            seen = ident
            try:
                method = job['method']
                params = parameters(method,job.get('target',''),job.get('timestamp',''))
                data = iecs.query_iecs(method,*auth,_token_cache=cache,**params)
                result = build(method,job.get('target',''),data,xy,timestamp=job.get('timestamp',''))
                del data
            except Exception as exc:
                result = dict(error=iecs.query_failure(exc))
            if not stop.is_set() and request.exists():
                tmp = response.with_suffix('.tmp')
                tmp.write_text(json.dumps(dict(id=ident,**result),ensure_ascii=False,allow_nan=False),encoding='utf8')
                tmp.replace(response)
        except (OSError,ValueError,KeyError,TypeError,AttributeError):
            continue
