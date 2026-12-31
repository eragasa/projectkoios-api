"""Provide checkout-relative resource access for the root API tests."""

from __future__ import annotations

import pathlib

import pytest


@pytest.fixture(scope="session")
def repository_root(pytestconfig: pytest.Config) -> pathlib.Path:
    """Return the checkout selected by the root API test configuration."""
    return pytestconfig.rootpath
