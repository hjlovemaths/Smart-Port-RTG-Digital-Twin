from pathlib import Path
import sys

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "omniverse/extensions/smartport.agent_panel"))
sys.path.insert(0, str(ROOT / "omniverse/scripts"))

from smartport.agent_panel.sim_pointcloud import mount_settings, trolley_scan_grid


def test_four_rtg_trolley_corners_use_the_specified_local_view_angles():
    np = pytest.importorskip("numpy")
    mounts = [mount for mount in mount_settings("rtg") if mount["group"] == "trolley"]
    assert len(mounts) == 4
    corners = {tuple(mount["offset_m"][:2]) for mount in mounts}
    assert len(corners) == 4
    assert len({x for x, _ in corners}) == len({y for _, y in corners}) == 2
    assert len(mount_settings("sts01")) == 8
    assert all("horizontal_fov_deg" not in mount for mount in mount_settings("sts01"))
    assert all(mount["horizontal_fov_deg"] == (-60, 60) and mount["vertical_fov_deg"] == (-12.5, 12.5)
               for mount in mounts)
    assert all(mount["model"] == "Livox HAP" and mount["roi_equivalent_lines"] == 144 for mount in mounts)
    grid = trolley_scan_grid(travel_yaw=0)
    across = np.degrees(np.arctan2(grid[..., 0], -grid[..., 2]))
    along = np.degrees(np.arctan2(grid[..., 1], -grid[..., 2]))
    assert grid.shape == (14, 61, 3)
    assert (across.min(), across.max()) == pytest.approx((-60, 60))
    assert (along.min(), along.max()) == pytest.approx((-12.5, 12.5))
    rotated = trolley_scan_grid(travel_yaw=90)
    np.testing.assert_allclose(rotated[..., 0], -grid[..., 1], atol=1e-12)
    np.testing.assert_allclose(rotated[..., 1], grid[..., 0], atol=1e-12)
    roi = trolley_scan_grid(travel_yaw=0, roi=True)
    roi_x = np.degrees(np.arctan2(roi[..., 0], -roi[..., 2]))
    roi_y = np.degrees(np.arctan2(roi[..., 1], -roi[..., 2]))
    assert (roi_x.min(), roi_x.max(), roi_y.min(), roi_y.max()) == pytest.approx((-20, 20, -6, 6))
    assert np.diff(roi_x[0]).max() <= .18
    assert np.diff(roi_y[:, 0]).max() <= .23
