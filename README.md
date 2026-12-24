# 企业知识与办事 Agent

Python / FastAPI 学习项目，演示制度问答、假期余额查询、请假草稿和人工确认。开发过程中使用 Codex 等 AI 工具辅助。

- 中文双字分词、预计算 BM25 倒排索引与加权同义词检索，支持单域隔离、跨域合并与 `GET /knowledge` 目录查询；不使用向量数据库。
- 统一安全与质量防线：demo 与 live 均剥离 `<document>` 引用块并拦截缺失/越权字段，覆盖中文数字与口语金额校验、假提交/假登记/假扣减拦截及技能 YAML frontmatter 隔离。
- 请假支持今天至大后天的相对日期。遇到“不要申请”、天数范围或非整天时会先停止建草稿，保留余额。
- 服务端控制工具白名单与参数，SQLite WAL 事务保障并发安全；支持草稿列表（`GET /drafts`）、人工确认与取消（`POST /drafts/{id}/confirm`、`/cancel`），重复确认/取消幂等且不暴露令牌。
- live 模式支持线程级 HTTP 会话复用、受限 `Retry-After` 退避及 Token 细分统计；接口附带安全响应头与 `Cache-Control: no-store`。
- 演示页面基于原生 HTML/CSS/JS（无构建工具），支持可点击 `[chunk_id]` 引用高亮定位、草稿确认/取消、字符计数、快捷键及四栏侧边栏（执行记录/最近运行/申请记录/制度目录）。

## 流程演示

**重复确认请假会扣两次吗**　演示员工有 10 天年假。创建两天的请假草稿时余额不变，本人确认后剩余 8 天。再次提交同一份申请，系统返回已有结果，不会重复扣减。

![重复确认请假会扣两次吗，16 秒循环动画](docs/demo/walkthrough.gif)

[高清 MP4](docs/demo/walkthrough.mp4) · [示例制度](knowledge/leave.md) · [事务实现](app/store.py)

> 动画根据仓库业务逻辑绘制，使用模拟数据，界面为示意图。

Python 3.11+（已在 3.12 验证），安装 `requirements.lock.txt` 后运行 `python -m uvicorn app.main:app --reload`（通过懒加载导出，导入 `app.main` 不产生数据库副作用），访问 `http://127.0.0.1:8000/`。默认 demo 模式，使用真实模型需复制 `.env.example` 为 `.env` 并自行配置密钥。

常用验证命令：
- 单元测试：`python -m unittest discover -s tests -q`（151 项通过）
- 确定性评测：`python scripts/evaluate.py --suite all --repeat 3`（27 条用例，81/81 通过）
- 离线基准测试：`python scripts/benchmark.py --output data/benchmark.json`（检索 Top-1/Recall@3/MRR、延迟分位与 16 线程并发压测）

项目采用虚构制度、演示身份和本地数据库，不代表已接入真实企业生产环境。
