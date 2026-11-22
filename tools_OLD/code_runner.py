"""
Code execution tool.
"""
import subprocess
import os
import tempfile
import sys
from typing import Dict, Any, Optional
from loguru import logger

class CodeRunnerTool:
    """Tool for running Python code and shell commands."""
    
    def __init__(self):
        # Extremely basic blocklist for dangerous commands
        self.dangerous_keywords = [
            "rm -rf", "format", "del /s", "del /f", "del /q", 
            "rd /s", "mkfs", "dd if=", "diskpart", "shutdown"
        ]

    def _is_safe_command(self, command: str) -> bool:
        """Check if command contains obviously dangerous patterns."""
        cmd_lower = command.lower()
        return not any(keyword in cmd_lower for keyword in self.dangerous_keywords)

    def run_python(self, code: str, timeout: int = 30) -> Dict[str, Any]:
        """Run Python code and capture output."""
        try:
            # Create a temporary file to store the code
            with tempfile.NamedTemporaryFile(suffix=".py", delete=False, mode="w", encoding="utf-8") as temp_file:
                temp_file.write(code)
                temp_path = temp_file.name

            try:
                # Execute the temp file
                result = subprocess.run(
                    [sys.executable, temp_path],
                    capture_output=True,
                    text=True,
                    timeout=timeout
                )
                
                output = {
                    "stdout": result.stdout,
                    "stderr": result.stderr,
                    "returncode": result.returncode
                }
                
                msg = "Code executed successfully" if result.returncode == 0 else "Code executed with errors"
                return {"success": True, "result": output, "message": msg}
                
            finally:
                # Clean up the temp file
                if os.path.exists(temp_path):
                    os.remove(temp_path)
                    
        except subprocess.TimeoutExpired:
            return {"success": False, "result": None, "message": f"Code execution timed out after {timeout} seconds"}
        except Exception as e:
            logger.error(f"Error running Python code: {e}")
            return {"success": False, "result": None, "message": str(e)}

    def run_command(self, command: str, timeout: int = 30) -> Dict[str, Any]:
        """Run a shell command safely (no shell=True).

        This splits the command into arguments and blocks compound shell operators
        and redirections. It returns an error for unsafe patterns instead of
        executing them via a shell.
        """
        import shlex
        try:
            if not self._is_safe_command(command):
                return {"success": False, "result": None, "message": "Command blocked for safety reasons."}

            # Disallow compound and redirection operators that require a shell
            for op in ['&&', ';', '|', '>', '<', '$(', '`']:
                if op in command:
                    return {"success": False, "result": None, "message": "Compound shell operations are not allowed."}

            args = shlex.split(command)
            if not args:
                return {"success": False, "result": None, "message": "No command provided."}

            result = subprocess.run(
                args,
                shell=False,
                capture_output=True,
                text=True,
                timeout=timeout
            )

            output = {
                "stdout": result.stdout,
                "stderr": result.stderr,
                "returncode": result.returncode
            }

            return {"success": True, "result": output, "message": f"Command returned code {result.returncode}"}

        except subprocess.TimeoutExpired:
            return {"success": False, "result": None, "message": f"Command timed out after {timeout} seconds"}
        except FileNotFoundError as e:
            return {"success": False, "result": None, "message": f"Executable not found: {e}"}
        except Exception as e:
            logger.error(f"Error running command: {e}")
            return {"success": False, "result": None, "message": str(e)}

    def run_file(self, file_path: str) -> Dict[str, Any]:
        """Run a Python or batch file."""
        try:
            if not os.path.exists(file_path):
                return {"success": False, "result": None, "message": f"File not found: {file_path}"}
                
            _, ext = os.path.splitext(file_path)
            
            if ext.lower() == ".py":
                result = subprocess.run([sys.executable, file_path], capture_output=True, text=True)
            elif ext.lower() in [".bat", ".cmd"]:
                result = subprocess.run([file_path], shell=True, capture_output=True, text=True)
            else:
                return {"success": False, "result": None, "message": f"Unsupported file type: {ext}"}
                
            output = {
                "stdout": result.stdout,
                "stderr": result.stderr,
                "returncode": result.returncode
            }
            
            return {"success": True, "result": output, "message": f"Executed {file_path}"}
            
        except Exception as e:
            logger.error(f"Error running file {file_path}: {e}")
            return {"success": False, "result": None, "message": str(e)}

    def install_package(self, package: str) -> Dict[str, Any]:
        """Pip install a Python package."""
        try:
            if not self._is_safe_command(package):
                return {"success": False, "result": None, "message": "Unsafe package name."}
                
            result = subprocess.run(
                [sys.executable, "-m", "pip", "install", package],
                capture_output=True,
                text=True
            )
            
            if result.returncode == 0:
                return {"success": True, "result": result.stdout, "message": f"Successfully installed {package}"}
            else:
                return {"success": False, "result": result.stderr, "message": f"Failed to install {package}"}
                
        except Exception as e:
            logger.error(f"Error installing package {package}: {e}")
            return {"success": False, "result": None, "message": str(e)}

    def execute(self, action: str, **kwargs) -> Dict[str, Any]:
        """Execute a code runner action."""
        actions = {
            "run_python": self.run_python,
            "run_command": self.run_command,
            "run_file": self.run_file,
            "install_package": self.install_package
        }
        
        if action in actions:
            try:
                return actions[action](**kwargs)
            except TypeError as e:
                return {"success": False, "result": None, "message": f"Invalid arguments for {action}: {e}"}
        
        return {"success": False, "result": None, "message": f"Unknown action: {action}"}
