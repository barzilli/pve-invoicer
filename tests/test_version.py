import tomllib
from pathlib import Path

from pve_invoicer import __version__


def test_package_and_pyproject_versions_match():
    pyproject = tomllib.loads((Path(__file__).parent.parent / "pyproject.toml").read_text())
    assert pyproject["project"]["version"] == __version__
