from pathlib import Path

import pytest

from codeforge.errors import CodeForgeError, GenerationError, WorkspaceError
from codeforge.parsing import parse_files
from codeforge.requirements import parse_requirements
from codeforge.workspace import Workspace, slugify, validate_relative_path

LIMITS = {"max_files": 8, "max_file_bytes": 10_000}


def block(name: str, body: str = "x = 1") -> str:
    return f"### FILE: {name}\n```python\n{body}\n```"


# ------------------------------------------------------------------- parsing
def test_parse_multiple_files_and_normalises_trailing_newline() -> None:
    files = parse_files(block("main.py") + "\n\n" + block("util.py", "y = 2\n\n"), **LIMITS)
    assert files == {"main.py": "x = 1\n", "util.py": "y = 2\n"}


def test_parse_ignores_chatter_between_blocks() -> None:
    files = parse_files("Sure!\n" + block("main.py") + "\nHope that helps", **LIMITS)
    assert list(files) == ["main.py"]


@pytest.mark.parametrize("name", ["../evil.py", "/etc/passwd.py", "a/../../b.py", "run.sh", "x.exe", "noext"])
def test_parse_rejects_unsafe_or_disallowed_names(name: str) -> None:
    with pytest.raises(GenerationError):
        parse_files(block(name), **LIMITS)


def test_parse_rejects_duplicates_empty_and_oversize() -> None:
    with pytest.raises(GenerationError, match="more than once"):
        parse_files(block("main.py") + "\n" + block("main.py"), **LIMITS)
    with pytest.raises(GenerationError, match="No files found"):
        parse_files("just prose", **LIMITS)
    with pytest.raises(GenerationError, match="larger than"):
        parse_files(block("main.py", "a" * 20_000), **LIMITS)
    with pytest.raises(GenerationError, match="More than 2"):
        parse_files("\n".join(block(f"f{i}.py") for i in range(3)), max_files=2, max_file_bytes=1000)


# ----------------------------------------------------------------- workspace
def test_slugify() -> None:
    assert slugify("Text to Speech!!") == "text_to_speech"
    assert slugify("???") == "project"
    assert len(slugify("a" * 200)) <= 40


def test_validate_relative_path_accepts_nested_simple_names() -> None:
    assert validate_relative_path("pkg/mod_1.py") == "pkg/mod_1.py"


def test_projects_get_unique_folders_and_last_project_roundtrips(tmp_path: Path) -> None:
    ws = Workspace(tmp_path)
    first, second = ws.create_project("Demo app"), ws.create_project("Demo app")
    assert (first.name, second.name) == ("demo_app", "demo_app_2")
    assert ws.last_project() is None
    ws.set_last_project(second)
    assert ws.last_project() == second


def test_write_files_is_confined_to_project(tmp_path: Path) -> None:
    ws = Workspace(tmp_path)
    project = ws.create_project("safe")
    ws.write_files(project, {"main.py": "print(1)\n", "pkg/a.py": "A = 1\n"})
    assert (project.path / "pkg" / "a.py").read_text() == "A = 1\n"
    with pytest.raises(WorkspaceError):
        ws.write_files(project, {"../escape.py": "boom"})
    assert not (tmp_path / "escape.py").exists()


def test_write_files_refuses_symlink_escape(tmp_path: Path) -> None:
    ws = Workspace(tmp_path / "root")
    project = ws.create_project("link")
    outside = tmp_path / "outside"
    outside.mkdir()
    try:
        (project.path / "pkg").symlink_to(outside, target_is_directory=True)
    except OSError:
        pytest.skip("Symlink creation requires administrative privileges on Windows")
    with pytest.raises(WorkspaceError, match="escapes"):
        ws.write_files(project, {"pkg/a.py": "A = 1\n"})
    assert not (outside / "a.py").exists()


def test_read_files_skips_venv_and_binaries(tmp_path: Path) -> None:
    ws = Workspace(tmp_path)
    project = ws.create_project("reader")
    ws.write_files(project, {"main.py": "a = 1\n"})
    (project.path / ".venv" / "lib").mkdir(parents=True)
    (project.path / ".venv" / "lib" / "junk.py").write_text("junk")
    (project.path / "data.bin").write_bytes(b"\x00\x01")
    assert ws.read_files(project) == {"main.py": "a = 1\n"}


def test_get_project_rejects_bad_names(tmp_path: Path) -> None:
    ws = Workspace(tmp_path)
    with pytest.raises(WorkspaceError):
        ws.get_project("../etc")
    with pytest.raises(WorkspaceError):
        ws.get_project("missing")


# ------------------------------------------------------------- requirements
def test_requirements_accept_plain_specs_and_comments() -> None:
    text = "pyttsx3\nrequests>=2.31,<3  # http\nrich[jupyter]==13.0\n\n"
    assert parse_requirements(text) == ["pyttsx3", "requests>=2.31,<3", "rich[jupyter]==13.0"]


@pytest.mark.parametrize(
    "bad",
    [
        "--index-url http://evil.example/simple",
        "-r other.txt",
        "git+https://github.com/x/y",
        "https://evil.example/pkg.whl",
        "pkg @ https://evil.example/pkg.zip",
        "./local",
        "name; os_name=='nt'",
    ],
)
def test_requirements_reject_options_urls_and_paths(bad: str) -> None:
    with pytest.raises(CodeForgeError):
        parse_requirements(f"good\n{bad}\n")
