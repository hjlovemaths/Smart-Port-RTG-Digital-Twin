"""Content-addressed, optional cache of already validated road samples."""

from array import array
import hashlib
import json
import math
from pathlib import Path
import sqlite3
import struct
import sys
import zlib


SCHEMA = b'waigaoqiao-road-samples-v1'
MAX_POINTS = 100_000
MAX_BYTES = MAX_POINTS * 4 * 8
CACHE_PATH = Path(__file__).resolve().parents[2] / '.cache' / 'iecs-road-routes-v1.sqlite3'


def _hash_value(digest, value):
    """Hash actual captured USD arrays and transforms, including type and shape."""
    if value is None:
        digest.update(b'N')
    elif isinstance(value, bool):
        digest.update(b'T' if value else b'F')
    elif isinstance(value, (int, float, str)):
        data = json.dumps(value, ensure_ascii=True, allow_nan=False).encode('ascii')
        digest.update(b'S' + struct.pack('<Q', len(data)) + data)
    elif isinstance(value, (tuple, list)):
        digest.update(b'L' + struct.pack('<Q', len(value)))
        for item in value:
            _hash_value(digest, item)
    else:
        data = memoryview(value)
        if not data.contiguous:
            raise TypeError('unsupported non-contiguous route input')
        _hash_value(digest, (data.format, data.shape))
        digest.update(struct.pack('<Q', data.nbytes))
        digest.update(data.cast('B'))


def fingerprint(sources, lanes, dependencies, options):
    """Return None when exact input/version fingerprinting is unavailable."""
    try:
        digest = hashlib.sha256(SCHEMA)
        for path in dependencies:
            data = Path(path).read_bytes()
            _hash_value(digest, data.hex())
        _hash_value(digest, options)
        _hash_value(digest, sources)
        _hash_value(digest, tuple((key, lane.start, lane.end, lane.points, lane.length, lane.turn, lane.road)
                                  for key, lane in sorted(lanes.items())))
        return digest.hexdigest()
    except (ImportError, OSError, TypeError, ValueError, OverflowError):
        return None


def _key(value):
    data = json.dumps(value, ensure_ascii=True, allow_nan=False, separators=(',', ':')).encode('ascii')
    return hashlib.sha256(data).hexdigest()


class RouteCache:
    def __init__(self, scene_hash, path=CACHE_PATH):
        self.scene_hash, self.path = scene_hash, Path(path)
        self.records = {}
        self.pending = {}
        if not scene_hash or not self.path.exists():
            return
        try:
            with sqlite3.connect(f'{self.path.as_uri()}?mode=ro', uri=True, timeout=.1) as db:
                for key, payload, checksum in db.execute(
                        'SELECT route_key, payload, checksum FROM routes WHERE scene_hash=?', (scene_hash,)):
                    if len(payload) <= MAX_BYTES:
                        self.records[key] = payload, checksum
        except (OSError, sqlite3.Error, ValueError, TypeError):
            self.records.clear()

    def get(self, descriptor, start, end):
        try:
            record = self.records.get(_key(descriptor))
            if not record:
                return None
            payload, checksum = record
            if hashlib.sha256(payload).digest() != checksum:
                return None
            inflater = zlib.decompressobj()
            raw = inflater.decompress(payload, MAX_BYTES + 1)
            if not inflater.eof or inflater.unconsumed_tail or len(raw) > MAX_BYTES or len(raw) % 32:
                return None
            values = array('d')
            values.frombytes(raw)
            if sys.byteorder != 'little':
                values.byteswap()
            if len(values) < 8 or not all(map(math.isfinite, values)):
                return None
            samples = tuple(tuple(values[i:i + 4]) for i in range(0, len(values), 4))
            if samples[0] != start or samples[-1] != end:
                return None
            return samples
        except (TypeError, ValueError, zlib.error, OverflowError):
            return None

    def put(self, descriptor, samples):
        if not self.scene_hash or not 1 < len(samples) <= MAX_POINTS:
            return
        try:
            values = array('d', (v for sample in samples for v in sample))
            if len(values) != 4 * len(samples) or not all(map(math.isfinite, values)):
                return
            if sys.byteorder != 'little':
                values.byteswap()
            payload = zlib.compress(values.tobytes(), level=1)
            key = _key(descriptor)
            self.pending[key] = payload, hashlib.sha256(payload).digest()
        except (TypeError, ValueError, OverflowError):
            return

    def flush(self):
        if not self.pending or not self.scene_hash:
            return
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with sqlite3.connect(str(self.path), timeout=.2) as db:
                db.execute('CREATE TABLE IF NOT EXISTS routes (scene_hash TEXT, route_key TEXT, payload BLOB, '
                           'checksum BLOB, PRIMARY KEY (scene_hash, route_key))')
                db.executemany('INSERT OR REPLACE INTO routes VALUES (?, ?, ?, ?)',
                               ((self.scene_hash, key, *value) for key, value in self.pending.items()))
            self.records.update(self.pending)
            self.pending.clear()
        except (OSError, sqlite3.Error):
            # A locked, unavailable or damaged cache never prevents dispatch.
            return
