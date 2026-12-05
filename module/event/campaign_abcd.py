from module.config.config import TaskEnd
from module.config.utils import get_server_last_update
from module.event.base import STAGE_FILTER, EventBase, EventStage
from module.exception import ScriptEnd, RequestHumanTakeover
from module.handler.fast_forward import map_files
from module.logger import logger


class CampaignABCD(EventBase):
    def run(self, *args, **kwargs):
        event = self.get_capsule_event(self.config.Campaign_Event) or self
        folder = event.event_folder
        if event is not self:
            # 胶囊复刻的续接凭据挂回外层任务，重启后继续剩余每日关卡
            event.__dict__['_campaign_task'] = self
        # 异常重启续接：从原关卡继续，不从头重打（对齐 AzurPilot）
        resume_stage = kwargs.get('name') if self.__dict__.get('_resume_campaign_run', False) else None
        # Filter map files
        stages = event.convert_stages([EventStage(stage) for stage in map_files(folder)])
        logger.attr('Stage', [str(stage) for stage in stages])
        logger.attr('StageFilter', self.config.EventDaily_StageFilter)
        STAGE_FILTER.load(self.config.EventDaily_StageFilter)
        event.convert_stages(STAGE_FILTER)
        stages = [str(stage) for stage in STAGE_FILTER.apply(stages)]
        logger.attr('Filter sort', ' > '.join(stages))

        if not stages:
            logger.warning('No stage satisfy current filter')
            self.config.Scheduler_Enable = False
            self.config.task_stop()

        # Start from last stage
        logger.info(f'LastStage {self.config.EventDaily_LastStage}, recorded at {self.config.Scheduler_NextRun}')
        if get_server_last_update(self.config.Scheduler_ServerUpdate) >= self.config.Scheduler_NextRun:
            logger.info('LastStage outdated, reset')
            self.config.EventDaily_LastStage = 0
        else:
            last = str(self.config.EventDaily_LastStage).lower()
            last = event.convert_stages(last)
            if last in stages:
                stages = stages[stages.index(last) + 1:]
                logger.attr('Filter sort', ' > '.join(stages))
            else:
                logger.info('Start from the beginning')

        if resume_stage is not None:
            # 每日刷新可能发生在重启期间；先完成原图，不能从第一关重打。
            resume_stage = str(resume_stage)
            if resume_stage not in stages:
                self.config.task_stop('原关卡已不在活动每日过滤器中，停止续接')
            stages = stages[stages.index(resume_stage):]
            logger.attr('Filter sort', ' > '.join(stages))

        # Run
        for stage in stages:
            stage = str(stage)
            try:
                event.run_stage(stage, folder=folder, total=1)
            except TaskEnd:
                # Catch task switch
                pass
            except ScriptEnd as e:
                # Raise from CampaignUI.ensure_campaign_ui()
                if str(e) == 'Campaign name error':
                    task = self.config.task.command
                    logger.critical(
                        f'Cannot find stage "{stage}". '
                        f'Task "{task}" is for 3X daily PT, if you have not unlock {stage}, '
                        f'you should use task "Event" to unlock it instead of using task "{task}"')
                    raise RequestHumanTakeover
                else:
                    raise

            if event.run_count > 0:
                with self.config.multi_set():
                    self.config.EventDaily_LastStage = stage
                    self.config.task_delay(minute=0)
            else:
                self.config.task_stop()
            if self.config.task_switched():
                self.config.task_stop()

        # Scheduler
        self.config.task_delay(server_update=True)
