# tests/upstream — Upstream NFS-Ganesha suites

Live suites that verify and exercise an **upstream** nfs-ganesha build
serving the CES export of a Storage Scale cluster deployed by ceph-zypper.

## Activation

These tests auto-skip unless the deployment context enabled the upstream
swap:

```yaml
# deployments/infra/scale/<your-context>.yaml
services:
  ces:
    profile: ces-default
    protocols: [nfs]
    address_count: 3
  ganesha:
    upstream:
      enabled: true
      branch: refs/heads/next   # or a pinned tag
      repo: https://github.com/nfs-ganesha/nfs-ganesha.git
```

The deploy flow builds upstream ganesha (branch/tag above) on each
protocol node, evicts the IBM `gpfs.nfs-ganesha` RPMs, applies the
integration fixes (pid dir, systemd unit, optional cfg_mig patch), and
records the result in `run.yaml`:

```yaml
upstream_ganesha:
  enabled: true
  versions: {n1: V15.14, n2: V15.14, n3: V15.14}
```

## Run

```bash
ceph-zypper run-tests \
  --context deployments/infra/scale/scale-ocpvirt-ces-upstream.yaml \
  --env-name my-env \
  -m "upstream"
```

## Suites

| File | What it covers |
|---|---|
| `test_ganesha_swap.py` | Swap verification: upstream binary serving, IBM RPMs evicted, port 2049 up, clean journal since start |
| `test_upstream_nfs.py` | Workloads: cthon-style write/read sizes, 1000-file metadata storm, 8×50MB parallel IO, flock contention, SHA-256 integrity |

## Marker contract

- `upstream` — only runs after an upstream swap (auto-skips otherwise)
- `workload` — IO/protocol exercising (longer-running)
- Combined with existing `scale`, `nfs`, `ces` markers for filtering

## Known integration fixes (baked into the workflow)

The library (`library/scale/upstream_ganesha.py`) carries fixes for the
issues found while validating on RDU3 OCP-Virt:

1. `/run/ganesha` via tmpfiles.d — upstream daemon's pid-file dir
2. systemd unit: `PIDFile=` added, `RuntimeDirectory=` removed
3. `ganesha.nfsd` symlinked as `gpfs.ganesha.nfsd`
4. optional `ganesha_cfg_mig` patch when CES manages the service
