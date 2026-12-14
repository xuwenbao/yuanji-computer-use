"""The MCP server inside `clicker.exe`: `clicker mcp` is what other agents start.

It stays light until the first tool call (no PyTorch, no perception, no desktop). That call loads
the models, then drives this computer in this process. A call is one tool and its result. yuanji-computer-use
never asks the user or the agent a question. Cancelling the call stops it at the next input.

Its stdout carries the MCP protocol and nothing else. The first call sends later prints to
`state/yuanji-computer-use.log`. `clicker status` lives in `helper.cli`.
"""

from __future__ import annotations

import asyncio
import contextlib
import contextvars
import itertools
import json
import sys
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path
from typing import Literal

import psutil
from fastmcp import Context, FastMCP
from fastmcp.exceptions import ToolError
from mcp.types import ImageContent, TextContent, ToolAnnotations

from .. import config
from . import home
from .approvals import Gate

_STEPS = config.Settings.model_fields["steps"].default
_HANDOFFS = config.Settings.model_fields["handoffs"].default
_MIN_CONFIDENCE = config.Settings.model_fields["min_confidence"].default
_WAIT_FOR_TIMEOUT = config.Settings.model_fields["wait_for_timeout"].default

INSTRUCTIONS = """\
yuanji-computer-use drives this Windows computer's real screen, mouse, and keyboard. It is a tool: it does what
you call and returns the result. It never asks you or the user a question, and it never asks to
confirm an app.

Start every desktop task with run_goal. Hand it the whole goal in one sentence: yuanji-computer-use opens the app,
runs its own cheap step loop to the end, and returns its answer, whether the goal was reached,
every action it took, its run folder, and the last screen. A run usually takes one to three
minutes and reports each action as progress while it runs, so wait for it and do not cancel it.
Put everything yuanji-computer-use cannot see on the screen into the goal, such as the facts a reply must carry
and the exact words to type, in quotes. Use inspect_screen to look without acting. Use wait_for
instead of polling inspect_screen after a click or launch: it waits until a window or control
appears (or for a fixed duration) and then returns a fresh screen.

The primitives (get_app_state, wait_for, click, type_text, set_value, press_key, scroll, activate,
frontmost_app) are for after run_goal has returned without reaching the goal: read its outcome,
answer, and last screen, then finish the remaining steps yourself, or call run_goal again with a
goal rewritten from what it reported. Element numbers come from the latest get_app_state,
inspect_screen, or wait_for and hold only for its state_id; any input makes it stale, so look again
before the next element action. Coordinates are screen points. You are responsible for every
primitive action you send.

Terminals, shells, Settings, UAC, the lock screen, yuanji-computer-use itself, and the agent calling these tools
are never driven, and that comes back as forbidden. IDEs may only be clicked. Every other app is
driven without a confirmation. One call runs at a time: a call made while another runs, in this
process or in another yuanji-computer-use, fails as busy.
"""


class Local:
    """Tools running in this process. The service, the log, and the gate appear on the first call."""

    def __init__(self, service=None, caller=None) -> None:
        self._service = service
        self._caller = caller
        self._ids = itertools.count(1)
        self._prepared = False

    def _ensure(self):
        if not self._prepared:
            home.Home.migrate_env()
            home.Home.state_dir().mkdir(parents=True, exist_ok=True)
            log = (home.Home.state_dir() / "yuanji-computer-use.log").open("a", encoding="utf-8", buffering=1)
            sys.stdout = sys.stderr = log
            config.Config.load_dotenv(home.Home.env_file())
            self._prepared = True
        if self._service is None or self._caller is None:
            from .service import Caller, Service

            if self._service is None:
                from .desk_lock import DeskLock

                self._service = Service(desk_lock=DeskLock())
            if self._caller is None:
                self._caller = Caller(Gate(Gate.host_apps(Front.ancestors())))
        return self._service, self._caller

    async def call(self, tool: str, args: dict, ctx: Context | None = None) -> list[TextContent | ImageContent]:
        from .service import ToolFailure

        loop = asyncio.get_running_loop()
        service, caller = await loop.run_in_executor(None, self._ensure)
        call_id = next(self._ids)
        progress = progress_to(ctx, loop) if ctx is not None else None
        try:
            result = await loop.run_in_executor(None, lambda: service.call(tool, args, caller, call_id, progress))
        except asyncio.CancelledError:
            service.cancel(call_id)
            raise
        except ToolFailure as e:
            raise ToolError(f"{e.kind}: {e.message}") from None
        return Front.to_content(result)


PROGRESS_WAIT = 5.0  # seconds a run waits for one notification to go out, so lines arrive in order


def progress_to(ctx: Context, loop: asyncio.AbstractEventLoop):
    """Each action line of a run, sent to the client as a numbered progress notification. A client
    that asked for no progress gets nothing.

    Call it inside the request. The run calls the result from its own thread, which does not carry
    the request's context, and without it the server finds no progress token; so the notification
    goes to the server's loop inside the context taken here. A notification that fails to go out
    never stops the run."""
    count = itertools.count(1)
    request = contextvars.copy_context()

    def report(line: str) -> None:
        sent = request.run(asyncio.run_coroutine_threadsafe, ctx.report_progress(next(count), message=line), loop)
        with contextlib.suppress(Exception):
            sent.result(timeout=PROGRESS_WAIT)

    return report


class Front:
    """The MCP server and the status check."""

    @staticmethod
    def helper_version() -> str:
        try:
            return version("yuanji-computer-use")
        except PackageNotFoundError:
            return "unknown"

    @staticmethod
    def ancestors() -> list[str]:
        """The names of every process above this one: the agent that started it, and whatever launched that."""
        try:
            return [p.name() for p in psutil.Process().parents()]
        except psutil.Error:
            return []

    @staticmethod
    def to_content(result: dict) -> list[TextContent | ImageContent]:
        content: list[TextContent | ImageContent] = [
            TextContent(type="text", text=json.dumps(result.get("data"), ensure_ascii=False))
        ]
        if result.get("image"):
            content.append(ImageContent(type="image", data=result["image"], mime_type="image/png"))
        return content

    @staticmethod
    def build_server(local: Local | None = None) -> FastMCP:
        local = local or Local()
        server = FastMCP("yuanji-computer-use", instructions=INSTRUCTIONS)

        @server.tool(output_schema=None)
        async def run_goal(
            ctx: Context,
            goal: str,
            steps: int = _STEPS,
            handoffs: int = _HANDOFFS,
            min_confidence: float = _MIN_CONFIDENCE,
        ) -> list[TextContent | ImageContent]:
            """The first tool for any desktop task: hand yuanji-computer-use the whole goal in one sentence and it drives
            this computer to the end with its own step loop.

            Write the goal as a result that can be checked, in any language. Put in it everything that
            is not on the screen: the facts a reply must carry and the exact words to type, in quotes.
            A run usually takes one to three minutes. Each action is sent as a progress notification
            while it runs; wait for the result instead of cancelling.

            Returns its outcome, answer, whether the goal was reached, every action taken, the hand-offs
            and questions on the way, the requests made, the seconds spent, the run folder, and the last
            screen with its items marked. yuanji-computer-use does not ask a question along the way: if it cannot
            continue it stops and says why. An app it refuses comes back as forbidden, with no prompt.
            Use the primitives only after a run returns without reaching the goal.
            """
            return await local.call(
                "run_goal", {"goal": goal, "steps": steps, "handoffs": handoffs, "min_confidence": min_confidence}, ctx
            )

        @server.tool(output_schema=None, annotations=ToolAnnotations(readOnlyHint=True))
        async def inspect_screen(goal: str = "") -> list[TextContent | ImageContent]:
            """Read the screen without acting: the app in front, its URL and focused field, every element
            with its number, role, and box in screen points, a state_id, and the screen with the elements marked."""
            return await local.call("inspect_screen", {"goal": goal})

        @server.tool(output_schema=None)
        async def get_app_state(app: str = "") -> list[TextContent | ImageContent]:
            """Bring `app` to the front (an executable such as notepad.exe, or a browser's name such as
            Google Chrome) when given, then read the screen as inspect_screen does. A refused app is
            forbidden, and yuanji-computer-use does not ask to confirm it."""
            return await local.call("get_app_state", {"app": app})

        @server.tool(output_schema=None, annotations=ToolAnnotations(readOnlyHint=True))
        async def wait_for(
            window_title: str = "",
            app: str = "",
            text: str = "",
            role: str = "",
            timeout: float = _WAIT_FOR_TIMEOUT,
        ) -> list[TextContent | ImageContent]:
            """Wait until a window or a control appears, then read the screen as inspect_screen does.

            window_title is a case-insensitive substring of a visible window's title. app is an
            executable (notepad.exe) or a browser's name (Google Chrome). text matches a control's
            visible name or value; role optionally restricts it (button, field, or AXButton). With
            no condition, wait timeout seconds. Timeout defaults to 10 seconds and is capped at 60.
            While waiting, only windows and the accessibility tree are polled; OCR runs at most once
            if a text condition misses the tree. On timeout the same screen is returned with
            matched false, not an error. Cancelling the call stops the wait. No input is sent.
            """
            return await local.call(
                "wait_for",
                {"window_title": window_title, "app": app, "text": text, "role": role, "timeout": timeout},
            )

        @server.tool(output_schema=None)
        async def click(
            state_id: str = "",
            element: int | None = None,
            x: float | None = None,
            y: float | None = None,
            button: Literal["left", "right"] = "left",
            count: int = 1,
        ) -> list[TextContent | ImageContent]:
            """Click an element of the latest state (through the accessibility tree when it came from it),
            or the point x, y in screen points. count 2 double-clicks. A refused app is forbidden; there
            is no confirmation prompt."""
            args = {"state_id": state_id, "element": element, "x": x, "y": y, "button": button, "count": count}
            return await local.call("click", args)

        @server.tool(output_schema=None)
        async def type_text(text: str, state_id: str = "", element: int | None = None) -> list[TextContent | ImageContent]:
            """Type text where the focus is, after clicking `element` of the latest state when given.
            A refused app, including an IDE, is forbidden; yuanji-computer-use does not ask to confirm it."""
            return await local.call("type_text", {"text": text, "state_id": state_id, "element": element})

        @server.tool(output_schema=None)
        async def set_value(state_id: str, element: int, value: str) -> list[TextContent | ImageContent]:
            """Replace an accessibility element's value in one step, without keystrokes."""
            return await local.call("set_value", {"state_id": state_id, "element": element, "value": value})

        @server.tool(output_schema=None)
        async def press_key(key: str, command: bool = False) -> list[TextContent | ImageContent]:
            """Press one key: return, tab, escape, delete, backspace, space, up, down, left, right, pageup,
            pagedown, home, end, start, f2, f5, a letter, or a digit. command holds Ctrl around it.
            A refused app is forbidden; there is no confirmation prompt."""
            return await local.call("press_key", {"key": key, "command": command})

        @server.tool(output_schema=None)
        async def scroll(lines: int, state_id: str = "", element: int | None = None) -> list[TextContent | ImageContent]:
            """Scroll by lines (negative scrolls down) over `element` of the latest state, or over the window in front."""
            return await local.call("scroll", {"lines": lines, "state_id": state_id, "element": element})

        @server.tool(output_schema=None)
        async def activate(app: str) -> list[TextContent | ImageContent]:
            """Bring an app's window to the front. A refused app is forbidden; yuanji-computer-use does not ask to confirm it."""
            return await local.call("activate", {"app": app})

        @server.tool(output_schema=None, annotations=ToolAnnotations(readOnlyHint=True))
        async def frontmost_app() -> list[TextContent | ImageContent]:
            """The app in front and its process id."""
            return await local.call("frontmost_app", {})

        return server

    @staticmethod
    def serve() -> None:
        """Speak MCP on stdio. Nothing but protocol bytes goes to stdout."""
        Front.build_server().run(transport="stdio", show_banner=False)

    @staticmethod
    def _saved_names() -> set[str]:
        """The names with a value in yuanji-computer-use's .env. Never the values: an agent reads this output."""
        path = home.Home.env_file()
        if not path.is_file():
            return set()
        names = set()
        for raw in path.read_text(encoding="utf-8").splitlines():
            line = raw.strip()
            if line and not line.startswith("#") and "=" in line:
                name, value = line.split("=", 1)
                if value.strip().strip("'\""):
                    names.add(name.strip())
        return names

    @staticmethod
    def status() -> int:
        """This program's version and path, whether the bundled models are beside it, and which keys are saved."""
        home.Home.migrate_env()
        print(f"version: {Front.helper_version()}")
        print(f"command: {sys.executable}")
        print(f"home: {home.Home.root()}")
        models = Path(sys.executable).resolve().parent / "models"
        print(f"models: {'yes' if models.is_dir() else 'no'}")
        names = Front._saved_names()
        compatible = ("CLICKER_WRITER_BASE_URL", "CLICKER_WRITER_API_KEY", "CLICKER_WRITER_MODEL")
        if all(name in names for name in compatible):
            writer = "compatible"
        elif "OPENAI_API_KEY" in names:
            writer = "openai"
        else:
            writer = "no"
        print(f"TYPESAFE_API_KEY: {'yes' if 'TYPESAFE_API_KEY' in names else 'no'}")
        print(f"writer: {writer}")
        return 0
