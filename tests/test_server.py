"""
Tests for the MCP layer: tool list, activity_id types, DNS-rebinding settings.

Fully offline — an in-process MCP client talks to the server and the InfluxDB
query functions are stubbed.
"""

import asyncio
import json
import tomllib
from pathlib import Path

import pytest
from mcp.client import Client

import influx
import server
from influx import normalise_activity
from utils import parse_activity_id

ACTIVITY_ID = 12345678901
ACTIVITY_ROW = {"time": "2026-01-10T10:00:00Z", "Activity_ID": ACTIVITY_ID, "activityType": "cycling"}

# Every tool that takes an activity_id
ID_TOOLS = {
    "get_activity_details_tool",
    "get_peak_power_tool",
    "get_power_zones_tool",
    "get_cycling_dynamics_tool",
    "get_activity_timeseries_tool",
    "get_strength_sets_tool",
}


@pytest.fixture
def queried_ids(monkeypatch) -> list:
    """Stub the queries; collects the activity IDs they are asked for."""
    seen: list = []

    def _stub(name, result, id_arg=0):
        def query(*args, **kwargs):
            seen.append(args[id_arg])
            return result
        monkeypatch.setattr(influx, name, query)

    _stub("query_activity_summary_by_id", [ACTIVITY_ROW])
    _stub("query_activity_session_by_id", [])
    _stub("query_activity_laps_by_id", [])
    _stub("query_activity_gps_stats", {})
    _stub("query_activity_gps_power_raw", [])
    _stub("query_activity_gps_buckets", (None, []))
    _stub("query_cycling_dynamics", {})
    _stub("query_activity_ftp", 200.0)

    def query_rows(measurement, start=None, end=None, activity_id=None):
        if activity_id is not None:
            seen.append(activity_id)
        return []

    monkeypatch.setattr(influx, "query_rows", query_rows)
    monkeypatch.setattr(influx, "_query_activity_rows", lambda days: [ACTIVITY_ROW])
    monkeypatch.setattr(influx, "_query_all_lap_power", lambda since=None: {})
    return seen


def _session(*calls):
    """Run (tool, arguments) calls on one client; returns the parsed results."""
    async def run():
        async with Client(server.mcp) as client:
            out = []
            for name, args in calls:
                result = await client.call_tool(name, args)
                assert not result.is_error, result.content[0].text
                out.append(json.loads(result.content[0].text))
            return out

    return asyncio.run(run())


def _list_tools():
    async def run():
        async with Client(server.mcp) as client:
            return (await client.list_tools()).tools

    return asyncio.run(run())


class TestToolList:

    def test_tool_count(self):
        assert len(_list_tools()) == 28

    def test_every_activity_id_parameter_takes_int_and_str(self):
        found = {}
        for tool in _list_tools():
            prop = tool.input_schema["properties"].get("activity_id")
            if prop:
                found[tool.name] = {option["type"] for option in prop["anyOf"]} - {"null"}
        assert found == {name: {"integer", "string"} for name in ID_TOOLS}

    def test_server_version_is_the_project_version(self):
        project = tomllib.loads((Path(server.__file__).parent / "pyproject.toml").read_text())
        assert server.mcp.version == project["project"]["version"]


class TestActivityId:

    @pytest.mark.parametrize("value", [ACTIVITY_ID, str(ACTIVITY_ID), f" {ACTIVITY_ID} "])
    def test_parse_valid(self, value):
        assert parse_activity_id(value) == ACTIVITY_ID

    @pytest.mark.parametrize("value", [None, "", "abc", "1' OR '1'='1", -1, 0, "0", 1.5, True, "²"])
    def test_parse_invalid(self, value):
        assert parse_activity_id(value) is None

    def test_normaliser_returns_int(self):
        assert normalise_activity({**ACTIVITY_ROW, "Activity_ID": str(ACTIVITY_ID)})["activity_id"] == ACTIVITY_ID
        assert normalise_activity({})["activity_id"] is None

    @pytest.mark.parametrize("value", [ACTIVITY_ID, str(ACTIVITY_ID)], ids=["int", "str"])
    @pytest.mark.parametrize("tool", sorted(ID_TOOLS))
    def test_tool_accepts(self, queried_ids, tool, value):
        [out] = _session((tool, {"activity_id": value}))
        assert queried_ids and set(queried_ids) == {ACTIVITY_ID}
        echoed = out.get("activity_id") or (out.get("activity") or {}).get("activity_id")
        assert echoed in (None, ACTIVITY_ID)  # some empty results do not echo it

    @pytest.mark.parametrize("tool", sorted(ID_TOOLS))
    def test_tool_rejects_non_numeric(self, queried_ids, tool):
        [out] = _session((tool, {"activity_id": "abc"}))
        assert "activity_id must be" in out["error"]
        assert queried_ids == []

    def test_recent_activity_id_works_in_details(self, queried_ids):
        [recent] = _session(("get_recent_activities_tool", {}))
        activity_id = recent["activities"][0]["activity_id"]
        assert activity_id == ACTIVITY_ID

        [details] = _session(("get_activity_details_tool", {"activity_id": activity_id}))
        assert details["activity"]["activity_id"] == activity_id


class TestTransportSecurity:

    def test_off_without_allowed_hosts(self, monkeypatch):
        monkeypatch.setenv("ALLOWED_HOSTS", "")
        assert not server._transport_security().enable_dns_rebinding_protection

    def test_on_with_allowed_hosts(self, monkeypatch):
        monkeypatch.setenv("ALLOWED_HOSTS", " pi5.pi-home:*, localhost:* ,")
        settings = server._transport_security()
        assert settings.enable_dns_rebinding_protection
        assert settings.allowed_hosts == ["pi5.pi-home:*", "localhost:*"]

    def test_mcp_and_sse_reject_unlisted_hosts(self, monkeypatch):
        # Both transports hold this settings object, so changing it applies to both
        monkeypatch.setattr(server._security, "enable_dns_rebinding_protection", True)
        monkeypatch.setattr(server._security, "allowed_hosts", ["pi5.pi-home:*"])

        async def run():
            async with server.mcp.session_manager.run():
                return {
                    (path, host): await _http_status(path, host)
                    for path in ("/mcp", "/messages/", "/messages")
                    for host in ("pi5.pi-home:8765", "evil.example:8765")
                }

        status = asyncio.run(run())
        for path in ("/mcp", "/messages/", "/messages"):
            assert status[(path, "evil.example:8765")] == 421
            # /messages without a session_id fails later, with 400
            assert status[(path, "pi5.pi-home:8765")] in (200, 400)


async def _http_status(path: str, host: str) -> int:
    """Status of an MCP initialize POST to *path* with Host *host* (in-process)."""
    body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
        "protocolVersion": "2025-06-18", "capabilities": {},
        "clientInfo": {"name": "test", "version": "0"}}}).encode()
    scope = {
        "type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1",
        "method": "POST", "scheme": "http", "path": path, "raw_path": path.encode(),
        "root_path": "", "query_string": b"", "client": ("127.0.0.1", 1),
        "server": ("127.0.0.1", 8765),
        "headers": [(b"host", host.encode()), (b"content-type", b"application/json"),
                    (b"accept", b"application/json, text/event-stream")],
    }
    sent: list = []
    done = asyncio.Event()
    pending = [{"type": "http.request", "body": body, "more_body": False}]

    async def receive():
        if pending:
            return pending.pop()
        await done.wait()
        return {"type": "http.disconnect"}

    async def send(message):
        sent.append(message)
        if message["type"] == "http.response.body" and not message.get("more_body"):
            done.set()

    await asyncio.wait_for(server.app(scope, receive, send), 10)
    return sent[0]["status"]
