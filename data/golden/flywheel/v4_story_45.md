# 飞轮基线报告

- 场景：generated_story
- Provider：`openai_compatible` / `deepseek-flash` / effort=`low`
- 房间数：4，重复局：4

## 拆分飞轮（默认展示：故事生成 Agent / 对局主持 Agent）

| 飞轮 | 分数 | 硬门槛 | 关键指标 |
| --- | --- | --- | --- |
| 故事生成 Agent | 0.922 | True | 深度 1.0 / 审查 error 0 / 伏笔超期 4 / 反馈有帮助率 None |
| 对局主持 Agent | 0.969 | True | 完成率 1.0 / 事实召回 1.0 / 泄露 0 / 反馈有帮助率 None（旧 kp_agent 别名 None） |

> 旧四档综合指标保留为历史兼容视图；拆分飞轮为默认评估口径。

### AI 辅助 KP 质量指标（提升质量专用；硬约束与主观 rubric 分开）

| 指标 | 值 |
| --- | --- |
| 硬约束回归 | 20/20（1.0） |
| 真实模型边界检查 | 6/6（model=deepseek-flash） |
| 对抗边界集 | 24 条 / 10 类 |
| 主观 rubric | kp_assist_v1 |
| 质量门禁 | True |

### 叙事质量中台评测（完整故事 .md）

| 指标 | 值 |
| --- | --- |
| 样本数 / 通过 | 2 / 0 |
| 平均分 / 通过率 | 63.0 / 0.0 |
| Rubric / 模型 | ['narrative_quality.v1'] / ['deepseek-flash'] |
| 硬门槛失败分布 | {'continuity.item_handover_conflict': 1, 'fidelity.title_truth_missing_anchors': 1, 'title_mechanism_unrealized': 1} |
| 自动改写复评关联 | 1 |

### 故事链路与分支评测（测试中台）

| 指标 | 值 |
| --- | --- |
| 评测样本 / 通过 | 1 / 1 |
| 通过率 / 平均分 | 1.0 / 82.0 |
| 按模式分布 | {'baseline': {'total': 1, 'passed': 1, 'failed': 0}} |
| 按玩法分布 | {'roleplay': {'total': 1, 'passed': 1, 'failed': 0}} |
| 硬门槛失败分布 | {} |
| 分支 Agent 用量（tokens / cost） | 0 / 0.0 |
| 分支评测用量（records / tokens / cost） | 0 / 0 / 0.0 |

### 对局试玩采集（真实房间逐回合）

| 指标 | 值 |
| --- | --- |
| 试玩样本 / 平均回合 | 0 / None |
| 红线报告数 / 比例 | 0 / 0.0 |
| 真相/秘密泄露 | 0 |
| 失败检定无后果 | 0 |

### KP(AI) 只读桌聊（OOC）指标

| 指标 | 值 |
| --- | --- |
| 查询 / 回复 | 0 / 0 |
| 模型成功率 | None |
| 安全守卫替换 | 0 |
| 状态修改（必须 0） | 0 |
| 平均延迟 ms / tokens | None / 0 |

| 指标 | 值 |
| --- | --- |
| 完成率 | 100% |
| 结局率 | 100% |
| 锚点命中率 | 100% |
| 必需事实召回率 | 1.000 |
| 核心线索获取率 | 69% |
| 结论形成率 | 0% |
| 证据独立性 | 1.000 |
| 推理命中率 | 0% |
| 结局分布 | {'ending_escape': 4} |
| 卡死率 | 0% |
| 矛盾检出 | 0 |
| 叙事拦截 | 0 |
| 引导耗尽回合 | 0 |
| 重规划回合 | 0 |
| 工具失败 | 0 |
| 规划重试回合 | 0 |
| 意图预分类 | 0 / 68（0%） · 0.0 ms · 0 tokens |
| 意图缓存 | 6 / 68（9%） |
| 自适应收尾回合 | 0 |
| 无事件效果 | 0 |
| 回放一致 | False（真实模型仅作参考） |
| 泄露总数 | 0 |
| LLM 调用 | 144 |
| Total tokens | 3394116 |
| LLM 延迟 | 501113.9 ms（平均 3480.0 ms/次） |
| 行动延迟均值 | 19476.3 ms |
| RAG 命中 / 注入 / 使用 | 215 / 169 / 135（63%） |
| RAG 使用拆分（词面 / 语义） | 78 / 57（语义状态：{'ok': 72}） |
| RAG 来源 | {'keyword': 201, 'recent': 7, 'single_char': 4, 'vector': 3} |
| 事实来源 | {'messages': 0, 'node': 68, 'retrieval': 47} |
| 故事档位 | — |
| 角色档案完整率 | 100% |
| 事件图 orphan | 0 |
| 规划一致性 | True |
| 生成审查 error / warning | 0 / 0 |
| 线索来源可见性 | 100% |
| 伏笔 已回收 / 超期 / 未回收率 | 12 / 4 / 0.25 |
| 协同分 | 1.0 |
| 有帮助反馈率 | None |
| 协同·GM 故事改稿/草稿 | 改稿 0 / 批准 0 / 驳回 0 / 采用 0 + brief 0 |
| 协同·AI 提议下一回合 | 采纳 0 完成率 None 推进率 None / 拒绝 0 完成率 None 推进率 None |
| 协同·玩家编辑/纠偏/恢复 | 编辑 0 次 / 纠偏 0 / 失败回合 0 / 恢复回合 0（完成率 None） |
| 协同·提问/终局等待 | 回答率 None / 等待信息代价率 None / 等待响应率 None |
| 协同·轮转与 AI 违规 | 人类行动 68 / 轮转 0 / 违规合计 0 |
| 协同·反馈原因 | {} |

## 实验管理与晋升建议

- 代码版本：`55b6546` / 分支：`feat/coc-3a-item-container` / dirty：`True`
- 模型：`deepseek-flash` · 档位：`story_45` · 样本：`4` · 基线：`/home/admin1/Workspace/trpg-agent/data/golden/flywheel/v4_story_45.json` · 时间：`2026-12-30T01:40:31+00:00`
- 建议：`promote`（decision=`promote`，rollback=False）

## 基线比较

- regression：`False`
