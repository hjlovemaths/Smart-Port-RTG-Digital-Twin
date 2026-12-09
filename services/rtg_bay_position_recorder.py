"""Record RTG_220 gantry encoder readings and reported bays from local TwinState."""

import argparse
import csv
from datetime import datetime, timezone
import json
import logging
import math
from pathlib import Path
import socket
import time


DEFAULT_OUTPUT = Path(__file__).resolve().parents[1] / '.cache/rtg220-calibration/gantry_bays.csv'
AREAS = {'2C', '3C', '4C'}
MAX_AGE = 3.0
REPEAT_SECONDS = 5.0


def read_frames(port):
    while True:
        try:
            with socket.create_connection(('127.0.0.1', port), timeout=5.) as connection:
                logging.info('Connected to local TwinState on port %s', port)
                with connection.makefile('rb') as stream:
                    for line in stream:
                        try:
                            yield json.loads(line)
                        except (ValueError, UnicodeError):
                            continue
                logging.info('TwinState disconnected')
        except OSError as error:
            logging.warning('Waiting for local TwinState: %s', error)
        time.sleep(2.)


def finite(value):
    return type(value) in (int, float) and math.isfinite(value)


def sample(frame, now):
    if not isinstance(frame, dict) or frame.get('rtgName') != 'RTG_220':
        return None
    pose = frame.get('pose')
    if not isinstance(pose, dict) or pose.get('plcStale') is not False:
        return None
    yard = str(pose.get('currentField') or '').strip().upper()
    bay = pose.get('currentBay')
    age = pose.get('plcAgeSeconds')
    elec, engine = pose.get('bigcarElecDistance'), pose.get('bigcarEngineDistance')
    if yard not in AREAS or type(bay) is not int or bay <= 0 or not finite(elec):
        return None
    if not finite(age) or not 0 <= age <= MAX_AGE:
        return None
    stamp = frame.get('timestampUtc')
    try:
        published = datetime.fromisoformat(str(stamp).replace('Z', '+00:00'))
    except ValueError:
        return None
    if published.tzinfo is None or abs((now - published).total_seconds()) > MAX_AGE:
        return None
    return stamp, yard, f'{bay:03d}', elec, engine if finite(engine) else None, age


def record(output, port):
    output.parent.mkdir(parents=True, exist_ok=True)
    with output.open('a', encoding='utf-8', newline='', buffering=1) as handle:
        writer = csv.writer(handle)
        if handle.tell() == 0:
            writer.writerow(('timestamp_utc', 'yard', 'bay', 'gantry_elec_m', 'gantry_engine_m', 'plc_age_s'))
        logging.info('Recording RTG_220 at %s', output)
        previous = None
        last_write = 0.0
        for frame in read_frames(port):
            entry = sample(frame, datetime.now(timezone.utc))
            if entry is None:
                previous = None
                continue
            position = entry[1:5]
            at = time.monotonic()
            if position != previous or at - last_write >= REPEAT_SECONDS:
                writer.writerow(entry)
                previous, last_write = position, at


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--port', type=int, default=48700, help='Local TwinState port')
    parser.add_argument('--output', type=Path, default=DEFAULT_OUTPUT, help='Append samples to this CSV')
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format='%(asctime)s %(levelname)s %(message)s')
    try:
        record(args.output, args.port)
    except KeyboardInterrupt:
        pass


if __name__ == '__main__':
    main()
