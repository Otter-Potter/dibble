"""Connect real MCP clients over loopback and a child process with disposable data."""

import asyncio
import secrets
import socket
import sys
import unittest
from contextlib import closing
from tempfile import TemporaryDirectory

import httpx
import uvicorn
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from mcp.client.streamable_http import streamable_http_client

from desk import create
from model import ROOT, connect, digest


class Transports(unittest.IsolatedAsyncioTestCase):
    async def verify(self, transport):
        async with transport as streams:
            async with ClientSession(*streams[:2]) as session:
                init = await session.initialize()
                self.assertEqual(init.serverInfo.name, "Dibble")
                self.assertIn("clickable “Yes” and “No”", init.instructions)
                self.assertIn("plain text", init.instructions)
                listed = await session.list_tools()
                self.assertIn("get_feedback", [t.name for t in listed.tools])
                answer = await session.call_tool("list_projects", {})
                self.assertEqual(answer.structuredContent["projects"][0]["slug"], "sample")

    async def test_clients(self):
        temp = self.enterContext(TemporaryDirectory())
        app = create(temp, cloud=True, settings={"REVIEW_URL": "https://reviews.example"})
        token = secrets.token_urlsafe(32)
        with closing(connect(app.state.database)) as db, db:
            db.execute("INSERT INTO projects VALUES ('sample','Sample','','',?,1)", (digest(token),))
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            url = f"http://127.0.0.1:{sock.getsockname()[1]}"
            srv = uvicorn.Server(uvicorn.Config(app, log_level="error", access_log=False))
            running = asyncio.create_task(srv.serve(sockets=[sock]))
            try:
                async with asyncio.timeout(25):
                    while not srv.started:
                        if running.done():
                            self.fail("Local server failed to start")
                        await asyncio.sleep(0.015)
                    async with httpx.AsyncClient(
                        headers={"Authorization": "Bearer " + token}, trust_env=False
                    ) as http:
                        await self.verify(streamable_http_client(url + "/mcp", http_client=http))
                    local = StdioServerParameters(
                        command=sys.executable,
                        args=["-I", str(ROOT / "review.py"), "mcp"],
                        env={"REVIEW_URL": url, "REVIEW_TOKEN": token},
                    )
                    await self.verify(stdio_client(local))
            finally:
                srv.should_exit = True
                await running
