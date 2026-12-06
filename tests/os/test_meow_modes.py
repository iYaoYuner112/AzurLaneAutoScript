"""短猫三模式分派（对齐 AP master 的顺序）与 StayInZone。

AP master 的 run_meowfficer_farming_once 按这个顺序选模式：
1. 指定海域 + StayInZone 关 → 传统单一指定海域（战略搜索）
2. 指定海域 + StayInZone 开 → 停留该海域循环搜索
3. 没指定海域 → 随机海域搜索
StayInZone 开着但指定海域为 0 时，回退到随机海域搜索（并告警）。
"""

from types import SimpleNamespace

from module.os.tasks.meowfficer_farming import OpsiMeowfficerFarming


class DispatchStub:
    def __init__(self, target_zone, stay, resume_ran=False):
        self.config = SimpleNamespace(
            OpsiMeowfficerFarming_TargetZone=target_zone,
            OpsiMeowfficerFarming_StayInZone=stay)
        self.calls = []
        self.resume_ran = resume_ran
        self.resume_calls = []

    def name_to_zone(self, value):
        return SimpleNamespace(zone_id=value)

    def _meow_resume_event_once(self, zone):
        self.resume_calls.append(zone.zone_id)
        return self.resume_ran

    def _meow_handle_traditional_zone(self, zone):
        self.calls.append(('traditional', zone.zone_id))

    def _meow_handle_stay_in_zone(self, zone, fresh_ap=None):
        self.calls.append(('stay', zone.zone_id, fresh_ap))

    def _meow_handle_normal_search(self):
        self.calls.append(('normal', None))

    _meow_dispatch = OpsiMeowfficerFarming._meow_dispatch


def test_target_zone_without_stay_uses_traditional():
    stub = DispatchStub(target_zone=44, stay=False)
    stub._meow_dispatch()
    assert stub.calls == [('traditional', 44)]


def test_target_zone_with_stay_keeps_searching_the_zone():
    stub = DispatchStub(target_zone=44, stay=True)
    stub._meow_dispatch()
    assert stub.calls == [('stay', 44, None)]


def test_stay_in_zone_receives_reusable_reading():
    """决策首读要透传给 StayInZone 分支，否则复用无从谈起。"""
    stub = DispatchStub(target_zone=44, stay=True)
    stub._meow_dispatch(fresh_ap=(1695, 142))
    assert stub.calls == [('stay', 44, (1695, 142))]


def test_traditional_mode_ignores_reusable_reading():
    """传统单一海域模式每轮都要重新进海域，读数没有复用价值。"""
    stub = DispatchStub(target_zone=44, stay=False)
    stub._meow_dispatch(fresh_ap=(1695, 142))
    assert stub.calls == [('traditional', 44)]


def test_no_target_zone_uses_random_zone_search():
    stub = DispatchStub(target_zone=0, stay=False)
    stub._meow_dispatch()
    assert stub.calls == [('normal', None)]


def test_stay_without_target_zone_falls_back_to_random_search():
    stub = DispatchStub(target_zone=0, stay=True)
    stub._meow_dispatch()
    assert stub.calls == [('normal', None)]


def test_target_zone_modes_resume_the_pending_event_first():
    """指定海域的两种模式都在搜索前尝试续查上次没处理完的事件。"""
    traditional = DispatchStub(target_zone=44, stay=False)
    traditional._meow_dispatch()
    assert traditional.resume_calls == [44]

    stay = DispatchStub(target_zone=44, stay=True)
    stay._meow_dispatch()
    assert stay.resume_calls == [44]


def test_random_search_does_not_resume_without_a_target_zone():
    stub = DispatchStub(target_zone=0, stay=False)
    stub._meow_dispatch()
    assert stub.resume_calls == []


def test_resume_drops_the_reusable_reading():
    """续查可能消耗行动力：执行过续查后不能再拿旧的开工读数复用。"""
    stub = DispatchStub(target_zone=44, stay=True, resume_ran=True)
    stub._meow_dispatch(fresh_ap=(1695, 142))
    assert stub.calls == [('stay', 44, None)]


class ResumeStub:
    """只提供 _meow_resume_event_once 用到的海域、记录和操作。"""

    def __init__(self, zone_id=44, in_zone=True, hidden=True, in_map=True,
                 record_zone=44, valid=True):
        self.zone = SimpleNamespace(zone_id=zone_id) if in_zone else None
        self.is_zone_name_hidden = hidden
        self.in_map = in_map
        self.record = None if record_zone is None else {
            'type': 'akashi', 'zone': record_zone, 'node': 'D4'}
        self.valid = valid
        self.config = SimpleNamespace(OpsiFleet_Fleet=2)
        self.fleets = []
        self.resumed = []
        self.cleared = 0

    def is_in_map(self):
        return self.in_map

    def _read_pending_map_event(self):
        return self.record

    def _pending_event_valid(self, state):
        return self.valid

    def _clear_pending_map_event(self):
        self.cleared += 1
        self.record = None

    def fleet_set(self, fleet):
        self.fleets.append(fleet)

    def _resume_pending_map_event(self, drop=None, *, allow_forced_move=True):
        self.resumed.append(allow_forced_move)

    _meow_resume_event_once = OpsiMeowfficerFarming._meow_resume_event_once


def test_resume_runs_in_the_configured_zone_without_forced_move():
    """短猫续查只做全图扫描，不升级挪舰队（AP 同样没有短猫 L2）。"""
    stub = ResumeStub()
    assert stub._meow_resume_event_once(SimpleNamespace(zone_id=44)) is True
    assert stub.fleets == [2]
    assert stub.resumed == [False]


def test_resume_skips_outside_the_target_zone():
    stub = ResumeStub(zone_id=22)
    assert stub._meow_resume_event_once(SimpleNamespace(zone_id=44)) is False
    assert stub.resumed == []


def test_resume_skips_when_not_in_map():
    stub = ResumeStub(in_map=False)
    assert stub._meow_resume_event_once(SimpleNamespace(zone_id=44)) is False
    assert stub.resumed == []


def test_resume_ignores_a_record_from_another_zone():
    """别的海域的旧记录不在这里扫：不动、也不清，交给对应的海域处理。"""
    stub = ResumeStub(record_zone=22)
    assert stub._meow_resume_event_once(SimpleNamespace(zone_id=44)) is False
    assert stub.resumed == []
    assert stub.cleared == 0


def test_resume_clears_an_invalid_record():
    stub = ResumeStub(valid=False)
    assert stub._meow_resume_event_once(SimpleNamespace(zone_id=44)) is False
    assert stub.cleared == 1
    assert stub.resumed == []


def test_resume_is_tried_only_once_per_task_activation():
    """首次没在目标海域就放弃；后续轮次到位了也不再补，避免每轮滞留。"""
    stub = ResumeStub(zone_id=22)
    target = SimpleNamespace(zone_id=44)
    assert stub._meow_resume_event_once(target) is False
    stub.zone = SimpleNamespace(zone_id=44)
    assert stub._meow_resume_event_once(target) is False
    assert stub.resumed == []
