"""策略搜索结束后不再预读主队雷达（对齐 AzurPilot / betty）。

AP 的 `d784de8fc` 把战后的逐队扫雷达统一交给强制移动，理由是两处并存会把同一批雷达
扫两遍。我们当时保留了「强制移动关着时仍然读一次」的兜底；2026-12-13 起照用户要求
收口成与 AP/betty 一致：重扫前不再 `clear_question()`，主队雷达交给同轮的固定巡逻
（L0 从主队开始扫）。

已知代价（用户确认接受）：强制移动关着时，这一轮不会有人读主队雷达，藏在问号后面的
明石要等下一轮。
"""

from types import SimpleNamespace

from module.config.config import TaskEnd
from module.os.map import OSMap


class SearchStub:
    """`run_strategic_search()` 需要的对象，按调用顺序记录它到底做了什么。"""

    def __init__(self, error=None):
        self._error = error
        self.calls = []
        self._solved_map_event = {'is_akashi'}
        self._solved_fleet_mechanism = True
        self.hp_reads = 0

    def handle_ash_beacon_attack(self):
        pass

    def os_auto_search_run(self, strategic=False):
        assert strategic is True
        self.calls.append('search')
        if self._error is not None:
            raise self._error

    def hp_reset(self):
        pass

    def hp_get(self):
        self.hp_reads += 1

    def clear_question(self, drop=None):
        self.calls.append('clear_question')

    def map_rescan(self, rescan_mode='full', drop=None):
        self.calls.append('map_rescan')
        return False


def run(error=None):
    stub = SearchStub(error=error)
    result = OSMap.run_strategic_search(stub)
    return stub, result


def test_no_primary_clear_before_rescan():
    """搜索结束后直接重扫，不再预读主队雷达。"""
    stub, result = run()
    assert stub.calls == ['search', 'map_rescan'], stub.calls
    assert result is True


def test_event_flags_are_reset_before_the_scan():
    """上一轮的处理标记要在重扫前清掉，否则早停判定会误触发。"""
    stub, _ = run()
    assert stub._solved_map_event == set()
    assert stub._solved_fleet_mechanism is False
    assert stub.hp_reads == 1


def test_interrupted_search_still_scans_and_returns_false():
    """搜索被意外错误打断：这轮的扫描不能跳过，但要把"被打断"告诉调用方。"""
    stub, result = run(error=ValueError('boom'))
    assert stub.calls == ['search', 'map_rescan'], stub.calls
    assert result is False


def test_task_switch_still_propagates():
    """切任务的 TaskEnd 不属于"被打断"，必须原样上抛，不能接着扫图。"""
    raised = False
    try:
        run(error=TaskEnd('switch'))
    except TaskEnd:
        raised = True
    assert raised


class SwitchStub:
    """`_meowfficer_patrol_enabled()` 需要的配置读取。"""

    _meowfficer_patrol_enabled = OSMap._meowfficer_patrol_enabled

    def __init__(self, value=None, cross_value=False):
        attrs = {} if value is None else {'OpsiMeowfficerFarming_ExecuteFixedPatrolScan': value}
        self.config = SimpleNamespace(cross_get=lambda keys, default=None: cross_value, **attrs)


def test_meowfficer_switch_reads_both_paths():
    assert SwitchStub(value=True)._meowfficer_patrol_enabled() is True
    assert SwitchStub(value=False)._meowfficer_patrol_enabled() is False
    # 配置里没有这个键时退回 cross_get
    assert SwitchStub(value=None, cross_value=True)._meowfficer_patrol_enabled() is True
    assert SwitchStub(value=None, cross_value=False)._meowfficer_patrol_enabled() is False
