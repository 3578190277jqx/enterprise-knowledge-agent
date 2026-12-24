import threading
import time
from contextlib import contextmanager

import httpx

from app.config import validate_base_url


class ProviderError(Exception):
    pass


def _retry_delay(response: httpx.Response | None, attempt: int) -> float:
    if response is not None and response.status_code in (429, 503):
        header = response.headers.get('retry-after')
        if header is not None:
            try:
                return min(max(float(header.strip()), 0.0), 2.0)
            except ValueError:
                pass
    return 0.2 * attempt


class ChatProvider:
    def __init__(self, settings, transport=None):
        self.settings, self.transport = settings, transport
        self._local = threading.local()

    @contextmanager
    def session(self):
        existing = getattr(self._local, 'client', None)
        if existing is not None:
            yield existing
            return
        with httpx.Client(timeout=self.settings.timeout, transport=self.transport) as client:
            self._local.client = client
            try:
                yield client
            finally:
                self._local.client = None

    def _send(self, client: httpx.Client, endpoint: str, body: dict) -> dict:
        for attempt in range(1, self.settings.max_attempts + 1):
            try:
                response = client.post(
                    endpoint,
                    headers={'Authorization': f'Bearer {self.settings.api_key}'},
                    json=body,
                )
                if response.status_code == 429 or response.status_code >= 500:
                    if attempt < self.settings.max_attempts:
                        time.sleep(_retry_delay(response, attempt))
                        continue
                if response.is_error:
                    raise ProviderError(f'模型服务 HTTP {response.status_code}；请检查配置或稍后重试')
                try:
                    data = response.json()
                    if not isinstance(data, dict):
                        raise ValueError('Invalid response')
                    message = data['choices'][0]['message']
                    if not isinstance(message, dict) or message.get('role') != 'assistant':
                        raise ValueError('Invalid message')
                    usage = data.get('usage')
                    if usage is None:
                        usage = {}
                    if not isinstance(usage, dict):
                        raise ValueError('Invalid usage')
                    return {'message': message, 'usage': usage, 'attempts': attempt}
                except (ValueError, KeyError, IndexError, TypeError):
                    raise ProviderError('模型响应格式不符合 Chat Completions 协议') from None
            except (httpx.TimeoutException, httpx.NetworkError):
                if attempt == self.settings.max_attempts:
                    raise ProviderError('模型请求超时或网络不可用，已用完重试次数') from None
                time.sleep(0.2 * attempt)
            except (httpx.HTTPError, httpx.InvalidURL):
                raise ProviderError('模型连接失败，请检查接口配置') from None
        raise ProviderError('模型请求失败')

    def complete(self, messages: list[dict], tools: list[dict]) -> dict:
        if not self.settings.api_key:
            raise ProviderError('live 模式需要在本机 .env 填写 LLM_API_KEY')
        try:
            endpoint = validate_base_url(self.settings.base_url) + '/chat/completions'
        except ValueError:
            raise ProviderError('模型接口地址配置不合法，请检查 LLM_BASE_URL') from None
        body = {**self.settings.extra_body, 'model': self.settings.model, 'messages': messages,
                'tools': tools, 'stream': False, 'max_tokens': 1200}
        # Keys and upstream bodies are deliberately never placed in events/errors.
        active_client = getattr(self._local, 'client', None)
        if active_client is not None:
            return self._send(active_client, endpoint, body)
        with httpx.Client(timeout=self.settings.timeout, transport=self.transport) as client:
            return self._send(client, endpoint, body)
