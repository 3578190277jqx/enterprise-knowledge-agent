from pydantic import BaseModel, ConfigDict, Field, StrictInt, ValidationError, field_validator


class Arguments(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)


class Empty(Arguments):
    pass


class Search(Arguments):
    query: str = Field(min_length=1, max_length=2000)


class ReadSkill(Arguments):
    name: str = Field(min_length=1, max_length=64)


class LeaveDraft(Arguments):
    start_date: str
    days: StrictInt = Field(ge=1, le=30)
    reason: str = Field(min_length=1, max_length=200)

    @field_validator('reason')
    @classmethod
    def meaningful_reason(cls, value):
        if not value.strip():
            raise ValueError('原因不能为空')
        return value.strip()


class Tools:
    def __init__(self, store, knowledge, skills):
        self.registry = {
            'read_skill': (ReadSkill, lambda name: {'instructions': skills.read(name)}, '按名称读取完整业务 Skill 步骤'),
            'search_knowledge': (Search, lambda query: {'sources': knowledge.search(query)}, '检索公司制度原文，返回来源和 chunk_id'),
            'get_leave_balance': (Empty, store.balance, '查询当前演示员工的年假余额'),
            'create_leave_draft': (LeaveDraft, store.create_draft, '创建年假申请草稿；不会提交或扣减余额；信息缺失先追问'),
        }

    def schemas(self) -> list[dict]:
        return [{'type': 'function', 'function': {'name': name, 'description': description,
                 'parameters': model.model_json_schema()}}
                for name, (model, _, description) in self.registry.items()]

    def execute(self, name: str, arguments: dict) -> dict:
        if name not in self.registry:
            return {'ok': False, 'error': '工具不在白名单中'}
        model, function, _ = self.registry[name]
        try:
            parsed = model.model_validate(arguments)
            return {'ok': True, 'data': function(**parsed.model_dump())}
        except ValidationError:
            return {'ok': False, 'error': '参数不合法，请按工具 schema 提供参数'}
        except (ValueError, LookupError) as error:
            return {'ok': False, 'error': str(error)}
