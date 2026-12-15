"""Test a staged snapshot using synthetic data in an isolated Git repository."""

import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_ark_guard_checks_index_without_echoing_values(tmp_path):
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    script = ROOT / "scripts" / "check_ark_keys.sh"
    sample = "ark-" + "-".join("0" * width for width in (8, 4, 4, 4, 12, 5))
    source = tmp_path / "example.py"
    source.write_text(f'key = "{sample}"\n')
    subprocess.run(["git", "add", source.name], cwd=tmp_path, check=True)
    source.write_text('key = os.getenv("ARK_API_KEY")\n')

    result = subprocess.run(["sh", script], cwd=tmp_path, capture_output=True, text=True)
    assert result.returncode == 1
    assert "Ark" in result.stderr
    assert sample not in result.stderr + result.stdout

    subprocess.run(["git", "add", source.name], cwd=tmp_path, check=True)
    subprocess.run(["sh", script], cwd=tmp_path, check=True)
