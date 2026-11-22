from datetime import datetime
from typing import Callable
from loguru import logger
import sqlite3
from config.settings import settings

def morning_briefing(speak_callback: Callable = None) -> str:
    now = datetime.now()
    date_str = now.strftime("%A, %B %d")
    
    # In a full implementation, these would be fetched from the DB
    reminders = []
    tasks = []
    try:
        with sqlite3.connect(settings.DB_PATH) as conn:
            # Placeholder for task fetching logic
            pass
    except Exception as e:
        logger.error(f"Failed to fetch morning data: {e}")
        
    briefing = f"Good morning Jashwanth! Today is {date_str}."
    
    if tasks:
        briefing += f" You have {len(tasks)} tasks scheduled for today."
    else:
        briefing += " You have no pending tasks for today."
        
    if reminders:
        briefing += f" Don't forget: {', '.join(reminders)}."
        
    # Weather could be fetched here
    
    briefing += " Have a great day ahead!"
    
    logger.info("Generated morning briefing.")
    
    if speak_callback:
        speak_callback(briefing)
        
    return briefing
