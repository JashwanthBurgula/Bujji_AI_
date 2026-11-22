"""
generate_bujji_master_report.py
Generates the comprehensive, executive-level Microsoft Word (.docx) project report:
"BUJJI AI: AUTONOMOUS DESKTOP OPERATING SYSTEM & MULTI-AGENT SWARM (MAS)"
Prepared for Enterprise Presentations, CTO Demonstrations, and Strategic Investments.
Lead Systems Architect: Jashwanth Burgula
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

import docx
from docx import Document
from docx.shared import Inches, Pt, RGBColor
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.enum.table import WD_TABLE_ALIGNMENT, WD_ALIGN_VERTICAL
from docx.oxml import OxmlElement, parse_xml
from docx.oxml.ns import nsdecls, qn

OUTPUT_PATH = Path(r"D:\AI_Bujji\Bujji_AI\Bujji_Master_Architecture_and_System_Report.docx")

# Enterprise Color Palette
HEX_PRIMARY = "0F2537"       # Deep Executive Navy
HEX_SECONDARY = "006699"     # Tech Blue Accent
HEX_HIGHLIGHT = "D97706"     # Warm Amber Accent
HEX_DARK_TEXT = "1E293B"     # Slate Text
HEX_LIGHT_BG = "F8FAFC"      # Soft Slate Background
HEX_CARD_BORDER = "CBD5E1"   # Border Grey
HEX_SUCCESS = "166534"       # Deep Emerald Green

COLOR_PRIMARY = RGBColor(15, 37, 55)
COLOR_SECONDARY = RGBColor(0, 102, 153)
COLOR_DARK_TEXT = RGBColor(30, 41, 59)
COLOR_MUTED = RGBColor(100, 116, 139)


def set_cell_background(cell, fill_hex):
    """Sets background color of a table cell."""
    tcPr = cell._tc.get_or_add_tcPr()
    shd = parse_xml(f'<w:shd {nsdecls("w")} w:fill="{fill_hex}"/>')
    tcPr.append(shd)


def set_cell_margins(cell, top=140, bottom=140, left=180, right=180):
    """Sets inner margins for a table cell in dxa (1 pt = 20 dxa)."""
    tcPr = cell._tc.get_or_add_tcPr()
    tcMar = parse_xml(
        f'<w:tcMar {nsdecls("w")}>'
        f'<w:top w:w="{top}" w:type="dxa"/>'
        f'<w:bottom w:w="{bottom}" w:type="dxa"/>'
        f'<w:left w:w="{left}" w:type="dxa"/>'
        f'<w:right w:w="{right}" w:type="dxa"/>'
        f'</w:tcMar>'
    )
    tcPr.append(tcMar)


def add_callout(doc, title, text, icon="💡", border_hex=HEX_SECONDARY, fill_hex=HEX_LIGHT_BG):
    """Adds a stylish callout block with a colored left accent border."""
    tbl = doc.add_table(rows=1, cols=1)
    tbl.alignment = WD_TABLE_ALIGNMENT.CENTER
    tbl.autofit = False
    cell = tbl.cell(0, 0)
    cell.width = Inches(6.5)
    set_cell_background(cell, fill_hex)
    set_cell_margins(cell, top=160, bottom=160, left=240, right=200)

    tcPr = cell._tc.get_or_add_tcPr()
    borders = parse_xml(
        f'<w:tcBorders {nsdecls("w")}>'
        f'<w:left w:val="single" w:sz="36" w:space="0" w:color="{border_hex}"/>'
        f'<w:top w:val="none"/>'
        f'<w:right w:val="none"/>'
        f'<w:bottom w:val="none"/>'
        f'</w:tcBorders>'
    )
    tcPr.append(borders)

    p = cell.paragraphs[0]
    p.paragraph_format.space_before = Pt(0)
    p.paragraph_format.space_after = Pt(4)
    run_title = p.add_run(f"{icon}  {title}")
    run_title.font.name = "Segoe UI"
    run_title.font.size = Pt(11)
    run_title.font.bold = True
    run_title.font.color.rgb = COLOR_PRIMARY

    p2 = cell.add_paragraph()
    p2.paragraph_format.space_before = Pt(0)
    p2.paragraph_format.space_after = Pt(0)
    run_text = p2.add_run(text)
    run_text.font.name = "Segoe UI"
    run_text.font.size = Pt(10)
    run_text.font.color.rgb = COLOR_DARK_TEXT

    doc.add_paragraph().paragraph_format.space_after = Pt(6)


def format_heading_1(doc, text):
    h = doc.add_heading(text, level=1)
    h.paragraph_format.space_before = Pt(16)
    h.paragraph_format.space_after = Pt(6)
    h.paragraph_format.keep_with_next = True
    for r in h.runs:
        r.font.name = "Segoe UI"
        r.font.size = Pt(15)
        r.font.bold = True
        r.font.color.rgb = COLOR_PRIMARY
    return h


def format_heading_2(doc, text):
    h = doc.add_heading(text, level=2)
    h.paragraph_format.space_before = Pt(12)
    h.paragraph_format.space_after = Pt(4)
    h.paragraph_format.keep_with_next = True
    for r in h.runs:
        r.font.name = "Segoe UI"
        r.font.size = Pt(12.5)
        r.font.bold = True
        r.font.color.rgb = COLOR_SECONDARY
    return h


def format_heading_3(doc, text):
    h = doc.add_heading(text, level=3)
    h.paragraph_format.space_before = Pt(8)
    h.paragraph_format.space_after = Pt(2)
    h.paragraph_format.keep_with_next = True
    for r in h.runs:
        r.font.name = "Segoe UI"
        r.font.size = Pt(11)
        r.font.bold = True
        r.font.color.rgb = COLOR_DARK_TEXT
    return h


def add_styled_paragraph(doc, text, bold_prefix=None, space_after=6):
    p = doc.add_paragraph()
    p.paragraph_format.space_before = Pt(0)
    p.paragraph_format.space_after = Pt(space_after)
    p.paragraph_format.line_spacing = 1.15
    if bold_prefix:
        r_pre = p.add_run(bold_prefix)
        r_pre.font.name = "Segoe UI"
        r_pre.font.size = Pt(10)
        r_pre.font.bold = True
        r_pre.font.color.rgb = COLOR_PRIMARY
    r_body = p.add_run(text)
    r_body.font.name = "Segoe UI"
    r_body.font.size = Pt(10)
    r_body.font.color.rgb = COLOR_DARK_TEXT
    return p


def add_bullet(doc, bold_title, text):
    p = doc.add_paragraph(style="List Bullet")
    p.paragraph_format.space_before = Pt(0)
    p.paragraph_format.space_after = Pt(3)
    p.paragraph_format.line_spacing = 1.15

    r_title = p.add_run(bold_title + " ")
    r_title.font.name = "Segoe UI"
    r_title.font.size = Pt(10)
    r_title.font.bold = True
    r_title.font.color.rgb = COLOR_PRIMARY

    r_text = p.add_run(text)
    r_text.font.name = "Segoe UI"
    r_text.font.size = Pt(10)
    r_text.font.color.rgb = COLOR_DARK_TEXT
    return p


def style_table(table, col_widths, headers, data):
    table.alignment = WD_TABLE_ALIGNMENT.CENTER
    table.autofit = False

    while len(table.rows) < len(data) + 1:
        table.add_row()

    # Header Row
    hdr_cells = table.rows[0].cells
    for i, title in enumerate(headers):
        hdr_cells[i].text = title
        hdr_cells[i].width = col_widths[i]
        set_cell_background(hdr_cells[i], HEX_PRIMARY)
        set_cell_margins(hdr_cells[i], top=140, bottom=140, left=140, right=140)
        p = hdr_cells[i].paragraphs[0]
        p.alignment = WD_ALIGN_PARAGRAPH.LEFT
        for run in p.runs:
            run.font.name = "Segoe UI"
            run.font.size = Pt(10)
            run.font.bold = True
            run.font.color.rgb = RGBColor(255, 255, 255)

    # Data Rows
    for r_idx, row_data in enumerate(data):
        row = table.rows[r_idx + 1]
        bg_hex = HEX_LIGHT_BG if r_idx % 2 == 1 else "FFFFFF"
        for c_idx, val in enumerate(row_data):
            cell = row.cells[c_idx]
            cell.text = str(val)
            cell.width = col_widths[c_idx]
            set_cell_background(cell, bg_hex)
            set_cell_margins(cell, top=100, bottom=100, left=120, right=120)
            p = cell.paragraphs[0]
            p.alignment = WD_ALIGN_PARAGRAPH.LEFT
            for run in p.runs:
                run.font.name = "Segoe UI"
                run.font.size = Pt(9.5)
                run.font.color.rgb = COLOR_DARK_TEXT


def build_document():
    doc = Document()

    # Page Margins 0.75 in
    for section in doc.sections:
        section.top_margin = Inches(0.75)
        section.bottom_margin = Inches(0.75)
        section.left_margin = Inches(0.75)
        section.right_margin = Inches(0.75)
        section.page_width = Inches(8.5)
        section.page_height = Inches(11.0)

    # Document Header & Footer
    header = doc.sections[0].header
    hp = header.paragraphs[0]
    hp.alignment = WD_ALIGN_PARAGRAPH.RIGHT
    hrun = hp.add_run("BUJJI AI: AUTONOMOUS OPERATING SYSTEM | LEAD ARCHITECT: JASHWANTH BURGULA")
    hrun.font.name = "Segoe UI"
    hrun.font.size = Pt(8.5)
    hrun.font.color.rgb = COLOR_MUTED

    footer = doc.sections[0].footer
    fp = footer.paragraphs[0]
    fp.alignment = WD_ALIGN_PARAGRAPH.CENTER
    frun = fp.add_run("CONFIDENTIAL & PROPRIETARY | BUJJI COGNITIVE ARCHITECTURE REPORT")
    frun.font.name = "Segoe UI"
    frun.font.size = Pt(8.5)
    frun.font.color.rgb = COLOR_MUTED

    # ── COVER / TITLE HEADER ───────────────────────────────────────────────────
    title_p = doc.add_paragraph()
    title_p.paragraph_format.space_before = Pt(10)
    title_p.paragraph_format.space_after = Pt(4)
    r_title = title_p.add_run("BUJJI AI: AUTONOMOUS DESKTOP OS & MULTI-AGENT SWARM")
    r_title.font.name = "Segoe UI"
    r_title.font.size = Pt(22)
    r_title.font.bold = True
    r_title.font.color.rgb = COLOR_PRIMARY

    sub_p = doc.add_paragraph()
    sub_p.paragraph_format.space_before = Pt(0)
    sub_p.paragraph_format.space_after = Pt(14)
    r_sub = sub_p.add_run("Complete Technical Architecture, Multi-Agent Swarm, Metacognitive Learning & Company Demo Dossier")
    r_sub.font.name = "Segoe UI"
    r_sub.font.size = Pt(12)
    r_sub.font.color.rgb = COLOR_SECONDARY

    # Metadata table
    meta_tbl = doc.add_table(rows=2, cols=2)
    meta_widths = [Inches(3.25), Inches(3.25)]
    meta_headers = ["Project Metadata", "System Specifications"]
    meta_data = [
        ["Lead Systems Architect: Jashwanth Burgula\nRole: Creator, AI Core & Agent Architect\nRepository: D:\\AI_Bujji\\Bujji_AI",
         "Operating System: Windows 10 / 11 (Win32 Native)\nCognitive Tier: Hybrid Tri-Brain (Edge Acoustic + Cloud Multi-Modal)\nTarget Latency: <150ms Acoustic Wake / <1.2s Real-World Turnaround"]
    ]
    style_table(meta_tbl, meta_widths, meta_headers, meta_data)
    doc.add_paragraph().paragraph_format.space_after = Pt(12)

    add_callout(
        doc,
        title="Executive Summary for Enterprise Demonstrations & Investors",
        text=(
            "Bujji AI is a production-grade, voice-first Autonomous Personal Artificial Intelligence Operating System "
            "engineered from scratch for Microsoft Windows. Unlike cloud-confined chatbots (ChatGPT, Claude) that merely "
            "output text suggestions in a browser window, Bujji is endowed with native OS agency: directly controlling "
            "Windows Win32 APIs, keyboard injection, sub-pixel cursor movement, visual element perception, PowerShell subprocess "
            "execution, live internet retrieval, and autonomous software development with closed-loop self-healing. "
            "Bujji bridges the gap between conversational human thought and physical computer execution."
        ),
        icon="🚀",
        border_hex=HEX_PRIMARY,
    )

    doc.add_page_break()

    # ── SECTION 1: THE TRI-BRAIN COGNITIVE ARCHITECTURE ────────────────────────
    format_heading_1(doc, "1. The Tri-Brain Cognitive Architecture: How Bujji Works")
    add_styled_paragraph(
        doc,
        "Human cognition does not rely on a single monolithic neural network; it operates via layered, specialized "
        "cerebral structures: sensory processing, executive decision-making, and reflective metacognition. Bujji is "
        "architected around Three Distinct Cognitive Brains that work in strict, synchronous synergy:"
    )

    format_heading_2(doc, "Brain 1: The Perception Brain (Zero-Cloud Audio Ingestion & ASR)")
    add_bullet(doc, "Offline Vosk Acoustic Recognizer (Edge Kaldi):", "Runs continuously on the microphone audio stream with an idle CPU footprint below 3%. Tuned specifically for Indian English phonetics ('Bujji', 'Buzzy', 'Buji') with a 2.0s cooldown guard and 600ms echo suppression. Operates 100% locally with zero cloud audio egress.")
    add_bullet(doc, "Dual-Stream Whisper Bilingual Engine:", "Upon wake detection, streams speech through SilenceBasedRecorder and performs 1-pass bilingual transcription (English + Telugu) using Whisper Small (quantized int8, ~500MB RAM budget).")
    add_bullet(doc, "Phonetic Normalizer & ASR Canonicalizer:", "Pre-filters speech slips before cognitive parsing. Automatically canonicalizes misheard phonemes (e.g., repairing 'I am just short' -> 'I am Jashwanth', 'buzzy' -> 'Bujji', and 'I am hendrik' -> 'I am hungry').")

    format_heading_2(doc, "Brain 2: The Executive Reasoning Brain (Multi-Agent Swarm - MAS)")
    add_bullet(doc, "IntentEngine (Deterministic Fast-Path):", "Evaluates utterances against regex graphs in sub-millisecond time (<1ms). Routes direct device commands, media actions, cursor moves, and compound plans without incurring cloud LLM latency.")
    add_bullet(doc, "AgentCoordinator Master Dispatcher:", "Evaluates confidence across a decentralized swarm of 7 specialized agents. Highest confidence agent claims execution.")
    add_bullet(doc, "Tier Allocation Engine:", "Directs tasks across three computational tiers: Tier 1 (Deterministic Zero-Cost Fast-Path), Tier 2 (Local Edge SLM: Qwen2.5 7B/3B on Ollama for offline privacy), and Tier 3 (Cloud Multi-Modal LLM: Gemini 3.5 Flash-Lite for deep reasoning, coding, and screen vision).")

    format_heading_2(doc, "Brain 3: The Subconscious Memory, Visual & Actuation Brain")
    add_bullet(doc, "Semantic Visual Locator (vision_click.py):", "Combines Windows UI Automation (UIA) tree traversal with Gemini Multimodal Vision grounding to locate and click any visual element on the screen.")
    add_bullet(doc, "Universal Typing Engine (type_text_anywhere):", "Uses Win32 clipboard paste (Ctrl+V) and Unicode SendInput injection to type text into ANY active field (Antigravity boards, VS Code, browsers, WhatsApp, Word) without dropping characters.")
    add_bullet(doc, "Dual-Tier Persistent Memory:", "Combines SQLite relational storage for exact episodic facts and user identity with ChromaDB vector embeddings for semantic recall.")
    add_bullet(doc, "Voice & Visual Synthesizers:", "Generates natural neural speech via Microsoft Edge-TTS (en-IN-NeerjaExpressiveNeural / te-IN-ShrutiNeural) and streams audio RMS via WebSockets (ws://127.0.0.1:8765) to an animated Electron Siri-style orb.")

    doc.add_page_break()

    # ── SECTION 2: THE MULTI-AGENT SWARM (MAS) ─────────────────────────────────
    format_heading_1(doc, "2. The Multi-Agent Swarm (MAS): 7 Specialized Autonomous Agents")
    add_styled_paragraph(
        doc,
        "Rather than forcing one general-purpose prompt to handle every request, Bujji deploys an Omniscient "
        "Multi-Agent Swarm (MAS) governed by the AgentCoordinator. The system features 7 Specialized Autonomous Agents, "
        "each holding distinct domain authority, tools, and execution models:"
    )

    format_heading_2(doc, "Agent 1: CompanionAgent (Personal Empathy & Anticipatory AI)")
    add_styled_paragraph(doc, "Authority: Conversational companionship, emotional intelligence, life anticipation, and user identity.")
    add_bullet(doc, "Immediate Hunger Execution:", "When the user says 'Bujji, I am hungry', CompanionAgent doesn't just talk—it immediately opens Swiggy with the best nearby Biryani and says: 'Sir, I have opened Swiggy with the best Biryani from top nearby restaurants for you right away! Should I also check Zomato or help you pick a specific restaurant?'")
    add_bullet(doc, "Immediate Travel Concierge:", "When the user says 'I want to travel to Udaipur', it instantly launches MakeMyTrip & Google Flights and asks: 'Sir, Udaipur is a wonderful choice! When are you planning to fly, and shall I look up 5-star heritage hotels as well?'")
    add_bullet(doc, "Entertainment Anticipation:", "When the user says 'I am bored', it opens BookMyShow with today's top trending movies in nearby theaters and offers to pick the best seat.")

    format_heading_2(doc, "Agent 2: LaptopControlAgent (Master Laptop OS, Keyboard, Cursor & Visual Control)")
    add_styled_paragraph(doc, "Authority: Total physical control of Windows 10/11 desktop, keyboard, mouse, cursor, and windows.")
    add_bullet(doc, "Semantic Visual Clicking (vision_click):", "Executes commands like 'Bujji click on Biriyani', 'click close button', or 'click search'. Scans UIA controls and uses Gemini Vision to find the exact center pixel (x, y) and clicks it.")
    add_bullet(doc, "Universal Typing Anywhere:", "Executes 'Bujji type How are you' directly into whatever application is currently active (Antigravity type board, VS Code, Notepad, browser, chatbox) via Win32 clipboard and Unicode SendInput.")
    add_bullet(doc, "Cursor Positioning:", "Executes smooth cursor moves ('move cursor to close button' or 'move cursor to 500 400'), double-clicks, right-clicks, and vertical wheel scrolling.")

    format_heading_2(doc, "Agent 3: WebSearchAgent (Live Real-Time Web Intelligence)")
    add_styled_paragraph(doc, "Authority: Siri- and Gemini-style real-time internet research, news briefings, and factual synthesis.")
    add_bullet(doc, "Intelligent Query Distillation:", "Converts complex multi-clause sentences ('search about paradise movie and tell me what is the gross it made') into clean search keywords ('paradise movie box office gross collection').")
    add_bullet(doc, "Live HTML Web Extraction:", "Queries DuckDuckGo with modern Chrome headers, extracting verified live snippets containing exact figures, revenue, and facts.")
    add_bullet(doc, "Multi-Question Synthesis & Screen Display:", "Answers exact figures directly (e.g., 'Paradise grossed ₹173.37 Cr worldwide'). When asked to 'show it to me', opens Google Maps / Search in the browser.")

    format_heading_2(doc, "Agent 4: LifestyleBookingAgent (Proactive Entertainment, Dining & Travel)")
    add_styled_paragraph(doc, "Authority: Web browser workflow automation for real-world entertainment, travel, and dining.")
    add_bullet(doc, "MakeMyTrip & Google Flights:", "Automates flight discovery, route planning, and hotel reservations.")
    add_bullet(doc, "BookMyShow Movie Booking:", "Navigates directly to trending releases and cinema listings in the user's city, assisting with seat selection.")
    add_bullet(doc, "Swiggy & Zomato Ordering:", "Opens direct restaurant searches for user-preferred cuisines.")

    format_heading_2(doc, "Agent 5: CodeForgeAgent (Autonomous Senior Software Engineer)")
    add_styled_paragraph(doc, "Authority: Complete software project lifecycle from voice command to execution.")
    add_bullet(doc, "Autonomous Scaffolding:", "Translates requests into full architectures (main.py, test_main.py, requirements.txt, README.md).")
    add_bullet(doc, "Virtualenv Auto-Provisioning:", "Creates dedicated Python virtual environments (.venv) and installs verified packages automatically.")
    add_bullet(doc, "Platform Auto-Healing:", "Automatically detects Windows quirks (e.g., auto-injecting windows-curses>=2.3.0 for terminal games on Windows) and repairs AST/syntax errors.")
    add_bullet(doc, "Live Execution:", "Launches the application in an interactive window so the user sees the output immediately.")

    format_heading_2(doc, "Agent 6: AutonomousOSAgent (ReAct Terminal & File Systems Engineer)")
    add_styled_paragraph(doc, "Authority: Multi-step operating system maintenance, PowerShell commands, and file organization.")
    add_bullet(doc, "Multi-Step ReAct Planning:", "Deconstructs complex goals into sequential terminal executions, file reads, writes, and directory summaries.")
    add_bullet(doc, "Smart File System Management:", "Searches recursive directories, categorizes downloads, cleans duplicate files, and manages the Recycle Bin.")

    format_heading_2(doc, "Agent 7: RemoteCompanionAgent (WhatsApp VoIP & Calling Coordinator)")
    add_styled_paragraph(doc, "Authority: Telephony automation, multi-possibility contact search, and audio endpoint streaming.")
    add_bullet(doc, "Multi-Possibility Contact Search:", "When asked to 'call mamahia on whatsapp', searches all phonetic and cultural variants (['Mamahia', 'Mamaya', 'Mama', 'Mavayya']) until the contact card is found.")
    add_bullet(doc, "Dual-Driver Automation:", "Coordinates WhatsApp Desktop via Win32 UI Automation and Android companion devices via ADB.")

    doc.add_page_break()

    # ── SECTION 3: END-TO-END WORKFLOWS & USER FLOWS ───────────────────────────
    format_heading_1(doc, "3. End-to-End System Workflow & Real-World User Scenarios")
    add_styled_paragraph(
        doc,
        "Bujji operates on a continuous, event-driven reactive pipeline designed to ensure maximum responsiveness, "
        "minimal cognitive delay, and complete execution safety:"
    )

    wf_tbl = doc.add_table(rows=8, cols=3)
    wf_widths = [Inches(1.0), Inches(2.2), Inches(3.3)]
    wf_headers = ["Phase", "Pipeline Stage", "Operational Mechanism"]
    wf_data = [
        ["Phase 1", "Wake Detection & Audio Gate", "Offline Vosk recognizer captures 'Bujji'. Echo-guard delays suppress playback feedback. Plays yes_sir.wav greeting (<250ms)."],
        ["Phase 2", "Speech Capture & Bilingual ASR", "SilenceBasedRecorder streams audio into Whisper Small. Transcribes speech into text; auto-detects English/Telugu."],
        ["Phase 3", "Phonetic Normalization", "canonicalize_asr_text() cleans phonetic slips ('just short' -> 'Jashwanth', 'buzzy' -> 'Bujji'). Strips vocatives."],
        ["Phase 4", "Multi-Agent Swarm Dispatch", "AgentCoordinator evaluates confidence across all 7 agents. Highest confidence agent claims execution."],
        ["Phase 5", "Execution & ReAct Loop", "Agent invokes Win32 APIs, PowerShell terminal, browser, or LLM. ReAct self-healing activates if error occurs."],
        ["Phase 6", "Verification & Critic", "Critic assesses exit code, process creation, or window state. Updates working memory with final outcome."],
        ["Phase 7", "Voice Synthesis & Orb Display", "Generates natural speech via Edge-TTS (en-IN-Neerja / te-IN-Shruti). Broadcaster pushes RMS audio to Electron Orb overlay."]
    ]
    style_table(wf_tbl, wf_widths, wf_headers, wf_data)
    doc.add_paragraph().paragraph_format.space_after = Pt(12)

    format_heading_2(doc, "Scenario 1: Conversational Proactive Dining & Screen Display")
    add_bullet(doc, "Step 1 (User):", "User says: 'Bujji, I am hungry'.")
    add_bullet(doc, "Step 2 (Bujji):", "CompanionAgent triggers -> Swiggy opens in browser immediately -> Bujji speaks: 'Sir, I have opened Swiggy with the best Biryani from top nearby restaurants for you right away! Should I also check Zomato or help you pick a specific restaurant?'")
    add_bullet(doc, "Step 3 (User):", "User says: 'search top rated Biriyani points and show it to me'.")
    add_bullet(doc, "Step 4 (Bujji):", "WebSearchAgent distills query -> opens Google Maps with top rated Biryani points on screen -> Bujji speaks: 'Sir, I have pulled up the top-rated biryani spots for you, including iconic favorites like Shadab, Paradise, and Bawarchi, and displayed them on your screen.'")

    format_heading_2(doc, "Scenario 2: Semantic Visual Screen Clicking & Universal Typing")
    add_bullet(doc, "Step 1 (User):", "User says: 'Bujji click on Biriyani'.")
    add_bullet(doc, "Step 2 (Bujji):", "LaptopControlAgent invokes vision_click -> UIA & Gemini Vision locate the Biryani card on screen at (640, 480) -> moves cursor smoothly and clicks.")
    add_bullet(doc, "Step 3 (User):", "User says: 'Bujji type How are you'.")
    add_bullet(doc, "Step 4 (Bujji):", "LaptopControlAgent calls type_text_anywhere() -> pastes text via Win32 clipboard and Unicode SendInput into Antigravity type board or active input field.")

    format_heading_2(doc, "Scenario 3: Travel & Flight Concierge")
    add_bullet(doc, "Step 1 (User):", "User says: 'Bujji, I want to travel to Udaipur'.")
    add_bullet(doc, "Step 2 (Bujji):", "LifestyleBookingAgent opens MakeMyTrip and Google Flights with flights to Udaipur -> Bujji speaks: 'Sir, Udaipur is a wonderful choice! I have opened MakeMyTrip and Google Flights right now to search for the best flights. When would you like to travel, how many days will you stay, and shall I look up 5-star heritage hotels as well?'")

    doc.add_page_break()

    # ── SECTION 4: HOW BUJJI LEARNS THROUGH ITS MISTAKES ───────────────────────
    format_heading_1(doc, "4. How Bujji Learns Through Its Mistakes: Closed-Loop Experiential Learning")
    add_styled_paragraph(
        doc,
        "The defining hallmark of an advanced AI system is how it behaves when something fails. Fragile assistants crash "
        "or repeat the same mistake. Bujji is engineered with an Active Experiential Mistake Learner (mistake_learner.py) "
        "backed by an ACID-compliant SQLite knowledge base in data/bujji_memory.db."
    )

    format_heading_2(doc, "The 4-Layer Closed-Loop Self-Healing Architecture")
    add_bullet(doc, "Layer 1 (Deterministic Fast-Path Healing):", "If Win32 mouse_event fails due to desktop isolation, automatically switches to secondary controller. If curses is imported on Windows, CodeForge automatically injects windows-curses>=2.3.0 into requirements.txt and installs it in .venv.")
    add_bullet(doc, "Layer 2 (ReAct Error Reflection):", "When terminal commands return non-zero exit codes, stderr is captured, analyzed, and a patch is formulated and executed automatically up to 2 times.")
    add_bullet(doc, "Layer 3 (Critic Step-Level Verification):", "Actions must satisfy post-condition checks (e.g. verifying process ID exists or window handle is valid before reporting success).")
    add_bullet(doc, "Layer 4 (Experiential Mistake Learning Table):", "Records diagnosed failures permanently in bujji_learned_mistakes (category, trigger_pattern, past_mistake, correct_behavior). Dynamically injects learned rules into system prompts so mistakes are NEVER repeated.")

    # Mistake Learner Rules Table
    rule_tbl = doc.add_table(rows=6, cols=3)
    rule_widths = [Inches(1.5), Inches(2.3), Inches(2.7)]
    rule_headers = ["Category", "Diagnosed Past Mistake", "Enforced Corrective Behavior"]
    rule_data = [
        ["Food Concierge", "Only responded conversationally without opening food platforms.", "MUST immediately open Swiggy in the browser with top-rated Biryani and confirm."],
        ["Travel Concierge", "Ignored travel requests or gave generic text without flight search.", "MUST immediately open MakeMyTrip and Google Flights with destination flights, and ask for travel dates and hotels."],
        ["Web Search", "Searched user's conversational sentence verbatim returning 0 results.", "MUST distill clean search keywords, extract live snippets, and answer with exact numbers."],
        ["WhatsApp Calling", "Searched only one phonetic spelling and failed on spelling variations.", "MUST generate and search every possibility ('Mamahia', 'Mamaya', 'Mama', 'Mavayya') until contact is found."],
        ["Universal Typing", "pynput virtual keys dropped in webview/Antigravity boards.", "MUST use type_text_anywhere with Win32 clipboard paste and Unicode SendInput to type into ANY active field."]
    ]
    style_table(rule_tbl, rule_widths, rule_headers, rule_data)
    doc.add_paragraph().paragraph_format.space_after = Pt(12)

    doc.add_page_break()

    # ── SECTION 5: COMPREHENSIVE FEATURE MATRIX & TOOL INVENTORY ───────────────
    format_heading_1(doc, "5. Comprehensive Feature Matrix & Technology Stack Inventory")
    add_styled_paragraph(
        doc,
        "The following master inventory provides a granular mapping of every system capability, its owning agent, "
        "underlying source modules, and integrated technologies:"
    )

    feat_tbl = doc.add_table(rows=13, cols=4)
    feat_widths = [Inches(1.5), Inches(1.2), Inches(1.8), Inches(2.0)]
    feat_headers = ["Feature Capability", "Owning Agent", "Primary Module", "Tools & Technologies"]
    feat_data = [
        ["Offline Wake-Word ('Bujji')", "Perception Brain", "backend/wake.py", "Vosk Kaldi Indian English Model, SoundDevice, NumPy"],
        ["Bilingual STT Speech Input", "Perception Brain", "backend/stt/whisper_stt.py", "Whisper Small (int8), SilenceBasedRecorder, VAD"],
        ["Phonetic Speech Repair", "Perception Brain", "backend/brain/wake_normalizer.py", "Regex ASR Canonicalizer, RapidFuzz String Matcher"],
        ["Proactive Empathy & Dining", "CompanionAgent", "backend/agents/companion_agent.py", "Dialogue State Machine, Swiggy, Zomato"],
        ["Travel & Flight Concierge", "LifestyleBookingAgent", "backend/agents/lifestyle_booking_agent.py", "MakeMyTrip, Google Flights, webbrowser"],
        ["Semantic Visual Clicking", "LaptopControlAgent", "backend/computer/vision_click.py", "Win32 UI Automation, Gemini Vision Grounding"],
        ["Universal Typing Anywhere", "LaptopControlAgent", "backend/computer/windows_agent.py", "Win32 user32.dll, Clipboard Paste, SendInput"],
        ["Live Web Intelligence", "WebSearchAgent", "backend/agents/web_search_agent.py", "Google News RSS, DuckDuckGo HTML, Gemini 3.5"],
        ["Autonomous CodeForge Pro", "CodeForgeAgent", "backend/codeforge/forge.py", "Python venv, AST Parser, pytest, windows-curses"],
        ["ReAct Multi-Step OS Shell", "AutonomousOSAgent", "backend/brain/planner_agent.py", "PowerShell 5.1/7, File System API, Google GenAI"],
        ["WhatsApp Telephony Swarm", "RemoteCompanionAgent", "backend/calls/desktop_uia_driver.py", "Win32 UI Automation, ADB, Virtual Audio Cable"],
        ["Experiential Mistake Learning", "Memory Brain", "backend/memory/mistake_learner.py", "SQLite bujji_learned_mistakes, Prompt Injector"]
    ]
    style_table(feat_tbl, feat_widths, feat_headers, feat_data)
    doc.add_paragraph().paragraph_format.space_after = Pt(12)

    format_heading_2(doc, "Voice Synthesis & Visual Interface Stack")
    add_bullet(doc, "Mother Voice Edge-TTS Adapter:", "Generates natural, low-latency spoken replies using Microsoft Azure Edge-TTS neural models (en-IN-NeerjaExpressiveNeural for English, te-IN-ShrutiNeural for Telugu). Free with zero cloud API billing.")
    add_bullet(doc, "Electron Siri-Style Animated Orb:", "A lightweight (360x360), hardware-accelerated, transparent, click-through overlay positioned at the bottom-center of the screen. Communicates with Python via non-blocking WebSockets (ws://127.0.0.1:8765) and consumes 0% CPU while idle.")
    add_bullet(doc, "System Tray Notification Controller:", "Resides in the Windows Taskbar Notification Area (Hidden Icons tray), providing instant diagnostic access, log inspection, and manual override controls.")

    doc.add_page_break()

    # ── SECTION 6: SECURITY, PRIVACY & 1-CLICK DEPLOYMENT ──────────────────────
    format_heading_1(doc, "6. Security, Privacy & 1-Click Laptop Deployment")
    add_styled_paragraph(
        doc,
        "Bujji was engineered from day one to operate securely on consumer and enterprise laptops without exposing "
        "confidential user data or creating security vulnerabilities:"
    )

    format_heading_2(doc, "Ring-Fenced Execution & Security Model")
    add_bullet(doc, "Ring 0 (Safe Read / Query):", "Actions that only inspect state (e.g., checking battery, getting current time, searching files, reading logs). Executed immediately with zero user friction.")
    add_bullet(doc, "Ring 1 (Standard Automation):", "Non-destructive actions (launching applications, typing text, web browsing, moving cursor). Executed seamlessly with verification.")
    add_bullet(doc, "Ring 2 (High-Impact Destructive):", "Actions with irreversible consequences (deleting files, terminating system processes, modifying critical registry keys). Halts execution and requires explicit mandatory voice confirmation.")
    add_bullet(doc, "Zero-Leak Security Audit:", "Strict .gitignore exclusions protect all .env files, private credentials, and personal phone numbers. Repository verification confirmed 0 API keys in git history.")

    format_heading_2(doc, "1-Click Portability Engine (Run on Any Laptop)")
    add_bullet(doc, "setup_new_laptop.bat:", "A single batch script that verifies Python 3.10+ and Node.js, configures backend/venv, installs requirements.txt, downloads the 54MB offline Vosk model automatically, builds orb dependencies, and prepares environment files.")
    add_bullet(doc, "start_bujji.bat:", "Launches the full ecosystem (Electron Orb overlay, Guardian watchdog, and Python wake backend) with a single click.")
    add_bullet(doc, "stop_bujji.bat:", "Surgically terminates all backend, watchdog, and Electron instances without leaving orphaned processes.")

    doc.add_page_break()

    # ── SECTION 7: THE COMPANY LIVE DEMO SCRIPT & CTO Q&A RUNBOOK ──────────────
    format_heading_1(doc, "7. The Enterprise Company Demo Script & CTO Q&A Runbook")
    add_styled_paragraph(
        doc,
        "This section provides Jashwanth Burgula with the exact step-by-step presentation script, spoken dialogue, "
        "and technical answers to demonstrate Bujji to corporate leaders, CTOs, and hiring committees:"
    )

    add_callout(
        doc,
        title="The 2-Minute Executive Pitch (Memorize & Deliver Confidently)",
        text=(
            "\"Good morning everyone. Today, virtually all AI assistants on the market—from Siri to ChatGPT—are trapped inside a browser "
            "or a chat bubble. They can generate text, but they cannot touch your operating system, they cannot see your screen, and they cannot fix their own bugs.\n\n"
            "I built Bujji AI—a voice-first, multi-agent autonomous operating system engineered natively for Microsoft Windows. "
            "Bujji listens locally with zero cloud audio egress, reasons through a decentralized swarm of 7 specialized autonomous agents, "
            "and controls the laptop directly via native Win32 APIs, keyboard injection, and visual element perception. "
            "Whether it's building and self-healing a complete full-stack game, booking flights on MakeMyTrip, or finding and clicking visual buttons on screen, "
            "Bujji represents true computer agency.\""
        ),
        icon="🎙️",
        border_hex=HEX_SECONDARY,
    )

    format_heading_2(doc, "The 5-Step Live Demonstration Runbook")
    add_bullet(doc, "Step 1: Ambient Wake & Identity Verification", "You Say: 'Bujji, who am I?' -> Bujji Speaks: 'You are Jashwanth, my creator and lead systems architect.' (Demonstrates <150ms offline wake and persistent episodic memory).")
    add_bullet(doc, "Step 2: Proactive Dining & Real-Time Screen Display", "You Say: 'Bujji, I am hungry'. -> Bujji immediately launches Swiggy with nearby Biryani and speaks proactively. You Say: 'search top rated Biriyani points and show it to me' -> Bujji opens Google Maps with the top spots on screen.")
    add_bullet(doc, "Step 3: Travel Concierge Workflow", "You Say: 'Bujji, I want to travel to Udaipur'. -> Bujji immediately launches MakeMyTrip and Google Flights with flights to Udaipur and inquires about departure dates and heritage hotels.")
    add_bullet(doc, "Step 4: Universal Typing & Visual Screen Clicking", "You Say: 'Bujji, type How are you'. -> Bujji types directly into Antigravity or whichever app is active. You Say: 'Bujji, move cursor to close button' -> Bujji smoothly moves the mouse cursor to the active window close button.")
    add_bullet(doc, "Step 5: Autonomous CodeForge & Self-Healing", "You Say: 'Bujji, build an animated snake game in Python and run it'. -> Bujji scaffolds the repository, auto-injects windows-curses, runs AST verification, and launches the live interactive window.")

    format_heading_2(doc, "CTO Technical Q&A Cheat Sheet")
    add_bullet(doc, "Q: How is Bujji different from Rabbit R1 or AutoGPT?", "A: 'AutoGPT and Rabbit R1 rely on cloud web-browsing containers that are fragile and slow. Bujji operates on native Win32 desktop primitives with sub-millisecond local execution, offline acoustic wake detection, and an active SQLite experiential mistake learner that prevents repeating errors.'")
    add_bullet(doc, "Q: How do you guarantee user privacy and data security?", "A: 'Audio wake listening runs 100% offline via local Kaldi acoustic models. Zero audio is transmitted to the cloud. All destructive operations (deleting files, modifying registry) are ring-fenced under Ring 2 and require mandatory voice confirmation.'")
    add_bullet(doc, "Q: What is the operational cost and token budget?", "A: 'Routine device control, app launching, typing, and volume changes cost exactly $0.00 because they run deterministically on local regex graphs and Win32 APIs. Cloud multi-modal LLM calls are only invoked for complex reasoning or screen vision, keeping latency sub-second and monthly API costs negligible.'")

    # Final Strategic Vision Callout
    doc.add_paragraph().paragraph_format.space_after = Pt(8)
    add_callout(
        doc,
        title="Strategic Vision & Conclusion",
        text=(
            "Bujji AI represents the future of native desktop computing. Designed, built, and tested by Jashwanth Burgula, "
            "Bujji proves that a modern AI assistant can be proactive, empathetic, physically capable, and continuously self-learning. "
            "With enterprise-grade portability, zero-leak secrets, and native Win32 agency, Bujji is ready for production deployment."
        ),
        icon="⭐",
        border_hex=HEX_SUCCESS,
        fill_hex="F0FDF4"
    )

    doc.save(str(OUTPUT_PATH))
    print(f"Document successfully created at: {OUTPUT_PATH}")
    print(f"File size: {OUTPUT_PATH.stat().st_size} bytes")


if __name__ == "__main__":
    build_document()
