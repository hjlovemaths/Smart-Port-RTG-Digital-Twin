"""Translate only PID equipment fields. Routing slots and transaction IDs stay stable."""

import re


def display_wait(text, registry):
    if not text or not registry:
        return text
    return re.sub(r'\b(?:AIV|RTG|STS)\d{2}\b',
                  lambda m: wire_name(registry[m[0]]) if m[0] in registry else m[0], text)


FIELDS = ('machNo', 'soaStsId', 'soatgId', 'soaTruckHb', 'vehicleNo', 'qcNo',
          'targetDeviceNo', 'sourceDevice', 'targetDevice')


def wire_name(profile):
    return profile.get('display_name') or profile['registry_number']


def vehicle_kind(profile):
    return {'internal_truck': 'ITK', 'aiv': 'AIV', 'external_truck': 'OTK'}.get(profile.get('vehicle_type'))


def translate(packet, registry, *, incoming=False):
    if not registry:
        return packet
    names = {key: wire_name(value) for key, value in registry.items()}
    if incoming:
        names = {name: key for key, name in names.items()}
        if len(names) != len(registry):
            raise ValueError('设备管理中有重复的接入名称，请设置不同名称')

    def fields(row):
        result = row.copy()
        for field in FIELDS:
            if field in row and isinstance(row[field], str):
                result[field] = names.get(row[field], row[field])
        if not incoming:
            carrier = row.get('soaTruckHb') or row.get('vehicleNo')
            kind = vehicle_kind(registry.get(carrier, {}))
            if kind:
                for field in ('vehicleType', 'soaTruckType'):
                    if field in row:
                        result[field] = kind
        return result

    out = fields(packet)
    if isinstance(packet.get('taskList'), list):
        out['taskList'] = [fields(row) if isinstance(row, dict) else row for row in packet['taskList']]
    key = out.get('machNo') if incoming else packet.get('machNo')
    if vehicle_kind(registry.get(key, {})) == 'ITK':
        if incoming and packet.get('machType') == 'ITK':
            out['machType'] = 'AIV'
        elif not incoming and packet.get('machType') == 'AIV':
            out['machType'] = 'ITK'
    return out
