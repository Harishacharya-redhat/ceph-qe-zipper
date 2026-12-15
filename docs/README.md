# docs

| File | Contents |
|------|----------|
| [getting-started.md](getting-started.md) | Operator vs developer install; first deploy |
| [storage-scale.md](storage-scale.md) | What Storage Scale is, editions, and how clients use it |
| [high-level-architecture.md](high-level-architecture.md) | Layers, lifecycle, and deploy sequence (Mermaid) |
| [scale-install.md](scale-install.md) | Toolkit verb order |
| [inventory-and-teardown.md](inventory-and-teardown.md) | Tags and teardown levels |
| [ces-protocols.md](ces-protocols.md) | NFS, SMB, and S3 |
| [zgw-rgw-nsfs-install.md](zgw-rgw-nsfs-install.md) | Manual ZGW / RGW NSFS build and bring-up (not CES NooBaa) |
| [s3-test-coverage.md](s3-test-coverage.md) | CES S3 built/pending tracker + what each test evaluates |
| [s3-ces-s3-inventory.md](s3-ces-s3-inventory.md) | Full ces_s3 test_id inventory → zypper status |

## Keeping docs current

Docs are a priority, not a follow-up. Update the pages above (and package READMEs) in the **same change** as the code. Mapping and review expectations: [CONTRIBUTING.md](../CONTRIBUTING.md#documentation-priority). Agent rule: [`.cursor/rules/docs-readme-sync.mdc`](../.cursor/rules/docs-readme-sync.mdc).
