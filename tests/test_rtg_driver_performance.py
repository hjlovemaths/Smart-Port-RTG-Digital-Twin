"""Cached truck geometry must still track motion and authored shape changes."""
import sys,unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from pxr import Gf,Sdf,Tf,Usd,UsdGeom
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'omniverse/scripts'))
from rtg_driver_cargo import DriverCargo,ROOT,TRUCK,TRUCK_OWNER
from rtg_plc_interaction import PlcInteraction


class TruckShapeCacheTests(unittest.TestCase):
    def test_motion_reuses_local_shapes_but_geometry_edits_invalidate(self):
        stage=Usd.Stage.CreateInMemory()
        truck=UsdGeom.Xform.Define(stage,TRUCK);move=truck.AddTranslateOp()
        rail=UsdGeom.Cube.Define(stage,TRUCK+'/trailer_side_rail');rail.CreateSizeAttr(1)
        scale=rail.AddScaleOp();scale.Set(Gf.Vec3f(5,1,.2))
        cargo=DriverCargo.__new__(DriverCargo)
        cargo.stage=stage;cargo.truck_geometry={};cargo.geometry=SimpleNamespace(decks={})
        cargo.subscription=Tf.Notice.Register(Usd.Notice.ObjectsChanged,cargo.geometry_changed,stage)
        try:
            cargo.add_truck_decks();original=cargo.geometry.decks[TRUCK]
            move.Set(Gf.Vec3d(8,0,0))
            with patch.object(Usd,'PrimRange',side_effect=AssertionError('repeated mesh traversal')):
                for _ in range(60):cargo.add_truck_decks()
            changed=cargo.geometry.decks[TRUCK]
            self.assertAlmostEqual(changed['pose'].ExtractTranslation()[0]-original['pose'].ExtractTranslation()[0],8)
            scale.Set(Gf.Vec3f(7,1,.2));self.assertEqual(cargo.truck_geometry,{})
            cargo.add_truck_decks();self.assertAlmostEqual(cargo.geometry.decks[TRUCK]['size'][0],7)
        finally:cargo.close()

    def test_moving_truck_cargo_refreshes_only_its_contact(self):
        stage=Usd.Stage.CreateInMemory()
        path=ROOT+'/TestCargo'
        cube=UsdGeom.Cube.Define(stage,path)
        cube.GetPrim().CreateAttribute(TRUCK_OWNER,Sdf.ValueTypeNames.String).Set(TRUCK)
        move=cube.AddTransformOp(opSuffix='rtgDriverCargo')
        move.Set(Gf.Matrix4d(1))
        geometry=PlcInteraction.__new__(PlcInteraction)
        record=geometry._read_record(cube.GetPrim())
        record['body']=path
        record['bounds']=geometry._bounds(record)
        geometry.records={path:record}
        cargo=DriverCargo.__new__(DriverCargo)
        cargo.stage=stage;cargo.held=None;cargo.geometry=geometry
        cargo.contacts_dirty=False;cargo.truck_records=[record];cargo.truck_geometry={}
        cargo.subscription=Tf.Notice.Register(Usd.Notice.ObjectsChanged,cargo.geometry_changed,stage)
        try:
            move.Set(Gf.Matrix4d(1).SetTranslate(Gf.Vec3d(8,0,0)))
            with patch.object(cargo,'refresh_contacts',side_effect=AssertionError('unnecessary full scan')):
                cargo.refresh_motion_contacts(1.)
            self.assertEqual(record['pose'].ExtractTranslation()[0],8)
            self.assertEqual(record['body'],path)
            self.assertEqual(record['bounds'][0][0],7)
            cube.CreateSizeAttr(3)
            self.assertTrue(cargo.contacts_dirty)
        finally:cargo.close()


if __name__=='__main__':unittest.main()
