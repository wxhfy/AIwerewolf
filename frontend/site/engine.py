"""Build only the standard-library quick game for the browser. Never ship the service package."""

from pathlib import Path
from zipfile import ZIP_DEFLATED
from zipfile import ZipFile
from zipfile import ZipInfo

root = Path(__file__).resolve().parents[2]
files = [
    "application/matches/quick.py",
    "application/matches/timeline.py",
    "domains/werewolf/capabilities.py",
    "domains/werewolf/decision_adapter.py",
    "domains/werewolf/personas.py",
    "domains/werewolf/table_bot.py",
]
for directory in ("engine", "engine/roles", "agent_harness"):
    files.extend(p.relative_to(root / "backend").as_posix() for p in (root / "backend" / directory).glob("*.py"))

with ZipFile(Path(__file__).parent / "dist" / "rules.zip", "w", ZIP_DEFLATED) as archive:
    for name in sorted(files):
        archive.writestr(ZipInfo("backend/" + name), (root / "backend" / name).read_bytes(), compress_type=ZIP_DEFLATED)
