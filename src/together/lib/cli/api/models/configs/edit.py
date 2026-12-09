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


def _parse_value(engine: str, name: str, value: str) -> str:
    if value.lower() in ("true", "yes", "on"):
        return ""
    if value.lower() in ("false", "no", "off"):
        raise ParamsError(
            f"{engine}.{name}: turning a boolean off isn't supported; remove the line to leave the base config's setting"
        )
    if value == "":
        raise ParamsError(f"{engine}.{name}: no value; write `true` to turn a boolean on")
    return value


def _yaml() -> Any:
    try:
        import yaml
    except ImportError as e:
        raise CycloptsError("Editing engine parameters needs PyYAML: pip install 'together[cli]'") from e
    return yaml


def _value_text(text: str, node: Any) -> Optional[str]:
    """A parameter's value as the user wrote it: a scalar's text, or a flow
    collection's source, so a JSON object can be written without quotes."""
    yaml = _yaml()
    if isinstance(node, yaml.ScalarNode):
        return cast(str, node.value)
    if getattr(node, "flow_style", False):
        return re.sub(r"\s*\n\s*", " ", text[node.start_mark.index : node.end_mark.index])
    return None


def _pairs(node: Any, where: str) -> List[Tuple[str, Any]]:
    """A mapping node's (key, value node) pairs, refusing a key written twice."""
    yaml = _yaml()
    if not isinstance(node, yaml.MappingNode):
        raise ParamsError(where)
    out: List[Tuple[str, Any]] = []
    for key_node, value_node in node.value:
        key = str(getattr(key_node, "value", ""))
        if any(k == key for k, _ in out):
            raise ParamsError(f"line {key_node.start_mark.line + 1}: {key} is set more than once")
        out.append((key, value_node))
    return out


def parse_params(text: str) -> Params:
    """Read the editor's YAML: a section per engine, a `name: value` line per parameter.

    Values stay the text the user wrote, so 0.90 isn't read back as 0.9."""
    yaml = _yaml()
    try:
        doc = yaml.compose(text, Loader=yaml.BaseLoader)
    except yaml.YAMLError as e:
        raise ParamsError(f"not valid YAML: {e}") from e
    if doc is None or (isinstance(doc, yaml.ScalarNode) and doc.value == ""):
        return {}
    out: Params = {}
    for engine, section in _pairs(doc, "expected an engine section (sglang:, vllm: or smg:)"):
        if engine not in ENGINES:
            raise ParamsError(f"unknown engine {engine!r}; use sglang, vllm or smg")
        if isinstance(section, yaml.ScalarNode) and section.value == "":
            continue
        for name, value_node in _pairs(section, f"{engine}: expected `name: value` lines under it"):
            value = _value_text(text, value_node)
            if value is None:
                raise ParamsError(f"{engine}.{name}: expected a single value; write a JSON object on one line")
            out[(engine, name)] = _parse_value(engine, name, value)
    return out


def _yaml_value(engine: str, name: str, value: str) -> str:
    """value as the editor writes it: as is when it reads back unchanged, else single-quoted."""
    try:
        if parse_params(f"{engine}:\n  {name}: {value}\n") == {(engine, name): value}:
            return value
    except ParamsError:
        pass
    return "'" + value.replace("'", "''") + "'"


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


def command_lines(commands: Optional[Sequence[Dict[str, Any]]]) -> List[str]:
    """Each engine container's command line, one line per run of plain words
    and a script's lines indented under its word."""
    out: List[str] = []
    for c in commands or []:
        out.append(f"{c.get('component') or 'engine'}:")
        raw = cast(List[object], [*(c.get("command") or []), *(c.get("args") or [])])
        words = [str(w) for w in raw]
        run: List[str] = []
        for w in words:
            if "\n" in w:
                if run:
                    out.append("  " + " ".join(run))
                    run = []
                out += ["    " + line for line in w.rstrip("\n").splitlines()]
            else:
                run.append(w)
        if run:
            out.append("  " + " ".join(run))
    return out


def render_params(
    config_id: str,
    base_config: Optional[str],
    params: Params,
    commands: Optional[Sequence[Dict[str, Any]]] = None,
) -> str:
    lines: List[str] = []
    derived = f", derived from certified config {base_config}" if base_config else ""
    lines += [
        f"# Engine parameters for a new config based on {config_id}{derived}.",
        "# One section per engine (sglang:, vllm: or smg:), one indented `name: value` line per",
        "# parameter; `true` turns a boolean on.",
        "# The parameters here are the whole set: anything you remove goes back to the certified config's value.",
        f"# Parameters you can set: {README_URL}",
        "# Save unchanged, or quit without saving, to cancel.",
    ]
    current = command_lines(commands)
    if current:
        lines += ["#", "# The engine runs this now ($(...) values are filled in at deploy time):"]
        lines += ["#   " + line for line in current]
    lines.append("")
    for engine in ENGINES:
        entries = sorted((name, value) for (e, name), value in params.items() if e == engine)
        if not entries:
            continue
        lines.append(f"{engine}:")
        for name, value in entries:
            lines.append(f"  {name}: {'true' if value == '' else _yaml_value(engine, name, value)}")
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
        text = render_params(id, base_config, current, base.get("engineCommands"))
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
    # Re-editing a derived config adds a revision to it; deriving from a
    # certified config always makes a new one.
    if base_config and created.get("projectId") == base.get("projectId"):
        console.print(f"Created [primary]{new_id}[/primary], a new revision of {id}'s config.")
    else:
        console.print(f"Created [primary]{new_id}[/primary], a new config in your project based on {id}.")
    rendered = command_lines(created.get("engineCommands"))
    if rendered:
        console.print("The engine will run:")
        console.print("\n".join("  " + line for line in rendered), markup=False, highlight=False)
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
