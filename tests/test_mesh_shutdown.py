"""Mesh hub shutdown: close_all() must close every open peer + android
transport and clear the registry, so uvicorn's shutdown drain isn't
blocked by a WebSocket a client never closes (15:11 CST SIGKILL,
result=timeout). Hermetic: no network, no service."""
from library_runtime.mesh import Hub


class FakeTransport:
    def __init__(self, name):
        self.name = name
        self.closed = False

    async def send(self, payload):
        pass

    async def close(self):
        self.closed = True


async def test_close_all_closes_peers_and_android_and_clears_registry():
    desk = type("D", (), {"mesh": None})()
    hub = Hub(desk)
    p1, p2, a1 = FakeTransport("peer-a"), FakeTransport("peer-a"), FakeTransport("android")
    hub.peers = {"peer-a": {p1, p2}, "Jarvis": set()}
    hub.android = {a1}
    hub.models = {"peer-a": ["qwen-local"]}

    await hub.close_all()

    assert p1.closed and p2.closed and a1.closed
    assert hub.peers == {"peer-a": set(), "Jarvis": set()}
    assert hub.android == set()
    assert hub.models == {}
