"""补票：AP 早就改掉、我们还在跑旧行为的五处大世界逻辑。

1. `nearest_task_cooling_down`：已过期的任务不能算"冷却中"（AP d43a1361e「修复大世界可能在
   某个任务死循环的问题」）。旧判据只有上界，把过去的 next_run 传给 `task_delay(target=…)`
   会让等待任务同轮立即重跑，而且返回值非 None 时隐秘/深渊/要塞根本不被唤起。
2. `os_map_goto_globe`：到了全球地图、但**没有可取消置顶的海域**时也要收工（AP edb9c11f1
   「修复全球地图等待卡死」）。旧写法要求至少取消成功过一次，否则 break 永不触发，只能撑到
   设备卡死检测重启游戏。
3. `OpsiDaily`：进不去的委托海域逐条延期并继续别的（AP 5979fc1cb）。延期记录留在内存里，
   到本轮结束就丢，不留配置项；连续撞上多少个都不会整轮放弃。
4. 短猫随机海域：没有可用海域时优雅收工（AP 30b5a2b7d），不再 `zones[0]` 报 IndexError。
5. 重扫点明石：`wait_until_walk_stable` 的稳定窗口按路程算（AP `1.5 + 0.6 * distance`，
   `count=4`）。固定 0.8 秒在远处的明石上会在舰队还在走的时候就说"没到"，接着白换一队
   再点、再换回来。
6. 港口委托卡死：连续无进展就中断本轮（AP 2458cb2af）。同一个港口连续 3 轮拿到委托却 0 战斗
   → 返回 0 收工；比 AP 多做一步：把 `_os_daily_mission_unavailable` 也置上，否则外层
   `os_daily` 会重新接委托再走一遍同样的三轮。
"""

from datetime import datetime, timedelta
from time import sleep
from types import SimpleNamespace

from module.map.map_base import location2node
from module.os.globe_operation import GlobeOperation, OSExploreError
from tests.os.pending_event_stub import PendingEventStub
from module.os.map import OSMap
from module.os.tasks.daily import OpsiDaily
from module.os.tasks.meowfficer_farming import OpsiMeowfficerFarming
from module.os_handler.mission import MissionHandler
from module.os_handler.os_status import OSStatus

NOW = datetime(2026, 10, 5, 12, 0, 0)
UPDATE = NOW + timedelta(hours=6)


def cooling(command='OpsiDaily', enable=True, next_run=None):
    task = SimpleNamespace(command=command, enable=enable,
                           next_run=next_run if next_run is not None else NOW + timedelta(minutes=10))
    return OSStatus.task_cooling_soon(task, NOW, UPDATE)


def test_due_task_is_not_a_cooldown():
    """这条就是 AP 修的那个死循环：已到期的任务不算冷却。"""
    assert cooling(next_run=NOW - timedelta(minutes=10)) is False
    assert cooling(next_run=NOW) is False


def test_task_ready_within_an_hour_is_a_cooldown():
    assert cooling(next_run=NOW + timedelta(minutes=10)) is True
    assert cooling(next_run=NOW + timedelta(minutes=59)) is True


def test_task_beyond_the_window_is_not_a_cooldown():
    assert cooling(next_run=NOW + timedelta(minutes=90)) is False


def test_daily_reset_task_is_not_a_cooldown():
    """排在日更点上的任务交给调度处理，不当冷却。"""
    assert cooling(next_run=UPDATE) is False


def test_only_the_four_opsi_tasks_can_block():
    assert cooling(command='OpsiExplore') is False
    assert cooling(command='OpsiMeowfficerFarming') is False
    for command in ('OpsiObscure', 'OpsiAbyssal', 'OpsiStronghold', 'OpsiDaily'):
        assert cooling(command=command) is True, command


def test_disabled_task_is_not_a_cooldown():
    assert cooling(enable=False) is False


class GlobeStub:
    """`os_map_goto_globe` 的两次循环：第一循环立刻认定已到全球地图。"""

    os_map_goto_globe = GlobeOperation.os_map_goto_globe

    def __init__(self, pinned_frames=0):
        self.pinned_frames = pinned_frames
        self.frames = 0
        self.loops = 0

    def loop(self, *args, **kwargs):
        self.loops += 1
        for _ in range(60):
            self.frames += 1
            # 生产代码里每帧之间隔着一张截图（约 0.5 秒），退出条件用的是 1 秒 + 次数双门槛，
            # 所以测试必须让时间真的往前走，否则会误判成"永远不退出"
            sleep(0.05)
            yield

    def is_in_globe(self):
        return True

    def is_zone_pinned(self):
        return False

    def handle_zone_pinned(self):
        return self.frames <= self.pinned_frames


def test_globe_return_breaks_without_any_unpin():
    """一个置顶都没有时也必须收工：旧写法会一路滑到设备卡死。"""
    stub = GlobeStub()
    stub.os_map_goto_globe()
    assert stub.loops == 2, stub.loops
    assert stub.frames < 30, stub.frames


def test_globe_return_still_finishes_after_unpinning():
    stub = GlobeStub(pinned_frames=3)
    stub.os_map_goto_globe()
    assert stub.loops == 2, stub.loops
    assert stub.frames < 30, stub.frames


def test_globe_return_without_unpin_keeps_old_exit():
    """unpin=False 那条分支没动过：看见置顶海域就收工（离开海域后 normally 就有）。"""
    stub = GlobeStub()
    stub.is_zone_pinned = lambda: True
    stub.os_map_goto_globe(unpin=False)
    assert stub.loops == 2, stub.loops
    assert stub.frames <= 3, stub.frames


class DailyStub:
    """`os_finish_daily_mission`：脚本控制每次取委托是踢回、成功还是没委托了。

    `os_get_next_mission` 只按契约返回值：`skip_unavailable` 时把进不去的委托变成
    `mission_zone_unavailable`（真实实现里这一步已经记下延期并退出海域），否则原样
    上抛 OSExploreError。
    """

    os_finish_daily_mission = OpsiDaily.os_finish_daily_mission
    _is_daily_mission_task = OpsiDaily._is_daily_mission_task
    _os_return_from_unavailable_mission = MissionHandler._os_return_from_unavailable_mission
    _os_deferred_mission_zones = MissionHandler._os_deferred_mission_zones
    _os_defer_mission_zone = MissionHandler._os_defer_mission_zone

    def _os_daily_needs_recon_scan(self):
        return False

    def __init__(self, script, daily_task=True):
        self.script = list(script)
        self.daily_task = daily_task
        self.picks = 0
        self.indexes = []
        self.returns = 0
        self.searches = 0
        self._os_deferred_zones = None
        self._os_mission_index = 0
        self.zone = SimpleNamespace(is_port=False, zone_id=44)
        self.config = SimpleNamespace(
            task=SimpleNamespace(command='OpsiDaily' if daily_task else 'OpsiStronghold'),
            _opsi_context=SimpleNamespace(current_task='OpsiDaily' if daily_task else 'OpsiStronghold'),
            OpsiFleet_Fleet=1,
            OpsiFleet_Submarine=False,
            check_task_switch=lambda: None,
        )

    def os_get_next_mission(self, skip_siren_mission=False, skip_unavailable=False, mission_index=0):
        self.picks += 1
        self.indexes.append(mission_index)
        self._os_mission_index = mission_index
        if self.picks > len(self.script):
            return False
        item = self.script[self.picks - 1]
        if item == 'error':
            if not skip_unavailable:
                raise OSExploreError
            self._os_defer_mission_zone(self.zone)
            self._os_return_from_unavailable_mission()
            return 'mission_zone_unavailable'
        return item

    def zone_init(self):
        pass

    def globe_goto(self, zone, types=None, refresh=False):
        pass

    def fleet_set(self, index=1):
        pass

    def os_order_execute(self, recon_scan=True, submarine_call=True):
        pass

    def run_auto_search(self, question=True, rescan=None, interrupt=None):
        self.searches += 1

    def handle_after_auto_search(self):
        pass

    def ensure_no_zone_pinned(self):
        pass

    def os_globe_goto_map(self, skip_first_screenshot=True):
        self.returns += 1


def test_unenterable_mission_zone_is_skipped_and_the_flow_continues():
    stub = DailyStub(['error', 'pinned_at_mission_zone', False])
    assert stub.os_finish_daily_mission() == 1
    assert stub.searches == 1, stub.searches
    assert stub.returns == 1, stub.returns
    assert stub._os_deferred_zones == {44}
    # 延期之后下标只增不减，不会回头重挑同一个海域
    assert stub.indexes == [0, 1, 1], stub.indexes


def test_deferred_zone_does_not_take_the_whole_round_down():
    """旧写法连续 3 个进不去就整轮放弃；现在一路走到列表尽头才收工。"""
    stub = DailyStub(['error'] * 10)
    assert stub.os_finish_daily_mission() == 0
    assert stub.picks == 11, stub.picks
    assert stub.returns == 10, stub.returns
    # 每轮下标 +1，不会退回去重挑同一个海域
    assert stub.indexes == list(range(11))
    assert stub._os_daily_mission_unavailable is True


def test_a_good_zone_after_a_bad_one_still_runs():
    stub = DailyStub(['error', 'pinned_at_mission_zone', 'error', False])
    assert stub.os_finish_daily_mission() == 1
    assert stub.searches == 1
    assert stub.picks == 4, stub.picks


def test_other_tasks_still_see_the_error():
    """不是每日任务本体时（档案、月末）保持原样上抛，交给它们自己的处理。"""
    stub = DailyStub(['error'], daily_task=False)
    raised = False
    try:
        stub.os_finish_daily_mission()
    except OSExploreError:
        raised = True
    assert raised
    assert stub.returns == 0


class PortStuckStub:
    """`os_finish_daily_mission` 的港口分支：每轮都拿到同一个港口、又没有战斗。

    港口里 `finished_combat` 恒为 0（没有战斗），所以只有"同一个港口反复出现"才算卡死。
    """

    os_finish_daily_mission = OpsiDaily.os_finish_daily_mission
    _is_daily_mission_task = OpsiDaily._is_daily_mission_task
    _os_return_from_unavailable_mission = MissionHandler._os_return_from_unavailable_mission
    _os_deferred_mission_zones = MissionHandler._os_deferred_mission_zones
    _os_defer_mission_zone = MissionHandler._os_defer_mission_zone
    OS_DAILY_STUCK_PORT_RETRY = OpsiDaily.OS_DAILY_STUCK_PORT_RETRY

    def _os_daily_needs_recon_scan(self):
        return False

    def __init__(self, zone_ids, combat=0, is_port=True):
        self.zone_ids = list(zone_ids)
        self.combat = list(combat) if isinstance(combat, (list, tuple)) else None
        self.combat_default = 0 if self.combat is not None else combat
        self.picks = 0
        self.searches = 0
        self._os_deferred_zones = None
        self._os_mission_index = 0
        self._os_daily_mission_unavailable = False
        self.zone = SimpleNamespace(is_port=is_port, zone_id=self.zone_ids[0])
        self.config = SimpleNamespace(
            task=SimpleNamespace(command='OpsiDaily'),
            _opsi_context=SimpleNamespace(current_task='OpsiDaily'),
            OpsiFleet_Fleet=1,
            OpsiFleet_Submarine=False,
            check_task_switch=lambda: None,
        )

    def os_get_next_mission(self, skip_siren_mission=False, skip_unavailable=False, mission_index=0):
        if self.picks >= len(self.zone_ids):
            return False
        self.zone.zone_id = self.zone_ids[self.picks]
        self.picks += 1
        self._os_mission_index = mission_index
        return 'pinned_at_mission_zone'

    def run_auto_search(self, question=True, rescan=None, interrupt=None):
        self.searches += 1
        if self.combat is None:
            return self.combat_default
        return self.combat[min(self.searches - 1, len(self.combat) - 1)]

    def zone_init(self):
        pass

    def globe_goto(self, zone, types=None, refresh=False):
        pass

    def fleet_set(self, index=1):
        pass

    def os_order_execute(self, recon_scan=True, submarine_call=True):
        pass

    def handle_after_auto_search(self):
        pass

    def ensure_no_zone_pinned(self):
        pass

    def os_globe_goto_map(self, skip_first_screenshot=True):
        pass


def test_same_port_without_progress_aborts_the_round():
    stub = PortStuckStub([44] * 4)
    assert stub.os_finish_daily_mission() == 0
    assert stub.picks == OpsiDaily.OS_DAILY_STUCK_PORT_RETRY, stub.picks
    assert stub.searches == OpsiDaily.OS_DAILY_STUCK_PORT_RETRY, stub.searches
    # 比 AP 多这一步：否则外层 os_daily 会重新接委托，再走一遍同样的三轮
    assert stub._os_daily_mission_unavailable is True


def test_a_different_port_resets_the_counter():
    stub = PortStuckStub([44, 44, 45])
    assert stub.os_finish_daily_mission() == 3, stub.picks
    assert stub._os_daily_mission_unavailable is False


def test_a_battle_in_between_resets_the_counter():
    stub = PortStuckStub([44, 44, 44], combat=[0, 1, 0])
    assert stub.os_finish_daily_mission() == 3, stub.picks
    assert stub._os_daily_mission_unavailable is False


def test_a_normal_zone_is_never_stuck():
    """普通海域没有战斗也可能是在推进，不看港口就不做这个判断。"""
    stub = PortStuckStub([44] * 5, is_port=False)
    assert stub.os_finish_daily_mission() == 5
    assert stub._os_daily_mission_unavailable is False


def test_daily_identity_recognises_the_proxy():
    """调度代跑每日时也算每日本体，否则这条兜底永远不生效。"""
    def holder(command, current):
        return SimpleNamespace(config=SimpleNamespace(
            task=SimpleNamespace(command=command),
            _opsi_context=None if current is None else SimpleNamespace(current_task=current),
        ))

    assert OpsiDaily._is_daily_mission_task(holder('OpsiScheduling', 'OpsiDaily')) is True
    assert OpsiDaily._is_daily_mission_task(holder('OpsiDaily', None)) is True
    assert OpsiDaily._is_daily_mission_task(holder('OpsiScheduling', 'OpsiStronghold')) is False
    assert OpsiDaily._is_daily_mission_task(holder('OpsiScheduling', None)) is False


class ZoneList(list):
    def delete(self, grids):
        return self

    def select(self, **kwargs):
        return ZoneList([])

    def sort_by_clock_degree(self, center=None, start=None):
        return self


class MeowStub:
    """`_meow_handle_normal_search`：随机海域为空时不许再碰 zones[0]。"""

    _meow_handle_normal_search = OpsiMeowfficerFarming._meow_handle_normal_search

    def __init__(self, zones=()):
        self._zones = ZoneList(zones)
        self.zone = SimpleNamespace(is_port=False, zone_id=44, location=(0, 0))
        self.zones = ZoneList([])
        self.delay = []
        self.stopped = False
        self.entered = None
        self.searched = 0
        self.rescans = []
        self.config = SimpleNamespace(
            OpsiMeowfficerFarming_HazardLevel=4,
            OpsiFleet_Fleet=1,
            OpsiFleet_Submarine=False,
            task_delay=lambda server_update=False, target=None: self.delay.append(server_update),
            task_stop=lambda: self._stop(),
            check_task_switch=lambda: None,
        )

    def _stop(self):
        self.stopped = True

    def zone_select(self, hazard_level=None):
        return self._zones

    def name_to_zone(self, zone_id):
        # 上游把 center 从写死的坐标改成 name_to_zone(154).location
        return SimpleNamespace(location=(0, 0))

    def globe_goto(self, zone, types=None, refresh=False):
        self.entered = zone

    def fleet_set(self, index=1):
        pass

    def os_order_execute(self, recon_scan=True, submarine_call=True):
        pass

    def run_auto_search(self, question=True, rescan=None, interrupt=None):
        self.searched += 1
        self.rescans.append(rescan)

    def _meow_fixed_patrol_scan(self):
        pass

    def handle_after_auto_search(self):
        pass


def zone(zone_id):
    return SimpleNamespace(zone_id=zone_id, is_port=False, location=(0, 0))


def test_empty_zone_list_ends_the_round_nicely():
    stub = MeowStub()
    assert stub._meow_handle_normal_search() is False
    assert stub.entered is None
    assert stub.searched == 0
    # 没有海域可做就延到日更，别立刻空转再来一轮
    assert stub.delay == [True]
    assert stub.stopped is True


def test_normal_search_still_runs_with_zones_left():
    stub = MeowStub([zone(44), zone(45)])
    stub._meow_handle_normal_search()
    assert stub.entered is not None
    assert stub.searched == 1
    # 自律结束后先全图重扫，画面里可见的明石/装置/记录塔才不会漏
    assert stub.rescans == ['full']
    assert stub.delay == []


# ---- 5. 重扫点明石：稳定窗口按路程算 ----

class TempContext:
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class Point:
    """格子替代品：只需要 location 和格子距离（跟 GridInfo.distance_to 一样是曼哈顿距离）。"""

    def __init__(self, location):
        self.location = location

    def distance_to(self, other):
        a, b = self.location, other.location
        return abs(a[0] - b[0]) + abs(a[1] - b[1])

    def __str__(self):
        return str(self.location)


class AkashiGrid(Point):
    is_akashi = True


class PointList(list):
    @property
    def count(self):
        return len(self)


class AkashiView:
    def __init__(self, fleet=None, akashi=None):
        self.fleet = fleet
        self.akashi = akashi

    def predict(self):
        pass

    def select(self, **kwargs):
        if kwargs.get('is_current_fleet'):
            return PointList([] if self.fleet is None else [self.fleet])
        if kwargs.get('is_akashi'):
            return PointList([] if self.akashi is None else [self.akashi])
        return PointList([])


class AkashiStub(PendingEventStub):
    """跑真实的 `map_rescan_current` 明石分支，把 confirm_timer 收下来看给它多长窗口。"""

    map_rescan_current = OSMap.map_rescan_current
    _open_akashi_store = OSMap._open_akashi_store
    _close_fleet_bar_if_open = OSMap._close_fleet_bar_if_open

    def __init__(self, view, radar_fleet=(5, 5), walk_result='timeout'):
        self.view = view
        self._radar_fleet = Point(radar_fleet)
        self._solved_map_event = set()
        self._unreachable_event_nodes = set()
        self.config = SimpleNamespace(temporary=lambda **kwargs: TempContext())
        self.device = SimpleNamespace(click=lambda grid: None, screenshot=lambda: None)
        self.confirms = []
        self.buys = 0
        self.recovered = []
        self.walk_result = walk_result

    def convert_radar_to_local(self, location):
        return self._radar_fleet

    def wait_until_walk_stable(self, confirm_timer=None, **kwargs):
        self.confirms.append(confirm_timer)
        return self.walk_result

    def update_os(self):
        pass

    def is_in_map(self):
        return True

    def _recover_unreachable_akashi(self, drop, node):
        self.recovered.append(node)
        return False


def akashi_stub(akashi_loc, fleet_loc=(5, 5), radar_fleet=None):
    """fleet_loc=None 表示当前视野里看不到自己的舰队（整图重扫时镜头被滑走了）。"""
    view = AkashiView(
        fleet=None if fleet_loc is None else Point(fleet_loc),
        akashi=AkashiGrid(akashi_loc))
    return AkashiStub(view, radar_fleet=radar_fleet if radar_fleet is not None else (5, 5))


def test_distant_akashi_gets_a_walk_scaled_window():
    stub = akashi_stub((9, 6))
    assert stub.map_rescan_current() is False
    assert len(stub.confirms) == 1
    timer = stub.confirms[0]
    # 5 格路 -> 1.5 + 0.6 * 5 = 4.5 秒，而不是原先固定的 0.8 秒
    assert abs(timer.limit - 4.5) < 1e-6, timer.limit
    assert timer.count == 4
    # 走到没点开商店：按 AP 的梯子去换队，而不是当场判没事
    assert stub.recovered == [location2node((9, 6))]


def test_window_shrinks_with_the_distance():
    far = akashi_stub((9, 6))
    near = akashi_stub((7, 6))
    assert far.map_rescan_current() is False
    assert near.map_rescan_current() is False
    assert abs(far.confirms[0].limit - 4.5) < 1e-6, far.confirms[0].limit
    assert abs(near.confirms[0].limit - 3.3) < 1e-6, near.confirms[0].limit


def test_adjacent_akashi_uses_bounded_click():
    """舰队就在明石旁边：点一次、等商店，走 AP 当前版的有界点击。"""
    stub = akashi_stub((6, 5))
    stub.walk_result = 'akashi'
    assert stub.map_rescan_current() is True
    assert stub.buys == 0
    assert len(stub.confirms) == 1
    assert stub._solved_map_event == {'is_akashi'}


def test_off_screen_fleet_still_uses_the_radar_position():
    """整图重扫时镜头被滑走、视野里认不到本队：仍按雷达换算的位置判相邻（对齐 betty）。"""
    stub = akashi_stub((6, 5), fleet_loc=None, radar_fleet=(6, 5))
    stub.walk_result = 'akashi'
    assert stub.map_rescan_current() is True
    # 判成相邻：直接有界点击进店，数量是点击重试的那个窗口
    assert len(stub.confirms) == 1
    assert stub._solved_map_event == {'is_akashi'}
    assert stub.recovered == []


def test_adjacency_follows_the_radar_position():
    """视野里本队就在明石旁边，但雷达换算给出的位置很远：按雷达的位置点过去（对齐 betty）。"""
    stub = akashi_stub((6, 5), fleet_loc=(6, 6), radar_fleet=(0, 0))
    assert stub.map_rescan_current() is False
    assert len(stub.confirms) == 1
    # (0, 0) 到 (6, 5) 是 11 格：1.5 + 0.6 * 11 = 8.1 秒
    assert abs(stub.confirms[0].limit - 8.1) < 1e-6, stub.confirms[0].limit
    assert stub.recovered == [location2node((6, 5))]
