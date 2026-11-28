"""Guards the public repo: no email addresses, no real user names in paths, no tokens."""
import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BAD = [
    (r"[\w.+-]+@(?!noreply\.)[\w-]+\.(com|net|org|edu|sg)\b", "email address"),
    (r"C:\\{1,2}Users\\{1,2}(?!you\b|<you>|\\)\w+", "Windows user path"),
    (r"/Users/(?!<you>|you\b)\w+", "Mac user path"),
    (r"/home/(?!runner)\w+", "Linux home path"),
    (r"(ghp_|github_pat_|sk-)[A-Za-z0-9_]{16,}", "access token"),
]


def test_no_personal_strings_in_tracked_files():
    files = subprocess.run(["git", "ls-files"], cwd=ROOT, capture_output=True, text=True).stdout.split()
    if not files:  # not a git checkout (e.g. a downloaded ZIP)
        files = [str(p.relative_to(ROOT)) for p in ROOT.rglob("*") if p.is_file() and ".git" not in p.parts and "__pycache__" not in p.parts]
    hits = []
    for f in files:
        if f.endswith("test_privacy.py") or f.endswith((".png", ".jpg")):
            continue
        text = (ROOT / f).read_text(encoding="utf-8", errors="ignore")
        for pat, what in BAD:
            for m in re.finditer(pat, text):
                hits.append(f"{f}: {what}: {m.group(0)}")
    assert not hits, hits
