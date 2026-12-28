"""The agent loop: Claude picks tools, the executor runs them, until the run ends."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Optional, Protocol

from .. import config, llm, repo
from ..models import Application, Job, Profile, Track
from . import runlog
from .browser import BrowserError, BrowserSession
from .prompts import first_message, relevant_answers, sign_in_note, system_blocks
from .sites import host_of
from .tools import TOOLS, RunEnded, ToolExecutor, UserChannel, is_known_tool

MAX_TOKENS = 16_000
STEPS_WARNING = 5

NUDGE = (
    "This message is from the app. Your last turn had no tool call, so nothing happened. If the work is done or "
    "cannot go on, call finish; otherwise continue with the next tool call."
)


class ModelClient(Protocol):
    async def create(
        self, *, system: list[dict[str, Any]], tools: list[dict[str, Any]], messages: list[dict[str, Any]]
    ) -> Any:
        """Return an SDK message, or anything with .content, .stop_reason and .usage."""

    async def close(self) -> None: ...


class AnthropicModelClient:
    """The real model. Model and effort are read once, so a settings change mid-run cannot
    break the prompt cache or the history's thinking blocks."""

    def __init__(self) -> None:
        self._client: Any = None
        self._model = llm.model()
        self._effort = llm.effort()

    @property
    def model_name(self) -> str:
        return self._model

    async def create(
        self, *, system: list[dict[str, Any]], tools: list[dict[str, Any]], messages: list[dict[str, Any]]
    ) -> Any:
        if self._client is None:
            self._client = llm.client()
        return await self._client.beta.messages.create(
            model=self._model,
            max_tokens=MAX_TOKENS,
            system=system,
            tools=tools,
            messages=messages,
            output_config={"effort": self._effort},
            cache_control={"type": "ephemeral"},  # moves along with the growing conversation
            **llm.FALLBACK_KW,
        )

    async def close(self) -> None:
        if self._client is not None:
            await self._client.close()


@dataclass
class RunResult:
    status: str
    summary: str = ""
    error: str = ""


def _count(usage: Any, name: str) -> int:
    return int(getattr(usage, name, 0) or 0)


class ApplyAgent:
    def __init__(
        self,
        *,
        application: Application,
        job: Job,
        track: Optional[Track],
        profile: Profile,
        browser: BrowserSession,
        model: ModelClient,
        channel: UserChannel,
        max_steps: int,
    ) -> None:
        self.application = application
        self.job = job
        self.track = track
        self.profile = profile
        self.model = model
        self.max_steps = max_steps
        self.executor = ToolExecutor(
            application=application, job=job, track=track, profile=profile, browser=browser, channel=channel
        )
        self.messages: list[dict[str, Any]] = []
        self._tokens_in = 0  # without cache reads, which cost far less and are counted apart
        self._tokens_cached = 0
        self._tokens_out = 0
        self._steps = 0

    async def run(self) -> RunResult:
        """Run to an end state. Only cancellation propagates."""
        try:
            await self._loop()
        except RunEnded as end:
            return RunResult(end.status, self._safe(end.summary), self._safe(end.error))
        except BrowserError as exc:
            return self._failed(str(exc))
        except llm.LLMError as exc:
            if not exc.detail:
                return self._failed(exc.user_message)
            runlog.info(self.application.id, self._safe(f"model call failed: {exc.user_message} {exc.detail}"))
            return self._failed(exc.user_message, runlog.see_log() if runlog.attach() else "")
        except Exception as exc:  # noqa: BLE001 - a bug must end the run, not hang it
            details = runlog.unexpected(self.application.id, exc, self.executor.redact)
            return self._failed(f"Something went wrong in the app ({type(exc).__name__}).", details)
        return self._failed("The run ended unexpectedly.")

    def _safe(self, text: str) -> str:
        return self.executor.redact(text)

    def _failed(self, message: str, details: str = "") -> RunResult:
        warning = self.executor.unconfirmed_submit()
        return RunResult("failed", "", self._safe(" ".join(p for p in (message, warning, details) if p)))

    async def _loop(self) -> None:
        page = await self.executor.open_job()
        hosts = {host_of(u) for u in (self.job.url, self.job.apply_url) if u} | {self.executor.site_host()}
        any_site = config.get_settings().consent_reuse == "same_wording"
        text = first_message(
            application=self.application,
            job=self.job,
            track=self.track,
            profile=self.profile,
            answers=relevant_answers(repo.list_answers(), hosts, self.job.company, any_site=any_site),
            any_site=any_site,
            page=page,
            sign_in=sign_in_note(self.executor.site_host()),
        )
        # Append-only from here on: earlier messages carry thinking blocks that must go back unchanged.
        self.messages.append({"role": "user", "content": [{"type": "text", "text": text}]})
        system = system_blocks()
        nudged = retried = False
        while self._steps < self.max_steps:
            response = await self._ask_model(system)
            stop = response.stop_reason
            if stop == "tool_use":
                calls = [b for b in response.content if b.type == "tool_use"]
                self.messages.append({"role": "assistant", "content": response.content})
                self.messages.append({"role": "user", "content": await self._run_calls(calls)})
            elif stop == "end_turn":
                if nudged:
                    raise RunEnded("failed", error="Claude stopped without finishing the application." + self._warning())
                nudged = True
                if response.content:
                    self.messages.append({"role": "assistant", "content": response.content})
                self.messages.append({"role": "user", "content": [{"type": "text", "text": NUDGE}]})
            elif stop in ("max_tokens", "schema_enforcement_failed") and not retried:
                retried = True  # the reply is unusable: drop it and ask again with the same history
            elif stop == "refusal":
                raise RunEnded("failed", error="Claude declined to continue with this application." + self._warning())
            else:
                raise RunEnded("failed", error=f"Claude's reply could not be used ({stop})." + self._warning())
        raise RunEnded(
            "failed", error=f"Stopped after {self._steps} steps without finishing the application." + self._warning()
        )

    def _warning(self) -> str:
        text = self.executor.unconfirmed_submit()
        return f" {text}" if text else ""

    async def _ask_model(self, system: list[dict[str, Any]]) -> Any:
        try:
            response = await self.model.create(system=system, tools=TOOLS, messages=self.messages)
        except Exception as exc:
            raise llm.explain(exc) from None
        self._steps += 1
        usage = response.usage
        fresh, read, written, out = (
            _count(usage, name)
            for name in ("input_tokens", "cache_read_input_tokens", "cache_creation_input_tokens", "output_tokens")
        )
        self._tokens_in += fresh + written
        self._tokens_cached += read
        self._tokens_out += out
        runlog.info(
            self.application.id,
            f"model turn {self._steps}: {response.stop_reason}, tokens in {fresh}, cache read {read}, "
            f"cache write {written}, out {out}",
        )
        repo.update_application(
            self.application.id, steps=self._steps, input_tokens=self._tokens_in,
            cache_read_tokens=self._tokens_cached, output_tokens=self._tokens_out,
        )
        return response

    async def _run_calls(self, calls: list[Any]) -> list[dict[str, Any]]:
        """Run a turn's calls in order; every result goes back in one user message."""
        results: list[dict[str, Any]] = []
        for call in calls:
            name = call.name if is_known_tool(call.name) else "(unknown tool)"
            try:
                outcome = await self.executor.execute(call.name, call.input)
            except RunEnded as end:
                runlog.info(self.application.id, f"tool {name}: ok, ended the run as {end.status}")
                raise
            runlog.info(self.application.id, f"tool {name}: {'refused' if outcome.is_error else 'ok'}")
            result = {"type": "tool_result", "tool_use_id": call.id, "content": outcome.content}
            if outcome.is_error:
                result["is_error"] = True
            results.append(result)
        left = self.max_steps - self._steps
        if left <= STEPS_WARNING:
            results.append({
                "type": "text",
                "text": f"This message is from the app: {left} step{'' if left == 1 else 's'} left in this run. Wrap up.",
            })
        return results
