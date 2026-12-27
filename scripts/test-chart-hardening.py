#!/usr/bin/env python3
"""Render regressions for the chart hardening options (honua-helm#138).

Covers the optional server NetworkPolicy, the GP Job admission policy, the
digest-pinned stage overlay, the ingress refusal of /metrics in the stage
and prod overlays, and the ServiceMonitor scrape credential (honua-helm#139). The kind smoke (scripts/gp-kubernetes-jobs-smoke.sh) proves
the admission policy against a live API server.
"""
import base64
from pathlib import Path
import subprocess

import yaml

ROOT = Path(__file__).resolve().parents[1]
BASE = 'honua/ci-values/base.yaml'
STAGE = 'honua/values-stage.yaml'
PROD = 'honua/values-prod.yaml'
GP = 'honua/ci-values/gp-kubernetes-jobs.yaml'
KEYS = 'honua/ci-values/managed-keys.yaml'
PROD_PIN = ('--set', 'image.tag=v0.0.0-aot')


def value_arguments(values):
    return ['-f', values, '-f', KEYS] if values in (STAGE, PROD) else ['-f', values]


def render(values, *args):
    result = subprocess.run(
        ['helm', 'template', 'honua', './honua', '-n', 'honua', *value_arguments(values), *args],
        cwd=ROOT, text=True, capture_output=True)
    assert result.returncode == 0, result.stderr
    return [item for item in yaml.safe_load_all(result.stdout) if item]


def refused(values, *args):
    result = subprocess.run(
        ['helm', 'template', 'honua', './honua', '-n', 'honua', *value_arguments(values), *args],
        cwd=ROOT, text=True, capture_output=True)
    assert result.returncode != 0, 'invalid configuration rendered successfully'
    return result.stderr


def of_kind(manifests, kind):
    return [item for item in manifests if item['kind'] == kind]


def egress_ports(policy):
    return {(port['port'], port['protocol'])
            for rule in policy['spec']['egress'] for port in rule.get('ports', [])}


def check_network_policy():
    assert not of_kind(render(BASE), 'NetworkPolicy'), 'NetworkPolicy must be opt-in'

    [policy] = of_kind(render(STAGE, '--set', 'networkPolicy.enabled=true'), 'NetworkPolicy')
    spec = policy['spec']
    assert spec['podSelector']['matchLabels'] == {
        'app.kubernetes.io/name': 'honua',
        'app.kubernetes.io/instance': 'honua',
        'app.kubernetes.io/component': 'server',
    }
    assert spec['policyTypes'] == ['Ingress', 'Egress']
    [ingress] = spec['ingress']
    assert ingress['ports'] == [{'port': 8080, 'protocol': 'TCP'}]
    assert ingress['from'] == [
        {'namespaceSelector': {'matchLabels': {'kubernetes.io/metadata.name': 'ingress-nginx'}}},
        {'podSelector': {'matchLabels': {'app.kubernetes.io/instance': 'honua'}}},
    ]
    dns = spec['egress'][0]
    assert dns['to'][0]['podSelector'] == {'matchLabels': {'k8s-app': 'kube-dns'}}
    # The stage overlay's collector is http://otel-collector.observability.svc:4317.
    assert egress_ports(policy) == {
        (53, 'UDP'), (53, 'TCP'), (5432, 'TCP'), (443, 'TCP'), (4317, 'TCP')}
    assert 'to' not in spec['egress'][1], 'empty egress.to allows any destination'
    assert spec['egress'][2] == {'ports': [{'port': 4317, 'protocol': 'TCP'}]}, \
        'the OTLP port is its own rule, outside egress.to'

    [narrowed] = of_kind(render(STAGE, '--set', 'networkPolicy.enabled=true',
                                '--set', 'networkPolicy.egress.to[0].ipBlock.cidr=10.0.0.0/16'),
                         'NetworkPolicy')
    assert 'to' not in narrowed['spec']['egress'][2], 'egress.to does not narrow the OTLP port'


def check_network_policy_options():
    def ports(*args):
        [policy] = of_kind(render(BASE, '--set', 'networkPolicy.enabled=true', *args),
                           'NetworkPolicy')
        return egress_ports(policy)

    assert (4317, 'TCP') not in ports(), 'no OTLP endpoint, no collector port'
    assert ports('--set', 'observability.otlpEndpoint=https://collector.example') \
        == {(53, 'UDP'), (53, 'TCP'), (5432, 'TCP'), (443, 'TCP')}, 'https default port is 443'
    assert (80, 'TCP') in ports('--set', 'observability.otlpEndpoint=http://collector.example')
    assert (4318, 'TCP') not in ports(
        '--set', 'observability.otlpEndpoint=http://collector:4318', '--set', 'networkPolicy.egress.otlp=false')

    [narrowed] = of_kind(render(
        BASE, '--set', 'networkPolicy.enabled=true',
        '--set', 'networkPolicy.egress.to[0].ipBlock.cidr=10.0.0.0/16',
        '--set', 'networkPolicy.egress.dns.enabled=false',
        '--set', 'networkPolicy.egress.extraTo[0].ports[0].port=6443'), 'NetworkPolicy')
    rules = narrowed['spec']['egress']
    assert rules[0]['to'] == [{'ipBlock': {'cidr': '10.0.0.0/16'}}]
    assert rules[1] == {'ports': [{'port': 6443}]}
    assert len(rules) == 2, 'dns.enabled=false drops the DNS rule'

    error = refused(BASE, '--set', 'networkPolicy.enabled=true',
                    '--set', 'networkPolicy.ingress.controller=null',
                    '--set', 'networkPolicy.ingress.allowSameRelease=false')
    assert 'needs at least one ingress peer' in error, error


def check_stage_digest_pin():
    [server] = [item for item in of_kind(render(STAGE), 'Deployment')
                if item['metadata']['name'] == 'honua-honua']
    container = server['spec']['template']['spec']['containers'][0]
    assert container['image'].startswith('ghcr.io/honua-io/honua-server@sha256:'), container['image']
    assert container['imagePullPolicy'] == 'IfNotPresent'
    dev = yaml.safe_load((ROOT / 'honua/values-dev.yaml').read_text())['image']['digest']
    assert container['image'].endswith(dev), 'stage pins the development candidate digest'


def check_metrics_refused_at_ingress():
    for values, extra in ((STAGE, ()), (PROD, PROD_PIN)):
        ingresses = of_kind(render(values, *extra), 'Ingress')
        deny = [item for item in ingresses if item['metadata']['name'].endswith('-deny')]
        assert len(ingresses) == 2 and len(deny) == 1, values
        deny = deny[0]
        assert deny['metadata']['annotations'] == {
            'nginx.ingress.kubernetes.io/denylist-source-range': '0.0.0.0/0,::/0'}
        assert deny['spec']['ingressClassName'] == 'nginx'
        [rule] = deny['spec']['rules']
        assert [path['path'] for path in rule['http']['paths']] == ['/metrics']
        assert rule['http']['paths'][0]['pathType'] == 'Prefix'
        main = next(item for item in ingresses if item is not deny)
        assert rule['host'] == main['spec']['rules'][0]['host'], 'deny rule covers the public host'

    assert len(of_kind(render(BASE, '--set', 'ingress.enabled=true'), 'Ingress')) == 1
    error = refused(STAGE, '--set', 'ingress.className=alb')
    assert 'needs ingress.className nginx' in error, error


def check_gp_admission_policy():
    assert not of_kind(render(GP), 'ValidatingAdmissionPolicy'), 'admission policy must be opt-in'
    assert not of_kind(render(BASE, '--set', 'geoprocessing.kubernetesJobs.admissionPolicy.enabled=true'),
                       'ValidatingAdmissionPolicy'), 'no policy without GP Jobs'

    manifests = render(GP, '--set', 'geoprocessing.kubernetesJobs.admissionPolicy.enabled=true',
                       '--set', 'geoprocessing.kubernetesJobs.namespace=honua-gp',
                       '--set', 'geoprocessing.kubernetesJobs.admissionPolicy.extraImages[0]=registry.example/native@sha256:'
                       + 'a' * 64)
    [policy] = of_kind(manifests, 'ValidatingAdmissionPolicy')
    [binding] = of_kind(manifests, 'ValidatingAdmissionPolicyBinding')
    assert binding['spec'] == {'policyName': policy['metadata']['name'], 'validationActions': ['Deny']}
    spec = policy['spec']
    assert spec['failurePolicy'] == 'Fail'
    assert spec['matchConstraints']['namespaceSelector'] == {
        'matchLabels': {'kubernetes.io/metadata.name': 'honua-gp'}}
    [rule] = spec['matchConstraints']['resourceRules']
    assert rule == {'apiGroups': ['batch'], 'apiVersions': ['v1'], 'resources': ['jobs'],
                    'operations': ['CREATE']}
    [condition] = spec['matchConditions']
    assert condition['expression'] == \
        'request.userInfo.username == "system:serviceaccount:honua:honua-honua"'
    expressions = [item['expression'] for item in spec['validations']]
    configmap = next(item for item in of_kind(manifests, 'ConfigMap')
                     if item['metadata']['name'].endswith('-gp-kubernetes-jobs'))
    worker = configmap['data']['ControlPlane__Kubernetes__DefaultImage']
    assert expressions[0] == ('variables.pod.containers.all(c, c.image in ["%s","registry.example/native@sha256:%s"])'
                              % (worker, 'a' * 64)), expressions[0]
    job_sa = configmap['data']['ControlPlane__Kubernetes__DefaultServiceAccount']
    assert expressions[1].endswith('serviceAccountName == "%s"' % job_sa), expressions[1]
    for needle in ('!has(c.command)', 'initContainers', 'hostNetwork', 'hostPath', 'privileged'):
        assert any(needle in expression for expression in expressions), needle


def check_service_monitor_credentials():
    observability = 'honua/ci-values/observability.yaml'
    [monitor] = of_kind(render(observability), 'ServiceMonitor')
    [endpoint] = monitor['spec']['endpoints']
    assert endpoint['authorization'] == {
        'type': 'ApiKey', 'credentials': {'name': 'honua-metrics-scrape', 'key': 'api-key'}}
    error = refused(observability, '--set', 'metrics.serviceMonitor.credentials.secretName=')
    assert 'metrics.serviceMonitor.credentials.secretName' in error, error
    assert not of_kind(render(BASE), 'ServiceMonitor'), 'ServiceMonitor must stay opt-in'


def check_managed_wrapping_keys():
    def args(settings):
        return [part for setting in settings for part in ('--set', setting)]

    def pod_of(manifests, kind, component='server'):
        [manifest] = [
            item for item in of_kind(manifests, kind)
            if item['spec']['template']['metadata']['labels'].get('app.kubernetes.io/component') == component
        ]
        return manifest['spec']['template']['spec']

    def environment(pod):
        return {env['name']: env.get('value') for env in pod['containers'][0]['env']}

    key_prefix = 'arn:aws:kms:us-west-2:123456789012:key/'
    ring = key_prefix + '11111111-1111-1111-1111-111111111111'
    connections = key_prefix + '22222222-2222-2222-2222-222222222222'
    common = [
        'config.env.ASPNETCORE_ENVIRONMENT=Production',
        'serviceAccount.name=honua-workload',
        'serviceAccount.create=false',
        'migrations.job.enabled=true',
    ]
    aws_settings = [
        'security.managedKeys.provider=AwsKms',
        'security.managedKeys.aws.keyRingKeyArn=' + ring,
        'security.managedKeys.aws.connectionKeyArn=' + connections,
    ]
    for environment_name in ('Production', 'Staging'):
        error = refused(BASE, '--set', 'config.env.ASPNETCORE_ENVIRONMENT=' + environment_name)
        assert 'security.managedKeys.provider is required' in error, error
    render(BASE, '--set', 'config.env.ASPNETCORE_ENVIRONMENT=Development')
    render(BASE, '--set', 'config.env.ASPNETCORE_ENVIRONMENT=Test')
    error = refused(BASE, '--set', 'config.env.DOTNET_ENVIRONMENT=Production')
    assert 'security.managedKeys.provider is required' in error, error
    for setting in (
        'secret.env.Security__ConnectionEncryption__MasterKey=retired',
        'config.env.Operations__SecretChannel__KeyRingCertificatePath=/old.pfx',
        'extraEnv[0].name=Operations__SecretChannel__AwsKmsKeyArn',
        'geoprocessing.kubernetesJobs.workerSecretKeys[0]=Operations__SecretChannel__KeyRingCertificatePkcs12',
    ):
        error = refused(BASE, *args(common + aws_settings + [setting]))
        assert 'Configure managed key custody through security.managedKeys' in error, error

    aws = render(BASE, *args(common + aws_settings))
    for pod in (pod_of(aws, 'Deployment'), pod_of(aws, 'Job', 'migrate')):
        assert pod['serviceAccountName'] == 'honua-workload'
        values = environment(pod)
        assert values['Operations__SecretChannel__KeyRingProvider'] == 'AwsKms'
        assert values['Operations__SecretChannel__AwsKmsKeyArn'] == ring
        assert values['Operations__SecretChannel__AwsKmsConnectionKeyArn'] == connections
        assert all(volume['name'] != 'honua-vault-jwt' for volume in pod.get('volumes', []))
    assert all('Security__ConnectionEncryption__MasterKey' not in item.get('data', {})
               for item in of_kind(aws, 'Secret'))
    error = refused(BASE, *args(common + aws_settings + ['security.managedKeys.aws.connectionKeyArn=' + ring]))
    assert 'distinct immutable KMS key ARNs' in error, error
    error = refused(BASE, *args(common + aws_settings + ['serviceAccount.create=true']))
    assert 'named workload service account for the migration hook' in error, error

    gp_settings = [
        'migrations.job.enabled=false',
        'geoprocessing.kubernetesJobs.serviceAccount.name=honua-worker',
    ]
    def job_parameters(settings):
        manifests = render(GP, *args(common + gp_settings + aws_settings + settings))
        parameters = next(item['data'] for item in of_kind(manifests, 'Secret')
                          if item['metadata']['name'].endswith('-gp-kubernetes-jobs'))
        return {
            base64.b64decode(value).decode(): base64.b64decode(parameters[key[:-3] + 'Value']).decode()
            for key, value in parameters.items() if key.endswith('__Key')
        }

    managed = job_parameters([])
    assert managed['env.Operations__SecretChannel__AwsKmsKeyArn'] == ring
    assert managed['env.Operations__SecretChannel__AwsKmsConnectionKeyArn'] == connections
    native = [
        'geoprocessing.kubernetesJobs.workload.runtimeProfile=native',
        'geoprocessing.kubernetesJobs.image.repository=example.org/honua-worker-gdal',
        'geoprocessing.kubernetesJobs.image.digest=sha256:' + 'a' * 64,
    ]
    error = refused(GP, *args(common + gp_settings + aws_settings + native))
    assert 'databaseSecretRef' in error, error
    env_reference = ['secret.env.ConnectionStrings__DefaultConnection=env:WORKER_DB']
    error = refused(GP, *args(common + gp_settings + aws_settings + native + env_reference))
    assert 'databaseSecretRef' in error, error
    resolved_db = [
        'geoprocessing.kubernetesJobs.databaseSecretRef.name=worker-postgres',
        'geoprocessing.kubernetesJobs.databaseSecretRef.key=connection',
    ]
    gdal = job_parameters(native + resolved_db)
    assert gdal['env.Operations__SecretChannel__AwsKmsKeyArn'] == ring
    assert 'env.Operations__SecretChannel__AwsKmsConnectionKeyArn' not in gdal
    assert gdal['k8s.env.ConnectionStrings__DefaultConnection.secretKeyRef'] == 'worker-postgres:connection'
    assert 'env.ConnectionStrings__DefaultConnection' not in gdal
    scoped_db = common + gp_settings + aws_settings + native + resolved_db
    for extra_settings in ([], ['config.env.ConnectionStrings__DefaultConnection=env:API_DB_PASSWORD',
                                'secret.env.API_DB_PASSWORD=api-only']):
        manifests = render(GP, *args(scoped_db + extra_settings))
        for item in manifests:
            if item['kind'] in ('ConfigMap', 'Secret') and item['metadata']['name'].endswith('-gp-worker-env'):
                assert {'ConnectionStrings__DefaultConnection', 'API_DB_PASSWORD'}.isdisjoint(item.get('data', {}))
    external = job_parameters(native + resolved_db + ['secret.create=false', 'secret.name=api-secrets'])
    assert external['k8s.env.ConnectionStrings__DefaultConnection.secretKeyRef'] == 'worker-postgres:connection'
    error = refused(GP, *args(common + gp_settings + aws_settings + native + resolved_db +
                              ['geoprocessing.kubernetesJobs.environmentScope=server']))
    assert 'environmentScope=worker' in error, error

    for settings in (
        ['geoprocessing.kubernetesJobs.serviceAccount.name=honua-workload'],
        ['geoprocessing.kubernetesJobs.serviceAccount.name=default'],
        ['migrations.job.enabled=true', 'migrations.job.serviceAccountName=honua-worker'],
    ):
        error = refused(GP, *args(common + gp_settings + aws_settings + settings))
        assert 'dedicated worker service account' in error, error

    vault_settings = [
        'security.managedKeys.provider=VaultTransit',
        'security.managedKeys.vault.address=https://vault.example',
        'security.managedKeys.vault.keyRingKey=honua-ring',
        'security.managedKeys.vault.connectionKey=honua-connections',
        'security.managedKeys.vault.role=honua',
        'security.managedKeys.vault.audience=vault-honua',
    ]
    vault = render(BASE, *args(common + vault_settings))
    for pod in (pod_of(vault, 'Deployment'), pod_of(vault, 'Job', 'migrate')):
        values = environment(pod)
        assert values['Operations__SecretChannel__KeyRingProvider'] == 'VaultTransit'
        assert values['Operations__SecretChannel__VaultTransitKey'] == 'honua-ring'
        assert values['Operations__SecretChannel__VaultTransitConnectionKey'] == 'honua-connections'
        assert values['Operations__SecretChannel__VaultJwtFile'] == '/var/run/secrets/honua-vault/token'
        jwt = next(volume for volume in pod['volumes'] if volume['name'] == 'honua-vault-jwt')
        assert jwt['projected']['sources'] == [
            {'serviceAccountToken': {'audience': 'vault-honua', 'expirationSeconds': 600, 'path': 'token'}},
        ]
        mount = next(item for item in pod['containers'][0]['volumeMounts'] if item['name'] == 'honua-vault-jwt')
        assert mount == {'name': 'honua-vault-jwt', 'mountPath': '/var/run/secrets/honua-vault', 'readOnly': True}
    error = refused(BASE, *args(common + vault_settings + ['security.managedKeys.vault.address=http://vault.example']))
    assert 'HTTPS origin' in error, error
    error = refused(GP, *args(common + gp_settings + vault_settings))
    assert 'cannot mount it' in error, error
    error = refused(BASE, *args(common + vault_settings + ['config.env.Operations__SecretChannel__VaultRole=override']))
    assert 'Remove Operations__SecretChannel__VaultRole' in error, error


def check_job_and_hook_hardening():
    payload = 'build-$(id)"`echo injected`'
    manifests = render(BASE, '--set-string', f'release.manifest={payload}')
    [test_pod] = of_kind(manifests, 'Pod')
    test_container = test_pod['spec']['containers'][0]
    script = '\n'.join(test_container['command'])
    assert payload not in script, 'release.manifest must not be interpolated into shell script'
    test_env = {entry['name']: entry.get('value') for entry in test_container['env']}
    assert test_env['RELEASE_MANIFEST'] == payload

    [preflight] = [item for item in of_kind(manifests, 'Job')
                   if item['metadata']['name'].endswith('-preflight')]
    assert preflight['spec']['activeDeadlineSeconds'] >= 300
    assert preflight['spec']['template']['spec']['containers'][0]['resources']['limits']

    [license_job] = [item for item in of_kind(render(BASE, '--set-json', 'config={"create":true,"env":{"ASPNETCORE_ENVIRONMENT":"Test"}}'), 'Job')
                     if item['metadata']['name'].endswith('-preflight-license-status')]
    assert license_job['spec']['template']['spec']['containers'][0]['resources']['limits']
    [null_env_license_job] = [item for item in of_kind(render(BASE, '--set', 'config.env.Public__BaseUrl=null'), 'Job')
                              if item['metadata']['name'].endswith('-preflight-license-status')]
    assert null_env_license_job['spec']['template']['spec']['containers'][0]['resources']['limits']

    gp_manifests = render(GP)
    [rbac_job] = [item for item in of_kind(gp_manifests, 'Job')
                  if item['metadata']['name'].endswith('-gp-rbac-check')]
    assert rbac_job['spec']['template']['spec']['containers'][0]['resources']['limits']


check_network_policy()
check_network_policy_options()
check_stage_digest_pin()
check_metrics_refused_at_ingress()
check_gp_admission_policy()
check_service_monitor_credentials()
check_managed_wrapping_keys()
check_job_and_hook_hardening()
print('chart hardening render regressions passed')
