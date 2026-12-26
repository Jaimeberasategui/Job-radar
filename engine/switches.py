"""Sources that are off unless you turn them on in .env, and why.

RADAR_LINKEDIN=1  search LinkedIn through treg. LinkedIn's terms forbid automated copying, so never turn this on for a
                  version other people use.
RADAR_CONTACTS=1  look up people to write to. That is personal data about people who never agreed to it (GDPR).
"""
import os
import shutil
from pathlib import Path


def linkedin():
    return os.environ.get("RADAR_LINKEDIN") == "1"


def contacts():
    return os.environ.get("RADAR_CONTACTS") == "1"


def treg():
    """Path of the treg command, or None. Without it the search still works; company growth is left out."""
    home = Path.home() / ".local" / "bin"
    return os.environ.get("TREG_BIN") or shutil.which("treg") or next((str(p) for p in (home / "treg.exe", home / "treg") if p.exists()), None)
