"""
backend/computer/file_manager.py -- Safe OS File & Directory Management for Bujji.

Features:
- Safe file searching, reading, writing, moving, copying.
- Path traversal & system directory modification protection.
- Windows Native Recycle Bin Deletion (SHFileOperationW with FOF_ALLOWUNDO):
    Never permanently deletes without recovery; items safely rest in Windows Recycle Bin.
- Intelligent directory organization: organizes chaotic folders (Downloads, Desktop, etc.)
    into neat categorized subfolders.
- Folder summary & statistics.
"""
from __future__ import annotations

import ctypes
import ctypes.wintypes
import logging
import os
import shutil
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

logger = logging.getLogger("bujji.computer.file_manager")

# Windows system protected roots
_SYSTEM_ROOTS = {
    Path(os.environ.get("SystemRoot", r"C:\Windows")).resolve(),
    Path(os.environ.get("ProgramFiles", r"C:\Program Files")).resolve(),
    Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")).resolve(),
}


# Native Windows SHFileOperation structures for Recycle Bin
class _SHFILEOPSTRUCTW(ctypes.Structure):
    _fields_ = [
        ("hwnd", ctypes.wintypes.HWND),
        ("wFunc", ctypes.wintypes.UINT),
        ("pFrom", ctypes.wintypes.LPCWSTR),
        ("pTo", ctypes.wintypes.LPCWSTR),
        ("fFlags", ctypes.c_ushort),
        ("fAnyOperationsAborted", ctypes.wintypes.BOOL),
        ("hNameMappings", ctypes.c_void_p),
        ("lpszProgressTitle", ctypes.wintypes.LPCWSTR),
    ]


_FO_DELETE = 3
_FOF_ALLOWUNDO = 0x0040
_FOF_NOCONFIRMATION = 0x0010
_FOF_SILENT = 0x0004
_FOF_NOERRORUI = 0x0400


DEFAULT_CATEGORY_EXTENSIONS: Dict[str, List[str]] = {
    "Documents": [".pdf", ".docx", ".doc", ".xlsx", ".xls", ".pptx", ".ppt", ".txt", ".md", ".csv"],
    "Images": [".jpg", ".jpeg", ".png", ".gif", ".bmp", ".webp", ".svg", ".tiff", ".ico"],
    "Videos": [".mp4", ".mkv", ".mov", ".avi", ".flv", ".wmv", ".webm"],
    "Audio": [".mp3", ".wav", ".aac", ".flac", ".ogg", ".m4a", ".wma"],
    "Archives": [".zip", ".rar", ".7z", ".tar", ".gz", ".bz2", ".xz"],
    "Code": [".py", ".js", ".ts", ".jsx", ".tsx", ".html", ".css", ".json", ".sql", ".cpp", ".c", ".java", ".rs"],
    "Installers": [".exe", ".msi", ".dmg", ".pkg", ".deb"],
}


class FileManager:
    """Safe, high-level file system operator for Windows."""

    def __init__(self, default_root: Optional[Path | str] = None):
        self._default_root = Path(default_root).resolve() if default_root else Path.home().resolve()

    def _resolve_path(self, target: Path | str, base: Optional[Path | str] = None) -> Path:
        import re
        s = str(target).strip()
        user_home = Path.home().resolve()

        # Handle placeholder Windows user paths like C:\Users\Default\... or C:\Users\User\...
        m = re.match(r"^[a-zA-Z]:[\\/]users[\\/](?:default|user|username|your_username)[\\/](.*)$", s, re.IGNORECASE)
        if m:
            sub = m.group(1)
            return (user_home / sub).resolve()

        # If target matches standard user folder names (Downloads, Documents, Desktop, etc.)
        clean_name = s.strip("'\"").replace("/", "\\").lower()
        for std in ("downloads", "documents", "desktop", "pictures", "videos", "music"):
            if clean_name in (std, f"~\\{std}", f"%userprofile%\\{std}"):
                # Find real capitalized folder or default
                real_dir = user_home / std.capitalize()
                return real_dir.resolve()

        p = Path(target)
        if str(p).startswith("~"):
            p = p.expanduser()
        elif not p.is_absolute():
            base_dir = Path(base).resolve() if base else self._default_root
            p = (base_dir / p).resolve()
        else:
            p = p.resolve()
        return p

    def is_protected_path(self, path: Path | str) -> bool:
        """Checks if the target path is inside a protected Windows system directory."""
        resolved = self._resolve_path(path)
        for sys_root in _SYSTEM_ROOTS:
            try:
                resolved.relative_to(sys_root)
                return True
            except ValueError:
                continue
        return False

    # ── 1. Search Files ───────────────────────────────────────────────────────

    def search_files(
        self,
        pattern: str,
        base_dir: Optional[Path | str] = None,
        max_results: int = 50,
        recursive: bool = True,
    ) -> List[Dict[str, Any]]:
        """
        Searches for files matching wildcard pattern (e.g. '*.pdf', '*budget*').
        """
        root = self._resolve_path(base_dir or self._default_root)
        if not root.exists() or not root.is_dir():
            logger.warning("[FileManager] Base directory %s does not exist", root)
            return []

        results: List[Dict[str, Any]] = []
        glob_iter = root.rglob(pattern) if recursive else root.glob(pattern)

        # Ignore hidden/system folders
        ignored_names = {".git", ".svn", "node_modules", "__pycache__", "AppData", "$Recycle.Bin"}

        try:
            for item in glob_iter:
                # Check ignored folder names only relative to the search root
                try:
                    rel_parts = item.relative_to(root).parts
                except ValueError:
                    rel_parts = item.parts

                if any(part in ignored_names for part in rel_parts):
                    continue
                try:
                    stat = item.stat()
                    results.append({
                        "name": item.name,
                        "path": str(item),
                        "is_dir": item.is_dir(),
                        "size_bytes": stat.st_size if not item.is_dir() else 0,
                        "modified_timestamp": stat.st_mtime,
                        "extension": item.suffix.lower(),
                    })
                except (PermissionError, FileNotFoundError):
                    continue
                if len(results) >= max_results:
                    break
        except Exception as e:
            logger.error("[FileManager] search_files error in %s: %s", root, e)

        return results

    # ── 2. Read File ──────────────────────────────────────────────────────────

    def read_text_file(
        self,
        path: Path | str,
        max_chars: int = 16000,
        start_line: Optional[int] = None,
        end_line: Optional[int] = None,
    ) -> Dict[str, Any]:
        """Safely reads a text file within character/line bounds."""
        target = self._resolve_path(path)
        if not target.exists():
            return {"success": False, "error": f"File not found: {target}"}
        if target.is_dir():
            return {"success": False, "error": f"Path is a directory: {target}"}

        try:
            with open(target, "r", encoding="utf-8", errors="replace") as f:
                lines = f.readlines()

            total_lines = len(lines)
            s_idx = max(0, (start_line - 1)) if start_line is not None else 0
            e_idx = min(total_lines, end_line) if end_line is not None else total_lines

            selected = lines[s_idx:e_idx]
            text = "".join(selected)

            truncated = False
            if len(text) > max_chars:
                text = text[:max_chars] + f"\n\n... [Truncated: {len(text) - max_chars} characters omitted] ..."
                truncated = True

            return {
                "success": True,
                "path": str(target),
                "total_lines": total_lines,
                "lines_read": len(selected),
                "truncated": truncated,
                "content": text,
            }
        except Exception as e:
            logger.error("[FileManager] read_text_file error: %s", e)
            return {"success": False, "error": str(e)}

    # ── 3. Write / Append File ────────────────────────────────────────────────

    def write_text_file(
        self,
        path: Path | str,
        content: str,
        append: bool = False,
        overwrite: bool = True,
    ) -> Dict[str, Any]:
        """Writes content to a file. Protects system paths and handles parent dirs."""
        target = self._resolve_path(path)
        if self.is_protected_path(target):
            return {"success": False, "error": f"Cannot write to protected system path: {target}"}

        if target.exists() and not overwrite and not append:
            return {"success": False, "error": f"File already exists and overwrite=False: {target}"}

        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            mode = "a" if append else "w"
            with open(target, mode, encoding="utf-8") as f:
                f.write(content)
            return {
                "success": True,
                "path": str(target),
                "bytes_written": len(content.encode("utf-8")),
                "append": append,
            }
        except Exception as e:
            logger.error("[FileManager] write_text_file error: %s", e)
            return {"success": False, "error": str(e)}

    # ── 4. Move / Rename File ─────────────────────────────────────────────────

    def move_file(
        self,
        src: Path | str,
        dst: Path | str,
        overwrite: bool = False,
    ) -> Dict[str, Any]:
        """Safely moves or renames a file or directory."""
        source = self._resolve_path(src)
        destination = self._resolve_path(dst)

        if not source.exists():
            return {"success": False, "error": f"Source does not exist: {source}"}
        if self.is_protected_path(source) or self.is_protected_path(destination):
            return {"success": False, "error": "Cannot move protected system files"}

        if destination.exists() and not overwrite:
            return {"success": False, "error": f"Destination already exists: {destination}"}

        try:
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(source), str(destination))
            return {
                "success": True,
                "source": str(source),
                "destination": str(destination),
                "message": f"Moved {source.name} to {destination}",
            }
        except Exception as e:
            logger.error("[FileManager] move_file error: %s", e)
            return {"success": False, "error": str(e)}

    # ── 5. Copy File ──────────────────────────────────────────────────────────

    def copy_file(
        self,
        src: Path | str,
        dst: Path | str,
        overwrite: bool = False,
    ) -> Dict[str, Any]:
        """Safely copies a file or folder."""
        source = self._resolve_path(src)
        destination = self._resolve_path(dst)

        if not source.exists():
            return {"success": False, "error": f"Source does not exist: {source}"}
        if self.is_protected_path(destination):
            return {"success": False, "error": "Cannot copy into protected system path"}

        if destination.exists() and not overwrite:
            return {"success": False, "error": f"Destination already exists: {destination}"}

        try:
            destination.parent.mkdir(parents=True, exist_ok=True)
            if source.is_dir():
                shutil.copytree(str(source), str(destination), dirs_exist_ok=overwrite)
            else:
                shutil.copy2(str(source), str(destination))
            return {
                "success": True,
                "source": str(source),
                "destination": str(destination),
                "message": f"Copied {source.name} to {destination}",
            }
        except Exception as e:
            logger.error("[FileManager] copy_file error: %s", e)
            return {"success": False, "error": str(e)}

    # ── 6. Recycle File (Native Windows Recycle Bin) ──────────────────────────

    def recycle_file(self, path: Path | str) -> Dict[str, Any]:
        """
        Sends the file or directory to Windows Recycle Bin.
        Items can be restored by the user if needed.
        """
        target = self._resolve_path(path)
        if not target.exists():
            return {"success": False, "error": f"Target not found: {target}"}

        if self.is_protected_path(target):
            return {"success": False, "error": f"Refusing to delete protected system path: {target}"}

        if os.name == "nt":
            try:
                # Path must be double-null terminated for SHFileOperationW
                path_str = str(target) + "\0\0"
                file_op = _SHFILEOPSTRUCTW()
                file_op.wFunc = _FO_DELETE
                file_op.pFrom = path_str
                file_op.pTo = None
                file_op.fFlags = _FOF_ALLOWUNDO | _FOF_NOCONFIRMATION | _FOF_SILENT | _FOF_NOERRORUI

                res = ctypes.windll.shell32.SHFileOperationW(ctypes.byref(file_op))
                if res == 0 and not file_op.fAnyOperationsAborted:
                    logger.info("[FileManager] Recycled path: %s", target)
                    return {
                        "success": True,
                        "path": str(target),
                        "recycled": True,
                        "message": f"Safely moved {target.name} to Recycle Bin",
                    }
                else:
                    logger.warning("[FileManager] SHFileOperation returned %d, aborted=%s", res, file_op.fAnyOperationsAborted)
            except Exception as e:
                logger.error("[FileManager] SHFileOperation exception: %s", e)

        # Fallback for non-Windows or if SHFileOperation failed
        return {
            "success": False,
            "error": "Recycle Bin operation failed or is unsupported on this platform",
        }

    # ── 7. Organize Directory ─────────────────────────────────────────────────

    def organize_directory(
        self,
        folder_path: Path | str,
        category_map: Optional[Dict[str, List[str]]] = None,
    ) -> Dict[str, Any]:
        """
        Intelligently categorizes loose files in a folder into subdirectories
        (Documents, Images, Code, Archives, etc.).
        """
        root = self._resolve_path(folder_path)
        if not root.exists() or not root.is_dir():
            return {"success": False, "error": f"Directory not found: {root}"}

        if self.is_protected_path(root):
            return {"success": False, "error": "Refusing to organize protected system directory"}

        rules = category_map or DEFAULT_CATEGORY_EXTENSIONS
        # Invert lookup map: .pdf -> Documents
        ext_to_cat: Dict[str, str] = {}
        for cat, exts in rules.items():
            for ext in exts:
                ext_to_cat[ext.lower()] = cat

        moved_counts: Dict[str, int] = {cat: 0 for cat in rules}
        moved_counts["Other"] = 0
        total_moved = 0

        try:
            for item in root.iterdir():
                # Only organize direct files, skip existing subfolders
                if not item.is_file():
                    continue

                ext = item.suffix.lower()
                category = ext_to_cat.get(ext)
                if not category:
                    continue  # Skip unclassified files to be safe

                target_dir = root / category
                target_dir.mkdir(exist_ok=True)
                dest = target_dir / item.name

                # If destination exists, append counter
                if dest.exists():
                    stem = item.stem
                    counter = 1
                    while dest.exists():
                        dest = target_dir / f"{stem}_{counter}{ext}"
                        counter += 1

                shutil.move(str(item), str(dest))
                moved_counts[category] = moved_counts.get(category, 0) + 1
                total_moved += 1

            return {
                "success": True,
                "folder": str(root),
                "total_files_organized": total_moved,
                "breakdown": {k: v for k, v in moved_counts.items() if v > 0},
                "message": f"Organized {total_moved} files in {root.name} into categories",
            }
        except Exception as e:
            logger.error("[FileManager] organize_directory error: %s", e)
            return {"success": False, "error": str(e)}

    # ── 8. Folder Summary ─────────────────────────────────────────────────────

    def get_directory_summary(self, folder_path: Path | str) -> Dict[str, Any]:
        """Generates summary statistics of items, sizes, and top file types."""
        root = self._resolve_path(folder_path)
        if not root.exists() or not root.is_dir():
            return {"success": False, "error": f"Directory not found: {root}"}

        file_count = 0
        dir_count = 0
        total_size = 0
        ext_counts: Dict[str, int] = {}
        largest_files: List[Tuple[str, int]] = []

        try:
            for item in root.iterdir():
                if item.is_dir():
                    dir_count += 1
                else:
                    file_count += 1
                    try:
                        sz = item.stat().st_size
                        total_size += sz
                        ext = item.suffix.lower() or "(no ext)"
                        ext_counts[ext] = ext_counts.get(ext, 0) + 1
                        largest_files.append((item.name, sz))
                    except (PermissionError, FileNotFoundError):
                        pass

            largest_files.sort(key=lambda x: x[1], reverse=True)
            top_5_largest = [
                {"name": name, "size_mb": round(sz / (1024 * 1024), 2)}
                for name, sz in largest_files[:5]
            ]

            return {
                "success": True,
                "path": str(root),
                "files": file_count,
                "directories": dir_count,
                "total_size_mb": round(total_size / (1024 * 1024), 2),
                "top_extensions": sorted(ext_counts.items(), key=lambda x: x[1], reverse=True)[:5],
                "largest_files": top_5_largest,
            }
        except Exception as e:
            logger.error("[FileManager] get_directory_summary error: %s", e)
            return {"success": False, "error": str(e)}


# Global singleton instance
file_manager = FileManager()