# 人工盲评 1–5 分说明（仅盲评阶段使用）

请只阅读 `blind_pairs.json`（或 `review.html`）中的 A/B 故事，不要查看 `mapping.json`。
每对故事分别给 A 和 B 打分（1–5 整数），填写 `ratings_1to5.csv` 或另存为 `ratings_1to5_<rater>.csv`。

评分维度：

1. overall（整体故事质量）：1=难以成篇；3=可读但普通；5=完整、有吸引力、愿意继续读。
2. coherence（连贯性）：事件因果是否自洽、前后是否接得上。
3. consistency（一致性）：是否与已建立事实、角色、场景和世界规则一致，不跳戏。
4. relevance（相关性与指令遵循）：是否回应玩家行动与当前场景，不跑题。
5. engagement（吸引力）：是否让人想继续行动/继续读。
6. empathy（共情）：角色是否有可理解的动机与情感联结。
7. surprise（惊喜感）：转折是否合理但出乎意料。
8. complexity（复杂性）：情节与角色层次是否丰富而不混乱。
9. character_development（角色发展）：角色是否有选择、代价与变化。
10. surprise/character_development 之外的维度如不适用可留空，但 overall 必填。
11. world_atmosphere（世界与氛围）：设定是否可信，世界是否对行动有回应。

判分建议：
- 1=明显缺陷；2=较弱；3=合格；4=较好；5=很好；
- 不要因为篇幅长短、辞藻华丽或单个句子漂亮而忽略因果、一致性和沉浸感；
- 先完成相对偏好（`ratings.csv` 的 winner），再填分项分数。

注意：LLM Judge 只用于相对排序辅助，不替代人工评审；人工分项样本不足时只报告原始均分与样本数，不做可靠性结论。
