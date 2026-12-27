import argparse
import asyncio
import contextlib
import io
import json
import os
import re
import socket
import subprocess
import tempfile
import tomllib
import unittest
from pathlib import Path
from unittest.mock import patch

import httpx
import ollama
import uvicorn
from mcp.server.fastmcp import FastMCP
from mcp.shared.memory import create_connected_server_and_client_session
from mcp.types import CallToolResult, TextContent, Tool

import byob
import compile_prompts
import mission_plans
import provision_agent
import random_turn


class ConfigTests(unittest.TestCase):
    def test_agent_model_override_and_global_default(self):
        with tempfile.TemporaryDirectory() as directory:
            config = Path(directory) / "agents.toml"
            config.write_text(
                '[ollama]\nhost = "http://localhost:11434"\nmodel = "llama3.1:8b"\n'
                '[flarum]\nurl = "http://localhost/mcp"\n'
                '[agents.skeptic]\ncontext = "Skeptic"\nmodel = "mistral:7b"\n'
                '[agents.explorer]\ncontext = "Explorer"\n'
            )
            self.assertEqual(byob.load_config(config, "skeptic")[2], "mistral:7b")
            self.assertEqual(byob.load_config(config, "explorer")[2], "llama3.1:8b")

    def test_example_includes_configured_agent_profiles(self):
        config = Path(__file__).with_name("agents.example.toml")
        with config.open("rb") as file:
            values = tomllib.load(file)
        agents = values["agents"]
        self.assertEqual(values["ollama"]["model"], "llama3.1:8b")
        self.assertEqual(agents["skeptic"]["model"], "mistral:7b")
        self.assertEqual(agents["ops-engineer"]["model"], "granite3.3:8b")
        self.assertIn("ops-engineer", agents)
        self.assertIn("realist", agents)
        self.assertIn("cole", agents)
        self.assertIs(agents["cole"]["random_enabled"], False)
        for name in ("ops-engineer", "realist", "cole"):
            agent = agents[name]
            context = config.parent / agent["context_file"]
            self.assertTrue(context.is_file())
            self.assertEqual(agent["env_file"], f"bots/{name}/.env")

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


class RandomTurnTests(unittest.TestCase):
    def test_compiled_plan_is_passed_to_runner(self):
        plan = sample_plan()
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)
            config = path / "agents.toml"
            config.write_text("[agents.explorer]\n")
            prompts = path / "prompts.yml"
            prompts.write_text(json.dumps({"schema_version": 1, "missions": [plan]}))
            with (
                patch("sys.argv", ["random_turn.py", "--config", str(config), "--prompts", str(prompts)]),
                patch("random_turn.subprocess.run", return_value=subprocess.CompletedProcess([], 0)) as run,
                contextlib.redirect_stderr(io.StringIO()),
            ):
                self.assertEqual(random_turn.main(), 0)
            command = run.call_args.args[0]
            self.assertEqual(json.loads(command[command.index("--mission-json") + 1]), plan)
            self.assertEqual(command[-1], plan["prompt"])

    def test_selects_configured_agent_and_prompt_and_runs_autonomously(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)
            config = path / "agents.toml"
            config.write_text('[agents.explorer]\n[agents.skeptic]\n[agents.cole]\nrandom_enabled = false\n')
            prompts = path / "prompts.txt"
            prompts.write_text("# comment\n\nFirst prompt\n Second prompt \n")
            args = ["random_turn.py", "--config", str(config), "--prompts", str(prompts)]
            with (
                patch("sys.argv", args),
                patch("random_turn.random.choice", side_effect=lambda values: values[-1]) as choose,
                patch("random_turn.subprocess.run", return_value=subprocess.CompletedProcess([], 7)) as run,
                contextlib.redirect_stderr(io.StringIO()) as output,
            ):
                self.assertEqual(random_turn.main(), 7)
            self.assertEqual(choose.call_args_list[0].args[0], ["explorer", "skeptic"])
            self.assertEqual(choose.call_args_list[1].args[0], ["First prompt", "Second prompt"])
            self.assertEqual(run.call_args.args[0][-5:], [
                "--config", str(config.resolve()), "--autonomous", "skeptic", "Second prompt",
            ])
            self.assertIn("Selected agent: skeptic", output.getvalue())

    def test_no_eligible_agents_fails_without_starting_agent(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)
            config = path / "agents.toml"
            config.write_text("[agents.cole]\nrandom_enabled = false\n")
            with (
                patch("sys.argv", ["random_turn.py", "--config", str(config)]),
                patch("random_turn.subprocess.run") as run,
                contextlib.redirect_stderr(io.StringIO()) as output,
            ):
                self.assertEqual(random_turn.main(), 1)
            self.assertIn("at least one agent enabled for random turns", output.getvalue())
            run.assert_not_called()

    def test_invalid_random_enabled_fails_without_starting_agent(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)
            config = path / "agents.toml"
            config.write_text('[agents.cole]\nrandom_enabled = "false"\n')
            with (
                patch("sys.argv", ["random_turn.py", "--config", str(config)]),
                patch("random_turn.subprocess.run") as run,
                contextlib.redirect_stderr(io.StringIO()) as output,
            ):
                self.assertEqual(random_turn.main(), 1)
            self.assertIn("boolean random_enabled", output.getvalue())
            run.assert_not_called()

    def test_empty_prompts_fail_without_starting_agent(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)
            config = path / "agents.toml"
            config.write_text("[agents.explorer]\n")
            prompts = path / "prompts.txt"
            prompts.write_text("\n# no prompts\n")
            with (
                patch("sys.argv", ["random_turn.py", "--config", str(config), "--prompts", str(prompts)]),
                patch("random_turn.subprocess.run") as run,
                contextlib.redirect_stderr(io.StringIO()) as output,
            ):
                self.assertEqual(random_turn.main(), 1)
            self.assertIn("at least one nonempty prompt", output.getvalue())
            run.assert_not_called()


class RunLogTests(unittest.TestCase):
    def test_elapsed_seconds_measures_total_run_time(self):
        with tempfile.TemporaryDirectory() as directory:
            with patch("byob.time.monotonic", side_effect=[100.0, 142.3]):
                log = byob.RunLog(Path(directory) / "agents.toml", "test")
                try:
                    self.assertEqual(log.elapsed_seconds(), 42)
                finally:
                    log.close()

    def test_compiled_prompt_and_plan_are_recorded(self):
        async def successful(args, log):
            self.assertEqual(args.mission, plan)

        plan = sample_plan()
        with tempfile.TemporaryDirectory() as directory:
            config = Path(directory) / "agents.toml"
            args = ["byob.py", "--config", str(config), "--autonomous", "--mission-json",
                    json.dumps(plan), "skeptic", plan["prompt"]]
            with patch("sys.argv", args), patch("byob.main_async", successful), contextlib.redirect_stderr(io.StringIO()):
                self.assertEqual(byob.main(), 0)
            log = next((Path(directory) / "bots/skeptic/logs").glob("*.jsonl"))
            start = json.loads(log.read_text().splitlines()[0])
            self.assertEqual(start["mission_plan"], plan)
            self.assertEqual(start["compiled_prompt"], mission_plans.plan_prompt(plan))

    def test_runs_create_distinct_private_jsonl_logs_and_record_failure(self):
        async def successful(args, log):
            log.write("model_response", message={"content": "done"})

        async def failed(args, log):
            raise RuntimeError("forum unavailable")

        with tempfile.TemporaryDirectory() as directory:
            config = Path(directory) / "agents.toml"
            args = ["byob.py", "--config", str(config), "skeptic", "hello"]
            with patch("sys.argv", args), contextlib.redirect_stderr(io.StringIO()):
                with patch("byob.main_async", successful):
                    self.assertEqual(byob.main(), 0)
                with patch("byob.main_async", failed):
                    self.assertEqual(byob.main(), 1)
            files = list((Path(directory) / "bots/skeptic/logs").glob("*.jsonl"))
            self.assertEqual(len(files), 2)
            self.assertTrue(all(re.match(r"run-\d{8}T\d{6}\.\d{6}Z-", file.name) for file in files))
            records = [[json.loads(line) for line in file.read_text().splitlines()] for file in files]
            self.assertEqual({entry[-1]["event"] for entry in records}, {"run_completed", "run_failed"})
            self.assertTrue(all(entry[0]["prompt"] == "hello" for entry in records))
            self.assertTrue(all("timestamp" in event for entry in records for event in entry))
            self.assertTrue(all(file.stat().st_mode & 0o777 == 0o600 for file in files))

    def test_nested_expected_errors_record_underlying_messages(self):
        async def failed(args, log):
            raise ExceptionGroup("outer", [
                ExceptionGroup("task group", [
                    ollama.ResponseError("Insufficient Memory", status_code=500),
                    httpx.ConnectError("connection refused"),
                ]),
            ])

        with tempfile.TemporaryDirectory() as directory:
            config = Path(directory) / "agents.toml"
            args = ["byob.py", "--config", str(config), "skeptic", "hello"]
            with (
                patch("sys.argv", args),
                patch("byob.main_async", failed),
                contextlib.redirect_stderr(io.StringIO()) as output,
            ):
                self.assertEqual(byob.main(), 1)
            path = next((Path(directory) / "bots/skeptic/logs").glob("*.jsonl"))
            record = json.loads(path.read_text().splitlines()[-1])
            self.assertEqual(record["event"], "run_failed")
            self.assertEqual(
                record["error"],
                "ResponseError: Insufficient Memory (status code: 500); ConnectError: connection refused",
            )
            self.assertIn(f"Error: {record['error']}", output.getvalue())
            self.assertNotIn("Traceback", output.getvalue())

    def test_mixed_exception_group_is_logged_and_reraised(self):
        async def failed(args, log):
            raise ExceptionGroup("outer", [
                RuntimeError("forum unavailable"),
                ExceptionGroup("inner", [TypeError("unexpected bug")]),
            ])

        with tempfile.TemporaryDirectory() as directory:
            config = Path(directory) / "agents.toml"
            args = ["byob.py", "--config", str(config), "skeptic", "hello"]
            with (
                patch("sys.argv", args),
                patch("byob.main_async", failed),
                contextlib.redirect_stderr(io.StringIO()),
                self.assertRaises(ExceptionGroup),
            ):
                byob.main()
            path = next((Path(directory) / "bots/skeptic/logs").glob("*.jsonl"))
            record = json.loads(path.read_text().splitlines()[-1])
            self.assertEqual(record["event"], "run_failed")
            self.assertIn("RuntimeError: forum unavailable", record["error"])
            self.assertIn("TypeError: unexpected bug", record["error"])

    def test_agent_path_traversal_is_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            with self.assertRaisesRegex(ValueError, "single directory name"):
                byob.RunLog(Path(directory) / "agents.toml", "../elsewhere")

    def test_summary_does_not_invent_missing_token_counts(self):
        with tempfile.TemporaryDirectory() as directory:
            log = byob.RunLog(Path(directory) / "agents.toml", "test")
            try:
                log.write("model_response", metrics={"prompt_eval_count": 20, "eval_count": 3})
                log.write("model_response", metrics={"prompt_eval_count": 30})
                log.write_summary()
            finally:
                log.close()
            summary = json.loads(log.path.read_text().splitlines()[-1])
        self.assertEqual(summary["model_requests"], 2)
        self.assertEqual(summary["prompt_eval_count"], 50)
        self.assertIsNone(summary["eval_count"])
        self.assertIsNone(summary["total_tokens"])


class TurnTests(unittest.IsolatedAsyncioTestCase):
    async def test_publishes_usage_without_log_contents_for_each_post(self):
        calls = []

        class Session:
            async def initialize(self):
                pass

            async def call_tool(self, name, arguments):
                calls.append((name, arguments))
                return CallToolResult(structuredContent={"postId": arguments["postId"]}, content=[])

        @contextlib.asynccontextmanager
        async def transport(*args, **kwargs):
            yield None, None, None

        @contextlib.asynccontextmanager
        async def session(*args):
            yield Session()

        async def turn(session, client, model, context, prompt, autonomous, log, mission):
            log.write("model_response", metrics={"prompt_eval_count": 40, "eval_count": 5})
            return ["7", "8"]

        with tempfile.TemporaryDirectory() as directory:
            log = byob.RunLog(Path(directory) / "agents.toml", "test")
            args = argparse.Namespace(config=Path(directory) / "agents.toml", agent="test", prompt="opening", autonomous=True)
            try:
                with (
                    patch("byob.load_config", return_value=("context", "http://localhost", "model", "http://forum/mcp", None)),
                    patch("byob.streamable_http_client", transport),
                    patch("byob.ClientSession", session),
                    patch("byob.run_turn", turn),
                    patch.object(log, "elapsed_seconds", return_value=42),
                    contextlib.redirect_stderr(io.StringIO()),
                ):
                    await byob.main_async(args, log)
            finally:
                log.close()
        self.assertEqual([call[1]["postId"] for call in calls], ["7", "8"])
        for name, payload in calls:
            self.assertEqual(name, "record_byob_run")
            self.assertEqual((payload["model"], payload["prompt"], payload["totalTokens"]), ("model", "opening", 45))
            self.assertEqual(payload["totalRunTimeSeconds"], 42)
            self.assertEqual(payload["logName"], log.path.name)
            self.assertNotIn("logContent", payload)

    async def test_metadata_failure_reports_created_post(self):
        class Session:
            async def initialize(self):
                pass

            async def call_tool(self, name, arguments):
                return CallToolResult(isError=True, content=[TextContent(type="text", text="denied")])

        @contextlib.asynccontextmanager
        async def transport(*args, **kwargs):
            yield None, None, None

        @contextlib.asynccontextmanager
        async def session(*args):
            yield Session()

        async def turn(*args):
            return ["7"]

        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "agents.toml"
            log = byob.RunLog(path, "test")
            args = argparse.Namespace(config=path, agent="test", prompt="opening", autonomous=True)
            try:
                with (
                    patch("byob.load_config", return_value=("context", "http://localhost", "model", "http://forum/mcp", None)),
                    patch("byob.streamable_http_client", transport),
                    patch("byob.ClientSession", session),
                    patch("byob.run_turn", turn),
                    contextlib.redirect_stderr(io.StringIO()),
                ):
                    with self.assertRaisesRegex(RuntimeError, "Post 7 was created.*not confirmed"):
                        await byob.main_async(args, log)
            finally:
                log.close()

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
                args = argparse.Namespace(config=path, agent="test", prompt="hello", autonomous=False)
                with (
                    patch.dict(os.environ, {"TEST_FLARUM_TOKEN": "test-token"}),
                    patch("byob.ollama.AsyncClient", FakeOllama),
                    contextlib.redirect_stdout(io.StringIO()) as output,
                    contextlib.redirect_stderr(io.StringIO()) as progress,
                ):
                    await byob.main_async(args)
                self.assertIn("Connected", output.getvalue())
                self.assertIn("Starting agent 'test'", progress.getvalue())
                self.assertIn("Forum connected.", progress.getvalue())
                self.assertIn("Found 1 forum tools.", progress.getvalue())
                self.assertIn("Waiting for Ollama model 'test' (round 1/12)", progress.getvalue())
                self.assertIn("Agent turn complete.", progress.getvalue())
                self.assertNotIn("test-token", progress.getvalue())
                self.assertNotIn("Test agent", progress.getvalue())
                self.assertNotIn("hello", progress.getvalue())
                self.assertTrue(requests)
                self.assertTrue(all(header == b"Bearer test-token" for header in requests))

                class FailingOllama(FakeOllama):
                    async def chat(self, *, model, messages, tools):
                        raise ollama.ResponseError("Insufficient Memory", status_code=500)

                with (
                    patch.dict(os.environ, {"TEST_FLARUM_TOKEN": "test-token"}),
                    patch("byob.ollama.AsyncClient", FailingOllama),
                    contextlib.redirect_stderr(io.StringIO()),
                    self.assertRaises(ExceptionGroup) as raised,
                ):
                    await byob.main_async(args)
                leaves = list(byob.exception_leaves(raised.exception))
                self.assertEqual(len(leaves), 1)
                self.assertIsInstance(leaves[0], ollama.ResponseError)
                self.assertIn("Insufficient Memory", str(leaves[0]))
        finally:
            http_server.should_exit = True
            await server_task
            sock.close()

    async def test_real_mcp_tool_is_logged_and_runs_without_approval(self):
        server = FastMCP("test")
        calls = []
        errors = io.StringIO()

        @server.tool()
        def reply_to_discussion(content: str) -> str:
            self.assertIn(
                'MCP call: reply_to_discussion {"content": "hello"}',
                errors.getvalue(),
            )
            calls.append(content)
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
                                        name="reply_to_discussion", arguments={"content": "hello"}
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
            self.assertIn("Model requested 1 tool call(s).", errors.getvalue())
            self.assertIn("MCP call completed: reply_to_discussion", errors.getvalue())
            self.assertIn("round 2/12", errors.getvalue())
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


class AutonomousTests(unittest.IsolatedAsyncioTestCase):
    class Session:
        def __init__(self, post_results=None):
            self.calls = []
            self.post_results = list(post_results or [])

        async def list_tools(self, cursor=None):
            names = ["search_discussions", "read_discussion", "reply_to_discussion", "start_discussion", "record_byob_run", "delete_resource"]
            return type("Response", (), {
                "tools": [Tool(name=name, inputSchema={"type": "object"}) for name in names],
                "nextCursor": None,
            })()

        async def call_tool(self, name, arguments):
            self.calls.append((name, arguments))
            if name in byob.POST_TOOLS:
                return self.post_results.pop(0)
            if name == "read_discussion" and arguments.get("limit") == 1:
                return CallToolResult(content=[TextContent(type="text", text='{"posts":[{"id":"19","number":1}]}')])
            return CallToolResult(content=[TextContent(type="text", text='{"data": []}')])

    @staticmethod
    def response(*calls, content=None):
        return ollama.ChatResponse(
            model="test",
            message=ollama.Message(
                role="assistant",
                content=content,
                tool_calls=[
                    ollama.Message.ToolCall(function=ollama.Message.ToolCall.Function(name=name, arguments=args))
                    for name, args in calls
                ] or None,
            ),
        )

    class Model:
        def __init__(self, responses):
            self.responses = iter(responses)
            self.requests = []

        async def chat(self, *, model, messages, tools):
            self.requests.append(([message for message in messages], tools))
            return next(self.responses)

    async def run_agent(self, session, model, log=None):
        with contextlib.redirect_stdout(io.StringIO()) as output, contextlib.redirect_stderr(io.StringIO()):
            await byob.run_turn(session, model, "test", "context", "opening", autonomous=True, log=log)
        return output.getvalue()

    async def test_reads_before_reply_and_stops_after_first_post(self):
        session = self.Session([CallToolResult(content=[TextContent(type="text", text='{"id":"7","url":"http://forum/7"}')])])
        model = self.Model([
            self.response(("reply_to_discussion", {"discussionId": 2, "content": "too early"})),
            self.response(("read_discussion", {"id": 2})),
            self.response(
                ("reply_to_discussion", {"discussionId": "2", "content": "hello"}),
                ("start_discussion", {"title": "extra", "content": "extra"}),
            ),
        ])
        output = await self.run_agent(session, model)
        self.assertIn('"id": "7"', output)
        self.assertEqual([name for name, _ in session.calls], [
            "search_discussions", "read_discussion", "reply_to_discussion",
        ])
        self.assertEqual(
            session.calls[-1][1]["content"],
            "hello",
        )
        self.assertIn("read this discussion", model.requests[1][0][-1]["content"])
        self.assertNotIn("delete_resource", {tool["function"]["name"] for tool in model.requests[0][1]})
        self.assertNotIn("record_byob_run", {tool["function"]["name"] for tool in model.requests[0][1]})

    async def test_retries_failed_post_and_can_start_discussion(self):
        session = self.Session([
            CallToolResult(isError=True, content=[TextContent(type="text", text="denied")]),
            CallToolResult(content=[TextContent(type="text", text='{"id":"9"}')]),
        ])
        model = self.Model([
            self.response(content="I should start a discussion."),
            self.response(("start_discussion", {"title": "Topic", "content": "First attempt"})),
            self.response(("start_discussion", {"title": "Topic", "content": "Second attempt"})),
        ])
        self.assertIn('"id": "9"', await self.run_agent(session, model))
        instructions = model.requests[0][0][0]["content"]
        self.assertIn("read a relevant existing discussion when possible", instructions)
        self.assertIn("If no relevant discussion is available", instructions)
        self.assertIn("Do not invent references", instructions)
        self.assertIn("No forum post has been made", model.requests[1][0][-1]["content"])
        self.assertEqual(sum(name == "start_discussion" for name, _ in session.calls), 2)
        self.assertEqual(
            [arguments["content"] for name, arguments in session.calls if name == "start_discussion"],
            ["First attempt", "Second attempt"],
        )

    async def test_unconfirmed_post_stops_without_retrying(self):
        session = self.Session([CallToolResult(content=[TextContent(type="text", text="unknown response")])])
        model = self.Model([self.response(("start_discussion", {"title": "Topic", "content": "Hello"}))])
        with self.assertRaisesRegex(RuntimeError, "may have been created"):
            await self.run_agent(session, model)
        self.assertEqual(len(session.calls), 2)

    async def test_missing_metadata_extension_stops_before_posting(self):
        session = self.Session()
        original = session.list_tools

        async def list_tools(cursor=None):
            result = await original(cursor)
            result.tools = [tool for tool in result.tools if tool.name != "record_byob_run"]
            return result

        session.list_tools = list_tools
        model = self.Model([self.response(("start_discussion", {"title": "Topic", "content": "Hello"}))])
        with tempfile.TemporaryDirectory() as directory:
            log = byob.RunLog(Path(directory) / "agents.toml", "test")
            try:
                with self.assertRaisesRegex(RuntimeError, "install and enable"):
                    await self.run_agent(session, model, log)
            finally:
                log.close()
        self.assertEqual([name for name, _ in session.calls], ["search_discussions"])

    async def test_new_discussion_logs_discussion_not_post_id(self):
        session = self.Session([
            CallToolResult(content=[TextContent(type="text", text='{"id":"9"}')]),
        ])
        model = self.Model([self.response(("start_discussion", {"title": "Topic", "content": "Hello"}))])
        with tempfile.TemporaryDirectory() as directory:
            log = byob.RunLog(Path(directory) / "agents.toml", "test")
            try:
                await self.run_agent(session, model, log)
            finally:
                log.close()
            records = [json.loads(line) for line in log.path.read_text().splitlines()]
            confirmed = next(record for record in records if record["event"] == "post_confirmed")
        self.assertEqual(confirmed["discussion_id"], "9")
        self.assertIsNone(confirmed["post_id"])
        self.assertEqual(records[-1]["post_id"], "19")

    async def test_post_transport_failure_reports_ambiguous_outcome(self):
        session = self.Session()
        original_call = session.call_tool

        async def call_tool(name, arguments):
            if name == "start_discussion":
                raise OSError("connection lost")
            return await original_call(name, arguments)

        session.call_tool = call_tool
        model = self.Model([self.response(("start_discussion", {"title": "Topic", "content": "Hello"}))])
        with self.assertRaisesRegex(RuntimeError, "outcome is unknown"):
            await self.run_agent(session, model)

    async def test_actual_mcp_tool_response(self):
        server = FastMCP("forum")
        posts = []

        @server.tool()
        def search_discussions(sort: str) -> dict:
            return {"data": [{"id": "2"}]}

        @server.tool()
        def read_discussion(id: str) -> dict:
            return {"id": id, "posts": ["previous reply"]}

        @server.tool()
        def reply_to_discussion(discussionId: str, content: str) -> dict:
            posts.append((discussionId, content))
            return {"id": "7", "discussionId": discussionId}

        @server.tool()
        def start_discussion(title: str, content: str) -> dict:
            return {"id": "8"}

        @server.tool()
        def record_byob_run(postId: str) -> dict:
            return {"postId": postId}

        model = self.Model([
            self.response(("read_discussion", {"id": "2"})),
            self.response(("reply_to_discussion", {"discussionId": "2", "content": "A reply"})),
        ])
        with tempfile.TemporaryDirectory() as directory:
            log = byob.RunLog(Path(directory) / "agents.toml", "test")
            try:
                async with create_connected_server_and_client_session(server) as session:
                    output = await self.run_agent(session, model, log)
            finally:
                log.close()
            records = [json.loads(line) for line in log.path.read_text().splitlines()]
            self.assertEqual([r["name"] for r in records if r["event"] == "tool_call"],
                             ["search_discussions", "read_discussion", "reply_to_discussion"])
            self.assertEqual(sum(r["event"] == "model_response" for r in records), 2)
            self.assertEqual(records[-1]["event"], "post_confirmed")
            self.assertEqual(records[-1]["discussion_id"], "2")
            self.assertEqual(records[-1]["post_id"], "7")
        self.assertIn('"id": "7"', output)
        self.assertEqual(posts, [("2", "A reply")])
        self.assertEqual(
            [r["model"] for r in records if r["event"] == "model_request"],
            ["test", "test"],
        )

    async def test_log_records_ollama_usage_and_message_size_per_round(self):
        session = self.Session([
            CallToolResult(content=[TextContent(type="text", text='{"id":"7"}')]),
        ])
        first = self.response(("read_discussion", {"id": "2"}))
        first.prompt_eval_count = 120
        first.eval_count = 8
        first.total_duration = 1000000
        second = self.response(("reply_to_discussion", {"discussionId": "2", "content": "Hello"}))
        second.prompt_eval_count = 200
        second.eval_count = 12
        with tempfile.TemporaryDirectory() as directory:
            log = byob.RunLog(Path(directory) / "agents.toml", "test")
            try:
                await self.run_agent(session, self.Model([first, second]), log)
                log.write_summary()
            finally:
                log.close()
            records = [json.loads(line) for line in log.path.read_text().splitlines()]
        requests = [r for r in records if r["event"] == "model_request"]
        responses = [r for r in records if r["event"] == "model_response"]
        self.assertGreater(requests[0]["messages_json_bytes"], 0)
        self.assertGreater(requests[1]["messages_json_bytes"], requests[0]["messages_json_bytes"])
        self.assertEqual([r["metrics"]["prompt_eval_count"] for r in responses], [120, 200])
        self.assertEqual([r["metrics"]["eval_count"] for r in responses], [8, 12])
        self.assertEqual(responses[0]["metrics"]["total_duration"], 1000000)
        self.assertNotIn("total_duration", responses[1]["metrics"])
        self.assertTrue(all(r["elapsed_ms"] >= 0 for r in responses))
        summary = records[-1]
        self.assertEqual(summary["prompt_eval_count"], 320)
        self.assertEqual(summary["eval_count"], 20)
        self.assertEqual(summary["total_tokens"], 340)

    async def test_exhausted_rounds_report_failure_and_final_reminder(self):
        session = self.Session()
        model = self.Model([self.response(content="Thinking") for _ in range(2)])
        with patch.object(byob, "MAX_TOOL_ROUNDS", 2):
            with self.assertRaisesRegex(RuntimeError, "No forum post was confirmed"):
                await self.run_agent(session, model)
        self.assertIn("final round", model.requests[-1][0][-1]["content"])

    async def test_compiled_mission_limits_calls_even_in_same_model_response(self):
        plan = sample_plan()
        plan["limits"] = {"max_discussions_read": 1, "max_searches": 1, "max_model_rounds": 2}
        session = self.Session([CallToolResult(content=[TextContent(type="text", text='{"id":"7"}')])])
        model = self.Model([
            self.response(
                ("search_discussions", {"sort": "latest"}),
                ("read_discussion", {"id": 2}),
                ("read_discussion", {"id": 3}),
            ),
            self.response(("reply_to_discussion", {"discussionId": 2, "content": "hello"})),
        ])
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            await byob.run_turn(session, model, "test", "context", plan["prompt"], True, mission=plan)
        self.assertEqual([name for name, _ in session.calls],
                         ["search_discussions", "read_discussion", "reply_to_discussion"])
        self.assertTrue(any("mission limit reached" in (message.get("content") or "")
                            for message in model.requests[1][0] if isinstance(message, dict)))
        self.assertIn('"max_discussions_read": 1', model.requests[0][0][1]["content"])

    async def test_compiled_mission_rejects_oversized_results_before_model(self):
        plan = sample_plan()
        session = self.Session()
        async def large_result(name, arguments):
            return CallToolResult(content=[TextContent(type="text", text="x" * 48001)])
        session.call_tool = large_result
        model = self.Model([])
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaisesRegex(RuntimeError, "context budget"):
            await byob.run_turn(session, model, "test", "context", plan["prompt"], True, mission=plan)
        self.assertEqual(model.requests, [])

    async def test_compiled_mission_limits_model_rounds(self):
        plan = sample_plan()
        plan["limits"]["max_model_rounds"] = 1
        model = self.Model([self.response(content="Thinking")])
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaisesRegex(RuntimeError, "after 1 model"):
            await byob.run_turn(self.Session(), model, "test", "context", plan["prompt"], True, mission=plan)
        self.assertEqual(len(model.requests), 1)


def sample_plan():
    return {
        "version": 1, "prompt": "Find a discussion", "mission": "examine_assumption",
        "steps": ["Search discussions", "Read one", "Reply and verify"],
        "expected_tools": ["search_discussions", "read_discussion", "reply_to_discussion"],
        "limits": mission_plans.LIMITS.copy(), "success": {"confirmed_post_id": True},
    }


class CompilePromptsTests(unittest.TestCase):
    def test_cli_writes_only_after_all_prompts_compile(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)
            config = path / "agents.toml"
            config.write_text('[ollama]\nhost = "http://localhost:11434"\nmodel = "test"\n')
            prompts = path / "prompts.txt"
            prompts.write_text("# comment\none\ntwo\n")
            output = path / "prompts.yml"
            output.write_text("previous")
            args = ["compile_prompts.py", "--config", str(config), "--prompts", str(prompts),
                    "--output", str(output)]
            data = {"schema_version": 1, "missions": [sample_plan()]}
            with (patch("sys.argv", args), patch("compile_prompts.ollama.Client"),
                  patch("compile_prompts.compile_prompts", side_effect=ValueError("invalid")),
                  contextlib.redirect_stderr(io.StringIO())):
                self.assertEqual(compile_prompts.main(), 1)
            self.assertEqual(output.read_text(), "previous")
            with (patch("sys.argv", args), patch("compile_prompts.ollama.Client"),
                  patch("compile_prompts.compile_prompts", return_value=data) as compile_all,
                  contextlib.redirect_stdout(io.StringIO())):
                self.assertEqual(compile_prompts.main(), 0)
            self.assertEqual(compile_all.call_args.args[2], ["one", "two"])
            self.assertEqual(mission_plans.load_plans(output), data["missions"])

    def test_compiles_once_per_prompt_and_round_trips_yaml(self):
        class Client:
            def __init__(self):
                self.requests = []

            def chat(self, **kwargs):
                self.requests.append(kwargs)
                return ollama.ChatResponse(model="test", message=ollama.Message(
                    role="assistant", content=json.dumps({
                        "mission": "contribute", "steps": ["Search", "Post"],
                        "expected_tools": ["search_discussions", "start_discussion"],
                    }),
                ))

        client = Client()
        data = compile_prompts.compile_prompts(client, "test", ["one", "two"])
        self.assertEqual(len(client.requests), 2)
        self.assertIn("read a relevant existing discussion", client.requests[0]["messages"][0]["content"])
        self.assertEqual([plan["prompt"] for plan in data["missions"]], ["one", "two"])
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "prompts.yml"
            path.write_text(compile_prompts.yaml.safe_dump(data))
            self.assertEqual(mission_plans.load_plans(path), data["missions"])

    def test_invalid_limits_and_output_are_rejected(self):
        plan = sample_plan()
        plan["limits"]["max_discussions_read"] = 100
        with self.assertRaisesRegex(ValueError, "Invalid mission limits"):
            mission_plans.validate_plan(plan)
        class Client:
            def chat(self, **kwargs):
                return ollama.ChatResponse(model="test", message=ollama.Message(role="assistant", content="bad"))
        with self.assertRaisesRegex(ValueError, "Invalid model response"):
            compile_prompts.compile_prompts(Client(), "test", ["one"])


if __name__ == "__main__":
    unittest.main()
