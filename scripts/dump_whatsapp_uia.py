"""
scripts/dump_whatsapp_uia.py -- Dump WhatsApp Desktop UIA Tree

Phase 0 Diagnostic Script:
Inspects and dumps the active UI Automation (UIA) tree of the WhatsApp Desktop
window into a structured text file and console summary.

Usage:
  # From project root D:\\AI_Bujji\\Bujji_AI:
  .\\backend\\venv\\Scripts\\python.exe scripts/dump_whatsapp_uia.py

  # Or from backend directory:
  .\\venv\\Scripts\\python.exe scripts/dump_whatsapp_uia.py

Options:
  --output, -o      Output file path (default: whatsapp_uia_dump.txt)
  --max-depth, -d   Maximum tree traversal depth (default: 30)
  --wait, -w        Seconds to wait/poll for WhatsApp window to appear (default: 8)
  --no-focus        Do not bring WhatsApp window to the foreground
"""
from __future__ import annotations

import argparse
import ctypes
import datetime
import os
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

try:
    import uiautomation as auto
except ImportError:
    print("ERROR: 'uiautomation' package not found in current Python environment.", file=sys.stderr)
    print("Please run inside Bujji venv: .\\backend\\venv\\Scripts\\python.exe scripts/dump_whatsapp_uia.py", file=sys.stderr)
    sys.exit(1)

try:
    import psutil
except ImportError:
    psutil = None

user32 = ctypes.windll.user32


def is_terminal_or_self(ctrl: auto.Control) -> bool:
    """Filter out terminals, shells, and the inspection script itself to prevent false positives."""
    try:
        pid = ctrl.ProcessId
        if pid in (os.getpid(), os.getppid()):
            return True
        if psutil:
            try:
                proc = psutil.Process(pid)
                pname = (proc.name() or "").lower()
                if pname in ("cmd.exe", "powershell.exe", "windowsterminal.exe", "wt.exe", "bash.exe", "conhost.exe"):
                    return True
            except Exception:
                pass
    except Exception:
        pass

    try:
        cls = (ctrl.ClassName or "").strip()
        if cls in (
            "CASCADIA_HOSTING_WINDOW_CLASS",
            "ConsoleWindowClass",
            "PseudoConsoleWindow",
            "WindowsTerminalHeaderClass",
        ):
            return True
    except Exception:
        pass

    try:
        name = (ctrl.Name or "").strip().lower()
        if any(term in name for term in (
            "cmd.exe",
            "powershell",
            "dump_whatsapp_uia",
            "windows terminal",
            "mingw",
            "bash",
        )):
            return True
    except Exception:
        pass

    return False


def is_whatsapp_control(ctrl: auto.Control) -> bool:
    """Positively identify the real WhatsApp Desktop application window."""
    if is_terminal_or_self(ctrl):
        return False

    name = (ctrl.Name or "").strip().lower()
    cls = (ctrl.ClassName or "").strip().lower()

    # Check process name
    proc_name = ""
    if psutil:
        try:
            proc_name = psutil.Process(ctrl.ProcessId).name().lower()
        except Exception:
            proc_name = ""

    if "whatsapp" in proc_name:
        return True

    # WinUI 3 Desktop window for WhatsApp
    if "winuidesktopwin32windowclass" in cls:
        if name == "whatsapp" or "whatsapp" in name or name == "":
            return True

    # Exact window name match
    if name == "whatsapp":
        return True

    return False


def find_whatsapp_windows() -> List[auto.Control]:
    """Find all top-level window controls associated with the real WhatsApp."""
    windows: List[auto.Control] = []
    seen_hwnds: Set[int] = set()

    root = auto.GetRootControl()

    for c in root.GetChildren():
        try:
            hwnd = c.NativeWindowHandle
            if hwnd in seen_hwnds:
                continue
            if is_whatsapp_control(c):
                # Check that it has reasonable dimensions (not a hidden 0x0 tool window)
                r = c.BoundingRectangle
                if r and r.width() > 100 and r.height() > 100:
                    windows.append(c)
                    seen_hwnds.add(hwnd)
        except Exception:
            pass

    return windows


def list_top_level_windows_summary() -> List[str]:
    """List open non-terminal top-level windows to help user diagnose window state."""
    root = auto.GetRootControl()
    summaries = []
    for c in root.GetChildren():
        try:
            if is_terminal_or_self(c):
                continue
            r = c.BoundingRectangle
            if r and r.width() > 100 and r.height() > 100:
                name = c.Name or ""
                cls = c.ClassName or ""
                summaries.append(f"  * Name={name!r} | Class={cls!r} | HWND={c.NativeWindowHandle}")
        except Exception:
            pass
    return summaries


def extract_patterns(ctrl: auto.Control) -> List[str]:
    """Detect common interactive patterns supported by the control."""
    patterns = []
    pattern_checks = [
        ("Invoke", auto.PatternId.InvokePattern),
        ("Toggle", auto.PatternId.TogglePattern),
        ("SelectionItem", auto.PatternId.SelectionItemPattern),
        ("ExpandCollapse", auto.PatternId.ExpandCollapsePattern),
        ("Value", auto.PatternId.ValuePattern),
        ("ScrollItem", auto.PatternId.ScrollItemPattern),
    ]
    for name, pid in pattern_checks:
        try:
            if ctrl.GetPattern(pid) is not None:
                patterns.append(name)
        except Exception:
            pass
    return patterns


def format_rect(r) -> str:
    """Format BoundingRectangle for clean aligned logging."""
    if not r:
        return "[no-rect]"
    try:
        return f"[L:{r.left:4d}, T:{r.top:4d}, R:{r.right:4d}, B:{r.bottom:4d} | {r.width():4d}x{r.height():4d}]"
    except Exception:
        return str(r)


def dump_tree_recursive(
    ctrl: auto.Control,
    depth: int = 0,
    max_depth: int = 30,
    out_lines: Optional[List[str]] = None,
    interesting_controls: Optional[List[Dict[str, Any]]] = None,
) -> Tuple[List[str], List[Dict[str, Any]], int]:
    """Recursively walks the control tree, dumping attributes and recording candidates."""
    if out_lines is None:
        out_lines = []
    if interesting_controls is None:
        interesting_controls = []

    total_count = 1

    indent = "  " * depth
    try:
        ctype = ctrl.ControlTypeName or str(ctrl.ControlType)
    except Exception:
        ctype = "UnknownControl"

    try:
        name = ctrl.Name or ""
    except Exception:
        name = ""

    try:
        aid = ctrl.AutomationId or ""
    except Exception:
        aid = ""

    try:
        cls_name = ctrl.ClassName or ""
    except Exception:
        cls_name = ""

    try:
        rect = ctrl.BoundingRectangle
        rect_str = format_rect(rect)
    except Exception:
        rect = None
        rect_str = "[rect-error]"

    try:
        is_enabled = bool(ctrl.IsEnabled)
    except Exception:
        is_enabled = True

    try:
        is_offscreen = bool(ctrl.IsOffscreen)
    except Exception:
        is_offscreen = False

    patterns = extract_patterns(ctrl)
    pat_str = f" | Patterns: {','.join(patterns)}" if patterns else ""
    off_str = " [OFFSCREEN]" if is_offscreen else ""
    dis_str = " [DISABLED]" if not is_enabled else ""

    line = f"{indent}- {ctype}: Name={name!r} | AutomationId={aid!r} | Class={cls_name!r} | Rect={rect_str}{pat_str}{off_str}{dis_str}"
    out_lines.append(line)

    lower_name = name.lower()
    lower_aid = aid.lower()
    lower_ctype = ctype.lower()
    is_clickable = bool("button" in lower_ctype or "invoke" in patterns or "toggle" in patterns or "splitbutton" in lower_ctype)

    keywords = ("call", "voice", "video", "audio", "phone", "chat", "header", "more", "search", "attach")
    has_kw = any(k in lower_name or k in lower_aid for k in keywords)

    if has_kw or (is_clickable and rect and rect.height() > 10 and rect.width() > 10):
        interesting_controls.append({
            "depth": depth,
            "type": ctype,
            "name": name,
            "aid": aid,
            "cls": cls_name,
            "rect": rect,
            "rect_str": rect_str,
            "patterns": patterns,
            "is_clickable": is_clickable,
            "has_keyword": has_kw,
            "offscreen": is_offscreen,
        })

    if depth < max_depth:
        try:
            children = ctrl.GetChildren()
            for child in children:
                _, _, child_count = dump_tree_recursive(
                    child,
                    depth=depth + 1,
                    max_depth=max_depth,
                    out_lines=out_lines,
                    interesting_controls=interesting_controls,
                )
                total_count += child_count
        except Exception:
            pass

    return out_lines, interesting_controls, total_count


def categorize_candidates(
    candidates: List[Dict[str, Any]],
    win_rect,
) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]], List[Dict[str, Any]]]:
    """Separates candidates into chat header, sidebar navigation, and others."""
    header_candidates = []
    sidebar_candidates = []
    other_candidates = []

    win_left = win_rect.left if win_rect else 0
    win_top = win_rect.top if win_rect else 0
    win_width = win_rect.width() if win_rect else 1200
    win_height = win_rect.height() if win_rect else 800

    sidebar_threshold_x = win_left + min(360, int(win_width * 0.35))
    header_threshold_y = win_top + min(180, int(win_height * 0.25))

    for item in candidates:
        r = item.get("rect")
        if not r or item.get("offscreen"):
            other_candidates.append(item)
            continue

        cx = (r.left + r.right) // 2
        cy = (r.top + r.bottom) // 2

        if cx < sidebar_threshold_x:
            sidebar_candidates.append(item)
        elif cy < header_threshold_y:
            header_candidates.append(item)
        else:
            other_candidates.append(item)

    return header_candidates, sidebar_candidates, other_candidates


def main():
    parser = argparse.ArgumentParser(description="Dump WhatsApp Desktop UIA Tree for Voice/Video Calling Diagnostics.")
    parser.add_argument("--output", "-o", default="whatsapp_uia_dump.txt", help="Path to write the full dump text file.")
    parser.add_argument("--max-depth", "-d", type=int, default=30, help="Maximum traversal depth (default: 30).")
    parser.add_argument("--wait", "-w", type=int, default=8, help="Seconds to poll for WhatsApp window (default: 8).")
    parser.add_argument("--no-focus", action="store_true", help="Do not bring WhatsApp window to the foreground.")
    args = parser.parse_args()

    print("=" * 76)
    print("  BUJJI Phase 0: WhatsApp Desktop UIA Inspector & Tree Dumper")
    print("=" * 76)
    print(f"Timestamp: {datetime.datetime.now().isoformat()}")
    print(f"Python:    {sys.executable}")
    print("[*] Filtering out terminal/console false positives...")

    # Poll for WhatsApp window if not immediately found
    windows = find_whatsapp_windows()
    start_poll = time.time()
    if not windows and args.wait > 0:
        print(f"[*] WhatsApp window not immediately detected. Polling for up to {args.wait} seconds...")
        print("    -> PLEASE CLICK ON WHATSAPP TO BRING IT TO THE FOREGROUND WITH A CHAT OPEN <-")
        while time.time() - start_poll < args.wait:
            time.sleep(0.8)
            windows = find_whatsapp_windows()
            if windows:
                break
            remaining = int(args.wait - (time.time() - start_poll))
            if remaining > 0:
                print(f"    Waiting for WhatsApp... ({remaining}s remaining)")

    if not windows:
        print("\n[!] WhatsApp Desktop window was NOT found!")
        print("\nOpen Non-Terminal Windows Currently Detected on Screen:")
        win_list = list_top_level_windows_summary()
        if win_list:
            for w in win_list[:10]:
                print(w)
        else:
            print("  (No visible desktop app windows detected)")

        print("\nAction Required:")
        print("1. Open WhatsApp Desktop on your screen (make sure it is not minimized).")
        print("2. Click into any contact chat so the contact name and call icons are visible.")
        print("3. Re-run this script: .\\backend\\venv\\Scripts\\python.exe scripts\\dump_whatsapp_uia.py")
        print("=" * 76)
        sys.exit(2)

    target_win = windows[0]
    win_name = target_win.Name or "WhatsApp"
    win_hwnd = target_win.NativeWindowHandle
    win_rect = target_win.BoundingRectangle

    print(f"\n[+] CONFIRMED WHATSAPP WINDOW:")
    print(f"    Name:   {win_name!r}")
    print(f"    HWND:   {win_hwnd} (0x{win_hwnd:X})")
    print(f"    Class:  {target_win.ClassName!r}")
    print(f"    Bounds: {format_rect(win_rect)}")

    if not args.no_focus and win_hwnd:
        try:
            print("[*] Restoring and bringing WhatsApp Desktop to foreground...")
            user32.ShowWindow(win_hwnd, 9)  # SW_RESTORE
            user32.SetForegroundWindow(win_hwnd)
            target_win.SetFocus()
            time.sleep(1.0)
        except Exception as e:
            print(f"[*] Window focus note: {e}")

    print(f"[*] Traversing UIA control tree (max_depth={args.max_depth})...")
    out_lines, interesting, total_elements = dump_tree_recursive(
        target_win,
        depth=0,
        max_depth=args.max_depth,
    )

    header_cands, sidebar_cands, other_cands = categorize_candidates(interesting, win_rect)

    # Prepare complete dump document
    doc_lines: List[str] = []
    doc_lines.append("=" * 80)
    doc_lines.append("BUJJI PHASE 0: WHATSAPP DESKTOP UIA TREE DUMP")
    doc_lines.append(f"Generated at: {datetime.datetime.now().isoformat()}")
    doc_lines.append(f"Target Window: {win_name!r} | HWND: {win_hwnd} | Class: {target_win.ClassName!r}")
    doc_lines.append(f"Window Geometry: {format_rect(win_rect)}")
    doc_lines.append(f"Total Elements Scanned: {total_elements}")
    doc_lines.append("=" * 80)
    doc_lines.append("")

    doc_lines.append("=" * 80)
    doc_lines.append("SECTION 1: HIGH-PRIORITY CHAT HEADER CALL CANDIDATES (Top-Right Region)")
    doc_lines.append("=" * 80)
    if header_cands:
        for c in header_cands:
            doc_lines.append(f"  [HEADER] {c['type']:20s} Name={c['name']!r:25s} Aid={c['aid']!r:25s} Rect={c['rect_str']} Patterns={c['patterns']}")
    else:
        doc_lines.append("  (No candidate elements identified in the chat header region. Is a chat open?)")
    doc_lines.append("")

    doc_lines.append("=" * 80)
    doc_lines.append("SECTION 2: LEFT SIDEBAR NAVIGATION CONTROLS (DO NOT CLICK FOR IN-CHAT CALLS)")
    doc_lines.append("=" * 80)
    if sidebar_cands:
        for c in sidebar_cands:
            doc_lines.append(f"  [SIDEBAR] {c['type']:20s} Name={c['name']!r:25s} Aid={c['aid']!r:25s} Rect={c['rect_str']}")
    else:
        doc_lines.append("  (No sidebar controls detected)")
    doc_lines.append("")

    doc_lines.append("=" * 80)
    doc_lines.append("SECTION 3: FULL COMPLETE UIA CONTROL HIERARCHY")
    doc_lines.append("=" * 80)
    doc_lines.extend(out_lines)
    doc_lines.append("")
    doc_lines.append("=" * 80)
    doc_lines.append("END OF UIA TREE DUMP")
    doc_lines.append("=" * 80)

    out_path = Path(args.output).resolve()
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text("\n".join(doc_lines), encoding="utf-8")

    print(f"\n[+] Full UIA tree successfully dumped to: {out_path}")
    print(f"    Total elements scanned: {total_elements}")
    print(f"    Header candidates:      {len(header_cands)}")
    print(f"    Sidebar items:          {len(sidebar_cands)}")

    print("\n" + "=" * 76)
    print("  CHAT HEADER CANDIDATES PREVIEW (Paste this into the chat):")
    print("=" * 76)
    if header_cands:
        for c in header_cands:
            print(f"  * {c['type']} | Name={c['name']!r} | Aid={c['aid']!r} | Rect={c['rect_str']} | Patterns={c['patterns']}")
    else:
        print("  [!] Warning: No header elements detected. Please make sure a specific chat is open on screen.")

    print("\n" + "=" * 76)
    print("  SIDEBAR PREVIEW (Confirmed Sidebar controls to avoid):")
    print("=" * 76)
    for c in sidebar_cands[:8]:
        print(f"  - {c['type']} | Name={c['name']!r} | Aid={c['aid']!r} | Rect={c['rect_str']}")
    print("=" * 76)


if __name__ == "__main__":
    main()
