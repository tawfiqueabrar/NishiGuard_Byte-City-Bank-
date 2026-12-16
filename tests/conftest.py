"""Shared test setup.

`app/rules/llm.py` loads a local `.env`, so a developer's real LLM_API_KEY would
otherwise leak into the offline tests and make them call the network (slow and
non-deterministic). Every test except `-m live` runs with the LLM switched off;
tests that need a fake LLM set the key themselves with monkeypatch.
"""

import pytest


@pytest.fixture(autouse=True)
def _offline_llm(request, monkeypatch):
    if request.node.get_closest_marker("live") is None:
        monkeypatch.delenv("LLM_API_KEY", raising=False)
