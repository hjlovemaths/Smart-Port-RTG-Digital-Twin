"""Admission checks for a new RTX scene. Existing viewers must keep working."""

import ctypes
import logging
import sys
import time

from sim2real_view_cleanup import cleanup_pending, cleanup_stalled


LOGGER = logging.getLogger(__name__)
# New engines allocate their scene database, shaders and render targets over
# several updates. Keep commit headroom even when physical RAM is still free.
# A warm four-camera view alone can consume nearly 3 GiB on top of the
# port. Reserve that much for startup in addition to the running floor.
CRITICAL_COMMIT_BYTES = 3 * 1024**3
MIN_COMMIT_BYTES = CRITICAL_COMMIT_BYTES + 3 * 1024**3
PRESSURE_MESSAGE = '系统可提交内存过低，已停止新开的仿真画面以保护港区服务。请稍后重新连接。'
_next_warning = 0.


class _MemoryStatus(ctypes.Structure):
    _fields_ = [('length', ctypes.c_uint32), ('load', ctypes.c_uint32)] + [
        (name, ctypes.c_uint64) for name in (
            'total_phys', 'available_phys', 'total_page_file', 'available_page_file',
            'total_virtual', 'available_virtual', 'available_extended_virtual',
        )
    ]


def available_commit():
    if sys.platform == 'win32':
        status = _MemoryStatus()
        status.length = ctypes.sizeof(status)
        if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
            return status.available_page_file
    return None


def opening_problem():
    global _next_warning
    if cleanup_pending():
        if cleanup_stalled():
            return '旧视口的 RTX 资源回收超时，已暂停加载新场景。请稍后重试。'
        return '正在回收旧视口的 RTX 资源，请稍后重试。'
    remaining = available_commit()
    if remaining is not None and remaining < MIN_COMMIT_BYTES:
        # The browser retries while memory is low. Limit only the log, never
        # cache the admission decision after the previous scene has drained.
        now = time.monotonic()
        if now >= _next_warning:
            LOGGER.warning('Deferring Sim2Real scene creation with %.2f GiB commit available', remaining / 1024**3)
            _next_warning = now + 30.
        return (f'服务器可提交内存不足 {MIN_COMMIT_BYTES >> 30} GiB（剩余 {remaining >> 20} MiB）。'
                '已暂停加载新场景，请关闭闲置的仿真页面或占用内存较多的程序后重试。')
    _next_warning = 0.
    return ''
