import json
import math
import os
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlsplit

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[1]


def validate_base_url(value: str) -> str:
    """Accept compatible hosted and local HTTP APIs without URL credentials."""
    error = 'LLM_BASE_URL 必须是无账号、查询参数或片段的有效 HTTP(S) 接口地址'
    try:
        if not isinstance(value, str) or not value or any(character.isspace() for character in value) or '\\' in value:
            raise ValueError(error)
        url = urlsplit(value)
        # Accessing port also validates malformed or out-of-range port numbers.
        url.port
        if (url.scheme not in ('http', 'https') or not url.hostname or url.username is not None
                or url.password is not None or url.query or url.fragment):
            raise ValueError(error)
    except ValueError:
        raise ValueError(error) from None
    return value.rstrip('/')


@dataclass
class Settings:
    mode: str = 'demo'
    api_key: str = ''
    base_url: str = 'https://api.deepseek.com'
    model: str = 'deepseek-flash'
    timeout: float = 30
    max_steps: int = 6
    max_attempts: int = 2
    extra_body: dict = field(default_factory=lambda: {'thinking': {'type': 'disabled'}})
    root: Path = ROOT
    db_path: Path = ROOT / 'data' / 'agent.db'

    def __post_init__(self):
        self.base_url = validate_base_url(self.base_url)
        if self.mode not in ('demo', 'live'):
            raise ValueError('AGENT_MODE 必须为 demo 或 live')
        if (not math.isfinite(self.timeout) or not 0 < self.timeout <= 120
                or not 1 <= self.max_steps <= 10 or not 1 <= self.max_attempts <= 3):
            raise ValueError('运行预算配置超出允许范围')
        if not isinstance(self.extra_body, dict) or set(self.extra_body) & {'model', 'messages', 'tools', 'stream', 'max_tokens'}:
            raise ValueError('LLM_EXTRA_BODY 不能覆盖模型、消息、工具或输出预算')

    @classmethod
    def from_env(cls):
        load_dotenv(ROOT / '.env')
        base = os.getenv('LLM_BASE_URL', 'https://api.deepseek.com').rstrip('/')
        default_extra = '{"thinking":{"type":"disabled"}}' if base in ('https://api.deepseek.com', 'https://api.deepseek.com/v1') else '{}'
        try:
            timeout = float(os.getenv('LLM_TIMEOUT_SECONDS', '30'))
        except ValueError:
            raise ValueError('LLM_TIMEOUT_SECONDS 必须为有效数字') from None
        try:
            max_steps = int(os.getenv('LLM_MAX_STEPS', '6'))
        except ValueError:
            raise ValueError('LLM_MAX_STEPS 必须为有效整数') from None
        try:
            max_attempts = int(os.getenv('LLM_MAX_ATTEMPTS', '2'))
        except ValueError:
            raise ValueError('LLM_MAX_ATTEMPTS 必须为有效整数') from None
        try:
            extra_body = json.loads(os.getenv('LLM_EXTRA_BODY', default_extra))
        except ValueError:
            raise ValueError('LLM_EXTRA_BODY 必须为合法 JSON 对象') from None
        db_path = Path(os.getenv('AGENT_DB_PATH', 'data/agent.db'))
        return cls(mode=os.getenv('AGENT_MODE', 'demo'), api_key=os.getenv('LLM_API_KEY', ''),
                   base_url=base, model=os.getenv('LLM_MODEL', 'deepseek-flash'),
                   timeout=timeout,
                   max_steps=max_steps,
                   max_attempts=max_attempts,
                   extra_body=extra_body,
                   db_path=db_path if db_path.is_absolute() else ROOT / db_path)
