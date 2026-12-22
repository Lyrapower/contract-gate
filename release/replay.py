"""Replay the historical ten stages with the pinned upstream README."""
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

root = Path(__file__).resolve().parents[1]
if len(sys.argv) != 2:
    sys.exit("Usage: python3 -I -B release/replay.py NEW_OUTPUT_DIRECTORY")
out = Path(sys.argv[1]).resolve()
if out.exists() or out.is_relative_to(root):
    sys.exit("Choose a new path outside the checkout")
with tempfile.TemporaryDirectory() as tmp:
    stage = Path(tmp) / "source"
    shutil.copytree(root, stage, ignore=shutil.ignore_patterns(".git", "__pycache__", ".venv"), symlinks=True)
    if (stage / "README.md").is_symlink():
        sys.exit("Unexpected README symlink")
    shutil.copyfile(root / "release/upstream-readme.txt", stage / "README.md")
    sys.exit(subprocess.call([sys.executable, "-I", "-B", "trusted-evidence/reproduce.py",
                              "--output", str(out)], cwd=stage))
