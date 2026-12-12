"""Evaluations against the real model. They cost money, so they only run on request:

ATIENDE_RUN_EVALS=1 ANTHROPIC_API_KEY=... uv run pytest tests/evals
"""

import os

import pytest


def pytest_collection_modifyitems(config, items):
    if os.environ.get("ATIENDE_RUN_EVALS") == "1":
        return
    skip = pytest.mark.skip(reason="set ATIENDE_RUN_EVALS=1 to call the real model")
    for item in items:
        if "tests/evals" in item.nodeid.replace("\\", "/"):
            item.add_marker(skip)
