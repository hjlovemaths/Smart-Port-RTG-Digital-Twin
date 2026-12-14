"""Queueable handoff stops on Waigaoqiao's six measured quay lanes."""

from collections import Counter, defaultdict
import math

from pxr import Gf

from build_waigaoqiao_ground import east_north, quay_coordinates
from waigaoqiao_iecs_routes import QUAY_MARKINGS
from waigaoqiao_iecs_traffic import BODY_HALF_LENGTH
from waigaoqiao_iecs_vehicles import quay_heading


# Numbering starts at the water. The lanes nearest the median remain open to
# through traffic. All six lanes run west along the quay.
WORK_LANES = (1, 2, 5, 6)
THROUGH_LANES = (3, 4)


class EdgeQuayLanes:
    def __init__(self, scene):
        self.scene = scene
        self.stops_by_crane = defaultdict(dict)
        self.assigned = {}

    def prepare(self):
        scene = self.scene
        markings = scene.stage.GetPrimAtPath(QUAY_MARKINGS)
        centers = markings.GetAttribute('smartPort:laneCenters').Get()
        edges = markings.GetAttribute('smartPort:laneEdges').Get()
        segments = markings.GetAttribute('smartPort:paintedSpans').Get()
        if len(centers) != 6 or len(edges) != 4:
            raise ValueError('岸桥作业需要完整的六车道和中央分隔线')
        yaw = quay_heading(scene.stage)
        seat = scene.trucks.short_slot_forward('front')
        decks = {}
        for key, (crane, _) in scene.cranes.items():
            along, _ = quay_coordinates(crane.body_origin[:2])
            # Align every lane's truck seat with a supported ship bay before
            # computing routes. The crane can then transfer by trolley only.
            reference = scene.quay_handoffs._axis_reference(crane)
            berth, _, _ = yield from scene.quay_handoffs._berth(crane, False, set(), decks, reference, None)
            for lane in WORK_LANES:
                # Keep the entire stopped vehicle clear of each feeder junction.
                spans = segments
                margins = BODY_HALF_LENGTH + 2.
                stations = sorted((max(lo + margins, min(hi - margins, along))
                                   for lo, hi in spans if hi - lo >= 2 * margins),
                                  key=lambda value: abs(value - along))
                position = stations[0] if stations else along
                if abs(position - along) > 10.:
                    continue
                across = centers[lane - 1]
                x, y = east_north((position, across))
                ground = scene.roads.pavement.height(x, y)
                if ground is None:
                    continue
                seat_point = Gf.Vec3d(x + math.cos(yaw) * seat, y + math.sin(yaw) * seat, 0.)
                delta = Gf.Dot(berth - seat_point, crane.gantry)
                x += crane.gantry[0] * delta
                y += crane.gantry[1] * delta
                adjusted, _ = quay_coordinates((x, y))
                if not any(lo + margins <= adjusted <= hi - margins for lo, hi in spans):
                    continue
                ground = scene.roads.pavement.height(x, y)
                if ground is None:
                    continue
                pose = x, y, ground, yaw
                if scene.roads.clearance and scene.roads.clearance.first_obstacle(x, y, yaw):
                    continue
                roof = Gf.Vec3d(x + math.cos(yaw) * seat, y + math.sin(yaw) * seat,
                               ground + scene.trucks.deck_height + 2.591)
                try:
                    scene.quay_handoffs._target_axes(crane, roof)
                except ValueError:
                    continue
                carriageway = tuple(edges[2:]) if lane <= 3 else tuple(edges[:2])
                scene.roads.register_quay_dock(pose, carriageway)
                if not scene.roads.can_connect(pose):
                    continue
                station = f'{key}@{lane}'
                scene.stops[station] = pose
                self.stops_by_crane[key][lane] = station
                yield
            if not self.stops_by_crane[key]:
                raise ValueError(f'{key} 没有安全可达的岸桥装卸车道')
            scene.stops[key] = scene.stops[next(iter(self.stops_by_crane[key].values()))]

    def station(self, order_id, device):
        selected = self.assigned.get(order_id)
        return selected[2] if selected and selected[0] == device else device

    def dock(self, order):
        return self.scene.stops[self.station(order['id'], order['qc'])]

    def numbers(self):
        return {order: selected[1] for order, selected in self.assigned.items()}

    def assign(self, batch, stage_stops):
        self.assigned.clear()
        loads = Counter()
        scene = self.scene
        for order in batch['orders']:
            crane = order.get('qc')
            if not crane:
                continue
            candidates = self.stops_by_crane[crane]
            selected, failure = None, None
            for lane, stop in sorted(candidates.items(), key=lambda item: (loads[item[0]], item[0])):
                routes = []
                for step in order['steps']:
                    if step['device'] != order['vehicle']:
                        continue
                    src, dst = step['source_device'], step['target_device']
                    if src == crane or dst == crane:
                        routes.append((stop if src == crane else scene.order_station(order['id'], src),
                                       stop if dst == crane else scene.order_station(order['id'], dst)))
                try:
                    for source, target in routes:
                        scene.prepare_leg(source, target)
                        yield
                except ValueError as exc:
                    failure = exc
                    continue
                selected = crane, lane, stop
                # A staging failure does not force an otherwise valid dock
                # off its assigned lane; this order can approach directly.
                for stage_stop in stage_stops.get(order['id'], ()):
                    try:
                        scene.prepare_leg(stage_stop, stop)
                    except ValueError:
                        continue
                    yield
                break
            if selected is None:
                raise ValueError(f'{crane} 的岸桥装卸车道无法完成调车：{failure}')
            self.assigned[order['id']] = selected
            loads[selected[1]] += 1
