"""Copilot SDK adapter. No shell Git publication is delegated to the LLM."""
from pathlib import Path
import os
import re
import asyncio
import logging
from datetime import date, datetime, timezone
import httpx
from copilot import CopilotClient
from copilot.session import PermissionHandler
from copilot.rpc import PermissionDecisionReject
from app.registry import AgentRegistry

_BLOCKED = re.compile(r"(?i)(?:\bgit\s+(?:push|commit|checkout|switch|merge|rebase|reset|branch|tag|clean|remote)\b|\bgh\s+(?:pr\s+merge|repo\s+delete)\b|\bsudo\b|\brm\s+-rf\s+[/~]|\bcurl\b|\bwget\b|\bssh\b|\bscp\b)")

def _usage_entry(data) -> dict:
    """Normalise an SDK assistant.usage payload into plain numbers."""
    copilot_usage = getattr(data, "copilot_usage", None)
    nano_aiu = getattr(copilot_usage, "total_nano_aiu", None) if copilot_usage else None
    return {"model": str(getattr(data, "model", "") or "unknown"),
            "input_tokens": int(getattr(data, "input_tokens", 0) or 0),
            "output_tokens": int(getattr(data, "output_tokens", 0) or 0),
            "cache_read_tokens": int(getattr(data, "cache_read_tokens", 0) or 0),
            "cache_write_tokens": int(getattr(data, "cache_write_tokens", 0) or 0),
            "premium_requests": float(getattr(data, "cost", 0) or 0),
            # 1 AI credit (AIU) = 1e9 nano-AIU as reported by the Copilot API.
            "ai_credits": float(nano_aiu) / 1e9 if nano_aiu is not None else 0.0}


class CopilotService:
    def __init__(self, model="auto", mock=False, timeout=1800, github_token="", usage_recorder=None, quota_token=""):
        self.model, self.mock, self.timeout, self.github_token = model, mock, timeout, github_token
        self.quota_token = quota_token  # read-only use: Copilot quota/usage lookup
        self.usage_recorder = usage_recorder  # async (run_id, agent_name, [usage entries]) -> None
        self._session_started: set[str] = set()
        self._locks: dict[str, asyncio.Lock] = {}
        self._active_sessions = {}  # run_id -> currently executing live SDK session

    def busy(self, run_id: str) -> bool:
        return self._locks.get(run_id, asyncio.Lock()).locked()

    async def run_agent(self, agent_name, prompt, workspace, guidance="", read_only=False, on_event=None,
                        run_id=None, session_tag="implementation", model=None):
        if run_id:
            lock = self._locks.setdefault(run_id, asyncio.Lock())
            async with lock:
                return await self._execute(agent_name, prompt, workspace, guidance, read_only, on_event, run_id, session_tag, model)
        return await self._execute(agent_name, prompt, workspace, guidance, read_only, on_event, None, session_tag, model)

    async def _execute(self, agent_name, prompt, workspace, guidance, read_only, on_event, run_id, session_tag, model):
        if self.mock:
            return {"agent": agent_name, "summary": f"MOCK execution of {agent_name}", "changes": []}
        registry = AgentRegistry(Path(__file__).resolve().parents[2] / ".github" / "agents")
        agent = registry.get(agent_name)
        instructions = ""
        if agent:
            content = Path(agent["file"]).read_text(encoding="utf-8")
            instructions = content.split("---", 2)[-1] if content.startswith("---") else content
        system_message = (f"You are the {agent_name}.\n{guidance}\n{instructions}\n"
                          "The authorized workspace is the current repository target only. "
                          "Do not browse or transmit local secrets. "
                          "Never commit, push, merge, deploy, or change branches; the orchestrator owns Git. "
                          "Do not modify files outside the workspace. "
                          "Prefer the smallest change possible and avoid formatting or modifying unrelated files. ")
        if read_only:
            system_message += "This is a READ-ONLY planning session. Do not edit any file, including config or generated files."

        def permissions(request, invocation):
            kind = getattr(request, "kind", None)
            command = str(getattr(request, "full_command_text", "") or "")
            # SDK permission requests are typed. Most editing operations are not labelled 'read'.
            if getattr(request, "managed_approval_required", False):
                return PermissionDecisionReject(feedback="Managed organization approval is required")
            if read_only and (kind not in ("read", "search") or command):
                return PermissionDecisionReject(feedback="Architecture session is read-only")
            if _BLOCKED.search(command):
                return PermissionDecisionReject(feedback="Git publication/network/destructive shell operations are orchestrator-only")
            return PermissionHandler.approve_all(request, invocation)

        env = {key: value for key, value in os.environ.items()
               if not key.upper().startswith(("GITHUB_", "GH_TOKEN", "JIRA_", "SONAR_", "API_TOKEN", "GIT_CONFIG_", "COPILOT_GITHUB_TOKEN"))}
        env["GIT_TERMINAL_PROMPT"] = "0"
        kwargs = {"working_directory": str(Path(workspace).resolve()), "env": env,
                  "use_logged_in_user": not bool(self.github_token)}
        if self.github_token:
            kwargs["github_token"] = self.github_token
        session_id = f"ai-dlc-{run_id}-{session_tag}" if run_id else None
        async with CopilotClient(**kwargs) as client:
            async def create():
                options = dict(model=model or self.model, working_directory=str(Path(workspace).resolve()),
                               on_permission_request=permissions,
                               system_message={"content": system_message},
                               enable_config_discovery=False, enable_file_hooks=False)
                if session_id: options["session_id"] = session_id
                result = await client.create_session(**options)
                if session_id: self._session_started.add(session_id)
                return result

            if session_id:
                try:
                    # Resume from Copilot's durable session transcript, even after
                    # a FastAPI restart. Apply current read-only/write permissions.
                    session = await client.resume_session(
                        session_id, on_permission_request=permissions,
                        system_message={"content": system_message})
                    self._session_started.add(session_id)
                except Exception as error:
                    # A missing first-time session is expected. Anything else
                    # (auth, backend, permission failures) must surface intact.
                    detail = str(error).lower()
                    if not any(marker in detail for marker in ("not found", "does not exist", "unknown session")):
                        raise
                    session = await create()
            else:
                session = await create()
            usage: list[dict] = []
            loop = asyncio.get_running_loop()
            pending_records: set = set()

            async def record(entry):
                try:
                    await self.usage_recorder(run_id, agent_name, [entry])
                except Exception as error:  # usage accounting must never fail a workflow
                    logging.getLogger(__name__).warning("Copilot usage recording failed: %s", type(error).__name__)

            def schedule_record(entry):
                task = loop.create_task(record(entry))
                pending_records.add(task)
                task.add_done_callback(pending_records.discard)

            if hasattr(session, "on"):
                def handler(event):
                    raw_type = getattr(event, "type", "")
                    name = str(getattr(raw_type, "value", raw_type))
                    if name == "assistant.usage":
                        entry = _usage_entry(getattr(event, "data", None))
                        usage.append(entry)
                        if run_id and self.usage_recorder:
                            # SDK may dispatch events off the event-loop thread.
                            loop.call_soon_threadsafe(schedule_record, entry)
                        return
                    if not on_event:
                        return
                    # Do not transmit reasoning or raw tool arguments. An assistant's
                    # ordinary textual update is useful for human steering.
                    if name == "assistant.message":
                        text = str(getattr(getattr(event, "data", None), "content", "") or "")
                        if text:
                            on_event({"stage": "copilot", "agent": agent_name,
                                      "event": "agent_reply", "activity": "Copilot provided a response",
                                      "message": text[:2000]})
                    elif name.startswith("tool.execution_"):
                        on_event({"stage": "copilot", "agent": agent_name,
                                  "event": "agent_activity", "activity": name})
                session.on(handler)
            # Per-turn role and read-only rules supplement stored session guidance.
            command = (f"For this turn you are {agent_name}. {guidance}\n"
                       + ("READ-ONLY: Answer using inspection; make no changes and run no commands.\n" if read_only else "")
                       + prompt)
            if run_id:
                self._active_sessions[run_id] = session
            try:
                response = await session.send_and_wait(command, timeout=self.timeout)
            finally:
                if run_id and self._active_sessions.get(run_id) is session:
                    self._active_sessions.pop(run_id, None)
                if pending_records:
                    await asyncio.gather(*pending_records, return_exceptions=True)
            content = getattr(getattr(response, "data", None), "content", None)
            if not content:
                raise RuntimeError("Copilot returned no response; check SDK auth, subscription, model access and network")
            return {"agent": agent_name, "summary": content, "changes": [], "usage": usage}

    async def steer(self, run_id: str, message: str) -> dict:
        """Inject a human correction into the active SDK turn (best-effort)."""
        session = self._active_sessions.get(run_id)
        if session is None:
            raise ValueError("No active Copilot turn for this workflow; use checkpoint chat or Request revision")
        # User corrections are natural language; actual shell/permission checks
        # still block any orchestrator-owned Git publication operations.
        await session.send(message, mode="immediate")
        return {"accepted": True, "delivery": "immediate_best_effort", "message": "Instruction delivered; an in-flight tool call may finish before the agent responds"}

    async def get_quota(self) -> dict:
        """Account-level Copilot quota snapshots (premium_interactions, chat, completions)."""
        if self.mock:
            return {"premium_interactions": {"entitlement_requests": 300, "used_requests": 0,
                                              "remaining_percentage": 100.0, "overage": 0.0,
                                              "is_unlimited_entitlement": False, "reset_date": None}}
        try:
            return await self._live_quota()
        except Exception as error:
            logging.getLogger(__name__).warning("Live Copilot quota lookup failed (%s); using CLI snapshot", type(error).__name__)
        from copilot.generated.rpc import AccountGetQuotaRequest
        env = {key: value for key, value in os.environ.items()
               if not key.upper().startswith(("GITHUB_", "GH_TOKEN", "JIRA_", "SONAR_", "API_TOKEN", "GIT_CONFIG_", "COPILOT_GITHUB_TOKEN"))}
        kwargs = {"env": env, "use_logged_in_user": not bool(self.github_token)}
        if self.github_token:
            kwargs["github_token"] = self.github_token
        async with CopilotClient(**kwargs) as client:
            result = await client.rpc.account.get_quota(AccountGetQuotaRequest())
        # The CLI's reset_date is its cache timestamp; Copilot quotas reset on the 1st of each month (UTC).
        now = datetime.now(timezone.utc)
        reset_date = date(now.year + now.month // 12, now.month % 12 + 1, 1).isoformat()
        return {name: {"entitlement_requests": snap.entitlement_requests, "used_requests": snap.used_requests,
                       "remaining_percentage": snap.remaining_percentage, "overage": snap.overage,
                       "is_unlimited_entitlement": snap.is_unlimited_entitlement, "reset_date": reset_date}
                for name, snap in (result.quota_snapshots or {}).items()}

    async def _live_quota(self) -> dict:
        """Current quota from GitHub's Copilot entitlement API; the CLI's account.getQuota can be stale."""
        token = self.github_token or self.quota_token
        if not token:
            process = await asyncio.create_subprocess_exec(
                "gh", "auth", "token", stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL)
            stdout, _ = await asyncio.wait_for(process.communicate(), timeout=15)
            token = stdout.decode().strip()
        if not token:
            raise RuntimeError("No GitHub token available for Copilot quota lookup")
        async with httpx.AsyncClient(timeout=15) as http:
            response = await http.get("https://api.github.com/copilot_internal/user",
                                      headers={"Authorization": f"Bearer {token}", "Accept": "application/json"})
            response.raise_for_status()
            data = response.json()
        reset_date = data.get("quota_reset_date_utc") or data.get("quota_reset_date")
        return {name: {"entitlement_requests": snap.get("entitlement", 0),
                       "used_requests": snap.get("credits_used", snap.get("entitlement", 0) - snap.get("remaining", 0)),
                       "remaining_percentage": snap.get("percent_remaining", 0.0),
                       "overage": snap.get("overage_count", 0),
                       "is_unlimited_entitlement": bool(snap.get("unlimited")),
                       "reset_date": reset_date}
                for name, snap in (data.get("quota_snapshots") or {}).items() if isinstance(snap, dict)}

    async def list_models(self) -> list[dict]:
        """Discover available models from the signed-in Copilot CLI, not a hardcoded list."""
        if self.mock:
            return [{"id": "auto", "name": "Auto"}]
        env = {key: value for key, value in os.environ.items()
               if not key.upper().startswith(("GITHUB_", "GH_TOKEN", "JIRA_", "SONAR_", "API_TOKEN", "GIT_CONFIG_", "COPILOT_GITHUB_TOKEN"))}
        kwargs = {"env": env, "use_logged_in_user": not bool(self.github_token)}
        if self.github_token:
            kwargs["github_token"] = self.github_token
        async with CopilotClient(**kwargs) as client:
            discovered = await client.list_models()
        result = [{"id": "auto", "name": "Auto (organization default)"}]
        for entry in discovered:
            identifier = entry.get("id") if isinstance(entry, dict) else getattr(entry, "id", None)
            name = entry.get("name") if isinstance(entry, dict) else getattr(entry, "name", None)
            if identifier and identifier != "auto" and isinstance(identifier, str):
                result.append({"id": identifier, "name": name or identifier})
        return result
