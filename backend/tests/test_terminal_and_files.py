"""
tests/test_terminal_and_files.py -- Comprehensive tests for TerminalSession and FileManager.
"""
from __future__ import annotations

import os
import shutil
import tempfile
from pathlib import Path

import pytest

from computer.terminal_session import (
    TerminalSession,
    SafetyRing,
    classify_command_safety,
    sanitize_terminal_output,
)
from computer.file_manager import FileManager, DEFAULT_CATEGORY_EXTENSIONS


class TestCommandSafetyClassification:
    def test_ring_0_safe_commands(self):
        safe_cmds = [
            "dir",
            "ls",
            "Get-ChildItem",
            "git status",
            "git log -n 5",
            "Get-Process python",
            "pytest tests/",
            "python -V",
            "echo hello",
        ]
        for cmd in safe_cmds:
            ring, prompt = classify_command_safety(cmd)
            assert ring == SafetyRing.RING_0_SAFE, f"Expected {cmd} to be Ring 0"
            assert prompt is None

    def test_ring_1_cautious_commands(self):
        cautious_cmds = [
            "mkdir my_folder",
            "New-Item -ItemType Directory -Name test",
            "Copy-Item a.txt b.txt",
            "git add .",
            "git commit -m 'feat: test'",
            "pip install requests",
            "npm install",
        ]
        for cmd in cautious_cmds:
            ring, _ = classify_command_safety(cmd)
            assert ring == SafetyRing.RING_1_CAUTIOUS, f"Expected {cmd} to be Ring 1"

    def test_ring_2_critical_commands(self):
        critical_cmds = [
            "rm file.txt",
            "del secret.docx",
            "Remove-Item -Recurse -Force ./build",
            "rmdir old_dir",
            "taskkill /F /IM notepad.exe",
            "git reset --hard HEAD~1",
            "shutdown /s /t 0",
        ]
        for cmd in critical_cmds:
            ring, prompt = classify_command_safety(cmd)
            assert ring == SafetyRing.RING_2_CRITICAL, f"Expected {cmd} to be Ring 2"
            assert prompt is not None
            assert "confirmation" in prompt.lower()

    def test_blocked_catastrophic_commands(self):
        blocked_cmds = [
            "format c:",
            "Format-Volume -DriveLetter C",
            "del C:\\Windows\\System32\\test.dll",
            "diskpart",
            "remove-item C:\\windows\\explorer.exe",
        ]
        for cmd in blocked_cmds:
            ring, prompt = classify_command_safety(cmd)
            assert ring == SafetyRing.BLOCKED, f"Expected {cmd} to be BLOCKED"
            assert prompt is not None
            assert "violates critical system security policy" in prompt


class TestTerminalSessionExecution:
    @pytest.fixture
    def session(self, tmp_path):
        return TerminalSession(initial_cwd=tmp_path)

    def test_execute_echo_command(self, session):
        res = session.execute("Write-Output 'Bujji Terminal Active'")
        assert res.success
        assert res.exit_code == 0
        assert "Bujji Terminal Active" in res.stdout

    def test_session_maintains_directory_state(self, session, tmp_path):
        sub = tmp_path / "subdir_alpha"
        sub.mkdir()
        res = session.execute(f"cd '{sub}'")
        assert res.success
        assert session.cwd == sub.resolve()

        # Check that subsequent command runs in this directory
        pwd_res = session.execute("(Get-Location).Path")
        assert pwd_res.success
        assert "subdir_alpha" in pwd_res.stdout

    def test_timeout_and_process_cleanup(self, session):
        res = session.execute("Start-Sleep -Seconds 5", timeout=0.8)
        assert res.timed_out
        assert res.exit_code == -100
        assert "timed out" in res.stderr.lower()

    def test_ring_2_requires_confirmation_flow(self, session, tmp_path):
        target = tmp_path / "temp_file.txt"
        target.write_text("sample")

        # Without confirmation: returns confirmation request, does NOT delete
        res = session.execute(f"Remove-Item '{target}'", confirmed=False)
        assert res.requires_confirmation
        assert target.exists()

        # With confirmation: executes deletion
        res2 = session.execute(f"Remove-Item '{target}'", confirmed=True)
        assert res2.exit_code == 0
        assert not target.exists()

    def test_output_capping_and_sanitization(self):
        long_text = "A" * 15000
        clean = sanitize_terminal_output(long_text, max_chars=4000)
        assert len(clean) < 5000
        assert "Output truncated" in clean


class TestFileManagerOperations:
    @pytest.fixture
    def temp_workspace(self, tmp_path):
        ws = tmp_path / "workspace"
        ws.mkdir()
        return ws

    def test_write_and_read_text_file(self, temp_workspace):
        fm = FileManager(default_root=temp_workspace)
        test_file = temp_workspace / "sample.txt"
        
        # Write
        w_res = fm.write_text_file("sample.txt", "Line 1: Hello\nLine 2: Bujji\nLine 3: Agent")
        assert w_res["success"]
        assert test_file.exists()

        # Read
        r_res = fm.read_text_file("sample.txt")
        assert r_res["success"]
        assert r_res["total_lines"] == 3
        assert "Hello" in r_res["content"]

        # Read line range
        r_slice = fm.read_text_file("sample.txt", start_line=2, end_line=2)
        assert r_slice["lines_read"] == 1
        assert "Line 2: Bujji" in r_slice["content"]

    def test_search_files(self, temp_workspace):
        fm = FileManager(default_root=temp_workspace)
        (temp_workspace / "report1.pdf").write_text("doc1")
        (temp_workspace / "report2.pdf").write_text("doc2")
        (temp_workspace / "notes.txt").write_text("notes")

        results = fm.search_files("*.pdf", base_dir=temp_workspace)
        assert len(results) == 2
        names = {r["name"] for r in results}
        assert names == {"report1.pdf", "report2.pdf"}

    def test_move_and_copy_file(self, temp_workspace):
        fm = FileManager(default_root=temp_workspace)
        src = temp_workspace / "original.txt"
        src.write_text("content")

        # Copy
        cp_res = fm.copy_file("original.txt", "copied.txt")
        assert cp_res["success"]
        assert (temp_workspace / "copied.txt").exists()
        assert src.exists()

        # Move
        mv_res = fm.move_file("original.txt", "moved.txt")
        assert mv_res["success"]
        assert (temp_workspace / "moved.txt").exists()
        assert not src.exists()

    def test_organize_directory(self, temp_workspace):
        fm = FileManager(default_root=temp_workspace)
        
        # Create loose files of different types
        (temp_workspace / "report.pdf").write_text("pdf data")
        (temp_workspace / "pic.png").write_text("image data")
        (temp_workspace / "archive.zip").write_text("zip data")
        (temp_workspace / "app.py").write_text("python code")

        res = fm.organize_directory(temp_workspace)
        assert res["success"]
        assert res["total_files_organized"] == 4

        # Verify organized folders
        assert (temp_workspace / "Documents" / "report.pdf").exists()
        assert (temp_workspace / "Images" / "pic.png").exists()
        assert (temp_workspace / "Archives" / "archive.zip").exists()
        assert (temp_workspace / "Code" / "app.py").exists()

    def test_directory_summary(self, temp_workspace):
        fm = FileManager(default_root=temp_workspace)
        (temp_workspace / "a.txt").write_text("12345")
        (temp_workspace / "b.txt").write_text("1234567890")

        summary = fm.get_directory_summary(temp_workspace)
        assert summary["success"]
        assert summary["files"] == 2
        assert len(summary["largest_files"]) == 2

    def test_refuse_protected_system_path(self, temp_workspace):
        fm = FileManager(default_root=temp_workspace)
        assert fm.is_protected_path(r"C:\Windows\System32\cmd.exe")
        
        res = fm.write_text_file(r"C:\Windows\bad.txt", "hack")
        assert not res["success"]
        assert "protected" in res["error"].lower()
