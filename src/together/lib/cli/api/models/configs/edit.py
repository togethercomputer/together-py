"""`tg models configs edit`: make a config with engine parameters set on a certified one.

The route isn't in the published API spec yet, so this calls it directly rather
than through the SDK.
"""

from __future__ import annotations

import os
import re
import shlex
import asyncio
import tempfile
import subprocess
from typing import Any, Dict, List, Tuple, Optional, Sequence, cast
from typing_extensions import Annotated

from cyclopts import Parameter, CycloptsError

from together import BadRequestError
from together._utils._json import openapi_dumps
from together.lib.cli.utils.config import CLIConfig, CLIConfigParameter
from together.lib.cli.utils._console import console
from together.lib.cli.components.loader import show_loading_status

README_URL = "https://github.com/togethercomputer/together-py/blob/main/src/together/lib/cli/api/models/configs/ENGINE_PARAMETERS.md"

ENGINES: Tuple[str, ...] = ("sglang", "vllm", "smg")
_ENGINE_TYPE = {e: f"PARAMETER_ENGINE_TYPE_{e.upper()}" for e in ENGINES}
_ENGINE_WORD = {v: k for k, v in _ENGINE_TYPE.items()}

# One parameter: (engine, name) -> value; a boolean turned on has value "".
Params = Dict[Tuple[str, str], str]

_SECTION_RE = re.compile(r"^([A-Za-z0-9_]+)\s*:\s*(\{\s*\})?\s*$")
_ENTRY_RE = re.compile(r"^\s+([A-Za-z0-9_.\-]+)\s*:\s*(.*?)\s*$")


class ParamsError(ValueError):
    """The edited parameters can't be read."""


def params_from_api(items: Optional[Sequence[Dict[str, Any]]]) -> Params:
    out: Params = {}
    for item in items or []:
        engine = _ENGINE_WORD.get(str(item.get("engineType", "")))
        if engine is None:
            continue
        out[(engine, str(item.get("name", "")))] = str(item.get("value", "") or "")
    return out


def params_to_api(params: Params) -> List[Dict[str, str]]:
    return [
        {"engineType": _ENGINE_TYPE[engine], "name": name, "value": value}
        for (engine, name), value in sorted(params.items(), key=lambda kv: (ENGINES.index(kv[0][0]), kv[0][1]))
    ]


def _parse_value(engine: str, name: str, raw: str) -> str:
    value = raw
    if " #" in value:
        value = value.split(" #", 1)[0].rstrip()
    if len(value) >= 2 and value[0] == value[-1] and value[0] in "'\"":
        return value[1:-1]
    if value.lower() in ("true", "yes", "on"):
        return ""
    if value.lower() in ("false", "no", "off"):
        raise ParamsError(
            f"{engine}.{name}: turning a boolean off isn't supported; remove the line to leave the base config's setting"
        )
    if value == "":
        raise ParamsError(f"{engine}.{name}: no value; write `true` to turn a boolean on")
    return value


def parse_params(text: str) -> Params:
    """Read the editor's YAML: a section per engine, a `name: value` line per parameter."""
    out: Params = {}
    engine: Optional[str] = None
    for lineno, line in enumerate(text.splitlines(), start=1):
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        if not line[0].isspace():
            m = _SECTION_RE.match(line)
            if not m:
                raise ParamsError(
                    f"line {lineno}: expected an engine section (sglang:, vllm: or smg:), got {stripped!r}"
                )
            engine = m.group(1)
            if engine not in ENGINES:
                raise ParamsError(f"line {lineno}: unknown engine {engine!r}; use sglang, vllm or smg")
            continue
        m = _ENTRY_RE.match(line)
        if not m:
            raise ParamsError(f"line {lineno}: expected `name: value`, got {stripped!r}")
        if engine is None:
            raise ParamsError(f"line {lineno}: {m.group(1)!r} is outside an engine section")
        name = m.group(1)
        if (engine, name) in out:
            raise ParamsError(f"line {lineno}: {engine}.{name} is set more than once")
        out[(engine, name)] = _parse_value(engine, name, m.group(2))
    return out


def parse_set(assignments: Sequence[str], base: Params) -> Params:
    """Apply `--set engine.name=value` assignments on top of base."""
    out = dict(base)
    for a in assignments:
        key, sep, raw = a.partition("=")
        engine, dot, name = key.strip().partition(".")
        if not dot or not name:
            raise ParamsError(f"--set {a!r}: expected engine.name=value, e.g. sglang.mem_fraction_static=0.9")
        if engine not in ENGINES:
            raise ParamsError(f"--set {a!r}: unknown engine {engine!r}; use sglang, vllm or smg")
        # A bare engine.name, or one with an empty value, turns a boolean on.
        out[(engine, name)] = _parse_value(engine, name, raw.strip() if sep and raw.strip() else "true")
    return out


def render_params(config_id: str, base_config: Optional[str], params: Params) -> str:
    lines: List[str] = []
    derived = f", derived from certified config {base_config}" if base_config else ""
    lines += [
        f"# Engine parameters for a new config based on {config_id}{derived}.",
        "# One section per engine, one `name: value` line per parameter; `true` turns a boolean on.",
        "# The parameters here are the whole set: anything you remove goes back to the certified config's value.",
        f"# Parameters you can set: {README_URL}",
        "# Save unchanged, or quit without saving, to cancel.",
        "",
    ]
    for engine in ENGINES:
        entries = sorted((name, value) for (e, name), value in params.items() if e == engine)
        lines.append(f"{engine}:")
        for name, value in entries:
            lines.append(f"  {name}: {'true' if value == '' else value}")
        lines.append("")
    return "\n".join(lines)


def _editor_command() -> List[str]:
    editor = os.environ.get("VISUAL") or os.environ.get("EDITOR") or "vi"
    return shlex.split(editor)


def run_editor(text: str) -> str:
    fd, path = tempfile.mkstemp(prefix="tg-config-", suffix=".yaml", text=True)
    try:
        with os.fdopen(fd, "w") as f:
            f.write(text)
        result = subprocess.run([*_editor_command(), path], check=False)
        if result.returncode != 0:
            raise CycloptsError(f"Editor exited with status {result.returncode}; nothing was changed.")
        with open(path) as f:
            return f.read()
    finally:
        os.unlink(path)


def _project(config: CLIConfig) -> str:
    return config.project_id or config.client._get_project_id_path_param()  # pyright: ignore[reportPrivateUsage]


def _error_message(e: BadRequestError) -> str:
    """The server's reason for refusing a request, without the status prefix."""
    raw: object = e.body
    body = cast(Dict[str, Any], raw) if isinstance(raw, dict) else {}
    err = body.get("error")
    for msg in (
        body.get("message"),
        body.get("detail"),
        cast(Dict[str, Any], err).get("message") if isinstance(err, dict) else None,
    ):
        if isinstance(msg, str):
            return msg
    return e.message


async def edit(
    id: Annotated[str, Parameter(help="Config revision ID (cr_...) to base the new config on")],
    *,
    set: Annotated[
        Optional[List[str]],
        Parameter(
            name="--set",
            help="Set a parameter without opening an editor, as engine.name=value (repeatable); "
            "the config's other parameters are kept",
        ),
    ] = None,
    config: CLIConfigParameter,
) -> None:
    """Create a config with engine parameters set on a certified one."""
    project = _project(config)
    base = cast(
        Dict[str, Any],
        await show_loading_status(
            "Loading model config...",
            config.client.get(f"/v2/projects/{project}/configs/{id}", cast_to=object),
        ),
    )
    current = params_from_api(base.get("engineParameters"))
    base_config = base.get("baseConfig") or None

    async def create(params: Params) -> Dict[str, Any]:
        return cast(
            Dict[str, Any],
            await show_loading_status(
                "Creating config...",
                config.client.post(
                    f"/v2/projects/{project}/configs",
                    body={"baseConfig": id, "engineParameters": params_to_api(params)},
                    cast_to=object,
                ),
            ),
        )

    if set:
        try:
            params = parse_set(set, current)
        except ParamsError as e:
            raise CycloptsError(str(e)) from e
        if params == current:
            console.print("No change; no config created.")
            return
        created = await create(params)
    else:
        if config.non_interactive:
            raise CycloptsError("Editing opens an editor; pass --set engine.name=value in non-interactive mode.")
        text = render_params(id, base_config, current)
        while True:
            edited = await asyncio.to_thread(run_editor, text)
            if edited == text:
                console.print("No change; no config created.")
                return
            try:
                params = parse_params(edited)
                if params == current:
                    console.print("No change; no config created.")
                    return
                created = await create(params)
                break
            except (ParamsError, BadRequestError) as e:
                msg = _error_message(e) if isinstance(e, BadRequestError) else str(e)
                text = with_error(edited, msg)

    if config.json:
        console.print_json(openapi_dumps(created).decode("utf-8"))
        return
    new_id = created.get("id", "")
    if created.get("projectId") == base.get("projectId"):
        console.print(f"Created [primary]{new_id}[/primary], a new revision of {id}'s config.")
    else:
        console.print(f"Created [primary]{new_id}[/primary], a new config in your project based on {id}.")
    console.print(
        f"Deploy it by passing [primary]--config {new_id}[/primary] to [primary]tg endpoints deploy[/primary]."
    )


def with_error(edited: str, error: str) -> str:
    """The text as last edited, headed by error in place of any earlier one."""
    lines = edited.splitlines()
    if lines and lines[0].startswith("# ERROR: "):
        while lines and lines[0].startswith("# ERROR: "):
            lines.pop(0)
        if lines and lines[0] == "#":
            lines.pop(0)
    return "\n".join(["# ERROR: " + e for e in error.splitlines()] + ["#"] + lines) + "\n"
