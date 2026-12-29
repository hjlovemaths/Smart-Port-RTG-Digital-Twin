"""Prefetch the collector's atomic state.json snapshots without touching Kit or USD."""
from collections import deque
import json
import math
from threading import Event, Thread
import time


class SnapshotReader:
    """Single producer, single Kit consumer. A slow frame only sees the latest fix."""

    def __init__(self, folder):
        self._state = folder/'state.json'
        self._stop = folder/'stop'
        self._closed = Event()
        self._paused = Event()
        self._generation = 0
        self._pending = deque(maxlen=1)
        self._version = None
        self._current = {}
        self._last_apply = None
        self._failure = None
        self._worker = Thread(target=self._run, name='port-mqtt-snapshot', daemon=True)

    def start(self):
        self._worker.start()

    def close(self):
        # Do not join a potentially blocked disk read on Kit's update thread.
        self._closed.set()

    def pause(self):
        """Stop decoding device snapshots. Continue watching the session stop file."""
        self._paused.set()
        self._generation += 1
        self._pending.clear()
        self._current = {}

    def resume(self):
        # Even if the file has not changed, check its original timestamp anew.
        self._version = None
        # Give the worker a chance to publish the newest snapshot before
        # treating a still-empty queue as a real scene with no devices.
        self._last_apply = time.perf_counter()
        self._paused.clear()

    @property
    def stopped(self):
        return self._closed.is_set()

    def _stamp(self):
        stat = self._state.stat()
        return stat.st_mtime_ns, stat.st_size, stat.st_ino

    def _read(self):
        generation = self._generation
        if self._paused.is_set():
            return
        start = time.perf_counter()
        stamp = self._stamp()
        if stamp == self._version:
            return
        data = json.loads(self._state.read_bytes())
        # The collector can replace the file between stat and open. Retry on
        # the next poll instead of marking a newer fix with the old stamp.
        if self._stamp() != stamp or self.stopped or generation != self._generation:
            return
        if (not isinstance(data, dict) or type(data.get('updated')) not in (float, int)
                or not math.isfinite(data['updated']) or not isinstance(data.get('devices'), list)
                or not all(isinstance(row, dict) for row in data['devices'])):
            return
        self._version = stamp
        self._pending.append((data, (time.perf_counter()-start)*1000, generation))

    def _run(self):
        try:
            while not self.stopped:
                try:
                    if self._stop.exists():
                        self.close()
                        return
                    self._read()
                except (OSError, ValueError, RecursionError, OverflowError):
                    # A missing or malformed file must not refresh the last fix.
                    pass
                self._closed.wait(.05)
        except Exception as exc:
            # Surface unexpected worker faults through follow()'s error report.
            self._failure = exc

    def poll(self, clock, now, has_rows):
        """Consume once, using Kit's clocks for the retry interval and original expiry."""
        if self._failure is not None:
            raise self._failure
        if self.stopped or self._paused.is_set():
            return None
        try:
            data, read_ms, generation = self._pending.popleft()
            if generation != self._generation:
                self._version = None
                return None
            self._current = data
        except IndexError:
            # Re-evaluate PLC ages even when the collector stops replacing the
            # file. Clear stale objects immediately, including between retries.
            fresh = now-self._current.get('updated', 0) < 8
            if (self._last_apply is not None and clock-self._last_apply < .5
                    and (fresh or not has_rows)):
                return None
            read_ms = 0.
        self._last_apply = clock
        return self._current, now-self._current.get('updated', 0) < 8, read_ms
