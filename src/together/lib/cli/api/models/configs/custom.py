"""`tg models configs create` and `edit`: configs that run your own engine image.

Both take the API's own body as YAML, field for field: create the
CreateCustomEngineConfig request, edit the ModelConfig that GetProjectConfig
returns. The routes aren't in the published API spec yet, so these call them
directly rather than through the SDK.
"""

from __future__ import annotations

import os
import shlex
import asyncio
import tempfile
import subprocess
from typing import Any, Dict, List, Optional, cast
from typing_extensions import Annotated

from cyclopts import Parameter, CycloptsError

from together import BadRequestError
from together._utils._json import openapi_dumps
from together.lib.cli.utils.config import CLIConfig, CLIConfigParameter
from together.lib.cli.utils._console import console
from together.lib.cli.components.loader import show_loading_status


class SpecError(ValueError):
    """The edited YAML can't be read."""


def _yaml() -> Any:
    try:
        import yaml
    except ImportError as e:
        raise CycloptsError("Editing a config needs PyYAML: pip install 'together[cli]'") from e
    return yaml


def load_body(text: str) -> Dict[str, Any]:
    """Read the YAML as the request body, field for field."""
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
                "image": {"repository": f"{project.lower()}/<name>", "digest": "sha256:<digest>"},
                "command": [],
                "args": [],
                "env": {},
                "memory": "64Gi",
                "max_running_requests": 32,
                "lifecycle": {
                    "startup_timeout_seconds": 20000,
                    "readiness": {"http_path": "/health", "failure_threshold_seconds": 60},
                    "liveness": {"http_path": "/health", "failure_threshold_seconds": 200},
                    "termination_grace_period_seconds": 300,
                },
            },
        },
    }


def render_body(header: List[str], body: Dict[str, Any]) -> str:
    yaml = _yaml()
    text: str = yaml.safe_dump(body, sort_keys=False, default_flow_style=False)
    return "\n".join(["# " + h if h else "#" for h in header]) + "\n\n" + text


_ENGINE_HELP = [
    "  mode                CUSTOM_ENGINE_MODE_WORKER_DIRECT (WORKER_BEHIND_GATEWAY isn't available yet)",
    "  worker:",
    "    gpu_type, gpu_count   the GPUs each replica runs on, e.g. h100-80gb and 1, 2, 4 or 8",
    "    image                 repository and digest (sha256:...), in your project's lowercase path in the Together registry;",
    "                          an optional tag is only a label for people: the image is pulled by digest",
    "    command, args         what the container runs; empty command keeps the image's ENTRYPOINT",
    "    env                   extra environment; TOGETHER_* names are the platform's",
    "    memory                memory request and limit, e.g. 64Gi (required)",
    "    max_running_requests  requests the engine serves at once (also TOGETHER_MAX_RUNNING_REQUESTS)",
    "    run_as_user           optional UID the container runs as; it must exist in the image and can't be 0",
    "    lifecycle:            each field is optional; the template shows the defaults",
    "      startup_timeout_seconds  60-20000: how long the engine may take to pass readiness after it starts",
    "      readiness                failing it takes the replica out of traffic; startup asks the same check",
    "      liveness                 failing it restarts the replica",
    "        http_path              GET this path; 200-399 passes (readiness must use http_path)",
    "        grpc: true             or a grpc.health.v1 Check of the whole server",
    "        grpc_service           or a grpc.health.v1 Check of this service, e.g. inference.Engine",
    "        failure_threshold_seconds  10-3600: how long the check may keep failing",
    "      termination_grace_period_seconds  30-3600: time to stop, from 10 s before SIGTERM (also TOGETHER_TERMINATION_GRACE_SECONDS)",
    "    metrics:              optional; Prometheus scrapes the engine only when set",
    "      port                1024-65535, not 8991; default 8990 (also TOGETHER_METRICS_PORT)",
    "      path                default /metrics",
    "      enabled             default true; false stops the scrape and keeps port and path",
    "",
    "The engine serves the OpenAI routes and its health checks on TOGETHER_HTTP_PORT (8990),",
    "with the model's weights at TOGETHER_MODEL_PATH (/data/model). Each check runs every",
    "10 s and must answer within 10 s. Exec the server rather than wrapping it in a shell,",
    "so it receives SIGTERM. On stop the platform runs the image's sleep for 10 s while the",
    "router stops sending requests, then sends SIGTERM.",
    "Save unchanged, or quit without saving, to cancel.",
]

_CREATE_HELP = [
    "",
    "The fields of the CreateCustomEngineConfig request:",
    "model                 projects/{project}/models/{model_id}, the model whose weights the engine serves",
    "description           a note shown with the config",
    "custom_engine:",
    *_ENGINE_HELP,
]

_EDIT_HELP = [
    "",
    "The config as GetProjectConfig returns it. Edit description and customEngine;",
    "the server sets the other fields, referenceModel can't change, and a field you",
    "remove goes back to its default.",
    "customEngine:",
    *_ENGINE_HELP,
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


async def _edit_loop(text: str, send: Any) -> Optional[Dict[str, Any]]:
    """Open the editor until the server takes the body; None when cancelled."""
    while True:
        edited = await asyncio.to_thread(run_editor, text)
        if edited == text:
            return None
        try:
            return cast(Dict[str, Any], await send(load_body(edited)))
        except (SpecError, BadRequestError) as e:
            text = with_error(edited, _error_message(e) if isinstance(e, BadRequestError) else str(e))


async def _send_file(file: str, send: Any) -> Dict[str, Any]:
    with open(file) as f:
        text = f.read()
    try:
        return cast(Dict[str, Any], await send(load_body(text)))
    except SpecError as e:
        raise CycloptsError(f"{file}: {e}") from e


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
        created = await _send_file(file, send)
    else:
        if config.non_interactive:
            raise CycloptsError("Creating a config opens an editor; pass --file in non-interactive mode.")
        header = ["A config running your own engine."] + _CREATE_HELP
        result = await _edit_loop(render_body(header, template_request(project)), send)
        if result is None:
            console.print("No change; no config created.")
            return
        created = result
    _report(config, created, str(created.get("id", "")), "a new config in your project")


async def edit(
    id: Annotated[str, Parameter(help="Config revision ID (cr_...) of your custom-engine config")],
    *,
    file: Annotated[
        Optional[str],
        Parameter(
            name=["--file", "-f"],
            help="Read the whole edited config (a ModelConfig) from this YAML file instead of opening an editor",
        ),
    ] = None,
    config: CLIConfigParameter,
) -> None:
    """Add a revision to a config that runs your own engine image."""
    project = _project(config)

    async def send(body: Dict[str, Any]) -> object:
        return await show_loading_status(
            "Saving config...",
            config.client.patch(f"/v2/projects/{project}/configs/{id}", body=body, cast_to=object),
        )

    if file:
        created = await _send_file(file, send)
    else:
        if config.non_interactive:
            raise CycloptsError("Editing a config opens an editor; pass --file in non-interactive mode.")
        base = cast(
            Dict[str, Any],
            await show_loading_status(
                "Loading model config...",
                config.client.get(f"/v2/projects/{project}/configs/{id}", cast_to=object),
            ),
        )
        if not base.get("customEngine"):
            raise CycloptsError(f"{id} doesn't run a custom engine; only custom-engine configs can be edited here.")
        header = [f"A new revision of {id}'s config."] + _EDIT_HELP
        result = await _edit_loop(render_body(header, base), send)
        if result is None:
            console.print("No change; no config saved.")
            return
        created = result
    _report(config, created, str(created.get("id", "")), f"a new revision of {id}'s config")
