---
type: concept
title: "Where the chart came from"
description: "The chart's lineage and the upgrade path from earlier deployment shapes, for operators who did not start here."
resource: "https://github.com/honua-io/honua-helm/blob/trunk/honua/Chart.yaml"
tags: [migration, upgrades, history]
---
# Migration: from `honua-server/infrastructure/helm/honua` to `honua-io/honua-helm`

This page captures where the chart came from, the value-contract continuity
operators can rely on after the split, and the smoke commands used for chart
contract changes.

## Origin

The Honua chart was previously vendored inside the server repository at
`honua-server/infrastructure/helm/honua/`. It moved to `honua-io/honua-helm`
under [honua-server PR #336](https://github.com/honua-io/honua-server/pull/336),
which is also the import reference for this repo's first two commits:

- `2e68ac3` - `chore: initial import from honua-server (#336)`
- `c9c92c2` - `ci: add initial workflows after monorepo split (#336)`

The `infrastructure/helm/` tree in `honua-server` is no longer the source of
truth. It was retired in the `docs: remove stale and migrated artifacts after
repo split` change on the server side.

## Where to file chart issues

File chart issues, RFCs, and discussion in **`honua-io/honua-helm`**:

- Issues: <https://github.com/honua-io/honua-helm/issues>
- Discussions: <https://github.com/honua-io/honua-helm/discussions>

Issues filed against `honua-server` for chart concerns will be redirected here.
Server image, runtime, and migration concerns continue to belong in
`honua-server`.

## Value-contract continuity

The values surface was preserved across the split. Operators upgrading from an
in-monorepo deployment do **not** need value migrations within chart `0.x`.
The stable keys are:

- `image.*`
- `service.*`
- `ingress.*`
- `config.env.*`
- `secret.env.*`
- `extraEnv`
- `extraEnvFrom`
- `postgresql.*` (Bitnami subchart, dev only)

The chart values contract is documented in `docs/values-contract.md` and
enforced where Helm can validate it through `honua/values.schema.json` and
template guards.

Required runtime environment keys:

- `ConnectionStrings__DefaultConnection`
- `HONUA_ADMIN_PASSWORD` with at least 16 characters, including uppercase,
  lowercase, digit, and special characters
- A managed key provider with distinct retained keys for the ring and saved connections.
  See [Managed wrapping keys](values-contract.md#managed-wrapping-keys).

For chart-managed secrets, Helm validates required runtime keys through
template guards during rendering. For existing-secret mode, Helm validates that
a source is named, but the external Secret contents must be validated by the
operator or release lane.

## Upgrade path from a monorepo install

If your existing release was installed from
`honua-server/infrastructure/helm/honua`, switch to this chart:

```bash
git clone https://github.com/honua-io/honua-helm
helm upgrade --install honua ./honua-helm/honua \
  -f your-existing-values.yaml
```

> **The chart is not published to a registry yet.** `release.yml` packages and
> pushes to `oci://ghcr.io/honua-io/charts/honua` on a `chart-v*` tag, and no such
> tag has been cut - the OCI reference refuses even an anonymous pull token today.
> Install from a checkout until the first release. When it lands, the same upgrade
> works as `helm upgrade --install honua oci://ghcr.io/honua-io/charts/honua
> --version X.Y.Z` after `helm registry login ghcr.io`.

No value-key changes are required within chart `0.x`. Pin `image.digest` (or a
dated `nightly-YYYYMMDD-aot` `image.tag`) to an immutable server image. No `v*`
server release tag has been cut either, so `vX.Y.Z-aot` has no value to
substitute yet - use a digest, or a dated `nightly-YYYYMMDD-aot` tag. Published
chart packages stamp `image.digest`, clear `image.tag`, and set
`image.pullPolicy: IfNotPresent` at package time; see
[`../RELEASING.md`](../RELEASING.md).

## Redis removed

Honua Server no longer uses Redis: jobs, coordination and caches run on
PostgreSQL. The chart therefore no longer requires `ConnectionStrings__redis`
(for `MultiNode`, geoprocessing on Kubernetes Jobs, or anything else), no
longer checks Redis in the preflight hook, and no longer deploys a Redis.
This needs a Honua Server image from the 2026.1 rc.2 candidate (`532565b`) or
later. An older image still uses Redis: keep supplying `ConnectionStrings__redis`
yourself, run your own Redis, and for geoprocessing on Kubernetes Jobs add
`geoprocessing.kubernetesJobs.workerSecretKeys: [ConnectionStrings__redis]`.

Before upgrading:

- Remove the `redis` block from your values. `redis.enabled: true` fails
  render with a message that says so.
- Drop `ConnectionStrings__redis` from your runtime Secret and
  `geoprocessing.kubernetesJobs.workerEnv` when convenient. A current server
  ignores it, and the scoped worker Secret no longer includes it.

With the chart-managed Redis enabled before, the upgrade deletes its
Deployment, Service, Secret and PersistentVolumeClaim. Nothing in Honua reads
that data. An external Redis you ran only for Honua can be retired after the
upgrade.

## Chart 0.2.0 Upgrade Notes

Chart `0.2.0` adds the operator-ready contract for inline migrations, release
evidence, preflight checks, digest-pinned images, and rollback smoke. It does
not remove or rename existing values.

Operators upgrading from `0.1.x` should review these default behavior changes:

- `strategy.type` now defaults to `Recreate`. This is safer for inline
  migrations but causes planned upgrade downtime when desired replicas are
  greater than one.
- `preflight.enabled` defaults to `true`. The hook validates required
  credentials, PostgreSQL TCP reachability, Redis TCP reachability for
  non-development deployments (removed later; see Redis removed), and registry `/v2/` reachability before apply.
  Initial install skips the PostgreSQL or Redis reachability check only when
  the chart auto-generates that connection string for its own subchart.
- Image identity must set exactly one of `image.tag` or `image.digest`. Digest
  installs must use `image.pullPolicy: IfNotPresent` or `Never`.
- `release.id` and the effective app version (`release.appVersion` or
  `Chart.AppVersion`) must be valid Kubernetes label values.

## Application Service selector

The application Service used to select every pod that carried only
`app.kubernetes.io/name` and `app.kubernetes.io/instance`. Chart-managed Redis
pods carry those labels too, so they were included as application endpoints.
Server pods are now labeled `app.kubernetes.io/component: server`, and the
Service selects that label.

Helm updates Services before Deployments. The first upgrade from a Deployment
whose pod template does not already have that label therefore keeps the
previous Service selector, while still writing the label onto the pod template.
Existing server pods stay selected for that upgrade. The next upgrade sees the
label on the live Deployment and narrows the Service selector. Fresh installs
select `server` immediately.

`helm template` and other client-side renders do not contact the cluster, so
they show the narrowed selector even when a live upgrade will defer it for one
revision. `podLabels` cannot set `app.kubernetes.io/component`.

The PodDisruptionBudget selector is immutable. New releases select only
`app.kubernetes.io/component: server`, so preflight Jobs and chart-managed
PostGIS pods are outside the budget. An existing budget whose selector
does not already require that label must be deleted once before the narrowed
selector can be adopted. The chart keeps the live selector on upgrade until
that happens.

## Prometheus SLO selector upgrade note

An empty `metrics.prometheusRule.slo.metricSelector` now scopes application
counters to the release's Prometheus target labels (`namespace` and `service`)
instead of querying every Honua series. Existing non-empty selectors remain
authoritative. Operators using custom scrape relabeling should set an explicit
selector matching their target labels before upgrade.

## Breaking Changes Policy

Future breaking changes must follow this policy:

- Keep deprecated values accepted for at least one minor release when possible.
- Document old value, new value, impact, and removal target in this file.
- Update `honua/values.yaml`, `honua/values.schema.json`, `honua/README.md`,
  and `docs/values-contract.md` in the same PR.
- Use a major chart version for removing values, renaming values, changing
  required external Secret keys, or changing install defaults in a way that
  breaks existing releases.

## Render smoke

Run these targeted client-side checks after values-contract changes:

```bash
helm repo add bitnami https://charts.bitnami.com/bitnami
helm dependency build honua

helm lint honua -f honua/ci-values/base.yaml
helm lint honua -f honua/values-dev.yaml
helm lint honua -f honua/values-stage.yaml -f honua/ci-values/managed-keys.yaml
# values-prod.yaml clears image.tag to force an explicit pin; supply one (or --set image.digest=...) to lint/template it.
helm lint honua -f honua/values-prod.yaml -f honua/ci-values/managed-keys.yaml --set image.tag=v0.0.0-aot

helm template honua ./honua -f honua/ci-values/base.yaml
helm template honua ./honua -f honua/ci-values/digest.yaml
helm template honua ./honua -f honua/ci-values/rolling-update.yaml
helm template honua ./honua -f honua/ci-values/postgresql.yaml
helm template honua ./honua --is-upgrade -f honua/ci-values/postgresql.yaml
helm template honua-dev ./honua -f honua/values-dev.yaml
helm template honua-stage ./honua -f honua/values-stage.yaml -f honua/ci-values/managed-keys.yaml
helm template honua-prod ./honua -f honua/values-prod.yaml -f honua/ci-values/managed-keys.yaml --set image.tag=v0.0.0-aot
helm template honua-stage ./honua -f honua/values-stage.yaml -f honua/ci-values/managed-keys.yaml --is-upgrade
```

These commands prove the chart contract renders and the staged install/upgrade
render paths are syntactically valid. The baseline `honua/values.yaml` is a
documented contract with empty required secret placeholders; use
`honua/ci-values/base.yaml` or an environment overlay for render smoke.

## Install/Upgrade/Rollback Smoke

CI runs a cluster-backed smoke path in `.github/workflows/ci.yml`. It creates a
kind cluster, starts PostGIS and Redis services (the pinned smoke images
predate the PostgreSQL job store), installs
`honua/ci-values/upgrade-base.yaml`, runs `helm test`, upgrades with
`honua/ci-values/upgrade-target.yaml`, runs `helm test` again, rolls back to
revision 1, and captures Helm history, NOTES, release-info ConfigMap output,
events, and pod state as evidence.

The historical ticket #2 install/upgrade smoke also requires a Kubernetes
cluster. The following disposable k3d exercise checks Kubernetes API acceptance with render fixture ARNs. A runtime smoke requires a reachable database and matching managed keys and workload identity.

```bash
cluster="honua-helm-smoke"
namespace="honua-smoke"

k3d cluster create "$cluster" --agents 0 --wait --timeout 180s
kubectl create namespace "$namespace"
kubectl -n "$namespace" create secret generic honua-stage-runtime \
  --from-literal=ConnectionStrings__DefaultConnection='Host=postgis.internal;Database=honua;Username=honua;Password=smoke' \
  --from-literal=HONUA_ADMIN_PASSWORD='SmokeAdminPassword1!'

helm upgrade --install honua-stage ./honua -n "$namespace" -f honua/values-stage.yaml -f honua/ci-values/managed-keys.yaml --wait=false --timeout 2m
helm upgrade --install honua-stage ./honua -n "$namespace" -f honua/values-stage.yaml -f honua/ci-values/managed-keys.yaml --set podLabels.smokeRun=upgrade --wait=false --timeout 2m
helm status honua-stage -n "$namespace"
kubectl get deployment,service,ingress,hpa -n "$namespace"

helm uninstall honua-stage -n "$namespace"
k3d cluster delete "$cluster"
```

The k3d smoke proves Helm can install and upgrade the staged values contract
into a real API server with `--wait=false`. The CI smoke is the current
readiness, test, and rollback evidence path for this chart. Terraform
provisioning, marketplace package validation, and sales-offer alignment remain
release-lane items owned by their respective repositories and tracked in
`docs/values-contract.md`.

## Cross-references

- Server repo: <https://github.com/honua-io/honua-server>
- Chart split PR: <https://github.com/honua-io/honua-server/pull/336>
- Chart feature map: [`features/README.md`](features/README.md)
- Release runbook: [`../RELEASING.md`](../RELEASING.md)
- Install/upgrade smoke evidence: [`smoke/ticket-2-helm-smoke.md`](smoke/ticket-2-helm-smoke.md)
- Operator-ready chart contract: [`values-contract.md`](values-contract.md)
