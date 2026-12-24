"""Replay surveyed Waisi bridge fixes through the actual adapter and spacing."""
import math
import unittest

from services.port_mqtt_readonly import PROJECT, ROOT, shapefile_features
from services.port_mqtt_lanes import LaneMap, FleetTracks, render_vehicles
from services.port_mqtt_bridges import local, SPANS


class BridgeTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.lanes = LaneMap(shapefile_features(ROOT/'doc/map/iecs/lane_vector.shp'),PROJECT)

    def setUp(self):
        self.fleet = FleetTracks()

    def sample(self, x, y, yaw, stamp=1000, model='ITK', name='H406'):
        row = dict(kind='vehicle',name=name,model=model,x=x,y=y,yaw=yaw,good=True,
                   timestamp=stamp,info=dict(positionSource='real_data',vehicleSpeed=6.1))
        self.fleet.update([row], self.lanes)
        render_vehicles([row])
        self.assertEqual((row['x'],row['y'],row['yaw']), (x,y,yaw))
        return row['display']

    def test_screenshot_h406_and_reverse_heading_spike(self):
        x,y = PROJECT((121.6464208,31.3398474))
        d = self.sample(x,y,238.)
        self.assertEqual((d['bridge'],d['number'],d['source']), ('经三路引桥','2','nearest'))
        self.assertAlmostEqual(d['x'],72.94268,places=4)
        self.assertAlmostEqual(d['y'],556.90017,places=4)
        self.assertAlmostEqual(d['yaw'],237.8612,places=3)
        self.assertEqual(d['shift'],5.14)
        after = self.sample(x-.65,y-1.,58.,1200)
        self.assertAlmostEqual(after['yaw'],d['yaw'])
        self.assertEqual(after['number'],'2')

    def test_every_lane_and_both_directions(self):
        self.assertEqual([len(lines) for lines in self.lanes.bridges.lines.values()], [4,6,5,5,5])
        for name,lines in self.lanes.bridges.lines.items():
            for sx,sy,a,b,length,start,lane,rid,num in lines:
                t = (600.-local(sx,sy)[1])/local(a,b)[1]
                x,y = sx+t*a, sy+t*b
                for model in ('ITK','OTK','AIV'):
                    self.fleet.update([],self.lanes)
                    d = self.sample(x,y,math.degrees(math.atan2(b,a))%360,model=model)
                    self.assertEqual((d['bridge'],d['number']), (name,num))
                    self.assertLess(math.hypot(d['x']-x,d['y']-y),.001)

    def test_outboard_fixes_and_parallel_entry(self):
        for name,_,low,high in SPANS:
            lines = self.lanes.bridges.lines[name]
            for sx,sy,a,b,length,start,lane,rid,num in lines:
                if int(num)<2:
                    continue
                self.fleet.update([],self.lanes)
                direction = local(a,b)[1]
                last = None
                for n in range(55):
                    station = (low-29 if direction>0 else high+29)+n*direction*1.2
                    t = (station-local(sx,sy)[1])/direction
                    if t < -8 or t>length+8:
                        continue
                    x,y = sx+t*a+5.5*b,sy+t*b-5.5*a
                    d = self.sample(x,y,math.degrees(math.atan2(b,a))%360,1000+200*n)
                    if low-8 <= station <= high+8:
                        self.assertEqual(d.get('bridge'),name)
                        selected = next(line for line in lines if line[6]==self.fleet.tracks['H406'].pose['lane'])
                        ex,ey,ax,ay = selected[:4]
                        self.assertGreater(ax*a+ay*b,.999)
                        self.assertAlmostEqual(d['yaw'],math.degrees(math.atan2(ay,ax))%360)
                        self.assertLess(abs((d['y']-ey)*ax-(d['x']-ex)*ay),.01)
                    if last and last.get('bridge') and d.get('bridge'):
                        side = (d['y']-last['y'])*a-(d['x']-last['x'])*b
                        self.assertLess(abs(side),1.)
                    last = d

    def test_feeder_crossing_and_unrelated_ground_are_excluded(self):
        angle = math.radians(-28.3983)
        for u,v,yaw in ((-199,480,331.60),(-205,425,238.),(0,600,58.)):
            x,y = u*math.cos(angle)-v*math.sin(angle),u*math.sin(angle)+v*math.cos(angle)
            self.fleet.update([],self.lanes)
            self.assertNotIn('bridge',self.sample(x,y,yaw))
