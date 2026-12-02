from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parents[1]
SCRIPT_DIR = PROJECT_ROOT / "omniverse" / "scripts"
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import rtg_camera_popup as popup  # noqa: E402


class CameraPopupTests(unittest.TestCase):
    def test_spreader_grid_matches_reference_video_orientation(self) -> None:
        self.assertEqual(popup.SPREADER_CAMERA_GRID_LAYOUT, ((1, 2), (4, 3)))

    def test_marker_number_accepts_common_usd_names(self) -> None:
        self.assertEqual(popup._marker_number("/World/RTG/C1"), 1)
        self.assertEqual(popup._marker_number("/World/RTG/C1/geometry"), 1)
        self.assertEqual(popup._marker_number("/World/RTG/Camera_C4"), 4)
        self.assertEqual(popup._marker_number("/World/RTG/C12_mesh"), 12)
        self.assertIsNone(popup._marker_number("/World/Yard/Container_C12"))
        self.assertIsNone(popup._marker_number("/World/RTG/Beam"))
        self.assertEqual(popup._selected_marker_number("/World/RTG/CameraMarker_C1/mesh"), 1)
        self.assertIsNone(
            popup._selected_marker_number(
                "/World/PortAndRTG/RTG_STATIC_PRIMARY_STYLE_left_C2"
            )
        )

    def test_composed_rtg06_cameras_use_the_primary_stream_list(self) -> None:
        try:
            from pxr import Usd, UsdGeom
        except ImportError:
            self.skipTest("Requires the Kit USD runtime")

        stage = Usd.Stage.Open(str(PROJECT_ROOT / "omniverse/scenes/smart_port.usda"))
        crane = stage.GetPrimAtPath(popup.RTG06_PATH)
        markers = crane.GetRelationship(popup.RTG06_CAMERA_MARKERS).GetTargets()
        cameras = popup._read_camera_config(popup.camera_config_path())
        bounds = UsdGeom.BBoxCache(Usd.TimeCode.Default(), ["default", "render"])
        self.assertEqual(len(markers), 32)
        self.assertEqual(
            {popup.rtg06_camera_number(stage, str(path)) for path in markers}, set(range(1, 33))
        )
        for path in markers:
            number = popup.rtg06_camera_number(stage, str(path))
            self.assertIn(number, cameras)
            marker = stage.GetPrimAtPath(path)
            meshes = [
                prim for prim in Usd.PrimRange(marker, Usd.TraverseInstanceProxies())
                if prim.IsA(UsdGeom.Mesh) and UsdGeom.Imageable(prim).ComputeVisibility() != "invisible"
            ]
            self.assertTrue(any(prim.GetName().startswith("Number") for prim in meshes), str(path))
            self.assertTrue(any(not prim.GetName().startswith("Number") for prim in meshes), str(path))
            body_path, = marker.GetRelationship("camera:body").GetTargets()
            body = stage.GetPrimAtPath(body_path)
            self.assertTrue(body and any(prim.GetPath().HasPrefix(body_path) for prim in meshes), str(path))
            housing = bounds.ComputeWorldBound(body).ComputeAlignedRange()
            plate = bounds.ComputeWorldBound(marker.GetChild("NumberPlateOutside")).ComputeAlignedRange()
            self.assertAlmostEqual(plate.GetMin()[2], housing.GetMax()[2] - .008, delta=.01)
            self.assertTrue(all(
                popup.rtg06_camera_number(stage, str(prim.GetPath())) == number for prim in meshes
            ), str(path))
        self.assertIsNone(popup.rtg06_camera_number(stage, popup.RTG06_PATH))

    def test_rtg06_does_not_inherit_primary_simulated_lidar_housings(self) -> None:
        try:
            from pxr import Sdf, Usd
        except ImportError:
            self.skipTest("Requires the Kit USD runtime")
        from rtg_lidar_mounts import SIM_MOUNTS, install_sim_housings

        stage = Usd.Stage.Open(str(PROJECT_ROOT / "omniverse/scenes/smart_port.usda"))
        install_sim_housings(stage)
        for mount in SIM_MOUNTS:
            path = Sdf.Path(mount.parent_path).AppendChild(f"SIM_LIDAR_{mount.id.upper()}")
            inherited = path.ReplacePrefix(popup.PRIMARY_RTG_PATH, popup.RTG06_PATH)
            self.assertTrue(stage.GetPrimAtPath(path).IsActive(), str(path))
            self.assertFalse(stage.GetPrimAtPath(inherited).IsActive(), str(inherited))
        trolley = stage.GetPrimAtPath(popup.RTG06_PATH + "/ANIM_CTRL_RTG_GANTRY_TRAVEL/"
                                      "ANIM_CTRL_RTG_TROLLEY_TRAVEL/CadModel")
        self.assertTrue(any(prim.GetDisplayName().startswith("L23雷达-") for prim in trolley.GetChildren()))

    def test_config_builds_axis_rtsp_url(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "Cam_RTG_220.json"
            path.write_text(
                json.dumps(
                    {
                        "CameraList": [
                            {
                                "Seq": 1,
                                "IP": "10.41.36.48",
                                "Port": 8000,
                                "RtspPort": 8000,
                                "UserName": "admin",
                                "Password": "p@ss",
                                "AttachedLine": "1",
                                "Brand": "Axis",
                            }
                        ]
                    }
                ),
                encoding="utf-8",
            )
            cameras = popup._read_camera_config(path)

        self.assertEqual(cameras[1].attached_line, "1")
        self.assertEqual(
            cameras[1].rtsp_url,
            "rtsp://admin:p%40ss@10.41.36.48:8000/axis-media/media.amp?camera=1",
        )

    def test_config_builds_haikang_rtsp_url(self) -> None:
        camera = popup.CameraDefinition(
            seq=1,
            ip="192.168.2.64",
            port=8000,
            username="admin",
            password="secret",
            attached_line="1",
            brand="HaiKang",
        )
        self.assertEqual(
            camera.rtsp_url,
            "rtsp://admin:secret@192.168.2.64:554/Streaming/Channels/101",
        )

    def test_local_config_can_set_a_vendor_specific_rtsp_path(self) -> None:
        from unittest.mock import patch

        with tempfile.TemporaryDirectory() as directory:
            default = Path(directory) / "Cam_RTG_220.json"
            local = default.with_suffix(".local.json")
            local.write_text(json.dumps({"CameraList": [{
                "Seq": 5, "IP": "camera.example", "RtspPort": 8554,
                "RtspPath": "/preview?stream=1", "Location": "前横梁",
            }]}), encoding="utf-8")
            with patch.object(popup, "DEFAULT_CONFIG_PATH", default):
                self.assertEqual(popup.camera_config_path(), local)
                camera = popup._read_camera_config(popup.camera_config_path())[5]
        self.assertEqual(camera.rtsp_url, "rtsp://camera.example:8554/preview?stream=1")


if __name__ == "__main__":
    unittest.main()
