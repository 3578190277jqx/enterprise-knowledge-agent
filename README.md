# 企业知识与办事 Agent

Python / FastAPI 学习项目，演示制度问答、假期余额查询、请假草稿和人工确认。开发过程中使用 Codex 等 AI 工具辅助。

- 中文双字分词与 BM25 检索制度段落，返回引用；不使用向量数据库。
- 模型工具调用由服务端检查白名单与参数；独立确认后在 SQLite 事务内登记申请，重复确认不重复扣减。
- 包含演示页面、运行轨迹和自动化测试。

## 流程演示

**重复确认请假会扣两次吗**　演示员工有 10 天年假。创建两天的请假草稿时余额不变，本人确认后剩余 8 天。再次提交同一份申请，系统返回已有结果，不会重复扣减。

![重复确认请假会扣两次吗，16 秒循环动画](docs/demo/walkthrough.gif)

[高清 MP4](docs/demo/walkthrough.mp4) · [示例制度](knowledge/leave.md) · [事务实现](app/store.py)

> 动画根据仓库业务逻辑绘制，使用模拟数据，界面为示意图。

Python 3.11，安装 `requirements.lock.txt` 后运行 `python -m uvicorn app.main:app --reload`，访问 `http://127.0.0.1:8000/`；测试使用 `python -m unittest discover -s tests -q`。默认 demo 模式，使用真实模型需复制 `.env.example` 为 `.env` 并自行配置密钥。

项目采用虚构制度、演示身份和本地数据库，不代表已接入真实企业生产环境。
