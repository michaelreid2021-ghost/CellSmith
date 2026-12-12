"""Release metadata stays aligned without building a distribution."""

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_version_metadata_files_agree() -> None:
    subprocess.run(
        [sys.executable, str(ROOT / "scripts" / "check_release_assets.py")],
        check=True,
        cwd=ROOT,
    )
