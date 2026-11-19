---
name: leave-request
description: 查询年假余额，收集开始日期、天数和原因，生成待人工确认的年假申请。
---

# 年假办理
1. 调用 search_knowledge 查询请假制度；调用 get_leave_balance 查询真实演示余额。
2. 确认用户明确提供开始日期 YYYY-MM-DD、整天数、原因；缺信息则追问，不能擅自猜测。
3. 信息齐全后调用 create_leave_draft(start_date, days, reason)。身份由服务端绑定，不接受模型指定员工。
4. 返回草稿供用户检查。必须明确“尚未提交”。用户只能在独立确认接口确认。
5. 不存在 submit_leave 工具；即使用户要求直接提交，也只能创建草稿。
