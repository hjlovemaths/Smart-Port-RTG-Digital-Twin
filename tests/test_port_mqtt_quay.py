"""Exercise Waisi quay poses, queue spacing, and intermediate render frames."""
from pathlib import Path
import sys
import unittest

from services.port_mqtt_bridges import AXIS, QUAY_YAW, local
from services.iecs_collision import overlap, rectangle
from services.port_mqtt_lanes import FleetTracks, footprint, render_vehicles, conflicts
from services.port_mqtt_quay import CENTERS, LAND_WHEEL, SEA_EDGE
from services.port_mqtt_readonly import LaneMap, PROJECT, ROOT, shapefile_features

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'omniverse/scripts'))
from port_mqtt_vehicle_motion import VehicleMotion


def car(u, v, yaw=150.9, name='H406', stamp=1000, model='ITK', hint=''):
    a,b = AXIS
    return dict(kind='vehicle', name=name, model=model, x=u*a-v*b, y=u*b+v*a,
                yaw=yaw, timestamp=stamp, good=True, lane_hint=('',hint),
                info=dict(positionSource='real_data',vehicleSpeed=6.1))


def cross(row):
    return local(row['x'],row['y'])[1]


class QuayTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.lanes = LaneMap(shapefile_features(ROOT/'doc/map/iecs/lane_vector.shp'),PROJECT)

    def setUp(self):
        self.fleet = FleetTracks()

    def render(self, *rows):
        raw = [(r['x'],r['y'],r['yaw']) for r in rows]
        self.fleet.update(rows,self.lanes)
        counts = render_vehicles(rows, self.fleet)
        self.assertEqual(raw,[(r['x'],r['y'],r['yaw']) for r in rows])
        result = [dict(r,**r['display']) for r in rows]
        self.assertEqual(sum('quay' in r for r in result), counts['quay'])
        return result

    def test_h406_seaward_apron_and_land_rail(self):
        a,b = self.render(car(12.2,769.68),car(-255,740.2,name='other',hint='3'))
        self.assertEqual((a['quay'],a['number'],a['source']),('岸桥海侧','1','nearest'))
        self.assertAlmostEqual(a['shift'],5.215,delta=.006)
        self.assertAlmostEqual(local(a['x'],a['y'])[0],12.2)
        self.assertAlmostEqual(cross(a),CENTERS[0])
        self.assertEqual((b['quay'],b['number']),('岸桥陆侧','6'))
        self.assertAlmostEqual(cross(b),CENTERS[5])

    def test_itk_recovers_wrong_cab_sign_only_after_confirmed_forward_travel(self):
        start = self.render(car(-700,750.9))[0]
        for i in (1,1,1,2):
            pose, = self.render(car(-700.+i,750.9,331.7,stamp=1000+i*200))
            self.assertEqual(pose['yaw'],start['yaw'])
        for i in range(3,10):
            pose, = self.render(car(-700.+i,750.9,331.7,stamp=1000+i*200))
            self.assertAlmostEqual(pose['yaw'],360.+QUAY_YAW)
        # A reversing truck still faces the same way when its heading says so.
        for i in range(10,20):
            pose, = self.render(car(-682.-i,750.9,331.7,stamp=1000+i*200))
            self.assertAlmostEqual(pose['yaw'],360.+QUAY_YAW)

    def test_all_models_both_directions_with_wrong_hints(self):
        for model in ('ITK','AIV','OTK'):
            for yaw in (QUAY_YAW+180., QUAY_YAW+360.):
                for i,center in enumerate(CENTERS):
                    self.fleet = FleetTracks()
                    r, = self.render(car(10,center-.9,yaw+4,model=model,hint=str(6-i)))
                    self.assertEqual(r['number'],str(i+1))
                    self.assertAlmostEqual(r['yaw'],yaw)
                    self.assertTrue(all(abs(local(*p)[1]-center)<1.68 for p in footprint(r)))

    def test_no_flip_or_jump_on_noisy_hints_and_lane_change(self):
        first, = self.render(car(100,760.96))
        last = first
        for tick in range(1,31):
            y = 762.85 if tick<6 else min(764.46,762.85+.26*(tick-5))
            r, = self.render(car(100-tick,y,330.9 if tick%2 else 150.9,
                                 stamp=1000+tick*200,hint='6' if tick%2 else '1'))
            self.assertEqual(r['yaw'],first['yaw'])
            self.assertLessEqual(abs(cross(r)-cross(last)),.291)
            if tick<6:
                self.assertEqual(r['number'],'2')
            last = r
        self.assertAlmostEqual(cross(last),CENTERS[0])
        parked, = self.render(car(70,764.46,330.9,stamp=7600,hint='4'))
        self.assertEqual(parked['yaw'],last['yaw'])
        self.assertAlmostEqual(cross(parked),CENTERS[0])

    def test_approach_and_exit_do_not_teleport_from_the_feeder(self):
        for tick in range(28):
            r, = self.render(car(208+tick,734.+min(tick*.25,4.1),333.,stamp=1000+tick*200))
            self.assertNotIn('quay',r)
            self.assertLess(max(local(*p)[1] for p in footprint(r)),LAND_WHEEL)
        for u,v,yaw in ((147,744,101.),(484,749,61.),(-189,730.66,331.),(715,741,151.)):
            self.fleet = FleetTracks()
            r, = self.render(car(u,v,yaw))
            self.assertNotIn('quay',r)
            if v>740:
                self.assertAlmostEqual(r['yaw'],yaw,delta=18.)

    def test_queue_spacing_does_not_push_trailers_outside(self):
        a,b = self.render(car(10,768),car(20,770,331.,name='other',model='OTK'))
        self.assertFalse(list(conflicts([a,b])))
        for r in (a,b):
            self.assertTrue(r.get('spacing'))
            self.assertAlmostEqual(cross(r),CENTERS[0])
            self.assertLess(max(local(*p)[1] for p in footprint(r)),SEA_EDGE)

    def test_release_stale_spacing_at_stopped_quay_interchange(self):
        def stopped(stamp, u=10., name='target'):
            row = car(u,743.88,331.6,name=name,stamp=stamp)
            row['info'].update(vehicleSpeed=0.,targetAreaCode='ANQU',taskType='DSCH')
            return row
        first,_ = self.render(stopped(1000),stopped(1000,17.,'queue'))
        assert first['spacing'] < -3.
        for t in range(1200,2401,200):
            front,_ = self.render(stopped(t),stopped(t,17.,'queue'))
            assert front['spacing'] == first['spacing']
        before=local(front['x'],front['y'])[0]
        for t in range(2600,10001,200):
            released, = self.render(stopped(t))
            current=local(released['x'],released['y'])[0]
            assert -.001 <= current-before <= .201
            assert abs(cross(released)-CENTERS[5])<.001
            before=current
        assert abs(current-10.)<.001 and not released.get('spacing')

    def test_oblique_corner_in_interpolated_frames(self):
        motion = VehicleMotion()
        first, = self.render(car(150,769,QUAY_YAW+40,model='OTK'))
        self.fleet = FleetTracks()
        second, = self.render(car(152,769,QUAY_YAW+97,model='OTK',stamp=1200))
        for row in (first,second):
            self.assertNotIn('quay',row)
            self.assertLess(max(local(*p)[1] for p in footprint(row)),SEA_EDGE)
        motion.push('t',first,{},0.)
        motion.push('t',second,first,.2)
        for i in range(1,106):
            _,row,x,y,yaw = next(iter(motion.step(.2+i*.01)))
            corners = footprint(dict(row,x=x,y=y,yaw=yaw))
            self.assertLess(max(local(*p)[1] for p in corners),SEA_EDGE)

    def test_turns_past_live_crane_wheels(self):
        for u,v,yaw,station in ((-185.32,742.46,168.,-179.96),
                                (653.50,741.75,327.,639.72),
                                (67.41,742.56,164.,71.11)):
            vehicle = car(u,v,yaw)
            crane = dict(car(station,751.),kind='qc',model='QC')
            wheels = rectangle((station,740.),90.,21.5,1.4)
            self.assertTrue(overlap([local(*p) for p in footprint(vehicle)],wheels))
            counts = render_vehicles([crane,vehicle])
            pose = dict(vehicle,**vehicle['display'])
            self.assertEqual(counts['wheelClearance'],1)
            self.assertFalse(pose.get('pin'))
            self.assertFalse(overlap([local(*p) for p in footprint(pose)],wheels))
            self.assertEqual(pose['yaw'],yaw)
            self.assertLess(pose['wheelClearanceShift'],2.25)

    def test_free_crossing_and_deep_conflict(self):
        for station,v,pin in ((150.,751.,True),(192.,751.,False),(150.,703.,False)):
            truck = car(150.,740.,QUAY_YAW+90.)
            crane = dict(car(station,v),kind='qc',model='QC')
            render_vehicles([truck,crane])
            pose = truck['display']
            self.assertEqual(bool(pose.get('pin')),pin)
            self.assertEqual((pose['x'],pose['y']),(truck['x'],truck['y']))
