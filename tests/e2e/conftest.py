import pytest

from jsdom_browser import why_unavailable


def pytest_collection_modifyitems(items):
    reason = why_unavailable()
    if reason:
        for item in items:
            if "e2e" in item.path.parts:
                item.add_marker(pytest.mark.skip(reason=reason))


@pytest.fixture
def rig(monkeypatch):
    from rig import Rig

    rig = Rig(monkeypatch)
    rig.start()
    try:
        yield rig
        # Whatever a test did, no practice page may have thrown an error of its own.
        assert [e for b in rig.browsers for e in b.page_errors] == []
    finally:
        rig.stop()
