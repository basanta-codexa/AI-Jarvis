import importlib.util
from pathlib import Path


def load_main():
    path = Path(__file__).resolve().parent.parent / "main.py"
    spec = importlib.util.spec_from_file_location("jarvis_main", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_launch_mode_mapping():
    main = load_main()
    assert main.launch_mode([]) == "gui"
    assert main.launch_mode(["--cli"]) == "cli"
    assert main.launch_mode(["--wake"]) == "wake"
    assert main.launch_mode(["--wake", "--cli"]) == "wake"
    assert main.launch_mode(["--help"]) == "help"
    assert main.launch_mode(["-h"]) == "help"


def test_cli_on_message_formats_roles(capsys):
    main = load_main()
    main._cli_on_message("system", "Tool executed: get_time")
    main._cli_on_message("jarvis", "Hello, sir.")
    out = capsys.readouterr().out
    assert "[System]: Tool executed: get_time" in out
    assert "JARVIS: Hello, sir." in out
