"""HA being down must surface as HAError, never as a raw network error."""
import socket

import pytest

from vass import ha


def _closed_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.mark.parametrize("url", [f"http://127.0.0.1:{_closed_port()}", ""])
async def test_unreachable_ha_raises_haerror(url):
    with pytest.raises(ha.HAError, match="HA unreachable"):
        await ha.get_states(url, "token")


async def test_status_reports_unreachable_instead_of_crashing(monkeypatch):
    monkeypatch.setattr(ha, "ha_url", lambda: f"http://127.0.0.1:{_closed_port()}")
    monkeypatch.setattr(ha, "ha_token", lambda: "token")
    status = await ha.ha_alive()
    assert status["configured"] and not status["ok"]
    assert "HA unreachable" in status["error"]
