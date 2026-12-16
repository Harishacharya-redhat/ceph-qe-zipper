"""Scale platform deploy and teardown drivers."""

from __future__ import annotations

import logging
from dataclasses import replace
from pathlib import Path

from framework.context.models import ClusterSpec, EnvContext
from framework.context.run_manifest import env_work_root, write_run_manifest
from helpers.authorized_keys import inject_authorized_keys, precheck_public_keys
from helpers.preflight import preflight_before_provision
from helpers.ssh import CommandRunner, ParamikoRunner, RecordingRunner
from library.ibmcloud.fake import FakeCloudProvider
from library.ibmcloud.provider import CloudProvider
from library.ibmcloud.ssh_keys import ibm_ssh_key_names
from library.ibmcloud.vpc_api import IbmVpcProvider
from library.ocpvirt.api import OcpVirtProvider
from library.ocpvirt.credentials import load_public_key_lines
from workflows.infra.ibm_cloud.provision import apply_endpoints, provision_cluster
from workflows.infra.ibm_cloud.teardown import teardown_infra
from workflows.scale.bootstrap import prepare_nodes, stage_installer
from workflows.scale.gpfs_client import join_gpfs_clients
from library.scale.upstream_ganesha import UpstreamGanesha
from workflows.scale.hosts import ces_host_lines, ensure_host_lines
from workflows.scale.toolkit import execute_toolkit
from workflows.scale.upstream_ganesha import swap_upstream_ganesha

logger = logging.getLogger(__name__)


def deploy_environment(
    env: EnvContext,
    *,
    work_dir: Path,
    provider: CloudProvider | None = None,
    runner: CommandRunner | None = None,
    dry_run: bool = False,
    fresh: bool = False,
    ssh_private_key: str = "",
    ssh_public_keys: list[str] | None = None,
) -> Path:
    """Provision nodes, install Scale, run the toolkit, and write run.yaml.

    Default continues an env: matching node/IP names are reused. ``fresh=True``
    deletes resources named ``{env}-*`` first, then creates everything new.
    Supports ``infra: ibm_cloud`` (VPC VSIs) and ``infra: ocpvirt`` (KubeVirt VMs).
    """
    if len(env.clusters) != 1:
        raise ValueError("v1 deploy supports exactly one cluster per context")
    cluster_id = next(iter(env.clusters))
    spec = env.clusters[cluster_id]
    if dry_run:
        spec.installer = _stub_installer(spec.installer)
    cloud_provider = provider or _default_provider(
        spec, dry_run=dry_run, ssh_public_keys=ssh_public_keys
    )
    key = ssh_private_key or str(spec.resolved.get("ssh_private_key") or "")
    # Fail before any cloud create if configured local .pub paths are missing.
    operator_keys = _precheck_operator_ssh_keys(spec, key, ssh_public_keys)
    ssh = runner or _default_runner(key, dry_run=dry_run)

    if fresh:
        logger.info(
            "Fresh deploy: tearing down existing resources for env=%s before create",
            env.env_name,
        )
        teardown_infra(env.env_name, cloud_provider)

    cloud_ids = preflight_before_provision(
        env,
        cluster_id,
        cloud_provider,
        dry_run=dry_run,
        ssh_private_key=key,
    )
    provisioned = provision_cluster(
        env,
        cluster_id,
        cloud_provider,
        cloud=cloud_ids,
        reuse=not fresh,
    )
    apply_endpoints(spec, provisioned)
    if operator_keys:
        hosts = [node.private_ip for node in provisioned.nodes if node.private_ip]
        hosts.extend(client.private_ip for client in provisioned.clients if client.private_ip)
        inject_authorized_keys(hosts, operator_keys, ssh)
    prepare_nodes(spec, ssh)
    # Clients also need CES names resolvable when mounting by hostname (or debugging).
    client_ips = [client.private_ip for client in provisioned.clients if client.private_ip]
    ces_lines = ces_host_lines(spec.ces.addresses)
    if client_ips and ces_lines:
        ensure_host_lines(client_ips, ces_lines, ssh, what="Client CES /etc/hosts")
    stage_installer(spec, ssh)
    execute_toolkit(spec, ssh)
    join_gpfs_clients(spec, provisioned, ssh)
    swap_upstream_ganesha(spec, ssh, dry_run=dry_run)

    root = env_work_root(work_dir, env.env_name)
    manifest = root / "run.yaml"
    s3_meta = spec.resolved.get("s3")
    write_run_manifest(
        manifest,
        env_name=env.env_name,
        context_path=env.context_path,
        provisioned=provisioned,
        protocols=spec.ces.protocols,
        filesystem_mount=spec.filesystem.mount,
        s3=s3_meta if isinstance(s3_meta, dict) else None,
    )
    if spec.ganesha.enabled:
        from framework.context.run_manifest import patch_run_manifest

        versions: dict[str, str] = {}
        if dry_run:
            versions = {node.name: "V<upstream>" for node in spec.protocol_nodes()}
        else:
            for node in spec.protocol_nodes():
                if node.private_ip:
                    g = UpstreamGanesha(ssh, node.private_ip)
                    versions[node.name] = g.version()
        swap_result: dict = {"enabled": True, "versions": versions}
        patch_run_manifest(manifest, "upstream_ganesha", swap_result)
        logger.info("Recorded upstream ganesha in run manifest: %s", swap_result)
    logger.info("Wrote run manifest %s", manifest)
    return manifest


def teardown_environment(
    env_name: str,
    *,
    level: str,
    provider: CloudProvider | None = None,
    dry_run: bool = False,
    infra: str = "ibm_cloud",
    ibm: dict | None = None,
    os_cfg: dict | None = None,
    api_key: str = "",
    ocpvirt: dict | None = None,
    ocpvirt_auth: dict | None = None,
) -> None:
    """Tear down by level. `all` deletes cloud resources named with the env prefix."""
    if level in {"ces", "scale"}:
        logger.warning(
            "Level %s requires a live Scale cluster; only logging for now. "
            "Use --level all to delete cloud resources.",
            level,
        )
        return
    if provider is not None:
        cloud = provider
    elif dry_run:
        cloud = FakeCloudProvider()
    elif infra == "ocpvirt":
        cloud = _ocpvirt_provider(ocpvirt or {}, ocpvirt_auth or {}, ssh_public_keys=None)
    else:
        cloud = IbmVpcProvider(ibm or {}, os_cfg or {}, api_key)
    teardown_infra(env_name, cloud)


def _configured_operator_key_paths(
    spec: ClusterSpec,
    ssh_public_keys: list[str] | None,
) -> list[str]:
    configured: list[str] = []
    raw = spec.resolved.get("ssh_authorized_keys") or []
    if isinstance(raw, list):
        configured.extend(str(item) for item in raw if str(item).strip())
    elif raw:
        configured.append(str(raw))
    for path in ssh_public_keys or []:
        if path and path not in configured:
            configured.append(path)
    return configured


def _precheck_operator_ssh_keys(
    spec: ClusterSpec,
    ssh_private_key: str,
    ssh_public_keys: list[str] | None,
) -> list[str]:
    """Ensure every configured local .pub exists before cloud provisioning."""
    configured = _configured_operator_key_paths(spec, ssh_public_keys)
    lines = precheck_public_keys(configured=configured, private_key=ssh_private_key)
    if not lines:
        if spec.infra == "ocpvirt":
            logger.info(
                "No local SSH public keys configured; ocpvirt cloud-init uses password "
                "auth (root/passwd) until keys are injected"
            )
        else:
            ibm = spec.resolved.get("ibm_cloud")
            key_names = "ci-user-rsa-fips"
            if isinstance(ibm, dict):
                try:
                    key_names = ", ".join(ibm_ssh_key_names(ibm))
                except ValueError:
                    key_names = str(ibm.get("ssh_key_name") or key_names)
            logger.info(
                "No local SSH public keys configured; VSIs keep only IBM Cloud keys: %s",
                key_names,
            )
    return lines


def _stub_installer(package):
    location = package.location or "nfs.example:/export/storage-scale"
    filename = package.filename or "Storage_Scale_Developer-stub-install"
    return replace(package, location=location, filename=filename)


def _default_provider(
    spec: ClusterSpec,
    *,
    dry_run: bool,
    ssh_public_keys: list[str] | None = None,
) -> CloudProvider:
    if dry_run:
        return FakeCloudProvider()
    if spec.infra == "ocpvirt":
        ocp = spec.resolved.get("ocpvirt")
        if not isinstance(ocp, dict):
            raise ValueError("resolved ocpvirt profile is required")
        auth = {
            "token": str(spec.resolved.get("ocpvirt_token") or ""),
            "ssl_ca_cert": str(spec.resolved.get("ocpvirt_ssl_ca_cert") or ""),
            "certificate_authority_data": str(
                spec.resolved.get("ocpvirt_certificate_authority_data") or ""
            ),
        }
        return _ocpvirt_provider(ocp, auth, ssh_public_keys=ssh_public_keys, spec=spec)
    ibm = spec.resolved.get("ibm_cloud")
    os_cfg = spec.resolved.get("os")
    if not isinstance(ibm, dict) or not isinstance(os_cfg, dict):
        raise ValueError("resolved ibm_cloud and os profiles are required")
    api_key = str(spec.resolved.get("api_key") or "")
    if not api_key:
        raise ValueError(
            "IBM Cloud api_key missing; copy accounts.ibm_qe.ibmcloud.api_key "
            "into configs/credentials.yaml"
        )
    return IbmVpcProvider(ibm, os_cfg, api_key)


def _ocpvirt_provider(
    ocp: dict,
    auth: dict,
    *,
    ssh_public_keys: list[str] | None,
    spec: ClusterSpec | None = None,
) -> OcpVirtProvider:
    token = str(auth.get("token") or "")
    if not token:
        raise ValueError(
            "ocpvirt token missing; set ocpvirt.token or "
            "globals.ocpvirt-credentials.token in configs/credentials.yaml"
        )
    key_paths: list[str] = []
    if spec is not None:
        raw = spec.resolved.get("ssh_authorized_keys") or []
        if isinstance(raw, list):
            key_paths.extend(str(item) for item in raw if str(item).strip())
    for path in ssh_public_keys or []:
        if path and path not in key_paths:
            key_paths.append(path)
    return OcpVirtProvider(
        ocp,
        token=token,
        ssh_authorized_keys=load_public_key_lines(key_paths),
        ssl_ca_cert=str(auth.get("ssl_ca_cert") or ""),
        certificate_authority_data=str(auth.get("certificate_authority_data") or ""),
    )


def _default_runner(ssh_private_key: str, *, dry_run: bool) -> CommandRunner:
    if dry_run:
        return RecordingRunner()
    key = ssh_private_key or str(Path("~/.ssh/id_rsa").expanduser())
    return ParamikoRunner(key)
