"""Authenticated export and migration routes."""

from datetime import datetime, timezone
from pathlib import Path
import sqlite3
import tempfile
import threading

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from platform_app.backup import BackupError, create_backup, restore_bot
from platform_app.deps import get_owned_bot, require_admin
from platform_app.routers.bots import CreateBotBody


router = APIRouter(tags=['backups'])
_jobs = threading.BoundedSemaphore(1)


class BackupRequest(BaseModel):
    password: str = Field(min_length=10, max_length=256)


class BackupDownload(FileResponse):
    def __init__(self, path, filename, directory):
        self.directory = directory
        super().__init__(path, filename=filename, media_type='application/octet-stream',
                         headers={'Cache-Control': 'private, no-store', 'X-Content-Type-Options': 'nosniff'})

    async def __call__(self, scope, receive, send):
        try:
            await super().__call__(scope, receive, send)
        finally:
            self.directory.cleanup()


def _export(manager, password, bot_id=None):
    if not password.strip():
        raise HTTPException(422, '备份密码不能全为空格')
    if not _jobs.acquire(blocking=False):
        raise HTTPException(409, '正在处理另一份备份，请稍后重试')
    folder = None
    try:
        folder = tempfile.TemporaryDirectory(dir=manager.settings.data_dir, prefix='backup-')
        path = create_backup(manager, Path(folder.name), password, bot_id)
        name = 'platform' if bot_id is None else f'bot-{bot_id}'
        stamp = datetime.now(timezone.utc).strftime('%Y%m%d-%H%M%SZ')
        response = BackupDownload(path, f'betterforward-{name}-{stamp}.bfb', folder)
        folder = None
        return response
    except BackupError as exc:
        raise HTTPException(503, str(exc)) from exc
    except (OSError, TypeError, ValueError, RecursionError, sqlite3.Error) as exc:
        raise HTTPException(503, '备份失败，请检查数据库、垃圾词文件和磁盘空间') from exc
    finally:
        _jobs.release()
        if folder is not None:
            folder.cleanup()


@router.post('/api/bots/{bot_id}/backup', response_class=FileResponse)
def export_bot(body: BackupRequest, request: Request, bot=Depends(get_owned_bot)):
    return _export(request.app.state.manager, body.password, bot['id'])


@router.post('/api/admin/backup', response_class=FileResponse)
def export_platform(body: BackupRequest, request: Request, admin=Depends(require_admin)):
    return _export(request.app.state.manager, body.password)


@router.post('/api/admin/restore-bot', status_code=201)
def restore_bot_api(request: Request, owner_id: int = Form(..., gt=0),
                    token: str = Form(..., min_length=8, max_length=256),
                    password: str = Form(..., min_length=10, max_length=256),
                    backup: UploadFile = File(...), tg_api_url: str = Form(''), admin=Depends(require_admin)):
    if not _jobs.acquire(blocking=False):
        raise HTTPException(409, '正在处理另一份备份，请稍后重试')
    try:
        endpoint = CreateBotBody.validate_api_url(tg_api_url)
        return restore_bot(request.app.state.manager, backup.file, password, token, owner_id, endpoint)
    except BackupError as exc:
        raise HTTPException(422, str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(422, 'Telegram API 地址无效') from exc
    except OSError as exc:
        raise HTTPException(503, '恢复失败，请检查数据目录和磁盘空间') from exc
    finally:
        _jobs.release()
