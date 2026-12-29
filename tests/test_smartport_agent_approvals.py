"""Exercise the panel's real approval lifecycle without a running Kit UI."""
import ast
import json
from pathlib import Path
import queue
import sys
import threading
import time
from types import SimpleNamespace
from unittest.mock import Mock, call
import urllib.request

import pytest

SOURCE = (Path(__file__).resolve().parents[1] / "omniverse/extensions/smartport.agent_panel"
          / "smartport/agent_panel/extension.py")


class Widget:
    stack = []
    in_ui_event = False

    def __init__(self, text="", clicked_fn=None, **kwargs):
        self.text, self.clicked_fn, self.children = text, clicked_fn, []
        self.visible, self.height = kwargs.get("visible", True), kwargs.get("height", 0)
        if self.stack:
            self.stack[-1].children.append(self)

    def __enter__(self):
        self.stack.append(self)
        return self

    def __exit__(self, *args):
        self.stack.pop()

    def clear(self):
        assert not self.in_ui_event, "Container::clear is forbidden during a UI click"
        self.children.clear()

    def click(self):
        Widget.in_ui_event = True
        try:
            self.clicked_fn()
        finally:
            Widget.in_ui_event = False

    def buttons(self):
        return ([self] if self.clicked_fn else []) + [item for child in self.children for item in child.buttons()]


@pytest.fixture
def panel(monkeypatch):
    monkeypatch.syspath_prepend(str(SOURCE.parents[2]))
    from smartport.agent_panel import agent_api, production_devices, production_workers, runtime_catalog

    # Importing omni.ui requires Kit. Compile the production class unchanged,
    # replacing only its extension base and external UI/runtime dependencies.
    tree = ast.parse(SOURCE.read_text(encoding="utf-8"))
    cls = next(node for node in tree.body if isinstance(node, ast.ClassDef))
    cls.bases = []
    module = ast.Module(body=[ast.ImportFrom(module="__future__", names=[ast.alias(name="annotations")], level=0), cls], type_ignores=[])
    clock = SimpleNamespace(monotonic=time.monotonic)
    scope = {"threading": threading, "time": clock, "json": json, "queue": queue, "urllib": urllib,
             "agent_api": agent_api, "runtime_catalog": runtime_catalog, "production_devices": production_devices,
             "production_workers": production_workers,
             "ui": SimpleNamespace(VStack=Widget, HStack=Widget, Label=Widget, Button=Widget, Pixel=lambda value: value),
             "_APPROVAL_TIMEOUT_SECONDS": .04}
    exec(compile(ast.fix_missing_locations(module), str(SOURCE), "exec"), scope)
    instance = scope[cls.name]()
    instance._settings = {}
    instance._approval_frame = Widget(visible=False)
    instance._pending_approval = None
    instance._approval_ui_dirty = False
    instance._chat_lines = []
    instance._history = []
    instance._chat_log = instance._chat_scroll = None
    instance._status_label = Widget()
    instance._ui_events, instance._kit_commands = queue.Queue(), queue.Queue()
    instance._window = SimpleNamespace(visible=True)
    instance._overlay = SimpleNamespace(visible=True, update=lambda: None)
    instance._shutting_down = instance._busy = False
    instance._runtime = None
    instance.clock = clock
    return instance


def request(panel, duration=30):
    return {"kind": "approval", "name": "set_rtg_axis_positions", "arguments": {"hoist_m": 10},
            "decision": threading.Event(), "approved": False, "lock": threading.Lock(),
            "expires_at": panel.clock.monotonic() + duration}


def test_numbered_rtg_prompt_selects_equipment_without_a_model_call(panel):
    from smartport.agent_panel.web_bridge import AgentWebBridge, IECSConversation

    text = "切到rtg_10"
    panel._input_model = SimpleNamespace(
        value=text,
        get_value_as_string=lambda: panel._input_model.value,
        set_value=lambda value: setattr(panel._input_model, "value", value),
    )
    calls = []
    panel._execute_tool = lambda name, args: calls.append((name, args))

    assert panel._send_message()
    assert AgentWebBridge.execute(panel, "send", {"text": text})["accepted"]
    iecs = IECSConversation().handle(panel, "send", {"text": text}, lambda: True)
    assert not iecs["busy"]
    assert "设备 RTG_10" in iecs["chat"][-1]["text"]
    assert calls == [("set_viewport_view", {"target": "rtg", "rtg_id": "RTG_10", "follow": False})] * 3


def test_production_personnel_queries_stay_local_and_use_fresh_records(panel):
    from smartport.agent_panel.web_bridge import AgentWebBridge
    from smartport.agent_panel import production_workers

    rows = [dict(key=f'worker/{i}', x=i*30, y=5, timestamp=time.time(),
                 info=dict(name=name, number=f'W00{i}', team='甲班', role='理货员'))
            for i, name in enumerate(['张三', '李四', '张三'])]
    workers = SimpleNamespace(summary={'state':'live'}, records=Mock(return_value=rows), directory=lambda now: [])
    monitor = SimpleNamespace(worker_layer=workers, select=Mock(), rows={
        'rtg/H220':dict(name='H220', good=True, x=0, y=0)})
    panel._web_bridge = SimpleNamespace(port_monitor=monitor)
    panel._input_model = SimpleNamespace(get_value_as_string=lambda: panel._input_model.value,
                                        set_value=lambda value: setattr(panel._input_model, 'value', value))

    def ask(prompt):
        return AgentWebBridge.execute(panel, 'send', {'text':prompt})['personnel']

    assert '3 个' in ask('全港有多少人？')['text']
    assert not workers.records.call_args.kwargs['with_profiles']
    assert '张三' in ask('查看全港人员列表')['text']
    assert '3 个' in ask('查询班组 甲班')['text']
    result = ask('查一下工号 w001 在哪里')
    assert result['key'] == 'worker/1' and '李四' in result['text'] and 'X 30.0' in result['text']
    assert 'W000' not in result['text'] and 'W002' not in result['text']
    assert ask('查询工人李四')['key'] == 'worker/1'
    assert ask('李四在哪里')['key'] == 'worker/1'
    matches = ask('查询人员：张三')
    assert '工号区分' in matches['text'] and 'key' not in matches
    assert '2 个' in ask('H220附近50米有多少人')['text']
    assert '没有匹配' in ask('工号 W999 的信息')['text']
    assert production_workers.command('切换到H220') is None
    assert production_workers.command('H220在哪') is None
    assert production_workers.command('集装箱在哪里') is None
    assert not panel._history and not panel._chat_lines
    panel._input_model.set_value('工号 W002')
    assert panel._send_message() and '张三' in panel._chat_lines[-1][1]
    assert not panel._history
    workers.summary = {'state':'error'}
    assert '失败' in ask('当前港区多少人')['text']
    workers.summary = None
    assert '未启用' in ask('查询人员')['text']
    monitor.select.assert_not_called()


def test_production_device_prompts_use_live_keys_without_a_model_call(panel, monkeypatch):
    from smartport.agent_panel.web_bridge import AgentWebBridge
    from smartport.agent_panel import production_devices

    monitor = SimpleNamespace(rows={}, select=Mock(return_value=True), stage=object())
    panel._web_bridge = AgentWebBridge()
    panel._web_bridge._app_state = SimpleNamespace(port_monitor=monitor)
    panel._input_model = SimpleNamespace(get_value_as_string=lambda: panel._input_model.value,
                                        set_value=lambda value: setattr(panel._input_model, 'value', value))
    def send(prompt):
        assert AgentWebBridge.execute(panel, 'send', {'text': prompt})['accepted']
        return panel._chat_lines[-1][1]

    for model, name, kind in [('RTG','H220','rtg'), ('QC','H106','qc'), ('ITK','H427','vehicle'),
                              ('OTK','沪A12345','vehicle'), ('AIV','H852','vehicle')]:
        key = kind+'/'+name
        monitor.rows[key] = dict(model=model, name=name)
        assert name in send('切到'+name+'视角')
        monitor.select.assert_called_with(key)
    monitor.rows['rtg/H220'].update(slot='4C7')
    assert '4C7' in send('H220在哪？')
    assert 'RTG' in send('H220是啥')
    assert '离线' in send('切到H999视角')
    assert monitor.select.call_count == 5
    assert production_devices.command('不要切到H220视角') is None
    assert production_devices.command('切到沪A123视角') == ('follow','沪A123')
    assert production_devices.command('切到RTG10') is None
    assert production_devices.command('把H220移到4C7') is None
    assert production_devices.command('请帮我把视角切换到 h220。') == ('follow','H220')
    monkeypatch.setitem(panel._execute_tool.__globals__, 'omni', SimpleNamespace(
        usd=SimpleNamespace(get_context=lambda: SimpleNamespace(get_stage=lambda: monitor.stage))))
    result = panel._execute_tool('set_viewport_view', {'target':'monitor','monitor_id':'H220'})
    assert result['monitor_key']=='rtg/H220' and result['following']
    monitor.select.assert_called_with('rtg/H220')


@pytest.fixture
def offline_panel(panel):
    from smartport.agent_panel import agent_api

    panel._input_model = SimpleNamespace(
        value="切换到雨天",
        get_value_as_string=lambda: panel._input_model.value,
        set_value=lambda value: setattr(panel._input_model, "value", value),
    )
    panel._endpoint_model = SimpleNamespace(get_value_as_string=lambda: agent_api.DEFAULT_ENDPOINT)
    panel._model_model = SimpleNamespace(get_value_as_string=lambda: agent_api.DEFAULT_MODEL)
    panel._key_model = SimpleNamespace(get_value_as_string=lambda: "")
    panel._last_status = "Request failed"
    panel._execute_tool = Mock(return_value={"mode": "rain"})
    panel._request_completion = Mock(side_effect=AssertionError("Unexpected Agent API request"))
    yield panel
    panel._request_completion.assert_not_called()
    assert not panel._busy


def test_production_box_end_to_end_without_model(offline_panel,monkeypatch):
    from smartport.agent_panel import agent_api
    from smartport.agent_panel.web_bridge import AgentWebBridge

    monkeypatch.syspath_prepend(str(SOURCE.parents[4]/'scripts'))
    panel=offline_panel
    stamp=time.time()*1000
    number='TCKU7341695'
    yard=SimpleNamespace(boxes={733:SimpleNamespace(real=True,number=number)},synced=True,hidden=set(),bays={7:1})
    stacks=SimpleNamespace(yards={'12':yard},held={},stock_number=Mock(return_value=number))
    monitor=SimpleNamespace(stacks=stacks,link='subscribed',highlight=None,layouts={'12':dict(updated=stamp)},
                            yards={'12':dict(updated=stamp)},rows={})
    panel._web_bridge=SimpleNamespace(port_monitor=monitor)
    def ask(text):
        assert AgentWebBridge.execute(panel,'send',{'text':text})['accepted']
        event=panel._ui_events.get(timeout=3)
        assert event['kind']=='production_scene'
        panel._handle_ui_event(event)
        return panel._chat_lines[-1][1]
    assert '12 堆 07 贝 3 排 3 层' in ask('只查 TCKU7341695 在哪')
    assert not monitor.highlight
    assert '聚焦' in ask('聚焦到刚才那个箱子')
    assert monitor.highlight[1]=='120733'
    monitor.highlight=None
    stacks.stock_number.return_value='OTHER'
    assert '变化' in ask('你能聚焦到箱号TCKU7341695的箱子吗')
    assert not monitor.highlight and not panel._history
    tool=agent_api.production_assistant.TOOL
    args=agent_api.validate_tool_arguments(tool,dict(question='TCKU7341695在哪'))
    assert '120733' in panel._dispatch_kit_tool(tool,args)['result']['summary']
    assert monitor.highlight is None
    with pytest.raises(ValueError):
        panel._dispatch_kit_tool(tool,args,active=lambda:True)
    with pytest.raises(ValueError):
        agent_api.validate_tool_arguments(tool,dict(args,action='move'))


def test_production_report_end_to_end_without_model(offline_panel, tmp_path, monkeypatch):
    from smartport.agent_panel import production_reports
    from smartport.agent_panel.web_bridge import AgentWebBridge
    from services import port_reports

    panel=offline_panel
    monitor=SimpleNamespace(report_folder=tmp_path)
    panel._web_bridge=SimpleNamespace(port_monitor=monitor)
    request=Mock(return_value=[dict(machNo='H220',taskStatus=1,soaTaskType='LOAD',containerNo='PRIVATE')])
    monkeypatch.setattr(port_reports.iecs, 'query_iecs', request)
    stop=threading.Event()
    worker=threading.Thread(target=port_reports.poll_reports,args=(('a','b'),tmp_path,None,stop))
    worker.start()
    try:
        def invoke(action,**kw):
            return AgentWebBridge.execute(panel,action,kw)
        assert len(invoke('state')['production_reports'])==16
        assert invoke('send',text='场桥 H220 任务报表')['accepted']
        panel._handle_ui_event(panel._ui_events.get(timeout=3))
        revision=invoke('state')['sts_analysis']
        data=invoke('sts-analysis-data')
        assert revision==data['revision'] and len(data['reports'])>=5
        assert 'PRIVATE' not in repr(data) and not panel._history
        assert request.call_args.kwargs['machNo']=='H220'
        assert not invoke('sts-analysis-close',revision=revision)['visible']
        assert invoke('state')['sts_analysis'] is None
        result=panel._dispatch_kit_tool(production_reports.TOOL,dict(method='getAllRTGTask'))
        assert result['result']['visible'] and 'H220' not in repr(result)
        panel._handle_ui_event(panel._ui_events.get(timeout=3))
        assert invoke('state')['sts_analysis']
        with pytest.raises(ValueError,match='管理员'):
            panel._dispatch_kit_tool(production_reports.TOOL,dict(method='getWorker'),active=lambda:True)
        monitor.report_folder=None
        assert invoke('send',text='人员定位统计')['accepted']
        panel._handle_ui_event(panel._ui_events.get(timeout=3))
        assert '尚未就绪' in panel._chat_lines[-1][1] and not invoke('state')['sts_analysis']
    finally:
        stop.set()
        worker.join(1)


def test_rain_local_in_native_and_web_but_not_iecs(offline_panel):
    from smartport.agent_panel.web_bridge import AgentWebBridge, IECSConversation, IECS_AGENT_TOOLS

    panel = offline_panel
    payload = {"text": panel._input_model.value}
    assert panel._send_message()
    assert panel._input_model.value == "" and panel._last_status == "Ready"
    assert panel._chat_lines[-1] == ("Agent", "已切换到雨天。")
    assert AgentWebBridge.execute(panel, "send", payload)["accepted"]
    assert not {"set_environment", "set_weather"} & IECS_AGENT_TOOLS
    with pytest.raises(ValueError, match="API Key"):
        IECSConversation().handle(panel, "send", payload, lambda: True)
    assert panel._execute_tool.call_args_list == [call("set_environment", {"mode": "rain"})] * 2


@pytest.mark.parametrize("grade,amount", [
    ("小雨", "light"), ("中雨", "medium"), ("大雨", "heavy"), ("暴雨", "torrential"),
])
def test_set_grade_before_enabling_rain(offline_panel, grade, amount):
    panel = offline_panel
    panel._input_model.set_value(f"请把港区天气切换到{grade}。")
    assert panel._send_message()
    assert panel._execute_tool.call_args_list == [
        call("set_weather", {"rain_amount": amount}), call("set_environment", {"mode": "rain"}),
    ]
    assert grade in panel._chat_lines[-1][1]


@pytest.mark.parametrize("grade,amount", [
    ("小雪", "light"), ("中雪", "medium"), ("大雪", "heavy"), ("暴雪", "torrential"),
])
def test_snow_grade_matches_tool_and_local_entry_points(offline_panel, grade, amount):
    from smartport.agent_panel import agent_api
    from smartport.agent_panel.web_bridge import AgentWebBridge

    panel = offline_panel
    panel._execute_tool.return_value = {"mode": "snow"}
    panel._input_model.set_value(f"请把港区天气切换到{grade}。")
    assert panel._send_message()
    assert AgentWebBridge.execute(panel, "send", {"text": f"雪量调成{grade}"})["accepted"]
    args = agent_api.validate_tool_arguments("set_weather", {"snow_amount": amount})
    preset = agent_api.validate_tool_arguments("set_environment", {"mode": "snow"})
    assert panel._execute_tool.call_args_list == [
        call("set_weather", args), call("set_environment", preset),
    ] * 2
    assert grade in panel._chat_lines[-1][1]


def test_snow_inherits_grade_and_does_not_expand_iecs_permissions(offline_panel):
    from smartport.agent_panel.web_bridge import AgentWebBridge, IECSConversation

    panel = offline_panel
    panel._execute_tool.return_value = {"mode": "snow"}
    payload = {"text": "切换到雪天"}
    assert AgentWebBridge.execute(panel, "send", payload)["accepted"]
    with pytest.raises(ValueError, match="API Key"):
        IECSConversation().handle(panel, "send", payload, lambda: True)
    panel._execute_tool.assert_called_once_with("set_environment", {"mode": "snow"})
    assert panel._chat_lines[-1] == ("Agent", "已切换到雪天。")
    panel._execute_tool.return_value = {"mode": "night"}
    assert AgentWebBridge.execute(panel, "send", {"text": "关闭降雪"})["accepted"]
    panel._execute_tool.assert_called_with("set_environment", {"mode": "day"})
    assert panel._chat_lines[-1] == ("Agent", "已关闭降雪。")


def test_snow_weather_arguments_are_exclusive():
    from smartport.agent_panel import agent_api

    for args in ({"snow_amount": "invalid"}, {"snow_amount": "heavy", "rain_amount": "medium"}):
        with pytest.raises(ValueError, match="snow_amount"):
            agent_api.validate_tool_arguments("set_weather", args)


def test_clear_can_return_night_without_setting_the_clock(offline_panel):
    panel = offline_panel
    panel._input_model.set_value("关闭降雨")
    panel._execute_tool.return_value = {"mode": "night"}
    assert panel._send_message()
    panel._execute_tool.assert_called_once_with("set_environment", {"mode": "day"})
    assert panel._chat_lines[-1] == ("Agent", "已关闭降雨。")


@pytest.mark.parametrize("text", [
    "不要切换到雨天", "怎么切换到雨天？", "切换到雨天并移动RTG",
    "不要切换到雪天", "怎么切换到雪天？", "切换到大雪并移动RTG", "雨量调成大雪",
    "如何跟随上海天气？", "恢复自动天气吗", "跟随上海时间？", "不要同步上海天气和时间",
    "跟随上海天气并切到RTG_10", "同步北京天气", "明天上海天气怎么样", "上海天气怎么样并切换到雨天",
])
def test_environment_mentions_do_not_change_scene_locally(offline_panel, text):
    from smartport.agent_panel import agent_api
    from smartport.agent_panel.web_bridge import AgentWebBridge

    assert agent_api.local_environment_command(text) is None
    offline_panel._input_model.set_value(text)
    assert not offline_panel._send_message()
    with pytest.raises(ValueError, match="API Key"):
        AgentWebBridge.execute(offline_panel, "send", {"text": text})
    offline_panel._execute_tool.assert_not_called()


@pytest.fixture
def shanghai(offline_panel, monkeypatch):
    stage = object()
    context = SimpleNamespace(get_stage=lambda: stage)
    omni = SimpleNamespace(usd=SimpleNamespace(get_context=lambda: context))
    monkeypatch.setitem(offline_panel._send_message.__globals__, "omni", omni)
    follow = Mock(return_value={})
    monkeypatch.setitem(sys.modules, "shanghai_weather", SimpleNamespace(follow=follow))
    return stage, follow


@pytest.mark.parametrize("text,sync_time", [
    ("跟随上海天气", False), ("恢复自动天气", False), ("请让港区天气跟随上海。", False),
    ("同步上海天气和时间", True), ("请帮我跟随上海的时间与天气！", True),
])
def test_shanghai_weather_starts_locally_without_claiming_data(offline_panel, shanghai, text, sync_time):
    from smartport.agent_panel.web_bridge import AgentWebBridge, IECSConversation

    stage, follow = shanghai
    offline_panel._input_model.set_value(text)
    assert offline_panel._send_message()
    assert AgentWebBridge.execute(offline_panel, "send", {"text": text})["accepted"]
    with pytest.raises(ValueError, match="API Key"):
        IECSConversation().handle(offline_panel, "send", {"text": text}, lambda: True)
    assert follow.call_args_list == [call(stage, sync_time=sync_time)] * 2
    offline_panel._execute_tool.assert_not_called()
    speaker, answer = offline_panel._chat_lines[-1]
    assert speaker == "Agent" and "收到天气数据后" in answer
    assert ("时间" in answer) == sync_time


def test_shanghai_clock_alone_leaves_weather_unchanged(offline_panel, shanghai):
    from smartport.agent_panel.web_bridge import AgentWebBridge

    _, follow = shanghai
    assert AgentWebBridge.execute(offline_panel, "send", {"text": "跟随上海时间"})["accepted"]
    offline_panel._execute_tool.assert_called_once_with("set_time_of_day", {"hour": "auto"})
    follow.assert_not_called()
    assert "上海时间" in offline_panel._chat_lines[-1][1]


@pytest.mark.parametrize("text", ["当前天气", "现在天气怎么样？", "天气同步状态", "请问上海现在天气如何?"])
def test_current_weather_describes_stage_without_starting_sync(offline_panel, shanghai, text):
    from smartport.agent_panel.web_bridge import AgentWebBridge, IECSConversation

    stage, follow = shanghai
    describe = Mock(return_value="场景正在使用手动天气。")
    sys.modules["shanghai_weather"].describe = describe
    offline_panel._input_model.set_value(text)
    assert offline_panel._send_message()
    assert AgentWebBridge.execute(offline_panel, "send", {"text": text})["accepted"]
    with pytest.raises(ValueError, match="API Key"):
        IECSConversation().handle(offline_panel, "send", {"text": text}, lambda: True)
    assert describe.call_args_list == [call(stage), call(stage)]
    assert offline_panel._chat_lines[-1] == ("Agent", describe.return_value)
    follow.assert_not_called()
    offline_panel._execute_tool.assert_not_called()


def test_shanghai_follow_failure_does_not_claim_success(offline_panel, shanghai):
    _, follow = shanghai
    follow.side_effect = RuntimeError("不支持当前场景")
    offline_panel._input_model.set_value("同步上海天气")
    assert offline_panel._send_message()
    assert offline_panel._chat_lines[-1][0] == "Agent Error"
    assert "不支持当前场景" in offline_panel._chat_lines[-1][1]
    assert not offline_panel._history


@pytest.mark.parametrize("result", [RuntimeError("No USD stage is open"), {"mode": "day"}])
def test_rain_failure_never_claims_success(offline_panel, result):
    offline_panel._execute_tool.side_effect = [result]
    assert offline_panel._send_message()
    assert [speaker for speaker, _ in offline_panel._chat_lines] == ["You", "Agent Error"]
    assert not offline_panel._history


@pytest.mark.parametrize(("prompt", "crane"), [
    ("用 STS_01 演示船型扫描", "STS_01"),
    ("船扫演示", "STS_08"),
    ("用 STS11 扫描当前贝位", "STS_11"),
])
def test_ship_scan_prompt_starts_demo_without_an_api_key(panel, monkeypatch, tmp_path, prompt, crane):
    import asyncio

    root = SOURCE.parents[5]
    monkeypatch.syspath_prepend(str(root / "omniverse/scripts"))
    monkeypatch.syspath_prepend(str(root / "omniverse/extensions/smartport.agent_panel"))
    from smartport.agent_panel import agent_api, cad_ship_scan, ship_scan_demo
    from smartport.agent_panel.web_bridge import AgentWebBridge

    class Model:
        value = ""

        def get_value_as_string(self):
            return self.value

        def set_value(self, value):
            self.value = value

    stage = object()
    scope = panel._send_message.__globals__
    monkeypatch.setitem(scope, "__package__", "smartport.agent_panel")
    monkeypatch.setitem(scope, "agent_api", agent_api)
    monkeypatch.setitem(scope, "omni", SimpleNamespace(usd=SimpleNamespace(
        get_context=lambda: SimpleNamespace(get_stage=lambda: stage))))
    panel._project_root = tmp_path
    panel._input_model = Model()
    panel._endpoint_model = panel._model_model = panel._key_model = Model()
    panel._last_status = "Ready"
    result = {"point_count": 123, "travel_m": 6}

    async def demo(runtime, bound_stage):
        assert runtime.project_root == tmp_path and bound_stage is stage
        return result

    async def cad_demo(runtime, bound_stage, crane_id):
        assert crane_id == crane
        return await demo(runtime, bound_stage)

    monkeypatch.setattr(ship_scan_demo, "run", demo)
    monkeypatch.setattr(cad_ship_scan, "run", cad_demo)

    async def run():
        assert AgentWebBridge.execute(panel, "send", {"text": prompt})["accepted"]
        scan = AgentWebBridge.execute(panel, "state", {})["ship_scan"]
        assert scan["status"] == "running" and panel._input_model.value == ""
        assert scan["crane_id"] == crane
        await panel._runtime.jobs[scan["operation_id"]]
        panel._handle_ui_event(panel._ui_events.get_nowait())
        state = AgentWebBridge.execute(panel, "state", {})
        assert state["ship_scan"]["status"] == "completed"
        assert state["ship_scan"]["result"] == result
        assert "123" in state["chat"][-1]["text"]

    asyncio.run(run())


@pytest.mark.parametrize("button,approved", [("Confirm", True), ("Cancel", False)])
def test_click_removes_both_buttons_and_cannot_decide_twice(panel, button, approved):
    approval = request(panel)
    panel._handle_ui_event(approval)
    panel._on_update(None)
    controls = panel._approval_frame.buttons()
    assert len(controls) == 2
    next(item for item in controls if item.text == button).click()
    assert approval["decision"].is_set() and approval["approved"] is approved
    assert panel._pending_approval is None
    assert not panel._approval_frame.visible and panel._approval_frame.height == 0
    # Hide/disable now, destroy only after the callback has returned.
    assert not panel._approval_frame.enabled
    assert len(panel._approval_frame.buttons()) == 2
    panel._on_update(None)
    assert not panel._approval_frame.buttons()
    # A queued double click on a now-destroyed control cannot reverse consent.
    next(item for item in controls if item.text != button).click()
    assert approval["approved"] is approved
    assert sum(speaker == "Approval" for speaker, _ in panel._chat_lines) == 1


def test_only_one_request_is_displayed_and_old_callbacks_do_not_clear_new_request(panel):
    first, second = request(panel), request(panel)
    panel._handle_ui_event(first)
    panel._on_update(None)
    old_confirm = panel._approval_frame.buttons()[0].clicked_fn
    panel._handle_ui_event(first)
    assert len(panel._approval_frame.buttons()) == 2
    panel._handle_ui_event(second)
    panel._on_update(None)
    assert first["decision"].is_set() and not first["approved"]
    assert panel._pending_approval is second
    assert len(panel._approval_frame.buttons()) == 2
    old_confirm()
    panel._handle_ui_event({"kind": "approval_finished", "approval": first})
    assert panel._pending_approval is second and not second["decision"].is_set()
    assert len(panel._approval_frame.buttons()) == 2


def test_expired_approval_cannot_be_confirmed_even_before_worker_wakes(panel):
    approval = request(panel)
    panel._handle_ui_event(approval)
    panel._on_update(None)
    callback = panel._approval_frame.buttons()[0].clicked_fn
    panel.clock.monotonic = lambda: approval["expires_at"] + .1
    callback()
    assert approval["decision"].is_set() and not approval["approved"]
    assert approval["reason"] == "timeout"
    assert not panel._approval_frame.visible


def test_worker_timeout_finishes_request_and_delayed_ui_event_never_adds_buttons(panel):
    result = []
    worker = threading.Thread(target=lambda: result.append(panel._request_operator_confirmation("move", {})))
    worker.start()
    approval = panel._ui_events.get(timeout=1)
    worker.join(1)
    assert not worker.is_alive() and result == [False]
    panel._handle_ui_event(approval)
    panel._on_update(None)
    assert panel._ui_events.empty()
    assert not panel._approval_frame.buttons() and panel._pending_approval is None


@pytest.mark.parametrize("finish", ["timeout", "hidden", "failed", "complete", "references_cleared"])
def test_pending_controls_are_cleaned_for_each_request_exit(panel, finish):
    approval = request(panel)
    panel._handle_ui_event(approval)
    panel._on_update(None)
    if finish == "timeout":
        panel.clock.monotonic = lambda: approval["expires_at"] + 1
        panel._on_update(None)
    elif finish == "hidden":
        panel._overlay.visible = False
        panel._on_update(None)
    elif finish == "references_cleared":
        panel._clear_ui_references()
    else:
        panel._handle_ui_event({"kind": finish})
    assert approval["decision"].is_set() and not approval["approved"]
    assert panel._pending_approval is None
    if panel._approval_frame is not None:
        assert not panel._approval_frame.visible
        panel._on_update(None)
        assert not panel._approval_frame.buttons()


def test_replacement_before_deferred_cleanup_does_not_clear_the_new_request(panel):
    first, second = request(panel), request(panel)
    panel._handle_ui_event(first)
    panel._on_update(None)
    panel._approval_frame.buttons()[1].click()
    # The next approval can arrive before the scheduled clear. One update
    # must build only the new request, without reviving the old controls.
    panel._handle_ui_event(second)
    panel._on_update(None)
    assert panel._pending_approval is second
    assert len(panel._approval_frame.buttons()) == 2
    panel._approval_frame.buttons()[0].click()
    assert second["approved"] and not first["approved"]
