"""Development quick start must be PostGIS, digest-pinned, and free of stored credentials."""
import base64
import subprocess

import yaml

FORBIDDEN = (
    'DevAdminPassword1!',
    'honua-dev-password',
    'dev-connection-encryption-master-key-00000001',
    'bitnami/postgresql',
)


def helm(*args):
    result = subprocess.run(
        ['helm', 'template', 'honua-dev', './honua', *args],
        capture_output=True, text=True)
    return result


def render(*args):
    result = helm('-f', 'honua/values-dev.yaml', *args)
    assert result.returncode == 0, result.stderr
    return result.stdout


def documents(text):
    return [document for document in yaml.safe_load_all(text) if document]


def decode(secret, key):
    return base64.b64decode(secret['data'][key]).decode()


def password_from_connection(connection):
    for part in connection.split(';'):
        name, _, value = part.partition('=')
        if name == 'Password':
            return value
    raise AssertionError('connection string has no Password field')


def postgis_image_ref():
    postgis = next(
        document for document in documents(render())
        if document.get('kind') == 'Deployment'
        and document['metadata']['name'].endswith('-postgis'))
    return postgis['spec']['template']['spec']['containers'][0]['image']


def assert_service_selects_only_server(docs):
    deployments = [document for document in docs if document.get('kind') == 'Deployment']
    server = next(deployment for deployment in deployments
                  if deployment['spec']['template']['spec']['containers'][0]['name'] == 'honua')
    services = [document for document in docs if document.get('kind') == 'Service'
                and document['metadata']['name'] == server['metadata']['name']]
    assert services
    for service in services:
        selector = service['spec']['selector']
        assert selector['app.kubernetes.io/component'] == 'server'
        matching = [deployment['metadata']['name'] for deployment in deployments
                    if selector.items() <= deployment['spec']['template']['metadata']['labels'].items()]
        assert matching == [server['metadata']['name']], matching


def render_once():
    text = render()
    for forbidden in FORBIDDEN:
        assert forbidden not in text, forbidden
    docs = documents(text)
    app_secret = next(
        document for document in docs
        if document.get('kind') == 'Secret'
        and document['metadata']['name'] == 'honua-dev-honua-secret')
    admin = decode(app_secret, 'HONUA_ADMIN_PASSWORD')
    database = decode(app_secret, 'ConnectionStrings__DefaultConnection')
    assert admin.startswith('Aa1!') and len(admin) >= 16
    assert any(not character.isalnum() for character in admin)
    fixture = decode(app_secret, 'Security__ConnectionEncryption__MasterKey')
    assert len(fixture) >= 32 and fixture != admin
    postgis_secret = next(
        document for document in docs
        if document.get('kind') == 'Secret'
        and document['metadata']['name'].endswith('-postgis'))
    postgis_password = postgis_secret['stringData']['password']
    assert password_from_connection(database) == postgis_password
    assert postgis_password.startswith('Aa1') and ';' not in postgis_password
    assert 'ConnectionStrings__redis' not in app_secret['data']
    assert 'redis' not in text.lower()
    postgis = next(
        document for document in docs
        if document.get('kind') == 'Deployment'
        and document['metadata']['name'].endswith('-postgis'))
    postgis_image = postgis['spec']['template']['spec']['containers'][0]['image']
    assert postgis_image.startswith('pgrouting/pgrouting@sha256:')
    assert 'readOnlyRootFilesystem' not in yaml.safe_dump(
        postgis['spec']['template']['spec']['containers'][0].get('securityContext', {}))
    init = next(
        document for document in docs
        if document.get('kind') == 'ConfigMap'
        and document['metadata']['name'].endswith('-postgis-init'))
    script = init['data']['10-extensions.sql']
    for extension in ('postgis', 'postgis_topology', 'pgrouting'):
        assert f'CREATE EXTENSION IF NOT EXISTS {extension}' in script
    mounts = postgis['spec']['template']['spec']['containers'][0]['volumeMounts']
    assert any(
        mount.get('name') == 'init' and mount.get('mountPath') == '/docker-entrypoint-initdb.d'
        for mount in mounts)
    init_volume = next(
        volume for volume in postgis['spec']['template']['spec']['volumes']
        if volume.get('name') == 'init')
    assert init_volume['configMap']['name'] == init['metadata']['name']
    for document in docs:
        if document.get('kind') != 'Job':
            continue
        image = document['spec']['template']['spec']['containers'][0]['image']
        assert '@sha256:' in image, image
    test_pod = next(
        document for document in docs
        if document.get('kind') == 'Pod' and document['metadata']['name'].endswith('-test-connection'))
    test_container = test_pod['spec']['containers'][0]
    assert test_container['securityContext']['runAsNonRoot'] is True
    assert test_container['image'].startswith('curlimages/curl@sha256:')
    assert any(volume.get('name') == 'tmp' for volume in test_pod['spec']['volumes'])
    test_env = {entry['name']: entry.get('value') for entry in test_container['env']}
    assert test_env['TEST_ATTEMPTS'] == '60'
    assert test_env['TEST_SLEEP_SECONDS'] == '10'
    notes_src = open('honua/templates/NOTES.txt', encoding='utf-8').read()
    assert 'Password' not in notes_src and 'adminPassword' not in notes_src
    for document in docs:
        if document.get('kind') in ('Secret',):
            continue
        rendered = yaml.safe_dump(document)
        assert admin not in rendered
        assert postgis_password not in rendered
        assert fixture not in rendered and app_secret['data']['Security__ConnectionEncryption__MasterKey'] not in rendered
    return admin, fixture


def main():
    first = render_once()
    second = render_once()
    assert all(left != right for left, right in zip(first, second))
    for overrides in (
            ('--set', 'image.digest=sha256:' + '1' * 64),
            ('--set', 'image.repository=example.invalid/honua'),
            ('-f', 'honua/ci-values/managed-keys.yaml'),
            ('--set', 'config.env.ASPNETCORE_ENVIRONMENT=Test')):
        assert 'Security__ConnectionEncryption__MasterKey' not in render(*overrides), overrides

    upgrade_docs = documents(render('--is-upgrade'))
    assert_service_selects_only_server(upgrade_docs)
    preflight = next(
        document for document in upgrade_docs
        if document.get('kind') == 'Job' and document['metadata']['name'].endswith('-preflight'))
    preflight_env = {
        item['name']: item['value']
        for item in preflight['spec']['template']['spec']['containers'][0]['env']
    }
    assert preflight_env['HONUA_PREFLIGHT_DATABASE_CHECK'] == 'false'

    pdb_text = render('--set', 'podDisruptionBudget.enabled=true')
    pdb = next(document for document in documents(pdb_text)
               if document.get('kind') == 'PodDisruptionBudget')
    assert pdb['spec']['selector']['matchLabels']['app.kubernetes.io/component'] == 'server'
    for document in documents(pdb_text):
        if document.get('kind') not in ('Deployment', 'Job'):
            continue
        labels = document['spec']['template']['metadata'].get('labels', {})
        name = document['metadata']['name']
        if name.endswith('-postgis') or document.get('kind') == 'Job':
            assert labels.get('app.kubernetes.io/component') != 'server', name

    production = helm(
        '-f', 'honua/values-dev.yaml',
        '-f', 'honua/ci-values/managed-keys.yaml',
        '--set', 'config.env.ASPNETCORE_ENVIRONMENT=Production')
    assert production.returncode != 0
    assert 'secret.generateCredentials requires Development or Test' in production.stderr

    both = helm(
        '-f', 'honua/values-dev.yaml',
        '--set', 'postgresql.enabled=true',
        '--set', 'postgresql.auth.username=honua',
        '--set', 'postgresql.auth.password=honua',
        '--set', 'postgresql.auth.database=honua')
    assert both.returncode != 0
    assert 'cannot both be true' in both.stderr

    # The server runs migrations once, at startup, and does not retry them in
    # Development mode. It must not start before chart-managed PostGIS accepts
    # TCP connections, or the pod never becomes ready.
    server = next(
        document for document in documents(render())
        if document.get('kind') == 'Deployment'
        and document['metadata']['name'] == 'honua-dev-honua')
    init_containers = server['spec']['template']['spec'].get('initContainers', [])
    wait = next(c for c in init_containers if c['name'] == 'wait-for-postgis')
    assert wait['image'] == postgis_image_ref(), wait['image']
    wait_env = {item['name']: item['value'] for item in wait['env']}
    assert wait_env == {
        'PGHOST': 'honua-dev-honua-postgis', 'PGPORT': '5432',
        'PGUSER': 'honua', 'PGDATABASE': 'honua'}
    assert 'pg_isready' in wait['command'][-1]
    assert wait['securityContext']['readOnlyRootFilesystem'] is True
    assert 'PASSWORD' not in yaml.safe_dump(wait).upper()
    # Pull credentials are pod-scoped and must cover both container images.
    for enabled, expected in (
            (True, ['server-registry', 'shared-registry', 'postgis-registry']),
            (False, ['server-registry', 'shared-registry'])):
        configured = documents(render(
            '--set', f'postgis.enabled={str(enabled).lower()}',
            '--set', 'secret.env.ConnectionStrings__DefaultConnection=Host=external;Database=honua',
            '--set', 'image.pullSecrets[0].name=server-registry',
            '--set', 'image.pullSecrets[1].name=shared-registry',
            '--set', 'postgis.imagePullSecrets[0].name=shared-registry',
            '--set', 'postgis.imagePullSecrets[1].name=postgis-registry'))
        server = next(d for d in configured if d.get('kind') == 'Deployment'
                      and d['metadata']['name'] == 'honua-dev-honua')
        pod = server['spec']['template']['spec']
        assert [secret['name'] for secret in pod['imagePullSecrets']] == expected
        assert any(c['name'] == 'wait-for-postgis' for c in pod.get('initContainers', [])) == enabled

    external = subprocess.run(
        ['helm', 'template', 'honua', './honua', '-f', 'honua/ci-values/base.yaml'],
        capture_output=True, text=True)
    assert external.returncode == 0, external.stderr
    assert 'wait-for-postgis' not in external.stdout

    release = open('.github/workflows/release.yml', encoding='utf-8').read()
    assert 'honua/values.yaml honua/values-dev.yaml' in release
    assert ".image.digest = strenv(SERVER_IMAGE_DIGEST)" in release
    assert ".image.tag = \"\"" in release
    assert ".image.pullPolicy = \"IfNotPresent\"" in release
    print('Development quick start contract passed')


if __name__ == '__main__':
    main()
