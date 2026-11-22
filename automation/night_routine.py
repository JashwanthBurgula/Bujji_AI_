from typing import Callable
from loguru import logger
import sqlite3
from config.settings import settings

def night_summary(speak_callback: Callable = None) -> str:
    completed_tasks = 0
    pending_tasks = 0
    
    try:
        with sqlite3.connect(settings.DB_PATH) as conn:
            # Placeholder for task statistics logic
            pass 
    except Exception as e:
        logger.error(f"Failed to fetch night data: {e}")
        
    summary = "Good evening Jashwanth! Here is your summary for today. "
    
    if completed_tasks > 0:
        summary += f"You completed {completed_tasks} tasks today. Great job! "
    else:
        summary += "You had a relaxed day today. "
        
    if pending_tasks > 0:
        summary += f"You still have {pending_tasks} tasks pending for tomorrow. "
        
    # Notes on important memories created today could be inserted here
        
    summary += "You made good progress today. Get some rest and good night!"
    
    logger.info("Generated night summary.")
    
    if speak_callback:
        speak_callback(summary)
        
    return summary
