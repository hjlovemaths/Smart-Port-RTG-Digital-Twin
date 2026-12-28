"""Opt-in renderer acceptance test. Never write raw position feeds or credentials."""
import asyncio
import json
import math
import statistics
import time
import traceback

from port_mqtt_view import OVERVIEW
from port_roam_route import Pose


class _Takeover(Exception):
    pass


async def capture_roaming(view,folder,app,capture):
    marker = folder/'test-roam'
    if not marker.is_file():
        return
    marker.unlink()
    out = folder/'roam-check'
    out.mkdir(exist_ok=True)
    results = []
    owner = {}
    roam = view.roam
    lease = None
    followed = ''
    viewport = view.viewport
    initial_camera = str(viewport.camera_path)
    status = out/'summary.json'

    def report(step):
        tmp = status.with_suffix('.tmp')
        tmp.write_text(json.dumps(dict(step=step,checks=results),indent=2),encoding='utf8')
        tmp.replace(status)

    def check():
        if view.pending or view.focus!=followed or (roam.owner is not None and roam.owner is not owner):
            raise _Takeover()
        if lease and (roam.owner is not owner or str(viewport.camera_path)!=roam.path):
            raise _Takeover()

    async def command(op, **extra):
        nonlocal lease
        check()
        data = dict(action='roam',op=op,**extra)
        if op not in ('enter','goto'):
            data['lease'] = lease
        state = await roam.submit(data,owner)
        lease = state.get('lease')
        if not lease and op not in ('home','exit'):
            raise _Takeover()

    async def sample(name,seconds,*,motion=None,photo=True):
        report(name)
        start = last = time.perf_counter()
        next_message = start
        next_sample = start+.5
        intervals, fps = [], []
        while last-start < seconds:
            check()
            if lease and last >= next_message:
                if motion:
                    await command('input',**motion)
                else:
                    await command('state')
                next_message = last+(.12 if motion else 1.)
                # submit resolves on the Kit update, which can itself be
                # the next frame. Do not count that await as another frame.
            else:
                await app.next_update_async()
            now = time.perf_counter()
            if now-last > .001:
                intervals.append((now-last)*1000.)
            last = now
            if now >= next_sample:
                fps.append(float(viewport.fps))
                next_sample = now+.5
        check()
        camera = Pose.read(view.stage,str(viewport.camera_path))
        results.append(dict(view=name,seconds=round(last-start,2),objects=len(view.rows),
                            frames=len(intervals),kit_fps=round(statistics.median(fps),1) if fps else None,
                            p95_ms=round(sorted(intervals)[math.ceil(len(intervals)*.95)-1],1),
                            over_50ms=sum(dt>50. for dt in intervals),
                            height_m=round(camera.eye[2],2),blocked=roam.blocked))
        report(name)
        if photo:
            await capture(viewport,str(out/(name+'.png'))).wait_for_result()
            check()

    try:
        report('loading')
        await asyncio.sleep(12)
        check()
        if str(viewport.camera_path)!=OVERVIEW:
            if str(viewport.camera_path) != initial_camera:
                raise _Takeover()
            viewport.camera_path = OVERVIEW
        await sample('overview',7.)
        await command('goto',yard_id='4C')
        await sample('crossing',4.)
        await sample('arrival',5.,photo=False)
        await sample('yard',5.)
        await command('enter',mode='walk')
        # Look down the surveyed aisle, then walk along it.
        yard = roam.surface.layer.stacks.yards.get('4C')
        if yard:
            from port_roam_route import turn
            await command('input',yaw=turn(roam.pose.yaw,90.-yard.yaw))
            await asyncio.sleep(.4)
        await sample('walk',5.,motion=dict(forward=1,speed=1.))
        await command('stop')
        await command('enter',mode='fly')
        await sample('ascent',3.,motion=dict(up=1,speed=1.5))
        await command('stop')
        await command('home')
        await command('enter',mode='tour')
        await sample('tour',13.)
        await sample('tour-dwell',3.)
        key = next((k for k,r in view.rows.items() if r['model']=='ITK' and not r.get('pin')
                    and not r.get('offSurface') and r.get('good')),None)
        if key and view.select(key):
            followed = key
            await app.next_update_async()
            if view.focus != key or roam.mode:
                raise _Takeover()
            lease = None
            await sample('truck-settle',2.,photo=False)
            await sample('truck',7.)
            check()
            view.select('overview')
        else:
            await command('home')
        report('done')
    except _Takeover:
        report('interrupted')
    except Exception:
        traceback.print_exc()
        report('failed')
    finally:
        if not roam.closed and roam.owner is owner and str(viewport.camera_path)==roam.path and not view.pending:
            await roam.submit(dict(action='roam',op='home',lease=roam.lease),owner)
