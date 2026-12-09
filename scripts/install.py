#!/usr/bin/env python3
"""Preview or install one shared copy for Codex and Claude Code."""
import argparse
import os
from pathlib import Path
import shutil
import subprocess
import sys

FILES = ("SKILL.md", "README.md", "LICENSE", "agents/openai.yaml",
         "scripts/ref_check.py", "scripts/install.py", "scripts/self_test.py",
         "references/venue_rules.json")


def setting(name, default):
    return Path(os.environ.get(name) or default).expanduser().resolve()


def same_target(link, target):
    return link.exists() and target.exists() and os.path.samefile(link, target)


def install(write=False):
    source = Path(__file__).resolve().parents[1]
    user_dir = Path.home()
    shared = setting("AGENT_SKILLS_DIR", user_dir / ".agents" / "skills") / "ref-check"
    links = [setting("CODEX_HOME", user_dir / ".codex") / "skills" / "ref-check",
             setting("CLAUDE_CONFIG_DIR", user_dir / ".claude") / "skills" / "ref-check"]
    # Check all destinations before copying or creating any link.
    for relative in FILES:
        if not (source / relative).is_file():
            raise ValueError(f"Incomplete package: {relative}")
    if os.path.lexists(shared) and not shared.is_dir():
        raise ValueError("Shared destination is not a directory")
    if shared.exists() and shared.resolve() != source:
        for relative in FILES:
            target = shared / relative
            if target.exists() and (not target.is_file() or target.read_bytes() != (source / relative).read_bytes()):
                raise ValueError(f"Existing shared installation differs: {relative}; review before updating")
        unexpected = [p for p in shared.rglob("*") if p.is_file()
                      and p.relative_to(shared).as_posix() not in FILES
                      and "__pycache__" not in p.parts]
        if unexpected:
            raise ValueError("Shared destination contains unrelated files; choose an empty AGENT_SKILLS_DIR")
    for link in links:
        if os.path.lexists(link) and not same_target(link, shared):
            raise ValueError(f"Existing agent entry points elsewhere: {link}")
    print(f"Shared copy: {shared}")
    for link in links:
        print(f"Agent link:  {link}")
    if not write:
        print("Preview only. Add --write to install.")
        return
    if shared.resolve() != source:
        shared.mkdir(parents=True, exist_ok=True)
        for relative in FILES:
            target = shared / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            if not target.exists():
                shutil.copy2(source / relative, target)
    for link in links:
        if same_target(link, shared):
            continue
        link.parent.mkdir(parents=True, exist_ok=True)
        try:
            link.symlink_to(shared, target_is_directory=True)
        except OSError:
            if os.name != "nt" or os.path.lexists(link):
                raise
            environment = dict(os.environ, REF_CHECK_LINK=str(link), REF_CHECK_TARGET=str(shared))
            subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command",
                            "New-Item -ItemType Junction -Path $env:REF_CHECK_LINK "
                            "-Target $env:REF_CHECK_TARGET -ErrorAction Stop | Out-Null"],
                           env=environment, check=True)
        if not same_target(link, shared):
            raise ValueError(f"Link verification failed: {link}")
    print("Installed. Both agents resolve to the shared copy.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--write", action="store_true")
    arguments = parser.parse_args()
    try:
        install(arguments.write)
    except (ValueError, OSError, subprocess.CalledProcessError) as error:
        print(f"ref-check install: {error}", file=sys.stderr)
        sys.exit(2)
