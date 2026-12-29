"""Read-only, local production container lookups. Camera changes belong to the caller."""
from datetime import datetime, timedelta, timezone
import http.client
import re
import time
import unicodedata


_BOX = r'[A-Z]{4}[0-9]{7}'
_SLOT = r'[A-Z0-9]{2}(?:0[1-9]|[1-9][0-9])[1-6][1-9]'
_ADDRESS = re.compile(r'(?<![A-Z0-9])([A-Z0-9]{2})(?:号)?(?:堆场|堆区|堆|区)'
                      r'第?([0-9]{1,2})贝第?0?([1-6])排第?0?([1-9])层')
_BOX_HINT = '请提供完整箱号（4 位英文字母和 7 位数字），例如 TCKU7341695。'
_SLOT_HINT = '请提供六位场位，例如 120733（12 堆 07 贝 3 排 3 层）。'
_CLOCK = timezone(timedelta(hours=8))
_MAX_AGE_MS = 240_000  # Two normal 120 s inventory cycles, then ask IECS again.


def _normal(value):
    return re.sub(r'[\s‐‑–—－-]', '', unicodedata.normalize('NFKC', value).upper())


def command(prompt, previous=''):
    """Recognise location requests before device/report routing, including follow-ups."""
    text = _normal(prompt)
    if re.search(r'上传|导入|模拟|演示|回放|报表|统计|分析|清单|批量|任务|指令|调度|移箱|移动设备|'
                 r'修改|删除|设置|吊起|起吊|挪动|搬运|装船|卸船|EXCEL|CSV|车牌|集卡|工号|场桥|岸桥|'
                 r'船舶|船名|船图|设备|驾驶员|持箱人|箱量|(?<![A-Z0-9])H[0-9]{3,5}(?![A-Z0-9])', text):
        return None
    focus = not re.search(r'不(?:要|用|必|需|需要)?(?:切|定位|聚焦|跳转|移动|调整|动|转动|改变)|'
                          r'别(?:切|定位|聚焦|动|跳)|(?:仅|只)(?:查|问|告诉|回答|显示|返回|看)', text)
    intent = re.search(r'在哪|位置|哪里|哪[个一]?[堆贝排层]|什么箱|哪个箱|什么地方|有箱|在场吗|在堆场吗|在港吗|'
                       r'找|查|定位|聚焦|跳转|切到|切换|看看|看一下|显示|打开|信息|详情|放大|带我', text)
    boxes = re.findall(rf'(?<![A-Z0-9]){_BOX}(?![A-Z0-9])',text)
    slots = re.findall(rf'(?<![A-Z0-9]){_SLOT}(?![A-Z0-9])',text)
    if not boxes and re.search(r'箱号(?:为|是)?[:：]?[A-Z0-9]',text) and not re.search(r'堆|场位|箱位',text):
        return dict(error=_BOX_HINT,focus=False)
    if slots and not re.search(r'箱|堆|场位',text):
        # A short vehicle plate or ship code may also end in two letters and four digits.
        slots = [s for s in slots if s[0].isdigit()]
    for block,bay,row,tier in _ADDRESS.findall(text):
        slots.append(block+bay.zfill(2)+row+tier)
    if boxes or slots:
        if not intent and not re.fullmatch(r'(?:箱号|集装箱|箱位|场位|堆位)?[:：]?[A-Z0-9]+[?。!]*',text) and not _ADDRESS.fullmatch(text):
            return None
        if len(set(boxes+slots))>1:
            return dict(error='请一次查询一个箱号或场位，以免定位到错误的箱子。',focus=False)
        if boxes:
            return dict(box=boxes[0],focus=focus)
        if not re.fullmatch(_SLOT,slots[0]):
            return dict(error=_SLOT_HINT,focus=False)
        return dict(slot=slots[0],focus=focus)
    if intent and (re.search(r'(?:刚才|刚刚|上次|上一个|这个|那个|该).{0,5}(?:箱子|集装箱|箱号|箱)',text)
                   or re.fullmatch(r'(?:请|帮我|再)*(?:聚焦|定位|切换|跳转|找到)到?它[吧吗?。!]*',text)):
        if re.search(r'[A-Z0-9]',text):
            return dict(error=_BOX_HINT,focus=False)
        if previous and re.fullmatch(_BOX,previous):
            return dict(box=previous,focus=focus)
        return dict(error='还没有可引用的箱号。'+_BOX_HINT,focus=False)
    if re.search(r'场位|箱位|堆位|[0-9]贝[0-9]+排',text) and intent:
        return dict(error=_SLOT_HINT,focus=False)
    if (re.search(r'箱号|集装箱号',text) or
            (intent and re.search(r'箱子|集装箱|(?<![A-Z0-9])[A-Z]{4}[0-9]{4,}',text))):
        return dict(error=_BOX_HINT,focus=False)
    return None


def _reply(text,box='',slot='',focus=False):
    return dict(text=text,box=box,slot=slot,focus=focus)


def _status(monitor):
    if getattr(getattr(monitor,'replay',None),'active',None):
        return '正在回放任务，请退出回放后再查询在场箱。'
    if monitor is None or getattr(monitor,'link','')!='subscribed':
        return '生产监视未连接，暂时无法确认当前箱位。'
    return ''


def _stock(monitor,slot):
    """Read only the matched inventory generation. Never touch USD from a worker."""
    if not monitor.stacks:
        return ''
    block=slot[:2]
    yard=monitor.stacks.yards.get(block)
    summary=monitor.yards.get(block,{})
    stamp=summary.get('updated')
    if (not yard or not yard.synced or summary.get('failed') or summary.get('stale')
            or not stamp or not 0<=time.time()*1000-stamp<=_MAX_AGE_MS
            or monitor.layouts.get(block,{}).get('updated')!=stamp):
        return ''
    code=int(slot[2:])
    item=yard.boxes.get(code)
    if not item or not item.real or code in yard.hidden or not re.fullmatch(_BOX,item.number or ''):
        return ''
    return item.number


def _timestamp(value):
    text=str(value or '').strip()
    if text.isdecimal() and len(text) in (10,13):
        return int(text)/(1000 if len(text)==13 else 1)
    try:
        dt=datetime.fromisoformat(text.replace('/','-'))
        return (dt if dt.tzinfo else dt.replace(tzinfo=_CLOCK)).timestamp()
    except (ValueError,OverflowError,OSError):
        return None


def _ledger(result,box,slot):
    """An older visit must not replace a newer, incomplete or conflicting record."""
    rows=result['rows']
    if result.get('partial') or result.get('total',len(rows))!=len(rows):
        return _reply('在场记录不完整，无法确认唯一箱位，暂不定位。')
    if not rows:
        return _reply(f'IECS 在场箱台账未查到 {box or slot} 的记录。')
    matches=[]
    for row in rows:
        number=str(row.get('iycCntrno') or '').strip().upper()
        address=str(row.get('iycYlocation') or '').strip().upper()
        if (box and number!=box) or (slot and address!=slot):
            return _reply('IECS 返回记录与查询条件不一致，暂不定位。')
        matches.append((_timestamp(row.get('iycLstupddt')),number,address))
    if all(t is not None for t,_,_ in matches):
        last=max(t for t,_,_ in matches)
        matches=[m for m in matches if m[0]==last]
    choices={(n,s) for _,n,s in matches}
    if len(choices)!=1:
        return _reply(f'{box or slot} 对应多条不同的在场记录，无法确认唯一箱位，暂不定位。')
    number,address=choices.pop()
    if not re.fullmatch(_SLOT,address) or not re.fullmatch(_BOX,number):
        return _reply(f'{box or slot} 的最新记录缺少有效箱号或场位，暂不定位。')
    return _reply('',number,address)


def resolve(monitor,command):
    """Run on the Agent worker. The caller must recheck the scene before moving."""
    if command.get('error'):
        return _reply(command['error'])
    box=_normal(command.get('box') or '')
    slot=_normal(command.get('slot') or '')
    if bool(box)==bool(slot):
        return _reply('请提供一个完整箱号或六位场位。')
    if box and not re.fullmatch(_BOX,box):
        return _reply(_BOX_HINT)
    if slot and not re.fullmatch(_SLOT,slot):
        return _reply(_SLOT_HINT)
    if reason:=_status(monitor):
        return _reply(reason)
    from port_hdt import query_args, read_report, yard_lookup
    if box and monitor.stacks:
        if any(item.number==box for item in tuple(getattr(monitor.stacks,'held',()))):
            return _reply(f'{box} 正在吊运，暂不定位到原箱位。',box)
        hits=yard_lookup(monitor,{'box':box})
        if hits['total']>1:
            return _reply(f'{box} 在同步库存中对应多个场位，暂不定位。')
        if hits['rows']:
            candidate=hits['rows'][0]['slot']
            if re.fullmatch(_SLOT,candidate) and _stock(monitor,candidate)==box:
                slot=candidate
    elif slot:
        box=_stock(monitor,slot)

    source='同步库存'
    if not (box and slot):
        if not getattr(monitor,'report_folder',None):
            return _reply('未在有效的同步库存中找到匹配记录，IECS 台账暂不可用。')
        try:
            response=read_report(*query_args(dict(hdt='box',box=box or slot)))
        except (OSError,http.client.HTTPException,ValueError,RuntimeError,OverflowError):
            return _reply('IECS 在场箱查询暂不可用，请稍后重试。')
        if reason:=_status(monitor):
            return _reply(reason)
        match=_ledger(response,box,slot)
        if match['text']:
            return match
        box,slot=match['box'],match['slot']
        source='IECS 台账'

    text=f'{source}显示，{box} 在 {slot[:2]} 堆 {slot[2:4]} 贝 {slot[4]} 排 {slot[5]} 层（{slot}）。'
    current=_stock(monitor,slot)
    if current and current!=box:
        return _reply(text+'场景箱号与台账不一致，暂不聚焦。',box)
    if not current:
        return _reply(text+'场景箱位待同步，暂不聚焦。',box,slot)
    return _reply(text,box,slot,command.get('focus',True) is True)
