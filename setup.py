import sys
import os
import shutil
import subprocess
import httpx
from pathlib import Path
from rich.console import Console
from rich.progress import Progress, SpinnerColumn, TextColumn
from loguru import logger

console = Console()

def check_python_version():
    if sys.version_info < (3, 10):
        console.print("[bold red]Python 3.10 or higher is required. Please upgrade your Python version.[/bold red]")
        sys.exit(1)
    console.print("[bold green]Python version check passed.[/bold green]")

def check_and_pull_ollama_models():
    console.print("\n[bold blue]Checking Ollama status...[/bold blue]")
    try:
        response = httpx.get("http://localhost:11434/api/tags", timeout=5.0)
        response.raise_for_status()
        console.print("[bold green]Ollama is running.[/bold green]")
        
        models_data = response.json().get("models", [])
        installed_models = [m["name"] for m in models_data]
        
        models_to_pull = []
        if "qwen2.5:7b" not in installed_models:
            models_to_pull.append("qwen2.5:7b")
        if "nomic-embed-text:latest" not in installed_models:
            models_to_pull.append("nomic-embed-text")
            
        if models_to_pull:
            for model in models_to_pull:
                console.print(f"[bold yellow]Pulling Ollama model: {model}[/bold yellow]")
                subprocess.run(["ollama", "pull", model], check=True)
        else:
            console.print("[bold green]Required Ollama models already installed.[/bold green]")
    except (httpx.RequestError, subprocess.CalledProcessError) as e:
        console.print(f"[bold red]Ollama is not running or error occurred: {e}[/bold red]")
        console.print("[bold yellow]Please make sure Ollama is installed and running on localhost:11434.[/bold yellow]")

def create_directories():
    base_dir = Path("D:/Bujji_AI")
    directories = [
        "core", "memory", "personality", "tools", "automation",
        "voice/samples", "frontend/templates", "frontend/static",
        "database", "config", "logs", "models/wake_word", "docs"
    ]
    
    with Progress(SpinnerColumn(), TextColumn("[progress.description]{task.description}"), console=console) as progress:
        task = progress.add_task("[cyan]Creating directories...", total=len(directories))
        
        for dir_name in directories:
            (base_dir / dir_name).mkdir(parents=True, exist_ok=True)
            progress.advance(task)
            
    console.print("[bold green]Directories created successfully.[/bold green]")

def setup_env():
    base_dir = Path("D:/Bujji_AI")
    env_example = base_dir / ".env.example"
    env_file = base_dir / ".env"
    
    if env_example.exists() and not env_file.exists():
        shutil.copy(env_example, env_file)
        console.print("[bold green]Copied .env.example to .env[/bold green]")
    elif env_file.exists():
        console.print("[bold yellow].env already exists, skipping copy.[/bold yellow]")
    else:
        console.print("[bold red].env.example not found![/bold red]")

def install_playwright_browsers():
    console.print("\n[bold blue]Installing Playwright browsers...[/bold blue]")
    try:
        subprocess.run([sys.executable, "-m", "playwright", "install", "chromium"], check=True)
        console.print("[bold green]Playwright browsers installed.[/bold green]")
    except subprocess.CalledProcessError as e:
        console.print(f"[bold red]Failed to install Playwright browsers: {e}[/bold red]")

def setup_voice_instructions():
    readme_path = Path("D:/Bujji_AI/voice/samples/README.txt")
    if not readme_path.exists():
        readme_path.parent.mkdir(parents=True, exist_ok=True)
        with open(readme_path, "w", encoding="utf-8") as f:
            f.write("Voice Sample Instructions\n")
            f.write("=========================\n\n")
            f.write("1. Record a high-quality audio sample of your mother's voice.\n")
            f.write("2. The sample should be clear, without background noise.\n")
            f.write("3. Recommended length: 15 to 30 seconds.\n")
            f.write("4. Save the file as 'mother_voice.wav' in this directory.\n")
            f.write("5. Coqui TTS will use this sample for voice cloning.\n")
        console.print("[bold green]Voice instructions created.[/bold green]")

def init_database():
    console.print("\n[bold blue]Initializing Database...[/bold blue]")
    try:
        from database.setup_db import initialize_database
        initialize_database()
        console.print("[bold green]Database initialized.[/bold green]")
    except Exception as e:
        console.print(f"[bold red]Failed to initialize database: {e}[/bold red]")

def main():
    console.print("[bold magenta]Starting Bujji AI Setup...[/bold magenta]\n")
    
    check_python_version()
    create_directories()
    setup_env()
    check_and_pull_ollama_models()
    install_playwright_browsers()
    setup_voice_instructions()
    init_database()
    
    console.print("\n[bold green]==========================================[/bold green]")
    console.print("[bold green]Bujji AI Setup Completed Successfully! 🎉[/bold green]")
    console.print("[bold green]==========================================[/bold green]\n")
    console.print("Next Steps:")
    console.print("1. Review and update your [bold cyan]D:/Bujji_AI/.env[/bold cyan] file.")
    console.print("2. Add the voice sample to [bold cyan]D:/Bujji_AI/voice/samples/mother_voice.wav[/bold cyan].")
    console.print("3. Run the application.")

if __name__ == "__main__":
    main()
