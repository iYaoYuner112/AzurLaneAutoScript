from module.base.timer import Timer
from module.campaign.campaign_status import CampaignStatus
from module.combat.assets import *
from module.combat.combat import Combat
from module.exception import CampaignEnd, GameStuckError, RequestHumanTakeover, ScriptEnd
from module.handler.assets import AUTO_SEARCH_MAP_OPTION_OFF, AUTO_SEARCH_MAP_OPTION_ON
from module.logger import logger
from module.map.assets import WITHDRAW, FLEET_NUM_1, FLEET_NUM_2
from module.map.map_operation import MapOperation


class AutoSearchCombat(MapOperation, Combat, CampaignStatus):
    _auto_search_in_stage_timer = Timer(3, count=6)
    _auto_search_status_confirm = False
    auto_search_oil_limit_triggered = False
    auto_search_coin_limit_triggered = False

    def auto_search_recovery_state(self):
        """异常重启只识别返回的关卡地图，不接管重启前的战斗或结算。（移植自 AzurPilot）"""
        if self.is_auto_search_running() or (self.is_in_map() and self.appear(WITHDRAW, offset=(30, 30))):
            return 'map'
        return None

    def prepare_auto_search_recovery(self, state):
        """确认已回到地图后开启自律，后续战斗重新按普通入口计算心情。"""
        if state != 'map':
            return False
        # 续接是新流程的起点，重置重启前留下的 OFF 确认，避免与之后的截图凑成两帧。
        self._auto_search_off_frame = None
        self._auto_search_status_confirm = False
        self._auto_search_fleet_confirmed = False
        self._restart_emotion_checked = False
        if self.is_auto_search_running():
            logger.info('[战役续接] 自律寻敌已开启，直接接管，不重复点击')
        self._restart_resume_timer = Timer(30, count=60).start()
        self._restart_resume_click_timer = Timer(2).start()
        self._restart_resume_guard = True
        self._auto_search_in_stage_timer.reset()
        logger.info('[战役续接] 已返回关卡地图，恢复自律；后续战斗按正常流程计算心情')
        return True

    def handle_auto_search_map_option(self):
        """重启续接时以模板和颜色共同确认 OFF，沿用原点击冷却。

        简化移植说明：AP 版在此处还包含舰队心情预检（check_fleet），本 fork
        未引入该体系，跳过预检；低心情由游戏内警告与 handle_combat_low_emotion 兜底。
        """
        if not self.__dict__.get('_restart_resume_guard', False):
            return super().handle_auto_search_map_option()
        if self._restart_resume_timer is None:
            if not (self.is_auto_search_running() or self.is_in_map()):
                return False
            self._restart_resume_timer = Timer(30, count=60).start()
        if self._restart_resume_timer.reached():
            raise GameStuckError('[战役续接] 自律寻敌未在期限内进入战斗')
        if self.is_auto_search_running():
            # 识别到 ON 说明开关已翻面，清空残留确认，避免与后续 OFF 合并成两帧。
            self._auto_search_off_frame = None
            return False
        # 刚回到地图时先持续截图两秒，避免游戏尚未就绪就触发开关。
        if not self._restart_resume_click_timer.reached():
            return False
        if self.is_combat_loading() or self.is_combat_executing():
            self._auto_search_off_frame = None
            return False
        if not self.match_template_color(AUTO_SEARCH_MAP_OPTION_OFF,
                                         offset=self._auto_search_offset, threshold=10):
            self._auto_search_off_frame = None
            return False
        if not self._restart_emotion_checked:
            self.auto_search_watch_fleet()
            if not self.__dict__.get('_auto_search_fleet_confirmed'):
                return False
            try:
                self.emotion.check_fleet(self.fleet_show_index, after_restart=True)
            except (ScriptEnd, RequestHumanTakeover):
                logger.warning('[战役续接] 舰队心情检查未通过，先撤退再交回任务处理')
                try:
                    self.withdraw()
                except CampaignEnd:
                    pass
                raise
            self._restart_emotion_checked = True
            logger.info('[战役续接] 已确认自律寻敌关闭，尝试恢复')
        return super().handle_auto_search_map_option()

    def _handle_auto_search_menu_missing(self):
        """
        Sometimes game is bugged, auto search menu is not shown.
        After BOSS battle, it enters campaign directly.
        To handle this, if game in campaign for a certain time, it means auto search ends.

        Returns:
            bool: If triggered
        """
        if self.is_in_stage():
            if self._auto_search_in_stage_timer.reached():
                logger.info('Catch auto search menu missing')
                return True
        else:
            self._auto_search_in_stage_timer.reset()

        return False

    def map_offensive_auto_search(self):
        """
        Pages:
            in: in_map, MAP_OFFENSIVE
            out: is_combat_loading
        """
        self.interval_reset(AUTO_SEARCH_MAP_OPTION_ON)
        # 清空上一流程残留的 OFF 确认，确保本流程内重新积累
        self._auto_search_off_frame = None
        for _ in self.loop():

            if self.handle_auto_search_map_option():
                self.interval_reset(AUTO_SEARCH_MAP_OPTION_ON)
                continue
            # To handle a bug in Azur Lane game client.
            # Auto search icon shows it's running but it's doing nothing
            # when Alas exited from retirement and turned it on immediately.
            # Monkey clicker, disable auto search every 3s, beginning not included
            if not self.__dict__.get('_restart_resume_guard', False) \
                    and self.appear(AUTO_SEARCH_MAP_OPTION_ON, offset=self._auto_search_offset, interval=3) \
                    and self.appear_then_click(AUTO_SEARCH_MAP_OPTION_ON):
                continue
            if self.handle_combat_low_emotion():
                continue
            if self.handle_retirement():
                continue

            # Break
            if self.is_combat_loading():
                break
            if self.is_combat_executing():
                logger.info('is_combat_executing')
                break

    def auto_search_watch_fleet(self, checked=False):
        """
        Watch fleet index and ship level.

        Args:
            checked (bool): Watchers are only executed or logged once during fleet moving.
                            Set True to skip executing again.

        Returns:
            bool: If executed.
        """
        if self.appear(FLEET_NUM_1, offset=(20, 20)) or self.appear(FLEET_NUM_2, offset=(20, 20)):
            self._auto_search_fleet_confirmed = True
        prev = self.fleet_current_index
        self.get_fleet_show_index()
        self.get_fleet_current_index()
        if self.fleet_current_index == prev:
            # Same as current, only print once
            if not checked:
                logger.info(f'Fleet: {self.fleet_show_index}, fleet_current_index: {self.fleet_current_index}')
                checked = True
                self.lv_get(after_battle=True)
        else:
            # Fleet changed
            logger.info(f'Fleet: {self.fleet_show_index}, fleet_current_index: {self.fleet_current_index}')
            checked = True
            self.lv_get(after_battle=False)

        return checked

    def auto_search_watch_oil(self, checked=False):
        """
        Watch oil.
        This will set auto_search_oil_limit_triggered.
        """
        if not checked:
            oil = self._get_oil()
            if oil == 0:
                logger.warning('Oil not found')
            else:
                if oil < max(500, self.config.StopCondition_OilLimit):
                    logger.info('Reach oil limit')
                    self.auto_search_oil_limit_triggered = True
                else:
                    if self.auto_search_oil_limit_triggered:
                        logger.warning('auto_search_oil_limit_triggered but oil recovered, '
                                       'probably because of wrong OCR result before')
                    self.auto_search_oil_limit_triggered = False
                checked = True

        return checked

    def auto_search_watch_coin(self, checked=False):
        """
        Watch coin.
        This will set auto_search_coin_limit_triggered.
        """
        if not checked:
            limit = self.config.TaskBalancer_CoinLimit
            coin = self.get_coin()
            if coin == 0:
                logger.warning('Coin not found')
            else:
                if self.is_balancer_task():
                    if coin < limit:
                        logger.info('Reach coin limit')
                        self.auto_search_coin_limit_triggered = True
                    else:
                        # Enough coin
                        self.auto_search_coin_limit_triggered = False
                else:
                    if self.auto_search_coin_limit_triggered:
                        logger.warning('auto_search_coin_limit_triggered but coin recovered, '
                                       'probably because of wrong OCR result before')
                    self.auto_search_coin_limit_triggered = False
                checked = True

        return checked

    def _wait_until_in_map(self, skip_first_screenshot=True):
        """
        To handle a bug in Azur Lane game client.
        Auto search icon shows it's running but it's doing nothing
        when Alas exited from retirement and turned it on immediately.

        Pages:
            in: Exiting from retirement or enhancement
            out: in_map()
        """
        timeout = Timer(3, count=6).start()
        for _ in self.loop():

            if self.is_in_map():
                break
            if timeout.reached():
                logger.warning('Wait in_map after retirement timeout, assume it is in_map')
                break

    def auto_search_moving(self, skip_first_screenshot=True):
        """
        Pages:
            in: map
            out: is_combat_loading()
        """
        logger.info('Auto search moving')
        self.device.stuck_record_clear()
        # 清空上一流程残留的 OFF 确认，确保本流程内重新积累
        self._auto_search_off_frame = None
        checked_fleet = False
        checked_oil = False
        checked_coin = False
        for _ in self.loop():

            if self.is_auto_search_running():
                checked_fleet = self.auto_search_watch_fleet(checked_fleet)
                if not checked_oil or not checked_coin:
                    checked_oil = self.auto_search_watch_oil(checked_oil)
                    checked_coin = self.auto_search_watch_coin(checked_coin)
            if self.handle_retirement():
                self.map_offensive_auto_search()
                # Map offensive ends at is_combat_loading
                break
            if self.handle_auto_search_map_option():
                continue
            if self.handle_combat_low_emotion():
                self._auto_search_status_confirm = True
                continue
            if self.handle_story_skip():
                continue
            if self.handle_map_cat_attack():
                continue
            if self.handle_vote_popup():
                continue

            # End
            if self.is_combat_loading():
                break
            if self.is_combat_executing():
                logger.info('is_combat_executing')
                break
            if self.is_in_auto_search_menu() or self._handle_auto_search_menu_missing():
                raise CampaignEnd

    def auto_search_combat_end(self):
        """
        A custom combat end that used in coalition
        """
        return False

    def auto_search_combat_execute(self, emotion_reduce, fleet_index):
        """
        Args:
            emotion_reduce (bool):
            fleet_index (int):

        Pages:
            in: is_combat_loading()
            out: combat status
        """
        logger.info('Auto search combat loading')
        self.device.stuck_record_clear()
        self.device.click_record_clear()
        # 清空上一流程残留的 OFF 确认，确保本流程内重新积累
        self._auto_search_off_frame = None
        self.device.screenshot_interval_set('combat')
        for _ in self.loop():

            if self.handle_combat_automation_confirm():
                continue
            if self.handle_story_skip():
                continue
            if self.handle_vote_popup():
                continue

            # End
            if self.is_in_auto_search_menu() or self._handle_auto_search_menu_missing():
                raise CampaignEnd
            pause = self.is_combat_executing()
            if pause:
                logger.attr('BattleUI', pause)
                break

        logger.info('Auto Search combat execute')
        self._restart_resume_guard = False
        self.submarine_call_reset()
        submarine_mode = 'do_not_use'
        if self.config.Submarine_Fleet:
            submarine_mode = self.config.Submarine_Mode
        self.combat_auto_reset()
        self.combat_manual_reset()
        self.device.stuck_record_clear()
        self.device.click_record_clear()
        if emotion_reduce:
            self.emotion.reduce(fleet_index)
        auto = self.config.Fleet_Fleet1Mode if fleet_index == 1 else self.config.Fleet_Fleet2Mode

        for _ in self.loop():

            if self.handle_submarine_call(submarine_mode):
                continue
            if self.handle_combat_auto(auto):
                continue
            if self.handle_combat_manual(auto):
                continue
            if auto != 'combat_auto' and self.auto_mode_checked and self.is_combat_executing():
                if self.handle_combat_weapon_release():
                    continue
            # bunch of popup handlers
            if self.handle_popup_confirm('AUTO_SEARCH_COMBAT_EXECUTE'):
                continue
            if self.handle_urgent_commission():
                continue
            if self.handle_story_skip():
                continue
            if self.handle_guild_popup_cancel():
                continue
            if self.handle_vote_popup():
                continue
            if self.handle_mission_popup_ack():
                continue

            # End
            if self.is_in_auto_search_menu() or self._handle_auto_search_menu_missing():
                self.device.screenshot_interval_set()
                raise CampaignEnd
            if self.is_combat_executing():
                continue
            if self.handle_get_ship():
                continue
            if self.appear(BATTLE_STATUS_S) or self.appear(BATTLE_STATUS_A) or self.appear(BATTLE_STATUS_B) \
                    or self.appear(EXP_INFO_S) or self.appear(EXP_INFO_A) or self.appear(EXP_INFO_B) \
                    or self.is_auto_search_running():
                self.device.screenshot_interval_set()
                break
            if self.auto_search_combat_end():
                break

    def auto_search_combat_status(self):
        """
        Pages:
            in: any
            out: is_auto_search_running()
        """
        logger.info('Auto Search combat status')
        self.device.stuck_record_clear()
        self.device.click_record_clear()
        # 清空上一流程残留的 OFF 确认，确保本流程内重新积累
        self._auto_search_off_frame = None
        exp_info = False  # This is for the white screen bug in game

        for _ in self.loop():

            # End
            if self.is_auto_search_running():
                self._auto_search_status_confirm = False
                break
            if self.is_in_auto_search_menu() or self._handle_auto_search_menu_missing():
                raise CampaignEnd

            # Combat status
            if self.handle_get_ship():
                continue
            if self.handle_auto_search_map_option():
                self._auto_search_status_confirm = False
                continue
            # bunch of popup handlers
            if self.handle_popup_confirm('AUTO_SEARCH_COMBAT_STATUS'):
                continue
            if self.handle_urgent_commission():
                continue
            if self.handle_story_skip():
                continue
            if self.handle_guild_popup_cancel():
                continue
            if self.handle_vote_popup():
                continue
            if self.handle_mission_popup_ack():
                continue

            # Handle low emotion combat
            # Combat status
            if self._auto_search_status_confirm:
                if not exp_info and self.handle_get_ship():
                    continue
                if self.handle_get_items():
                    continue
                if self.handle_battle_status():
                    continue
                if self.handle_popup_confirm('combat_status'):
                    continue
                if self.handle_exp_info():
                    exp_info = True
                    continue

    def auto_search_combat(self, emotion_reduce=None, fleet_index=1):
        """
        Execute a combat.

        Note that fleet index == 1 is mob fleet, 2 is boss fleet.
        It's not the fleet index in fleet preparation or auto search setting.
        """
        emotion_reduce = emotion_reduce if emotion_reduce is not None else self.emotion.is_calculate

        self.auto_search_combat_execute(emotion_reduce=emotion_reduce, fleet_index=fleet_index)
        self.auto_search_combat_status()

        logger.info('Combat end.')
