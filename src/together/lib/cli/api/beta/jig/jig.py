#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.11"
# dependencies = ["together @ git+https://github.com/togethercomputer/together-py@next"]
# ///
"""Main jig CLI commands (deploy, build, push, etc.)"""

from __future__ import annotations

import os
import re
import sys
import json
import time
import shlex
import types
import shutil
import typing
import asyncio
import tempfile
import posixpath
import subprocess
import concurrent.futures
from typing import TYPE_CHECKING, Any, Union, Literal, Callable, Optional, Annotated
from pathlib import Path, PurePosixPath
from datetime import datetime as dt, timezone, timedelta
from functools import cached_property
from itertools import groupby
from dataclasses import field, asdict, dataclass, is_dataclass

import httpx
from cyclopts import Parameter

from together import Together, AsyncTogether
from together._types import Omit, omit
from together._exceptions import APIError, NotFoundError, AuthenticationError
from together._utils._json import openapi_dumps
from together.lib.cli.utils._exit import CliDiagnosticExit
from together.lib.cli.utils._debug import is_enabled
from together.lib.cli.utils.config import CLI_REQUEST_HEADERS, CLIConfig, CLIConfigParameter
from together.types.beta.deployment import Deployment
from together.types.beta.jig.volume import Volume
from together.lib.cli.utils._console import console
from together.resources.beta.jig.jig import JigResource
from together.lib.cli.components.list import ListTable
from together.lib.cli.utils._json_mode import (
    emit_json,
    is_json_mode,
    json_was_emitted,
    exit_with_message,
    suppress_human_output,
)
from together.lib.cli.api.beta.jig._uploader import Uploader, local_files
from together.lib.cli.utils._mock_pagination import AfterParameter, mock_pagination

if TYPE_CHECKING or sys.version_info < (3, 11):
    import tomli as tomllib
else:
    import tomllib

# managed dockerfile marker - if this is the first line, jig will regenerate the file
DOCKERFILE_MANAGED_MARKER = "# MANAGED BY JIG - Remove this line to prevent jig from overwriting this file"
VERSION_BUILD_ARG = "JIG_VERSION"
DEFAULT_VERSION = "0.0.0-dev"

# check for --debug flag
DEBUG = is_enabled()

WARMUP_ENV_NAME = os.getenv("WARMUP_ENV_NAME", "TORCHINDUCTOR_CACHE_DIR")
WARMUP_DEST = os.getenv("WARMUP_DEST", "torch_cache")
BUILDX_OUTPUT_OPTS = "compression=zstd,compression-level=3,force-compression=true,oci-mediatypes=true"

BUILDX_CACHE_KEEP_SIZE = "50GB"
BUILDX_CACHE_MIN_FREE_BYTES = 50 * 1024**3

# Server-side copies of the files a volume update keeps: how many run at once, and how long one may
# take (seconds; a large file can outlast the default request timeout)
_COPY_CONCURRENCY = 8
_COPY_TIMEOUT = 600

_TRACK_POLL_INTERVAL = 3
_TRACK_TIMEOUT = 600
_TRACK_READY_TIMEOUT = 120


class JigError(Exception):
    """Actionable runtime error"""


def _project_path(base: Path, path: str | Path) -> Path:
    """Resolve path against base, refusing any path (symlinks included) that lands outside base"""
    resolved = (base / path).resolve()
    if not resolved.is_relative_to(base.resolve()):
        raise JigError(f"{path} resolves outside the project directory {base}; refusing to use it")
    return resolved


# == Configuration ==


@dataclass
class ImageConfig:
    """Container image configuration from pyproject.toml"""

    python_version: str = "3.11"
    # microsoft/pyright#10277 default_factory requirement
    system_packages: list[str] = field(default_factory=list[str])
    environment: dict[str, str] = field(default_factory=dict[str, str])
    run: list[str] = field(default_factory=list[str])
    cmd: str = "python app.py"
    copy: list[str] = field(default_factory=list[str])
    auto_include_git: bool = False
    dockerfile_path: str = "Dockerfile"

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> ImageConfig:
        return cls(**{k: v for k, v in data.items() if k in cls.__annotations__})


@dataclass
class VolumeMount:
    """Volume mount configuration"""

    name: str
    mount_path: str
    version: Optional[int] = None  # None means not set in config; deploy still mounts version 0

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> VolumeMount:
        try:
            return cls(**{k: v for k, v in data.items() if k in cls.__annotations__})
        except Exception as e:
            raise e
            # TODO:
            # raise click.UsageError(f"Invalid volume mount {data}: {e}") from None


def _parse_model_ref(model: str) -> tuple[str, str | None]:
    """Split a ``ml_...[@rv_...]`` reference into (model_id, revision_id)."""
    model_id, _, revision_id = model.partition("@")
    if not model_id.startswith("ml_"):
        raise JigError(f"Invalid model reference {model!r}: expected a model id like ml_abc123, optionally @rv_...")
    if revision_id and not revision_id.startswith("rv_"):
        raise JigError(f"Invalid model reference {model!r}: revision must be a weights revision id like rv_abc123")
    return model_id, revision_id or None


_MAX_TTL_DAYS = 14


def _parse_ttl(ttl: str) -> int:
    """Parse a TTL in days like ``7d`` into seconds."""
    match = re.fullmatch(r"(\d+)d", ttl.strip().lower())
    if not match or not 1 <= int(match.group(1)) <= _MAX_TTL_DAYS:
        raise JigError(f"Invalid TTL {ttl!r}: use a number of days between 1d and {_MAX_TTL_DAYS}d, e.g. 7d")
    return int(match.group(1)) * 86400


def _coerce_timestamp(value: dt | str | None) -> dt | None:
    """Normalize an SDK datetime or an ISO-8601 string."""
    if isinstance(value, dt):
        return value
    if not isinstance(value, str) or not value:
        return None
    try:
        return dt.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None


def _format_timestamp(value: dt | str) -> str:
    parsed = _coerce_timestamp(value)
    if parsed is None:
        return str(value)
    return parsed.astimezone().strftime("%Y-%m-%d %H:%M:%S %Z")


# matches the server's grace period, during which owners are warned before a secret is deleted
_SECRET_EXPIRY_WARNING_WINDOW = timedelta(days=7)


def _warn_expiring_secrets(deployment: Deployment) -> None:
    """Warn about secrets the deployment references that are deleted within the warning window."""
    soon = dt.now(timezone.utc) + _SECRET_EXPIRY_WARNING_WINDOW
    for var in deployment.environment_variables or []:
        expires_at = _coerce_timestamp(var.value_from_secret_expires_at)
        if expires_at is None:
            continue
        if expires_at.tzinfo is None:
            expires_at = expires_at.replace(tzinfo=timezone.utc)
        if expires_at <= soon:
            console.print(
                f"\N{WARNING SIGN} Secret {var.name} used by this deployment will expire and be permanently "
                f"deleted at {_format_timestamp(expires_at)}. Renew it with: "
                f"'jig secrets set --name {var.name} --value <value> --ttl 14d'"
            )


@dataclass
class ModelMount:
    """Model mount configuration"""

    model: str
    mount_path: str

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> ModelMount:
        return cls(**{k: v for k, v in data.items() if k in cls.__annotations__})

    def to_api(self) -> dict[str, str]:
        model_id, revision_id = _parse_model_ref(self.model)
        body = {"model_id": model_id, "mount_path": self.mount_path}
        if revision_id:
            body["revision_id"] = revision_id
        return body


@dataclass
class DeployConfig:
    """Deployment configuration"""

    description: str = ""
    gpu_type: str = "h100-80gb"
    gpu_count: int = 1
    cpu: Union[int, float] = 1
    memory: Union[int, float] = 8
    storage: int = 100
    min_replicas: int = 1
    max_replicas: int = 1
    port: int = 8000
    environment_variables: dict[str, str] = field(default_factory=dict[str, str])
    command: list[str] = field(default_factory=list[str])
    autoscaling: dict[str, Union[str, float, int]] = field(default_factory=dict[str, Union[str, float, int]])
    health_check_path: str = "/health"
    termination_grace_period_seconds: int = 300
    volume_mounts: list[VolumeMount] = field(default_factory=list[VolumeMount])
    model_mounts: list[ModelMount] = field(default_factory=list[ModelMount])
    image: Optional[str] = None
    placement_group: Optional[str] = None
    regions: Optional[list[str]] = None
    model_name: Optional[str] = None
    traffic_weight: int = 100

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> DeployConfig:
        cfg = {k: v for k, v in data.items() if k in cls.__annotations__}
        if isinstance((mounts := cfg.get("volume_mounts")), list):
            cfg["volume_mounts"] = [VolumeMount.from_dict(vm) for vm in mounts]  # pyright: ignore
        if isinstance((model_mounts := cfg.get("model_mounts")), list):
            cfg["model_mounts"] = [ModelMount.from_dict(mm) for mm in model_mounts]  # pyright: ignore
        return cls(**cfg)


def validate(value: Any, value_type: type, path: str = "") -> str | None:
    if value is None:  # toml can't produce None, must be default
        return None
    origin = typing.get_origin(value_type)
    args = typing.get_args(value_type)

    if origin is Literal:
        return None if value in args else f"{path}: expected one of {args}, got {value!r}"

    if origin is list:
        if not isinstance(value, list):
            return f"{path}: expected list, got {value!r}"
        for i, v in enumerate(value):  # pyright: ignore
            if err := validate(v, args[0], f"{path}[{i}]"):
                return err
        return None

    if origin is dict:
        if not isinstance(value, dict):
            return f"{path}: expected dict, got {value!r}"
        for k, v in value.items():  # pyright: ignore
            if err := validate(k, args[0], f"{path}.key({k!r})"):
                return err
            if err := validate(v, args[1], f"{path}[{k!r}]"):
                return err
        return None

    union_type = getattr(types, "UnionType", None)
    if origin is Union or (union_type is not None and origin is union_type):
        errs = [validate(value, a, path) for a in args if a is not type(None)]
        if not all(errs):
            return None
        return errs[0] if len(errs) == 1 else f"{path}: expected {value_type}, got {value!r}"

    if is_dataclass(value_type):
        if not isinstance(value, value_type):
            return f"{path}: expected {value_type.__name__}, got {value}"
        for k, t in typing.get_type_hints(value_type, globalns=globals()).items():
            if err := validate(getattr(value, k), t, f"{path}.{k}" if path else k):
                return err
        return None

    if not isinstance(value, value_type):
        return f"{path}: expected {value_type.__name__}, got {value!r}"  # pyright: ignore
    return None


@dataclass
class ExperimentalConfig:
    """Opt-in experimental features. Off by default; may change or be removed."""

    auto_optimize: bool = False
    capacity_type: Optional[Literal["stable", "preemptible"]] = None
    replica_size: Optional[int] = None

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> ExperimentalConfig:
        return cls(**{k: v for k, v in data.items() if k in cls.__annotations__})


@dataclass
class JigConfig:
    """Main configuration from jig.toml or pyproject.toml"""

    name: str = ""
    image: ImageConfig = field(default_factory=ImageConfig)
    deploy: DeployConfig = field(default_factory=DeployConfig)
    experimental: ExperimentalConfig = field(default_factory=ExperimentalConfig)
    _path: Path = field(default_factory=lambda: Path("pyproject.toml"))
    _unique_name_hint: str = "Update project.name in pyproject.toml"

    def __post_init__(self) -> None:
        if err := validate(self, type(self)):
            raise JigError(f"Invalid {self._path}: {err}")

    @classmethod
    def find(cls, config_path: str | None = None, init: bool = False) -> JigConfig:
        """Find specified config_path, pyproject.toml, or jig.toml"""
        if config_path:
            found_path = Path(config_path)
            if not found_path.exists():
                raise JigError(f"Configuration file not found: {config_path}")
            return cls.load(tomllib.loads(found_path.read_text()), found_path)

        if (jigfile := Path("jig.toml")).exists():
            return cls.load(tomllib.loads(jigfile.read_text()), jigfile)

        if (pyproject_path := Path("pyproject.toml")).exists():
            data = tomllib.loads(pyproject_path.read_text())
            if "tool" in data and "jig" in data["tool"]:
                return cls.load(data, pyproject_path)

        if init:
            return cls()
        raise JigError("No pyproject.toml or jig.toml found, use --config to specify a config path")

    @classmethod
    def load(cls, data: dict[str, Any], path: Path) -> JigConfig:
        """Load configuration from parsed TOML data"""
        # figure out config location and "Deployment name must be unique. Tip: update ..." message
        if path.name.endswith("pyproject.toml"):
            jig_config = data.get("tool", {}).get("jig", {})
            if name := jig_config.get("name"):
                hint = "update `name` in your pyproject.toml"
            elif name := data.get("project", {}).get("name", ""):
                hint = "update `project.name` in your pyproject.toml"
            else:
                name = path.resolve().parent.name
                hint = "rename your folder or add `project.name` to your pyproject.toml"
                console.print(f"\N{WARNING SIGN} Name not set in {path} - defaulting to {name}")
        else:
            jig_config = data
            if name := jig_config.get("name"):
                hint = f"update `name` in {path}"
            else:
                name = path.resolve().parent.name
                hint = f"rename your folder or add `name` to {path}"
                console.print(f"\N{WARNING SIGN} Name not set in {path} - defaulting to {name}")

        # support volume_mounts, autoscaling at jig level (merge into deploy config)
        deploy_config = jig_config.setdefault("deploy", {})
        allow_top_level = ["volume_mounts", "model_mounts", "autoscaling"]
        for key in allow_top_level:
            if key in jig_config:
                console.print(
                    f"\N{WARNING SIGN} [tool.jig.{key}] is deprecated, use [tool.jig.deploy.{key}] instead",
                )
                deploy_config[key] = jig_config[key]
        if autoscaling := deploy_config.get("autoscaling"):
            autoscaling["model"] = name

        return cls(
            image=ImageConfig.from_dict(jig_config.get("image", {})),
            deploy=DeployConfig.from_dict(jig_config.get("deploy", {})),
            experimental=ExperimentalConfig.from_dict(
                {**jig_config.get("experimental", {}), **deploy_config.get("experimental", {})}
            ),
            name=name,
            _path=path,
            _unique_name_hint=hint,
        )


Config = JigConfig


@dataclass
class State:
    """Persistent state stored in .jig.json"""

    _config_dir: Path
    _project_name: str
    _secrets_initialized: bool = False
    secrets: dict[str, str] = field(default_factory=dict[str, str])

    @classmethod
    def from_dict(cls, config_dir: Path, project_name: str, **data: Any) -> State:
        filtered = {k: v for k, v in data.items() if k in cls.__annotations__ and not k.startswith("_")}
        state = cls(_config_dir=config_dir, _project_name=project_name, **filtered)
        state._secrets_initialized = "secrets" in data
        return state

    @classmethod
    def load(cls, config_dir: Path, project_name: str) -> State:
        """Load state for a specific project from .jig.json

        The state file structure is:
        {
          "project-name-1": {
            "secrets": {...}
          },
          "project-name-2": {...}
        }
        """
        try:
            all_data = json.loads((config_dir / ".jig.json").read_text())
            # is our project in the nested state format?
            if isinstance(project_data := all_data.get(project_name), dict):
                return cls.from_dict(config_dir, project_name, **project_data)
            # top-level secrets project field is set, but not migrated
            if "secrets" in all_data:
                return cls.from_dict(config_dir, project_name, **all_data)
            # state exists but our project isn't in it
            return cls(_config_dir=config_dir, _project_name=project_name)
        except FileNotFoundError:
            return cls(_config_dir=config_dir, _project_name=project_name)

    def save(self) -> None:
        """Save state for this project to .jig.json, preserves other projects' state"""
        path = _project_path(self._config_dir, ".jig.json")

        # load existing file to preserve other projects
        try:
            all_data = json.loads(path.read_text())
        except FileNotFoundError:
            all_data = {}

        # update this project's state
        all_data[self._project_name] = {k: v for k, v in asdict(self).items() if not k.startswith("_")}

        path.write_text(json.dumps(all_data, indent=2))


# == Build ==


def _run(cmd: list[str]) -> subprocess.CompletedProcess[str]:
    """Run command and return captured output, raises CalledProcessError on failure"""
    return subprocess.run(cmd, capture_output=True, text=True, check=True)


def _files_to_copy(config: JigConfig) -> list[str]:
    """Combine explicitly copied files with git files if requested and valid"""
    files = set(config.image.copy)
    if config.image.auto_include_git:
        try:
            if _run(["git", "status", "--porcelain"]).stdout.strip():
                raise JigError("Git repository has uncommitted changes: auto_include_git not allowed")
            git_files = _run(["git", "ls-files"]).stdout.strip().split("\n")
            files.update(f for f in git_files if f and f != ".")
        except subprocess.CalledProcessError:
            pass

    if "." in files:
        raise JigError("Copying '.' is not allowed. Please enumerate specific files")

    return sorted(files)


def _generate_dockerfile(config: JigConfig) -> str:
    """Generate Dockerfile from config"""
    apt = ""
    if config.image.system_packages:
        sys_pkgs = " ".join(config.image.system_packages)
        apt = f"""RUN --mount=type=cache,target=/var/cache/apt,sharing=locked \\
  apt-get update && \\
  DEBIAN_FRONTEND=noninteractive \\
  apt-get install -y --no-install-recommends {sys_pkgs} && \\
  apt-get clean && rm -rf /var/lib/apt/lists/*
"""

    if env := "\n".join(f"ENV {k}={v}" for k, v in config.image.environment.items()):
        env += "\n"

    if run := "\n".join(f"RUN {cmd}" for cmd in config.image.run):
        run += "\n"

    pip = ""
    if Path("pyproject.toml").exists():
        pip = "COPY pyproject.toml .\n"
        sync_flags = "--inexact --no-dev --no-install-project --compile-bytecode"
        if Path("uv.lock").exists():
            pip += "COPY uv.lock .\n"
            sync_flags = f"--frozen {sync_flags}"
        pip += f"""ENV UV_PROJECT_ENVIRONMENT=/usr/local
RUN --mount=type=cache,target=/root/.cache/uv \\
    uv sync {sync_flags} && \\
    (python -c "import sprocket" 2>/dev/null || (echo "sprocket not found in pyproject.toml, installing from pypi.together.ai..." && uv pip install --system --extra-index-url https://pypi.together.ai/ sprocket))
"""

    copy = "\n".join(f"COPY {file} {file}" for file in _files_to_copy(config))

    return f"""{DOCKERFILE_MANAGED_MARKER}

# Build stage
FROM python:{config.image.python_version} AS builder

{apt}
# Grab UV to install python packages
COPY --from=ghcr.io/astral-sh/uv /uv /usr/local/bin/uv

WORKDIR /app
{pip}

# Final stage - slim image
FROM python:{config.image.python_version}-slim

{apt}
COPY --from=builder /usr/local/lib/python{config.image.python_version} /usr/local/lib/python{config.image.python_version}
COPY --from=builder /usr/local/bin /usr/local/bin

# Tini for proper signal handling
COPY --from=krallin/ubuntu-tini:latest /usr/local/bin/tini /tini
ENTRYPOINT ["/tini", "--"]

{env}
{run}
WORKDIR /app
{copy}
ENV DEPLOYMENT_NAME={config.name}
# this tag will set the X-Worker-Version header, used for rollout monitoring
ARG {VERSION_BUILD_ARG}={DEFAULT_VERSION}
RUN printf '%s\\n' "${VERSION_BUILD_ARG}" > VERSION

CMD {json.dumps(shlex.split(config.image.cmd))}"""


def _git_version() -> str:
    try:
        return _run(["git", "describe", "--tags", "--exact-match"]).stdout.strip() or DEFAULT_VERSION
    except (subprocess.CalledProcessError, OSError):
        return DEFAULT_VERSION


def _version_build_args(config: JigConfig) -> list[str]:
    path = Path(config.image.dockerfile_path)
    if not path.exists() or not path.read_text().startswith(DOCKERFILE_MANAGED_MARKER):
        return []
    return ["--build-arg", f"{VERSION_BUILD_ARG}={_git_version()}"]


def _dockerfile(config: JigConfig) -> bool:
    """Generate or update managed Dockerfile, returns False if user-managed"""
    dockerfile_path = Path(config.image.dockerfile_path)
    if not dockerfile_path.exists():
        _project_path(Path.cwd(), dockerfile_path).write_text(_generate_dockerfile(config))
        console.print("\N{CHECK MARK} Generated Dockerfile")
        return True

    current = dockerfile_path.read_text()
    if not current.startswith(DOCKERFILE_MANAGED_MARKER):
        return False

    suggested = _generate_dockerfile(config)
    if current != suggested:
        _project_path(Path.cwd(), dockerfile_path).write_text(suggested)
        console.print("\N{CHECK MARK} Updated Dockerfile")
    return True


def _build_warm_image(base_image: str) -> None:
    """Run a warmup container to generate a compile cache, then rebuild with it baked in

    Runs the container with RUN_AND_EXIT=1 which triggers warmup_inputs in sprocket.
    The cache is mounted at /app/torch_cache; the user's code should set the appropriate
    env var (TORCHINDUCTOR_CACHE_DIR, TKCC_OUTPUT_DIR, etc.) to point there.
    """
    cache_dir = Path(WARMUP_DEST)
    # clean any existing cache
    if cache_dir.exists():
        shutil.rmtree(cache_dir)
    cache_dir.mkdir(exist_ok=True)

    console.print("\N{FIRE} Running warmup to generate compile cache...")

    # run container with GPU and RUN_AND_EXIT=1
    # mount current dir as /app so warmup_inputs can reference local weights
    # mount cache dir for compile artifacts
    # run as current user so cache files on the bind mount are not owned by root
    cmd = ["docker", "run", "--rm", "--gpus", "all", "--user", f"{os.getuid()}:{os.getgid()}", "-e", "RUN_AND_EXIT=1"]
    cmd.extend(["-e", f"{WARMUP_ENV_NAME}=/app/{WARMUP_DEST}"])
    cmd.extend(["-v", f"{Path.cwd()}:/app"])
    # if MODEL_PRELOAD_PATH is set, also mount that (e.g. ~/.cache/huggingface)
    if weights_path := os.getenv("MODEL_PRELOAD_PATH"):
        cmd.extend(["-v", f"{weights_path}:{weights_path}"])
        cmd.extend(["-e", f"MODEL_PRELOAD_PATH={weights_path}"])
    cmd.append(base_image)

    console.print(f"Running: {' '.join(cmd)}")
    if (code := subprocess.run(cmd).returncode) != 0:
        console.print(f"\N{FIRE EXTINGUISHER} Warmup failed with code {code}")
        raise CliDiagnosticExit(f"Warmup failed with code {code}")

    # check cache was generated
    cache_files = list(cache_dir.rglob("*"))
    if not cache_files:
        console.print("\N{FIRE EXTINGUISHER} Warmup completed but no cache files were generated")
        raise CliDiagnosticExit("Warmup completed but no cache files were generated")

    console.print(f"\N{CHECK MARK} Warmup complete, {len(cache_files)} cache files generated")

    # generate cache dockerfile - copy cache to same location used during warmup
    final_dockerfile = f"""FROM {base_image}
COPY {cache_dir.name} /app/{WARMUP_DEST}
ENV {WARMUP_ENV_NAME}=/app/{WARMUP_DEST}
LABEL jig.warmed=true"""

    console.print("\N{FIRE} Building final image with cache...")
    final_cmd = ["docker", "build", "--platform", "linux/amd64", "-t", base_image, "-f", "-", "."]

    if subprocess.run(final_cmd, input=final_dockerfile, text=True).returncode != 0:
        raise JigError("\N{FIRE EXTINGUISHER} Cache image build failed")
    console.print("\N{CHECK MARK} Final image with cache built")


# == Jig ==


def _age(t: str | None) -> str:
    """ISO8601 string to relative age, e.g. '4d11h', max 2 units"""
    try:
        s = int(time.time() - dt.fromisoformat((t or "").replace("Z", "+00:00")).timestamp())
    except ValueError:
        return "-"
    parts: list[str] = []
    for unit, label in [(30 * 86400, "mo"), (86400, "d"), (3600, "h"), (60, "m"), (1, "s")]:
        if s >= unit:
            parts.append(f"{s // unit}{label}")
            s %= unit
    return "".join(parts[:2]) or "0s"


class Jig:
    """Holds Together client, config, and state"""

    def __init__(self, client: Together, config_path: str | None = None) -> None:
        self.together = client
        self.api: JigResource = client.beta.jig
        self._config_path = config_path

    @cached_property
    def config(self) -> JigConfig:
        return JigConfig.find(self._config_path)

    @cached_property
    def name(self) -> str:
        return self.config.name

    @cached_property
    def state(self) -> State:
        return State.load(self.config._path.parent, self.name)

    @cached_property
    def _registry_base_path(self) -> str:
        # Not cached in .jig.json: that file can come from someone else, and this host gets the API key.
        res = self.together.get("/v1/image-repositories/base-path", cast_to=httpx.Response)
        # strip protocol for docker image format
        return str(res.json()["base-path"]).split("://", 1)[-1]

    def registry(self) -> str:
        """Get registry and namespace for current user"""
        return self._registry_base_path + "/"

    def image(self, tag: str) -> str:
        return f"{self.registry()}{self.name}:{tag}"

    def _metadata_path(self, tag: str) -> Path:
        """Path for buildx --metadata-file output, used to recover the pushed digest cross-process."""
        return _project_path(self.config._path.parent, f".jig-{self.name}-{tag}.metadata.json")

    def image_with_digest(self, tag: str = "latest") -> str:
        image = self.image(tag)
        try:
            digest = json.loads(self._metadata_path(tag).read_text()).get("containerimage.digest")
        except (FileNotFoundError, json.JSONDecodeError, OSError):
            digest = None
        if digest:
            return f"{image}@{digest}"
        r = subprocess.run(
            ["docker", "inspect", "--format={{json .RepoDigests}}", image],
            capture_output=True,
            text=True,
        )
        if r.returncode == 0 and (repo_digests := r.stdout.strip()) and repo_digests != "null":
            try:
                for d in json.loads(repo_digests):
                    if d.startswith(self.registry()):
                        return str(d)
            except (json.JSONDecodeError, TypeError):
                pass
        raise JigError(f"Could not find digest for {image}. Build and push the image first.")

    def sync_secrets_from_deployment(self) -> None:
        """Sync remote secrets into local state if secrets have never been tracked.

        On a fresh checkout (no "secrets" key in .jig.json), fetches the deployment's
        env vars from the API and populates state.secrets so they aren't silently
        removed on the next deploy.  Once state has been initialized, it is authoritative.
        """
        if self.state._secrets_initialized:
            return
        try:
            for var in self.api.retrieve(self.name).environment_variables or []:
                if var.value_from_secret:
                    self.state.secrets.setdefault(var.name, var.value_from_secret)
        except NotFoundError:
            pass
        self.state._secrets_initialized = True
        self.state.save()

    def set_secret(self, name: str, value: str, description: str, ttl_seconds: int | None = None) -> dt | None:
        """Set secret for the deployment (create or update) and return when it expires"""
        self.sync_secrets_from_deployment()
        scoped_name = f"{self.name}-{name}"
        ttl: int | Omit = ttl_seconds if ttl_seconds is not None else omit

        try:
            secret = self.api.secrets.update(
                id=scoped_name, name=scoped_name, description=description, value=value, ttl_seconds=ttl
            )
            console.print(f"\N{CHECK MARK} Updated secret {name}")
        except NotFoundError:
            secret = self.api.secrets.create(name=scoped_name, value=value, description=description, ttl_seconds=ttl)
            console.print(f"\N{CHECK MARK} Created secret {name}")

        self.state.secrets[name] = scoped_name
        self.state.save()

        expires_at = secret.expires_at
        if expires_at:
            console.print(
                f"\N{WARNING SIGN} Secret {name} will expire and be permanently deleted at "
                f"{_format_timestamp(expires_at)}"
            )
        return expires_at

    def delete_secret(self, name: str) -> None:
        """Delete a secret and unset it locally"""
        scoped_name = f"{self.name}-{name}"

        try:
            self.api.secrets.delete(id=scoped_name)
            console.print(f"\N{CHECK MARK} Deleted secret {name}")
        except NotFoundError:
            console.print(f"\N{CROSS MARK} Secret {name} not found")

        if name in self.state.secrets:
            del self.state.secrets[name]
            self.state.save()

    def validate_volumes(self) -> None:
        """Fail on mounted volume versions that aren't ready, and warn when a volume has multiple
        versions but no version is set in the config."""
        for vm in self.config.deploy.volume_mounts:
            try:
                volume = self.api.volumes.retrieve(vm.name)
            except APIError:
                continue  # missing/inaccessible volumes are surfaced by the deployment call itself
            version = vm.version or 0
            status, message = _volume_version_status(volume, version)
            if status in ("pending", "syncing"):
                raise JigError(
                    f"Volume '{vm.name}' version {version} is still syncing. "
                    f"Check status with: jig volumes describe --name {vm.name}"
                )
            if status == "failed":
                raise JigError(f"Volume '{vm.name}' version {version} failed to sync: {message}")
            if vm.version is not None:
                continue
            versions = {int(v) for v in volume.version_history or {}} | {volume.current_version or 0}
            if len(versions) > 1:
                console.print(
                    f"\N{WARNING SIGN} No version set for volume '{vm.name}', using version 0. "
                    f"The following versions are available: {', '.join(str(v) for v in sorted(versions))}"
                )

    def validate_model_mounts(self) -> None:
        """Fail fast on model mount mistakes the server would reject anyway.

        A deployment has a single preload sidecar, so it mounts either one volume
        or one model. Malformed ``ml_...@rv_...`` references are caught here too.
        """
        mounts = self.config.deploy.model_mounts
        if not mounts:
            return
        if self.config.deploy.volume_mounts:
            raise JigError("Configure either volume_mounts or model_mounts, not both")
        if len(mounts) > 1:
            raise JigError("Only one model mount is supported per deployment")
        for mm in mounts:
            _parse_model_ref(mm.model)

    def prewarm(self, volume: str | None = None, images: list[str] | None = None) -> None:
        """Silent best-effort cache prewarm in the target fleet; never blocks the flow."""
        body: dict[str, Any] = {}
        if volume:
            body["volume"] = volume
        if images:
            body["images"] = images
        try:
            self.together._client.post("/v1/deployments/prewarm", json=body, headers=self.together.auth_headers)
        except Exception as e:
            if DEBUG:
                console.print(f"Prewarm request failed: {e}")

    # == Build / Push / Deploy / Track ==

    def build(self, tag: str = "latest", warmup: bool = False, docker_args: str | None = None) -> None:
        if self.config.deploy.image:
            raise JigError(
                f"Invalid command: deploy.image is set to '{self.config.deploy.image}'. "
                "Use 'jig deploy' to deploy the configured image, or remove deploy.image to build from source."
            )
        image = self.image(tag)

        if not _dockerfile(self.config):
            console.print(
                f"\N{INFORMATION SOURCE} Using existing {self.config.image.dockerfile_path} (not managed by jig)"
            )

        console.print(f"Building {image}")
        if warmup or os.getenv("JIG_DISABLE_BUILDX"):
            cmd = ["docker", "build", "--platform", "linux/amd64", "-t", image]
        else:
            builder = _ensure_zstd_builder()
            if not builder:
                raise JigError("`docker buildx` is required to build images.")
            cmd = [
                "docker",
                "buildx",
                "build",
                "--builder",
                builder,
                "--platform",
                "linux/amd64",
                "--load",
                "-t",
                image,
            ]
        if self.config.image.dockerfile_path != "Dockerfile":
            cmd.extend(["-f", self.config.image.dockerfile_path])
        cmd.extend(_version_build_args(self.config))

        extra_args = docker_args or os.getenv("DOCKER_BUILD_EXTRA_ARGS", "")
        if extra_args:
            cmd.extend(shlex.split(extra_args))
        cmd.append(".")
        if subprocess.run(cmd).returncode != 0:
            raise JigError("Build failed")

        console.print("\N{CHECK MARK} Built")

        if warmup:
            _build_warm_image(image)

    def _docker_login(self, host: str) -> None:
        login_cmd = ["docker", "login", host, "--username", "user", "--password-stdin"]
        password = (self.together.api_key or "").strip()
        if not password:
            raise JigError("Not authenticated. Run `tg login` or set TOGETHER_API_KEY.")
        if subprocess.run(login_cmd, input=password, text=True).returncode != 0:
            raise JigError("Registry login failed")

    def push(self, tag: str = "latest") -> None:
        image = self.image(tag)
        self._docker_login(self.registry().split("/")[0])

        console.print(f"Pushing {image}")
        self._metadata_path(tag).unlink(missing_ok=True)
        # Skip buildx for warmup-baked images: a buildx rebuild would drop the warmup layer.
        if _image_is_warmed(image) or os.getenv("JIG_DISABLE_BUILDX"):
            ok = subprocess.run(["docker", "push", image]).returncode == 0
        else:
            builder = _ensure_zstd_builder()
            if not builder:
                raise JigError("`docker buildx` is required to build images.")
            cmd = [
                "docker",
                "buildx",
                "build",
                "--builder",
                builder,
                "--platform",
                "linux/amd64",
                "--push",
                "--output",
                f"type=image,name={image},{BUILDX_OUTPUT_OPTS}",
                "--metadata-file",
                str(self._metadata_path(tag)),
            ]
            if self.config.image.dockerfile_path != "Dockerfile":
                cmd.extend(["-f", self.config.image.dockerfile_path])
            cmd.extend(_version_build_args(self.config))
            cmd.append(".")
            ok = subprocess.run(cmd).returncode == 0
        if not ok:
            raise JigError("Push failed")
        console.print("\N{CHECK MARK} Pushed")
        mounts = self.config.deploy.volume_mounts
        self.prewarm(volume=mounts[0].name if mounts else None, images=[self.image_with_digest(tag)])

    def build_and_push(self, tag: str = "latest", docker_args: str | None = None) -> None:
        """One-shot build + push via a single buildx invocation (no --load).

        Used by deploy when warmup isn't requested: layers go from the buildkit cache
        straight to the registry as zstd, skipping the daemon-side export entirely.
        Falls back to separate build + push when JIG_DISABLE_BUILDX is set.
        """
        image = self.image(tag)
        if os.getenv("JIG_DISABLE_BUILDX"):
            self.build(tag, False, docker_args)
            self.push(tag)
            return
        builder = _ensure_zstd_builder()
        if not builder:
            raise JigError("`docker buildx` is required to build images.")

        self._docker_login(self.registry().split("/")[0])

        if not _dockerfile(self.config):
            console.print(
                f"\N{INFORMATION SOURCE} Using existing {self.config.image.dockerfile_path} (not managed by jig)"
            )

        console.print(f"Building and pushing {image}")
        self._metadata_path(tag).unlink(missing_ok=True)
        cmd = [
            "docker",
            "buildx",
            "build",
            "--builder",
            builder,
            "--platform",
            "linux/amd64",
            "--push",
            "--output",
            f"type=image,name={image},{BUILDX_OUTPUT_OPTS}",
            "--metadata-file",
            str(self._metadata_path(tag)),
        ]
        if self.config.image.dockerfile_path != "Dockerfile":
            cmd.extend(["-f", self.config.image.dockerfile_path])
        cmd.extend(_version_build_args(self.config))
        extra_args = docker_args or os.getenv("DOCKER_BUILD_EXTRA_ARGS", "")
        if extra_args:
            cmd.extend(shlex.split(extra_args))
        cmd.append(".")
        if subprocess.run(cmd).returncode != 0:
            raise JigError("Build+push failed")
        console.print("\N{CHECK MARK} Built and pushed")
        mounts = self.config.deploy.volume_mounts
        self.prewarm(volume=mounts[0].name if mounts else None, images=[self.image_with_digest(tag)])

    def deploy(
        self,
        tag: str = "latest",
        build_only: bool = False,
        warmup: bool = False,
        detach: bool = False,
        docker_args: str | None = None,
        existing_image: str | None = None,
    ) -> None:
        if deployment_image := existing_image:
            console.print(f"Deploying provided image {deployment_image}")
        elif deployment_image := self.config.deploy.image:
            console.print(f"Deploying configured image {deployment_image}")
        else:
            if warmup:
                # warmup needs the image locally, so we can't use buildx — fall back to the plain docker build + push path.
                self.build(tag, True, docker_args)
                self.push(tag)
            else:
                self.build_and_push(tag, docker_args)
            deployment_image = self.image_with_digest(tag)

        # Built images prewarm inside push/build_and_push; warm explicitly passed
        # images as well when they live in our registry.
        if (existing_image or self.config.deploy.image) and deployment_image.startswith(self.registry()):
            mounts = self.config.deploy.volume_mounts
            self.prewarm(volume=mounts[0].name if mounts else None, images=[deployment_image])

        if build_only:
            console.print("\N{CHECK MARK} Build complete (--build-only)")
            return

        self.validate_volumes()
        self.validate_model_mounts()

        deploy_data: dict[str, Any] = {
            "name": self.name,
            "description": self.config.deploy.description,
            "image": deployment_image,
            "min_replicas": self.config.deploy.min_replicas,
            "max_replicas": self.config.deploy.max_replicas,
            "port": self.config.deploy.port,
            "gpu_type": self.config.deploy.gpu_type,
            "gpu_count": self.config.deploy.gpu_count,
            "cpu": self.config.deploy.cpu,
            "memory": self.config.deploy.memory,
            "storage": self.config.deploy.storage,
            "autoscaling": self.config.deploy.autoscaling,
            "termination_grace_period_seconds": self.config.deploy.termination_grace_period_seconds,
            "volumes": [{**asdict(vm), "version": vm.version or 0} for vm in self.config.deploy.volume_mounts],
            "model_mounts": [mm.to_api() for mm in self.config.deploy.model_mounts],
            "model_name": self.config.deploy.model_name or self.name,
            "traffic_weight": self.config.deploy.traffic_weight,
        }

        if self.config.deploy.health_check_path:
            deploy_data["health_check_path"] = self.config.deploy.health_check_path
        # None means "not configured" and is omitted so update leaves the server value alone; "" and [] clear it.
        if self.config.deploy.placement_group is not None:
            deploy_data["placement_group"] = self.config.deploy.placement_group
        if self.config.deploy.regions is not None:
            deploy_data["regions"] = self.config.deploy.regions
        if self.config.deploy.command:
            deploy_data["command"] = self.config.deploy.command

        # Fields the generated SDK does not know yet travel in extra_body.
        experimental = {k: v for k, v in asdict(self.config.experimental).items() if v}
        if capacity_type := experimental.pop("capacity_type", None):
            deploy_data["capacity_type"] = capacity_type
        extra_kwargs: dict[str, Any] = {}
        if experimental:
            extra_kwargs["extra_body"] = {"experimental": experimental}

        self.sync_secrets_from_deployment()

        env_dict = dict(self.config.deploy.environment_variables)
        if self.together.base_url.host not in ("api.together.ai", "api.together.xyz"):
            env_dict["TOGETHER_API_BASE_URL"] = str(self.together.base_url.copy_with(path=""))

        env_list = [{"name": k, "value": v} for k, v in env_dict.items()]
        secret_list = [{"name": k, "value_from_secret": v} for k, v in self.state.secrets.items()]
        deploy_data["environment_variables"] = env_list + secret_list

        if DEBUG:
            console.print_json(json.dumps(deploy_data))
        console.print(f"Deploying model: {self.name}")

        no_track = False

        try:
            response = self.api.update(self.name, **deploy_data, **extra_kwargs)
            no_track = str(response.status) == "Ready"
            console.print("\N{CHECK MARK} Applied new deployment configuration")
        except NotFoundError:
            try:
                response = self.api.deploy(**deploy_data, **extra_kwargs)
                console.print(f"\N{CHECK MARK} Deployed: {self.name}")
            except APIError as e:
                # tdep reports a cross-project clash per key, so a model_name clash keeps the server's message.
                msg = _api_error_message(e)
                if "Deployment name already exists" in msg or f'"{self.name}" already exists' in msg:
                    raise JigError(f"Deployment name must be unique. Tip: {self.config._unique_name_hint}") from None
                raise

        _warn_expiring_secrets(response)

        if detach or no_track:
            console.print_json(openapi_dumps(response).decode("utf-8"))
            return

        self.track(response)

    def track(self, d: Deployment) -> None:
        """Poll deployment until first replica ready, failure, or timeout"""
        rev = next(v.value for v in d.environment_variables or [] if v.name == "TOGETHER_DEPLOYMENT_REVISION_ID")
        wait_start: dict[str, float] = {}
        printed: set[str] = set()
        start = time.time()

        def once(msg: str, detail: str | None = None) -> None:
            if msg not in printed:
                printed.add(msg)
                console.print(f"{msg}\n  {detail}" if detail else msg)

        console.print("\N{HOURGLASS WITH FLOWING SAND} Deployment in-progress...")
        try:
            while time.time() - start < _TRACK_TIMEOUT:
                d = self.api.retrieve(self.name)

                if d.min_replicas == 0 and d.desired_replicas == 0 and d.status == "ScaledToZero":
                    console.print("\N{CHECK MARK} Deployment scaled to zero replicas")
                    return

                for rid, event in (d.replica_events or {}).items():
                    if event.revision_id != rev:
                        continue

                    if event.replica_status == "Running" and event.replica_ready_since:
                        console.print(f"""\N{CHECK MARK} [{rid}] Container is running and ready
\N{ROCKET} Deployment successful!
Note: Additional replicas may still be scaling up.""")
                        return

                    if event.replica_status_reason == "CrashLoopBackOff":
                        logs = self.logs(rid)
                        if is_json_mode():
                            raise CliDiagnosticExit(f"Deployment container is crash looping\n{logs}")
                        console.print(f"\N{CROSS MARK} [{rid}] Container is crash looping")
                        console.print(logs)
                        raise CliDiagnosticExit("Deployment container is crash looping")

                    if event.volume_preload_status:
                        if not event.volume_preload_completed_at:
                            once(f"\N{PACKAGE} [{rid}] Preloading volume contents...")
                            continue
                        once(
                            f"\N{CHECK MARK} [{rid}] Successfully preloaded volume contents. Attaching the volume to the container..."
                        )

                    if event.replica_status_reason:
                        once(
                            f"\N{HOURGLASS WITH FLOWING SAND} [{rid}] {event.replica_status}: {event.replica_status_reason}",
                            event.replica_status_message,
                        )

                    if event.replica_status == "Running":
                        if rid not in wait_start:
                            wait_start[rid] = time.time()
                        if time.time() - wait_start[rid] > _TRACK_READY_TIMEOUT:
                            logs = self.logs(rid)
                            if is_json_mode():
                                raise CliDiagnosticExit(
                                    "Deployment container was running but did not become ready before timeout\n" + logs
                                )
                            console.print(f"Deployment '{self.name}' may still be in progress.")
                            console.print(f"\N{CROSS MARK} [{rid}] Running but not ready after {_TRACK_READY_TIMEOUT}s")
                            console.print(logs)
                            raise CliDiagnosticExit(
                                "Deployment container was running but did not become ready before timeout"
                            )

                time.sleep(_TRACK_POLL_INTERVAL)

            message = (
                f"Deployment tracking timed out after 10 minutes. Deployment '{self.name}' may still be in progress. "
                "Run 'tg beta jig status' to check current state."
            )
            if is_json_mode():
                raise CliDiagnosticExit(message)
            console.print(f"""\N{CROSS MARK} Deployment tracking timed out after 10 minutes
Deployment '{self.name}' may still be in progress.
Run 'jig status' to check current state.""")
            raise CliDiagnosticExit("Deployment tracking timed out")
        except KeyboardInterrupt:
            console.print(f"""
\N{WARNING SIGN} Deployment tracking interrupted
Deployment '{self.name}' may still be in progress.
Run 'jig status' to check current state.""")
            sys.exit(130)
            # raise Exit(130) from None

    # == Query ==

    def logs(
        self,
        replica_id: str | None = None,
        revision: str | None = None,
        version: str | None = None,
    ) -> str:
        response = self.api.retrieve_logs(
            self.name,
            replica_id=replica_id or omit,
            revision=revision or omit,
            version=version or omit,
        )
        body = "\n".join(response.lines or []) or "No logs available"
        if replica_id:
            return f"\n--- Logs for {replica_id} ---\n{body}\n--- End of logs ---\n"
        return body

    def follow_logs(
        self,
        replica_id: str | None = None,
        revision: str | None = None,
        version: str | None = None,
    ) -> None:
        try:
            with self.api.with_streaming_response.retrieve_logs(
                self.name,
                replica_id=replica_id or omit,
                revision=revision or omit,
                version=version or omit,
            ) as stream:
                for line in stream.iter_lines():
                    if line:
                        log_lines = json.loads(line).get("lines", [])
                        console.print("\n".join(log_lines))
        except KeyboardInterrupt:
            console.print("\nStopped following logs")
        except (ConnectionError, OSError) as e:
            console.print(f"\nConnection ended: {e}")

    def submit(self, prompt: str | None, payload: str | None, watch: bool) -> None:
        """Submit a job and optionally watch for completion"""
        if not prompt and not payload:
            raise JigError("Either --prompt or --payload required")

        body: dict[str, Any] = json.loads(payload) if payload else {"prompt": prompt}  # pyright: ignore
        req = self.api.queue.with_raw_response.submit(model=self.name, payload=body, priority=1)
        raw = typing.cast(dict[str, Any], req.json())

        console.print("\N{CHECK MARK} Submitted job")
        console.print_json(json.dumps(raw))

        if not watch or not (request_id := raw.get("requestId")):
            return

        console.print(f"\nWatching job {request_id}...")
        last_status = raw.get("status")
        while True:
            try:
                response = self.api.queue.retrieve(model=self.name, request_id=request_id)
                if response.status != last_status:
                    console.print_json(response.model_dump_json())
                    last_status = response.status
                if response.status in ("done", "finished"):
                    return
                if response.status in ("failed", "error", "canceled"):
                    raise CliDiagnosticExit(f"Submitted job ended with status {response.status}")
                time.sleep(1)
            except KeyboardInterrupt:
                console.print(f"\nStopped watching {request_id}")
                sys.exit(130)
                # raise Exit(130) from None

    # == Display ==

    def short_image(self, image: str) -> str:
        """Strip our registry prefix and truncate sha256 digests"""
        name, sep, digest = image.removeprefix(self.registry()).partition("sha256:")
        return f"{name}{sep}{digest[:8]}"

    def format_status(self, d: Deployment) -> str:
        """Format deployment status for CLI display"""
        image = self.short_image(d.image or "-")
        lines = [
            f"""App:
  Name    : {d.name} ┃ ID: {d.id}
  Image   : {image}
  Status  : {d.status}
  Created : {_age(d.created_at.isoformat() if d.created_at else None)} ┃ Updated : {_age(d.updated_at.isoformat() if d.updated_at else None)}"""
        ]

        if a := d.autoscaling:
            lines.append(f"  Autoscaling: {a.metric or 'N/A'} {a.target or 'N/A'} (target)")
        lines.append(f"""  Replicas: {d.ready_replicas}/{d.desired_replicas} ready (min {d.min_replicas}, max {d.max_replicas})

Configuration:""")
        if d.gpu_count and d.gpu_type:
            lines.append(f"  GPU: {d.gpu_count}x {d.gpu_type}")
        if d.capacity_type:
            lines.append(f"  Capacity Type: {d.capacity_type}")
        vol = d.volumes[0] if d.volumes else None
        lines.append(f"  Volume: {vol.name} \N{RIGHTWARDS ARROW} {vol.mount_path}" if vol else "  Volume: (none)")
        for mm in d.api_model_mounts or []:
            pinned = f"{mm.api_model_id}@{mm.revision_id}" if mm.revision_id else mm.api_model_id
            lines.append(f"  Model Mount: {pinned} \N{RIGHTWARDS ARROW} {mm.mount_path}")
        storage = f" ┃ {d.storage}GB Storage" if d.storage else ""
        lines.append(f"  Resources: {d.cpu} core CPU ┃ {d.memory}GB Memory{storage}")

        if d.command:
            lines.append(f"  Command: {d.command}")
        if d.args:
            lines.append(f"  Args: {d.args}")
        if d.port != 8000:
            lines.append(f"  Port: {d.port}")
        if d.placement_group:
            lines.append(f"  Placement Group: {d.placement_group}")
        if d.regions:
            lines.append(f"  Regions: {', '.join(d.regions)}")
        shared_model = bool(d.api_model_name) and d.api_model_name != d.name
        if shared_model:
            lines.append(f"  Model: {d.api_model_name}")
        if d.traffic_weight is not None and (shared_model or d.traffic_weight != 100):
            lines.append(f"  Traffic Weight: {d.traffic_weight}")
        if d.health_check_path:
            lines.append(f"  Health Check Path: {d.health_check_path}")

        all_env = d.environment_variables or []
        if secret_list := [e for e in all_env if e.value_from_secret]:
            lines.append(f"  Secrets: {', '.join(s.name for s in secret_list)}")
        if env_list := [e for e in all_env if e.value and e.name != "TOGETHER_DEPLOYMENT_REVISION_ID"]:
            lines += ["  Environment Variables:", "    NAME                                     VALUE"]
            lines += [f"    {e.name:<40} {e.value}" for e in env_list]
        if d.replica_events:
            sorted_replicas = sorted(d.replica_events.items(), key=lambda item: item[1].image or "-", reverse=True)
            lines += ["", "Replica Events:"]
            for image, group in groupby(sorted_replicas, key=lambda item: item[1].image or "-"):
                lines.append(f"{self.short_image(image)}:")
                for rid, r in group:
                    if r.volume_preload_status and not r.volume_preload_completed_at:
                        lines.append(f"  {rid}: Volume Preloading")
                    elif r.replica_status == "Running" and r.replica_ready_since:
                        lines.append(f"  {rid}: Running, ready {_age(r.replica_ready_since)}")
                    else:
                        lines.append(f"  {rid}: {r.replica_status}")

        return "\n".join(lines) + "\n"


# == CLI ==

TomlConfigParameter = Annotated[
    Optional[str],
    Parameter(name=["-c", "--config"], help="Configuration file path"),
]


def _sync_together_from_config(config: CLIConfig) -> Together:
    client = Together(
        api_key=config.client.api_key,
        base_url=str(config.client.base_url),
        timeout=config.client.timeout,
        max_retries=config.client.max_retries,
    )
    client._client.headers.update(CLI_REQUEST_HEADERS)
    return client


def _async_twin(client: Together) -> AsyncTogether:
    """An async client with the settings of client, for requests made while files upload."""
    twin = AsyncTogether(
        api_key=client.api_key, base_url=client.base_url, timeout=client.timeout, max_retries=client.max_retries
    )
    twin._client.headers.update(CLI_REQUEST_HEADERS)
    return twin


def _print_json_cli_result(result: Any) -> None:
    if json_was_emitted() and result is None:
        return
    if result is None:
        emit_json({"ok": True})
        return
    if isinstance(result, str):
        emit_json({"ok": True, "message": result})
        return
    if isinstance(result, dict):
        emit_json(typing.cast("dict[str, Any]", result))
        return
    if hasattr(result, "json") and callable(result.json):
        body: Any = result.json()
        if isinstance(body, (dict, list)):
            emit_json(typing.cast(Any, body))
        else:
            emit_json({"ok": True, "result": body})
        return
    try:
        emit_json(json.loads(openapi_dumps(result)))
    except (TypeError, ValueError):
        emit_json({"ok": True, "message": str(result)})


def _print_cli_result(result: Any) -> None:
    if result is None:
        return
    if isinstance(result, str):
        console.print(result)
        return
    if hasattr(result, "json") and callable(result.json):
        console.print_json(openapi_dumps(result.json()).decode("utf-8"))
        return
    try:
        console.print_json(openapi_dumps(result).decode("utf-8"))
    except TypeError:
        console.print(str(result))


def _json_action(action: str, **fields: Any) -> dict[str, Any] | None:
    if not is_json_mode() or json_was_emitted():
        return None
    return {"ok": True, "action": action, **fields}


def _jig_fail(msg: str) -> typing.NoReturn:
    if is_json_mode():
        if not json_was_emitted():
            emit_json({"ok": False, "error": msg})
    else:
        console.print(f"[blue]Jig[/blue] [red]failed[/red]: {msg}")
    raise CliDiagnosticExit(msg)


def _asyncio_run_upload(coro: typing.Coroutine[typing.Any, typing.Any, None]) -> None:
    """Run async upload; safe when an event loop is already running (e.g. Cyclopts async launcher)."""
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        asyncio.run(coro)
    else:

        def _run_in_thread() -> None:
            asyncio.run(coro)

        with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
            pool.submit(_run_in_thread).result()


def _api_error_message(e: APIError) -> str:
    body = e.body
    if isinstance(body, dict):
        err = body.get("error", body)  # type: ignore[assignment]
        return str(err) if isinstance(err, str) else str(err.get("message", err))  # type: ignore[union-attr]
    return e.message


def _run_jig_cmd(config: CLIConfig, config_path: str | None, fn: Callable[[Jig], Any]) -> None:
    try:
        jig = Jig(_sync_together_from_config(config), config_path)
        if is_json_mode():
            with suppress_human_output():
                result = fn(jig)
            _print_json_cli_result(result)
        else:
            result = fn(jig)
            _print_cli_result(result)
    except CliDiagnosticExit as exc:
        if is_json_mode() and not json_was_emitted():
            emit_json({"ok": False, "error": str(exc) or "Command failed"})
        raise
    except (KeyboardInterrupt, SystemExit):
        raise
    except AuthenticationError:
        _jig_fail("Invalid or missing API key. Set TOGETHER_API_KEY or use --api-key.")
    except APIError as e:
        _jig_fail(_api_error_message(e))
    except JigError as e:
        _jig_fail(str(e))
    except Exception as e:
        if DEBUG:
            raise
        _jig_fail(f"{type(e).__name__}: {e}")


def init(
    *,
    config: CLIConfigParameter,
) -> None:
    """Initialize jig configuration."""
    _ = config
    # is_symlink: exists() is False for a dangling link, and write_text would follow it out of the tree
    if (pyproject := Path("pyproject.toml")).exists() or pyproject.is_symlink():
        if is_json_mode():
            emit_json(
                {
                    "ok": True,
                    "action": "init",
                    "path": "pyproject.toml",
                    "created": False,
                    "message": "pyproject.toml already exists",
                }
            )
            return
        console.print("pyproject.toml already exists")
        return

    content = """[project]
name = "my-model"
version = "0.1.0"
dependencies = ["torch", "transformers", "sprocket"]

[[tool.uv.index]]
name = "together-pypi"
url = "https://pypi.together.ai/"

[tool.uv.sources]
sprocket = { index = "together-pypi" }

[tool.jig.image]
python_version = "3.11"
system_packages = ["git", "libglib2.0-0"]
cmd = "python app.py"

[tool.jig.deploy]
description = "My model deployment"
gpu_type = "h100-80gb"
gpu_count = 1
"""
    pyproject.write_text(content)
    if is_json_mode():
        emit_json({"ok": True, "action": "init", "path": "pyproject.toml", "created": True})
        return
    console.print("""\N{CHECK MARK} Created pyproject.toml
  Edit the configuration and run 'jig deploy'""")


def dockerfile(jig: Jig) -> None:
    """Generate Dockerfile"""
    if not _dockerfile(jig.config):
        msg = f"{jig.config.image.dockerfile_path} exists and is not managed by jig. Remove or rename the file to allow jig to manage dockerfile."
        raise JigError(msg)


def build(jig: Jig, tag: str, warmup: bool, docker_args: str | None) -> None:
    """Build container image"""
    jig.build(tag, warmup, docker_args)


def push(jig: Jig, tag: str) -> None:
    """Push image to registry"""
    jig.push(tag)


def deploy(
    jig: Jig,
    tag: str,
    build_only: bool,
    warmup: bool,
    detach: bool,
    docker_args: str | None,
    existing_image: str | None,
) -> None:
    """Deploy model"""
    jig.deploy(tag, build_only, warmup, detach, docker_args, existing_image)


def status(jig: Jig, json_output: bool = False) -> Any:
    """Get deployment status"""
    raw = jig.api.with_raw_response.retrieve(jig.name)
    if json_output:
        return raw
    return jig.format_status(raw.parse())


def endpoint(jig: Jig) -> str:
    """Get deployment endpoint URL"""
    return f"https://api.together.ai/v1/deployment-request/{jig.config.deploy.model_name or jig.name}"


def logs(
    jig: Jig,
    follow: bool,
    replica_id: str | None,
    revision: str | None,
    version: str | None,
) -> str | None:
    """Get deployment logs"""
    return jig.follow_logs(replica_id, revision, version) if follow else jig.logs(replica_id, revision, version)


def destroy(jig: Jig) -> str:
    """Destroy deployment"""
    jig.api.destroy(jig.name)
    return f"\N{WASTEBASKET} Destroyed {jig.name}"


def submit(jig: Jig, prompt: str | None, payload: str | None, watch: bool) -> None:
    """Submit a job to the deployment"""
    jig.submit(prompt, payload, watch)


def job_status(jig: Jig, request_id: str) -> Any:
    """Get status of a specific job"""
    return jig.api.queue.with_raw_response.retrieve(model=jig.name, request_id=request_id)


def queue_status(jig: Jig) -> Any:
    """Get queue metrics for the deployment"""
    return jig.api.queue.with_raw_response.metrics(model=jig.name)


def list_deployments(jig: Jig) -> Any:
    """List all deployments"""
    return jig.api.with_raw_response.list()


def secrets_set(jig: Jig, name: str, value: str, description: str, ttl: str | None = None) -> dt | None:
    """Set a secret (create or update)"""
    return jig.set_secret(name, value, description, _parse_ttl(ttl) if ttl else None)


def secrets_unset(jig: Jig, name: str) -> None:
    """Remove a secret from local state"""
    jig.sync_secrets_from_deployment()
    try:
        del jig.state.secrets[name]
        jig.state.save()
        console.print(f"\N{CHECK MARK} Removed secret {name} from the deployment")
    except KeyError:
        if is_json_mode():
            raise JigError(f"Secret {name} is not set") from None
        console.print(f"\N{CROSS MARK} Secret {name} is not set")


def secrets_delete(jig: Jig, name: str) -> None:
    """Delete a secret and unset it locally"""
    jig.delete_secret(name)


def secrets_list(jig: Jig) -> None:
    """List all secrets with sync status"""
    prefix = f"{jig.name}-"

    local_secrets = set(jig.state.secrets.keys())
    remote_secrets: set[str] = set()
    # get all remote secrets then filter for this deployment
    for secret in jig.api.secrets.list().data or []:
        if (name := secret.name) and name.startswith(prefix):
            # strip prefix to get local name
            remote_secrets.add(name.removeprefix(prefix))

    if not local_secrets and not remote_secrets:
        console.print(f"\N{INFORMATION SOURCE} No secrets configured for deployment {jig.name}")
        return

    console.print(f"\N{INFORMATION SOURCE} Secrets for deployment {jig.name}:\n")

    for name in sorted(local_secrets | remote_secrets):
        in_local = name in local_secrets
        in_remote = name in remote_secrets

        if in_local and in_remote:
            status = "[green]synced[/green]"
        elif in_local:
            status = "[yellow]local only[/yellow]"
        else:
            status = "[yellow]remote only[/yellow]"

        console.print(f"  - {name} [{status}]")


def volumes_create(jig: Jig, name: str, source: Path) -> None:
    """Create a volume and upload files"""
    source_prefix = f"{name}/0"

    console.print(f"\N{ROCKET} Creating volume {name} with source prefix {source_prefix}")
    try:
        volume = jig.api.volumes.create(
            name=name, type="readOnly", content={"type": "files", "source_prefix": source_prefix}
        )
        console.print(f"\N{CHECK MARK} Volume created: {volume.id}")
    except APIError as e:
        if "already exists" in e.message:
            raise JigError(f"Volume {name} already exists, use 'jig volumes update' instead") from None
        raise JigError(f"Failed to create volume: {e}") from e

    try:
        _asyncio_run_upload(Uploader(jig.together).upload_files(source, source_prefix))
    except Exception as e:
        console.print(f"\N{CROSS MARK} Upload failed: {e}")
        console.print(f"\N{WASTEBASKET} Cleaning up volume {name}")
        cleanup_note = ""
        try:
            jig.api.volumes.delete(name)
        except Exception as cleanup_error:
            console.print(f"\N{WARNING SIGN} Failed to delete volume: {cleanup_error}")
            cleanup_note = f" Failed to delete volume: {cleanup_error}"
        if is_json_mode():
            # Status lines above are swallowed in JSON mode; keep the failure in the document.
            exit_with_message(
                f"Upload failed: {e}",
                error=f"Volume upload failed after the volume was created: {e}.{cleanup_note}".rstrip(),
                diagnostic="Volume upload failed after the volume was created",
            )
        raise CliDiagnosticExit("Volume upload failed after the volume was created") from None

    jig.prewarm(volume=name)


def _unreplaced(names: list[str], uploads: set[str]) -> list[str]:
    """The names that an upload of the files named uploads leaves alone.

    An upload replaces the file it overwrites and any file that clashes with it, since a path cannot be both a
    file and a directory.
    """
    upload_dirs = {parent.as_posix() for upload in uploads for parent in PurePosixPath(upload).parents}
    return [
        name
        for name in names
        if name not in uploads
        and name not in upload_dirs
        and not any(parent.as_posix() in uploads for parent in PurePosixPath(name).parents)
    ]


async def _copy_and_upload(jig: Jig, volume: Volume, source: Path, uploads: set[str], remote_prefix: str) -> None:
    """Put under remote_prefix the files of source, named uploads, and the files of the volume's current version that they do not replace.

    Object storage copies server-side the files it already has: the ones that stay, and the ones of source whose
    content the current version holds under any name. Only the rest are uploaded.
    """
    content = volume.content
    # the files of the current version, each with the hash of its content if it was uploaded with one
    hashes = {f.name: getattr(f, "content_hash", None) for f in (content and content.files) or [] if f.name}
    # a version that failed to sync lists only the files that made it
    if hashes and _status_of(volume)[0] == "failed":
        console.print("\N{WARNING SIGN}  The current version failed to sync: none of its files are kept")
        hashes = {}
    # file names are relative to the source prefix, which the API leaves out when it is empty
    current_prefix = (content and content.source_prefix) or ""
    kept = _unreplaced(list(hashes), uploads)
    if kept:
        console.print(f"\N{INFORMATION SOURCE} Keeping {len(kept)} unchanged files from the current version")
    by_hash = {content_hash: name for name, content_hash in hashes.items() if content_hash}
    already_stored: list[str] = []

    limit = asyncio.Semaphore(_COPY_CONCURRENCY)
    async with _async_twin(jig.together) as client:

        async def copy(name: str, destination: str) -> None:
            async with limit:
                await client.post(
                    "/v1/storage/copy",
                    body={"source": posixpath.join(current_prefix, name), "destination": destination},
                    cast_to=httpx.Response,
                    options={"timeout": _COPY_TIMEOUT},
                )

        async def stored(remote_path: str, content_hash: str) -> bool:
            if content_hash not in by_hash:
                return False
            await copy(by_hash[content_hash], remote_path)
            already_stored.append(remote_path)
            return True

        # the files that stay are copied while the new ones are hashed and uploaded: when one of these
        # fails, the event loop cancels the rest on its way out
        await asyncio.gather(
            *(copy(name, f"{remote_prefix}/{name}") for name in kept),
            Uploader(jig.together, stored).upload_files(source, remote_prefix),
        )
    if already_stored:
        console.print(
            f"\N{INFORMATION SOURCE} {len(already_stored)} of the {len(uploads)} files were already in the "
            "current version and were not uploaded again"
        )


def volumes_update(jig: Jig, name: str, source: Path) -> None:
    """Update a volume: upload the files in source and keep the rest of the current version"""
    uploads = set(local_files(source))
    if not uploads:
        raise JigError(f"No files found in {source}")

    try:
        volume = jig.api.volumes.retrieve(name, extra_query={"content_hashes": True})
    except NotFoundError:
        raise JigError(f"Volume {name} not found") from None

    # the API does not update a volume whose current version is still syncing: stop before uploading
    version = volume.current_version or 0
    if _status_of(volume)[0] in ("pending", "syncing"):
        raise JigError(
            f"Volume {name} version {version} is still syncing. Wait for it to finish, then update again. "
            f"Check status with: jig volumes describe --name {name}"
        )

    new_version = version + 1
    remote_prefix = f"{name}/{new_version}"

    console.print(f"\N{INFORMATION SOURCE} Uploading files for volume {name}")
    _asyncio_run_upload(_copy_and_upload(jig, volume, source, uploads, remote_prefix))

    console.print(f"\N{INFORMATION SOURCE} Updating volume {name}, version {new_version} from {source}")
    jig.api.volumes.update(name, content={"type": "files", "source_prefix": remote_prefix})
    console.print("\N{CHECK MARK} Volume updated successfully")

    jig.prewarm(volume=name)


def _s3_origin_content(uri: str, role_arn: str) -> Any:
    # `origin` and the volume status fields aren't in the generated SDK types yet. Unknown request keys
    # are sent as-is and unknown response fields are kept as model extras, hence the untyped access.
    return {"type": "files", "origin": {"s3": {"uri": uri, "role_arn": role_arn}}}


def _status_of(model: object) -> tuple[str, str | None]:
    return getattr(model, "status", None) or "ready", getattr(model, "status_message", None)


def volumes_create_from_s3(jig: Jig, name: str, uri: str, role_arn: str, watch: bool) -> None:
    """Create a volume whose files Together syncs from S3"""
    try:
        volume = jig.api.volumes.create(name=name, type="readOnly", content=_s3_origin_content(uri, role_arn))
    except APIError as e:
        if "already exists" in e.message:
            raise JigError(f"Volume {name} already exists, use 'jig volumes update' instead") from None
        raise
    console.print(f"\N{CHECK MARK} Created volume {name}")
    _follow_s3_sync(jig, name, volume.current_version or 0, watch)


def volumes_update_from_s3(jig: Jig, name: str, uri: str, role_arn: str, watch: bool) -> None:
    """Snapshot S3 into a new volume version"""
    try:
        volume = jig.api.volumes.update(name, content=_s3_origin_content(uri, role_arn))
    except NotFoundError:
        raise JigError(f"Volume {name} not found") from None
    console.print(f"\N{CHECK MARK} Updated volume {name} to version {volume.current_version}")
    _follow_s3_sync(jig, name, volume.current_version or 0, watch)


def _follow_s3_sync(jig: Jig, name: str, version: int, watch: bool) -> None:
    if not watch:
        console.print(
            f"\N{WARNING SIGN}  Files are syncing from S3. The volume can be mounted once it's ready.\n"
            f"   Check status with: [primary]jig volumes describe --name {name}[/primary]"
        )
        return

    started = time.monotonic()
    label = f"Syncing {name} v{version} from S3"
    try:
        with console.status(f"{label}...") as spinner:
            while True:
                volume = jig.api.volumes.retrieve(name, version=version)
                status, message = _status_of(volume)
                if status == "ready":
                    break
                if status == "failed":
                    raise JigError(f"Sync of volume {name} v{version} failed: {message}")
                files = (volume.content.files if volume.content else None) or []
                copied = sum(f.size or 0 for f in files) / 1e9
                spinner.update(f"{label}... {len(files)} files, {copied:.1f} GB ({_elapsed(started)})")
                time.sleep(2)
    except KeyboardInterrupt:
        console.print(f"\nStopped watching, the sync continues. Check status with: jig volumes describe --name {name}")
        sys.exit(130)
    console.print(f"\N{CHECK MARK} Volume {name} v{version} is ready ({_elapsed(started)})")
    jig.prewarm(volume=name)


def _elapsed(since: float) -> str:
    minutes, seconds = divmod(int(time.monotonic() - since), 60)
    return f"{minutes}m{seconds:02d}s" if minutes else f"{seconds}s"


def _volume_version_status(volume: Volume, version: int) -> tuple[str, str | None]:
    """Status of a volume version; versions from before statuses existed are ready."""
    if version == (volume.current_version or 0):
        return _status_of(volume)
    item = (volume.version_history or {}).get(str(version))
    if item is None:
        return "ready", None  # unknown versions are rejected by the deployment call itself
    return _status_of(item)


def volumes_delete(jig: Jig, name: str) -> None:
    """Delete a volume"""
    try:
        jig.api.volumes.delete(name)
    except NotFoundError:
        raise JigError(f"Volume {name} not found") from None
    console.print(f"\N{CHECK MARK} Deleted volume {name}")


def _optional_int(value: int | None) -> int | Omit:
    return value if value is not None else omit


def volumes_describe(jig: Jig, name: str, version: int | None = None) -> Any:
    """Describe a volume"""
    try:
        return jig.api.volumes.with_raw_response.retrieve(name, version=_optional_int(version))
    except NotFoundError:
        raise JigError(f"Volume {name} not found") from None


async def jig_volumes_list(
    after: AfterParameter = None,
    *,
    config: CLIConfigParameter,
) -> None:
    """List all volumes."""
    list_resp = await config.client.beta.jig.volumes.list()

    data, next_cursor = mock_pagination(list_resp.data or [], cursor_field="id", cursor=after)

    if config.json:
        console.print_json(openapi_dumps(list_resp).decode("utf-8"))
        return

    EMPTY_MESSAGE = "You don't have any volumes yet. To create your first volume run:\n  [dim]-[/dim] [primary]tg beta jig volumes create[/primary]"
    table = ListTable(title="Volumes", empty_message=EMPTY_MESSAGE)

    table.add_primary_column("ID")
    table.add_column("Name")
    table.add_column("Version")
    table.add_column("Status")
    table.add_column("Created At")
    table.add_column("Updated At")

    for volume in data:
        table.add_row(
            volume.id,
            volume.name,
            str(volume.current_version),
            _status_of(volume)[0],
            volume.created_at,
            volume.updated_at,
        )

    console.print(table)
    if next_cursor:
        console.print("\n[blue dim]To display the next page, run:[/blue dim]")
        console.print(f"  [dim]-[/dim] [white]tg beta jig volumes list --after {next_cursor}[/white]")


async def jig_volumes_describe(
    name: Annotated[str, Parameter(name="--name", help="Volume name")],
    volume_version: Annotated[
        Optional[int],
        Parameter(name="--volume-version", help="Volume version to describe"),
    ] = None,
    *,
    config: CLIConfigParameter,
) -> None:
    """Describe a volume."""
    try:
        vol = await config.client.beta.jig.volumes.retrieve(name, version=_optional_int(volume_version))
    except NotFoundError:
        _jig_fail(f"Volume {name} not found")
    else:
        console.print_json(openapi_dumps(vol).decode("utf-8"))


def dockerfile_cli(
    *,
    config: CLIConfigParameter,
    toml_config: TomlConfigParameter = None,
) -> None:
    """Generate Dockerfile."""

    def inner(jig: Jig) -> Any:
        dockerfile(jig)
        return _json_action("dockerfile", path=jig.config.image.dockerfile_path)

    _run_jig_cmd(config, toml_config, inner)


def build_cli(
    tag: Annotated[str, Parameter(help="Image tag")] = "latest",
    warmup: Annotated[bool, Parameter(help="Run warmup to build torch compile cache", negative=())] = False,
    docker_args: Annotated[
        Optional[str],
        Parameter(name="--docker-args", help="Extra args for docker build (or use DOCKER_BUILD_EXTRA_ARGS env)"),
    ] = None,
    *,
    config: CLIConfigParameter,
    toml_config: TomlConfigParameter = None,
) -> None:
    """Build container image."""

    def inner(jig: Jig) -> Any:
        build(jig, tag, warmup, docker_args)
        return _json_action("build", name=jig.name, tag=tag, image=jig.image(tag))

    _run_jig_cmd(config, toml_config, inner)


def push_cli(
    tag: Annotated[str, Parameter(help="Image tag")] = "latest",
    *,
    config: CLIConfigParameter,
    toml_config: TomlConfigParameter = None,
) -> None:
    """Push image to registry."""

    def inner(jig: Jig) -> Any:
        push(jig, tag)
        return _json_action("push", name=jig.name, tag=tag, image=jig.image(tag))

    _run_jig_cmd(config, toml_config, inner)


def deploy_cli(
    tag: Annotated[str, Parameter(help="Image tag")] = "latest",
    build_only: Annotated[bool, Parameter(help="Build and push only", negative=())] = False,
    warmup: Annotated[bool, Parameter(help="Run warmup to build torch compile cache", negative=())] = False,
    detach: Annotated[bool, Parameter(help="Do not wait for deployment to complete", negative=())] = False,
    docker_args: Annotated[
        Optional[str],
        Parameter(name="--docker-args", help="Extra args for docker build (or use DOCKER_BUILD_EXTRA_ARGS env)"),
    ] = None,
    image: Annotated[Optional[str], Parameter(name="--image", help="Use existing image (skip build/push)")] = None,
    *,
    config: CLIConfigParameter,
    toml_config: TomlConfigParameter = None,
) -> None:
    """Deploy model."""

    def inner(jig: Jig) -> Any:
        deploy(jig, tag, build_only, warmup, detach, docker_args, image)
        return _json_action("deploy", name=jig.name, tag=tag)

    _run_jig_cmd(config, toml_config, inner)


def status_cli(
    *,
    config: CLIConfigParameter,
    toml_config: TomlConfigParameter = None,
) -> None:
    """Get deployment status."""
    _run_jig_cmd(config, toml_config, lambda jig: status(jig, config.json))


def endpoint_cli(
    *,
    config: CLIConfigParameter,
    toml_config: TomlConfigParameter = None,
) -> None:
    """Get deployment endpoint URL."""

    def inner(jig: Jig) -> Any:
        url = endpoint(jig)
        if is_json_mode():
            return {"url": url}
        return url

    _run_jig_cmd(config, toml_config, inner)


def logs_cli(
    follow: Annotated[bool, Parameter(help="Follow log output", negative=())] = False,
    replica_id: Annotated[Optional[str], Parameter(name="--replica-id", help="Replica ID to filter logs")] = None,
    revision: Annotated[
        Optional[str],
        Parameter(name="--revision", help="Deployment revision UUID to filter logs"),
    ] = None,
    image_version: Annotated[
        Optional[str],
        Parameter(
            name="--image-version",
            help="Deployment image version (tag or last 4 characters of image digest) to filter logs",
        ),
    ] = None,
    *,
    config: CLIConfigParameter,
    toml_config: TomlConfigParameter = None,
) -> None:
    """Get deployment logs."""

    def inner(jig: Jig) -> Any:
        text = logs(jig, follow, replica_id, revision, image_version)
        if is_json_mode():
            return {"logs": text or ""}
        return text

    _run_jig_cmd(config, toml_config, inner)


def destroy_cli(
    *,
    config: CLIConfigParameter,
    toml_config: TomlConfigParameter = None,
) -> None:
    """Destroy deployment."""

    def inner(jig: Jig) -> Any:
        message = destroy(jig)
        if is_json_mode():
            return {"ok": True, "action": "destroy", "name": jig.name, "message": message}
        return message

    _run_jig_cmd(config, toml_config, inner)


def submit_cli(
    prompt: Annotated[Optional[str], Parameter(help="Job prompt")] = None,
    payload: Annotated[Optional[str], Parameter(help="Job payload JSON")] = None,
    watch: Annotated[bool, Parameter(help="Watch job status until completion", negative=())] = False,
    *,
    config: CLIConfigParameter,
    toml_config: TomlConfigParameter = None,
) -> None:
    """Submit a job to the deployment."""
    _run_jig_cmd(config, toml_config, lambda jig: submit(jig, prompt, payload, watch))


def job_status_cli(
    request_id: Annotated[str, Parameter(name="--request-id", help="Job request ID")],
    *,
    config: CLIConfigParameter,
    toml_config: TomlConfigParameter = None,
) -> None:
    """Get status of a specific job."""
    _run_jig_cmd(config, toml_config, lambda jig: job_status(jig, request_id))


def queue_status_cli(
    *,
    config: CLIConfigParameter,
    toml_config: TomlConfigParameter = None,
) -> None:
    """Get queue metrics for the deployment."""
    _run_jig_cmd(config, toml_config, queue_status)


def list_deployments_cli(
    *,
    config: CLIConfigParameter,
    toml_config: TomlConfigParameter = None,
) -> None:
    """List all deployments."""
    _run_jig_cmd(config, toml_config, list_deployments)


def secrets_set_cli(
    name: Annotated[str, Parameter(name="--name", help="Secret name")],
    value: Annotated[str, Parameter(name="--value", help="Secret value")],
    description: Annotated[str, Parameter(help="Secret description")] = "",
    ttl: Annotated[
        Optional[str],
        Parameter(help="Days until the secret expires and is deleted, between 1d and 14d, e.g. 7d. Optional"),
    ] = None,
    *,
    config: CLIConfigParameter,
    toml_config: TomlConfigParameter = None,
) -> None:
    """Set a secret (create or update)."""

    def inner(jig: Jig) -> Any:
        expires_at = secrets_set(jig, name, value, description, ttl)
        return _json_action("set", name=name, expires_at=expires_at)

    _run_jig_cmd(config, toml_config, inner)


def secrets_unset_cli(
    name: Annotated[str, Parameter(name="--name", help="Secret name to remove")],
    *,
    config: CLIConfigParameter,
    toml_config: TomlConfigParameter = None,
) -> None:
    """Remove a secret from local state."""

    def inner(jig: Jig) -> Any:
        secrets_unset(jig, name)
        return _json_action("unset", name=name)

    _run_jig_cmd(config, toml_config, inner)


def secrets_delete_cli(
    name: Annotated[str, Parameter(name="--name", help="Secret name to delete")],
    *,
    config: CLIConfigParameter,
    toml_config: TomlConfigParameter = None,
) -> None:
    """Delete a secret and unset it locally."""

    def inner(jig: Jig) -> Any:
        secrets_delete(jig, name)
        return _json_action("delete", name=name)

    _run_jig_cmd(config, toml_config, inner)


def secrets_list_cli(
    *,
    config: CLIConfigParameter,
    toml_config: TomlConfigParameter = None,
) -> None:
    """List all secrets with sync status."""

    def inner(jig: Jig) -> Any:
        if config.json:
            return jig.api.secrets.with_raw_response.list()
        secrets_list(jig)
        return None

    _run_jig_cmd(config, toml_config, inner)


_VolumeSourceParameter = Annotated[
    str, Parameter(name="--source", help="Local directory to upload, or s3://bucket/prefix to sync from")
]
_RoleArnParameter = Annotated[
    Optional[str],
    Parameter(name="--aws-oidc-role-arn", help="IAM role Together assumes via OIDC to read an s3:// source"),
]
_WatchParameter = Annotated[bool, Parameter(help="Wait until an s3:// source has finished syncing", negative=())]


def _local_volume_source(source: str, role_arn: str | None, watch: bool) -> Path | None:
    """The local directory to upload, or None for an s3:// source."""
    if source.startswith("s3://"):
        if not role_arn:
            _jig_fail("--aws-oidc-role-arn is required for s3:// sources")
        return None
    if role_arn or watch:
        _jig_fail("--aws-oidc-role-arn and --watch only apply to s3:// sources")
    path = Path(source)
    if not path.is_dir():
        _jig_fail(f"Not a directory: {source}")
    return path


def jig_volumes_create_cli(
    name: Annotated[str, Parameter(name="--name", help="Volume name")],
    source: _VolumeSourceParameter,
    aws_oidc_role_arn: _RoleArnParameter = None,
    watch: _WatchParameter = False,
    *,
    config: CLIConfigParameter,
    toml_config: TomlConfigParameter = None,
) -> None:
    """Create a volume from a local directory or S3."""
    if path := _local_volume_source(source, aws_oidc_role_arn, watch):

        def inner(jig: Jig) -> Any:
            volumes_create(jig, name, path)
            return _json_action("create", name=name, source=str(path))

        _run_jig_cmd(config, toml_config, inner)
    else:
        role_arn = aws_oidc_role_arn or ""

        def inner_s3(jig: Jig) -> Any:
            volumes_create_from_s3(jig, name, source, role_arn, watch)
            return _json_action("create", name=name, source=source)

        _run_jig_cmd(config, toml_config, inner_s3)


def jig_volumes_update_cli(
    name: Annotated[str, Parameter(name="--name", help="Volume name")],
    source: _VolumeSourceParameter,
    aws_oidc_role_arn: _RoleArnParameter = None,
    watch: _WatchParameter = False,
    *,
    config: CLIConfigParameter,
    toml_config: TomlConfigParameter = None,
) -> None:
    """Create a new volume version from a local directory or S3.

    A local directory holds the files to add or replace: the current version's other files are kept.
    """
    if path := _local_volume_source(source, aws_oidc_role_arn, watch):

        def inner(jig: Jig) -> Any:
            volumes_update(jig, name, path)
            return _json_action("update", name=name, source=str(path))

        _run_jig_cmd(config, toml_config, inner)
    else:
        role_arn = aws_oidc_role_arn or ""

        def inner_s3(jig: Jig) -> Any:
            volumes_update_from_s3(jig, name, source, role_arn, watch)
            return _json_action("update", name=name, source=source)

        _run_jig_cmd(config, toml_config, inner_s3)


def jig_volumes_delete_cli(
    name: Annotated[str, Parameter(name="--name", help="Volume name")],
    *,
    config: CLIConfigParameter,
    toml_config: TomlConfigParameter = None,
) -> None:
    """Delete a volume."""

    def inner(jig: Jig) -> Any:
        volumes_delete(jig, name)
        return _json_action("delete", name=name)

    _run_jig_cmd(config, toml_config, inner)


# == Helpers ==


def _image_is_warmed(image: str) -> bool:
    """True if the local daemon image carries the jig.warmed label set by _build_warm_image."""
    r = subprocess.run(
        ["docker", "image", "inspect", image, "--format", '{{index .Config.Labels "jig.warmed"}}'],
        capture_output=True,
        text=True,
    )
    return r.returncode == 0 and r.stdout.strip() == "true"


def _ensure_zstd_builder(name: str = "jig-zstd") -> str | None:
    """Return the name of a docker-container buildx builder, creating one if needed.

    The default 'docker' buildx driver pushes through the docker daemon, which on
    legacy (non-containerd) image stores silently downgrades zstd to gzip. A
    docker-container builder has its own buildkit instance and honors zstd.

    A new or existing under-sized builder gets a 50GB build cache when there's
    enough free disk, preserving any cached layers. Returns None if buildx is
    unavailable or the builder cannot be created.
    """

    def sh(*args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(args, capture_output=True, text=True)

    if os.getenv("JIG_DISABLE_BUILDX") or sh("docker", "buildx", "version").returncode != 0:
        return None

    marker = f'gckeepstorage = "{BUILDX_CACHE_KEEP_SIZE}"'
    exists = name in sh("docker", "buildx", "ls").stdout
    if exists and marker in sh("docker", "buildx", "inspect", name).stdout:
        return name  # already enlarged

    # Enlarge the cache to 50GB when buildx supports it and the disk has room.
    # gckeepstorage is the widest-compatible knob: newer BuildKit maps it to
    # reservedSpace, and with no custom gcpolicy it feeds the default GC keep-size.
    root = sh("docker", "info", "--format", "{{.DockerRootDir}}").stdout.strip()
    free = shutil.disk_usage(root if root and Path(root).exists() else "/").free
    enlarge = (
        "--buildkitd-config" in sh("docker", "buildx", "create", "--help").stdout
        and free >= BUILDX_CACHE_MIN_FREE_BYTES
    )
    if exists and not enlarge:
        return name  # can't/shouldn't enlarge; leave the existing builder as-is

    create = ["docker", "buildx", "create", "--name", name, "--driver", "docker-container"]
    if exists:
        sh("docker", "buildx", "rm", "--keep-state", name)  # keep cached layers
    with tempfile.TemporaryDirectory() as tmp:
        if enlarge:
            cfg = Path(tmp, "buildkitd.toml")  # buildx embeds this at create time
            cfg.write_text(f"[worker.oci]\n  gc = true\n  {marker}\n")
            if sh(*create, "--buildkitd-config", str(cfg)).returncode == 0:
                return name
    # No enlargement, or it failed: fall back to a default-size builder.
    return name if sh(*create).returncode == 0 else None
