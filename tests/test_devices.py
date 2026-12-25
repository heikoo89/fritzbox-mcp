"""FRITZ_DEVICES: read tools reach more FRITZ! devices (a repeater) with device=; changes stay on the main box."""
import asyncio
import json

import pytest
from fake_fritz import PASSWORD, USER, FakeFritz

from fritzbox_mcp.config import Config
from fritzbox_mcp.core.errors import ToolFailure
from fritzbox_mcp.server import build, instructions
from fritzbox_mcp.service import Service


class E(dict):
    def get(self, k, d=None):
        return super().get(k) or d


def test_config_devices():
    c = Config.from_env(E({"FRITZ_URL": "https://fritz.test:49443", "FRITZ_USER": USER, "FRITZ_PASSWORD": PASSWORD,
                           "FRITZ_DEVICES": "Repeater=https://rep.test:49443/, bad name=x, box=https://x, other=https://o.test:49443",
                           "FRITZ_DEVICE_REPEATER_PASSWORD": "rep-pass", "FRITZ_DEVICE_OTHER_USER": "u",
                           "FRITZ_DEVICE_OTHER_PASSWORD": "p"}))
    assert sorted(c.devices) == ["other", "repeater"]
    r = c.devices["repeater"]
    assert r.url == "https://rep.test:49443" and r.user == "" and r.password_only and r.configured and r.name == "repeater"
    assert c.devices["other"].user == "u" and not c.devices["other"].password_only
    assert "rep-pass" not in repr(c) and "rep-pass" not in repr(r)
    assert not Config(url="https://x", password="p").configured          # the main box still needs a user
    assert Config.from_env(E({})).devices == {}


@pytest.fixture
def two(tmp_path, monkeypatch):
    monkeypatch.setenv("MCP_STATE_DIR", str(tmp_path / "state"))
    box, rep = FakeFritz(), FakeFritz()
    rep.user = ""
    rep.wlan[1]["NewSSID"] = "Attic"

    def route(req):
        return (rep if req.url.host == "rep.test" else box).handle(req)
    import httpx
    t = httpx.MockTransport(route)
    dev = Config(url="https://rep.test:49443", password=PASSWORD, name="repeater", password_only=True)
    cfg = Config(url="https://fritz.test:49443", user=USER, password=PASSWORD, devices={"repeater": dev})
    return Service(cfg, transport=t), box, rep


def test_reads_on_device(two):
    s, box, rep = two
    r = s.at("Repeater")
    assert r is s.at("repeater") and s.at("") is s and s.at("box") is s
    w = r.wifi(clients=True)["data"]["items"]
    assert w[0]["ssid"] == "Attic" and w[0]["client_list"] == [
        {"mac": "AA:BB:CC:00:02:00", "ip": "192.168.178.50", "signal": 40, "speed_mbit": 39},
        {"mac": "AA:BB:CC:00:02:01", "ip": "192.168.178.51", "signal": 41, "speed_mbit": 40}]
    assert r.device_info()["data"]["uptime_h"] == 2.0
    assert rep.calls and not any("WLAN" in c for c, _ in box.calls)
    assert "client_list" not in s.wifi()["data"]["items"][0]


def test_unknown_device_and_wrong_password(two, tmp_path):
    s, _, rep = two
    with pytest.raises(ToolFailure, match="unknown device"):
        s.at("attic")
    rep.user = "someone"          # the repeater refuses the password-only login
    with pytest.raises(ToolFailure) as e:
        s.at("repeater").wifi()
    assert "device 'repeater'" in e.value.summary and "FRITZ_DEVICE_REPEATER_PASSWORD" in e.value.cause


def test_server_tools_take_device(two):
    s = two[0]
    mcp, _ = build(s)
    assert "repeater" in instructions("", s.cfg.devices) and "device=" not in instructions("")
    tools = {t.name: t for t in asyncio.run(mcp.list_tools())}
    for n in ("fritzbox_wifi", "fritzbox_get", "fritzbox_hosts", "fritzbox_http_get", "fritzbox_status", "fritzbox_mesh",
              "fritzbox_services", "fritzbox_actions"):
        assert "device" in json.dumps(tools[n].input_schema), n
    for n in ("fritzbox_plan", "fritzbox_apply"):
        assert "device" not in json.dumps(tools[n].input_schema), n
