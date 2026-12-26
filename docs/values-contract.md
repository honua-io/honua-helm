---
type: reference
title: "values.yaml contract"
description: "Which values are the customer-operated surface and therefore stable, and which are internal wiring that may change without a major bump."
resource: "https://github.com/honua-io/honua-helm/blob/trunk/honua/values.yaml"
tags: [values, configuration, contract]
---
# Honua Helm Values Contract

This chart keeps the customer-operated surface in these files:

- `honua/values.yaml`: documented baseline defaults. It intentionally leaves
  required runtime secrets empty, so it is not an installable values file by
  itself.
- `honua/values.schema.json`: machine-checked type guards and conditional
  requirements that can be validated while keeping the documented baseline
  lintable. Runtime secret requirements are enforced by template guards.
- `honua/values-dev.yaml`: local and ephemeral development overlay.
- `honua/values-stage.yaml`: staging validation overlay.
- `honua/values-prod.yaml`: production posture overlay.

Apply an environment overlay first, then layer site-specific values after it:

```bash
helm repo add bitnami https://charts.bitnami.com/bitnami
helm dependency build honua
helm upgrade --install honua ./honua \
  -f honua/values-prod.yaml \
  -f customer-prod.yaml
```

## Required Values

| Condition | Required values | Evidence |
| --- | --- | --- |
| Image identity | Exactly one of `image.tag` or `image.digest`; when `image.digest` is set, `image.pullPolicy` must be `IfNotPresent` or `Never` | `honua/values.schema.json`, `honua/templates/validations.yaml` |
| Chart-managed Secret (`secret.create=true`, `secret.generateCredentials=false`) | `secret.env.HONUA_ADMIN_PASSWORD` at least 16 characters with uppercase, lowercase, digit, and special characters | `honua/templates/secret.yaml` |
| Development credential generation (`secret.generateCredentials=true`) | Requires `ASPNETCORE_ENVIRONMENT` set to `Development` or `Test`. Empty admin and PostGIS passwords are generated into Secrets | `honua/templates/validations.yaml`, `honua/templates/secret.yaml` |
| Chart-managed Secret with external PostgreSQL (`postgresql.enabled=false` and `postgis.enabled=false`) | `secret.env.ConnectionStrings__DefaultConnection` | `honua/templates/secret.yaml` |
| Chart-managed PostGIS (`postgis.enabled=true`) | `postgis.auth.username` and `postgis.auth.database`. Password may be empty only when `secret.generateCredentials=true`. Mutually exclusive with `postgresql.enabled` | `honua/templates/postgis.yaml` |
| PostgreSQL subchart enabled (`postgresql.enabled=true`) | `postgresql.auth.username`, `postgresql.auth.password`, `postgresql.auth.database` | `honua/values.schema.json`, `honua/templates/secret.yaml` |
| Existing Secret mode (`secret.create=false`) | `secret.name` or at least one `extraEnvFrom` source | `honua/values.schema.json`, `honua/templates/validations.yaml` |
| External runtime environment source | `ConnectionStrings__DefaultConnection` and `HONUA_ADMIN_PASSWORD` | Runtime contract documented here; Kubernetes cannot validate external Secret keys at Helm render time |
| Managed key custody outside Development and Test | A named service account and `security.managedKeys.provider`. AWS KMS requires distinct immutable key ARNs and workload permissions. Vault Transit requires an HTTPS origin, two Transit keys and projected JWT authentication settings | `honua/templates/_managed-keys.tpl` |
| Removed chart-managed Redis (`redis.enabled=true`) | Fails render: Honua Server does not use Redis | `honua/templates/validations.yaml` |
| Autoscaling (`autoscaling.enabled=true`) | `autoscaling.targetCPUUtilizationPercentage` or `autoscaling.targetMemoryUtilizationPercentage` greater than `0` | `honua/values.schema.json`, `honua/templates/hpa.yaml` |
| Autoscaling (`autoscaling.enabled=true`) | `config.env.Deployment__Mode` must be `MultiNode` (not `SingleInstance`); MultiNode also requires a shared cloud `FileStorage:Provider` of `AwsS3` or `AzureBlob` (`Local` is rejected) | `honua/templates/validations.yaml` (chart-time); MultiNode runtime requirements enforced by Honua Server `ConfigurationValidationService` |
| RollingUpdate (explicit, or chosen by the chart when `migrations.job.enabled`) | At least one of `strategy.rollingUpdate.maxSurge` or `strategy.rollingUpdate.maxUnavailable` must be non-zero | `honua/values.schema.json`, `honua/templates/validations.yaml` |
| Migration Job (`migrations.job.enabled=true`) | No `HONUA_SKIP_MIGRATIONS` in `config.env`/`secret.env`/`extraEnv`; an external database connection (chart-managed PostgreSQL/PostGIS requires an explicit connection-string override); `migrations.job.activeDeadlineSeconds` >= 1. `HONUA_MIGRATE_ONLY` is rejected in user env whether or not the Job is enabled | `honua/values.schema.json`, `honua/templates/validations.yaml` |
| Deploy target registration (`controlPlane.deployTarget.enabled=true`, the default) | `controlPlane.deployTarget.backend` must be `honua-gitops-kubernetes`; resolved `targetId`/`targetName`/`environment` must be non-empty | `honua/values.schema.json`, `honua/templates/validations.yaml` |
| GP on Kubernetes Jobs (`geoprocessing.kubernetesJobs.enabled=true`) | In envFrom mode (`envFromServer=true`, Jobs in the release namespace; needs honua-server at or after `bebaada00`, server#5796), workers import a scoped `<fullname>-gp-worker-env` Secret and ConfigMap by default (`environmentScope=worker`, honua-helm#110). These carry no admin password, audit-chain key or other server-only credential. With an existing Secret, workers read `ConnectionStrings__DefaultConnection` (plus `workerSecretKeys`) from it by key, so those keys must exist there. `environmentScope=server` imports the server's runtime Secret, ConfigMap and `extraEnvFrom` whole, as before #110. In legacy mode with a chart-managed Secret, the worker environment must contain `ConnectionStrings__DefaultConnection`; with an existing Secret, the install NOTES warn instead. A literal worker credential (`workerEnv`, or legacy inheritance) must be an `aws:secretsmanager:` or `azure:keyvault:` reference unless `allowInlineWorkerSecrets=true`. `workload.index` must be `>= 2`. Production Jobs use AWS KMS with a dedicated worker service account. See [worker permissions](#aws-kms-with-eks-workload-identity) for each runtime profile. Reserved `HONUA_*` launch variables are rejected. | `honua/values.schema.json`, `honua/templates/validations.yaml`; the RBAC check runs at install time (`gp-rbac-check` hook) |

The PostgreSQL subchart is development-only. It does not include PostGIS, so
production deployments must use an external PostGIS-enabled database and provide
`ConnectionStrings__DefaultConnection` through a Kubernetes Secret or external
environment source. Production requires managed wrapping keys and a compatible
server image.

When `secret.create=false`, the chart only verifies that `secret.name` or
`extraEnvFrom` names a source. It cannot inspect external Secret or ConfigMap
contents during Helm rendering. Connection-string derivation from chart-managed
PostGIS or the PostgreSQL subchart only happens when `secret.create=true`.

## Rendered Environment Sources

The Deployment loads environment data with `envFrom`:

- A release-info ConfigMap is always loaded first and exposes
  `HONUA_RELEASE_*`, `HONUA_IMAGE_*`, `HONUA_CHART_VERSION`,
  `HONUA_APP_VERSION`, and Helm release identity.
- `config.create=true` creates a ConfigMap from non-empty `config.env` entries.
- `config.name` references an existing ConfigMap instead of the chart-generated
  name.
- `secret.create=true` creates a Secret from non-empty `secret.env` entries plus
  any derived PostgreSQL connection string.
- `secret.name` references an existing Secret instead of the chart-generated
  name.
- `extraEnvFrom` appends additional Kubernetes environment sources and can be
  the only runtime source when `secret.create=false`.

Empty string and null-like values in `config.env` and `secret.env` are omitted
from rendered ConfigMap and Secret data before template-required checks run.

## Managed wrapping keys

Use a server image that supports managed key custody with either `AwsKms` or
`VaultTransit`. Give the Data Protection key ring and saved connections
different wrapping keys. Keep the provider, key identifiers and prior key
versions available for the full lifetime of all restorable backups. Preserve
the provider separately from the chart release, namespace, and PostgreSQL
instance. Keep the same keys when reinstalling or restoring.

Remove the legacy master-key and key-ring certificate settings from all
`config.env`, `secret.env`, `extraEnv`, worker overrides and external
`envFrom` resources. The chart cannot inspect external Secrets and ConfigMaps
at render time. Verify that the installed service account can access the
configured keys before promoting the deployment.

The Deployment and migration Job use the following named workload account. On
first install, the migration hook runs before Helm creates the chart's
ServiceAccount. Pre-create the workload account and set
`serviceAccount.create=false`, or set `migrations.job.serviceAccountName` to a
separately provisioned workload account with equivalent key access. Bind the
deployment and migration identities explicitly in the selected provider.

### AWS KMS with EKS workload identity

Apply the independently retained AWS custody bootstrap and consume its
outputs through the EKS Terraform handoff. For standalone chart installations
set these values directly, using the immutable ARN of each key:

```yaml
serviceAccount:
  create: false
  name: honua-workload
security:
  managedKeys:
    provider: AwsKms
    aws:
      keyRingKeyArn: arn:aws:kms:us-west-2:123456789012:key/11111111-1111-1111-1111-111111111111
      connectionKeyArn: arn:aws:kms:us-west-2:123456789012:key/22222222-2222-2222-2222-222222222222
```

Grant only `kms:Encrypt` and `kms:Decrypt` on the individual ARNs with the
matching `kms:EncryptionContext:HonuaPurpose` condition. Use
`Honua.Server.DataProtectionKeyRing.v1` for the key ring and
`Honua.Server.SavedConnection.v1` for saved connections. The saved connection
context also includes the individual `ConnectionId`. Use EKS workload
identity for the named accounts and ensure the key policy delegates these
actions. Give geoprocessing Jobs a dedicated service account and IAM role.
The `managed` profile runs the full server binary and requires the same two
purpose-bound encrypt/decrypt grants as the API. The `native` GDAL profile
requires only `kms:Decrypt` on the ring ARN with its ring purpose. The chart
projects only that ARN to the native worker. If the API resolves a cloud
database secret, set `geoprocessing.kubernetesJobs.databaseSecretRef.name` and
`.key` to a Kubernetes Secret holding the actual PostgreSQL connection string
in the Job namespace.

### Vault Transit with a Kubernetes workload JWT

Provision an HTTPS Vault origin with a trusted server certificate and two
non-derived `aes256-gcm96` Transit keys. Disable export and plaintext backup
for each key. Bind Vault's JWT auth mount to the trusted Kubernetes service
account token issuer and configure an exact workload subject
(`system:serviceaccount:<namespace>:<service-account>`) and audience. Set the
same audience in the chart. Keep Vault's login tokens short-lived and use a
separate role and policy for each deployment. Grant the Vault role only the
`update` capability on each key's Transit encrypt and decrypt paths:

```hcl
path "transit/encrypt/honua-key-ring"     { capabilities = ["update"] }
path "transit/decrypt/honua-key-ring"     { capabilities = ["update"] }
path "transit/encrypt/honua-connections" { capabilities = ["update"] }
path "transit/decrypt/honua-connections" { capabilities = ["update"] }
```

```yaml
serviceAccount:
  create: false
  name: honua-workload
security:
  managedKeys:
    provider: VaultTransit
    vault:
      address: https://vault.example.com
      transitMount: transit
      keyRingKey: honua-key-ring
      connectionKey: honua-connections
      authMount: jwt
      role: honua-workload
      audience: vault-honua-prod
```

The Deployment and migration Job read a dedicated projected service account
token with a 600-second expiration from a read-only volume. Vault Transit with
geoprocessing Jobs is rejected at render time until those pods can mount a
projected token. Preserve old key versions when rotating them, and keep
`min_decryption_version` within the backup recovery window. The TLS and
custody checks must be run with the live deployed identities before claiming
provider or hybrid transport qualification.
[Per-hop TLS evidence](https://github.com/honua-io/honua-iac/blob/trunk/docs/tls-qualification.md)

## Qualify ingress TLS

The chart serves HTTP on port 8080 and delegates the TLS listener and its
negotiation policy to the ingress or load-balancer controller. Apply the
controller's settings, then verify the actual listener from a client that
can reach it. Helm rendering verifies the Service and Ingress annotations only;
it cannot inspect the controller binary, its OpenSSL or BoringSSL build, or
live listener negotiations.

### AWS Load Balancer Controller (NLB)

This site override uses an internal NLB managed by the AWS Load Balancer
Controller. Set `aws-load-balancer-type` when creating the Service and use an
ACM certificate for the deployment hostname. The TCP target carries HTTP
from the NLB to Honua on port 8080, so configure the public HTTPS URL and
emit HSTS for requests forwarded through that target. The production ingress-nginx `/metrics`
deny rule does not apply to direct Service traffic. Restrict all access to the
NLB to the intended network and enforce any route-level restrictions at your
gateway if the deployment needs them.

When consuming the `honua-iac` `aws-eks` module with a managed ACM certificate,
set `ingress_tls_policy = "ELBSecurityPolicy-TLS13-1-2-Res-PQ-2025-09"` so the
module emits `service.beta.kubernetes.io/aws-load-balancer-ssl-negotiation-policy`
in `ingress_service_annotations`, and layer the AWS Load Balancer Controller
NLB type, target type, scheme, and `tcp` backend protocol annotations below.

```yaml
config:
  env:
    Public__BaseUrl: https://honua.example.com
    SecurityHeaders__HstsHttpsOnly: "false"
ingress:
  enabled: false
service:
  type: LoadBalancer
  port: 443
  targetPort: 8080
  annotations:
    service.beta.kubernetes.io/aws-load-balancer-type: external
    service.beta.kubernetes.io/aws-load-balancer-nlb-target-type: ip
    service.beta.kubernetes.io/aws-load-balancer-scheme: internal
    service.beta.kubernetes.io/aws-load-balancer-ssl-cert: arn:aws:acm:us-west-2:123456789012:certificate/33333333-3333-3333-3333-333333333333
    service.beta.kubernetes.io/aws-load-balancer-ssl-ports: "443"
    service.beta.kubernetes.io/aws-load-balancer-backend-protocol: tcp
    service.beta.kubernetes.io/aws-load-balancer-ssl-negotiation-policy: ELBSecurityPolicy-TLS13-1-2-Res-PQ-2025-09
```

Record the live NLB policy, verify the endpoint with the hybrid preference
probe and correlate the results with `tls_protocol_version` and
`tls_keyexchange` in the NLB access logs. Record the target hop as HTTP.
[AWS controller TLS annotations](https://kubernetes-sigs.github.io/aws-load-balancer-controller/latest/guide/service/annotations/#tls)
[NLB TLS policies](https://docs.aws.amazon.com/elasticloadbalancing/latest/network/describe-ssl-policies.html)
[NLB access logs](https://docs.aws.amazon.com/elasticloadbalancing/latest/network/load-balancer-access-logs.html)
[Per-hop TLS probe](https://github.com/honua-io/honua-iac/blob/trunk/docs/tls-qualification.md)

### ingress-nginx hybrid ML-KEM prerequisites

The chart's `ingress.enabled=true` path emits a standard `networking.k8s.io/v1`
Ingress targeting the chart's HTTP Service on port 8080 (with `ingress.denyPaths`
protecting `/metrics` in staging and production overlays). Hybrid ML-KEM key
exchange (`X25519MLKEM768`) is a cluster-wide controller setting, not a per-Ingress
annotation:

- Verify the deployed `ingress-nginx` controller binary is linked against
  **OpenSSL 3.5 or newer**. Controller builds linked against OpenSSL 3.0–3.4 do
  not support `X25519MLKEM768` and either reject the curve name or silently fall
  back to classical `X25519`.
- Configure the controller's global `ConfigMap` (`ssl-protocols` and
  `ssl-ecdh-curve`) to prefer `X25519MLKEM768` while retaining classical
  fallback:

```yaml
# ingress-nginx controller ConfigMap (cluster-managed, outside this chart)
data:
  ssl-protocols: "TLSv1.3 TLSv1.2"
  ssl-ecdh-curve: "X25519MLKEM768:X25519:prime256v1:secp384r1"
```

- Set `config.env.Public__BaseUrl` to the external `https://` URL and
  `config.env.SecurityHeaders__HstsHttpsOnly: "false"` when the controller
  forwards plain HTTP to Honua pods, then run `probe-tls-hybrid.py` against the
  live Ingress hostname to confirm `X25519MLKEM768` selection and classical
  compatibility.

### Gateway API and Envoy Gateway

This chart does not render Gateway API CRDs (`Gateway`, `HTTPRoute`, or
`ClientTrafficPolicy`). To front Honua with Envoy Gateway or another Gateway
API controller that supports hybrid ML-KEM key exchange:

- Keep `ingress.enabled: false` and `service.type: ClusterIP` on the chart.
- Attach a cluster-managed `HTTPRoute` targeting the chart Service on its
  configured `service.port` (default `80`, which forwards to container
  `service.targetPort` `8080`), and enforce any `/metrics` route deny policy on
  the `HTTPRoute` or gateway policy.
- Set `config.env.Public__BaseUrl` to the public `https://` origin and
  `config.env.SecurityHeaders__HstsHttpsOnly: "false"` for the HTTP backend hop.
- Confirm the gateway's TLS stack (for example Envoy linked against a BoringSSL
  release with `X25519MLKEM768` enabled) negotiates TLS 1.3 hybrid key exchange
  on the `Gateway` listener, and record live `probe-tls-hybrid.py` receipts.

## Studio transcript signing (deprecated)

> **Deprecated (Platform ADR-0081):** `StudioAiProxy` and the embedded Studio workspace are retired under Platform ADR-0081. Leave `security.transcriptSigning` unset on post-ADR-0081 Honua Server releases; the values contract remains non-breaking within chart 0.x for existing overlays.

`security.transcriptSigning` configures an opt-in AWS KMS ML-DSA-65 signing key
for legacy Studio AI model transcripts (`StudioAiProxy:TranscriptSigning`). Both fields
default to empty strings and render nothing when unset.

```yaml
serviceAccount:
  create: false
  name: honua-workload
security:
  transcriptSigning:
    keyId: approved-model-key
    keyArn: arn:aws:kms:us-west-2:123456789012:key/33333333-3333-3333-3333-333333333333
```

When enabled, the chart renders `StudioAiProxy__TranscriptSigning__KeyId` and
`StudioAiProxy__TranscriptSigning__KeyArn` on the serving `Deployment` only.
The pre-upgrade migration Job and geoprocessing Kubernetes Jobs never receive
transcript signing settings or permissions. Grant `kms:GetPublicKey` and
`kms:Sign` (restricted with `kms:SigningAlgorithm = ML_DSA_SHAKE_256`) on the
immutable key ARN to the named server ServiceAccount's IAM role only. When
`migrations.job.enabled=true`, configure a dedicated
`migrations.job.serviceAccountName` distinct from `serviceAccount.name` and bind
it to an IAM role carrying only the database and managed wrapping key grants so
the migration Job does not inherit KMS transcript signing permissions.

Template validation enforces:

- Both `keyId` (1–128 letters, digits, dots, underscores, or hyphens) and
  `keyArn` (an immutable AWS KMS key ARN, never an alias) must be set together.
- A named `serviceAccount.name` (not empty or `default`) is required.
- When `migrations.job.enabled=true`, `migrations.job.serviceAccountName` must
  be explicitly set to a non-default account distinct from `serviceAccount.name`.
- Legacy private signing keys and private key references
  (`HONUA_TRANSCRIPT_SIGNING_KEY`, `StudioAiProxy__TranscriptSigning__PrivateKey*`)
  are always rejected in `config.env`, `secret.env`, `extraEnv`, and worker
  overrides.
- Duplicate `StudioAiProxy__TranscriptSigning__KeyId` or `KeyArn` entries in
  environment overrides are rejected while `security.transcriptSigning` is set.

When deploying on EKS with `honua-iac`, pass `transcript_signing` to `aws-eks`
and copy its `chart_transcript_signing` output directly into
`security.transcriptSigning`. See the
[AWS model transcript signing runbook](https://github.com/honua-io/honua-iac/blob/trunk/docs/devops/aws-transcript-signing.md).

## Licensing in 2026.1 and re-enabling in 2026.2

`licensing.mode` defaults to `Disabled` and always renders the explicit Deployment
environment variable `Licensing__Mode=Disabled`, including with external ConfigMaps
and Secrets. No license file or signing key is required for 2026.1.
Use a 2026.1 server image that supports Disabled mode
([server#4721](https://github.com/honua-io/honua-server/issues/4721)); older images
fail the status hook even when their health probes pass. All catalog
entitlements are active and capacity metering is off; this does not promote Preview
alerting or offline sync to GA.

With `preflight.enabled=true`, the license-status Job runs **post-install and
post-upgrade**, after the new Deployment is ready. A pre-install API assertion
cannot query a server that does not exist yet, and a pre-upgrade assertion would
check the old revision. The Job authenticates with the runtime Secret's
`HONUA_ADMIN_PASSWORD` and requires HTTP 200, `success=true`, `data.mode=disabled`,
`data.validationState=Disabled`, and `data.isValid=true` from
`/api/v1/admin/license/status`. Missing fields, authentication failures, and enabled
licensing fail the hook. It also runs on `helm test`, including after rollback in
the kind smoke. Hook logs are retained until the next invocation.
The request Host uses `config.env.Public__BaseUrl`, then the first ingress host,
then Service DNS. Configure that host in the server's public URL or host allowlist;
health probes alone do not prove API host validation passes. Set
`preflight.licenseStatusHost` when the allowed host is supplied through external
configuration. The kind smoke declares its Service URL explicitly and keeps
Production host validation enabled.
`preflight.licenseStatusImage` defaults to `python:3.12-alpine` pinned by digest; mirror this image
for private registries along with `preflight.image`, and supply `image.pullSecrets`
when needed. The existing pre-install/pre-upgrade dependency checks stay in place.

For the 2026.2 re-enable path, explicitly set the mode and edition, provision a
valid signed license and the server's trusted signing keys, then upgrade/restart:

```yaml
licensing:
  mode: Enabled
  edition: Pro # Community, Pro, or Enterprise; empty preserves server inference
  licenseSecretRef:
    name: honua-license
    key: signed-license.json
config:
  env:
    Licensing__TrustedKeysSecretRef: "aws:secretsmanager:arn:aws:secretsmanager:us-east-1:123456789012:secret:honua-license-trust-AbCdEf"
```

The chart maps the Kubernetes Secret key to `Licensing__LicenseContent` using
`secretKeyRef`. Store a JSON object that maps each signing key ID to its raw
ML-DSA-65 public key encoded as `base64url:<key>` in the trust-map secret.
Grant `secretsmanager:GetSecretValue` on this exact ARN to the workload identities
for the server and, if enabled, the geoprocessing job ServiceAccount. During
rotation, add the replacement key under a new ID before issuing its first license.

For a deployment without AWS Secrets Manager, set
`config.env.Licensing__TrustedKeys__<key-id>` to the corresponding public key.
Existing `extraEnv`/`extraEnvFrom` license sources and mounted
`Licensing__LicensePath` remain usable.
An empty `licensing.edition` or secret name emits no override for that setting.
Dedicated licensing values take precedence over `envFrom`; duplicate explicit
`extraEnv` entries for settings managed by `licensing` are rejected. In Enabled
mode the disabled-status hook is absent, and the server enforces normal licensing:
Pro/Enterprise require a valid, unexpired license at startup. See the
[server licensing contract](https://github.com/honua-io/honua-server/blob/trunk/docs/concepts/editions-and-licensing.md)
for license provisioning and renewal.

## Request-supplied secret references

`security.requestSecretReferences` is the allowlist for request-supplied secret
references (honua-server #5055) and binds the server's
`Security:RequestSecretReferences` section. The server policy is deny-by-default:
while all three lists are empty, no secret reference named in a request (import
credentials, workflow source steps, secure-connection registration) is resolved,
and a secure connection that stores a `secretReference` does not resolve it at
runtime. Connections stored with an encrypted password are unaffected, and secret
references in the server's own configuration are not governed by this policy.

| Value | Rendered variable | Matching |
| --- | --- | --- |
| `allowedEnvironmentVariables` | `Security__RequestSecretReferences__AllowedEnvironmentVariables__<n>` | Exact, case-sensitive name for `env:NAME`. |
| `allowedEnvironmentVariablePrefixes` | `Security__RequestSecretReferences__AllowedEnvironmentVariablePrefixes__<n>` | Name prefix for `env:NAME`; never matches a name containing `__`. |
| `allowedSecretReferencePrefixes` | `Security__RequestSecretReferences__AllowedSecretReferencePrefixes__<n>` | Whole-reference prefix including the provider segment. The provider (text before the first colon) is case-insensitive; the remainder is a case-sensitive prefix of the reference. |

```yaml
security:
  requestSecretReferences:
    allowedEnvironmentVariablePrefixes:
      - HONUA_IMPORT_
    allowedSecretReferencePrefixes:
      - "aws:secretsmanager:honua/imports/"
```

Entries render as indexed Deployment environment variables in list order, so they
take precedence over `envFrom` sources; defaults render nothing. Because the match
is a prefix of the stored text, a reference stored as a full ARN
(`aws:secretsmanager:arn:aws:secretsmanager:...`) needs an ARN-form entry and one
stored by secret name needs a name-form entry. Keep entries as narrow as the
deployment allows and give imports and connections their own variables or secret
path rather than listing the server's own credentials. The schema rejects invalid
names and `env:` entries in `allowedSecretReferencePrefixes`. When any list is
set, `extraEnv`, `config.env` and `secret.env` entries named `Security__RequestSecretReferences__*` are rejected
so one source owns the indexes; do not also set those keys in `config.env`.

Server images that predate the setting ignore these variables, so the values can
be set before upgrading. Deployments that already rely on request-supplied
references should set matching entries before moving to an image that includes the
setting. See the
[server configuration guide](https://github.com/honua-io/honua-server/blob/trunk/docs/guides/deploy/configuration.md).

## Optional Values

| Area | Values | Notes |
| --- | --- | --- |
| Image | `image.repository`, `image.tag`, `image.digest`, `image.pullPolicy`, `image.pullSecrets` | Production release lanes should prefer `image.digest` with `image.tag=""`; immutable tags are the fallback. |
| Release evidence | `release.id`, `release.manifest`, `release.digest`, `release.appVersion`, `release.artifactDigest`, `release.platformLockDigest` | `release.id` and the effective app version must be label-safe; use `release.manifest` for free-form build metadata and `release.digest` for SHA-256 evidence. `HONUA_ARTIFACT_DIGEST` is stamped from `release.artifactDigest` or (when empty) `image.digest`; `release.platformLockDigest` stamps `HONUA_PLATFORM_LOCK_DIGEST`. |
| Support telemetry push | `supportTelemetry.*` | Opt-in outbound telemetry push (`SupportTelemetry__*`) to `honua-support`. Disabled by default (`enabled: false` renders no `SupportTelemetry__*` env vars). When enabled, requires `endpointUrl` (`https://` unless `allowHttp: true`) and `existingSecret` (projected as `SupportTelemetry__ApiKey` via `secretKeyRef`; plaintext keys are rejected by the schema). |
| Upgrade contract | `strategy.*`, `migrations.job.*`, `terminationGracePeriodSeconds`, `lifecycle`, `preflight.*` | Default empty `strategy.type` resolves to `Recreate` (migration-safe for inline migrations) or to `RollingUpdate` when `migrations.job.enabled`; preflight validates required keys, database reachability, and optional registry reachability. For `RollingUpdate`/HPA scale-down set a `lifecycle.preStop.sleep` action (the server image has no shell for an `exec` hook) so Service endpoint removal propagates before SIGTERM (zero-downtime drain). `RollingUpdate` is only for expand-only releases the previous version can read. `migrations.job.*` runs migrations out of band in a pre-install/pre-upgrade hook Job (migrate-only mode) and sets `HONUA_SKIP_MIGRATIONS=true` on the Deployment; render fails when `HONUA_SKIP_MIGRATIONS` (Job enabled) or `HONUA_MIGRATE_ONLY` (always) is also set in user env. |
| Migration safety | `migrationSafety.contractApplyPolicy`, `migrationSafety.backupCommand`, `migrationSafety.enforce` | Render `Database__MigrationSafety__*` server env only when set. Empty or `null` keeps the server defaults (`Gate`, no backup hook, `Enforce=true`). The same key in `config.env`, `secret.env` or `extraEnv` fails render. `HONUA_APPROVE_CONTRACT_MIGRATIONS` is a one-shot nonce, not a value: set it through `secret.env`/`extraEnv` for one upgrade, then remove it. See `docs/contract.md` "Contract-phase migrations". |
| Naming | `nameOverride`, `fullnameOverride` | Use only for DNS length constraints or platform naming standards. |
| ServiceAccount | `serviceAccount.*` | Token automount stays disabled by default. |
| Routing | `service.*`, `ingress.*` | Ingress class, DNS, TLS, and annotations are platform-specific. |
| Public paths | `ingress.denyPaths` | Path prefixes the ingress controller refuses for every client, rendered as a second ingress-nginx Ingress with `denylist-source-range`. The stage and prod overlays list `/metrics`; render fails for another `ingress.className` while it is set. |
| Network policy | `networkPolicy.*` | Opt-in NetworkPolicy for the server pods: the server port from the ingress controller and same-release pods, egress to DNS, the listed TCP ports (5432, 443), the OTLP collector port and `extraTo`. Render fails when it would admit every source. |
| Studio transcript signing | `security.transcriptSigning.*` | *(Deprecated by Platform ADR-0081.)* Opt-in AWS KMS ML-DSA-65 legacy Studio transcript signer (`keyId`, `keyArn`), rendered on the serving Deployment only; see [Studio transcript signing (deprecated)](#studio-transcript-signing-deprecated). |
| Secret reference allowlist | `security.requestSecretReferences.*` | Deny-by-default allowlist for request-supplied secret references; see [Request-supplied secret references](#request-supplied-secret-references). |
| Runtime config | `config.create`, `config.name`, `config.env.*` | Non-secret application settings are stored in a ConfigMap unless an external ConfigMap is named. |
| Scheduling | `nodeSelector`, `tolerations`, `affinity`, `podAnnotations`, `podLabels` | Platform placement and metadata hooks. `podLabels` must not set `app.kubernetes.io/component` (chart-owned, value `server`). |
| Security | `podSecurityContext`, `securityContext` | Defaults are restricted and should remain the baseline. |
| Resources and probes | `resources`, `livenessProbe`, `readinessProbe`, `startupProbe`, `terminationGracePeriodSeconds` | Tune after observing workload behavior and migration duration. |
| Extensions | `extraEnv`, `extraEnvFrom`, `extraVolumes`, `extraVolumeMounts` | Use for External Secrets Operator, CSI Secret Store, trust bundles, or Downward API. |
| Dependencies | `postgresql.*`, `postgis.*` | PostgreSQL subchart and chart-managed PostGIS are dev-only. |
| Control plane | `controlPlane.deployTarget.*` | Registers this Deployment as a control-plane deploy target (see `docs/contract.md#deploy-target-registration`). `enabled=false` opts out; the registered backend always advertises manual-recovery-only rollback. |
| Deploy telemetry | `controlPlane.telemetryConnections[]`, `controlPlane.deployTarget.telemetry.connection`, `controlPlane.deployTarget.telemetry.parameters` | Opt-in Prometheus connections for the server's deploy telemetry gate, rendered into the deploy-target ConfigMap. Auth header values come only from `authHeaderSecretRef` (secretKeyRef). `baseUrl` must be https unless `allowPrivateNetworks: true`. The target's `connection` must name a declared `connectionId`. |
| Geoprocessing | `geoprocessing.kubernetesJobs.*` | Preview. Runs asynchronous GP as Kubernetes Jobs through the server's `honua-kubernetes-job` backend. Renders a namespaced Role and RoleBinding, a job ServiceAccount, the `ControlPlane__Kubernetes__*` and `ControlPlane__ExecutionWorkloads__<index>__*` server env, and a post-install RBAC check. Mounts the server's service account token. Workers import the server's runtime Secret and ConfigMap through `envFrom` (honua-server at or after `bebaada00`); otherwise credentials travel as cloud secret references. See `honua/README.md` "Geoprocessing on Kubernetes Jobs". |

## Geoprocessing job namespace

With `geoprocessing.kubernetesJobs.enabled` the server service account can
create Jobs, and so pods, in `geoprocessing.kubernetesJobs.namespace`. A job's
parameters or artifact can name another image or service account than the
chart defaults. Treat that namespace as a separate trust zone:

1. Use a dedicated namespace, not the release namespace. Jobs there cannot
   mount the server's Secrets, and the namespaced Role the chart renders grants
   nothing in the release namespace. NOTES.txt warns when the Jobs share the
   release namespace.
2. Label it for Pod Security admission: enforce `baseline` and warn/audit
   `restricted`. NOTES.txt warns after install when the namespace has no
   enforce label.

   ```bash
   kubectl label namespace honua-gp \
     pod-security.kubernetes.io/enforce=baseline \
     pod-security.kubernetes.io/warn=restricted \
     pod-security.kubernetes.io/audit=restricted
   ```

   The server does not yet write a `securityContext` on Job pods, so
   `enforce=restricted` rejects every GP Job today; keep `restricted` at
   warn/audit until it does.
3. Enable `geoprocessing.kubernetesJobs.admissionPolicy` on Kubernetes 1.30 or
   later. It renders a cluster-scoped ValidatingAdmissionPolicy and binding
   that admit a Job created by the server service account in that namespace
   only with the worker image (or `admissionPolicy.extraImages`), the job
   service account and the image entrypoint (no `command`/`args`), and refuse
   init or ephemeral containers, host namespaces, hostPath volumes and
   privileged containers. It does not constrain `env`, `envFrom` or secret
   volumes, so a Job can still reference any Secret in its namespace: that is
   what step 1 contains. Installing it needs rights to create
   ValidatingAdmissionPolicies. The kind smoke proves the server's own
   Jobs pass and a swapped image or service account is denied.

## Environment Overlays

| Overlay | Purpose | Runtime secret posture | Notes |
| --- | --- | --- | --- |
| `honua/values-dev.yaml` | Local clusters and ephemeral preview namespaces | Chart-managed Secret with development-only strong password and connection-encryption key; Chart-managed PostGIS enabled | Self-contained for Helm rendering and development smoke. Not for production data. |
| `honua/values-stage.yaml` | Release-candidate validation | Existing Secret named `honua-stage-runtime` | Single-instance (`replicaCount: 1`, `Deployment__Mode=SingleInstance`, HPA disabled) so it is internally consistent out of the box. Enables ingress, observability, and OpenTelemetry with staging-sized resources. Pins the server image by digest (`image.tag=""`, `pullPolicy: IfNotPresent`) and refuses `/metrics` at the ingress. Override DNS, TLS, the candidate digest, and secret name per environment. For autoscaled HA, opt into MultiNode (see the overlay header). |
| `honua/values-prod.yaml` | Customer-operated production posture | Existing Secret named `honua-prod-runtime` | Single-instance (`replicaCount: 1`, `Deployment__Mode=SingleInstance`, HPA disabled) so it is internally consistent out of the box. Enables ingress, observability, and OpenTelemetry with production-sized resources, and refuses `/metrics` at the ingress. Override DNS, TLS, image identity, provider annotations, and secret name per customer. For autoscaled HA, opt into MultiNode (set `Deployment__Mode=MultiNode`, enable autoscaling, and supply a shared cloud `FileStorage:Provider`; see the overlay header). |

## Breaking Changes Policy

The values contract is stable across compatible chart releases.

- Patch releases may fix templates, docs, or validation messages without changing accepted values.
- Minor releases may add optional values, new overlays, or backward-compatible defaults.
- Major releases are required for removing values, renaming values, changing required value names, changing required external Secret keys, or changing default behavior in a way that breaks an existing install.
- Deprecated values must remain accepted for at least one minor release and must be documented in `docs/MIGRATION.md` with the replacement path.
- Any change to required values must update `honua/values.yaml`,
  `honua/values.schema.json` when the requirement is schema-enforceable without
  invalidating the baseline, `honua/README.md`, and this document in the same
  PR.

## Release-Lane Evidence

This repository owns the Helm chart contract and Helm install/upgrade/rollback
smoke. CI lints and renders the `honua/ci-values/base.yaml` fixture, digest
identity, RollingUpdate, chart-managed PostgreSQL preflight install/upgrade,
and all environment overlays, including the staged upgrade render path. The
cluster-backed install/upgrade/rollback smoke is documented in
`docs/MIGRATION.md`.

Historical ticket #2 smoke evidence is captured in
`docs/smoke/ticket-2-helm-smoke.md`. Ticket #6 evidence is produced by the
current CI workflow's `honua-smoke-evidence` artifact.

Terraform provisioning, marketplace packaging and commercial offers are owned
by their own repositories and are outside this values contract.
