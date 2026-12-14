"""
Tests for the MCP layer: tool list, server version, DNS-rebinding settings.

Fully offline — an in-process MCP client talks to the server.
"""

import asyncio
import tomllib
from pathlib import Path

from mcp.client import Client

import server


def _list_tools():
    async def run():
        async with Client(server.mcp) as client:
            return (await client.list_tools()).tools

    return asyncio.run(run())


class TestToolList:

    def test_tool_count(self):
        assert len(_list_tools()) == 28

    def test_server_version_is_the_project_version(self):
        project = tomllib.loads((Path(server.__file__).parent / "pyproject.toml").read_text())
        assert server.mcp.version == project["project"]["version"]


class TestTransportSecurity:

    def test_off_without_allowed_hosts(self, monkeypatch):
        monkeypatch.setenv("ALLOWED_HOSTS", "")
        assert not server._transport_security().enable_dns_rebinding_protection

    def test_on_with_allowed_hosts(self, monkeypatch):
        monkeypatch.setenv("ALLOWED_HOSTS", " pi5.pi-home:*, localhost:* ,")
        settings = server._transport_security()
        assert settings.enable_dns_rebinding_protection
        assert settings.allowed_hosts == ["pi5.pi-home:*", "localhost:*"]
