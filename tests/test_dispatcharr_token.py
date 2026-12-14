"""Dispatcharr token minting: one refresh per account, shared by the app.

The JWT dies every half hour, and every subsystem that talks to Dispatcharr
(discover, the EPG refresh, darrvod, playback) used to stampede
POST /accounts/token/ the moment it expired: Dispatcharr rate-limits that
endpoint and answers 429 to the losers, and every build that lost walked
away with zero channels (the nowon row went RTVE-only, seen live
2026-12-14). get_token is now single-flight per account, hands the freshly
minted token to the followers instead of a second POST, and retries a
rate-limited mint once after a quiet beat."""
import asyncio

import httpx
import pytest

from vass import dispatcharr


@pytest.fixture(autouse=True)
def _clean():
    dispatcharr._fresh.clear()
    dispatcharr._token_locks.clear()
    yield
    dispatcharr._fresh.clear()
    dispatcharr._token_locks.clear()


_real_sleep = asyncio.sleep


async def _no_sleep(_):
    await _real_sleep(0)


class _Resp:
    def __init__(self, status: int = 200):
        self.status_code = status

    def json(self):
        return {"access": "tok"}

    def raise_for_status(self):
        if self.status_code >= 400:
            req = httpx.Request("POST", "http://d/api/accounts/token/")
            raise httpx.HTTPStatusError(str(self.status_code), request=req,
                                        response=httpx.Response(self.status_code,
                                                                request=req))


def _fake_client(posts: list, statuses: list[int] | None = None,
                 delay: float = 0.05):
    """Stand-in httpx.AsyncClient counting POSTs; `statuses` answers each
    call in order (default: always 200)."""
    class FakeClient:
        def __init__(self, **kw):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def post(self, url, json=None):
            posts.append(url)
            await asyncio.sleep(delay)
            st = statuses[len(posts) - 1] if statuses else 200
            return _Resp(st)
    return FakeClient


async def test_parallel_mints_are_one_post(monkeypatch):
    # two callers racing after the same expiry mint exactly one token: the
    # followers wait on the lock and take the winner's answer
    posts: list = []
    monkeypatch.setattr(dispatcharr.httpx, "AsyncClient", _fake_client(posts))
    t1, t2 = await asyncio.gather(dispatcharr.get_token("http://d", "u", "p"),
                                  dispatcharr.get_token("http://d", "u", "p"))
    assert t1 == t2 == "tok"
    assert len(posts) == 1


async def test_a_fresh_token_is_handed_to_the_next_caller(monkeypatch):
    # the EPG refresh minted a token a second ago; discover, hitting the same
    # expiry, must not ask for a second one
    posts: list = []
    monkeypatch.setattr(dispatcharr.httpx, "AsyncClient", _fake_client(posts))
    assert await dispatcharr.get_token("http://d", "u", "p") == "tok"
    assert await dispatcharr.get_token("http://d", "u", "p") == "tok"
    assert len(posts) == 1


async def test_accounts_do_not_share_tokens(monkeypatch):
    posts: list = []
    monkeypatch.setattr(dispatcharr.httpx, "AsyncClient", _fake_client(posts))
    await dispatcharr.get_token("http://d", "u1", "p")
    await dispatcharr.get_token("http://d", "u2", "p")
    assert len(posts) == 2


async def test_rate_limited_mint_retries_once(monkeypatch):
    posts: list = []
    monkeypatch.setattr(dispatcharr.httpx, "AsyncClient",
                        _fake_client(posts, statuses=[429, 200]))
    monkeypatch.setattr(dispatcharr.asyncio, "sleep", _no_sleep)
    assert await dispatcharr.get_token("http://d", "u", "p") == "tok"
    assert len(posts) == 2


async def test_still_rate_limited_raises(monkeypatch):
    # a second 429 is the answer, not an endless wait: the caller keeps its
    # own fallback (discover answers with the last known channels)
    posts: list = []
    monkeypatch.setattr(dispatcharr.httpx, "AsyncClient",
                        _fake_client(posts, statuses=[429, 429]))
    monkeypatch.setattr(dispatcharr.asyncio, "sleep", _no_sleep)
    with pytest.raises(httpx.HTTPStatusError):
        await dispatcharr.get_token("http://d", "u", "p")
    assert len(posts) == 2
