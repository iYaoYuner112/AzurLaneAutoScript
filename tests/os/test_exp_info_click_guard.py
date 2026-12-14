"""自律结算点击防护：页面停稳 + 点前新截图，点一次后重新停满才补点。

结算页「确定」的点击区和大地图右下角「作战总览 / 退出」几乎完全重叠，
点空一次就把仍在执行的自律寻敌点停。2026-12-10 游戏提速后，结算页刚被
识别到就可能翻走，所以点之前要求页面连续停留 Combat._exp_info_settle_time
（5 秒）；模板闪断 0.6 秒内不清零；点击前再截一帧确认；点过一次后停留计时
清零，页面还在也要重新停满才补点。用例按 Combat._exp_info_settle_time 推进
时钟，值再调整不用改测试。
"""

import os
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))

from module.combat.assets import EXP_INFO_S
from module.os_combat.combat import Combat

SETTLE = Combat._exp_info_settle_time
GRACE = Combat._exp_info_flicker_grace


class VirtualClock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now

    def advance(self, seconds):
        self.now += seconds


class Stub:
    _exp_info_settle_time = Combat._exp_info_settle_time
    _exp_info_flicker_grace = Combat._exp_info_flicker_grace
    battle_status_click_interval = 0

    handle_auto_search_exp_info = Combat.handle_auto_search_exp_info
    _exp_info_page_visible = Combat._exp_info_page_visible

    def __init__(self):
        self.visible = False
        self.flip_on_screenshot = False
        self.clicks = []
        self.screenshots = 0
        self.device = self.Device(self)

    class Device:
        def __init__(self, stub):
            self.stub = stub

        def screenshot(self):
            self.stub.screenshots += 1
            if self.stub.flip_on_screenshot:
                self.stub.flip_on_screenshot = False
                self.stub.visible = False

        def click(self, button):
            self.stub.clicks.append(button.name)

    def appear(self, button, **kwargs):
        return self.visible and button.name == EXP_INFO_S.name


class ExpInfoClickGuardTest(unittest.TestCase):
    def setUp(self):
        self.clock = VirtualClock()
        self.time_patch = patch('module.base.timer.time', self.clock)
        self.time_patch.start()
        self.addCleanup(self.time_patch.stop)

    def handle(self, stub):
        return stub.handle_auto_search_exp_info()

    def test_click_waits_until_the_page_has_stayed(self):
        """页面要连续停满停留阈值才点，点前重新截一帧。"""
        stub = Stub()
        stub.visible = True
        self.assertFalse(self.handle(stub))
        self.clock.advance(SETTLE - 0.5)
        self.assertFalse(self.handle(stub))
        self.assertEqual(stub.clicks, [])

        self.clock.advance(0.6)
        self.assertTrue(self.handle(stub))
        self.assertEqual(stub.clicks, [EXP_INFO_S.name])
        self.assertEqual(stub.screenshots, 1, '点前应重新截一帧确认')

    def test_page_that_flips_early_is_not_clicked(self):
        """没停满就翻走的结算页一下都不点（游戏提速后的主要场景）。"""
        stub = Stub()
        stub.visible = True
        self.handle(stub)
        self.clock.advance(SETTLE / 2)
        stub.visible = False
        self.assertFalse(self.handle(stub))
        self.clock.advance(SETTLE / 2)
        self.assertFalse(self.handle(stub))
        self.assertEqual(stub.clicks, [])

    def test_brief_flicker_keeps_the_stay_clock(self):
        """动画导致的短暂丢帧（宽限期内）不重置停留计时。"""
        stub = Stub()
        stub.visible = True
        self.handle(stub)
        self.clock.advance(SETTLE / 2)
        stub.visible = False
        self.assertFalse(self.handle(stub))
        self.clock.advance(GRACE / 2)
        stub.visible = True
        self.assertFalse(self.handle(stub))
        self.clock.advance(SETTLE / 2 + 0.1)
        self.assertTrue(self.handle(stub))
        self.assertEqual(stub.clicks, [EXP_INFO_S.name])

    def test_long_disappearance_restarts_the_stay_clock(self):
        """消失超过宽限期才算翻走，再出现要从头停满。"""
        stub = Stub()
        stub.visible = True
        self.handle(stub)
        self.clock.advance(SETTLE / 2)
        stub.visible = False
        self.handle(stub)
        self.clock.advance(GRACE + 0.1)
        self.handle(stub)
        self.assertEqual(stub.clicks, [])

        stub.visible = True
        self.handle(stub)
        self.clock.advance(SETTLE - 0.2)
        self.assertFalse(self.handle(stub))
        self.assertEqual(stub.clicks, [])
        self.clock.advance(0.3)
        self.assertTrue(self.handle(stub))

    def test_click_restarts_the_stay_clock(self):
        """点过一次后停留计时清零：页面还停着也要重新停满才补点。"""
        stub = Stub()
        stub.visible = True
        self.handle(stub)
        self.clock.advance(SETTLE + 0.1)
        self.assertTrue(self.handle(stub))
        self.assertEqual(len(stub.clicks), 1)
        self.clock.advance(SETTLE - 0.2)
        self.assertFalse(self.handle(stub))
        self.assertEqual(len(stub.clicks), 1)
        self.clock.advance(0.3)
        self.assertTrue(self.handle(stub))
        self.assertEqual(len(stub.clicks), 2)

    def test_fresh_frame_flip_skips_the_click(self):
        """点前新截图发现页面已翻走：这一下不点。"""
        stub = Stub()
        stub.visible = True
        self.handle(stub)
        self.clock.advance(SETTLE + 0.1)
        stub.flip_on_screenshot = True
        self.assertFalse(self.handle(stub))
        self.assertEqual(stub.clicks, [])
        self.assertEqual(stub.screenshots, 1)


if __name__ == '__main__':
    unittest.main()
