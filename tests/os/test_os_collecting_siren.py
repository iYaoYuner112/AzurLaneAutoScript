"""装置后续自律（拾取柱子）期间不能用 0.5 秒快速点自律开关（对齐 AP #1591）。

实机场景：资源模式塞壬装置（柱子）拾取后、或剧情过场切回地图时，自律寻敌按钮
会短暂显示成「关闭」。侵蚀1 / 短猫用 0.5 秒的快速间隔，这一下会把仍在运行的
自律点停，随后又得重开。

AP #1591 的做法：`_run_siren_followup_search` 执行期间记 `_collecting_siren_resources`，
该窗口内点击间隔退回 3 秒，并让两种关闭外观共用冷却。
"""

import os
import sys
import unittest
from types import SimpleNamespace

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))

from module.base.timer import Timer
from module.handler.assets import STORY_SKIP_3
from module.os.map_event_resume import MapEventResumeMixin
from module.os_handler.assets import (
    AUTO_SEARCH_OS_MAP_OPTION_OFF,
    AUTO_SEARCH_OS_MAP_OPTION_OFF_DISABLED,
    AUTO_SEARCH_OS_MAP_OPTION_ON,
    AUTO_SEARCH_REWARD,
)
from module.os_handler.map_event import MapEventHandler


class Stub(MapEventHandler):
    def __init__(self, command='OpsiHazard1Leveling'):
        self.config = SimpleNamespace(task=SimpleNamespace(command=command))
        self.clicks = []
        self.interval_timer = {}
        self.device = SimpleNamespace(
            click=lambda button, *a, **k: self.clicks.append(button.name),
            click_record_clear=lambda: None,
            screenshot_interval_set=lambda *a, **k: None,
        )

    def match_template_color(self, button, **kwargs):
        return button.name == AUTO_SEARCH_OS_MAP_OPTION_OFF.name

    def appear(self, button, **kwargs):
        return False

    def info_bar_count(self):
        return 0

    def is_in_map(self):
        return True


class CollectingIntervalTest(unittest.TestCase):
    def test_fast_farming_keeps_half_second_outside_collecting(self):
        """不在收集窗口时，侵蚀1 仍然用 0.5 秒快速间隔。"""
        stub = Stub()
        self.assertTrue(stub.handle_os_auto_search_map_option())
        self.assertEqual(stub.clicks, [AUTO_SEARCH_OS_MAP_OPTION_OFF.name])
        self.assertEqual(
            stub.interval_timer[AUTO_SEARCH_OS_MAP_OPTION_OFF_DISABLED.name].limit, 0.5)

    def test_collecting_falls_back_to_three_seconds(self):
        """收集窗口内，快速任务也必须退回 3 秒，避免点停仍在跑的自律。"""
        stub = Stub()
        stub._collecting_siren_resources = True
        self.assertTrue(stub.handle_os_auto_search_map_option())
        self.assertEqual(
            stub.interval_timer[AUTO_SEARCH_OS_MAP_OPTION_OFF_DISABLED.name].limit, 3)

    def test_collecting_with_story_skips_click_and_clears_budget(self):
        """收集窗口内遇到剧情：不点按钮，45 秒预算清零。"""
        stub = Stub()
        stub._collecting_siren_resources = True
        stub.appear = lambda button, **kwargs: button.name == STORY_SKIP_3.name
        stub._os_auto_search_enable_timer = Timer(45).start()

        self.assertFalse(stub.handle_os_auto_search_map_option())
        self.assertEqual(stub.clicks, [])
        self.assertFalse(stub._os_auto_search_enable_timer.started())

    def test_collecting_with_auto_search_on_does_not_click(self):
        """收集窗口内看到自律已经是开启外观：不点，也不启动预算。"""
        stub = Stub()
        stub._collecting_siren_resources = True
        stub.match_template_color = lambda button, **kwargs: (
            button.name == AUTO_SEARCH_OS_MAP_OPTION_ON.name)

        self.assertFalse(stub.handle_os_auto_search_map_option())
        self.assertEqual(stub.clicks, [])
        self.assertNotIn('_os_auto_search_enable_timer', stub.__dict__)


class FollowupFlagTest(unittest.TestCase):
    class FollowupStub(MapEventResumeMixin):
        def __init__(self):
            self.fleet_selector = SimpleNamespace(get=lambda: 1)
            self.config = SimpleNamespace(
                task=SimpleNamespace(command='OpsiHazard1Leveling'),
                cross_get=lambda **kwargs: 0,
            )
            self.seen = []
            self._collecting_siren_resources = False

        def _siren_followup_run_count(self, mode):
            return 0 if mode == 'collected' else 1

        def fleet_set(self, fleet):
            pass

        def os_auto_search_run(self, drop=None):
            self.seen.append(getattr(self, '_collecting_siren_resources', None))

        def _record_siren_followup_progress(self):
            pass

    def test_resource_mode_marks_collecting(self):
        """资源模式（收柱子）期间必须置标记，结束后清除。"""
        stub = self.FollowupStub()
        stub._run_siren_followup_search('resource')
        self.assertEqual(stub.seen, [True])
        self.assertFalse(stub._collecting_siren_resources)

    def test_enemy_mode_does_not_mark_collecting(self):
        stub = self.FollowupStub()
        stub._run_siren_followup_search('enemy')
        self.assertEqual(stub.seen, [False])
        self.assertFalse(stub._collecting_siren_resources)

    def test_flag_cleared_even_when_search_raises(self):
        """自律中途抛异常也要把标记清掉，不能污染后续点击节奏。"""
        stub = self.FollowupStub()
        stub.os_auto_search_run = lambda drop=None: (_ for _ in ()).throw(RuntimeError('boom'))
        with self.assertRaises(RuntimeError):
            stub._run_siren_followup_search('resource')
        self.assertFalse(stub._collecting_siren_resources)


if __name__ == '__main__':
    unittest.main()
