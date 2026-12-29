"""Administrator production reports. Only fixed operations cross the session boundary."""
from datetime import datetime, timedelta, timezone
import json
import re
import time
import threading
from uuid import uuid4


# Method, display label, editable example and target format.
CATALOG = {
    'getAnalysisOperationYearPlanComMessage': ('年度计划完成','全年计划完成情况',''),
    'getOperationDayNightMessage': ('昼夜作业效率','昼夜作业效率报表',''),
    'getCNTR': ('堆场库存','3C 堆场库存报表','block'),
    'getAllQuayCraneTask': ('岸桥任务汇总','岸桥任务统计','optional'),
    'getAllRTGTask': ('场桥任务汇总','RTG 任务统计','optional'),
    'getAllVTask': ('车辆任务汇总','集卡任务统计','optional'),
    'getQuayCraneTask': ('指定岸桥任务','岸桥 H106 任务报表','device'),
    'getRTGTask': ('指定场桥任务','场桥 H220 任务报表','device'),
    'getVTask': ('指定车辆任务','集卡 H427 任务报表','device'),
    'getTaskID': ('按时间查任务','H220 任务追溯 2026-12-24 08:00:00','time'),
    'getTaskStatus': ('任务完成状态','任务完成状态 TID123','tid'),
    'getWorker': ('人员定位质量','人员定位统计',''),
    'getEFence': ('电子围栏有效期','电子围栏报表',''),
    'getVESSEL': ('船舶动态','在泊船舶报表',''),
    'getVESSELStructure': ('船舶结构','船舶结构 ST FJ','ship'),
    'selectShipPictureDTOByVslCnName': ('进口船图','船图统计 ST FJ','ship'),
}
TOOL = 'show_production_report'
HELP = '请选择生产报表并填写设备号、箱区、船舶代码或任务 ID。任务追溯还需指定北京时间。'


def validate(args):
    if set(args)-{'method','target','timestamp'}:
        raise ValueError(HELP)
    method = args.get('method')
    if not isinstance(method,str) or method not in CATALOG:
        raise ValueError('不支持此生产报表。')
    kind = CATALOG[method][2]
    target, stamp = args.get('target',''), args.get('timestamp','')
    if not isinstance(target,str) or not isinstance(stamp,str):
        raise ValueError(HELP)
    target = target.strip()
    if kind=='time':
        if re.fullmatch(r'\d{10}',stamp):
            stamp += '000'
        elif not re.fullmatch(r'\d{13}',stamp):
            try:
                dt = datetime.strptime(stamp,'%Y-%m-%d %H:%M:%S')
                stamp = str(int(dt.replace(tzinfo=timezone(timedelta(hours=8))).timestamp()*1000))
            except (ValueError,OSError,OverflowError):
                raise ValueError('请提供北京时间，例如 H220 任务追溯 2026-12-24 08:00:00。') from None
    elif stamp:
        raise ValueError(HELP)
    patterns = dict(block=r'[A-Za-z0-9_-]{1,16}', device=r'[A-Za-z0-9_-]{1,32}',
                    optional=r'[A-Za-z0-9_-]{0,32}', time=r'[A-Za-z0-9_-]{1,32}',
                    tid=r'[A-Za-z0-9_-]{1,64}', ship=r'[\w .-]{1,64}')
    if not re.fullmatch(patterns.get(kind,''),target):
        raise ValueError('请按示例填写查询条件，如“'+CATALOG[method][1]+'”。')
    return dict(method=method,target=target if kind=='tid' else target.upper(),timestamp=stamp)


def command(prompt, monitor):
    """Common production questions work locally even with no model configured."""
    if monitor is None:
        return None
    raw = prompt.strip().rstrip('。？！!?')
    t = re.sub(r'\s+', '', raw).upper()
    if re.search(r'导入|上传|回放|日志|模拟|演示|数据集|EXCEL|CSV',t):
        return None
    if re.fullmatch(r'(?:查看|打开|显示)?(?:生产|IECS|港区)报表(?:菜单|目录|列表|有哪些)?',t):
        return {'help':True}
    if re.search(r'全年计划|年度计划|年计划完成|年度累计',t):
        return dict(method='getAnalysisOperationYearPlanComMessage')
    if re.search(r'昼夜.*效率|日夜.*效率|白夜班.*效率|作业效率(?:统计|报表|情况|分析)',t):
        return dict(method='getOperationDayNightMessage')
    if '电子围栏' in t and not re.search(r'修改|设置|删除|新增|关闭|启用',t):
        return dict(method='getEFence')
    if re.search(r'(?:人员|工人|员工)(?:定位|位置)?(?:统计|报表|定位质量|分析)',t):
        return dict(method='getWorker')
    match = re.search(r'(船舶结构|船图|船贝结构)(?:统计|查询|报表|分析|明细)?[：:\s]*([\w .-]*)$',raw)
    if match:
        code = match[2].strip()
        if not code:
            before = re.search(r'([A-Za-z0-9][A-Za-z0-9_. -]*)\s*的?$',raw[:match.start()])
            code = before[1].strip() if before else ''
        return dict(method='selectShipPictureDTOByVslCnName' if match[1]=='船图' else 'getVESSELStructure',target=code)
    if re.search(r'在泊船舶|船舶(?:动态|统计|报表|清单|分析|列表)',t):
        return dict(method='getVESSEL')
    if re.search(r'库存|存箱|在场箱|堆场.*(?:箱量|统计|报表|分析)',t):
        block = re.search(r'(?<![A-Z0-9])([A-Z0-9]{2})(?![A-Z0-9/])',t)
        if block or '报表' in t:
            return dict(method='getCNTR',target=block[1] if block else '')
    device = re.search(r'H\d{3,5}(?!\d)',t)
    key = device[0] if device else ''
    if re.search(r'任务追溯|查询任务ID|按时间查任务',t):
        stamp = re.search(r'\d{4}-\d\d-\d\d[ T]\d\d:\d\d:\d\d|\d{10,13}',raw)
        return dict(method='getTaskID',target=key,timestamp=stamp[0].replace('T',' ') if stamp else '')
    status = re.search(r'(?:任务完成状态|任务状态|任务是否完成|任务ID|任务编号)[：:\s]*([A-Za-z0-9_-]+)',raw,re.I)
    if status and ('完成' in t or '状态' in t):
        return dict(method='getTaskStatus',target=status[1])
    if '任务' not in t or not re.search(r'统计|报表|分析|分布|汇总|明细|占比|任务量|任务列表|任务情况',t):
        return None
    if re.search(r'岸桥|桥吊|STS|QC',t):
        kind = 'QC'
    elif re.search(r'RTG|场桥|轮胎吊',t):
        kind = 'RTG'
    elif re.search(r'集卡|车辆|ITK|AIV',t):
        kind = 'vehicle'
    else:
        model = next((r.get('model') for r in getattr(monitor,'rows',{}).values()
                      if key and r.get('name')==key),None)
        kind = 'vehicle' if model in ('ITK','AIV') else model
    choices = {'QC':('getQuayCraneTask','getAllQuayCraneTask'),
               'RTG':('getRTGTask','getAllRTGTask'),'vehicle':('getVTask','getAllVTask')}
    if kind in choices:
        all_tasks = not key or any(word in t for word in ('所有','全部','汇总'))
        return dict(method=choices[kind][int(all_tasks)],target=key)


_report_lock = threading.Lock()


def request(monitor, args):
    # The production collector has a single request/result mailbox for all administrators.
    if not _report_lock.acquire(blocking=False):
        raise ValueError('正在生成另一份生产报表，请稍后再查。')
    try:
        return _request(monitor, args)
    finally:
        _report_lock.release()


def _request(monitor, args):
    job = validate(args)
    folder = getattr(monitor,'report_folder',None)
    if not folder:
        raise ValueError('生产报表尚未就绪，请确认采集端已启用 IECS 查询并加载新版。')
    ident = uuid4().hex
    path = folder/'agent-report-request.json'
    result = folder/'agent-report-result.json'
    tmp = path.with_suffix('.tmp')
    try:
        tmp.write_text(json.dumps(dict(job,id=ident,created=time.time())),encoding='utf8')
        tmp.replace(path)
        deadline = time.monotonic()+28
        while time.monotonic()<deadline:
            if (folder/'stop').exists() or getattr(monitor,'report_folder',None)!=folder:
                raise ValueError('生产会话已中断，未取得报表。')
            if result.is_file():
                response = json.loads(result.read_bytes())
                if response.get('id')==ident:
                    result.unlink(missing_ok=True)
                    if response.get('error'):
                        raise ValueError(response['error'])
                    return response
            time.sleep(.12)
        raise ValueError('生产报表查询超时，请稍后重试。')
    except (OSError,json.JSONDecodeError):
        raise ValueError('生产报表通道暂不可用。') from None
    finally:
        try:
            if path.is_file() and json.loads(path.read_bytes()).get('id')==ident:
                path.unlink(missing_ok=True)
        except (OSError,ValueError):
            pass
