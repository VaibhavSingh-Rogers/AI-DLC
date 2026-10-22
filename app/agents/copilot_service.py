"""Copilot SDK adapter. No shell Git publication is delegated to the LLM."""
from pathlib import Path
import os
import re
import asyncio
from copilot import CopilotClient
from copilot.session import PermissionHandler
from copilot.rpc import PermissionDecisionReject
from app.registry import AgentRegistry

_BLOCKED = re.compile(r"(?i)(?:\bgit\s+(?:push|commit|checkout|switch|merge|rebase|reset|branch|tag|clean|remote)\b|\bgh\s+(?:pr\s+merge|repo\s+delete)\b|\bsudo\b|\brm\s+-rf\s+[/~]|\bcurl\b|\bwget\b|\bssh\b|\bscp\b)")

class CopilotService:
    def __init__(self, model="auto", mock=False, timeout=1800, github_token=""):
        self.model, self.mock, self.timeout, self.github_token = model, mock, timeout, github_token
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
            if on_event and hasattr(session, "on"):
                def handler(event):
                    raw_type = getattr(event, "type", "")
                    name = str(getattr(raw_type, "value", raw_type))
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
            content = getattr(getattr(response, "data", None), "content", None)
            if not content:
                raise RuntimeError("Copilot returned no response; check SDK auth, subscription, model access and network")
            return {"agent": agent_name, "summary": content, "changes": []}

    async def steer(self, run_id: str, message: str) -> dict:
        """Inject a human correction into the active SDK turn (best-effort)."""
        session = self._active_sessions.get(run_id)
        if session is None:
            raise ValueError("No active Copilot turn for this workflow; use checkpoint chat or Request revision")
        # User corrections are natural language; actual shell/permission checks
        # still block any orchestrator-owned Git publication operations.
        await session.send(message, mode="immediate")
        return {"accepted": True, "delivery": "immediate_best_effort", "message": "Instruction delivered; an in-flight tool call may finish before the agent responds"}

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
