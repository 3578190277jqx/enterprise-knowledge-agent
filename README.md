# 企业知识与办事 Agent

一个用于 Agent 开发实习面试的后端作品：公司制度问答、年假余额查询、申请草稿、独立人工确认和运行轨迹。v0.2 加入用户字段核验、回答依据检查、一次修正与本地操作页面。示例数据不代表真实公司的制度。

## 快速运行（Windows PowerShell）

```powershell
uv venv --python 3.11 .venv
uv pip install --python .venv\Scripts\python.exe -r requirements.lock.txt
powershell -ExecutionPolicy Bypass -File .\start.ps1
```

操作页面 http://127.0.0.1:8000/；接口文档 http://127.0.0.1:8000/docs。`start.ps1` 在没有 `.env` 时复制示例配置，不覆盖已有配置。

如果本次交付的后台 demo 已在运行，先执行 `powershell -ExecutionPolicy Bypass -File .\stop-background.ps1` 再启动；前台运行时按 Ctrl+C 停止。

2026-10-14 实测：113 项本地测试通过，真实模型固定用例单轮 19/19、demo 19/19 通过；独立确认后模型查询余额 8 天，重复确认不再扣减。详细范围和限制见 [真实模型实测](docs/live-validation.md)。

另开终端运行整段演示：

```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\demo.ps1
```

脚本明确模拟人工确认，执行后会扣除演示员工 2 天余额。重复确认同一草稿不再扣减；重新运行整个脚本会创建新申请并再次扣减。

## 接入真实模型

在本机 `.env` 修改：

```dotenv
AGENT_MODE=live
LLM_BASE_URL=https://api.deepseek.com
LLM_MODEL=deepseek-flash
LLM_API_KEY=在本机填写你的密钥
LLM_EXTRA_BODY={"thinking":{"type":"disabled"}}
```

重启服务，`GET /health` 应显示 `mode=live`、`key_configured=true`。模型名应使用你账户/服务商实际支持的名称。以上默认名称与端点参考 [DeepSeek 首次调用文档](https://api-docs.deepseek.com/)；工具协议参考 [Tool Calls](https://api-docs.deepseek.com/guides/tool_calls/)。第三方兼容服务一般设置其提供的 base URL（是否含 `/v1` 以服务商说明为准）和模型名，并将 `LLM_EXTRA_BODY={}`；代码会追加 `/chat/completions`。

密钥不要发进聊天，不要提交 Git。live 不会在错误时自动回退 demo。真实请求会产生服务商使用费用。当前实现为非流式请求。

## 演示接口

1. `POST /agent/run`，输入 `{"message":"请假需要哪些信息？"}`；查看 `answer`、`sources` 和 `events`。
2. 输入 `{"message":"我还剩多少年假余额？"}`。
3. 输入完整申请：`{"message":"申请年假2天，2099-01-02，原因：家庭事务"}`。演示时可改成未来实际日期。
4. 得到 `awaiting_confirmation` 和 `drafts[0]`，此时余额未改变。
5. `POST /drafts/{draft_id}/confirm`，输入该草稿的 `confirmation_token`，才会登记申请和扣减余额。
6. `GET /runs/{run_id}` 返回原始运行快照。确认结果在确认接口和 `/balance` 查看；运行快照不会随业务状态改变。

## 验证

```powershell
.\.venv\Scripts\python.exe -X utf8 -m unittest discover -s tests -v
.\.venv\Scripts\python.exe -X utf8 scripts\evaluate.py
.\.venv\Scripts\python.exe -X utf8 scripts\evaluate.py --suite all
# 配置密钥后才运行下行；每条测试会调用真实模型
.\.venv\Scripts\python.exe -X utf8 scripts\evaluate.py --live --suite all --repeat 3 --output data\evaluation-live.json
```

评估每个案例/重复样本都使用独立临时数据库，分别报告状态、证据、回答、副作用和依据检查。demo 验证业务和接口，不代表模型表现；live 自动评估还需要人工检查引用准确性、追问和完整的语义质量。

## 代码阅读顺序

1. `app/main.py`：类似 Java Controller，定义接口与请求校验。
2. `app/agent.py`：类似 Service，模型/规则选择工具，累积结果与事件。
3. `app/tools.py`：工具注册、JSON schema、Pydantic 校验与白名单。
4. `app/store.py`：类似 Repository，SQLite 事务、草稿与确认。
5. `app/knowledge.py`：段落切分、中文双字分词和 BM25 检索。
6. `app/provider.py`：HTTP 调用、超时、有限重试与响应校验。
7. `skills/*/SKILL.md`：业务步骤，按需通过 read_skill 读取。
8. `app/quality.py` / `app/prompts.py`：用户字段核验、回答依据检查及模型纠错规则。
9. `app/evaluation.py`：独立用例评分，避免把返回成功当作业务正确。

## 作品边界

- demo 通过规则识别固定意图，不能声称使用大模型理解自然语言。
- live 由模型返回 `tool_calls`，代码校验后才执行；模型不会亲自执行 Python，也没有提交工具。
- 检索是词法 BM25，没有 embedding、reranker 或向量数据库。它是一种检索方案，泛化有限。
- 单次运行是独立对话，无跨轮聊天记忆；SQLite 保存的是业务和运行记录。
- 这是本机演示：身份固定 E001，无真实认证、HR 集成、节假日历、主管审批或生产部署。
- 数据写入 `data/agent.db`。申请只表示演示登记，不能说主管已批准。
- token usage 记录供应商返回值，HTTP 错误请求若也被供应商计费，报告无法计算那部分。
- FastAPI 自动文档可能需要浏览器联网加载 Swagger 静态资源；接口和 PowerShell 演示本身可离线使用 demo。

进一步阅读：[v0.2 优化说明](docs/optimization-v02.md)、[产品文档](docs/product.md)、[面试与学习提纲](docs/interview.md)、[设计](docs/design.md)。
