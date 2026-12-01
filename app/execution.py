import asyncio
import codecs
import logging
import os
import shutil
import tempfile
from pathlib import Path

logger = logging.getLogger(__name__)


async def _stream_output(stream, output_limit, on_output, tail):
    """Drain merged output with a bounded tail and time/size-batched callbacks."""
    decoder = codecs.getincrementaldecoder("utf-8")(errors="replace")
    pending = ""
    last_emit = asyncio.get_running_loop().time()

    def emit():
        nonlocal pending, on_output, last_emit
        if pending and on_output is not None:
            try:
                on_output(pending)
            except Exception as error:
                # A broken observer must not interrupt a build or stop pipe draining.
                logger.warning("Command output callback failed (%s); disabling observer", type(error).__name__)
                on_output = None
        pending = ""
        last_emit = asyncio.get_running_loop().time()

    read = asyncio.create_task(stream.read(4096))
    try:
        while True:
            ready, _ = await asyncio.wait({read}, timeout=0.1)
            if not ready:
                emit()
                continue
            chunk = read.result()
            if not chunk:
                pending += decoder.decode(b"", final=True)
                emit()
                break
            tail.extend(chunk)
            del tail[:max(0, len(tail) - output_limit)]
            text = decoder.decode(chunk)
            if on_output is not None:
                pending += text
                if len(pending) >= 65536 or asyncio.get_running_loop().time() - last_emit >= 0.1:
                    emit()
            read = asyncio.create_task(stream.read(4096))
    finally:
        if not read.done():
            read.cancel()
        await asyncio.gather(read, return_exceptions=True)
    return bytes(tail).decode("utf-8", errors="replace")


async def run_command(command, workspace, timeout=1800, env=None, output_limit=10000, *, on_output=None):
    """Run a command; optional synchronous on_output receives incremental text.

    Observers are called in the event loop and must not block. Without an observer,
    retain the file-backed output path. Final output remains a byte-limited tail.
    """
    command = list(command)
    root = Path(workspace).resolve()
    wrapper = {"mvn": "mvnw", "gradle": "gradlew"}.get(command[0])
    if wrapper:
        suffix = (".cmd" if wrapper == "mvnw" else ".bat") if os.name == "nt" else ""
        candidate = root / (wrapper + suffix)
        if candidate.is_file():
            command[0] = str(candidate)
    executable = shutil.which(command[0])
    if not executable:
        return {"command": command, "passed": False, "exit_code": None, "output": f"Executable not found: {command[0]}"}
    command[0] = executable
    with tempfile.TemporaryFile() as output:
        process = await asyncio.create_subprocess_exec(
            *command, cwd=root, env=env,
            stdout=asyncio.subprocess.PIPE if on_output is not None else output,
            stderr=asyncio.subprocess.STDOUT,
            stdin=asyncio.subprocess.DEVNULL,
        )
        tail = bytearray()
        reader = (asyncio.create_task(_stream_output(process.stdout, output_limit, on_output, tail))
                  if on_output is not None else None)

        async def finish():
            await process.wait()
            return await asyncio.shield(reader) if reader is not None else None

        timed_out = False
        try:
            streamed_text = await asyncio.wait_for(finish(), timeout)
        except (asyncio.TimeoutError, asyncio.CancelledError) as error:
            timed_out = True
            if os.name == "nt" and process.returncode is None:
                killer = await asyncio.create_subprocess_exec(
                    "taskkill", "/PID", str(process.pid), "/T", "/F",
                    stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL,
                )
                await killer.wait()
            elif process.returncode is None:
                try:
                    process.kill()
                except ProcessLookupError:
                    pass
            await process.wait()
            if reader is not None:
                reader.cancel()
                await asyncio.gather(reader, return_exceptions=True)
            if isinstance(error, asyncio.CancelledError):
                raise
        if reader is None:
            output.seek(0, 2)
            output.seek(max(0, output.tell() - output_limit))
            text = output.read().decode("utf-8", errors="replace")
        else:
            text = bytes(tail).decode("utf-8", errors="replace") if timed_out else streamed_text
    if timed_out:
        marker = "Command timed out"
        # Reserve space for the indication, retaining the most recent diagnostics.
        # For tiny limits, keep the full marker as the previous timeout path did.
        budget = max(0, output_limit - len(marker) - 1)
        diagnostics = text.encode("utf-8")[-budget:].decode("utf-8", errors="replace") if budget else ""
        text = marker + ("\n" + diagnostics if diagnostics else "")
    return {"command": command, "passed": not timed_out and process.returncode == 0,
            "exit_code": process.returncode, "output": text}