"""Owner-scoped AI configuration and connection checks."""

from fastapi import APIRouter, Depends, HTTPException, Request
import httpx
from pydantic import BaseModel, ConfigDict, Field, SecretStr

from platform_app.ai import AIConfig, assistant, load_ai, query, service_urls, service_enabled
from platform_app.db import connection
from platform_app.deps import get_owned_bot
from platform_app.security import decrypt_bot_token, encrypt_bot_token


router = APIRouter(prefix='/api/bots/{bot_id}/ai', tags=['ai'])


class SettingsBody(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    config: AIConfig
    revision: int = Field(ge=0)
    api_key: SecretStr | None = None
    clear_key: bool = False


def public(config, key, revision):
    urls = service_urls()
    warning = None
    if config is None:
        warning = '原 AI 设置无法读取，已暂停 AI 处理。请重新选择服务并填写密钥，或关闭两项功能后移除密钥。'
    elif not service_enabled(config) and (key or config.translation or config.moderation):
        warning = '原 AI 服务已停用。请选择其他服务并填写新密钥，或关闭两项功能后移除密钥。'
    elif config.translation or config.moderation:
        if assistant(config, key) is None:
            warning = 'AI 密钥不可用，已暂停 AI 处理。请重新填写密钥并保存。'
    return {'config': config or AIConfig(), 'has_key': bool(key), 'revision': revision,
            'urls': urls, 'warning': warning}


def resolve(bot_id, body):
    previous, key, revision = load_ai(bot_id)
    if body.revision != revision:
        raise HTTPException(409, 'AI 设置已变更，请重新读取后再保存')
    url = body.config.base_url.rstrip('/').removesuffix('/chat/completions')
    body.config = body.config.model_copy(update={'base_url': url, 'custom': url not in service_urls()})
    same_service = previous is not None and previous.base_url == url
    removing = body.clear_key and not body.config.translation and not body.config.moderation
    if not service_enabled(body.config) and not (same_service and removing):
        raise HTTPException(422, '请填写公网 HTTPS 服务根地址，不能包含凭据、查询参数或片段')
    secret = body.api_key.get_secret_value().strip() if body.api_key else ''
    if body.clear_key or not same_service or not service_enabled(previous):
        key = None
    if secret:
        if body.clear_key or len(secret) > 1024 or not secret.isascii() or not secret.isprintable() or ' ' in secret:
            raise HTTPException(422, '请检查 API 密钥格式')
        key = encrypt_bot_token(secret)
    if not key and (body.config.moderation or body.config.translation):
        raise HTTPException(422, '启用 AI 功能前请填写当前服务的 API 密钥')
    return key


@router.get('')
def read(bot=Depends(get_owned_bot)):
    return public(*load_ai(bot['id']))


@router.put('')
def save(body: SettingsBody, request: Request, bot=Depends(get_owned_bot)):
    manager = request.app.state.manager
    bot_id = bot['id']
    with manager.lock(bot_id):
        manager.row(bot_id)
        key = resolve(bot_id, body)
        runtime = assistant(body.config, key)
        if (body.config.translation or body.config.moderation) and not runtime:
            raise HTTPException(422, '无法使用当前密钥，请重新填写')
        with connection() as db:
            db.execute('''INSERT INTO bot_ai(bot_id, config, encrypted_key, revision) VALUES(?,?,?,?)
                          ON CONFLICT(bot_id) DO UPDATE SET config=excluded.config,
                          encrypted_key=excluded.encrypted_key, revision=excluded.revision''',
                       (bot_id, body.config.model_dump_json(), key, body.revision + 1))
            db.commit()
        if instance := manager.instances.get(bot_id):
            instance.message_handler.ai = runtime
        return public(body.config, key, body.revision + 1)


@router.post('/test')
def check(body: SettingsBody, bot=Depends(get_owned_bot)):
    key = resolve(bot['id'], body)
    if not key:
        raise HTTPException(422, '测试连接前请填写 API 密钥')
    target = body.config.admin_language if body.config.translation else None
    english_target = target and target.lower().split('-')[0] == 'en'
    sample = '请问这件商品有现货吗？' if english_target else 'Hello, do you have this in stock?'
    try:
        result = query(body.config, decrypt_bot_token(key), sample,
                       body.config.moderation or not target, target, require_all=True)
        if target and (not result.translation or result.translation == sample or
                       result.language.lower().split('-')[0] != ('zh' if english_target else 'en')):
            raise HTTPException(502, '模型未正确识别示例语言或未返回有效译文，请检查模型设置')
    except httpx.HTTPStatusError as exc:
        raise HTTPException(502, f'AI 服务返回 HTTP {exc.response.status_code}，请检查密钥、模型和额度') from None
    except (httpx.TimeoutException, TimeoutError):
        raise HTTPException(504, 'AI 服务连接超时') from None
    except (httpx.HTTPError, ValueError, TypeError, KeyError, IndexError, AttributeError, RecursionError):
        raise HTTPException(502, 'AI 服务不可用，请检查模型是否支持 JSON 格式输出') from None
    return {'ok': True}
