"""Find a Chromium-family browser (Chrome, Chromium or Edge) for printing PDFs. No side effects on import."""
from pathlib import Path


def find_browser():
    """A Chromium-family browser that can print PDFs headless: BROWSER_BIN, then Chrome/Chromium/Edge."""
    import os
    import shutil
    if os.environ.get("BROWSER_BIN"):
        return Path(os.environ["BROWSER_BIN"])
    for name in ("google-chrome", "google-chrome-stable", "chromium", "chromium-browser", "chrome", "msedge"):
        if shutil.which(name):
            return Path(shutil.which(name))
    for p in [r"C:\Program Files\Google\Chrome\Application\chrome.exe",
              r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
              r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
              "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
              "/Applications/Chromium.app/Contents/MacOS/Chromium",
              "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge"]:
        if Path(p).exists():
            return Path(p)
    return None
