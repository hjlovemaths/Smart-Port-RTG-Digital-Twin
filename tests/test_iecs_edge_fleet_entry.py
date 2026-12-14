"""The 76-device workbench entry owns a single runtime on its surveyed stage."""

import builtins
from pathlib import Path
import sys
from types import SimpleNamespace

import pytest


sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'omniverse/scripts'))
import iecs_launch


class Stage:
    def __init__(self, filename):
        self.filename = filename

    def GetRootLayer(self):
        return SimpleNamespace(realPath=self.filename)

    def GetPrimAtPath(self, path):
        return path == '/World/PortMapData'


@pytest.fixture
def stage(monkeypatch):
    class Fleet:
        def __init__(self, stage, *, subscribe, guard):
            self.stage = stage
            self.closed = False
            self.external = object()

    monkeypatch.setitem(sys.modules, 'waigaoqiao_iecs_runtime', SimpleNamespace(survey_layout=lambda stage: True))
    monkeypatch.setitem(sys.modules, 'waigaoqiao_iecs_edge_fleet', SimpleNamespace(SurveyEdgeFleetRuntime=Fleet))
    class Jobs(Fleet):
        protocol_jobs = True
    monkeypatch.setitem(sys.modules, 'waigaoqiao_iecs_edge_jobs', SimpleNamespace(SurveyEdgeJobRuntime=Jobs))
    monkeypatch.setattr(builtins, '_iecs_runtime', None, raising=False)
    return Stage('waisi.usda')


def test_repeat_start_keeps_the_same_runtime(stage):
    first = iecs_launch.launch(stage=stage, edge_fleet=True)
    assert iecs_launch.launch(stage=stage, edge_fleet=True) is first
    assert iecs_launch.launch(stage=stage, edge_fleet=True, restart=True) is first
    assert not first.closed


def test_start_preserves_existing_external_session_and_rejects_mixed_modes(stage):
    old = builtins._iecs_runtime = SimpleNamespace(stage=stage, closed=False, external=object())
    with pytest.raises(ValueError, match='请先关闭'):
        iecs_launch.launch(stage=stage, edge_fleet=True, restart=True)
    with pytest.raises(ValueError, match='选择一种'):
        iecs_launch.launch(stage=stage, edge_fleet=True, fleet=True)
    with pytest.raises(ValueError, match='waisi.usda'):
        iecs_launch.launch(stage=Stage('other.usda'), edge_fleet=True)
    assert builtins._iecs_runtime is old and not old.closed


def test_protocol_and_oscillation_cannot_impersonate_or_replace_each_other(stage):
    with pytest.raises(ValueError, match='选择一种'):
        iecs_launch.launch(stage=stage, edge_fleet=True, edge_jobs=True)
    protocol = iecs_launch.launch(stage=stage, edge_jobs=True)
    assert iecs_launch.launch(stage=stage, edge_jobs=True) is protocol
    with pytest.raises(ValueError, match='请先关闭'):
        iecs_launch.launch(stage=stage, edge_fleet=True, restart=True)
