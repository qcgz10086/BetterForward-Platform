"""First-boot credentials for the standalone Compose deployment."""

from contextlib import contextmanager
import os
from pathlib import Path
import secrets
import tempfile


KEY_FILES = {'MASTER_ENCRYPTION_KEY': 'master.key', 'JWT_SECRET_KEY': 'jwt.key'}


def _read(path):
    if path.is_symlink() or not path.is_file():
        raise RuntimeError(f'请先恢复原密钥文件 {path.name}')
    value = path.read_text(encoding='utf-8').rstrip('\r\n')
    if not value.strip() or '\n' in value or '\r' in value:
        raise RuntimeError(f'{path.name} 内容无效，请从备份恢复')
    return value


def _create(path, value):
    # Publish a complete owner-only file without replacing an existing key.
    fd, temp = tempfile.mkstemp(dir=path.parent)
    try:
        with os.fdopen(fd, 'wb') as tmp:
            tmp.write((value + '\n').encode())
            tmp.flush()
            os.fsync(tmp.fileno())
        os.link(temp, path)
    except FileExistsError:
        pass
    finally:
        Path(temp).unlink(missing_ok=True)


def key_value(name):
    # Restore commands run outside the web application's lifespan.
    value = os.getenv(name)
    directory = os.getenv('BF_SECRETS_DIR')
    if not value and directory:
        return _read(Path(directory) / KEY_FILES[name])
    return value


@contextmanager
def compose_credentials():
    directory = os.getenv('BF_SECRETS_DIR')
    if not directory:
        yield
        return

    folder = Path(directory)
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    data = Path(os.getenv('DATA_DIR', './data')).expanduser().resolve()
    fresh = not (data / 'platform.db').exists() and not (data / 'tenants').exists()
    credentials = {}
    for name, filename in KEY_FILES.items():
        path = folder / filename
        supplied = os.getenv(name)
        if fresh and not path.exists():
            _create(path, supplied or secrets.token_hex(32))
        value = _read(path)
        if supplied and supplied != value:
            raise RuntimeError(f'{name} 与 {filename} 不一致，请检查安装目录')
        credentials[name] = value

    if fresh and not os.getenv('ADMIN_INIT_PASSWORD'):
        initial = folder / 'initial-admin-password'
        if not initial.exists():
            _create(initial, secrets.token_urlsafe(24))
        credentials['ADMIN_INIT_PASSWORD'] = _read(initial)

    previous = {key: os.getenv(key) for key in credentials}
    try:
        os.environ.update(credentials)
        yield
    finally:
        for key, value in previous.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
