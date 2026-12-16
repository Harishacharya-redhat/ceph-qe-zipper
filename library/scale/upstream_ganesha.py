"""Upstream NFS-Ganesha build, swap, and service management for Storage Scale.

Replaces IBM's CES-managed ``gpfs.nfs-ganesha`` RPMs with a source build of
upstream nfs-ganesha (branch ``next`` or a pinned tag) on the designated
Ganesha nodes, then starts the upstream daemon serving the same CES export
configuration.

Ported from the downstream CI flow (aravindrrh/cephci ``nfs_upstream_onecloud``
``upstream_gpfs_nfs_setup.py``) with the integration fixes discovered on the
RDU3 OCP-Virt validation cluster baked in:

- ``/run/ganesha`` created via tmpfiles.d (upstream daemon writes
  ``/run/ganesha/ganesha.pid``; IBM builds use a different path).
- systemd unit corrected for the upstream daemon: ``PIDFile=`` added for
  ``Type=forking`` tracking, ``RuntimeDirectory=`` removed (systemd deletes
  the runtime dir on a failed start, causing a crash loop).
- ``ganesha_cfg_mig`` (IBM config migration helper) patched to recognize the
  upstream ``nfs-ganesha-gpfs-<ver>`` package name in addition to
  ``gpfs.nfs-ganesha-gpfs-<ver>``.
- upstream ``ganesha.nfsd`` symlinked as ``gpfs.ganesha.nfsd`` so any
  CES/toolkit path checks still resolve.
"""

from __future__ import annotations

import logging
import re

from helpers.ssh import CommandRunner

logger = logging.getLogger(__name__)

GANESHA_RPMS_TO_EVICT = (
    "gpfs.nfs-ganesha",
    "gpfs.nfs-ganesha-gpfs",
    "gpfs.nfs-ganesha-utils",
)

BUILD_DEPS = (
    "git", "cmake", "rpm-build", "libacl-devel", "krb5-devel", "dbus-devel",
    "libblkid-devel", "libcap-devel", "libuuid-devel", "selinux-policy-devel",
    "libnsl2-devel", "libnfsidmap-devel", "libwbclient-devel",
    "userspace-rcu-devel", "sqlite-devel", "gcc", "gcc-c++", "make",
)

CMAKE_FLAGS = (
    "-DCMAKE_BUILD_TYPE=RelWithDebInfo",
    "-DUSE_FSAL_GPFS=ON",
    "-DUSE_DBUS=ON",
    "-D_MSPAC_SUPPORT=OFF",
)

# Fail-fast list; wait-for-it loops live in workflows, not the library.
EXPECTED_UNIT_FAILURE = "status=2"


class UpstreamGaneshaError(RuntimeError):
    """Raised when an upstream-ganesha step fails."""


class UpstreamGanesha:
    """Build and swap upstream ganesha on one host (run as root)."""

    def __init__(
        self,
        runner: CommandRunner,
        host: str,
        *,
        repo_url: str = "https://github.com/nfs-ganesha/nfs-ganesha.git",
        branch: str = "refs/heads/next",
        work_dir: str = "/tmp/nfs-ganesha",
    ) -> None:
        self._runner = runner
        self._host = host
        self._repo = repo_url
        self._branch = branch
        self._work = work_dir.rstrip("/")

    # ------------------------------------------------------------------ util
    def _run(self, argv: list[str], *, action: str = "") -> str:
        try:
            return self._runner.run(self._host, argv, action=action or "ganesha")
        except Exception as exc:  # noqa: BLE001 — wrap into domain error
            raise UpstreamGaneshaError(f"{action or 'command'} failed: {exc}") from exc

    def _bash(self, script: str, *, action: str = "") -> str:
        return self._run(["bash", "-lc", script], action=action)

    # ------------------------------------------------------------------ build
    def install_build_deps(self) -> str:
        """Install RPM build dependencies on the build host."""
        return self._bash(
            "dnf install -y " + " ".join(BUILD_DEPS),
            action="install build deps",
        )

    def clone_source(self) -> str:
        """Shallow-clone the upstream repo and sync the libntirpc submodule."""
        script = "\n".join(
            [
                f"mkdir -p {self._work}",
                f"cd {self._work}",
                "[ -d .git ] || git init -q .",
                f"git fetch --depth=1 {self._repo} {self._branch}",
                "git checkout -q -f FETCH_HEAD",
                "git submodule update --init --recursive",
            ]
        )
        return self._bash(script, action="clone upstream source")

    def build(self) -> str:
        """Configure with FSAL_GPFS + DBus and build the daemon + FSALs."""
        script = "\n".join(
            [
                f"cd {self._work}",
                "mkdir -p build && cd build",
                "cmake " + " ".join(CMAKE_FLAGS) + " ../src",
                f"make -j$(nproc)",
                "test -x ./ganesha.nfsd",
                "test -f ./FSAL/FSAL_GPFS/libfsalgpfs.so",
            ]
        )
        return self._bash(script, action="cmake + make")

    def package_rpms(self) -> str:
        """Build RPMs from the source tree (both x86_64 and noarch trees)."""
        script = "\n".join(
            [
                f"cd {self._work}/build",
                "make dist",
                "rpmbuild -ta --define \"_rpmdir $(pwd)\" *.tar.gz",
                "ls x86_64/*.rpm noarch/*.rpm >/dev/null",
            ]
        )
        return self._bash(script, action="rpmbuild")

    # ------------------------------------------------------------------ swap
    def stop_ces_nfs(self) -> str:
        """Stop CES-managed NFS so port 2049 and the D-Bus name are free.

        The pkill pattern is bracketed so it never matches this script's own
        command line (the classic pkill -f footgun: an unbracketed pattern
        matches the bash -lc wrapper carrying the same string, killing the
        session and surfacing as SSH exit -1).
        """
        script = "\n".join(
            [
                "(command -v mmces >/dev/null && mmces service disable nfs --force) || true",
                "systemctl stop nfs-ganesha 2>/dev/null || true",
                "pkill -9 -f 'ganesha[.]nfsd' 2>/dev/null || true",
                "sleep 2",
            ]
        )
        return self._bash(script, action="stop CES NFS")

    def evict_ibm_rpms(self) -> str:
        """Remove IBM ganesha RPMs (deps re-resolve against upstream builds)."""
        script = "rpm -e --nodeps " + " ".join(GANESHA_RPMS_TO_EVICT) + " 2>/dev/null || true"
        return self._bash(script, action="evict IBM ganesha RPMs")

    def install_upstream_rpms(self) -> str:
        """Install the built RPMs; selinux policy RPM lives in noarch/.

        The upstream RPM ships a stock example ganesha.conf and moves any
        existing one to ganesha.conf.rpmsave. CES's %include layout is the
        working configuration, so restore it right after install.
        """
        script = "\n".join(
            [
                f"cd {self._work}/build",
                "dnf install -y x86_64/nfs-ganesha-*.rpm x86_64/libntirpc-*.rpm noarch/*.rpm",
                "test -x /usr/bin/ganesha.nfsd",
                # RPM replaces a foreign ganesha.conf with the stock example;
                # restore the CES %include configuration from the rpmsave.
                "if [ -f /etc/ganesha/ganesha.conf.rpmsave ] && "
                "head -1 /etc/ganesha/ganesha.conf | grep -q 'Config Example'; then "
                "cp /etc/ganesha/ganesha.conf.rpmsave /etc/ganesha/ganesha.conf; "
                "echo restored-CES-config; fi",
            ]
        )
        return self._bash(script, action="install upstream RPMs")

    def bridge_binary_name(self) -> str:
        """Symlink ganesha.nfsd as gpfs.ganesha.nfsd for CES path checks."""
        return self._bash(
            "ln -sf /usr/bin/ganesha.nfsd /usr/bin/gpfs.ganesha.nfsd",
            action="binary name bridge",
        )

    # ------------------------------------------------- integration fixes
    def ensure_pid_dir(self) -> str:
        """Persistent /run/ganesha via tmpfiles.d (upstream pid-file path)."""
        script = "\n".join(
            [
                "mkdir -p /run/ganesha",
                "echo 'd /run/ganesha 0755 root root -' > /etc/tmpfiles.d/ganesha.conf",
                "systemd-tmpfiles --create /etc/tmpfiles.d/ganesha.conf",
            ]
        )
        return self._bash(script, action="ensure /run/ganesha")

    def fix_systemd_unit(self) -> str:
        """PIDFile for Type=forking; drop RuntimeDirectory (deleted on failure).

        Without PIDFile systemd cannot track the forked daemon; with
        RuntimeDirectory a failed start removes /run/ganesha and the next
        start dies on the pid file — a crash loop we hit on RDU3.

        Also comment StateDirectory=nfs/ganesha: on CES nodes
        /var/lib/nfs/ganesha is a symlink into the CES shared root
        (/ibm/&lt;fs&gt;/ha/nfs/ganesha), and systemd fails with
        238/STATE_DIRECTORY when it tries to set up that symlinked state
        dir in the unit's mount namespace.
        """
        script = "\n".join(
            [
                "UNIT=/usr/lib/systemd/system/nfs-ganesha.service",
                "[ -f \"$UNIT\" ] || { echo 'unit missing' >&2; exit 1; }",
                "sed -i '/^RuntimeDirectory=/d' \"$UNIT\"",
                "sed -i 's/^StateDirectory=nfs\\/ganesha/#StateDirectory=nfs\\/ganesha/' \"$UNIT\"",
                "grep -q '^PIDFile=' \"$UNIT\" || "
                "sed -i '/^Type=forking/a PIDFile=/run/ganesha/ganesha.pid' \"$UNIT\"",
                "systemctl daemon-reload",
            ]
        )
        return self._bash(script, action="fix systemd unit")

    def patch_cfg_mig(self) -> str:
        """Teach ganesha_cfg_mig the upstream package name (optional step).

        Only needed when the CES service must manage the daemon
        (mmces service start nfs). Direct systemd start does not need this.
        """
        script = "\n".join(
            [
                "F=/usr/lpp/mmfs/bin/ganesha_cfg_mig",
                "[ -f \"$F\" ] || { echo 'cfg_mig absent (CES not managing)'; exit 0; }",
                "[ -f \"$F.bak\" ] || cp -a \"$F\" \"$F.bak\"",
                "grep -q 'nfs-ganesha-gpfs-15' \"$F\" && exit 0",
                "sed -i 's/if \"gpfs.nfs-ganesha-gpfs\" not in line:/"
                "if (\"gpfs.nfs-ganesha-gpfs\" not in line) and "
                "(\"nfs-ganesha-gpfs-15\" not in line):/' \"$F\"",
            ]
        )
        return self._bash(script, action="patch ganesha_cfg_mig")

    # ------------------------------------------------------------------ start
    def start_and_verify(self) -> str:
        """Start the service and verify the daemon serves on 2049."""
        script = "\n".join(
            [
                "systemctl start nfs-ganesha",
                "sleep 5",
                "systemctl is-active nfs-ganesha",
                "ss -tln | grep -q ':2049 '",
                "ganesha.nfsd -v 2>/dev/null | grep -q 'NFS-Ganesha Release'",
            ]
        )
        return self._bash(script, action="start + verify upstream ganesha")

    def version(self) -> str:
        """Return the upstream daemon release string (e.g. 'V15.14')."""
        out = self._run(["ganesha.nfsd", "-v"])
        match = re.search(r"NFS-Ganesha Release\s*=\s*(\S+)", out)
        if not match:
            raise UpstreamGaneshaError(f"cannot parse ganesha version from: {out!r}")
        return match.group(1)

    # ------------------------------------------------------------- full flow
    def build_and_swap(self, *, skip_cfg_mig: bool = True) -> str:
        """End-to-end: deps → clone → build → RPM → evict → install → start."""
        self.install_build_deps()
        self.clone_source()
        self.build()
        self.package_rpms()
        self.stop_ces_nfs()
        self.evict_ibm_rpms()
        self.install_upstream_rpms()
        self.bridge_binary_name()
        self.ensure_pid_dir()
        self.fix_systemd_unit()
        if not skip_cfg_mig:
            self.patch_cfg_mig()
        self.start_and_verify()
        version = self.version()
        logger.info("upstream ganesha %s serving on %s", version, self._host)
        return version
