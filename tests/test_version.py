import re
from pathlib import Path

from pve_invoicer import __version__


def test_package_and_pyproject_versions_match():
    text = (Path(__file__).parent.parent / "pyproject.toml").read_text()
    assert re.search(r'^version = "([^"]+)"', text, re.M).group(1) == __version__
