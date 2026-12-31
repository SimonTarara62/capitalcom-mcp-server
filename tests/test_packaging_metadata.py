"""Offline guard: licence metadata uses the PEP 639 form."""

import re
from pathlib import Path

PYPROJECT = (Path(__file__).resolve().parents[1] / "pyproject.toml").read_text(encoding="utf-8")


def test_license_is_an_spdx_expression():
    assert re.search(r'^license = "Apache-2\.0"$', PYPROJECT, re.MULTILINE)


def test_license_files_are_declared():
    assert re.search(r'^license-files = \["LICENSE", "NOTICE"\]$', PYPROJECT, re.MULTILINE)


def test_no_legacy_license_classifier():
    assert "License :: OSI Approved" not in PYPROJECT


def test_build_backend_supports_pep_639():
    assert 'requires = ["setuptools>=77.0"' in PYPROJECT


def test_sdk_pin():
    assert '"capitalcom-cli>=0.8.3,<0.9"' in PYPROJECT


def test_python_range():
    assert re.search(r'^requires-python = ">=3\.11"$', PYPROJECT, re.MULTILINE)
    found = re.findall(r'"Programming Language :: Python :: (3\.\d+)"', PYPROJECT)
    assert found == ["3.11", "3.12", "3.13", "3.14"]


def test_fastmcp_pin():
    assert '"fastmcp>=4.2.9,<5"' in PYPROJECT
