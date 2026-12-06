#!/usr/bin/env python3
"""Render contract tests for opt-in Studio transcript signing and hybrid TLS Service annotations."""
from pathlib import Path
import subprocess

import yaml

ROOT = Path(__file__).resolve().parents[1]
KEY_ID = 'approved-model-key'
KEY_ARN = 'arn:aws:kms:us-west-2:123456789012:key/33333333-3333-3333-3333-333333333333'
HYBRID_TLS_POLICY = 'ELBSecurityPolicy-TLS13-1-2-Res-PQ-2025-09'
ACM_CERT_ARN = 'arn:aws:acm:us-west-2:123456789012:certificate/33333333-3333-3333-3333-333333333333'


def render(*args, base_files=('honua/ci-values/base.yaml', 'honua/ci-values/managed-keys.yaml'), succeeds=True):
    cmd = ['helm', 'template', 'honua', './honua']
    for path in base_files:
        cmd.extend(['-f', path])
    cmd.extend(args)
    result = subprocess.run(cmd, cwd=ROOT, text=True, capture_output=True)
    if not succeeds:
        assert result.returncode != 0, f'expected render failure for args={args}'
        return result.stderr
    assert result.returncode == 0, result.stderr
    return [item for item in yaml.safe_load_all(result.stdout) if item]


def env_map(manifest):
    container = manifest['spec']['template']['spec']['containers'][0]
    return {item['name']: item.get('value', item.get('valueFrom')) for item in container.get('env', [])}


def find_kind(manifests, kind, suffix=''):
    return next(
        item for item in manifests
        if item['kind'] == kind and item['metadata']['name'].endswith(suffix)
    )


def assert_disabled_by_default():
    manifests = render()
    deployment_env = env_map(find_kind(manifests, 'Deployment'))
    assert not any(name.startswith('StudioAiProxy__TranscriptSigning__') for name in deployment_env)


def assert_enabled_scoped_to_serving_deployment():
    manifests = render(
        '-f', 'honua/ci-values/transcript-signing.yaml',
        '--set', 'migrations.job.enabled=true',
        '--set', 'geoprocessing.kubernetesJobs.enabled=true',
        '--set', 'geoprocessing.kubernetesJobs.serviceAccount.name=honua-gp-worker',
        '--set', 'geoprocessing.kubernetesJobs.workload.index=2',
    )
    deployment = find_kind(manifests, 'Deployment')
    deployment_env = env_map(deployment)
    assert deployment['spec']['template']['spec']['serviceAccountName'] == 'honua-workload'
    assert deployment_env['StudioAiProxy__TranscriptSigning__KeyId'] == KEY_ID
    assert deployment_env['StudioAiProxy__TranscriptSigning__KeyArn'] == KEY_ARN

    migrate_job = find_kind(manifests, 'Job', '-migrate')
    assert migrate_job['spec']['template']['spec']['serviceAccountName'] == 'honua-migrate'
    migrate_env = env_map(migrate_job)
    assert not any('TranscriptSigning' in name for name in migrate_env)

    gp_config = find_kind(manifests, 'ConfigMap', '-gp-worker-env')
    gp_secret = find_kind(manifests, 'Secret', '-gp-worker-env')
    assert not any('TranscriptSigning' in name for name in (gp_config.get('data') or {}))
    assert not any('TranscriptSigning' in name for name in (gp_secret.get('data') or {}))


def assert_validation_failures():
    bad_cases = [
        ('missing keyArn', ('--set', f'security.transcriptSigning.keyId={KEY_ID}'), 'keyArn'),
        ('missing keyId', ('--set', f'security.transcriptSigning.keyArn={KEY_ARN}'), 'keyId'),
        ('alias ARN', (
            '--set', f'security.transcriptSigning.keyId={KEY_ID}',
            '--set', 'security.transcriptSigning.keyArn=arn:aws:kms:us-west-2:123456789012:alias/transcript-signer',
        ), 'immutable AWS KMS key ARN'),
        ('invalid keyId chars', (
            '--set', 'security.transcriptSigning.keyId=bad/key id',
            '--set', f'security.transcriptSigning.keyArn={KEY_ARN}',
        ), 'keyId'),
        ('default serviceAccount', (
            '-f', 'honua/ci-values/transcript-signing.yaml',
            '--set', 'serviceAccount.name=default',
        ), 'named server serviceAccount'),
        ('legacy private key in config.env', (
            '--set', 'config.env.StudioAiProxy__TranscriptSigning__PrivateKeyReference=legacy',
        ), 'Private transcript signing material'),
        ('legacy colon key in secret.env', (
            '--set', 'secret.env.StudioAiProxy:TranscriptSigning:PrivateKeyPem=legacy',
        ), 'Private transcript signing material'),
        ('legacy env var in extraEnv', (
            '--set', 'extraEnv[0].name=HONUA_TRANSCRIPT_SIGNING_KEY',
            '--set', 'extraEnv[0].value=legacy',
        ), 'Private transcript signing material'),
        ('duplicate KeyId in config.env', (
            '-f', 'honua/ci-values/transcript-signing.yaml',
            '--set', f'config.env.StudioAiProxy__TranscriptSigning__KeyId={KEY_ID}',
        ), 'security.transcriptSigning'),
        ('duplicate KeyArn in extraEnv', (
            '-f', 'honua/ci-values/transcript-signing.yaml',
            '--set', 'extraEnv[0].name=StudioAiProxy__TranscriptSigning__KeyArn',
            '--set', f'extraEnv[0].value={KEY_ARN}',
        ), 'security.transcriptSigning'),
    ]
    for label, args, expected in bad_cases:
        err = render(*args, base_files=('honua/ci-values/base.yaml',), succeeds=False)
        assert expected in err, f'{label}: expected {expected!r} in {err!r}'


def assert_migration_sa_isolation_failures():
    with_managed_keys = [
        ('shared migration SA on install', ('--set', 'migrations.job.serviceAccountName=honua-workload')),
        ('shared migration SA on upgrade', ('--is-upgrade', '--set', 'migrations.job.serviceAccountName=honua-workload')),
        ('empty migration SA with pre-created server SA', ('--set', 'serviceAccount.create=false', '--set', 'migrations.job.serviceAccountName=')),
        ('empty migration SA on upgrade', ('--is-upgrade', '--set', 'migrations.job.serviceAccountName=')),
    ]
    for label, extra in with_managed_keys:
        err = render('-f', 'honua/ci-values/transcript-signing.yaml', '--set', 'migrations.job.enabled=true', *extra, succeeds=False)
        assert 'dedicated migrations.job.serviceAccountName' in err, f'{label}: unexpected error {err!r}'

    for label, value in [('empty migration SA on install', ''), ('default migration SA', 'default')]:
        err = render(
            '-f', 'honua/ci-values/transcript-signing.yaml',
            '--set', 'serviceAccount.name=honua-workload',
            '--set', 'migrations.job.enabled=true',
            '--set', f'migrations.job.serviceAccountName={value}',
            base_files=('honua/ci-values/base.yaml',),
            succeeds=False,
        )
        assert 'dedicated migrations.job.serviceAccountName' in err, f'{label}: unexpected error {err!r}'


def assert_legacy_config_env_stays_nonbreaking():
    manifests = render(
        '--set', f'config.env.StudioAiProxy__TranscriptSigning__KeyId={KEY_ID}',
        '--set', f'config.env.StudioAiProxy__TranscriptSigning__KeyArn={KEY_ARN}',
    )
    cfg = find_kind(manifests, 'ConfigMap', '-config')
    assert cfg['data']['StudioAiProxy__TranscriptSigning__KeyId'] == KEY_ID
    assert cfg['data']['StudioAiProxy__TranscriptSigning__KeyArn'] == KEY_ARN


def assert_aws_nlb_hybrid_tls_service_contract():
    manifests = render(
        '--set', 'ingress.enabled=false',
        '--set', 'service.type=LoadBalancer',
        '--set', 'service.port=443',
        '--set', 'service.targetPort=8080',
        '--set', 'config.env.Public__BaseUrl=https://honua.example.com',
        '--set', 'config.env.SecurityHeaders__HstsHttpsOnly=false',
        '--set-string', 'service.annotations.service\\.beta\\.kubernetes\\.io/aws-load-balancer-type=external',
        '--set-string', 'service.annotations.service\\.beta\\.kubernetes\\.io/aws-load-balancer-nlb-target-type=ip',
        '--set-string', 'service.annotations.service\\.beta\\.kubernetes\\.io/aws-load-balancer-scheme=internal',
        '--set-string', f'service.annotations.service\\.beta\\.kubernetes\\.io/aws-load-balancer-ssl-cert={ACM_CERT_ARN}',
        '--set-string', 'service.annotations.service\\.beta\\.kubernetes\\.io/aws-load-balancer-ssl-ports=443',
        '--set-string', 'service.annotations.service\\.beta\\.kubernetes\\.io/aws-load-balancer-backend-protocol=tcp',
        '--set-string', f'service.annotations.service\\.beta\\.kubernetes\\.io/aws-load-balancer-ssl-negotiation-policy={HYBRID_TLS_POLICY}',
    )
    service = find_kind(manifests, 'Service')
    annotations = service['metadata']['annotations']
    assert service['spec']['type'] == 'LoadBalancer'
    assert annotations['service.beta.kubernetes.io/aws-load-balancer-ssl-negotiation-policy'] == HYBRID_TLS_POLICY
    assert annotations['service.beta.kubernetes.io/aws-load-balancer-backend-protocol'] == 'tcp'
    assert annotations['service.beta.kubernetes.io/aws-load-balancer-ssl-cert'] == ACM_CERT_ARN


def main():
    assert_disabled_by_default()
    assert_enabled_scoped_to_serving_deployment()
    assert_validation_failures()
    assert_migration_sa_isolation_failures()
    assert_legacy_config_env_stays_nonbreaking()
    assert_aws_nlb_hybrid_tls_service_contract()
    print('Studio transcript signing and hybrid TLS ingress contract passed.')


if __name__ == '__main__':
    main()
