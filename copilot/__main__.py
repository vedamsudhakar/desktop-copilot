"""Single entry point, also used by the packaged app: python -m copilot [supervisor|desktop|agent|voice|cli]"""
from __future__ import annotations

import sys


def main(argv: list[str] | None = None) -> None:
    role = (argv if argv is not None else sys.argv[1:])[:1] or ["supervisor"]
    role_name = role[0]
    if role_name == "supervisor":
        from copilot.supervisor import main as run
    elif role_name == "desktop":
        from copilot.desktop.__main__ import main as run
    elif role_name == "agent":
        from copilot.agent.__main__ import main as run
    elif role_name == "voice":
        from copilot.voice.__main__ import main as run
    elif role_name == "cli":
        from copilot.agent.cli import main as run
    else:
        sys.exit(f"unknown role {role_name!r}; use supervisor, desktop, agent, voice or cli")
    run()


if __name__ == "__main__":
    main()
