from module.base.timer import Timer
from module.combat.assets import *
from module.combat.combat import Combat as Combat_
from module.logger import logger
from module.os_combat.assets import *
from module.os_handler.assets import *
from module.os_handler.map_event import MapEventHandler


class ContinuousCombat(Exception):
    pass


class Combat(Combat_, MapEventHandler):
    def combat_appear(self):
        """
        Returns:
            bool: If enter combat.
        """
        if self.is_in_map():
            return False

        if self.is_combat_loading():
            return True
        if self.is_combat_executing():
            logger.info('is_combat_executing')
            return True

        if self.appear(BATTLE_PREPARATION):
            return True
        if self.appear(SIREN_PREPARATION, offset=(20, 20)):
            return True
        if self.appear(BATTLE_PREPARATION_WITH_OVERLAY) and self.handle_combat_automation_confirm():
            return True

        return False

    def combat_preparation(self, balance_hp=False, emotion_reduce=False, auto='combat_auto', fleet_index=1):
        """
        Args:
            balance_hp (bool):
            emotion_reduce (bool):
            auto (str):
            fleet_index (int):
        """
        logger.info('Combat preparation.')
        self.device.stuck_record_clear()
        self.device.click_record_clear()
        skip_first_screenshot = True

        # if emotion_reduce:
        #     self.emotion.wait(fleet=fleet_index)
        # if balance_hp:
        #     self.hp_balance()

        for _ in self.loop():

            if self.appear(BATTLE_PREPARATION):
                if self.handle_combat_automation_set(auto=auto == 'combat_auto'):
                    continue
            if self.handle_retirement():
                continue
            # if self.handle_combat_low_emotion():
            #     continue
            # if balance_hp and self.handle_emergency_repair_use():
            #     continue
            if self.appear_then_click(BATTLE_PREPARATION, interval=2):
                continue
            if self.appear_then_click(SIREN_PREPARATION, offset=(20, 20), interval=2):
                continue
            if self.handle_popup_confirm('ENHANCED_ENEMY'):
                continue
            if self.handle_combat_automation_confirm():
                continue
            if self.handle_story_skip():
                continue

            # End
            pause = self.is_combat_executing()
            if pause:
                logger.attr('BattleUI', pause)
                # if emotion_reduce:
                #     self.emotion.reduce(fleet_index)
                break

    def handle_exp_info(self):
        if self.is_combat_executing():
            return False
        if self.__os_combat_drop:
            sleep = (1.5, 2)
        else:
            sleep = (0.25, 0.5)
        if self.appear_then_click(EXP_INFO_S):
            self.device.sleep(sleep)
            return True
        if self.appear_then_click(EXP_INFO_A):
            self.device.sleep(sleep)
            return True
        if self.appear_then_click(EXP_INFO_B):
            self.device.sleep(sleep)
            return True
        if self.appear_then_click(EXP_INFO_C):
            self.device.sleep(sleep)
            return True
        if self.appear_then_click(EXP_INFO_D):
            self.device.sleep(sleep)
            return True

        return False

    def handle_get_items(self, drop=None):
        """
        Click CLICK_SAFE_AREA instead of button itself.

        Args:
            drop (DropImage):

        Returns:
            bool:
        """
        if getattr(self, '_disable_handle_get_items', False):
            return False
        if self.appear(GET_ITEMS_1, offset=5, interval=self.battle_status_click_interval):
            if drop:
                drop.handle_add(self, before=2)
            self.device.click(CLICK_SAFE_AREA)
            self.interval_reset(BATTLE_STATUS_S)
            self.interval_reset(BATTLE_STATUS_A)
            self.interval_reset(BATTLE_STATUS_B)
            return True
        if self.appear(GET_ITEMS_2, offset=5, interval=self.battle_status_click_interval):
            if drop:
                drop.handle_add(self, before=2)
            self.device.click(CLICK_SAFE_AREA)
            self.interval_reset(BATTLE_STATUS_S)
            self.interval_reset(BATTLE_STATUS_A)
            self.interval_reset(BATTLE_STATUS_B)
            return True
        if self.appear(GET_ADAPTABILITY, offset=5, interval=self.battle_status_click_interval):
            if drop:
                drop.handle_add(self, before=2)
            self.device.click(CLICK_SAFE_AREA)
            self.interval_reset(BATTLE_STATUS_S)
            self.interval_reset(BATTLE_STATUS_A)
            self.interval_reset(BATTLE_STATUS_B)
            return True

        return False

    def _os_combat_expected_end(self):
        if self.handle_map_event(drop=self.__os_combat_drop):
            return False
        if self.combat_appear():
            raise ContinuousCombat

        return self.handle_os_in_map()

    __os_combat_drop = None

    def combat_status(self, drop=None, expected_end=None):
        self.__os_combat_drop = drop
        if expected_end is None:
            expected_end = self._os_combat_expected_end
        # disable handle_get_items and use only handle_map_get_items
        self._disable_handle_get_items = True
        try:
            super().combat_status(drop=drop, expected_end=expected_end)
        finally:
            self._disable_handle_get_items = False

    def combat(self, *args, save_get_items=False, **kwargs):
        """
        This handle continuous combat in operation siren.

        In siren scanning device, there are 2 ambush enemies with no interval.
        Fleet goto siren scanning device, attack one enemy, skip TB, attack another.
        Function `combat` has to confirm that combat was finished, and is_in_map.
        When handling siren scanning device, it will stuck in the second combat.
        This function inherits it and detect the second combat.
        """
        for count in range(3):
            if count >= 2:
                logger.warning('Too many continuous combat')

            try:
                super().combat(*args, save_get_items=save_get_items, **kwargs)
                break
            except ContinuousCombat:
                logger.info('Continuous combat detected')
                continue

    def handle_auto_search_battle_status(self, drop=None):
        if self.appear(BATTLE_STATUS_C, interval=self.battle_status_click_interval):
            logger.warning('Battle Status C')
            # raise GameStuckError('Battle status C')
            if drop:
                drop.handle_add(self)
            else:
                self.device.sleep((0.25, 0.5))
            self.device.click(BATTLE_STATUS_C)
            return True
        if self.appear(BATTLE_STATUS_D, interval=self.battle_status_click_interval):
            logger.warning('Battle Status D')
            # raise GameStuckError('Battle Status D')
            if drop:
                drop.handle_add(self)
            else:
                self.device.sleep((0.25, 0.5))
            self.device.click(BATTLE_STATUS_D)
            return True

        return False

    # 结算页连续停留这么久才允许点，也是唯一的连点防线：点一次后停留计时清零，
    # 页面还停着也得重新停满这么久才补点。
    # 2026-12-10 游戏提速后，结算页刚被识别到就可能自己翻走，那一帧的点击会落到
    # 地图右下角几乎同位置的“作战总览 / 退出”上，把自律寻敌点停；停留判定让快速
    # 翻页的结算页根本不会被点。
    # 2026-12-14 从 1.5 秒放宽到 5 秒：自律通常会自己跳过结算页，只有真卡住才需要
    # 点一下确认；1.5 秒只挡得住“飞快翻走”，挡不住“翻得慢但会自己走”，放宽后这类
    # 页面也不点了。AP 8e46908 同判断但要停满 30 秒且每帧丢帧就清零，没照搬。
    # 原来的 3 秒点击冷却同日删除：阈值 ≥3 秒后，点一次必先清零停留、重新停满 5 秒
    # 才走到冷却判断，冷却永远已经过去，是不可达分支。
    _exp_info_settle_time = 5.0
    # 模板匹配闪断宽限：动画会让页面短暂丢帧，丢一帧不算翻走，避免一直等不满停留时间。
    _exp_info_flicker_grace = 0.6

    def _exp_info_page_visible(self):
        """当前截图上是经验结算页（S/A/B/C/D 任一按钮）时返回对应按钮。"""
        for button in (EXP_INFO_S, EXP_INFO_A, EXP_INFO_B, EXP_INFO_C, EXP_INFO_D):
            if self.appear(button, interval=self.battle_status_click_interval):
                return button
        return None

    def handle_auto_search_exp_info(self):
        button = self._exp_info_page_visible()

        stable = self.__dict__.get('_exp_info_stable_timer')
        if stable is None:
            stable = self.__dict__['_exp_info_stable_timer'] = Timer(self._exp_info_settle_time)
        missing = self.__dict__.get('_exp_info_missing_timer')
        if missing is None:
            missing = self.__dict__['_exp_info_missing_timer'] = Timer(self._exp_info_flicker_grace)

        if button is None:
            # 连续消失超过宽限期才认为页面翻走了；闪断保留已累计的停留时间。
            if stable.started():
                missing.start()
                if missing.reached():
                    stable.clear()
                    missing.clear()
            return False

        missing.clear()
        stable.start()
        if not stable.reached():
            # 页面还没停稳：自动翻页的结算页会在这里被过滤掉。
            return False

        # 结算页的“确定”和大地图右下角的“作战总览 / 退出”是同一块屏幕位置，
        # 结算页翻页又约 1 秒：点一次就把停留计时清零，页面还在也必须重新停满
        # 才补点，所以连点不会发生。
        # 点前再截一帧：识别用的那帧可能已经旧了，页面刚好翻走时这一下会点到地图上。
        self.device.screenshot()
        button = self._exp_info_page_visible()
        if button is None:
            stable.clear()
            logger.debug('Settlement page flipped before the click, skip')
            return False

        self.device.click(button)
        # 点击后页面会翻页：重新累计停留时间，不把淡出中的旧页面当成已停稳。
        stable.reset()
        missing.clear()
        return True

    def auto_search_combat(self, drop=None):
        """
        Args:
            drop (DropImage):

        Returns:
            bool: True if enemy cleared, False if fleet died.

        Pages:
            in: is_combat_loading()
            out: combat status
        """
        logger.info('Auto search combat loading')
        self.device.stuck_record_clear()
        self.device.click_record_clear()
        self.device.screenshot_interval_set('combat')
        while 1:
            self.device.screenshot()

            if self.handle_combat_automation_confirm():
                continue

            # End
            if self.handle_os_auto_search_map_option(drop=drop):
                break
            pause = self.is_combat_executing()
            if pause:
                logger.attr('BattleUI', pause)
                break
            if self.is_in_map():
                break

        logger.info('Auto Search combat execute')
        self.submarine_call_reset()
        self.device.stuck_record_clear()
        self.device.click_record_clear()
        submarine_mode = 'do_not_use'
        if self.config.Submarine_Fleet:
            submarine_mode = self.config.Submarine_Mode

        success = True
        while 1:
            self.device.screenshot()

            if self.handle_submarine_call(submarine_mode):
                continue
            # Don't change auto search option if failed
            enable = success if success is not None else None
            if self.handle_os_auto_search_map_option(drop=drop, enable=enable):
                continue

            # End
            if self.is_in_map():
                self.device.screenshot_interval_set()
                break
            if self.is_combat_executing():
                continue
            if self.handle_auto_search_battle_status():
                success = None
                continue
            if self.handle_auto_search_exp_info():
                success = None
                continue
            if self.handle_map_event():
                continue
            
        logger.info('Combat end.')
        # 刚回到地图时界面仍在重建，自律寻敌按钮可能是过渡外观；记录窗口，
        # 期间不操作地图自律开关，避免把仍在执行的自律寻敌点停（对齐 AzurPilot）。
        self._os_auto_search_battle_settle_start()
        return success
