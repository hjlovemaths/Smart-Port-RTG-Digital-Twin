"""Exercise the private STS camera and image-to-sign path with real Kit frames."""

import asyncio
from pathlib import Path
import sys
import time
import traceback

import omni.kit.app
import omni.usd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'omniverse/scripts'))

from sim2real_cpgs_view import CpgsView  # noqa: E402


async def run():
    app = omni.kit.app.get_app()
    context = omni.usd.get_context()
    output = ROOT / 'tmp/cpgs-smoke'
    output.mkdir(exist_ok=True, parents=True)
    view = None
    ok = False
    try:
        if not context.get_stage():
            await context.new_stage_async()
        original = context.get_stage()
        view = CpgsView()
        failures = []
        exercises = [
            (2, 'Y100', '40', 'auto', 25),
            (1, 'XK100', 'front', 'aligned', 4),
            (5, 'XK100', 'rear', 'guiding', 3),
            (6, 'Y100', 'rear', 'aligned', 4),
            (2, 'Y100', '40', 'fault', 2),
            (1, 'Y100', 'front', 'complete', 3),
        ]
        for i, (lane, truck, slot, mode, duration) in enumerate(exercises):
            name = f'{lane}-{truck}-{slot}-{mode}'
            view.select(lane, truck, slot, mode, i)
            assert view.recognition is None and view.jpeg_frame is None
            prev_frame = view.frames
            deadline = time.monotonic() + 80
            last, prev, seen = -1, None, set()
            while time.monotonic() < deadline:
                await app.next_update_async()
                view.tick()
                assert not view.error, view.error
                if view._origin is None or not view.jpeg_frame:
                    continue
                seconds = time.monotonic() - view._origin
                result = view.recognition
                if not result:
                    continue
                assert prev_frame < result['frame'] <= view.frames
                state = result['state']
                if state != prev or seconds > last + .5:
                    print('CPGS_FRAME', name, round(seconds, 2), result['frame'], state, result['vehicle'],
                          result['longitudinal'], result['lateral'], result['yaw'], flush=True)
                    if state not in seen or int(last) != int(seconds):
                        (output / f'{name}-{state}-{int(seconds)}.jpg').write_bytes(view.jpeg_frame)
                    last, prev = seconds, state
                seen.add(state)
                if state == 'aligned':
                    assert abs(result['longitudinal']) <= 5 and abs(result['yaw']) <= .5
                    assert result['vehicle'] == truck
                if seconds >= duration:
                    break
            else:
                raise TimeoutError(name)
            if mode == 'auto':
                if not {'standby', 'idle', 'guiding', 'aligned', 'complete'} <= seen or 'fault' in seen:
                    failures.append((name, seen))
            elif prev != mode or result['vehicle'] != truck or ('fault' in seen and mode != 'fault'):
                failures.append((name, seen))
            assert original == context.get_stage() and view.stage != original
        assert not failures, failures
        print('CPGS_OK', view.stats(), flush=True)
        ok = True
    except Exception:
        traceback.print_exc()
    finally:
        if view:
            view.close()
        app.post_quit(0 if ok else 1)


asyncio.ensure_future(run())
