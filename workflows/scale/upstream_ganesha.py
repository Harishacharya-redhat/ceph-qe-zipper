"""Deploy-time workflow: build and swap upstream NFS-Ganesha on Scale nodes.

Runs after the standard toolkit deploy has produced a working CES NFS
cluster. For each protocol node, replace IBM's ganesha with an upstream
build and record the result in the run manifest so
``@pytest.mark.upstream`` tests activate.

Enabled by the deployment context:

.. code-block:: yaml

   services:
     ces:
       profile: ces-default
       protocols: [nfs]
       address_count: 3
     ganesha:
       upstream:
         enabled: true
         branch: refs/heads/next     # or a tag like refs/tags/V4.10
         repo: https://github.com/nfs-ganesha/nfs-ganesha.git
"""

from __future__ import annotations

import logging

from framework.context.models import ClusterSpec
from helpers.ssh import CommandRunner
from library.scale.upstream_ganesha import UpstreamGanesha

logger = logging.getLogger(__name__)


def ganesha_nodes(spec: ClusterSpec) -> tuple:
    """Nodes that run the NFS protocol service (CES protocol role)."""
    return spec.protocol_nodes()


def swap_upstream_ganesha(
    spec: ClusterSpec,
    runner: CommandRunner,
    *,
    manifest: dict | None = None,
    dry_run: bool = False,
) -> dict:
    """Build + swap upstream ganesha on all protocol nodes.

    Writes ``upstream_ganesha`` into ``manifest`` (the run.yaml dict) when
    provided so the test fixtures can activate the upstream marker.
    """
    config = spec.ganesha
    if not config.enabled:
        logger.info("upstream ganesha not enabled in context; skipping swap")
        return {}

    nodes = ganesha_nodes(spec)
    if not nodes:
        raise ValueError("no protocol-role nodes found for upstream ganesha")

    versions: dict[str, str] = {}
    for node in nodes:
        if dry_run:
            # RecordingRunner cannot emulate a source build; record a stub version.
            versions[node.name] = "V<upstream>"
            continue
        g = UpstreamGanesha(
            runner,
            node.private_ip,
            repo_url=config.repo,
            branch=config.branch,
        )
        logger.info("building upstream ganesha on %s (%s)", node.name, node.private_ip)
        versions[node.name] = g.build_and_swap(skip_cfg_mig=config.skip_cfg_mig)

    result = {"enabled": True, "versions": versions}
    if isinstance(manifest, dict):
        manifest["upstream_ganesha"] = result
    logger.info("upstream ganesha swapped: %s", versions)
    return result
