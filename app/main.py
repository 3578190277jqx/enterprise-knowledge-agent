from typing import Literal

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.agent import Agent
from app.config import Settings


class RunInput(BaseModel):
    model_config = ConfigDict(extra='forbid')
    message: str = Field(min_length=1, max_length=2000,
        examples=['请假需要哪些信息？', '我还剩多少年假余额？', '申请年假2天，2099-01-02，原因：家庭事务'])

    @field_validator('message')
    @classmethod
    def nonblank(cls, value):
        if not value.strip():
            raise ValueError('请输入问题')
        return value.strip()


class ConfirmInput(BaseModel):
    model_config = ConfigDict(extra='forbid')
    confirmation_token: str = Field(min_length=1, max_length=128)


def create_app(settings=None):
    settings = settings or Settings.from_env()
    agent = Agent(settings)
    api = FastAPI(title='企业办事 Agent · 实习作品', version='0.2.0',
        description='模拟公司制度与请假办理。demo 为规则演示；live 为真实模型。身份固定 E001，仅供本机学习。')
    api.state.agent = agent

    @api.middleware('http')
    async def security_headers(request: Request, call_next):
        response = await call_next(request)
        response.headers.setdefault('X-Content-Type-Options', 'nosniff')
        response.headers.setdefault('X-Frame-Options', 'SAMEORIGIN')
        response.headers.setdefault('Referrer-Policy', 'same-origin')
        if not request.url.path.startswith('/assets/'):
            response.headers.setdefault('Cache-Control', 'no-store')
        return response

    web_directory = settings.root / 'web'
    if web_directory.is_dir():
        api.mount('/assets', StaticFiles(directory=web_directory), name='assets')

    @api.get('/', include_in_schema=False)
    def dashboard():
        index = web_directory / 'index.html'
        if not index.is_file():
            raise HTTPException(404, '演示页面尚未安装')
        return FileResponse(index, media_type='text/html')

    @api.get('/health', tags=['运行状态'])
    def health():
        return {'status': 'ok', 'mode': settings.mode, 'model': settings.model if settings.mode == 'live' else None,
                'key_configured': bool(settings.api_key), 'demo_employee': 'E001'}

    @api.get('/skills', tags=['能力目录'])
    def skills():
        return agent.skills.catalog()

    @api.get('/knowledge', tags=['能力目录'], summary='查看已索引制度文档目录',
             description='返回文档文件名、标题、段落数与片段预览。')
    def knowledge():
        return agent.knowledge.list_documents()

    @api.get('/balance', tags=['演示业务'])
    def balance():
        return agent.store.balance()

    @api.post('/agent/run', tags=['Agent'], summary='运行制度问答或请假办理',
              description='返回回答、来源、工具事件和运行状态。awaiting_confirmation 表示只生成草稿，尚未提交、未扣余额。')
    def run(body: RunInput):
        return agent.run(body.message)

    @api.get('/runs', tags=['运行状态'], summary='查看最近运行摘要',
             description='按保存顺序从新到旧返回，最多 50 条。不包含草稿、确认令牌或原始工具载荷。')
    def list_runs(limit: int = Query(default=10, ge=1, le=50)):
        return agent.store.list_runs(limit)

    @api.get('/runs/{run_id}', tags=['运行状态'], summary='查看原始运行快照',
             description='返回该次运行保存时的完整结果。确认后的当前草稿状态请查询 GET /drafts/{draft_id}。')
    def get_run(run_id: str):
        try:
            return agent.store.get_run(run_id)
        except LookupError as error:
            raise HTTPException(404, str(error)) from None

    @api.get('/drafts', tags=['演示业务'], summary='查看最近申请草稿',
             description='按保存顺序从新到旧返回申请摘要，不包含确认令牌。')
    def list_drafts(
        limit: int = Query(default=20, ge=1, le=50),
        status: Literal['pending', 'submitted', 'cancelled'] | None = None,
    ):
        return agent.store.list_drafts(limit=limit, status=status)

    @api.get('/drafts/{draft_id}', tags=['演示业务'], summary='查看草稿当前状态',
             description='返回申请字段和当前 pending/submitted/cancelled 状态，不返回确认令牌。')
    def get_draft(draft_id: str):
        try:
            return agent.store.get_draft(draft_id)
        except LookupError as error:
            raise HTTPException(404, str(error)) from None

    @api.post('/drafts/{draft_id}/confirm', tags=['演示业务'], summary='人工确认并登记申请',
              description='校验该草稿的令牌后登记申请并扣减余额。重复确认同一草稿不会再次扣减。')
    def confirm(draft_id: str, body: ConfirmInput):
        try:
            return agent.store.confirm(draft_id, body.confirmation_token)
        except LookupError as error:
            raise HTTPException(404, str(error)) from None
        except ValueError as error:
            raise HTTPException(400, str(error)) from None

    @api.post('/drafts/{draft_id}/cancel', tags=['演示业务'], summary='取消待确认草稿',
              description='校验令牌后将 pending 草稿标记为 cancelled；已提交申请无法取消，重复取消幂等。')
    def cancel(draft_id: str, body: ConfirmInput):
        try:
            return agent.store.cancel_draft(draft_id, body.confirmation_token)
        except LookupError as error:
            raise HTTPException(404, str(error)) from None
        except ValueError as error:
            raise HTTPException(400, str(error)) from None

    return api


def __getattr__(name: str):
    if name == 'app':
        return create_app()
    raise AttributeError(f'module {__name__!r} has no attribute {name!r}')
