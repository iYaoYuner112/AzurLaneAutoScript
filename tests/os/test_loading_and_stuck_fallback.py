# -*- coding: utf-8 -*-
"""大世界过图提速后的两条兜底：

1) 加载条可能整帧被跳过，此时守护循环看到战斗暂停键也要算“已进入战斗”，
   否则会在战斗画面里空等（对齐 AzurPilot，只作用于大世界）。
2) 大世界自律移动阶段可能一分钟以上没有战斗，看到大世界自律开关后卡死判定
   放宽到 180 秒，真卡死仍然会报。主线保持原样。
"""

import os
import sys
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))

import module.base.timer as timer_module
from module.base.timer import Timer
from module.device.device import Device
from module.exception import GameStuckError
from module.handler.assets import AUTO_SEARCH_MAP_OPTION_ON
from module.os_combat.combat import Combat as OSCombat
from module.os_handler.assets import AUTO_SEARCH_OS_MAP_OPTION_ON


class CombatAppearStub:
    combat_appear = OSCombat.combat_appear

    def __init__(self, in_map=False, loading=False, executing=False):
        self.in_map = in_map
        self.loading = loading
        self.executing = executing

    def is_in_map(self):
        return self.in_map

    def is_combat_loading(self):
        return self.loading

    def is_combat_executing(self):
        return self.executing

    def appear(self, button, **kwargs):
        return False

    def handle_combat_automation_confirm(self):
        return False


def test_pause_without_loading_bar_is_treated_as_combat():
    assert CombatAppearStub(executing=True).combat_appear() is True


def test_pause_on_map_is_not_combat():
    assert CombatAppearStub(in_map=True, executing=True).combat_appear() is False


def test_no_loading_and_no_pause_is_not_combat():
    assert CombatAppearStub().combat_appear() is False


class GuardDevice(Device):
    def __init__(self, names):
        self.detect_record = set(names)
        self.stuck_long_wait_list = Device.stuck_long_wait_list
        self.stuck_timer = Timer(60, count=60).start()
        self.stuck_timer_long = Timer(180, count=180).start()

    def app_is_running(self):
        return True


def stuck_raise_time(names, limit=200):
    clock = SimpleNamespace(now=1000.0)
    with patch.object(timer_module, 'time', lambda: clock.now), \
            patch('module.device.device.show_function_call'):
        device = GuardDevice(names)
        for _ in range(limit):
            clock.now += 1
            try:
                Device.stuck_record_check(device)
            except GameStuckError:
                return clock.now - 1000
    return None


def test_only_op_si_auto_search_extends_stuck_window():
    assert AUTO_SEARCH_OS_MAP_OPTION_ON.name in Device.stuck_long_wait_list
    assert AUTO_SEARCH_MAP_OPTION_ON.name not in Device.stuck_long_wait_list

    raised_at = stuck_raise_time({AUTO_SEARCH_OS_MAP_OPTION_ON.name})
    assert raised_at is not None, '真卡死仍然要报 GameStuckError'
    assert raised_at >= 181


def test_unrelated_screen_still_raises_at_60s():
    raised_at = stuck_raise_time({'SOMETHING_ELSE'})
    assert raised_at is not None
    assert 61 <= raised_at <= 62


if __name__ == '__main__':
    for name in sorted(n for n in dir() if n.startswith('test_')):
        globals()[name]()
    print('all passed')
