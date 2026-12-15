"""`tg models configs create` and `edit`: configs that run your own engine image.

The routes aren't in the published API spec yet, so these call them directly
rather than through the SDK.
"""

from __future__ import annotations

import os
import re
import shlex
import asyncio
import tempfile
import subprocess
from typing import Any, Dict, List, Tuple, Optional, cast
from typing_extensions import Annotated

from cyclopts import Parameter, CycloptsError

from together import BadRequestError
from together._utils._json import openapi_dumps
from together.lib.cli.utils.config import CLIConfig, CLIConfigParameter
from together.lib.cli.utils._console import console
from together.lib.cli.components.loader import show_loading_status

DEFAULT_REGISTRY = "registry.together.ai"
MODE_PREFIX = "CUSTOM_ENGINE_MODE_"
MODES = ("worker_direct", "worker_behind_gateway")

_IMAGE_RE = re.compile(r"^(?P<registry>[^/@]+)/(?P<repository>[^@]+)@(?P<digest>sha256:[0-9a-f]{64})$")
_FIELDS = ("description", "custom_engine")
_ENGINE_FIELDS = ("mode", "worker")
_WORKER_FIELDS = ("gpu_type", "gpu_count", "image", "command", "args", "env", "memory", "max_running_requests")


class SpecError(ValueError):
    """The edited config can't be read."""


def _yaml() -> Any:
    try:
        import yaml
    except ImportError as e:
        raise CycloptsError("Editing a config needs PyYAML: pip install 'together[cli]'") from e
    return yaml


def _obj(value: object) -> Dict[str, Any]:
    return cast(Dict[str, Any], value) if isinstance(value, dict) else {}


def _seq(value: object) -> List[Any]:
    return cast(List[Any], value) if isinstance(value, list) else []


def _strings(value: object, field: str) -> List[str]:
    if value is None:
        return []
    if isinstance(value, str):
        return shlex.split(value)
    if isinstance(value, list):
        return [str(v) for v in cast(List[object], value)]
    raise SpecError(f"{field}: expected a list of strings or one command line")


def _section(value: object, field: str, fields: Tuple[str, ...]) -> Dict[str, Any]:
    if value is None:
        value = {}
    if not isinstance(value, dict):
        raise SpecError(f"{field}: expected `field: value` lines" if field else "expected `field: value` lines")
    section = cast(Dict[str, Any], value)
    unknown = sorted(set(section) - set(fields))
    if unknown:
        where = f"{field}: " if field else ""
        raise SpecError(f"{where}unknown field(s): {', '.join(unknown)}; the fields are {', '.join(fields)}")
    return section


def _whole(value: object, field: str) -> Optional[int]:
    if value is not None and (isinstance(value, bool) or not isinstance(value, int)):
        raise SpecError(f"{field}: expected a whole number")
    return value


def parse_spec(text: str) -> Dict[str, Any]:
    """Read the editor's YAML into the API's description and customEngine fields."""
    yaml = _yaml()
    try:
        doc = yaml.safe_load(text)
    except yaml.YAMLError as e:
        raise SpecError(f"not valid YAML: {e}") from e
    spec = _section(doc, "", _FIELDS)
    engine = _section(spec.get("custom_engine"), "custom_engine", _ENGINE_FIELDS)
    worker = _section(engine.get("worker"), "custom_engine.worker", _WORKER_FIELDS)

    mode = str(engine.get("mode") or "")
    if mode not in MODES:
        raise SpecError(f"custom_engine.mode: expected one of {', '.join(MODES)}")
    image = str(worker.get("image") or "")
    m = _IMAGE_RE.match(image)
    if not m:
        raise SpecError(
            "custom_engine.worker.image: expected registry/repository@sha256:<64 hex>, e.g. "
            + f"{DEFAULT_REGISTRY}/<project>/<name>@sha256:..."
        )
    if worker.get("env") is not None and not isinstance(worker.get("env"), dict):
        raise SpecError("custom_engine.worker.env: expected `NAME: value` lines")
    mrr = _whole(worker.get("max_running_requests"), "custom_engine.worker.max_running_requests")
    gpus = _whole(worker.get("gpu_count"), "custom_engine.worker.gpu_count")

    out_worker: Dict[str, Any] = {
        "gpuType": str(worker.get("gpu_type") or ""),
        "gpuCount": gpus or 0,
        "image": m.groupdict(),
        "command": _strings(worker.get("command"), "custom_engine.worker.command"),
        "args": _strings(worker.get("args"), "custom_engine.worker.args"),
        "env": {str(k): "" if v is None else str(v) for k, v in _obj(worker.get("env")).items()},
    }
    if memory := worker.get("memory"):
        out_worker["memory"] = str(memory)
    if mrr is not None:
        out_worker["maxRunningRequests"] = mrr
    return {
        "description": str(spec.get("description") or ""),
        "customEngine": {"mode": MODE_PREFIX + mode.upper(), "worker": out_worker},
    }


def spec_from_config(cfg: Dict[str, Any]) -> Dict[str, Any]:
    """The editable fields of a custom-engine config as the API returns it."""
    engine = _obj(cfg.get("customEngine"))
    worker = _obj(engine.get("worker"))
    image = _obj(worker.get("image"))
    out_worker: Dict[str, Any] = {
        "gpu_type": worker.get("gpuType") or "",
        "gpu_count": worker.get("gpuCount") or 0,
        "image": f"{image.get('registry', '')}/{image.get('repository', '')}@{image.get('digest', '')}",
        "command": [str(w) for w in _seq(worker.get("command"))],
        "args": [str(w) for w in _seq(worker.get("args"))],
        "env": {str(k): str(v) for k, v in _obj(worker.get("env")).items()},
    }
    if worker.get("memory"):
        out_worker["memory"] = worker["memory"]
    if worker.get("maxRunningRequests") is not None:
        out_worker["max_running_requests"] = worker["maxRunningRequests"]
    mode = str(engine.get("mode") or "")
    return {
        "description": cfg.get("description") or "",
        "custom_engine": {"mode": mode.removeprefix(MODE_PREFIX).lower(), "worker": out_worker},
    }


def load_request(text: str) -> Dict[str, Any]:
    """Read the YAML as the CreateCustomEngineConfig request body, field for field."""
    yaml = _yaml()
    try:
        doc = yaml.safe_load(text)
    except yaml.YAMLError as e:
        raise SpecError(f"not valid YAML: {e}") from e
    if not isinstance(doc, dict):
        raise SpecError("expected `field: value` lines")
    return cast(Dict[str, Any], doc)


def template_request(project: str) -> Dict[str, Any]:
    return {
        "model": f"projects/{project}/models/<model_id>",
        "description": "",
        "custom_engine": {
            "mode": "CUSTOM_ENGINE_MODE_WORKER_DIRECT",
            "worker": {
                "gpu_type": "h100-80gb",
                "gpu_count": 1,
                "image": {"registry": DEFAULT_REGISTRY, "repository": f"{project}/<name>", "digest": "sha256:<digest>"},
                "command": [],
                "args": [],
                "env": {},
                "max_running_requests": 32,
            },
        },
    }


def render_spec(header: List[str], spec: Dict[str, Any]) -> str:
    yaml = _yaml()
    body: str = yaml.safe_dump(spec, sort_keys=False, default_flow_style=False)
    return "\n".join(["# " + h if h else "#" for h in header]) + "\n\n" + body


_HELP = [
    "",
    "custom_engine:",
    "  mode                worker_direct (worker_behind_gateway isn't available yet)",
    "  worker:",
    "    gpu_type, gpu_count   the GPUs each replica runs on, e.g. h100-80gb and 1, 2, 4 or 8",
    "    image                 registry/repository@sha256:..., in your project's path in the Together registry",
    "    command, args         what the container runs; empty command keeps the image's ENTRYPOINT",
    "    env                   extra environment; TOGETHER_* names are the platform's",
    "    memory                optional memory request and limit, e.g. 64Gi",
    "    max_running_requests  requests the engine serves at once (also TOGETHER_MAX_RUNNING_REQUESTS)",
    "",
    "The engine serves the OpenAI routes and GET /health on TOGETHER_HTTP_PORT (8990),",
    "with the model's weights at TOGETHER_MODEL_PATH (/data/model).",
    "Save unchanged, or quit without saving, to cancel.",
]


_CREATE_HELP = [
    "",
    "The fields of the CreateCustomEngineConfig request:",
    "model                 projects/{project}/models/{model_id}, the model whose weights the engine serves",
    "custom_engine:",
    "  mode                CUSTOM_ENGINE_MODE_WORKER_DIRECT (WORKER_BEHIND_GATEWAY isn't available yet)",
    "  worker:",
    "    gpu_type, gpu_count   the GPUs each replica runs on, e.g. h100-80gb and 1, 2, 4 or 8",
    "    image                 registry, repository and digest (sha256:...), in your project's path in the Together registry",
    "    command, args         what the container runs; empty command keeps the image's ENTRYPOINT",
    "    env                   extra environment; TOGETHER_* names are the platform's",
    "    memory                optional memory request and limit, e.g. 64Gi",
    "    max_running_requests  requests the engine serves at once (also TOGETHER_MAX_RUNNING_REQUESTS)",
    "",
    "The engine serves the OpenAI routes and GET /health on TOGETHER_HTTP_PORT (8990),",
    "with the model's weights at TOGETHER_MODEL_PATH (/data/model).",
    "Save unchanged, or quit without saving, to cancel.",
]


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


def with_error(edited: str, error: str) -> str:
    """The text as last edited, headed by error in place of any earlier one."""
    lines = edited.splitlines()
    if lines and lines[0].startswith("# ERROR: "):
        while lines and lines[0].startswith("# ERROR: "):
            lines.pop(0)
        if lines and lines[0] == "#":
            lines.pop(0)
    return "\n".join(["# ERROR: " + e for e in error.splitlines()] + ["#"] + lines) + "\n"


def _error_message(e: BadRequestError) -> str:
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


def _project(config: CLIConfig) -> str:
    return config.project_id or config.client._get_project_id_path_param()  # pyright: ignore[reportPrivateUsage]


async def _edit_loop(text: str, send: Any, parse: Any = parse_spec) -> Optional[Dict[str, Any]]:
    """Open the editor until the server takes the config; None when cancelled."""
    while True:
        edited = await asyncio.to_thread(run_editor, text)
        if edited == text:
            return None
        try:
            return cast(Dict[str, Any], await send(parse(edited)))
        except (SpecError, BadRequestError) as e:
            text = with_error(edited, _error_message(e) if isinstance(e, BadRequestError) else str(e))


def _report(config: CLIConfig, created: Dict[str, Any], new_id: str, what: str) -> None:
    if config.json:
        console.print_json(openapi_dumps(created).decode("utf-8"))
        return
    console.print(f"Created [primary]{new_id}[/primary], {what}.")
    console.print(
        f"Deploy it by passing [primary]--config {new_id}[/primary] to [primary]tg endpoints deploy[/primary]."
    )


async def create(
    *,
    file: Annotated[
        Optional[str],
        Parameter(
            name=["--file", "-f"],
            help="Read the CreateCustomEngineConfig request from this YAML file instead of opening an editor",
        ),
    ] = None,
    config: CLIConfigParameter,
) -> None:
    """Create a config that runs your own engine image."""
    project = _project(config)

    async def send(body: Dict[str, Any]) -> object:
        return await show_loading_status(
            "Creating config...",
            config.client.post(f"/v2/projects/{project}/configs", body=body, cast_to=object),
        )

    if file:
        with open(file) as f:
            text = f.read()
        try:
            created = cast(Dict[str, Any], await send(load_request(text)))
        except SpecError as e:
            raise CycloptsError(f"{file}: {e}") from e
    else:
        if config.non_interactive:
            raise CycloptsError("Creating a config opens an editor; pass --file in non-interactive mode.")
        header = ["A config running your own engine."] + _CREATE_HELP
        result = await _edit_loop(render_spec(header, template_request(project)), send, load_request)
        if result is None:
            console.print("No change; no config created.")
            return
        created = result
    _report(config, created, str(created.get("revisionId", "")), "a new config in your project")


async def edit(
    id: Annotated[str, Parameter(help="Config revision ID (cr_...) of your custom-engine config")],
    *,
    file: Annotated[
        Optional[str],
        Parameter(name=["--file", "-f"], help="Read the new config from this YAML file instead of opening an editor"),
    ] = None,
    config: CLIConfigParameter,
) -> None:
    """Add a revision to a config that runs your own engine image."""
    project = _project(config)
    base = cast(
        Dict[str, Any],
        await show_loading_status(
            "Loading model config...",
            config.client.get(f"/v2/projects/{project}/configs/{id}", cast_to=object),
        ),
    )
    if not base.get("customEngine"):
        raise CycloptsError(f"{id} doesn't run a custom engine; only custom-engine configs can be edited here.")

    async def send(body: Dict[str, Any]) -> object:
        return await show_loading_status(
            "Saving config...",
            config.client.patch(f"/v2/projects/{project}/configs/{id}", body={**base, **body}, cast_to=object),
        )

    if file:
        with open(file) as f:
            text = f.read()
        try:
            created = cast(Dict[str, Any], await send(parse_spec(text)))
        except SpecError as e:
            raise CycloptsError(f"{file}: {e}") from e
    else:
        if config.non_interactive:
            raise CycloptsError("Editing a config opens an editor; pass --file in non-interactive mode.")
        header = [f"A new revision of {id}'s config. The reference model can't change."] + _HELP
        result = await _edit_loop(render_spec(header, spec_from_config(base)), send)
        if result is None:
            console.print("No change; no config saved.")
            return
        created = result
    _report(config, created, str(created.get("id", "")), f"a new revision of {id}'s config")
