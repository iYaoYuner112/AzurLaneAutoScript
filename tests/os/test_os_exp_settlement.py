# -*- coding: utf-8 -*-
"""自律经验结算页：S/A/B/C/D 都要点（对齐 AzurPilot dd30725ed）。

结算页的“确定”和大地图右下角的“作战总览 / 退出”是同一块屏幕位置，
点空一下就会把自律寻敌点停。点击节奏由 1.5 秒停留判定 + 3 秒冷却共同把关，
这里只验证评级覆盖与优先级；停留/闪断/点前新截图等细节见
test_exp_info_click_guard.py。
"""

import os
import sys
from unittest.mock import patch

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))

from module.base.timer import Timer
from module.combat.assets import EXP_INFO_A, EXP_INFO_B, EXP_INFO_C, EXP_INFO_D, EXP_INFO_S
from module.os_combat.combat import Combat

SETTLE = Combat._exp_info_settle_time


class VirtualClock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now

    def advance(self, seconds):
        self.now += seconds


class ExpStub:
    handle_auto_search_exp_info = Combat.handle_auto_search_exp_info
    _exp_info_page_visible = Combat._exp_info_page_visible
    _exp_info_settle_time = Combat._exp_info_settle_time
    _exp_info_flicker_grace = Combat._exp_info_flicker_grace

    def __init__(self, visible):
        self.visible = visible
        self.clicks = []
        self.battle_status_click_interval = 0.42
        self._exp_info_click_timer = Timer(3)
        self.device = self

    def appear(self, button, **kwargs):
        return button in self.visible

    def click(self, button):
        self.clicks.append(button)

    def screenshot(self):
        pass


def test_all_grades_are_clicked():
    for grade in (EXP_INFO_S, EXP_INFO_A, EXP_INFO_B, EXP_INFO_C, EXP_INFO_D):
        clock = VirtualClock()
        with patch('module.base.timer.time', clock):
            stub = ExpStub({grade})
            assert stub.handle_auto_search_exp_info() is False, '第一帧只起计，不点'
            clock.advance(SETTLE + 0.1)
            assert stub.handle_auto_search_exp_info() is True
            assert stub.clicks == [grade]


def test_s_grade_does_not_fall_through_to_other_grades():
    clock = VirtualClock()
    with patch('module.base.timer.time', clock):
        stub = ExpStub({EXP_INFO_S, EXP_INFO_C})
        stub.handle_auto_search_exp_info()
        clock.advance(SETTLE + 0.1)
        assert stub.handle_auto_search_exp_info() is True
        assert stub.clicks == [EXP_INFO_S]


def test_no_grade_visible_returns_false():
    clock = VirtualClock()
    with patch('module.base.timer.time', clock):
        stub = ExpStub(set())
        assert stub.handle_auto_search_exp_info() is False
        assert stub.clicks == []


def test_repeated_click_within_cooldown_is_suppressed():
    clock = VirtualClock()
    with patch('module.base.timer.time', clock):
        stub = ExpStub({EXP_INFO_S})
        stub.handle_auto_search_exp_info()
        clock.advance(SETTLE + 0.1)
        assert stub.handle_auto_search_exp_info() is True
        # 3 秒冷却内同一张结算页还在：不再点
        clock.advance(2.0)
        assert stub.handle_auto_search_exp_info() is False
        assert len(stub.clicks) == 1
        # 冷却过后还停着：补点一次
        clock.advance(1.1)
        assert stub.handle_auto_search_exp_info() is True
        assert len(stub.clicks) == 2


if __name__ == '__main__':
    for name in sorted(n for n in dir() if n.startswith('test_')):
        globals()[name]()
    print('all passed')
