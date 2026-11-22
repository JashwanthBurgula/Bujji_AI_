from typing import Callable
from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.cron import CronTrigger
from loguru import logger

class BujjiScheduler:
    def __init__(self):
        self.scheduler = BackgroundScheduler()
        
    def start(self) -> None:
        if not self.scheduler.running:
            self.scheduler.start()
            logger.info("BujjiScheduler started.")
            
    def stop(self) -> None:
        if self.scheduler.running:
            self.scheduler.shutdown()
            logger.info("BujjiScheduler stopped.")

    def add_daily_job(self, func: Callable, hour: int, minute: int, job_id: str) -> None:
        self.scheduler.add_job(func, 'cron', hour=hour, minute=minute, id=job_id, replace_existing=True)
        logger.info(f"Added daily job {job_id} at {hour:02d}:{minute:02d}")

    def add_interval_job(self, func: Callable, seconds: int, job_id: str) -> None:
        self.scheduler.add_job(func, 'interval', seconds=seconds, id=job_id, replace_existing=True)
        logger.info(f"Added interval job {job_id} every {seconds} seconds")

    def add_cron_job(self, func: Callable, cron_expr: str, job_id: str) -> None:
        trigger = CronTrigger.from_crontab(cron_expr)
        self.scheduler.add_job(func, trigger, id=job_id, replace_existing=True)
        logger.info(f"Added cron job {job_id} with expr {cron_expr}")

    def remove_job(self, job_id: str) -> None:
        try:
            self.scheduler.remove_job(job_id)
            logger.info(f"Removed job {job_id}")
        except Exception as e:
            logger.error(f"Failed to remove job {job_id}: {e}")

    def setup_default_routines(self, callback: Callable) -> None:
        from automation.morning_routine import morning_briefing
        from automation.night_routine import night_summary
        
        self.add_daily_job(lambda: morning_briefing(callback), 7, 0, 'morning_routine')
        self.add_daily_job(lambda: night_summary(callback), 22, 0, 'night_routine')
        self.add_interval_job(lambda: logger.debug("Checking reminders..."), 60, 'reminder_checker')
        logger.info("Default routines setup complete.")

scheduler = BujjiScheduler()
