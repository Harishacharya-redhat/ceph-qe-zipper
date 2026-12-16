"""Load a deployment context and merge it with profiles."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml

from constants.defaults import NSD_ACCESS, NodeRole
from framework.context.errors import ContextError
from framework.context.installer import resolve_installer
from framework.context.models import (
    CesSpec,
    ClientSpec,
    ClusterSpec,
    EnvContext,
    FilesystemSpec,
    GaneshaUpstreamSpec,
    NodeSpec,
    VolumeSpec,
)
from library.ibmcloud.ssh_keys import ibm_ssh_key_names
from library.ocpvirt.credentials import ocpvirt_auth, resolve_ocpvirt_namespace
from library.os.releases import subscription_repos_for_os
from library.os.subscription import RhsmSpec

ROOT = Path(__file__).resolve().parents[2]

_IBM_KEYS = ("region", "vpc_name", "subnet_name", "security_group", "zone")
_OCPVIRT_KEYS = ("server", "namespace", "storage_class", "network")
_OS_KEYS = ("family", "package_manager", "major", "image_name")
_SCALE_KEYS = (
    "version",
    "installer_source",
    "cluster_name_suffix",
    "volume_name",
    "mount",
)
_INSTALLER_SOURCES = ("nfs", "http", "local")
_SUPPORTED_INFRA = ("ibm_cloud", "ocpvirt")


def configuration_path(path: str | Path | None = None) -> Path:
    return Path(path) if path else ROOT / "configs" / "configuration.yaml"


def infra_path(configuration: str | Path | None = None) -> Path:
    """Sibling ``infra.yaml`` next to the active configuration file."""
    return configuration_path(configuration).with_name("infra.yaml")


def load_profiles(configuration: str | Path | None = None) -> dict[str, Any]:
    """
    Load ``configuration.yaml`` and merge sibling ``infra.yaml`` (if present).

    Infra wins on key conflicts within a section (e.g. ``ocpvirt`` tenants).
    """
    config_file = configuration_path(configuration)
    profiles = _read_yaml(config_file)
    infra_file = infra_path(config_file)
    if not infra_file.is_file():
        return profiles
    infra = _read_yaml(infra_file)
    for section, block in infra.items():
        if not isinstance(block, dict):
            continue
        existing = profiles.get(section)
        if not isinstance(existing, dict):
            profiles[section] = dict(block)
        else:
            profiles[section] = _deep_merge_maps(existing, block)
    return profiles


def load_env_context(
    context_file: str | Path,
    *,
    env_name: str,
    configuration: str | Path | None = None,
    credentials: str | Path | None = None,
    scale_profile: str = "",
    ocpvirt_namespace: str = "",
    installer_export: str = "",
    installer_filename: str = "",
    installer_source: str = "",
) -> EnvContext:
    """Merge context YAML with profiles. Missing credentials do not fail a release profile."""
    context_path = Path(context_file)
    raw_context = _read_yaml(context_path)
    profiles = load_profiles(configuration)
    secrets = _load_credentials(credentials)
    body = _mapping(raw_context.get("context"), "context")
    clusters_raw = _mapping(body.get("clusters"), "context.clusters")
    clients_raw = body.get("clients") or {}
    if not isinstance(clients_raw, dict):
        raise ContextError("context.clients must be a mapping")

    resolved_ns = resolve_ocpvirt_namespace(ocpvirt_namespace, secrets)
    clusters: dict[str, ClusterSpec] = {}
    for cluster_id, raw in clusters_raw.items():
        clusters[str(cluster_id)] = _cluster(
            str(cluster_id),
            _mapping(raw, cluster_id),
            profiles,
            secrets,
            scale_profile_override=scale_profile,
            ocpvirt_namespace=resolved_ns,
            installer_export=installer_export,
            installer_filename=installer_filename,
            installer_source=installer_source,
        )
    clients = {
        str(client_id): _client(str(client_id), _mapping(raw, client_id), profiles)
        for client_id, raw in clients_raw.items()
    }
    env = EnvContext(
        env_name=env_name,
        context_path=str(context_path),
        clusters=clusters,
        clients=clients,
    )
    env.validate()
    return env


def validate_shipped_configs(root: Path | None = None) -> None:
    """Load every shipped deployment context. Used by pre-commit and CI."""
    repo = root or ROOT
    config = repo / "configs" / "configuration.yaml"
    deploy_root = repo / "deployments"
    contexts = sorted(deploy_root.glob("infra/scale/*.yaml"))
    if not contexts:
        raise ContextError(f"no deployment contexts under {deploy_root}")
    for context in contexts:
        load_env_context(context, env_name="shipped", configuration=config, credentials=None)


def _cluster(
    cluster_id: str,
    raw: dict[str, Any],
    profiles: dict[str, Any],
    secrets: dict[str, Any],
    *,
    scale_profile_override: str = "",
    ocpvirt_namespace: str = "",
    installer_export: str = "",
    installer_filename: str = "",
    installer_source: str = "",
) -> ClusterSpec:
    os_profile = _required_str(raw, "os_profile", cluster_id)
    scale_profile = scale_profile_override or _required_str(raw, "scale_profile", cluster_id)
    infra = str(raw.get("infra") or "ibm_cloud")
    if infra not in _SUPPORTED_INFRA:
        raise ContextError(f"{cluster_id}: infra must be one of {_SUPPORTED_INFRA}, got {infra!r}")
    if ocpvirt_namespace:
        if infra != "ocpvirt":
            raise ContextError(
                f"{cluster_id}: --ocpvirt-namespace requires infra: ocpvirt, got {infra!r}"
            )
        infra_profile = ocpvirt_namespace
    else:
        infra_profile = _required_str(raw, "infra_profile", cluster_id)
    ibm: dict[str, Any] = {}
    ocpvirt: dict[str, Any] = {}
    if infra == "ibm_cloud":
        ibm = _profile(profiles, "ibm_cloud", infra_profile, _IBM_KEYS)
        try:
            ibm_ssh_key_names(ibm)
        except ValueError as exc:
            raise ContextError(f"{infra_profile}: {exc}") from exc
    else:
        ocpvirt = _profile(profiles, "ocpvirt", infra_profile, _OCPVIRT_KEYS)
        _validate_ocpvirt_ces(ocpvirt, infra_profile)
    os_cfg = _profile(profiles, "os", os_profile, _OS_KEYS)
    scale = _profile(profiles, "scale", scale_profile, _SCALE_KEYS)
    if scale["installer_source"] not in _INSTALLER_SOURCES:
        raise ContextError(f"{scale_profile}: installer_source must be one of {_INSTALLER_SOURCES}")
    installer = resolve_installer(
        scale,
        scale_profile,
        secrets,
        export_override=installer_export,
        filename_override=installer_filename,
        source_override=installer_source,
    )
    if os_cfg["package_manager"] not in ("dnf", "yum", "zypper"):
        raise ContextError(f"{os_profile}: package_manager must be dnf, yum, or zypper")

    services = _mapping(raw.get("services") or {}, f"{cluster_id}.services")
    ces_raw = _mapping(services.get("ces") or {}, f"{cluster_id}.services.ces")
    ces_profile_name = str(ces_raw.get("profile") or "")
    if ces_profile_name:
        _profile(profiles, "ces", ces_profile_name, ())
    filesystem_raw = _mapping(raw.get("filesystem") or {}, f"{cluster_id}.filesystem")
    nodes = tuple(
        _node(item, cluster_id) for item in _list(raw.get("nodes"), f"{cluster_id}.nodes")
    )
    filesystem = FilesystemSpec(
        name=str(filesystem_raw.get("name") or scale["volume_name"]),
        mount=str(filesystem_raw.get("mount") or scale["mount"]),
        data_replicas=int(filesystem_raw.get("data_replicas", 1)),
        metadata_replicas=int(filesystem_raw.get("metadata_replicas", 1)),
        nsd_access=_nsd_access(filesystem_raw, cluster_id),
    )
    protocols = tuple(str(item) for item in ces_raw.get("protocols") or ())
    if "address_count" in ces_raw:
        address_count = int(ces_raw["address_count"])
    else:
        address_count = 0
    ces = CesSpec(
        protocols=protocols,
        address_count=address_count,
        profile=ces_profile_name,
    )
    ganesha_raw = _mapping(services.get("ganesha") or {}, f"{cluster_id}.services.ganesha")
    upstream_raw = ganesha_raw.get("upstream") or {}
    if not isinstance(upstream_raw, dict):
        upstream_raw = {}
    ganesha = GaneshaUpstreamSpec(
        enabled=bool(upstream_raw.get("enabled", False)),
        repo=str(upstream_raw.get("repo") or "https://github.com/nfs-ganesha/nfs-ganesha.git"),
        branch=str(upstream_raw.get("branch") or "refs/heads/next"),
        skip_cfg_mig=bool(upstream_raw.get("skip_cfg_mig", True)),
    )
    ocp_auth = ocpvirt_auth(secrets) if infra == "ocpvirt" else {}
    ssh_private = _ssh_private_key(secrets)
    if infra == "ocpvirt" and ocp_auth.get("private_key_path") and not ssh_private:
        ssh_private = ocp_auth["private_key_path"]
    return ClusterSpec(
        cluster_id=cluster_id,
        nodes=nodes,
        filesystem=filesystem,
        ces=ces,
        infra_profile=infra_profile,
        os_profile=os_profile,
        scale_profile=scale_profile,
        installer=installer,
        cluster_name=str(raw.get("cluster_name") or ""),
        cluster_name_suffix=str(scale["cluster_name_suffix"]),
        platform=str(raw.get("platform") or "scale"),
        infra=infra,
        ganesha=ganesha,
        resolved={
            "ibm_cloud": ibm,
            "ocpvirt": ocpvirt,
            "os": os_cfg,
            "scale": scale,
            "credentials": bool(secrets),
            "api_key": _ibm_api_key(secrets, ibm) if ibm else "",
            "ocpvirt_token": ocp_auth.get("token", ""),
            "ocpvirt_ssl_ca_cert": ocp_auth.get("ssl_ca_cert", ""),
            "ocpvirt_certificate_authority_data": ocp_auth.get("certificate_authority_data", ""),
            "ssh_private_key": ssh_private,
            "ssh_authorized_keys": _ssh_authorized_keys(secrets),
            "rhsm": _resolve_rhsm(os_cfg, os_profile, secrets),
        },
    )


def _nsd_access(filesystem_raw: dict[str, Any], cluster_id: str) -> str:
    """
    Disk attachment model for NSD ``-s``.

    Explicit ``filesystem.nsd_access`` wins. Default is ``local`` (shared-nothing /
    IBM Cloud VPC): primary-only NSDs. Set ``shared`` when the same LUN is visible
    on a secondary server.
    """
    raw = filesystem_raw.get("nsd_access")
    if raw is None or raw == "":
        return "local"
    value = str(raw).strip().lower()
    if value not in NSD_ACCESS:
        raise ContextError(
            f"{cluster_id}: filesystem.nsd_access must be one of {NSD_ACCESS}, got {value!r}"
        )
    return value


def _node(raw: object, cluster_id: str) -> NodeSpec:
    item = _mapping(raw, f"{cluster_id}.nodes[]")
    node_id = _required_str(item, "id", cluster_id)
    try:
        roles = tuple(
            NodeRole(str(role)) for role in _list(item.get("roles") or [], f"{node_id}.roles")
        )
    except ValueError as exc:
        raise ContextError(f"{node_id}: unknown role ({exc})") from exc
    volumes_raw = _mapping(item.get("data_volumes") or {}, f"{node_id}.data_volumes")
    count = int(volumes_raw.get("count", 0))
    capacity = int(volumes_raw.get("capacity_gb", 0))
    if count and capacity < 1:
        raise ContextError(f"{node_id}: data_volumes.capacity_gb must be >= 1")
    volumes = tuple(VolumeSpec(capacity_gb=capacity) for _ in range(count))
    return NodeSpec(
        id=node_id,
        roles=roles,
        failure_group=int(item.get("failure_group", 1)),
        volumes=volumes,
        instance_profile=str(item.get("instance_profile") or ""),
    )


def _client(client_id: str, raw: dict[str, Any], profiles: dict[str, Any]) -> ClientSpec:
    os_profile = _required_str(raw, "os_profile", client_id)
    _profile(profiles, "os", os_profile, _OS_KEYS)
    protocols = tuple(str(item) for item in raw.get("protocols") or ())
    access_raw = str(raw.get("access") or "").strip().lower()
    if access_raw:
        access = access_raw
    elif protocols:
        access = "protocol"
    else:
        access = "protocol"
    return ClientSpec(
        client_id=client_id,
        infra=str(raw.get("infra") or ""),
        os_profile=os_profile,
        count=int(raw.get("count", 0)),
        protocols=protocols,
        access=access,
    )


def _profile(
    profiles: dict[str, Any],
    section: str,
    name: str,
    required: tuple[str, ...],
) -> dict[str, Any]:
    block = _mapping(profiles.get(section), f"profiles.{section}")
    selected = _resolve_profile(block, section, name)
    missing = [key for key in required if key not in selected]
    if missing:
        raise ContextError(f"{section}.{name} missing keys: {', '.join(missing)}")
    return selected


def _resolve_profile(
    block: dict[str, Any],
    section: str,
    name: str,
    *,
    _stack: tuple[str, ...] = (),
) -> dict[str, Any]:
    """
    Load ``section.name``, optionally merging ``extends: <base>``.

    Nested mappings (e.g. ``datasources``) are deep-merged. After merge, string
    values may use ``{namespace}`` (filled from the resolved ``namespace``).
    """
    if name not in block:
        raise ContextError(f"unknown {section} profile {name!r}")
    if name in _stack:
        cycle = " -> ".join((*_stack, name))
        raise ContextError(f"{section} profile extends cycle: {cycle}")
    selected = dict(_mapping(block[name], f"{section}.{name}"))
    parent_name = selected.pop("extends", None)
    if parent_name is not None:
        parent = _resolve_profile(
            block,
            section,
            str(parent_name),
            _stack=(*_stack, name),
        )
        selected = _deep_merge_maps(parent, selected)
    return _expand_profile_placeholders(selected)


def _deep_merge_maps(base: dict[str, Any], overlay: dict[str, Any]) -> dict[str, Any]:
    merged = dict(base)
    for key, value in overlay.items():
        if key in merged and isinstance(merged[key], dict) and isinstance(value, dict):
            merged[key] = _deep_merge_maps(merged[key], value)
        else:
            merged[key] = value
    return merged


def _expand_profile_placeholders(profile: dict[str, Any]) -> dict[str, Any]:
    namespace = str(profile.get("namespace") or "")
    if not namespace:
        return profile

    def _expand(value: object) -> object:
        if isinstance(value, str):
            return value.replace("{namespace}", namespace)
        if isinstance(value, dict):
            return {str(k): _expand(v) for k, v in value.items()}
        if isinstance(value, list):
            return [_expand(item) for item in value]
        return value

    return {str(k): _expand(v) for k, v in profile.items()}


def load_ibm_runtime(
    *,
    configuration: str | Path | None = None,
    credentials: str | Path | None = None,
    infra_profile: str = "qe_eu_scale",
    os_profile: str = "rhel9-default",
) -> tuple[dict[str, Any], dict[str, Any], str]:
    """Return (ibm_cloud, os, api_key) for teardown without a full context load."""
    profiles = load_profiles(configuration)
    secrets = _load_credentials(credentials)
    ibm = _profile(profiles, "ibm_cloud", infra_profile, _IBM_KEYS)
    os_cfg = _profile(profiles, "os", os_profile, _OS_KEYS)
    return ibm, os_cfg, _ibm_api_key(secrets, ibm)


def load_ocpvirt_runtime(
    *,
    configuration: str | Path | None = None,
    credentials: str | Path | None = None,
    infra_profile: str = "",
) -> tuple[dict[str, Any], dict[str, str]]:
    """Return (ocpvirt profile, auth dict) for teardown without a full context load."""
    profiles = load_profiles(configuration)
    secrets = _load_credentials(credentials)
    profile = resolve_ocpvirt_namespace(infra_profile, secrets)
    if not profile:
        raise ContextError(
            "ocpvirt profile required: --ocpvirt-namespace, credentials "
            "ocpvirt.namespace, or context infra_profile"
        )
    ocp = _profile(profiles, "ocpvirt", profile, _OCPVIRT_KEYS)
    return ocp, ocpvirt_auth(secrets)


def _validate_ocpvirt_ces(ocpvirt: dict[str, Any], infra_profile: str) -> None:
    pool = ocpvirt.get("ces_ip_pool")
    start = ocpvirt.get("ces_ip_start")
    if pool is None and not start:
        raise ContextError(
            f"ocpvirt.{infra_profile}: set ces_ip_pool or ces_ip_start for CES addresses"
        )
    if pool is not None and not isinstance(pool, list):
        raise ContextError(f"ocpvirt.{infra_profile}: ces_ip_pool must be a list")


def _load_credentials(path: str | Path | None) -> dict[str, Any]:
    if path is None:
        candidate = ROOT / "configs" / "credentials.yaml"
        if not candidate.is_file():
            return {}
        path = candidate
    file_path = Path(path)
    if not file_path.is_file():
        return {}
    loaded = _read_yaml(file_path)
    return loaded if isinstance(loaded, dict) else {}


def _ibm_api_key(secrets: dict[str, Any], ibm: dict[str, Any]) -> str:
    profile = str(ibm.get("credential_profile") or "ibm_qe")
    accounts = secrets.get("accounts")
    if isinstance(accounts, dict):
        account = accounts.get(profile)
        if isinstance(account, dict):
            cloud = account.get("ibmcloud")
            if isinstance(cloud, dict) and cloud.get("api_key"):
                return str(cloud["api_key"])
    cloud = secrets.get("ibmcloud")
    if isinstance(cloud, dict) and cloud.get("api_key"):
        return str(cloud["api_key"])
    return ""


def _ssh_private_key(secrets: dict[str, Any]) -> str:
    value = secrets.get("ssh_private_key")
    return str(value) if value else ""


def _ssh_authorized_keys(secrets: dict[str, Any]) -> list[str]:
    """Local .pub paths to install on every VSI for operator laptop access."""
    value = secrets.get("ssh_authorized_keys")
    if value is None:
        value = secrets.get("ssh_public_keys")
    if value is None:
        return []
    if isinstance(value, str):
        return [value] if value.strip() else []
    if isinstance(value, list):
        return [str(item) for item in value if str(item).strip()]
    raise ContextError("ssh_authorized_keys must be a string or list of paths")


def _resolve_rhsm(
    os_cfg: dict[str, Any],
    os_profile: str,
    secrets: dict[str, Any],
) -> RhsmSpec:
    """Merge os.subscription with credentials rhel_subscription."""
    block = os_cfg.get("subscription")
    if block is None:
        return RhsmSpec(enabled=False)
    if not isinstance(block, dict):
        raise ContextError(f"{os_profile}: subscription must be a mapping")
    enabled = bool(block.get("enabled", False))
    repos_raw = block.get("repos")
    if repos_raw is None and enabled:
        try:
            repos = subscription_repos_for_os(os_cfg)
        except (TypeError, ValueError, FileNotFoundError) as exc:
            raise ContextError(
                f"{os_profile}: cannot resolve RHSM repos from configs/os "
                f"(set subscription.repos, release:, or major): {exc}"
            ) from exc
    elif repos_raw is None:
        repos = ()
    elif isinstance(repos_raw, list):
        repos = tuple(str(item) for item in repos_raw if str(item).strip())
    else:
        raise ContextError(f"{os_profile}: subscription.repos must be a list")
    creds = secrets.get("rhel_subscription")
    creds_map = creds if isinstance(creds, dict) else {}
    return RhsmSpec(
        enabled=enabled,
        org_id=str(creds_map.get("org_id") or block.get("org_id") or ""),
        activation_key=str(creds_map.get("activation_key") or ""),
        username=str(creds_map.get("username") or ""),
        password=str(creds_map.get("password") or ""),
        repos=repos,
        auto_attach=bool(block.get("auto_attach", True)),
        serverurl=str(creds_map.get("serverurl") or block.get("serverurl") or ""),
        baseurl=str(creds_map.get("baseurl") or block.get("baseurl") or ""),
    )


def _read_yaml(path: Path) -> dict[str, Any]:
    if not path.is_file():
        raise ContextError(f"file not found: {path}")
    with path.open(encoding="utf-8") as handle:
        loaded = yaml.safe_load(handle)
    return _mapping(loaded, str(path))


def _mapping(value: object, label: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise ContextError(f"{label} must be a mapping")
    return value


def _list(value: object, label: str) -> list[object]:
    if not isinstance(value, list):
        raise ContextError(f"{label} must be a list")
    return value


def _required_str(raw: dict[str, Any], key: str, label: str) -> str:
    value = raw.get(key)
    if not isinstance(value, str) or not value:
        raise ContextError(f"{label}: {key} is required")
    return value
