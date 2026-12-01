from pathlib import Path
import sys
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "omniverse/extensions/smartport.agent_panel"))
sys.path.insert(0, str(ROOT / "omniverse/scripts"))

from smartport.agent_panel.agent_api import yard_scan_bay
from smartport.agent_panel.yard_scan_demo import profile, sectors


def test_yard_scan_prompt_and_physical_bay_sectors():
    assert yard_scan_bay("用 RTG 去 3C/2 演示堆场集装箱扫描。") == "3C/002"
    assert yard_scan_bay("堆场集装箱扫描 3C003") == "3C/003"
    assert yard_scan_bay("演示堆场集装箱扫描") == ""
    assert yard_scan_bay("不要用 RTG 去 3C/002 演示堆场集装箱扫描") is None
    assert sectors("3C/002") == sectors("3C/001") + sectors("3C/003")


def test_profile_uses_highest_measured_hit_and_distinguishes_missing_from_empty():
    root = "/World/LiveContainers/YardInventory/Bay_3C_002/"
    low, high = root + "R01_T01_Container", root + "R01_T03_Container"
    demo = "/World/PortDemoYards/Yard_05/Bay_1C_003/R01_T01_Container"

    def hit(path, height, valid=True):
        return SimpleNamespace(valid=valid, hit_position=(0, 0, height), get_target_usd_path=lambda: path)

    def box(path):
        values = {"live:row": 1, "live:tier": 3 if path == high else 1, "live:containerNo": "DEMO"}
        return SimpleNamespace(GetAttribute=lambda attr: SimpleNamespace(Get=lambda: values[attr]))

    stage = SimpleNamespace(GetPrimAtPath=box)
    hits = [hit(low, 1.1), hit(high + "_WeatheredTop", 3.1), hit("/World/Pad", .1), hit("", 0, False)]
    assert profile(stage, [[0, 1], [2], [3]], hits, 1.0) == [
        {"row": 1, "height_m": 3.0, "tier": 3, "container": "DEMO"},
        {"row": 2, "height_m": 0.0},
        {"row": 3, "height_m": None},
    ]
    assert profile(stage, [[0]], [hit(demo + "/Body", 1.1)], 1.0) == [
        {"row": 1, "height_m": 1.0, "tier": 1, "container": "DEMO"},
    ]
