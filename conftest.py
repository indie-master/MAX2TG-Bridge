"""conftest.py — add the project root to sys.path so 'app.*' imports resolve."""
import sys
import os

sys.path.insert(0, os.path.dirname(__file__))


import pytest_asyncio


@pytest_asyncio.fixture(autouse=True)
async def close_test_outboxes(monkeypatch):
    """Close real SQLite workers before pytest closes the test event loop."""
    from app.outbox import Outbox

    instances = []
    original = Outbox.__init__

    def tracked(self, *args, **kwargs):
        original(self, *args, **kwargs)
        instances.append(self)

    monkeypatch.setattr(Outbox, "__init__", tracked)
    yield
    for instance in reversed(instances):
        await instance.close()
