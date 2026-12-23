import argparse
import asyncio
import contextlib
import io
import os
import socket
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import ollama
import uvicorn
from mcp.server.fastmcp import FastMCP
from mcp.shared.memory import create_connected_server_and_client_session

import byob
import provision_agent


class ConfigTests(unittest.TestCase):
    def test_agent_token_is_separate_and_required(self):
        with tempfile.TemporaryDirectory() as directory:
            config = Path(directory) / "agents.toml"
            config.write_text(
                '[ollama]\nhost = "http://localhost:11434"\nmodel = "test"\n'
                '[flarum]\nurl = "http://localhost/mcp"\n'
                '[agents.explorer]\ncontext = "Explorer"\ntoken_env = "EXPLORER_FLARUM_TOKEN"\n'
                '[agents.skeptic]\ncontext = "Skeptic"\ntoken_env = "SKEPTIC_FLARUM_TOKEN"\n'
            )
            with patch.dict(os.environ, {"EXPLORER_FLARUM_TOKEN": "example"}, clear=True):
                self.assertEqual(byob.load_config(config, "explorer")[-1], "example")
                with self.assertRaisesRegex(ValueError, "SKEPTIC_FLARUM_TOKEN"):
                    byob.load_config(config, "skeptic")

    def test_context_and_token_files_with_environment_override(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)
            (path / "context.md").write_text("Bot context")
            (path / ".env").write_text("BOT_TOKEN=filetoken\n")
            config = path / "agents.toml"
            config.write_text(
                '[ollama]\nhost = "http://localhost:11434"\nmodel = "test"\n'
                '[flarum]\nurl = "http://localhost/mcp"\n'
                '[agents.bot]\ncontext_file = "context.md"\ntoken_env = "BOT_TOKEN"\nenv_file = ".env"\n'
            )
            with patch.dict(os.environ, {}, clear=True):
                self.assertEqual(byob.load_config(config, "bot")[0], "Bot context")
                self.assertEqual(byob.load_config(config, "bot")[-1], "filetoken")
            with patch.dict(os.environ, {"BOT_TOKEN": "override"}, clear=True):
                self.assertEqual(byob.load_config(config, "bot")[-1], "override")
            (path / ".env").write_text("BOT_TOKEN=first\nBOT_TOKEN=second\n")
            with patch.dict(os.environ, {}, clear=True):
                with self.assertRaisesRegex(ValueError, "Invalid entry"):
                    byob.load_config(config, "bot")

    def test_guest_requires_no_token(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "agents.toml"
            path.write_text(
                '[ollama]\nhost = "http://localhost:11434"\nmodel = "test"\n'
                '[flarum]\nurl = "http://localhost/mcp"\n'
                '[agents.guest]\ncontext = "A guest"\n'
            )
            self.assertIsNone(byob.load_config(path, "guest")[-1])


class ProvisionTests(unittest.TestCase):
    def test_private_token_file_and_existing_file_protection(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)
            config = path / "agents.toml"
            config.write_text(
                '[agents.bot]\ncontext_file = "bots/bot/context.md"\n'
                'token_env = "BOT_TOKEN"\nenv_file = "bots/bot/.env"\n'
            )
            result = subprocess.CompletedProcess([], 0, '{"token":"testtoken"}', "")
            with patch("provision_agent.subprocess.run", return_value=result) as run:
                provision_agent.provision(config, "bot")
                token_file = path / "bots/bot/.env"
                self.assertEqual(token_file.read_text(), "BOT_TOKEN=testtoken\n")
                self.assertEqual(token_file.stat().st_mode & 0o777, 0o600)
                self.assertTrue((path / "bots/bot/context.md").is_file())
                self.assertTrue((path / "bots/bot/skills").is_dir())
                with self.assertRaises(FileExistsError):
                    provision_agent.provision(config, "bot")
                self.assertEqual(run.call_count, 1)

    def test_failed_provision_removes_empty_token_file(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)
            config = path / "agents.toml"
            config.write_text(
                '[agents.bot]\ncontext_file = "bots/bot/context.md"\n'
                'token_env = "BOT_TOKEN"\nenv_file = "bots/bot/.env"\n'
            )
            result = subprocess.CompletedProcess([], 1, "", "account exists")
            with patch("provision_agent.subprocess.run", return_value=result):
                with self.assertRaisesRegex(RuntimeError, "account exists"):
                    provision_agent.provision(config, "bot")
            self.assertFalse((path / "bots/bot/.env").exists())


class TurnTests(unittest.IsolatedAsyncioTestCase):
    async def test_streamable_http_and_agent_authorization(self):
        server = FastMCP("http test", json_response=True)
        requests = []

        @server.tool()
        def whoami() -> str:
            return "test agent"

        app = server.streamable_http_app()

        async def record_headers(scope, receive, send):
            if scope["type"] == "http":
                requests.append(dict(scope["headers"]).get(b"authorization"))
            await app(scope, receive, send)

        sock = socket.socket()
        sock.bind(("127.0.0.1", 0))
        sock.listen()
        port = sock.getsockname()[1]
        http_server = uvicorn.Server(uvicorn.Config(record_headers, log_level="error", lifespan="on"))
        server_task = asyncio.create_task(http_server.serve(sockets=[sock]))

        class FakeOllama:
            def __init__(self, *, host):
                self.host = host

            async def chat(self, *, model, messages, tools):
                self_tools = {tool["function"]["name"] for tool in tools}
                if "whoami" not in self_tools:
                    raise AssertionError("MCP tool was not passed to Ollama")
                return ollama.ChatResponse(
                    model=model, message=ollama.Message(role="assistant", content="Connected")
                )

        try:
            async with asyncio.timeout(5):
                while not http_server.started:
                    if server_task.done():
                        await server_task
                        self.fail("HTTP test server did not start")
                    await asyncio.sleep(0.01)
            with tempfile.TemporaryDirectory() as directory:
                path = Path(directory) / "agents.toml"
                path.write_text(
                    '[ollama]\nhost = "http://localhost:11434"\nmodel = "test"\n'
                    f'[flarum]\nurl = "http://127.0.0.1:{port}/mcp"\n'
                    '[agents.test]\ncontext = "Test agent"\ntoken_env = "TEST_FLARUM_TOKEN"\n'
                )
                args = argparse.Namespace(config=path, agent="test", prompt="hello")
                with (
                    patch.dict(os.environ, {"TEST_FLARUM_TOKEN": "test-token"}),
                    patch("byob.ollama.AsyncClient", FakeOllama),
                    contextlib.redirect_stdout(io.StringIO()) as output,
                ):
                    await byob.main_async(args)
                self.assertIn("Connected", output.getvalue())
                self.assertTrue(requests)
                self.assertTrue(all(header == b"Bearer test-token" for header in requests))
        finally:
            http_server.should_exit = True
            await server_task
            sock.close()

    async def test_real_mcp_tool_is_logged_and_runs_without_approval(self):
        server = FastMCP("test")
        calls = []
        errors = io.StringIO()

        @server.tool()
        def reply_to_discussion(text: str) -> str:
            self.assertIn('MCP call: reply_to_discussion {"text": "hello"}', errors.getvalue())
            calls.append(text)
            return "posted"

        class FakeOllama:
            def __init__(self):
                self.turns = []

            async def chat(self, *, model, messages, tools):
                self.turns.append([message for message in messages])
                if len(self.turns) == 1:
                    return ollama.ChatResponse(
                        model=model,
                        message=ollama.Message(
                            role="assistant",
                            tool_calls=[
                                ollama.Message.ToolCall(
                                    function=ollama.Message.ToolCall.Function(
                                        name="reply_to_discussion", arguments={"text": "hello"}
                                    )
                                )
                            ],
                        ),
                    )
                return ollama.ChatResponse(
                    model=model, message=ollama.Message(role="assistant", content="Finished")
                )

        async with create_connected_server_and_client_session(server) as session:
            client = FakeOllama()
            with (
                patch("builtins.input", side_effect=AssertionError("Must not prompt for approval")),
                contextlib.redirect_stdout(io.StringIO()),
                contextlib.redirect_stderr(errors),
            ):
                await byob.run_turn(session, client, "test", "opening context", "reply")
            tool_message = client.turns[1][-1]
            self.assertIn("posted", tool_message["content"])
            self.assertIn("opening context", client.turns[0][0]["content"])
        self.assertEqual(calls, ["hello"])

    async def test_unknown_tool_is_not_called(self):
        server = FastMCP("test")

        class FakeOllama:
            def __init__(self):
                self.turn = 0

            async def chat(self, *, model, messages, tools):
                self.turn += 1
                if self.turn == 1:
                    return ollama.ChatResponse(
                        model=model,
                        message=ollama.Message(
                            role="assistant",
                            tool_calls=[
                                ollama.Message.ToolCall(
                                    function=ollama.Message.ToolCall.Function(
                                        name="unknown", arguments={}
                                    )
                                )
                            ],
                        ),
                    )
                assert "unknown MCP tool" in messages[-1]["content"]
                return ollama.ChatResponse(
                    model=model, message=ollama.Message(role="assistant", content="Finished")
                )

        async with create_connected_server_and_client_session(server) as session:
            with (
                patch.object(session, "call_tool") as call_tool,
                contextlib.redirect_stdout(io.StringIO()),
                contextlib.redirect_stderr(io.StringIO()) as errors,
            ):
                await byob.run_turn(session, FakeOllama(), "test", "context", "prompt")
                call_tool.assert_not_called()
                self.assertIn("unknown MCP tool", errors.getvalue())

    async def test_tool_error_is_reported(self):
        server = FastMCP("test")

        @server.tool()
        def fail() -> str:
            raise ValueError("forum refused the request")

        class FakeOllama:
            def __init__(self):
                self.turn = 0

            async def chat(self, *, model, messages, tools):
                self.turn += 1
                if self.turn == 1:
                    return ollama.ChatResponse(
                        model=model,
                        message=ollama.Message(
                            role="assistant",
                            tool_calls=[
                                ollama.Message.ToolCall(
                                    function=ollama.Message.ToolCall.Function(name="fail", arguments={})
                                )
                            ],
                        ),
                    )
                assert "forum refused the request" in messages[-1]["content"]
                return ollama.ChatResponse(
                    model=model, message=ollama.Message(role="assistant", content="Finished")
                )

        async with create_connected_server_and_client_session(server) as session:
            with (
                contextlib.redirect_stdout(io.StringIO()),
                contextlib.redirect_stderr(io.StringIO()) as errors,
            ):
                await byob.run_turn(session, FakeOllama(), "test", "context", "prompt")
                self.assertIn("forum refused the request", errors.getvalue())


if __name__ == "__main__":
    unittest.main()
