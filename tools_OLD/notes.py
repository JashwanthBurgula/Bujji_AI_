"""
Notes management tool using SQLite.
"""
import sqlite3
import os
import json
from datetime import datetime
from typing import Dict, Any, List, Optional
from loguru import logger

# Using a local fallback if database module is not available
class NotesTool:
    """Tool for managing text notes in a database."""
    
    def __init__(self):
        self.db_path = os.path.join(os.path.expanduser("~"), ".bujji_notes.db")
        self._init_db()

    def _init_db(self):
        """Initialize the notes database."""
        try:
            # First try to use the system db if available
            try:
                from database.setup_db import get_db
                self.use_external_db = True
                return
            except ImportError:
                self.use_external_db = False
                
            with sqlite3.connect(self.db_path) as conn:
                cursor = conn.cursor()
                cursor.execute('''
                    CREATE TABLE IF NOT EXISTS notes (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        title TEXT UNIQUE NOT NULL,
                        content TEXT NOT NULL,
                        tags TEXT,
                        pinned BOOLEAN DEFAULT 0,
                        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                        updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                    )
                ''')
                conn.commit()
        except Exception as e:
            logger.error(f"Failed to init notes DB: {e}")

    def _get_conn(self):
        """Get database connection."""
        return sqlite3.connect(self.db_path)

    def create_note(self, title: str, content: str, tags: Optional[List[str]] = None) -> Dict[str, Any]:
        """Create a new note."""
        try:
            tags_json = json.dumps(tags) if tags else "[]"
            
            with self._get_conn() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    "INSERT INTO notes (title, content, tags) VALUES (?, ?, ?)",
                    (title, content, tags_json)
                )
                conn.commit()
                
            return {"success": True, "result": title, "message": f"Created note '{title}'"}
        except sqlite3.IntegrityError:
            return {"success": False, "result": None, "message": f"Note with title '{title}' already exists"}
        except Exception as e:
            logger.error(f"Error creating note: {e}")
            return {"success": False, "result": None, "message": str(e)}

    def get_note(self, title: str) -> Dict[str, Any]:
        """Get a note by title."""
        try:
            with self._get_conn() as conn:
                cursor = conn.cursor()
                cursor.execute("SELECT id, title, content, tags, pinned, updated_at FROM notes WHERE title = ?", (title,))
                row = cursor.fetchone()
                
            if row:
                note = {
                    "id": row[0],
                    "title": row[1],
                    "content": row[2],
                    "tags": json.loads(row[3]) if row[3] else [],
                    "pinned": bool(row[4]),
                    "updated_at": row[5]
                }
                return {"success": True, "result": note, "message": f"Retrieved note '{title}'"}
            else:
                return {"success": False, "result": None, "message": f"Note '{title}' not found"}
        except Exception as e:
            logger.error(f"Error getting note: {e}")
            return {"success": False, "result": None, "message": str(e)}

    def list_notes(self, tag: Optional[str] = None) -> Dict[str, Any]:
        """List all notes, optionally filtered by tag."""
        try:
            with self._get_conn() as conn:
                cursor = conn.cursor()
                cursor.execute("SELECT title, tags, pinned, updated_at FROM notes ORDER BY pinned DESC, updated_at DESC")
                rows = cursor.fetchall()
                
            notes = []
            for row in rows:
                tags = json.loads(row[1]) if row[1] else []
                if tag is None or tag in tags:
                    notes.append({
                        "title": row[0],
                        "tags": tags,
                        "pinned": bool(row[2]),
                        "updated_at": row[3]
                    })
                    
            return {"success": True, "result": notes, "message": f"Found {len(notes)} notes"}
        except Exception as e:
            logger.error(f"Error listing notes: {e}")
            return {"success": False, "result": None, "message": str(e)}

    def update_note(self, title: str, content: str) -> Dict[str, Any]:
        """Update a note's content."""
        try:
            with self._get_conn() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    "UPDATE notes SET content = ?, updated_at = CURRENT_TIMESTAMP WHERE title = ?",
                    (content, title)
                )
                if cursor.rowcount == 0:
                    return {"success": False, "result": None, "message": f"Note '{title}' not found"}
                conn.commit()
                
            return {"success": True, "result": title, "message": f"Updated note '{title}'"}
        except Exception as e:
            logger.error(f"Error updating note: {e}")
            return {"success": False, "result": None, "message": str(e)}

    def delete_note(self, title: str) -> Dict[str, Any]:
        """Delete a note."""
        try:
            with self._get_conn() as conn:
                cursor = conn.cursor()
                cursor.execute("DELETE FROM notes WHERE title = ?", (title,))
                if cursor.rowcount == 0:
                    return {"success": False, "result": None, "message": f"Note '{title}' not found"}
                conn.commit()
                
            return {"success": True, "result": True, "message": f"Deleted note '{title}'"}
        except Exception as e:
            logger.error(f"Error deleting note: {e}")
            return {"success": False, "result": None, "message": str(e)}

    def search_notes(self, query: str) -> Dict[str, Any]:
        """Search notes by content or title."""
        try:
            with self._get_conn() as conn:
                cursor = conn.cursor()
                search_pattern = f"%{query}%"
                cursor.execute(
                    "SELECT title, content, updated_at FROM notes WHERE title LIKE ? OR content LIKE ? ORDER BY updated_at DESC",
                    (search_pattern, search_pattern)
                )
                rows = cursor.fetchall()
                
            notes = [{"title": row[0], "snippet": row[1][:100] + "..." if len(row[1]) > 100 else row[1], "updated_at": row[2]} for row in rows]
            return {"success": True, "result": notes, "message": f"Found {len(notes)} notes matching '{query}'"}
        except Exception as e:
            logger.error(f"Error searching notes: {e}")
            return {"success": False, "result": None, "message": str(e)}

    def pin_note(self, title: str) -> Dict[str, Any]:
        """Toggle pin status of a note."""
        try:
            with self._get_conn() as conn:
                cursor = conn.cursor()
                cursor.execute("SELECT pinned FROM notes WHERE title = ?", (title,))
                row = cursor.fetchone()
                
                if not row:
                    return {"success": False, "result": None, "message": f"Note '{title}' not found"}
                    
                new_status = 0 if row[0] else 1
                cursor.execute("UPDATE notes SET pinned = ? WHERE title = ?", (new_status, title))
                conn.commit()
                
            status_str = "Pinned" if new_status else "Unpinned"
            return {"success": True, "result": new_status, "message": f"{status_str} note '{title}'"}
        except Exception as e:
            logger.error(f"Error pinning note: {e}")
            return {"success": False, "result": None, "message": str(e)}

    def get_pinned_notes(self) -> Dict[str, Any]:
        """Get all pinned notes."""
        try:
            with self._get_conn() as conn:
                cursor = conn.cursor()
                cursor.execute("SELECT title, tags, updated_at FROM notes WHERE pinned = 1 ORDER BY updated_at DESC")
                rows = cursor.fetchall()
                
            notes = [{"title": row[0], "tags": json.loads(row[1]) if row[1] else [], "updated_at": row[2]} for row in rows]
            return {"success": True, "result": notes, "message": f"Found {len(notes)} pinned notes"}
        except Exception as e:
            logger.error(f"Error getting pinned notes: {e}")
            return {"success": False, "result": None, "message": str(e)}

    def execute(self, action: str, **kwargs) -> Dict[str, Any]:
        """Execute a notes action."""
        actions = {
            "create_note": self.create_note,
            "get_note": self.get_note,
            "list_notes": self.list_notes,
            "update_note": self.update_note,
            "delete_note": self.delete_note,
            "search_notes": self.search_notes,
            "pin_note": self.pin_note,
            "get_pinned_notes": self.get_pinned_notes
        }
        
        if action in actions:
            try:
                return actions[action](**kwargs)
            except TypeError as e:
                return {"success": False, "result": None, "message": f"Invalid arguments for {action}: {e}"}
        
        return {"success": False, "result": None, "message": f"Unknown action: {action}"}
