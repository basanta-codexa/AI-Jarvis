# ──────────────────────────────────────────────────────────────────────────────
#  main.py  –  AI JARVIS entry point
# ──────────────────────────────────────────────────────────────────────────────
"""
Usage:
    python main.py          → Launch the cinematic GUI  (default)
    python main.py --cli    → Run in terminal (no GUI)
    python main.py --wake   → Terminal wake-word mode ("Hey JARVIS"…)
    python main.py --help   → Show this help
"""
import sys
import os

# Ensure stdout can handle unicode
if hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

# Add src to path
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "src"))

BANNER = r"""
   ___    _    ____  __     __ ___  ____
  |_ _|  / \  |  _ \ \ \   / /|_ _|/ ___|
   | |  / _ \ | |_) | \ \ / /  | | \___ \
   | | / ___ \|  _ <   \ V /   | |  ___) |
  |___/_/   \_\_| \_\   \_/   |___||____/

  J.A.R.V.I.S. — Neural Interface v2.0
  Just A Rather Very Intelligent System
"""


def launch_gui():
    print(BANNER)
    print("  Initializing neural interface…\n")
    from ai_jarvis.core.orchestrator import JarvisOrchestrator
    from ai_jarvis.ui.gui import JarvisGUI

    orch = JarvisOrchestrator()
    gui = JarvisGUI(orch)
    gui.run()


def _cli_on_message(role, text):
    prefix = {
        "user": "\n  You",
        "jarvis": "\n  JARVIS",
        "system": "  [System]",
        "error": "  [Error]",
    }.get(role, f"  [{role}]")
    print(f"{prefix}: {text}")


def launch_cli():
    print(BANNER)
    from ai_jarvis.core.orchestrator import JarvisOrchestrator

    orch = JarvisOrchestrator()
    orch.on_message = _cli_on_message
    print("  Type a command (or 'exit' to quit)\n")

    while True:
        try:
            cmd = input("  You: ").strip()
            if not cmd:
                continue
            orch.process_sync(cmd)
            if getattr(orch, "request_shutdown", False) or cmd.lower() in (
                "exit", "quit", "shutdown", "bye", "goodbye",
            ):
                break
        except (KeyboardInterrupt, EOFError):
            orch.tts.speak("Goodbye!")
            break

    orch.shutdown()


def launch_wake_cli():
    """Terminal wake-word mode: say the wake phrase, then the command."""
    print(BANNER)
    from ai_jarvis.core.orchestrator import JarvisOrchestrator
    from ai_jarvis.config.settings import USER_NAME, WAKE_WORD_PHRASE

    orch = JarvisOrchestrator()
    orch.on_message = _cli_on_message

    if not orch.wake_word_available:
        print(f"  Wake word unavailable — {orch.wake_word_unavailable_reason}")
        orch.shutdown()
        return

    orch.set_wake_word_enabled(True)
    display = WAKE_WORD_PHRASE.title().replace("Jarvis", "JARVIS")
    print(f"  Say '{display}'… (Ctrl+C to exit)\n")
    try:
        while True:
            result = orch.wait_for_wake_word()
            if not result.detected:
                if result.error:
                    print(f"  Wake word stopped — {result.error}")
                    break
                continue
            cmd = result.remainder
            if not cmd:
                print("\n  JARVIS: Yes?")
                orch.tts.speak(f"Yes, {USER_NAME}?")
                orch.tts.wait_idle()
                print("  Listening…")
                cmd = orch.stt.listen() or ""
                if not cmd:
                    continue
            orch.process_sync(cmd)
            if getattr(orch, "request_shutdown", False) or cmd.lower() in (
                "exit", "quit", "shutdown", "bye", "goodbye",
            ):
                break
    except (KeyboardInterrupt, EOFError):
        orch.tts.speak("Goodbye!")
    orch.shutdown()


def launch_mode(args) -> str:
    """Map CLI flags to a mode: help | wake | cli | gui (default)."""
    if "--help" in args or "-h" in args:
        return "help"
    if "--wake" in args:
        return "wake"
    if "--cli" in args:
        return "cli"
    return "gui"


if __name__ == "__main__":
    mode = launch_mode(sys.argv[1:])
    if mode == "help":
        print(__doc__)
        sys.exit(0)
    elif mode == "wake":
        launch_wake_cli()
    elif mode == "cli":
        launch_cli()
    else:
        launch_gui()
