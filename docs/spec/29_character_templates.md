# 角色职业模板工具（2026-12-07）

## 目标

把角色 Agent 的职业/信念/暗线兜底从代码里抽出来，变成可写入、可保留、
可调用的模板工具。

## 数据

新增 `character_template` 表：

- `key`：唯一标识，如 `archaeologist`
- `label`：展示职业，如“考古学家”
- `aliases_json`：中文/英文别名
- `belief`：默认信念
- `secret_line`：默认暗线
- `description`：职业描述
- `source`：`builtin` / `custom`
- `status`：`active`

迁移：`0022_character_templates`。

## 内置模板

- 考古学家
- 学者
- 医生
- 记者
- 侦探
- 作家
- 地下打手
- 调查员

内置模板只在缺失时插入，不覆盖用户修改。

## 服务

`app/application/character_template_service.py`

- `list_templates()`：列出 active 模板；
- `match(text)`：按 key/label/alias 最长命中；
- `save_template(...)`：写入/更新并保留；
- 角色 Agent 的 `_fill_basic_fields` / `_suggest_secret` 优先调用模板，
  不再内联职业/信念字典；
- 内置模板的 `belief` 只是历史数据，不再自动注入新角色卡；
- 自建模板（`source=custom`）的 `belief` 仍会沿用。

## 工具

`scripts/character_template.py`

```bash
# 列出
.venv/bin/python scripts/character_template.py list

# 匹配
.venv/bin/python scripts/character_template.py match "我想成为潜水员"

# 写入并保留
.venv/bin/python scripts/character_template.py save \
  --key diver --label 潜水员 \
  --aliases 潜水员,潜水 \
  --belief "水下没有秘密，只有还没被看见的东西。" \
  --secret-line "我隐瞒了一次没有上报的沉船事故。"
```

## 边界

- 模板只提供默认值，不直接改角色卡；
- 模型已返回的字段优先，模板只补缺失/默认值；
- 信念不做模板句填充：内置模板的 belief 不进入新卡；
- 模板匹配是字符串别名匹配，不是语义模型；
- 性别字段尚未进入角色 schema/表单/面板；
- 模板工具目前是 CLI/服务，不是 LLM 工具网关里的工具。

## 测试

- 内置考古学家模板可匹配；
- 自定义潜水员/摄影师模板可写入并匹配；
- 角色 Agent 使用自定义模板生成职业、信念、暗线。
