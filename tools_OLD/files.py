"""
File management tool for filesystem operations.
"""
import os
import shutil
import glob
import hashlib
import zipfile
from datetime import datetime, timedelta
from typing import Optional, List, Dict, Any
from loguru import logger

try:
    import PyPDF2
except ImportError:
    PyPDF2 = None

class FileTool:
    """Tool for managing files and directories."""
    
    def __init__(self):
        # Default user directories
        home = os.path.expanduser("~")
        self.default_dirs = {
            "Desktop": os.path.join(home, "Desktop"),
            "Downloads": os.path.join(home, "Downloads"),
            "Documents": os.path.join(home, "Documents")
        }

    def search_files(self, query: str, directory: Optional[str] = None, extensions: Optional[List[str]] = None) -> Dict[str, Any]:
        """Search for files by query."""
        try:
            target_dir = directory or self.default_dirs["Documents"]
            results = []
            
            for root, _, files in os.walk(target_dir):
                for file in files:
                    if query.lower() in file.lower():
                        if not extensions or any(file.endswith(ext) for ext in extensions):
                            results.append(os.path.join(root, file))
                            
            return {"success": True, "result": results, "message": f"Found {len(results)} files matching '{query}'"}
        except Exception as e:
            logger.error(f"Error searching files: {e}")
            return {"success": False, "result": None, "message": str(e)}

    def read_file(self, path: str) -> Dict[str, Any]:
        """Read content of a text file."""
        try:
            with open(path, 'r', encoding='utf-8') as f:
                content = f.read()
            return {"success": True, "result": content, "message": f"Read file {path}"}
        except Exception as e:
            logger.error(f"Error reading file {path}: {e}")
            return {"success": False, "result": None, "message": str(e)}

    def write_file(self, path: str, content: str) -> Dict[str, Any]:
        """Write content to a file."""
        try:
            # Ensure directory exists
            os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
            with open(path, 'w', encoding='utf-8') as f:
                f.write(content)
            return {"success": True, "result": path, "message": f"Wrote to file {path}"}
        except Exception as e:
            logger.error(f"Error writing to file {path}: {e}")
            return {"success": False, "result": None, "message": str(e)}

    def delete_file(self, path: str) -> Dict[str, Any]:
        """Delete a file or directory."""
        try:
            if os.path.isdir(path):
                shutil.rmtree(path)
            else:
                os.remove(path)
            return {"success": True, "result": True, "message": f"Deleted {path}"}
        except Exception as e:
            logger.error(f"Error deleting {path}: {e}")
            return {"success": False, "result": None, "message": str(e)}

    def copy_file(self, src: str, dst: str) -> Dict[str, Any]:
        """Copy a file or directory."""
        try:
            if os.path.isdir(src):
                shutil.copytree(src, dst)
            else:
                shutil.copy2(src, dst)
            return {"success": True, "result": dst, "message": f"Copied {src} to {dst}"}
        except Exception as e:
            logger.error(f"Error copying {src} to {dst}: {e}")
            return {"success": False, "result": None, "message": str(e)}

    def move_file(self, src: str, dst: str) -> Dict[str, Any]:
        """Move a file or directory."""
        try:
            shutil.move(src, dst)
            return {"success": True, "result": dst, "message": f"Moved {src} to {dst}"}
        except Exception as e:
            logger.error(f"Error moving {src} to {dst}: {e}")
            return {"success": False, "result": None, "message": str(e)}

    def rename_file(self, path: str, new_name: str) -> Dict[str, Any]:
        """Rename a file or directory."""
        try:
            dir_name = os.path.dirname(path)
            new_path = os.path.join(dir_name, new_name)
            os.rename(path, new_path)
            return {"success": True, "result": new_path, "message": f"Renamed {path} to {new_name}"}
        except Exception as e:
            logger.error(f"Error renaming {path}: {e}")
            return {"success": False, "result": None, "message": str(e)}

    def create_folder(self, path: str) -> Dict[str, Any]:
        """Create a new directory."""
        try:
            os.makedirs(path, exist_ok=True)
            return {"success": True, "result": path, "message": f"Created folder {path}"}
        except Exception as e:
            logger.error(f"Error creating folder {path}: {e}")
            return {"success": False, "result": None, "message": str(e)}

    def list_directory(self, path: Optional[str] = None) -> Dict[str, Any]:
        """List contents of a directory."""
        try:
            target_dir = path or self.default_dirs["Documents"]
            items = os.listdir(target_dir)
            
            result = []
            for item in items:
                full_path = os.path.join(target_dir, item)
                is_dir = os.path.isdir(full_path)
                size = os.path.getsize(full_path) if not is_dir else 0
                result.append({
                    "name": item,
                    "is_dir": is_dir,
                    "size": size,
                    "path": full_path
                })
                
            return {"success": True, "result": result, "message": f"Listed {len(items)} items in {target_dir}"}
        except Exception as e:
            logger.error(f"Error listing directory {path}: {e}")
            return {"success": False, "result": None, "message": str(e)}

    def _hash_file(self, filename: str) -> str:
        """Helper to get MD5 hash of a file."""
        h = hashlib.md5()
        with open(filename, 'rb') as file:
            chunk = 0
            while chunk != b'':
                chunk = file.read(1024)
                h.update(chunk)
        return h.hexdigest()

    def find_duplicates(self, directory: str) -> Dict[str, Any]:
        """Find duplicate files in a directory using MD5 hashes."""
        try:
            hashes = {}
            duplicates = []
            
            for root, _, files in os.walk(directory):
                for file in files:
                    file_path = os.path.join(root, file)
                    try:
                        file_hash = self._hash_file(file_path)
                        if file_hash in hashes:
                            duplicates.append({
                                "original": hashes[file_hash],
                                "duplicate": file_path
                            })
                        else:
                            hashes[file_hash] = file_path
                    except Exception as e:
                        logger.warning(f"Could not hash file {file_path}: {e}")
                        
            return {"success": True, "result": duplicates, "message": f"Found {len(duplicates)} duplicates in {directory}"}
        except Exception as e:
            logger.error(f"Error finding duplicates in {directory}: {e}")
            return {"success": False, "result": None, "message": str(e)}

    def organize_downloads(self) -> Dict[str, Any]:
        """Organize the Downloads folder by file type."""
        try:
            downloads_dir = self.default_dirs["Downloads"]
            categories = {
                "Images": [".jpg", ".jpeg", ".png", ".gif", ".bmp", ".svg"],
                "Documents": [".pdf", ".doc", ".docx", ".txt", ".xls", ".xlsx", ".ppt", ".pptx", ".csv"],
                "Videos": [".mp4", ".mkv", ".avi", ".mov", ".wmv"],
                "Audio": [".mp3", ".wav", ".aac", ".flac"],
                "Archives": [".zip", ".rar", ".7z", ".tar", ".gz"],
                "Executables": [".exe", ".msi", ".bat", ".cmd"],
                "Code": [".py", ".js", ".html", ".css", ".json", ".xml", ".cpp", ".c", ".h"]
            }
            
            moved_count = 0
            
            for item in os.listdir(downloads_dir):
                item_path = os.path.join(downloads_dir, item)
                
                # Skip directories
                if os.path.isdir(item_path):
                    continue
                    
                _, ext = os.path.splitext(item)
                ext = ext.lower()
                
                for cat, extensions in categories.items():
                    if ext in extensions:
                        cat_dir = os.path.join(downloads_dir, cat)
                        os.makedirs(cat_dir, exist_ok=True)
                        shutil.move(item_path, os.path.join(cat_dir, item))
                        moved_count += 1
                        break
                        
            return {"success": True, "result": moved_count, "message": f"Organized {moved_count} files in Downloads"}
        except Exception as e:
            logger.error(f"Error organizing downloads: {e}")
            return {"success": False, "result": None, "message": str(e)}

    def get_recent_files(self, days: int = 7, directory: Optional[str] = None) -> Dict[str, Any]:
        """Get files modified in the last N days."""
        try:
            target_dir = directory or self.default_dirs["Documents"]
            cutoff_time = datetime.now() - timedelta(days=days)
            recent_files = []
            
            for root, _, files in os.walk(target_dir):
                for file in files:
                    file_path = os.path.join(root, file)
                    mtime = datetime.fromtimestamp(os.path.getmtime(file_path))
                    
                    if mtime > cutoff_time:
                        recent_files.append({
                            "path": file_path,
                            "modified": mtime.isoformat(),
                            "size": os.path.getsize(file_path)
                        })
                        
            # Sort by most recent
            recent_files.sort(key=lambda x: x["modified"], reverse=True)
            
            return {"success": True, "result": recent_files, "message": f"Found {len(recent_files)} recently modified files"}
        except Exception as e:
            logger.error(f"Error getting recent files: {e}")
            return {"success": False, "result": None, "message": str(e)}

    def compress_folder(self, path: str, output: Optional[str] = None) -> Dict[str, Any]:
        """Compress a folder into a ZIP file."""
        try:
            if not os.path.isdir(path):
                return {"success": False, "result": None, "message": f"{path} is not a directory"}
                
            if not output:
                output = f"{path}.zip"
                
            with zipfile.ZipFile(output, 'w', zipfile.ZIP_DEFLATED) as zipf:
                for root, _, files in os.walk(path):
                    for file in files:
                        file_path = os.path.join(root, file)
                        arcname = os.path.relpath(file_path, path)
                        zipf.write(file_path, arcname)
                        
            return {"success": True, "result": output, "message": f"Compressed {path} to {output}"}
        except Exception as e:
            logger.error(f"Error compressing folder {path}: {e}")
            return {"success": False, "result": None, "message": str(e)}

    def read_pdf(self, path: str) -> Dict[str, Any]:
        """Extract text from a PDF file."""
        try:
            if PyPDF2 is None:
                return {"success": False, "result": None, "message": "PyPDF2 is not installed. Run 'pip install PyPDF2'"}
                
            text = ""
            with open(path, 'rb') as file:
                reader = PyPDF2.PdfReader(file)
                for page_num in range(len(reader.pages)):
                    text += reader.pages[page_num].extract_text() + "\n"
                    
            return {"success": True, "result": text, "message": f"Extracted text from {path}"}
        except Exception as e:
            logger.error(f"Error reading PDF {path}: {e}")
            return {"success": False, "result": None, "message": str(e)}

    def execute(self, action: str, **kwargs) -> Dict[str, Any]:
        """Execute a file management action."""
        actions = {
            "search_files": self.search_files,
            "read_file": self.read_file,
            "write_file": self.write_file,
            "delete_file": self.delete_file,
            "copy_file": self.copy_file,
            "move_file": self.move_file,
            "rename_file": self.rename_file,
            "create_folder": self.create_folder,
            "list_directory": self.list_directory,
            "find_duplicates": self.find_duplicates,
            "organize_downloads": self.organize_downloads,
            "get_recent_files": self.get_recent_files,
            "compress_folder": self.compress_folder,
            "read_pdf": self.read_pdf
        }
        
        if action in actions:
            try:
                return actions[action](**kwargs)
            except TypeError as e:
                return {"success": False, "result": None, "message": f"Invalid arguments for {action}: {e}"}
        
        return {"success": False, "result": None, "message": f"Unknown action: {action}"}
