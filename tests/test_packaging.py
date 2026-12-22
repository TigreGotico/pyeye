"""The distribution carries the notices of the upstream projects."""

from importlib.metadata import distribution
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def test_upstream_notices():
    holder = "Jos De Roo, KNoWS office of IDLab, Ghent University - imec"
    assert f"Copyright 2006-2026 {holder}" in (ROOT / "LICENSE-EYE").read_text()
    assert f"Copyright 2025-2026 {holder}" in (ROOT / "LICENSE-EYELING").read_text()


def test_distribution_metadata_names_every_licence_file():
    files = distribution("pyeye-reasoner").metadata.get_all("License-File")
    assert {"LICENSE", "LICENSE-EYE", "LICENSE-EYELING"} <= set(files)
