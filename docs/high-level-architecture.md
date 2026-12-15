# Architecture

`ceph-zypper` turns a deployment context YAML into a live IBM Storage Scale cluster (IBM Cloud VPC or OCP Virt), runs pytest against it, then tears the env down by name prefix.

One `ClusterSpec` drives install. HA is data on that spec (node roles, CES count, NSD access, replicas) — not a second code path. Layers and import rules: [MODULES.md](../MODULES.md). Workflow map: [workflows/README.md](../workflows/README.md). Toolkit verb order: [scale-install.md](scale-install.md).

## System layers

How a CLI invocation moves through the tree:

```mermaid
flowchart TB
  subgraph entry ["Entry"]
    OP["Operator / CI"]
    CLI["cli<br/>ceph-zypper deploy | run-tests | teardown"]
  end

  subgraph control ["Control plane"]
    CTX["framework.context<br/>load YAML + profiles → ClusterSpec"]
    DEP["framework.platforms.scale.deployer<br/>orchestrates one env"]
  end

  subgraph work ["Workflows"]
    INFRA["workflows.infra<br/>provision / teardown cloud"]
    SCALE["workflows.scale<br/>bootstrap · toolkit · CES · clients"]
  end

  subgraph verbs ["Library"]
    LIB["library.scale.SpectrumScale<br/>one argv list per documented verb"]
    CLOUD["library.ibmcloud / library.ocpvirt<br/>cloud APIs"]
  end

  subgraph edge ["Execution"]
    SSH["helpers.ssh.CommandRunner<br/>SSH to admin and peers"]
    NODES["Scale nodes + CES clients"]
  end

  OP --> CLI --> CTX --> DEP
  DEP --> INFRA
  DEP --> SCALE
  INFRA --> CLOUD
  SCALE --> LIB --> SSH --> NODES
  CLOUD --> NODES
```

| Layer | Responsibility |
|-------|----------------|
| CLI | Parse flags; call deploy / run-tests / teardown |
| Framework | Build `ClusterSpec`; orchestrate the env lifecycle |
| Workflows | Ordered steps (provision → install → pin CES → clients) |
| Library | Scale verbs and cloud SDKs — no shell strings |
| Helpers | SSH runner used by every remote command |

## End-to-end lifecycle

```mermaid
flowchart LR
  subgraph phase1 ["1. Deploy"]
    D1["Context YAML"] --> D2["Provision VMs"] --> D3["Install Scale"] --> D4["run.yaml"]
  end

  subgraph phase2 ["2. Test"]
    T1["run-tests<br/>--env-name"] --> T2["Pytest + fixtures<br/>read run.yaml"]
  end

  subgraph phase3 ["3. Teardown"]
    X1["teardown --level all"] --> X2["Delete {env}-* resources<br/>by cloud tags / name prefix"]
  end

  phase1 --> phase2 --> phase3
```

Artifacts live under `work/context/{env-name}/` (`run.yaml`, logs, artifacts). Teardown does **not** trust that file as inventory — it finds cloud resources by `{env-name}-` prefix and tags. See [inventory-and-teardown.md](inventory-and-teardown.md).

## Deploy sequence

What `ceph-zypper deploy` does, step by step. Provision fills private IPs, hostnames, NSD devices, and CES addresses on the spec; `execute_toolkit` will not run until those endpoints exist.

```mermaid
sequenceDiagram
  autonumber
  actor Op as Operator
  participant CLI as ceph-zypper
  participant FW as framework.deployer
  participant Cloud as Cloud provider
  participant Boot as workflows.scale.bootstrap
  participant Kit as workflows.scale.toolkit
  participant SSH as CommandRunner
  participant Admin as Admin node

  Op->>CLI: deploy --context … --env-name …
  CLI->>FW: deploy_environment(EnvContext)

  opt --fresh
    FW->>Cloud: teardown_infra({env}-*)
  end

  FW->>Cloud: preflight + provision_cluster
  Cloud-->>FW: nodes, volumes, CES pool IPs
  FW->>FW: apply_endpoints(ClusterSpec)

  FW->>Boot: prepare_nodes
  Boot->>SSH: RHSM, dnf prereqs, mesh SSH
  SSH->>Admin: configure peers

  FW->>Boot: stage_installer
  Boot->>SSH: copy + silent install
  SSH->>Admin: resolve spectrumscale path

  FW->>Kit: execute_toolkit
  Kit->>SSH: spectrumscale / mm* argv lists
  SSH->>Admin: setup → install → deploy → CES / FS

  FW->>FW: join GPFS clients (if any)
  FW-->>CLI: write work/context/{env}/run.yaml
  CLI-->>Op: deploy complete
```

After toolkit deploy, the same path pins CES addresses to protocol nodes, optionally creates the lab S3 account/bucket, applies filesystem replicas when configured, then joins any `access: gpfs` clients. Detail: [scale-install.md](scale-install.md), [ces-protocols.md](ces-protocols.md).

## High availability

HA is fields on the spec — the same deployer runs one-node and multi-node layouts:

- Several protocol nodes and the same number of CES addresses
- Each NSD has a primary; a secondary (`-s`) is added only when `filesystem.nsd_access: shared` (dual-attach disks). IBM Cloud VPC uses `local` (shared-nothing): primary only, with filesystem replicas across failure groups (applied after deploy via `mmchfs` / `mmrestripefs`)
- Quorum and manager roles are explicit in the HA example contexts

Live tests skip unless `run-tests` passed `--zypper-env-name`.
