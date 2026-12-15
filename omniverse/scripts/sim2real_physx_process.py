"""Shared launcher for the isolated local Sim2Real PhysX process."""

import json
import math
import os
import subprocess
import tempfile
import threading
from pathlib import Path


SCRIPT = Path(__file__).with_name('sim2real_physx_worker.py')
WORK_ROOT = SCRIPT.parents[2] / '.cache/sim2real-physx'
TIMEOUT_SECONDS = 120
ACTIVE_JOB = threading.Lock()


class Sim2RealError(Exception):
    def __init__(self, message, status):
        super().__init__(message)
        self.status = status


def isaac_root():
    return Path(os.environ.get('SMARTPORT_ISAAC_SIM_ROOT', 'D:/isaacsim')).resolve()


def launcher_path(install):
    return install / 'kit/python/kit.exe'


def available(install):
    return launcher_path(install).is_file() and SCRIPT.is_file()


def solve(install, payload):
    if not ACTIVE_JOB.acquire(blocking=False):
        raise Sim2RealError('PhysX 正在计算其他工况，请稍后再试。', 409)
    try:
        WORK_ROOT.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix='run-', dir=WORK_ROOT) as temporary:
            work = Path(temporary)
            input_path = work / 'parameters.json'
            output_path = work / 'trajectory.json'
            input_path.write_text(json.dumps(payload, allow_nan=False), encoding='utf-8')
            environment = dict(os.environ, PYTHONPATH=str(install / 'site'), CARB_APP_PATH=str(install / 'kit'),
                               ISAAC_PATH=str(install), EXP_PATH=str(install / 'apps'), PYTHONNOUSERSITE='1')
            environment.pop('PYTHONHOME', None)
            with (work / 'isaac.log').open('wb') as log:
                result = subprocess.run(
                    [str(launcher_path(install)), str(SCRIPT), '--input', str(input_path), '--output', str(output_path)],
                    cwd=install, env=environment, stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT,
                    timeout=TIMEOUT_SECONDS, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0),
                )
            if result.returncode != 0 or not output_path.is_file():
                log_tail = (work / 'isaac.log').read_bytes()[-4000:].decode('utf-8', 'replace')
                print(f'[Sim2Real PhysX] Worker exited with {result.returncode}\n{log_tail}', flush=True)
                raise Sim2RealError('PhysX 解算失败，请查看应用控制台。', 502)
            data = json.loads(output_path.read_bytes())
            expected = [(data, payload.get('antiSway', False))]
            if payload.get('compare') and isinstance(data, dict):
                expected.append((data.get('controlled'), True))
            for take, enabled in expected:
                frames = take.get('frames', []) if isinstance(take, dict) else []
                if (not isinstance(frames, list) or len(frames) < 2 or take.get('engine') != 'PhysX'
                        or take.get('antiSway') is not enabled
                        or not isinstance(frames[-1], dict) or not frames[-1].get('complete')
                        or not math.isfinite(frames[-1].get('time', math.nan))):
                    raise Sim2RealError('PhysX 未返回完整的抓放箱轨迹。', 502)
            json.dumps(data, allow_nan=False)
            return data
    except subprocess.TimeoutExpired as error:
        raise Sim2RealError('PhysX 解算超时，请稍后再试。', 504) from error
    except (OSError, ValueError, TypeError) as error:
        print(f'[Sim2Real PhysX] {type(error).__name__}: {error}', flush=True)
        raise Sim2RealError('本机 PhysX 运行环境暂不可用。', 503) from error
    finally:
        ACTIVE_JOB.release()
