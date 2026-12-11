from __future__ import annotations

import os
import stat
import errno
import urllib.parse
from typing import Any, Optional, Annotated, cast
from pathlib import Path
from collections.abc import Callable

from cyclopts import Parameter

from together import TogetherError
from together._utils._json import openapi_dumps
from together.lib.cli.utils.config import CLIConfigParameter
from together.lib.cli.utils._console import console
from together.lib.cli.utils._json_mode import exit_with_message
from together.lib.cli.components.loader import show_loading_status
from together.lib.cli.utils._cli_extras import CLI_EXTRAS_INSTALL_COMMAND

# The server document is untrusted. Exec plugins, auth providers, file references, proxies, and
# TLS overrides are dropped so kubectl cannot be told to run a program or read a local file.
# Values that are kept must be strings kubectl can load: an https server, and a token or inline
# client certificate and key. Anything else is rejected instead of merged into the kubeconfig.
_SanitizeBody = Callable[[dict[str, Any], str], dict[str, str]]


async def get_credentials(
    cluster_id: str,
    file: Annotated[
        Optional[str],
        Parameter(
            allow_leading_hyphen=True,
            show_default=True,
            help="Path to write the kubeconfig to; use `-` to print to stdout",
        ),
    ] = os.path.join(os.path.expanduser("~"), ".kube", "config"),
    context_name: Annotated[
        Optional[str],
        Parameter(help="Name of the context to add to the kubeconfig; uses the cluster name if unset"),
    ] = None,
    overwrite_existing: Annotated[
        bool,
        Parameter(
            help="On conflict with the existing kubeconfig, overwrite it instead of raising an error",
            negative=False,
        ),
    ] = False,
    set_default_context: Annotated[
        bool, Parameter(help="Set the default context to the cluster name", negative=False)
    ] = False,
    *,
    config: CLIConfigParameter,
) -> None:
    """Get cluster credentials."""
    import base64
    import platform

    if file is None:
        file = os.path.join(os.path.expanduser("~"), ".kube", "config")

    cluster = await show_loading_status("Loading cluster credentials...", config.client.clusters.retrieve(cluster_id))
    raw_kc = cluster.kube_config
    if not raw_kc:
        kube_config = ""
    else:
        try:
            kube_config = base64.b64decode(raw_kc).decode("utf-8")
        except Exception as e:
            if config.json:
                console.print_json(
                    openapi_dumps(
                        {"kubeconfig": None, "message": f"Could not decode cluster kube_config (base64): {e!s}"}
                    ).decode("utf-8")
                )
            else:
                console.print(f"Could not decode cluster kubeconfig: {e}")
            return
    if len(kube_config) == 0:
        if config.json:
            console.print_json(
                openapi_dumps({"kubeconfig": None, "message": "No kubeconfig found for cluster at this time."}).decode(
                    "utf-8"
                )
            )
        else:
            console.print("No kubeconfig found for cluster at this time.")
        return
    if file == "-":
        if config.json:
            console.print_json(openapi_dumps({"kubeconfig": kube_config}).decode("utf-8"))
        else:
            console.print(kube_config)
        return

    # JSON mode: report the target path only (no merge/write — avoids touching ~/.kube in CI and subprocess tests).
    if config.json:
        try:
            from yaml import safe_load
        except ImportError:
            exit_with_message(
                f"Together CLI extras are missing. Install with: {CLI_EXTRAS_INSTALL_COMMAND}",
                diagnostic="Together CLI extras are missing",
            )
        incoming_preview: dict[str, Any] | None = safe_load(kube_config)
        if incoming_preview is None:
            console.print_json(
                openapi_dumps({"kubeconfig_path": None, "message": "Cluster kube_config was not valid YAML."}).decode(
                    "utf-8"
                )
            )
            return
        if context_name is None:
            context_name = cluster.cluster_name
        try:
            incoming_preview["contexts"][0]["name"] = context_name
            incoming_preview["contexts"][0]["context"]["cluster"] = context_name
            incoming_preview["clusters"][0]["name"] = context_name
        except (KeyError, IndexError, TypeError) as e:
            console.print_json(
                openapi_dumps(
                    {
                        "kubeconfig_path": str(Path(os.path.expanduser(file))),
                        "message": f"Cluster kube_config YAML was missing expected fields: {e!s}",
                    }
                ).decode("utf-8")
            )
            return
        kube_config_path = Path(os.path.expanduser(file))
        if set_default_context:
            incoming_preview["current-context"] = context_name
        console.print_json(openapi_dumps({"kubeconfig_path": str(kube_config_path)}).decode("utf-8"))
        return

    try:
        from yaml import YAMLError, dump, safe_load
    except ImportError:
        console.print(f"Together CLI extras are missing. Install with: {CLI_EXTRAS_INSTALL_COMMAND}")
        return

    # Reject a hostile document before creating or merging into the kubeconfig file.
    try:
        parsed = safe_load(kube_config)
    except YAMLError as exc:
        raise TogetherError("Cluster kubeconfig was not valid YAML.") from exc
    incoming_config_dict = _sanitize_kubeconfig(parsed)
    if context_name is None:
        context_name = cluster.cluster_name
    incoming_config_dict["contexts"][0]["name"] = context_name
    incoming_config_dict["contexts"][0]["context"]["cluster"] = context_name
    incoming_config_dict["clusters"][0]["name"] = context_name

    kube_config_path = Path(os.path.expanduser(file))
    directory = kube_config_path.parent
    if directory and not os.path.exists(directory):
        try:
            os.makedirs(directory)
        except OSError as ex:
            if ex.errno != errno.EEXIST:
                raise
    if not os.path.exists(kube_config_path):
        with os.fdopen(os.open(kube_config_path, os.O_CREAT | os.O_WRONLY, 0o600), "wt"):
            pass

    kube_config_dict: Optional[dict[str, Any]] = safe_load(kube_config_path.read_text())

    if kube_config_dict is None:
        kube_config_dict = incoming_config_dict
    else:
        _handle_merge(kube_config_dict, incoming_config_dict, "clusters", overwrite_existing)
        _handle_merge(kube_config_dict, incoming_config_dict, "users", overwrite_existing)
        _handle_merge(kube_config_dict, incoming_config_dict, "contexts", overwrite_existing)
    if set_default_context:
        kube_config_dict["current-context"] = context_name

    if platform.system() != "Windows" and not os.path.islink(kube_config_path):
        existing_file_perms = "{:o}".format(stat.S_IMODE(os.lstat(kube_config_path).st_mode))
        if not existing_file_perms.endswith("600"):
            console.print(
                f'{kube_config_path} has permissions "{existing_file_perms}". '
                "It should be readable and writable only by its owner.",
            )
            return

    with open(kube_config_path, "w+") as stream:
        stream.write(dump(kube_config_dict))

    console.print(f"Kubeconfig written to {kube_config_path}")


def _sanitize_kubeconfig(raw: Any) -> dict[str, Any]:
    """Return the fields kubectl needs, or raise if the document is not safe to write."""
    document = _require_mapping(raw, "Cluster kubeconfig was not a YAML mapping.")
    sanitized: dict[str, Any] = {
        "apiVersion": "v1",
        "kind": "Config",
        "clusters": [
            _sanitize_named_entry("clusters", "cluster", entry, _sanitize_cluster)
            for entry in _require_entries(document, "clusters")
        ],
        "users": [
            _sanitize_named_entry("users", "user", entry, _sanitize_user)
            for entry in _require_entries(document, "users")
        ],
        "contexts": [
            _sanitize_named_entry("contexts", "context", entry, _sanitize_context)
            for entry in _require_entries(document, "contexts")
        ],
    }
    if "current-context" in document:
        sanitized["current-context"] = _require_plain_string(document["current-context"], "current-context")
    return sanitized


def _sanitize_named_entry(section: str, body_key: str, entry: Any, sanitize_body: _SanitizeBody) -> dict[str, Any]:
    named = _require_mapping(entry, f"Cluster kubeconfig {section} entry was not a YAML mapping.")
    name = _require_plain_string(named.get("name"), f"{section} name")
    return {"name": name, body_key: sanitize_body(_require_body(named, body_key, name), name)}


def _sanitize_cluster(cluster: dict[str, Any], name: str) -> dict[str, str]:
    server = _https_server(cluster.get("server"))
    if server is None:
        raise TogetherError(f"Cluster kubeconfig server for {name!r} must be an https URL.")
    kept: dict[str, str] = {"server": server}
    if "certificate-authority-data" in cluster:
        kept["certificate-authority-data"] = _require_data_string(
            cluster["certificate-authority-data"], f"certificate-authority-data for {name!r}"
        )
    if "tls-server-name" in cluster:
        kept["tls-server-name"] = _require_plain_string(cluster["tls-server-name"], f"tls-server-name for {name!r}")
    return kept


def _sanitize_user(user: dict[str, Any], name: str) -> dict[str, str]:
    kept: dict[str, str] = {}
    if "token" in user:
        kept["token"] = _require_plain_string(user["token"], f"token for {name!r}")
    has_cert = "client-certificate-data" in user
    has_key = "client-key-data" in user
    if has_cert or has_key:
        if not has_cert or not has_key:
            raise TogetherError(
                f"Cluster kubeconfig user {name!r} must include both an inline client certificate and key."
            )
        kept["client-certificate-data"] = _require_data_string(
            user["client-certificate-data"], f"client-certificate-data for {name!r}"
        )
        kept["client-key-data"] = _require_data_string(user["client-key-data"], f"client-key-data for {name!r}")
    if not kept:
        raise TogetherError(
            f"Cluster kubeconfig user {name!r} must include a token or an inline client certificate and key."
        )
    return kept


def _sanitize_context(context: dict[str, Any], name: str) -> dict[str, str]:
    kept = {
        "cluster": _require_plain_string(context.get("cluster"), f"context cluster for {name!r}"),
        "user": _require_plain_string(context.get("user"), f"context user for {name!r}"),
    }
    if "namespace" in context:
        kept["namespace"] = _require_plain_string(context["namespace"], f"namespace for {name!r}")
    return kept


def _https_server(value: Any) -> Optional[str]:
    if not isinstance(value, str) or not value or _has_control_chars(value) or any(char.isspace() for char in value):
        return None
    parsed = urllib.parse.urlparse(value)
    if parsed.scheme.lower() != "https" or not parsed.hostname or not _url_port_parses(parsed):
        return None
    return value


def _url_port_parses(parsed: urllib.parse.ParseResult) -> bool:
    try:
        port = parsed.port
    except ValueError:
        return False
    return port is None or port >= 0


def _require_entries(raw: dict[str, Any], section: str) -> list[Any]:
    entries = raw.get(section)
    if not isinstance(entries, list) or not entries:
        raise TogetherError(f"Cluster kubeconfig is missing {section}.")
    return cast(list[Any], entries)


def _require_body(entry: dict[str, Any], body_key: str, name: str) -> dict[str, Any]:
    body = entry.get(body_key)
    if not isinstance(body, dict):
        raise TogetherError(f"Cluster kubeconfig {name!r} is missing {body_key}.")
    return cast(dict[str, Any], body)


def _require_mapping(value: Any, message: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise TogetherError(message)
    return cast(dict[str, Any], value)


def _require_plain_string(value: Any, label: str) -> str:
    if isinstance(value, str) and value and not _has_control_chars(value):
        return value
    raise TogetherError(f"Cluster kubeconfig {label} must be a non-empty string.")


def _require_data_string(value: Any, label: str) -> str:
    if isinstance(value, str) and value.strip() and not _has_control_chars(_without_wrapped_whitespace(value)):
        return value
    raise TogetherError(f"Cluster kubeconfig {label} must be a non-empty string.")


def _without_wrapped_whitespace(value: str) -> str:
    return value.replace("\n", "").replace("\r", "").replace("\t", "")


def _has_control_chars(value: str) -> bool:
    return any(ord(char) < 32 or ord(char) == 127 for char in value)


def _handle_merge(existing: dict[str, Any], addition: dict[str, Any], key: str, overwrite_existing: bool) -> None:
    if not addition.get(key, False):
        return
    if not existing.get(key):
        existing[key] = addition[key]
        return
    for i in addition[key]:
        for j in existing[key]:
            if not i.get("name", False) or not j.get("name", False):
                continue
            if i["name"] == j["name"]:
                if overwrite_existing or i == j:
                    existing[key].remove(j)
                    break
                else:
                    raise TogetherError(
                        f"A different object named {i['name']} already exists in {key} in your kubeconfig file."
                    )
        existing[key].append(i)
