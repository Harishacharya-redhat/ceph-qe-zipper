"""Cluster spec produced from a deployment context. Workflows consume this, not YAML."""

from __future__ import annotations

from dataclasses import dataclass, field

from constants.defaults import NodeRole
from framework.context.errors import ContextError
from framework.context.installer import InstallerSpec


@dataclass
class VolumeSpec:
    capacity_gb: int
    device: str = ""


@dataclass
class NodeSpec:
    id: str
    roles: tuple[NodeRole, ...]
    failure_group: int
    volumes: tuple[VolumeSpec, ...]
    instance_profile: str = ""
    hostname: str = ""
    private_ip: str = ""

    @property
    def name(self) -> str:
        """Toolkit node name. Hostname is filled after the VSI exists."""
        return self.hostname or self.id


@dataclass
class NsdSpec:
    device: str
    primary: str
    failure_group: int
    filesystem: str
    usage: str = "dataAndMetadata"
    secondary: str = ""


@dataclass
class FilesystemSpec:
    name: str
    mount: str
    data_replicas: int = 1
    metadata_replicas: int = 1
    # local = node-local disks (VPC shared-nothing); shared = dual-attached LUNs.
    nsd_access: str = "local"


@dataclass
class CesSpec:
    protocols: tuple[str, ...]
    address_count: int
    profile: str = ""
    addresses: tuple[str, ...] = ()


@dataclass
class ClientSpec:
    client_id: str
    infra: str
    os_profile: str
    count: int
    protocols: tuple[str, ...]
    # protocol = CES NFS/SMB/S3 client VSI; gpfs = Scale client join + POSIX.
    access: str = "protocol"


@dataclass
class GaneshaUpstreamSpec:
    """Source-build swap of the CES NFS server (services.ganesha.upstream)."""

    enabled: bool = False
    repo: str = "https://github.com/nfs-ganesha/nfs-ganesha.git"
    branch: str = "refs/heads/next"
    skip_cfg_mig: bool = True


@dataclass
class ClusterSpec:
    cluster_id: str
    nodes: tuple[NodeSpec, ...]
    filesystem: FilesystemSpec
    ces: CesSpec
    infra_profile: str
    os_profile: str
    scale_profile: str
    installer: InstallerSpec
    cluster_name: str = ""
    cluster_name_suffix: str = "_cluster"
    platform: str = "scale"
    infra: str = "ibm_cloud"
    ganesha: GaneshaUpstreamSpec = field(default_factory=GaneshaUpstreamSpec)
    resolved: dict[str, object] = field(default_factory=dict)

    def admin_node(self) -> NodeSpec:
        admins = [node for node in self.nodes if NodeRole.ADMIN in node.roles]
        if len(admins) != 1:
            raise ContextError(
                f"{self.cluster_id}: expected exactly one admin node, found {len(admins)}"
            )
        return admins[0]

    def protocol_nodes(self) -> tuple[NodeSpec, ...]:
        return tuple(node for node in self.nodes if NodeRole.PROTOCOL in node.roles)

    def resolved_cluster_name(self) -> str:
        if self.cluster_name:
            return self.cluster_name
        return f"{self.admin_node().name}{self.cluster_name_suffix}"

    def validate(self) -> None:
        from framework.context.validate import validate_cluster

        validate_cluster(self)


@dataclass
class EnvContext:
    env_name: str
    context_path: str
    clusters: dict[str, ClusterSpec]
    clients: dict[str, ClientSpec]

    def validate(self) -> None:
        from framework.context.validate import validate_env

        validate_env(self)
