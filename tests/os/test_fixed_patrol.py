"""强制移动（侵蚀一）的边界锁定。

对齐 AzurPilot 的强制移动：L0/L1 只换队读雷达、一支舰队都不挪；L2 才逐队挪动
舰队并整图重扫。要不要挪分两种——雷达上看到问号却到不了的必须挪（与行动力无关），
全队雷达都没线索时才看当前行动力（大于 7 才挪，否则留给下一轮练级）。

这里锁定开关读取、编排分支和候选落点的生成规则。
"""

from types import SimpleNamespace

from module.exception import GameStuckError, GameTooManyClickError, MapWalkError, RequestHumanTakeover
from module.os.map import ALREADY_SOLVED_MAP_EVENTS, OSMap
from tests.os.pending_event_stub import PendingEventStub, SirenRoundStub


class SwitchStub:
    """只提供 `_forced_move_enabled` 需要的属性。"""

    def __init__(self, value):
        self.config = SimpleNamespace(
            OpsiHazard1Leveling_ExecuteFixedPatrolScan=value,
            cross_get=lambda keys, default=None: default)


def enabled(value):
    return OSMap._forced_move_enabled(SwitchStub(value))


def test_switch_reads_bool():
    """新配置是复选框，直接读布尔值。"""
    assert enabled(True) is True
    assert enabled(False) is False


def test_switch_reads_string_values():
    """配置文件里读出来的字符串也要认。"""
    for value in ('true', 'TRUE', '1', '2', '3'):
        assert enabled(value) is True, value
    for value in ('false', 'False', '0', ''):
        assert enabled(value) is False, value


def test_switch_accepts_legacy_levels():
    """旧版等级配置：0=关闭，1/2/3 都视为开启。"""
    assert enabled(0) is False
    for level in (1, 2, 3):
        assert enabled(level) is True, level
    assert enabled(None) is False


class ScanStub:
    """只提供 `execute_fixed_patrol_scan` 需要的属性。"""

    # 阈值取真实实现，避免测试和代码各写一份
    _FIXED_PATROL_L2_AP = OSMap._FIXED_PATROL_L2_AP

    def __init__(self, enabled=True, radar_solved=False, current_ap=0,
                 unreachable=False, has_grids=True, hazard_level=1, is_port=False):
        self.config = SimpleNamespace(
            OpsiFleet_Fleet=1,
            temporary=lambda **kwargs: SimpleNamespace(recover=lambda: None),
        )
        self.zone = SimpleNamespace(is_port=is_port, hazard_level=hazard_level)
        self.map = SimpleNamespace(grids=[object()] if has_grids else [])
        self._in_forced_recovery = False
        self.enabled = enabled
        self.radar_solved = radar_solved
        self.current_ap = current_ap
        self.unreachable = unreachable
        self.ap_reads = 0
        self.move_calls = 0
        self.scan_calls = 0
        self.fleet_sets = []
        self._solved_map_event = set()
        self._solved_fleet_mechanism = False
        self._question_unreachable = False

    def map_init(self, map_=None):
        pass

    def _forced_move_enabled(self):
        return self.enabled

    def _is_meowfficer_task(self):
        return OSMap._is_meowfficer_task(self)

    def clear_question_any_fleet(self, drop=None, rescan=True, skip_primary=False):
        # 真实实现会在清不掉时置位 `_question_unreachable`，这里直接给定
        self.scan_calls += 1
        self._question_unreachable = self.unreachable
        if self.radar_solved:
            self._solved_map_event.add('is_akashi')
            return True
        return False

    def _read_current_action_point(self):
        self.ap_reads += 1
        return self.current_ap

    def _move_fleets_and_rescan(self):
        self.move_calls += 1

    def fleet_set(self, index=1):
        self.fleet_sets.append(index)
        return True


def run_scan(**kwargs):
    stub = ScanStub(**kwargs)
    result = OSMap.execute_fixed_patrol_scan(stub)
    return stub, result


def test_switch_off_does_nothing():
    """开关关闭 -> 什么都不做，连行动力都不去查。"""
    stub, result = run_scan(enabled=False)
    assert result is False
    assert stub.scan_calls == 0
    assert stub.ap_reads == 0
    assert stub.move_calls == 0
    assert stub.fleet_sets == []


def test_solved_during_zero_move_scan_skips_l2():
    """零移动检索就找到了事件 -> 直接结束，不查行动力也不挪舰队。"""
    stub, result = run_scan(radar_solved=True)
    assert result is True
    assert stub.scan_calls == 1
    assert stub.ap_reads == 0
    assert stub.move_calls == 0
    assert stub.fleet_sets == [1]


def test_skips_when_no_map_grids():
    """地图数据没读出来 -> 跳过，别在空地图上乱点。"""
    stub, result = run_scan(has_grids=False)
    assert result is False
    assert stub.scan_calls == 0
    assert stub.move_calls == 0
    assert stub.fleet_sets == []


def test_no_zone_guard_matches_ap_master():
    """AP master 的入口没有海域守卫：别的海域照样按 AP 判断进入 L2（落点不存在时
    `_move_fleet_to_patrol` 会自行跳过，不会乱挪）。"""
    for hazard_level in (2, 5):
        stub, result = run_scan(hazard_level=hazard_level, current_ap=50)
        assert result is False
        assert stub.scan_calls == 1
        assert stub.move_calls == 1
    stub, result = run_scan(is_port=True, current_ap=50)
    assert result is False and stub.move_calls == 1


def test_moves_fleets_when_action_point_enough():
    """什么都没找到但当前行动力大于 7 -> 走一遍 L2 挪舰队。"""
    stub, _ = run_scan(current_ap=8)
    assert stub.ap_reads == 1
    assert stub.move_calls == 1


def test_keeps_farming_when_action_point_low():
    """当前行动力不够 -> 不挪舰队，留给下一轮正常练级。"""
    for current_ap in (0, 5, 7):
        stub, _ = run_scan(current_ap=current_ap)
        assert stub.ap_reads == 1, current_ap
        assert stub.move_calls == 0, current_ap


def test_seen_but_unreachable_moves_regardless_of_action_point():
    """看到问号却点不到 -> 不看行动力，直接挪舰队：已看见的事件不能放跑。"""
    for current_ap in (0, 3, 7):
        stub, _ = run_scan(current_ap=current_ap, unreachable=True)
        assert stub.ap_reads == 0, current_ap
        assert stub.move_calls == 1, current_ap


def test_action_point_threshold_is_seven():
    """阈值就是 7：大于 7 才挪，等于 7 不挪。"""
    assert OSMap._FIXED_PATROL_L2_AP == 7
    stub, _ = run_scan(current_ap=7)
    assert stub.move_calls == 0
    stub, _ = run_scan(current_ap=8)
    assert stub.move_calls == 1


def test_primary_fleet_restored_after_scan():
    """无论走哪条分支，结束后都要复位主队。"""
    for kwargs in (dict(radar_solved=True), dict(current_ap=30), dict(current_ap=0)):
        stub, _ = run_scan(**kwargs)
        assert stub.fleet_sets == [1], kwargs


def test_radar_checked_goes_straight_to_l2():
    """radar_checked=True：调用方已读过雷达，入口直接进 L2，不再重复换队读一遍。"""
    stub = ScanStub(current_ap=0, unreachable=True)
    stub._question_unreachable = True
    result = OSMap.execute_fixed_patrol_scan(stub, radar_checked=True)
    assert result is False
    assert stub.scan_calls == 0
    # 已有"看见却够不着"的记录：不看行动力，直接挪舰队
    assert stub.ap_reads == 0
    assert stub.move_calls == 1
    assert stub.fleet_sets == [1]


def test_patrol_keeps_caller_record_across_l0():
    """override 调用方先记下"看见却够不着"，L0 换队读雷达清了一次，不能把结论弄丢。"""
    stub = ScanStub(current_ap=0)
    stub._question_unreachable = True       # 调用方进入巡逻前的记录
    result = OSMap.execute_fixed_patrol_scan(stub, override=True)
    assert result is False
    assert stub.scan_calls == 1             # L0 确实跑过（会把它清成 False）
    assert stub._question_unreachable is True
    assert stub.ap_reads == 0               # 记录还在 -> L2 不管行动力
    assert stub.move_calls == 1


def make_grid(location, **flags):
    attrs = dict(
        is_land=False, is_enemy=False, is_siren=False, is_boss=False,
        is_fortress=False, is_mechanism_block=False, is_fleet=False,
    )
    attrs.update(flags)
    return SimpleNamespace(location=location, **attrs)


class MapStub:
    """只提供 `_fixed_patrol_candidate_grids` 需要的映射行为。"""

    def __init__(self, grids):
        self._grids = {grid.location: grid for grid in grids}

    def __contains__(self, location):
        return location in self._grids

    def __getitem__(self, location):
        return self._grids[location]


class CandidateStub:
    """只提供 `_fixed_patrol_candidate_grids` 需要的属性。"""

    def __init__(self, grids):
        self.map = MapStub(grids)


def candidate_locations(grids, target_loc, occupied=None):
    stub = CandidateStub(grids)
    grids_ = OSMap._fixed_patrol_candidate_grids(stub, target_loc, occupied)
    return [grid.location for grid in grids_]


def test_candidates_start_from_target_and_skip_blocked_grids():
    """目标格排第一，陆地/敌人/塞壬/要塞/舰队占着的格子都要跳过。"""
    grids = [
        make_grid((2, 0)),
        make_grid((2, 1), is_land=True),
        make_grid((2, 2)),
        make_grid((1, 1)),
        make_grid((3, 1), is_fleet=True),
        make_grid((1, 2), is_enemy=True),
        make_grid((3, 2), is_siren=True),
        make_grid((1, 0)),
        make_grid((3, 0), is_fortress=True),
        make_grid((2, 3), is_mechanism_block=True),
        make_grid((2, 11)),
        make_grid((2, 12)),
    ]
    assert candidate_locations(grids, (2, 0)) == [(2, 0), (2, 2), (1, 1), (1, 0), (2, 11), (2, 12)]


def test_candidates_skip_missing_and_occupied_grids():
    """地图上没有的格子、以及已给占位清单里的格子都要跳过。"""
    grids = [
        make_grid((2, 0)),
        make_grid((2, 2)),
        make_grid((1, 1)),
        make_grid((2, 11)),
        make_grid((2, 12)),
    ]
    assert candidate_locations(grids, (2, 0)) == [(2, 0), (2, 2), (1, 1), (2, 11), (2, 12)]
    assert candidate_locations(grids, (2, 0), {(2, 0), (2, 2)}) == [(1, 1), (2, 11), (2, 12)]


def test_candidates_fall_back_to_far_rows_when_nothing_else():
    """目标附近全被占 -> 退到几行之外的同列落点，别返回空。"""
    grids = [
        make_grid((2, 0), is_land=True),
        make_grid((2, 1), is_land=True),
        make_grid((2, 2), is_land=True),
        make_grid((1, 1), is_land=True),
        make_grid((3, 1), is_land=True),
        make_grid((1, 2), is_land=True),
        make_grid((3, 2), is_land=True),
        make_grid((1, 0), is_land=True),
        make_grid((3, 0), is_land=True),
        make_grid((2, 3), is_land=True),
        make_grid((2, 11)),
        make_grid((2, 12)),
    ]
    assert candidate_locations(grids, (2, 0)) == [(2, 11), (2, 12)]


def test_solved_events_constant_is_used():
    """编排里判定“事件已解决”用的是共享常量，别写死字符串。"""
    assert 'is_akashi' in ALREADY_SOLVED_MAP_EVENTS


# ---- L0（换队读雷达）对齐 AP：有问号才清、清完立刻重扫捞事件 ----

class L0Stub:
    """只提供 `clear_question_any_fleet`（L0）需要的属性。"""

    def __init__(self, questions, reveal_on=None, failing_fleets=None):
        self.config = SimpleNamespace(OpsiFleet_Fleet=1)
        self.zone = SimpleNamespace(is_port=False)
        self.questions = questions            # {fleet: 问号格子 or None}
        self.reveal_on = reveal_on            # 清问号后重扫命中的事件；None 表示没命中
        self.failing_fleets = failing_fleets or {}  # {fleet: 切换/读雷达时抛出的异常}
        self.events = []
        self.current = None
        self._solved_map_event = set()
        self._solved_fleet_mechanism = False
        self._question_unreachable = False
        self.device = SimpleNamespace(
            image=None, screenshot=lambda: self.events.append('screenshot'))
        self.radar = SimpleNamespace(
            predict_question=lambda image, in_port: self.questions.get(self.current))

    def _set_fixed_patrol_fleet(self, fleet):
        self.current = fleet
        self.events.append(f'check{fleet}')
        error = self.failing_fleets.get(fleet)
        if error is not None:
            raise error
        return True

    def fleet_set(self, fleet):
        self.current = fleet
        self.events.append(f'set{fleet}')

    def clear_question(self, drop=None):
        self.events.append(f'clear{self.current}')

    def map_rescan_once(self, rescan_mode='full', drop=None):
        self.events.append('rescan')
        if self.reveal_on:
            self._solved_map_event = set(self.reveal_on)


def test_l0_does_not_run_clear_question_without_a_question():
    """雷达上没有问号就不走清除流程，也不重扫（对齐 AP 的先看雷达）。"""
    stub = L0Stub({})
    assert OSMap.clear_question_any_fleet(stub) is False
    assert not any(e.startswith('clear') for e in stub.events)
    assert 'rescan' not in stub.events
    # 4 支舰队都检查过，最后复位主队
    assert stub.events.count('screenshot') == 4
    assert stub.events[-1] == 'set1'


def test_l0_rescans_after_clearing_a_plain_question():
    """清掉普通问号后立刻整图重扫一次，把被遮挡的事件捞出来。"""
    stub = L0Stub({1: (4, 0), 2: None, 3: None, 4: None})
    assert OSMap.clear_question_any_fleet(stub) is False
    assert stub.events.count('clear1') == 1
    assert stub.events.count('rescan') == 1
    # 重扫只发生在清过问号之后
    assert stub.events.index('clear1') < stub.events.index('rescan')


def test_l0_rescan_hit_stops_before_moving_any_fleet():
    """重扫才显现的事件命中就停止，不再检查后续舰队（也就不会进 L2 挪舰队）。"""
    stub = L0Stub({1: (4, 0)}, reveal_on={'is_akashi'})
    assert OSMap.clear_question_any_fleet(stub) is True
    assert 'is_akashi' in stub._solved_map_event
    assert 'check2' not in stub.events
    assert 'check3' not in stub.events


def test_l0_skips_a_fleet_that_fails_to_switch():
    """某队切换卡死或连点保护只跳过这一队（对齐 AzurPilot），后面的舰队照常检查。"""
    from module.exception import GameStuckError, GameTooManyClickError
    stub = L0Stub({}, failing_fleets={
        2: GameStuckError('Wait too long'),
        3: GameTooManyClickError('Too many click for a button'),
    })
    assert OSMap.clear_question_any_fleet(stub) is False
    # 只有正常的 1、4 队读了雷达，失败的 2、3 队被跳过
    assert stub.events.count('screenshot') == 2
    assert 'check2' in stub.events and 'check3' in stub.events
    assert stub.events[-1] == 'set1'


def test_l0_skips_on_generic_radar_error():
    """普通识别异常也只跳过该队，不打断整轮巡逻。"""
    from module.exception import MapDetectionError
    stub = L0Stub({}, failing_fleets={2: MapDetectionError('bad frame')})
    assert OSMap.clear_question_any_fleet(stub) is False
    assert stub.events.count('screenshot') == 3


def test_l0_does_not_swallow_task_switch():
    """任务切换（TaskEnd）必须上抛，不能被逐队兜底吞掉。"""
    from module.config.config import TaskEnd
    stub = L0Stub({}, failing_fleets={2: TaskEnd()})
    raised = False
    try:
        OSMap.clear_question_any_fleet(stub)
    except TaskEnd:
        raised = True
    assert raised


def test_l0_skip_primary_leaves_the_primary_record_alone():
    """主队雷达调用方已读过：L1 只查 2~4 队，且不能清掉主队的"看见却够不着"记录。

    主队那一遍已经把记录置 True，这里再重置就等于把结论丢了，L2 会以为没线索。
    """
    stub = L0Stub({1: (4, 0), 2: None, 3: None, 4: None})
    stub._question_unreachable = True
    assert OSMap.clear_question_any_fleet(
        stub, rescan=False, skip_primary=True) is False
    # 只查其它三队，主队既不换队读雷达也不再清一遍
    assert 'check1' not in stub.events and 'clear1' not in stub.events
    assert {'check2', 'check3', 'check4'} <= set(stub.events)
    assert stub._question_unreachable is True
    assert stub.events[-1] == 'set1'


def test_l0_rescan_off_keeps_the_radar_reads_only():
    """rescan=False：清完普通问号不再整图重扫（调用方本轮已自己重扫过）。"""
    stub = L0Stub({1: (4, 0), 2: None, 3: None, 4: None})
    assert OSMap.clear_question_any_fleet(stub, rescan=False) is False
    assert 'clear1' in stub.events
    assert 'rescan' not in stub.events
    # 4 队照样全部检查
    assert {'check1', 'check2', 'check3', 'check4'} <= set(stub.events)


# ---- 短猫绝不走共享 L2（对齐 AP master）----

def test_shared_fixed_patrol_skips_meowfficer():
    stub = ScanStub(enabled=True)
    stub.config.task = SimpleNamespace(command='OpsiMeowfficerFarming')
    result = OSMap.execute_fixed_patrol_scan(stub)
    assert result is False
    assert stub.move_calls == 0
    assert stub.scan_calls == 0
    assert stub.ap_reads == 0


def test_meowfficer_detected_directly_and_when_proxied():
    from module.os.tasks.task_context import OpsiTaskContext
    stub = ScanStub(enabled=True)
    stub.config.task = SimpleNamespace(command='OpsiMeowfficerFarming')
    assert OSMap._is_meowfficer_task(stub) is True

    stub.config.task = SimpleNamespace(command='OpsiScheduling')
    assert OSMap._is_meowfficer_task(stub) is False

    # 智能调度代理短猫时，身份在 task context 里，config.task 是子任务自己
    stub.config._opsi_context = OpsiTaskContext(
        parent_task='OpsiScheduling', current_task='OpsiMeowfficerFarming')
    assert OSMap._is_meowfficer_task(stub) is True


def test_meowfficer_guard_missing_config_does_not_crash():
    """老配置/替身没有 task 属性时也不能炸（保持向后兼容）。"""
    stub = ScanStub(enabled=True)
    assert OSMap._is_meowfficer_task(stub) is False


# ---- 事件不可达兜底（对齐 AP master：换其他舰队 → 仍不行则强制移动）----

class RecoveryStub:
    def __init__(self, rotation_succeeds=False, meow=False):
        self.config = SimpleNamespace(
            temporary=lambda **kwargs: SimpleNamespace(recover=lambda: None))
        self._unreachable_event_nodes = set()
        self._rotation_succeeds = rotation_succeeds
        self._meow = meow
        self.patrol_calls = 0
        self.patrol_overrides = []
        self._question_unreachable = False

    def _is_meowfficer_task(self):
        return self._meow

    def _goto_akashi_with_other_fleets(self, drop=None):
        return self._rotation_succeeds

    def execute_fixed_patrol_scan(self, override=False, radar_checked=False):
        self.patrol_calls += 1
        self.patrol_overrides.append(override)

    _mark_event_unreachable = OSMap._mark_event_unreachable
    _recover_unreachable_akashi = OSMap._recover_unreachable_akashi


def test_unreachable_akashi_rotation_succeeds_without_patrol():
    stub = RecoveryStub(rotation_succeeds=True)
    assert OSMap._recover_unreachable_akashi(stub, None, 'B7') is True
    assert stub.patrol_calls == 0


def test_unreachable_akashi_falls_back_to_patrol_once_per_round():
    stub = RecoveryStub(rotation_succeeds=False)
    assert OSMap._recover_unreachable_akashi(stub, None, 'B7') is False
    assert stub.patrol_calls == 1
    # 事件已经看见：绕过强制移动开关和行动力门槛，不能白白放跑
    assert stub.patrol_overrides == [True]
    assert stub._question_unreachable is True
    assert 'B7' in stub._unreachable_event_nodes
    # 同一格在本轮重扫里不再重复触发大规模挪舰队
    assert OSMap._recover_unreachable_akashi(stub, None, 'B7') is False
    assert stub.patrol_calls == 1


def test_unreachable_akashi_fallback_skipped_for_meowfficer():
    stub = RecoveryStub(rotation_succeeds=False, meow=True)
    assert OSMap._recover_unreachable_akashi(stub, None, 'B7') is False
    assert stub.patrol_calls == 0


def test_mark_event_unreachable_rebinds_instead_of_leaking():
    a = RecoveryStub()
    b = RecoveryStub()
    a._mark_event_unreachable('B7')
    assert a._unreachable_event_nodes == {'B7'}
    assert b._unreachable_event_nodes == set()


def test_radar_question_to_local_returns_none_without_a_question():
    stub = SimpleNamespace(
        device=SimpleNamespace(image=None), zone=SimpleNamespace(is_port=False),
        radar=SimpleNamespace(predict_question=lambda image, in_port: None))
    assert OSMap._radar_question_to_local(stub) is None


def test_fallback_patrol_not_blocked_by_other_solved_events():
    """_solved_map_event 的门槛在调用方，入口本身不再拦（AP master 同款）。"""
    stub = ScanStub(enabled=True, current_ap=50)
    stub._solved_map_event = {'is_logging_tower'}
    assert OSMap.execute_fixed_patrol_scan(stub) is False
    assert stub.move_calls == 1


# ---- 装置不可达：换其他舰队点（对齐 AP master 的效果）----

class _TempContext:
    """`config.temporary()` 的最小替身：既能 with，也能 recover。"""

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def recover(self):
        pass


class DeviceRotationStub:
    def __init__(self, reachable_fleet=None, event_fleets=()):
        self.config = SimpleNamespace(temporary=lambda **kwargs: _TempContext())
        self._reachable = reachable_fleet
        self._events = set(event_fleets)
        self._current = 1
        self.fleet_events = []
        self.device_states = []
        self.walk_calls = 0
        self.device = SimpleNamespace(image=None, screenshot=lambda: None,
                                      click=lambda grid: None)
        self.view = SimpleNamespace(
            predict=lambda: None,
            select=lambda **kwargs: [SimpleNamespace(is_scanning_device=True)])

    @property
    def fleet_selector(self):
        outer = self
        return SimpleNamespace(get=lambda: outer._current)

    def fleet_set(self, fleet):
        self._current = fleet
        self.fleet_events.append(fleet)
        return True

    def update_os(self):
        pass

    def wait_until_walk_stable(self, **kwargs):
        self.walk_calls += 1
        reached = self._current == self._reachable
        # 真实现：只有装置剧情被认出来才置位，'event' 本身不算到达
        self.is_siren_device_confirmed = reached
        return 'event' if (reached or self._current in self._events) else 'timeout'

    def _set_device_state(self, state):
        self.device_states.append(state)

    _goto_scanning_device_with_other_fleets = OSMap._goto_scanning_device_with_other_fleets


def test_device_rotation_reaches_with_another_fleet():
    stub = DeviceRotationStub(reachable_fleet=3)
    assert OSMap._goto_scanning_device_with_other_fleets(stub, None) is True
    assert stub.device_states == ['DEVICE_DIALOG_OPEN']
    # 结束时恢复原舰队
    assert stub.fleet_events[-1] == 1


def test_device_rotation_fails_and_restores_original_fleet():
    stub = DeviceRotationStub(reachable_fleet=None)
    assert OSMap._goto_scanning_device_with_other_fleets(stub, None) is False
    assert stub.fleet_events[-1] == 1
    assert stub.walk_calls == 3      # 除了原舰队，另外三队都试过


def test_device_rotation_needs_the_dialog_not_an_event():
    """每队路上都开了场战斗（walk 回 'event'）但装置对话没弹出：四队都得试完。

    旧判据 `'event' in result` 会在第二队就收队回去跑自律，装置其实一次没被用掉。
    """
    stub = DeviceRotationStub(reachable_fleet=None, event_fleets=(2, 3, 4))
    assert OSMap._goto_scanning_device_with_other_fleets(stub, None) is False
    assert stub.walk_calls == 3
    assert stub.device_states == []   # 一次也没进"对话已开"状态


# ---- clear_question 的 _question_unreachable 语义（对齐 AP master）----
#
# 用户实测场景：问号点过去开的是普通剧情事件（3 选项 + 奖励），wait 返回 'event'。
# 旧实现把它标成 question_unreachable → L2 无视行动力去挪舰队追一个已经消失的问号。
# master 的语义：只有 3 次尝试都看到问号却没清掉才置位。

class _FakeGrid:
    def __init__(self):
        self.str = 'B4'
        self.location = (1, 3)
        self.is_logging_tower = False
        self.is_scanning_device = False

    def predict(self):
        pass


class _ClearView:
    """`_update_question_view` 只遍历格子刷舰队位置，这里给一个当前舰队格。"""

    def __init__(self, fleet_visible=True):
        self._fleet_visible = fleet_visible
        self.cells = [SimpleNamespace(
            is_current_fleet=fleet_visible, is_fleet=fleet_visible,
            predict_current_fleet=lambda: fleet_visible)]

    def __iter__(self):
        return iter(self.cells)

    def predict(self):
        pass

    def show(self):
        pass

    def select(self, **kwargs):
        return SimpleNamespace(count=1 if self._fleet_visible else 0)


class ClearQuestionStub(PendingEventStub, SirenRoundStub):
    _should_skip_siren_research = OSMap._should_skip_siren_research
    _is_siren_research_enabled = OSMap._is_siren_research_enabled
    _siren_device_search_plan = OSMap._siren_device_search_plan
    _update_question_view = OSMap._update_question_view

    def __init__(self, predictions, walk_results=None, convert_error=False, fleet_visible=True,
                 confirmed_on_walk=False, siren_device_mode=None):
        self.config = SimpleNamespace(
            temporary=lambda **kwargs: _TempContext(),
            task=SimpleNamespace(command='OpsiHazard1Leveling'),
            cross_get=lambda keys, default=None: default)
        self.zone = SimpleNamespace(is_port=False)
        self._solved_map_event = set()
        self._question_unreachable = False
        self.events = []
        self.close_bar_calls = 0
        self.is_siren_device_confirmed = False
        self.siren_device_mode = siren_device_mode
        self._mode = siren_device_mode
        self.auto_search_calls = 0
        self.fleet_sets = []
        self._confirmed_on_walk = confirmed_on_walk
        self._predictions = list(predictions or [])
        self._walk_results = list(walk_results or [])
        self._convert_error = convert_error
        self._fleet_visible = fleet_visible
        self.device = SimpleNamespace(image=None, screenshot=lambda: None,
                                      click=lambda grid: self.events.append('click'))
        self.radar = SimpleNamespace(
            predict_question=lambda image, in_port: (
                self._predictions.pop(0) if self._predictions else None))
        self.view = _ClearView(fleet_visible)
        self.fleet_selector = SimpleNamespace(get=lambda: 2)

    def handle_info_bar(self):
        pass

    def _close_fleet_bar_if_open(self):
        self.close_bar_calls += 1
        return False

    def update_os(self):
        pass

    def convert_radar_to_local(self, grid):
        if self._convert_error:
            raise KeyError('out of view')
        return _FakeGrid()

    def wait_until_walk_stable(self, **kwargs):
        # 模拟真实 story_skip：识别到装置剧情会置位 is_siren_device_confirmed
        if self._confirmed_on_walk:
            self.is_siren_device_confirmed = True
            self.siren_device_mode = self._mode
        return self._walk_results.pop(0) if self._walk_results else 'timeout'

    def os_auto_search_run(self, drop=None):
        self.auto_search_calls += 1

    def fleet_set(self, fleet):
        self.fleet_sets.append(fleet)
        return True

    def _os_camera_recover_to_fleet(self, fleet=None):
        self.events.append('recover')
        return True

    clear_question = OSMap.clear_question


def test_story_event_from_question_is_not_marked_unreachable():
    """问号开成普通剧情并消费掉：不能标 unreachable，否则 L2 会去追已消失的问号。"""
    stub = ClearQuestionStub(predictions=[(0, -1), None], walk_results=['event'])
    assert OSMap.clear_question(stub) is False
    assert stub._question_unreachable is False
    assert stub.events == ['click']
    # 点击可能落在舰队栏上：行军后必须收起，否则后续问号/装置操作被挡住
    assert stub.close_bar_calls == 1


def test_all_attempts_failed_marks_unreachable():
    """3 次都看到问号却没清掉（相邻双舰队机关）：置位，交给 L2。"""
    stub = ClearQuestionStub(
        predictions=[(0, -1), (0, -1), (0, -1), (0, -1)],
        walk_results=['timeout', 'timeout', 'timeout'])
    assert OSMap.clear_question(stub) is False
    assert stub._question_unreachable is True


def test_out_of_view_question_recovers_camera_without_unreachable():
    stub = ClearQuestionStub(predictions=[(0, -1), None], convert_error=True,
                             fleet_visible=False)
    assert OSMap.clear_question(stub) is False
    assert stub._question_unreachable is False
    assert 'recover' in stub.events


def test_clear_question_keeps_an_earlier_unreachable_record():
    """这一遍雷达没看到问号，也不能抹掉上一遍留下的"看见却够不着"。"""
    stub = ClearQuestionStub(predictions=[None])
    stub._question_unreachable = True
    assert OSMap.clear_question(stub) is False
    assert stub._question_unreachable is True


def test_no_question_on_radar_returns_false_cleanly():
    stub = ClearQuestionStub(predictions=[None])
    assert OSMap.clear_question(stub) is False
    assert stub._question_unreachable is False
    assert stub.events == []


def test_story_device_confirmed_solves_and_stops_patrol():
    """问号点过去开出信息收集装置（剧情已点完）：视为已解决，巡逻停止且不自律。"""
    stub = ClearQuestionStub(
        predictions=[(0, -1), None], walk_results=['event'],
        confirmed_on_walk=True, siren_device_mode='collected')
    assert OSMap.clear_question(stub) is True
    assert 'is_scanning_device' in stub._solved_map_event
    assert stub.auto_search_calls == 0      # collected 模式无需自律寻敌
    assert stub._question_unreachable is False


def test_story_device_unknown_mode_runs_auto_search_once():
    stub = ClearQuestionStub(
        predictions=[(0, -1), None], walk_results=['event'],
        confirmed_on_walk=True, siren_device_mode=None)
    assert OSMap.clear_question(stub) is True
    assert stub.auto_search_calls == 1
    assert 'is_scanning_device' in stub._solved_map_event


# ---- 挪队失败恢复后必须重新对焦（对齐 AzurPilot 的救场能力）----

class PatrolMoveStub:
    """只提供 `_try_fixed_patrol_move` 需要的属性；第一次点击后「走到一半卡住」。"""

    def __init__(self, click_fail_times=1, convert_fail_after_recover=False):
        self.events = []
        self.config = SimpleNamespace()
        self.device = SimpleNamespace(
            stuck_record_clear=lambda: None,
            click=lambda grid: self.events.append('click'),
        )
        self._click_fail = click_fail_times
        self._convert_fail_after_recover = convert_fail_after_recover
        self._clicks = 0
        self._recovered = False

    def focus_to(self, location):
        self.events.append('focus')

    def update(self):
        self.events.append('update')

    def convert_global_to_local(self, location):
        if self._recovered and self._convert_fail_after_recover:
            raise KeyError('out of sight')
        self.events.append('convert')
        return SimpleNamespace(location=location)

    def fleet_set(self, fleet):
        self.events.append('fleet')

    def wait_until_walk_stable(self, confirm_timer=None):
        self._clicks += 1
        if self._clicks <= self._click_fail:
            # 不是「超出移动范围」，而是走到一半卡住：值得恢复后重试
            raise MapWalkError('stuck')

    def _fixed_patrol_soft_recover(self):
        self.events.append('soft_recover')
        self._recovered = True
        return True

    def _fixed_patrol_app_restart(self):
        self.events.append('app_restart')
        return True


def try_patrol_move(**kwargs):
    stub = PatrolMoveStub(**kwargs)
    target = (2, 0)
    result = OSMap._try_fixed_patrol_move(stub, 1, SimpleNamespace(location=target), target)
    return stub, result


def test_move_recovers_by_refocusing_on_the_target():
    """恢复会把镜头丢在别处：必须重新 focus_to 再换算坐标，否则目标明明可达却被放弃。"""
    stub, result = try_patrol_move()
    assert result is True
    assert stub.events == [
        'focus', 'update', 'convert', 'click',
        'soft_recover', 'fleet', 'focus', 'update', 'convert', 'click',
    ]


def test_move_gives_up_when_target_lost_after_recovery():
    """重新对焦后仍然换算不到目标格 -> 放弃这个候选点，交给下一个备用落点。"""
    stub, result = try_patrol_move(convert_fail_after_recover=True)
    assert result is False
    assert stub.events.count('soft_recover') == 1
    assert stub.events.count('click') == 1


def test_out_of_range_candidate_is_dropped_without_recovery():
    """「超出移动范围」是落点本身的问题，恢复也救不回来：直接换下一个候选点。"""
    stub = PatrolMoveStub(click_fail_times=0)

    def out_of_range(confirm_timer=None):
        raise MapWalkError('walk_out_of_step')

    stub.wait_until_walk_stable = out_of_range
    result = OSMap._try_fixed_patrol_move(stub, 1, SimpleNamespace(location=(2, 0)), (2, 0))
    assert result is False
    assert stub.events == ['focus', 'update', 'convert', 'click']


# ---- 计划作战出意外也要继续重扫（否则这一轮的强制移动根本不会跑）----

class StrategicSearchStub:
    def __init__(self, error=None):
        self.error = error
        self.events = []

    def handle_ash_beacon_attack(self):
        self.events.append('ash')

    def os_auto_search_run(self, strategic=False):
        self.events.append('strategic_search')
        if self.error is not None:
            raise self.error

    def hp_reset(self):
        self.events.append('hp_reset')

    def hp_get(self):
        self.events.append('hp_get')

    def clear_question(self, drop=None):
        self.events.append('clear_question')

    def map_rescan(self):
        self.events.append('map_rescan')


def test_strategic_search_success_scans_the_map():
    stub = StrategicSearchStub()
    assert OSMap.run_strategic_search(stub) is True
    assert stub.events == [
        'ash', 'strategic_search', 'hp_reset', 'hp_get', 'map_rescan',
    ]


def test_strategic_search_unexpected_error_still_scans_the_map():
    """意外异常吞掉并返回 False：事件检索和强制移动照跑，不让一整轮白跑。"""
    stub = StrategicSearchStub(error=RuntimeError('map detection glitch'))
    assert OSMap.run_strategic_search(stub) is False
    assert 'map_rescan' in stub.events
    # 重扫前不再预读主队雷达，清问号交给同轮的固定巡逻
    assert 'clear_question' not in stub.events


def test_strategic_search_rethrows_task_and_recovery_errors():
    """框架已有处置方案的异常一律上抛，不能被当成「本轮搜索失败」继续点图。

    `TaskEnd` 是 `config.task_stop()` 抛的那个（自律被打断去切任务就是它），它**不是**
    `ScriptEnd` 的子类，所以必须单独列在放行清单里：漏掉它就会在被切走的画面上继续
    清问号 + 整图重扫，最后撞在一帧非地图上抛 MapDetectionError 把整次运行弄崩
    （2026-10-04 实跑踩过，见 UNSWALLOWABLE_ERRORS）。
    """
    from module.os.map import UNSWALLOWABLE_ERRORS
    for error_class in UNSWALLOWABLE_ERRORS:
        stub = StrategicSearchStub(error=error_class('switch'))
        try:
            OSMap.run_strategic_search(stub)
        except error_class:
            pass
        else:
            raise AssertionError(f'{error_class.__name__} was swallowed')
        assert 'map_rescan' not in stub.events


class L2RescanStub:
    """只提供 `_move_fleets_and_rescan`（L2）需要的属性；重扫时收到切任务信号。"""

    def __init__(self):
        self.config = SimpleNamespace(
            OpsiFleet_Fleet=1,
            temporary=lambda **kwargs: SimpleNamespace(recover=lambda: None))
        self._solved_map_event = set()
        self._solved_fleet_mechanism = False
        self.moves = []

    def _set_fixed_patrol_fleet(self, fleet):
        return True

    def clear_question(self, drop=None):
        pass

    def _move_fleet_to_patrol(self, fleet, target_loc):
        self.moves.append(fleet)
        return True

    def map_rescan(self, rescan_mode='full'):
        from module.config.config import TaskEnd
        raise TaskEnd('switch')


def test_l2_rescan_task_switch_is_not_swallowed():
    """L2 挪完一支队后整图重扫时来了切任务：立刻上抛，不能接着挪剩下三支。"""
    from module.config.config import TaskEnd
    stub = L2RescanStub()
    try:
        OSMap._move_fleets_and_rescan(stub)
    except TaskEnd:
        pass
    else:
        raise AssertionError('TaskEnd was swallowed by fixed patrol L2')
    assert stub.moves == [1]


class RescanGateStub:
    """只提供 `map_rescan()` 入口判定需要的属性，并记录它到底扫没扫。"""

    _RESCAN_TRIALS = OSMap._RESCAN_TRIALS

    def __init__(self, cl1_standalone=True, meowfficer_enabled=False, patrol_enabled=False,
                 is_port=False):
        self.config = SimpleNamespace(
            OpsiFleet_Fleet=1,
            is_task_enabled=lambda name: meowfficer_enabled if name == 'OpsiMeowfficerFarming' else False,
        )
        self.zone = SimpleNamespace(is_port=is_port)
        self.is_in_task_cl1_leveling = cl1_standalone
        self.is_in_task_explore = False
        self._forced_move_enabled_value = patrol_enabled
        self._solved_map_event = set()
        self._solved_fleet_mechanism = False
        self.rescans = 0

    def _forced_move_enabled(self):
        return self._forced_move_enabled_value

    def fleet_set(self, index=1):
        return True

    def map_rescan_once(self, rescan_mode='full', drop=None):
        # False = 这一遍没找到事件，`map_rescan` 就此收工，所以只会调用一次
        self.rescans += 1
        return False


def test_rescan_still_skipped_when_nothing_hunts_events():
    """独立侵蚀1、短猫关、强制移动也关：保持原取向，不为探索箱绕路。"""
    stub = RescanGateStub()
    assert OSMap.map_rescan(stub) is False
    assert stub.rescans == 0


def test_rescan_not_skipped_when_fixed_patrol_is_on():
    """强制移动开着就必须先做这次便宜的整图扫描，否则编排会直接跳进 50~90 秒的重流程。"""
    stub = RescanGateStub(patrol_enabled=True)
    assert OSMap.map_rescan(stub) is True
    assert stub.rescans == 1


def test_rescan_never_skipped_for_meowfficer_or_scheduling():
    """开了短猫、或者由智能调度代跑（不是独立侵蚀1）时照旧要扫。"""
    assert OSMap.map_rescan(RescanGateStub(meowfficer_enabled=True)) is True
    assert OSMap.map_rescan(RescanGateStub(cl1_standalone=False)) is True


def test_rescan_skipped_in_port():
    stub = RescanGateStub(patrol_enabled=True, is_port=True)
    assert OSMap.map_rescan(stub) is False
    assert stub.rescans == 0


class RecoverStub:
    """固定移动的两处恢复逻辑（软恢复 / 重启游戏）需要的最小对象。"""

    def __init__(self, error):
        self.error = error
        self.config = SimpleNamespace()
        self.device = SimpleNamespace(
            screenshot=lambda: None, app_stop=self._boom, app_start=lambda: None)

    def _boom(self):
        raise self.error

    def ui_ensure(self, page):
        raise self.error

    def map_init(self, map_=None):
        pass

    def update(self, *args, **kwargs):
        pass


def test_soft_recover_passes_control_flow_errors_up():
    """恢复失败如果是切任务/游戏没了/页面未知，必须上抛，不能回 False 继续点。"""
    from module.config.config import TaskEnd
    raised = False
    try:
        OSMap._fixed_patrol_soft_recover(RecoverStub(TaskEnd('switch')))
    except TaskEnd:
        raised = True
    assert raised


def test_soft_recover_still_swallows_a_bad_frame():
    """普通识别失败照旧本地兜住，别把一次黑帧升级成任务失败。"""
    assert OSMap._fixed_patrol_soft_recover(RecoverStub(RuntimeError('black frame'))) is False


def test_app_restart_passes_request_human_takeover_up():
    """重启游戏时登录不了（维护/弹窗）→ 交回框架做日志+推送+停机，不本地重试。"""
    from module.exception import RequestHumanTakeover
    raised = False
    try:
        OSMap._fixed_patrol_app_restart(RecoverStub(RequestHumanTakeover('maintenance')))
    except RequestHumanTakeover:
        raised = True
    assert raised


class L0StubRealFleetCheck(L0Stub):
    """改用真实的 `_set_fixed_patrol_fleet`，并让回读故意读不到刚切过去的舰队。"""

    _set_fixed_patrol_fleet = OSMap._set_fixed_patrol_fleet

    def __init__(self, questions, read_back=lambda fleet: 0, **kwargs):
        super().__init__(questions, **kwargs)
        self._read_back = read_back

    @property
    def fleet_selector(self):
        return SimpleNamespace(get=lambda: self._read_back(self.current))


def test_l0_still_reads_a_fleet_whose_switch_cannot_be_confirmed():
    """回读确认不上（读的是上一帧）时照样读这支舰队的雷达，不跳队（对齐 AP）。"""
    stub = L0StubRealFleetCheck({1: None, 2: (4, 0), 3: None, 4: None})
    assert OSMap.clear_question_any_fleet(stub) is False
    assert stub.events.count('set2') == 1
    assert stub.events.count('clear2') == 1
    assert stub.events.count('rescan') == 1


def test_l0_reads_every_fleet_even_when_no_read_back_matches():
    """四支舰队的回读全都对不上，雷达也一支都不能漏。"""
    stub = L0StubRealFleetCheck({})
    assert OSMap.clear_question_any_fleet(stub) is False
    assert stub.events.count('screenshot') == 4
