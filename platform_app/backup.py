"""Password-protected, streaming backups for a bot or an entire installation."""

import argparse
from contextlib import closing, contextmanager
from datetime import datetime, timezone
from getpass import getpass
import hashlib
import json
import os
from pathlib import Path
import shutil
import sqlite3
import tempfile
import zipfile
import zlib

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
from fastapi import HTTPException

from platform_app.legacy_import import MAX_KEYWORDS, import_snapshot, keyword_file_bytes, read_keywords, validate_migrated_db
from platform_app.security import decrypt_bot_token


MAGIC = b'BFB1'
SALT_SIZE, IV_SIZE, TAG_SIZE = 16, 12, 16
BLOCK = 256 * 1024
MAX_DB = 128 * 1024 * 1024
MAX_SITE_DB = 8 * 1024 * 1024 * 1024
MAX_BOT_FILE = MAX_DB + MAX_KEYWORDS + 1024 * 1024
MAX_MANIFEST = 64 * 1024
CATALOG_CHANGED = '备份期间机器人清单或配置有变动，请重试'


class BackupError(ValueError):
    pass


def _derive(password, header):
    salt = header[len(MAGIC):len(MAGIC) + SALT_SIZE]
    return hashlib.pbkdf2_hmac('sha256', password.encode(), salt, 600_000, dklen=32)


def _encrypt(source, destination, password):
    header = MAGIC + os.urandom(SALT_SIZE + IV_SIZE)
    cipher = Cipher(algorithms.AES(_derive(password, header)), modes.GCM(header[-IV_SIZE:])).encryptor()
    cipher.authenticate_additional_data(header)
    with source.open('rb') as src, destination.open('xb') as out:
        out.write(header)
        while block := src.read(BLOCK):
            out.write(cipher.update(block))
        out.write(cipher.finalize())
        out.write(cipher.tag)


def _decrypt(src, destination, password):
    src.seek(0)
    size = len(MAGIC) + SALT_SIZE + IV_SIZE
    header = src.read(size)
    if len(header) != size or not header.startswith(MAGIC) or src.seek(0, 2) <= size + TAG_SIZE:
        raise BackupError('请选择完整的 BetterForward 备份文件（.bfb）')
    remaining = src.seek(-TAG_SIZE, 2) - size
    tag = src.read(TAG_SIZE)
    src.seek(size)
    cipher = Cipher(algorithms.AES(_derive(password, header)), modes.GCM(header[-IV_SIZE:], tag)).decryptor()
    cipher.authenticate_additional_data(header)
    # Only a private staging directory receives bytes before GCM authentication completes.
    with destination.open('xb') as out:
        while remaining:
            block = src.read(min(BLOCK, remaining))
            if not block:
                raise BackupError('备份文件不完整')
            remaining -= len(block)
            out.write(cipher.update(block))
        try:
            out.write(cipher.finalize())
        except InvalidTag as exc:
            raise BackupError('备份密码错误或文件已损坏') from exc


def _check_identity(telegram, ciphertext):
    try:
        identity = decrypt_bot_token(ciphertext).partition(':')[0]
    except ValueError as exc:
        raise BackupError('无法解密机器人 Token，请使用原平台的 MASTER_ENCRYPTION_KEY') from exc
    if identity != str(telegram):
        raise BackupError('机器人 Token 与机器人身份不一致')


def _snapshot(source, target, limit):
    with closing(sqlite3.connect(source.as_uri() + '?mode=ro', uri=True)) as db, \
            closing(sqlite3.connect(target)) as copy:
        if db.execute('PRAGMA page_count').fetchone()[0] * db.execute('PRAGMA page_size').fetchone()[0] > limit:
            raise BackupError(f'数据库超过备份上限 {limit // (1024 * 1024)} MiB')
        db.backup(copy, pages=256)
        if target.stat().st_size > limit:
            raise BackupError('备份期间数据库超过大小上限，请重试')
        if copy.execute('PRAGMA quick_check').fetchone() != ('ok',):
            raise BackupError('数据库完整性检查失败')


def _catalog_rows(conn):
    # Compare the actual routing and ownership fields, including same-second changes.
    return conn.execute('''SELECT b.id,b.tg_bot_id,b.group_id,b.language,b.encrypted_token,
                                  b.bot_uid,b.webhook_secret,b.tg_api_url,b.is_enabled,b.owner_id,u.is_active,
                                  a.revision,b.panel_only
                           FROM tenant_bots b JOIN users u ON u.id=b.owner_id
                           LEFT JOIN bot_ai a ON a.bot_id=b.id ORDER BY b.id''').fetchall()


def _validate_catalog(conn):
    if conn.execute('PRAGMA foreign_key_check').fetchone():
        raise BackupError('平台数据库完整性检查失败')
    if not conn.execute("SELECT 1 FROM users WHERE role='admin' AND is_active=1").fetchone():
        raise BackupError('备份缺少可用的管理员账户')


def _bot_entry(manager, bot_id, folder, archive, platform):
    prefix = f'tenants/bot_{bot_id}/' if platform else ''
    with manager.lock(bot_id):
        try:
            row = manager.row(bot_id)
        except HTTPException as exc:
            if platform and exc.status_code == 404:
                raise BackupError(CATALOG_CHANGED) from exc
            raise
        db = manager.storage_path(bot_id)
        keywords = db.with_name('spam_keywords.json')
        copy = folder / 'storage.db'
        _snapshot(db, copy, MAX_SITE_DB if platform else MAX_DB)
        with closing(sqlite3.connect(copy)) as conn:
            validate_migrated_db(conn)
            group = conn.execute("SELECT value FROM settings WHERE key='platform_group_id'").fetchone()
            if int(group[0] if group else 0) != (row['group_id'] or 0):
                raise BackupError('话题群与数据库不一致，请检查连接设置后重试')
        if keywords.exists():
            with keywords.open('rb') as src:
                words = src.read(MAX_KEYWORDS + 1)
        elif row['group_id'] is None and group is None:
            # Older, never-bound bots had no keyword file until their first startup.
            words = b'{"keywords":[]}'
        else:
            raise BackupError(f'机器人 {bot_id} 的垃圾词文件缺失，请先检查 spam_keywords.json')
        if len(words) > MAX_KEYWORDS:
            raise BackupError('垃圾词文件上限为 2 MiB')
        try:
            read_keywords(words.decode('utf-8'))
        except (ValueError, RecursionError) as exc:
            raise BackupError(f'机器人 {bot_id} 的垃圾词文件无效，请检查 UTF-8 编码和 JSON 格式') from exc
    archive.write(copy, prefix + 'storage.db')
    archive.writestr(prefix + 'spam_keywords.json', words)
    copy.unlink()
    return {key: row[key] for key in ('tg_bot_id', 'tg_bot_username', 'group_id', 'language', 'panel_only')}


def create_backup(manager, folder, password, bot_id=None):
    platform = bot_id is None
    kind = 'platform' if platform else 'bot'
    manifest = {'version': 1, 'kind': kind, 'created_at': datetime.now(timezone.utc).isoformat()}
    output = folder / 'backup.bfb'
    bundle = folder / 'bundle.zip'
    with zipfile.ZipFile(bundle, 'x', zipfile.ZIP_DEFLATED, compresslevel=3) as archive:
        if platform:
            catalog = folder / 'platform.db'
            _snapshot(manager.settings.platform_db_path, catalog, MAX_SITE_DB)
            with closing(sqlite3.connect(catalog)) as conn:
                _validate_catalog(conn)
                rows = _catalog_rows(conn)
            archive.write(catalog, 'platform.db')
            catalog.unlink()
            for tenant, telegram, group, language, ciphertext, *_ in rows:
                _check_identity(telegram, ciphertext)
                info = _bot_entry(manager, tenant, folder, archive, True)
                if (info['tg_bot_id'], info['group_id'], info['language']) != (telegram, group, language):
                    raise BackupError(CATALOG_CHANGED)
        else:
            manifest.update(_bot_entry(manager, bot_id, folder, archive, False))
        archive.writestr('manifest.json', json.dumps(manifest))
    _encrypt(bundle, output, password)
    bundle.unlink()
    if platform:
        with closing(sqlite3.connect(manager.settings.platform_db_path.as_uri() + '?mode=ro', uri=True)) as conn:
            if _catalog_rows(conn) != rows:
                raise BackupError(CATALOG_CHANGED)
    return output


def _read_member(archive, name, limit):
    if archive.getinfo(name).file_size > limit:
        raise BackupError('备份内的文件超过大小限制')
    with archive.open(name) as src:
        return src.read(limit + 1)


def _unpack_db(archive, name, target, limit):
    if not 0 < archive.getinfo(name).file_size <= limit:
        raise BackupError('备份内的数据库大小不符合要求')
    with archive.open(name) as src, target.open('xb') as out:
        shutil.copyfileobj(src, out, BLOCK)


@contextmanager
def _verified_archive(src, folder, password, kind):
    packed = folder / 'verified.zip'
    _decrypt(src, packed, password)
    try:
        with zipfile.ZipFile(packed) as archive:
            names = archive.namelist()
            if len(names) != len(set(names)) or any(m.flag_bits & 1 or m.compress_type not in (
                    zipfile.ZIP_DEFLATED, zipfile.ZIP_STORED) for m in archive.infolist()):
                raise BackupError('备份内容重复或文件格式不受支持')
            manifest = json.loads(_read_member(archive, 'manifest.json', MAX_MANIFEST))
            if not isinstance(manifest, dict) or manifest.get('version') != 1:
                raise BackupError('不支持此备份版本')
            if manifest.get('kind') != kind:
                raise BackupError('请选择单个机器人的备份' if kind == 'bot' else '请选择整个平台的备份')
            yield archive, manifest
    except BackupError:
        raise
    except (zipfile.BadZipFile, zlib.error, KeyError, TypeError, ValueError, EOFError, RecursionError,
            NotImplementedError, sqlite3.Error) as exc:
        raise BackupError('备份内容无效，请重新导出') from exc


def restore_bot(manager, src, password, token, owner_id, tg_api_url=''):
    if src.seek(0, 2) > MAX_BOT_FILE:
        raise BackupError('机器人备份文件不能超过 131 MiB')
    with tempfile.TemporaryDirectory(dir=manager.settings.data_dir, prefix='backup-') as staging:
        folder = Path(staging)
        with _verified_archive(src, folder, password, 'bot') as (archive, meta):
            if set(archive.namelist()) != {'storage.db', 'spam_keywords.json', 'manifest.json'}:
                raise BackupError('机器人备份包含未知文件或缺少必要文件')
            telegram, group, language = meta['tg_bot_id'], meta['group_id'], meta['language']
            if (type(telegram) is not int or telegram < 1 or language not in ('zh_CN', 'en_US', 'ja_JP') or
                    (group is not None and (type(group) is not int or not -(2**52) <= group < 0))):
                raise BackupError('机器人或话题群信息无效')
            if token.partition(':')[0] != str(telegram):
                raise BackupError('请填写备份对应机器人的 Token')
            db = folder / 'storage.db'
            _unpack_db(archive, 'storage.db', db, MAX_DB)
            keywords = _read_member(archive, 'spam_keywords.json', MAX_KEYWORDS)
            if not keywords:
                raise BackupError('备份缺少垃圾词数据')
        return import_snapshot(manager, owner_id, token, group, language, db, keywords,
                               expected_tg_id=telegram, tg_api_url=tg_api_url,
                               panel_only=bool(meta.get('panel_only', False)))


def _restore_platform_files(archive, data):
    catalog = data / 'platform.db'
    _unpack_db(archive, 'platform.db', catalog, MAX_SITE_DB)
    with closing(sqlite3.connect(catalog)) as conn:
        if conn.execute('PRAGMA quick_check').fetchone() != ('ok',):
            raise BackupError('平台数据库完整性检查失败')
        _validate_catalog(conn)
        bots = conn.execute('SELECT id,tg_bot_id,encrypted_token,group_id FROM tenant_bots').fetchall()
        for _, telegram, ciphertext, _ in bots:
            _check_identity(telegram, ciphertext)
    expected = {'platform.db', 'manifest.json'}
    for bot_id, _, _, group in bots:
        if type(bot_id) is not int or bot_id < 1:
            raise BackupError('机器人编号无效')
        prefix = f'tenants/bot_{bot_id}/'
        expected.update([prefix + 'storage.db', prefix + 'spam_keywords.json'])
        tenant = data / prefix
        tenant.mkdir(parents=True, mode=0o700)
        _unpack_db(archive, prefix + 'storage.db', tenant / 'storage.db', MAX_SITE_DB)
        with closing(sqlite3.connect(tenant / 'storage.db')) as conn:
            if conn.execute('PRAGMA quick_check').fetchone() != ('ok',):
                raise BackupError(f'机器人 {bot_id} 的数据库完整性检查失败')
            validate_migrated_db(conn)
            value = conn.execute("SELECT value FROM settings WHERE key='platform_group_id'").fetchone()
            if int(value[0] if value else 0) != (group or 0):
                raise BackupError(f'机器人 {bot_id} 的话题群不一致')
        keywords = _read_member(archive, prefix + 'spam_keywords.json', MAX_KEYWORDS)
        (tenant / 'spam_keywords.json').write_bytes(keyword_file_bytes(keywords))
    if expected != set(archive.namelist()):
        raise BackupError('平台备份内容与机器人清单不一致')


def restore_platform(source, destination, password):
    """Publish only after every tenant and encrypted token has passed validation."""
    target = Path(destination).absolute()
    if target.exists() or target.is_symlink():
        raise BackupError('目标目录已存在，请指定一个新目录')
    with tempfile.TemporaryDirectory(dir=target.parent, prefix='.bf-restore-') as staging:
        folder = Path(staging)
        data = folder / 'data'
        data.mkdir(mode=0o700)
        with Path(source).open('rb') as src, _verified_archive(src, folder, password, 'platform') as (archive, _):
            _restore_platform_files(archive, data)
        data.rename(target)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description='将 BetterForward 平台备份恢复到新目录')
    parser.add_argument('backup', type=Path)
    parser.add_argument('destination', type=Path)
    args = parser.parse_args()
    try:
        restore_platform(args.backup, args.destination, getpass('备份密码：'))
    except (BackupError, OSError) as exc:
        parser.exit(1, f'恢复失败：{exc}\n')
    print(f'数据已恢复至 {args.destination}。请保留原主密钥并确认旧实例已停止，再启动新平台。')
