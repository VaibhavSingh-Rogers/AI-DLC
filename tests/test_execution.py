import asyncio
import json
import logging
import os
import shutil
import sys

import pytest
from app.execution import run_command
from app.integrations.github_client import GitHubClient
from app.stacks import stacks


def test_live_output_precedes_exit_and_preserves_merged_tail(tmp_path):
    async def scenario():
        received = asyncio.Event()
        chunks = []

        def observe(chunk):
            chunks.append(chunk)
            if "early" in chunk:
                received.set()

        script = ("import sys,time; print('early', flush=True); time.sleep(0.8); "
                  "sys.stderr.write('stderr\\n'); sys.stderr.flush(); "
                  "sys.stdout.buffer.write(b'x' * 20000 + b'END\\n'); sys.stdout.flush()")
        task = asyncio.create_task(run_command(
            [sys.executable, "-c", script], tmp_path, output_limit=32, on_output=observe))
        await asyncio.wait_for(received.wait(), 3)
        assert not task.done()
        result = await task
        assert result["passed"]
        assert "stderr" in "".join(chunks)
        assert len(result["output"].encode()) == 32
        assert result["output"].endswith("END\n")
    asyncio.run(scenario())


def test_output_callback_failure_does_not_change_result(tmp_path, caplog):
    async def scenario():
        calls = []

        def broken(chunk):
            calls.append(chunk)
            raise ValueError("private-observer-detail")

        script = "import sys; sys.stdout.write('x' * 200000 + 'END'); sys.stdout.flush()"
        result = await run_command([sys.executable, "-c", script], tmp_path,
                                   output_limit=16, on_output=broken)
        assert result["passed"]
        assert result["output"] == "x" * 13 + "END"
        assert len(calls) == 1
        records = [record for record in caplog.records if record.name == "app.execution"]
        assert len(records) == 1 and records[0].levelno == logging.WARNING
        assert records[0].getMessage() == "Command output callback failed (ValueError); disabling observer"
        assert records[0].exc_info is None
        assert "private-observer-detail" not in caplog.text
        assert calls[0] not in caplog.text
        assert script not in caplog.text
        without_callback = await run_command([sys.executable, "-c", script], tmp_path, output_limit=16)
        assert without_callback == result
    asyncio.run(scenario())


def test_live_output_batches_lines_and_decodes_split_utf8(tmp_path):
    async def scenario():
        chunks = []
        script = ("import sys,time; sys.stdout.buffer.write(b'\\xe2'); sys.stdout.flush(); "
                  "time.sleep(0.15); sys.stdout.buffer.write(b'\\x82\\xac\\n' + b'line\\n' * 1000); "
                  "sys.stdout.flush()")
        result = await run_command([sys.executable, "-c", script], tmp_path, on_output=chunks.append)
        assert result["passed"]
        assert "".join(chunks) == "€\n" + "line\n" * 1000
        assert len(chunks) < 20
    asyncio.run(scenario())


@pytest.mark.parametrize("cancel", [False, True])
def test_streaming_timeout_and_cancel_reap_process(tmp_path, monkeypatch, cancel):
    async def scenario():
        processes = []
        create = asyncio.create_subprocess_exec

        async def tracked_create(*args, **kwargs):
            process = await create(*args, **kwargs)
            if args[0] == sys.executable:
                processes.append(process)
            return process

        monkeypatch.setattr(asyncio, "create_subprocess_exec", tracked_create)
        received = asyncio.Event()
        script = "import time; print('started', flush=True); time.sleep(60)"
        task = asyncio.create_task(run_command(
            [sys.executable, "-c", script], tmp_path, timeout=10 if cancel else 2,
            on_output=lambda chunk: received.set()))
        await asyncio.wait_for(received.wait(), 5)
        if cancel:
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await asyncio.wait_for(task, 5)
        else:
            result = await asyncio.wait_for(task, 5)
            assert not result["passed"]
            assert result["output"].startswith("Command timed out\n")
            assert "started" in result["output"]
        assert processes and processes[0].returncode is not None
    asyncio.run(scenario())


@pytest.mark.parametrize("stream", [False, True])
def test_timeout_retains_bounded_diagnostic_tail(tmp_path, stream):
    async def scenario():
        chunks = []
        script = ("import sys,time; sys.stdout.buffer.write(b'old diagnostic\\n' + b'x' * 20000); "
                  "sys.stdout.flush(); sys.stderr.write('LATEST ERROR\\n'); sys.stderr.flush(); time.sleep(60)")
        result = await run_command([sys.executable, "-c", script], tmp_path, timeout=2,
                                   output_limit=64, on_output=chunks.append if stream else None)
        assert not result["passed"] and result["exit_code"] is not None
        assert result["output"].startswith("Command timed out\n")
        assert "LATEST ERROR" in result["output"]
        assert "old diagnostic" not in result["output"]
        assert len(result["output"].encode("utf-8")) <= 64
        if stream:
            assert "LATEST ERROR" in "".join(chunks)
    asyncio.run(scenario())


def test_real_process_exit_codes_and_timeout(tmp_path):
    async def scenario():
        passed = await run_command([sys.executable, "-c", "print('verified')"], tmp_path)
        assert passed["passed"] and "verified" in passed["output"]
        failed = await run_command([sys.executable, "-c", "raise SystemExit(3)"], tmp_path)
        assert not failed["passed"] and failed["exit_code"] == 3
        timed_out = await run_command([sys.executable, "-c", "while True: pass"], tmp_path, timeout=0.2)
        assert not timed_out["passed"] and timed_out["output"] == "Command timed out"
    asyncio.run(scenario())


def test_local_git_publication(tmp_path, monkeypatch):
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", os.devnull)
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")

    async def scenario():
        remote = tmp_path / "remote.git"
        checkout = tmp_path / "checkout"
        remote.mkdir()
        checkout.mkdir()
        client = GitHubClient("not-a-real-token", "https://api.github.com")
        original_git = client._git

        async def bounded_git(command, *args, **kwargs):
            try:
                result = await asyncio.wait_for(original_git(command, *args, **kwargs), timeout=15)
                return result
            except asyncio.TimeoutError as error:
                raise AssertionError(f"Local Git step timed out: {command[0]}") from error

        client._git = bounded_git
        await client._git(["init", "--bare"], remote)
        await client._git(["init", "-b", "main"], checkout)
        await client._git(["config", "user.name", "Test"], checkout)
        await client._git(["config", "user.email", "test@example.invalid"], checkout)
        (checkout / "initial.txt").write_text("initial", encoding="utf-8")
        await client._git(["add", "."], checkout)
        await client._git(["commit", "-m", "initial"], checkout)
        await client._git(["remote", "add", "origin", remote.as_uri()], checkout)
        await client._git(["push", "origin", "main"], checkout)
        await client._git(["checkout", "-b", "ai-dlc/test"], checkout)
        (checkout / "implementation.txt").write_text("implementation", encoding="utf-8")
        sha = await client.publish(checkout, "ai-dlc/test", "story")
        assert await client._git(["rev-parse", "refs/heads/ai-dlc/test"], remote) == sha
        assert await client.publish(checkout, "ai-dlc/test", "retry", allow_unchanged=True) == sha
        (checkout / "implementation.txt").write_text("remediated", encoding="utf-8")
        updated = await client.publish(checkout, "ai-dlc/test", "remediation", allow_unchanged=True)
        assert updated != sha
        assert await client._git(["rev-parse", "refs/heads/ai-dlc/test"], remote) == updated
    asyncio.run(scenario())


def test_angular_install_rejects_unsupported_node(tmp_path):
    if not shutil.which("npm"):
        pytest.skip("npm is not installed")
    (tmp_path / "package.json").write_text(json.dumps({
        "name": "runtime-check", "version": "1.0.0", "private": True, "engines": {"node": ">=999"},
    }), encoding="utf-8")

    async def scenario():
        lock = await run_command([
            "npm", "install", "--package-lock-only", "--ignore-scripts", "--offline", "--no-audit",
            "--no-fund", "--engine-strict=false",
        ], tmp_path, timeout=60)
        assert lock["passed"], lock["output"]
        command = stacks.get("angular").checks(tmp_path)[0]
        result = await run_command([*command, "--offline", "--ignore-scripts", "--no-audit", "--no-fund"], tmp_path, timeout=60)
        assert not result["passed"]
        assert "EBADENGINE" in result["output"]
    asyncio.run(scenario())