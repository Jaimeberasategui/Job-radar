"""Every check a change has to pass, all at the same time.

  python tests/check.py                  style, format, types, private data and all tests (what the commit hook runs)
  python tests/check.py dependencies     known security problems in the packages used (needs the internet)
  python tests/check.py style tests ...  only these

The tools come from requirements-dev.txt. GitHub runs the same on every push: .github/workflows/checks.yml
"""

import os
import re
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PY = sys.executable
TOOLS = {
    "style": [[PY, "-m", "ruff", "check", "."]],
    "format": [[PY, "-m", "ruff", "format", "--check", "."]],
    "types": [[PY, "-m", "mypy"]],
    "dependencies": [[PY, "-m", "pip_audit", "-r", "requirements.txt"]],
    "tests": [*([PY, f"tests/{p.name}"] for p in sorted((ROOT / "tests").glob("test_*.py"))), [PY, "tests/check_tailoring.py"]],
}
USUAL = ["style", "format", "types", "private", "tests"]
# what must never be in the project: people's folders, settings with keys, the private folder, and the keys themselves
NEVER = re.compile(r"^(people/(?!example/)|private/|\.env$|.*/\.env$|shared/jobs/)")
KEYS = re.compile(rb"sk-ant-[\w-]{20,}|\bfc-[0-9a-f]{32}\b|\bgh[pousr]_\w{30,}|github_pat_\w{30,}|\bAKIA[0-9A-Z]{16}\b|-----BEGIN [A-Z ]*PRIVATE KEY-----")


def private():
    """Files and keys that would be published by mistake. Looks at what git holds, which is what would be uploaded."""
    names = subprocess.run(["git", "ls-files", "-z"], cwd=ROOT, capture_output=True, check=True).stdout.decode().split("\0")
    bad = [f"{n}: must not be in the project" for n in names if NEVER.match(n)]
    for n in filter(None, names):
        if (ROOT / n).is_file() and KEYS.search((ROOT / n).read_bytes()):
            bad.append(f"{n}: contains something that looks like a key")
    return bad


def run(command):
    start = time.time()
    # git tells a hook which repository it is in; a test that makes its own must not inherit that
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")} | {"PYTHONIOENCODING": "utf-8"}
    p = subprocess.run(command, cwd=ROOT, capture_output=True, text=True, encoding="utf-8", errors="replace", env=env)
    return " ".join(command[1:]).removeprefix("-m "), p.returncode, p.stdout + p.stderr, time.time() - start


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    asked = sys.argv[1:] or USUAL
    if unknown := [a for a in asked if a not in TOOLS and a != "private"]:
        sys.exit(f"Not a check: {', '.join(unknown)}. Choose from: {', '.join([*TOOLS, 'private'])}")
    failed = 0
    if "private" in asked:
        bad = private()
        failed += bool(bad)
        print("FAIL  private data" if bad else "ok    private data", *bad, sep="\n      ")
    with ThreadPoolExecutor(max_workers=min(4, os.cpu_count() or 2)) as pool:
        for name, code, out, took in pool.map(run, [c for a in asked for c in TOOLS.get(a, [])]):
            print(f"{'FAIL' if code else 'ok  '}  {name} ({took:.0f} s)")
            if code:
                failed += 1
                print("\n".join("      " + line for line in out.strip().splitlines()[-40:]))
    sys.exit(f"\n{failed} failed." if failed else 0)


if __name__ == "__main__":
    main()
