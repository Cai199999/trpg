from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

BASE_DIR = Path(__file__).resolve().parent.parent


def resolve_frontend_index(
    static_dir: Path,
    *,
    frontend_mode: str | None = None,
    web_dist_dir: Path | None = None,
) -> Path:
    """解析前端入口：react 模式优先独立 React 构建，否则回退旧 Vite/源码入口。"""
    mode = str(
        frontend_mode
        if frontend_mode is not None
        else getattr(settings, "frontend_mode", "legacy") or "legacy"
    ).strip().lower()
    web_dir = (
        Path(web_dist_dir)
        if web_dist_dir is not None
        else Path(getattr(settings, "web_dist_dir", BASE_DIR / "web" / "dist"))
    )
    if mode == "react":
        react_index = web_dir / "index.html"
        if react_index.is_file():
            return react_index
    built = Path(static_dir) / "dist" / "index.html"
    return built if built.is_file() else Path(static_dir) / "index.html"


def resolve_frontend_assets_dir() -> Path | None:
    """react 模式且独立 React 构建存在时，返回待挂载的 assets 目录。"""
    mode = str(getattr(settings, "frontend_mode", "legacy") or "legacy").strip().lower()
    if mode != "react":
        return None
    assets = Path(
        getattr(settings, "web_dist_dir", BASE_DIR / "web" / "dist")
    ) / "assets"
    return assets if assets.is_dir() else None


class Settings(BaseSettings):
    """应用配置，全部从环境变量读取，便于后续替换数据库与模型。"""

    trpg_env: str = "dev"
    # 运行时统一使用 MySQL；为空时由 TRPG_MYSQL_BASE 派生，禁止回退 SQLite。
    database_url: str = ""
    # MySQL 基础连接串（不含库名），dev_up 会派生 portal/coc/dnd/custom 四库。
    trpg_mysql_base: str = ""
    # 库名前缀与字符集；不把完整库名写死在启动脚本里。
    trpg_mysql_db_prefix: str = "trpg_"
    trpg_mysql_charset: str = "utf8mb4"
    # MySQL 集成测试专用库；未设置时跳过 MySQL 测试矩阵。
    mysql_test_url: str = ""
    # MySQL 连接池；SQLite 不读取这些值。
    db_pool_size: int = 5
    db_max_overflow: int = 10
    db_pool_recycle: int = 3600
    db_pool_pre_ping: bool = True
    db_echo: bool = False
    # 独立部署模式：coc / dnd / custom / 空（单进程全模式开发）。
    # 设置后默认使用 data/trpg_<mode>.db，并拒绝跨模式档案与房间。
    app_mode: str = ""
    # 独立部署时显式指定数据库；为空则按 app_mode 推导。
    mode_database_url: str = ""
    # 统一入口（portal）代理到的三个模式服务地址。
    coc_service_url: str = "http://127.0.0.1:8901"
    dnd_service_url: str = "http://127.0.0.1:8902"
    custom_service_url: str = "http://127.0.0.1:8903"
    portal_request_timeout: float = 60.0
    llm_provider: str = "mock"
    # 真实登录 token 的签名密钥；生产环境必须通过环境变量覆盖。
    auth_secret: str = "dev-insecure-secret-change-me"
    auth_token_days: int = 7
    # 暗线 Agent 持久任务 worker；测试环境关闭。
    agent_worker_enabled: bool = True
    agent_worker_interval: float = 1.0
    # 只处理某个规则模式的暗线任务；空字符串表示处理全部。
    agent_worker_mode: str = ""
    # 每个模式独立的 Agent 调试开关（配置/工具目录/trace 可见性）。
    agent_debug_enabled: bool = True
    # 跨进程房间行动租约；超时后允许新行动抢占，避免进程崩溃永久锁房。
    action_lock_ttl_seconds: int = 300
    # P1-1 Agent Runtime 显式节点图：默认开启；关闭时只保留旧执行路径（对照/回退）。
    agent_runtime_enabled: bool = True
    # 单次行动 run 的执行超时（秒）与租约回收阈值（秒）。
    agent_runtime_timeout_seconds: int = 120
    agent_runtime_stale_seconds: int = 300
    # 叙事后果审计：从 GM 叙事中提取未落库的持久世界变化。
    world_change_audit_enabled: bool = True
    world_change_audit_model: str = ""
    world_change_audit_max_tokens: int = 300
    # 辅助行动 Agent：只读当前叙事，给 3 个可尝试的行动选项。
    action_option_agent_enabled: bool = True
    action_option_model: str = ""
    action_option_max_tokens: int = 1024
    action_option_prefetch_enabled: bool = True
    action_option_cache_ttl_seconds: int = 300
    action_option_cache_max_entries: int = 32
    # 故事 draft 使用便宜模型；正式开局仍用主模型/规则生成。
    story_draft_model: str = "deepseek-chat"
    # Stage 2 拆分配置：故事生成 Agent（L4）与对局主持 Agent（L5）独立配置。
    # 模型为空时分别回退 story_pipeline_model/story_draft_model 与 deepseek_model。
    story_generation_model: str = ""
    story_generation_prompt_version: str = "story_generation.v1"
    host_agent_model: str = ""
    host_agent_prompt_version: str = "host_agent.v1"
    # 故事筹备助手（生成侧）：真实模型启用；mock 测试与失败时显式回退确定性摘要。
    story_prep_llm_enabled: bool = True
    story_prep_model: str = ""
    story_prep_max_tokens: int = 1024
    # Phase C-2：分层故事生成流水线逐阶段 LLM 生成（默认关闭；关闭时走确定性投影）。
    story_pipeline_llm_enabled: bool = False
    story_pipeline_model: str = ""
    story_pipeline_max_attempts: int = 3
    story_pipeline_max_tokens: int = 16384
    # outline 阶段需要由模型完整产出 v4 核心字段（节点/线索/结局/事件图/伏笔/时间锚），
    # deepseek-flash 的 reasoning + 长 JSON 需要更高输出预算，避免 finish_reason=length。
    story_pipeline_outline_max_tokens: int = 32768
    story_pipeline_timeout_seconds: float = 180.0
    # P2 阶段缓存：相同上游与请求签名复用阶段产物（真实模型调用默认启用）。
    story_pipeline_cache_enabled: bool = True
    # 缓存后端：file（本地 JSON，默认）/ redis（共享缓存，按前缀隔离）/ memory。
    story_pipeline_cache_backend: str = "file"
    story_pipeline_cache_path: str = "data/cache/story_pipeline_stages.json"
    story_pipeline_cache_max_entries: int = 256
    story_pipeline_cache_redis_url: str = "redis://127.0.0.1:6379/0"
    story_pipeline_cache_redis_prefix: str = "trpg-agent:story_pipeline:"
    story_pipeline_cache_ttl_seconds: int = 86400
    # P2 默认策略：分层 LLM 只用于长故事或用户显式选择；30 分钟短局走确定性 fallback。
    story_pipeline_llm_min_duration_min: int = 45
    # 显式让短局也走分层 LLM（验收/用户强制开启）；默认仍遵守短局 fallback。
    story_pipeline_llm_short_story_override: bool = False
    # P2 异步预生成：准备阶段后台生成正式故事，开局只等未完成阶段。
    story_prefetch_enabled: bool = True
    story_prefetch_wait_timeout_seconds: float = 300.0
    action_option_task_wait_seconds: float = 5.0
    # 短篇实时故事不需要长文 prose 草稿阶段调用模型；保留阶段记录但
    # 直接复用确定性 fallback，节省一次 reasoning 调用（长文/草稿可显式开启）。
    story_pipeline_prose_llm_enabled: bool = False
    # 道具 Agent 独立模型层；空字符串时回退主模型。
    item_agent_model: str = ""
    item_agent_max_tokens: int = 800
    # 个人局内背包容量；对应首次演进文档的“带入最多 5”，公共背包无上限。
    item_personal_capacity: int = 5
    # 账号级容器：仓库与背包各自上限。
    item_warehouse_capacity: int = 100
    item_account_backpack_capacity: int = 100
    deepseek_api_key: str = ""
    deepseek_base_url: str = "https://api.deepseek.com/v1"
    deepseek_model: str = "deepseek-chat"
    # P0 预算隔离：高频短输出与低频长输出分开限额，避免单轮爆 token。
    llm_plan_max_tokens: int = 1024
    llm_narrate_max_tokens: int = 1024
    llm_start_max_tokens: int = 1024
    # 可选模型分级路由：空字符串回退 deepseek_model。
    llm_plan_model: str = ""
    llm_narrate_model: str = ""
    llm_ending_model: str = ""
    # 生成后审查失败时最多修订一次（不改变工具结果/状态）。
    narration_revise_enabled: bool = True
    narration_perspective_intermediate_enabled: bool = False
    # draft 只输出标题/梗概/开场/节拍，512 足够；原来 2048 会放大延迟与成本。
    llm_story_draft_max_tokens: int = 512
    llm_character_max_tokens: int = 1024
    # 角色 Agent 可独立选模型；空字符串回退主模型。
    # v4-pro 推理较慢，交互式建卡可切到 flash。
    character_agent_model: str = ""
    # AI 玩家行动 Agent 模型；空字符串回退主模型。
    ai_player_model: str = ""
    # AI 同伴调度 Agent 模型；空字符串回退主模型。
    ai_director_model: str = ""
    ai_director_max_tokens: int = 200
    # 玩家在讨论区对全体发言时，调度 Agent 最多让几名 AI 同伴回应。
    ai_discussion_max_speakers: int = 2
    # deepseek-flash 会先消耗 reasoning token；输出预算要留足。
    ai_player_max_tokens: int = 1200
    ai_player_action_max_tokens: int = 600
    ai_player_vote_max_tokens: int = 400
    # AI 辅助 KP（人类 KP 的顾问面板）：默认启用真实模型；mock 环境走规则摘要。
    gm_assist_llm_enabled: bool = True
    gm_assist_model: str = ""
    gm_assist_max_tokens: int = 2048
    gm_assist_history_limit: int = 12
    # AI KP 只读桌聊（OOC）：只对话、只读公开快照、不提供工具。
    kp_ooc_llm_enabled: bool = True
    kp_ooc_model: str = ""
    kp_ooc_max_tokens: int = 1024
    kp_ooc_history_limit: int = 8
    # 异步故事标题 Agent：仅在用户未填标题的生成式房间中后台起名。
    title_agent_llm_enabled: bool = True
    title_agent_model: str = ""
    title_agent_max_tokens: int = 512
    title_agent_timeout_seconds: float = 30.0
    # AI 玩家自主轮转：服务端后台按间隔让 AI 座位依次行动。
    ai_autoplay_enabled: bool = False
    ai_autoplay_interval_seconds: float = 12.0
    ai_autoplay_tick_seconds: float = 2.0
    # 每次故事输出后最多由一名“与当前场景相关”的 AI 发言；
    # 不再让所有 AI 轮流说一遍。
    ai_autoplay_max_speakers: int = 1
    ai_speaker_relevance_enabled: bool = True
    # 多个 AI 时，每个 AI 独立发言/投票；投票人数封顶，成本不随 AI 数量线性增长。
    ai_negotiation_enabled: bool = True
    ai_negotiation_max_voters: int = 2
    # 严格轮转的超时自动跳过；进程后台检查。
    turn_timeout_enabled: bool = False
    turn_timeout_seconds: float = 75.0
    # 第一次超时只提醒并延长，第二次才跳过。
    turn_timeout_extend_seconds: float = 45.0
    turn_timeout_tick_seconds: float = 2.0
    # 世界进程独立推进：不依赖玩家行动，按真实时间推进世界时钟。
    world_clock_enabled: bool = False
    world_clock_tick_seconds: float = 60.0
    world_clock_minutes_per_tick: int = 1
    # 长期无真实玩家活动的历史 playing 房间跳过世界时钟推进（0 表示不跳过）；
    # 防止遗留测试房间每分钟重写整行 JSON 放大 MySQL row binlog。
    world_clock_idle_timeout_seconds: float = 86400.0
    # 角色 Agent 多轮历史与暗线私聊历史上限，避免长会话 prompt 线性膨胀。
    llm_character_history_messages: int = 6
    llm_character_history_chars: int = 300
    # 每个档案保留的角色 Agent trace 数量；超出删除最旧记录。
    character_trace_limit: int = 50
    llm_secret_max_tokens: int = 512
    llm_secret_history_messages: int = 6
    llm_secret_history_chars: int = 160
    # 可选语义一致性审核：默认关闭；启用时未显式配置 model 则回退 deepseek_model。
    semantic_review_enabled: bool = False
    semantic_review_model: str = ""
    semantic_review_max_tokens: int = 512
    semantic_review_timeout_seconds: float = 20.0
    # 在线抽样率（0–1，按 room_id+turn_id 稳定哈希，同一回合草稿/修订同判）。
    semantic_review_sample_rate: float = 1.0
    # 质量中台语义审核趋势/调优建议阈值。
    semantic_review_tuning_min_samples: int = 5
    semantic_review_attention_fail_rate: float = 0.2
    semantic_review_attention_error_rate: float = 0.2
    # LLM Judge 配对评测：deepseek-flash 会先消耗 reasoning tokens，
    # 800 的小预算容易只产出 reasoning 而没有 JSON 正文。
    story_judge_max_tokens: int = 8192
    story_judge_timeout_seconds: float = 120.0
    # 叙事节奏：按 scene_pressure 控制长度；硬截断只在句子边界发生。
    narration_pressure_cap_enabled: bool = True
    narration_high_max_chars: int = 100
    narration_normal_max_chars: int = 180
    narration_low_max_chars: int = 280
    # 结局叙事需要收束场景与代价，允许比常规回合略长。
    narration_ending_max_chars: int = 320
    # 注入 GM 上下文的道具上限；只放当前角色可见的公共道具与个人道具。
    inventory_context_limit: int = 12
    llm_temperature: float = 0.7
    # v4 推理模型的努力级别（low/high/max）；空字符串表示用服务端默认。
    # 仅对支持 reasoning_effort 的模型生效，旧模型请保持为空。
    llm_reasoning_effort: str = ""
    # GM 分阶段覆盖：规划求快、叙事求质；空值继承全局。
    llm_plan_reasoning_effort: str = ""
    llm_narrate_reasoning_effort: str = ""
    llm_timeout_seconds: float = 30.0
    # 传输层重试：仅对超时/连接失败/429/5xx 生效；402/401 不重试。
    llm_max_retries: int = 2
    llm_retry_base_seconds: float = 0.8
    llm_retry_max_seconds: float = 8.0
    # 成本估算用（美元/百万 token），仅用于报表，不参与调用决策。
    # deepseek-flash 估算单价（美元 / 百万 token）；可用环境变量覆盖。
    llm_input_price_per_m_tokens: float = 0.28
    llm_output_price_per_m_tokens: float = 0.42
    # 工具目录用紧凑签名代替完整 JSON Schema，降低 plan 阶段 prompt。
    llm_compact_tool_catalog: bool = True
    # 0 表示每次检定使用系统随机源；正整数仅用于测试/回放。
    dice_seed: int = 0
    # 卡关提示：真实时间与交互轮次同时满足后才给一次独立提示。
    hint_idle_seconds: int = 180
    hint_turns: int = 3
    # 同一节点连续提示达到该次数后发出 guide.exhausted 诊断信号。
    guide_replan_threshold: int = 10
    # 提示升级到“耗尽”的展示阈值；重规划仍看 guide_replan_threshold。
    guide_hint_exhausted_threshold: int = 3
    # 恢复路径节点化：开启后把恢复边物化成 recovery 节点；关闭则回退放宽既有边。
    recovery_enabled: bool = True
    # 单个房间最多物化的 recovery 节点数；达到上限后回退放宽既有边。
    recovery_max_nodes: int = 4
    # 进入 recovery 节点时推进的剧情时钟（分钟），作为明确代价。
    recovery_clock_min: int = 5
    # 单个房间最多由 LLM 在局中提议物化的 dynamic 场景节点数。
    story_dynamic_node_max: int = 3
    # 动态分支（分支 Agent）：在线性节点外申请受控分支，主线挂起、完成后恢复。
    story_dynamic_branch_enabled: bool = True
    story_dynamic_branch_max_nodes: int = 3
    story_dynamic_branch_max_turns: int = 5
    story_dynamic_branch_max_depth: int = 2
    story_dynamic_branch_max_rooms: int = 3
    story_dynamic_branch_token_budget: int = 24000
    # P4 新走向（fork/ending）：同一故事世界内的新主线走向，按需续写节点。
    story_dynamic_branch_fork_max_nodes: int = 12
    story_dynamic_branch_fork_max_turns: int = 12
    story_dynamic_branch_fork_token_budget: int = 48000
    story_dynamic_branch_fork_step_nodes: int = 1
    # 故事链路层（StoryChain）：链树深度/数量与生成质量审查。
    story_chain_max_depth: int = 4
    story_chain_max_chains: int = 24
    # 饰演模式持久新链实验开关（默认关闭；开启仍需角色钩子一致性门禁）。
    story_chain_roleplay_experiment_enabled: bool = False
    # 故事链路收束质量审查默认接入真实模型 rubric；可用环境变量关闭。
    story_chain_quality_llm_enabled: bool = True
    # 分支评测 API 未显式传 use_llm 时：真实模型可用则默认启用 rubric。
    branch_eval_llm_default_enabled: bool = True
    # 失败评测/负反馈沉淀的经验卡出现次数达到阈值后自动 candidate → validated。
    experience_auto_validate_min_occurrences: int = 3
    # 结构化负反馈自动沉淀为 candidate 经验卡（只含维度/原因标签，不含评论原文）。
    feedback_experience_candidate_enabled: bool = True
    feedback_experience_low_score: int = 2
    # 非叙事性能评测告警阈值（LLM 调用 p95 延迟 ms）。
    non_narrative_p95_latency_warn_ms: int = 60000
    # 道具 Agent 在线质量门槛：成功率与降级率。
    item_live_min_success_rate: float = 0.9
    item_live_max_fallback_rate: float = 0.5
    # 运行时 A/B 实验：为空表示不启用；房间 settings 可覆盖 experiment_id 与 B 组约束。
    quality_ab_experiment_id: str = ""
    quality_ab_variant_b_constraint: str = (
        "B 组变体：在保持故事事实、线索与角色可见性约束一致的前提下，"
        "让玩家行动选择带来更明确的后果反馈与代价。"
    )
    # 异步故事链路任务：最大尝试次数、超时与 Token 预留。
    story_chain_job_max_attempts: int = 2
    story_chain_job_timeout_seconds: int = 600
    story_chain_job_token_reserve: int = 2000
    # 评测通过阈值：叙事百分制 LLM 分；分支/链路 0-5 平均分（3.5 = 70 分）。
    narrative_quality_pass_score: float = 60.0
    branch_eval_pass_average: float = 3.5
    # 飞轮发布门禁：故事链路评测样本达到阈值后，通过率低于阈值则阻断。
    flywheel_story_chain_min_samples: int = 5
    flywheel_story_chain_min_pass_rate: float = 0.8
    flywheel_story_chain_window_days: int = 30
    # 基线时效与最小样本告警。
    flywheel_baseline_max_age_days: int = 60
    flywheel_baseline_min_samples: int = 4
    # 阈值校准建议：建议阈值 = max(当前阈值, sigma_multiplier × 基线房间样本标准差)
    # （只生成建议，不自动改 STORY_TIERS 配置）。
    flywheel_calibration_sigma_multiplier: float = 1.5
    # P2-2 LLMOps：评测数据集/基线版本化、rubric 校准与在线 canary 自动回滚阈值。
    llmops_rubric_min_samples: int = 4
    llmops_rubric_min_agreement: float = 0.6
    llmops_rubric_max_mae: float = 0.75
    llmops_rubric_min_winner_agreement: float = 0.6
    # 默认不强制评审模型与生成模型必须不同（单一模型环境），但记录同模告警，
    # 并强制盲评/仅可见内容/校准集与运行集隔离；显式开启后同模直接失败关闭。
    llmops_rubric_require_distinct_model: bool = False
    llmops_canary_default_traffic_percent: float = 10.0
    llmops_canary_min_samples_per_variant: int = 4
    llmops_canary_max_score_drop: float = 0.1
    llmops_canary_max_pass_rate_drop: float = 0.05
    llmops_canary_max_hard_fail_rate_increase: float = 0.02
    llmops_canary_max_error_rate_increase: float = 0.02
    # 评测任务额度不足时的重新排队间隔（秒）。
    llmops_eval_quota_retry_seconds: int = 60
    # 玩家首字延迟目标（毫秒）：回合开始到玩家看到首个叙事文本；用于指标达标率。
    first_token_target_ms: int = 6000
    # 评测试玩/回归长跑未显式指定规则集时的默认模式（对应 mode_config）。
    default_eval_mode: str = "coc"
    # 统计规则：归因至少样本数与 A/B 每组最小样本。
    experience_attribution_min_samples: int = 2
    experience_attribution_min_abs_contribution: float = 0.25
    quality_ab_min_samples_per_variant: int = 4
    branch_agent_model: str = ""
    branch_agent_max_tokens: int = 4096
    branch_agent_timeout_seconds: float = 60.0
    # 生成后深度评审默认只走确定性检查；开启后才调用 LLM 软评审/修订。
    story_review_llm_enabled: bool = False
    # 生成后、评测前的一致性修订（可选；默认关闭，真实模型不可用时记录不可用）
    story_consistency_llm_enabled: bool = False
    story_consistency_model: str = ""
    story_consistency_max_tokens: int = 16384
    story_consistency_timeout_seconds: float = 180.0
    # 回归生成时是否启用一致性修订（默认关闭，验收可显式开启）
    narrative_regression_consistency_review: bool = False
    # P2 可选 LLM 深度评审：默认关闭；开启后真实模型调用需 >=8192 tokens。
    story_review_llm_model: str = ""
    story_review_llm_max_tokens: int = 16384
    story_review_llm_timeout_seconds: float = 180.0
    # 叙事质量中台（评测子中台）：独立模型/上下文配置；空模型回退主模型。
    # 完整 .md 评测输出结构化修改建议与脱敏经验；mock 环境显式标记不可用，不伪造模型结论。
    narrative_quality_llm_enabled: bool = True
    narrative_quality_model: str = ""
    narrative_quality_max_tokens: int = 16384
    narrative_quality_timeout_seconds: float = 180.0
    narrative_quality_max_story_chars: int = 60000
    # 叙事质量中台：按修改简报自动改写完整故事 Markdown（输出完整稿，不是 diff）。
    narrative_rewrite_model: str = ""
    narrative_rewrite_max_tokens: int = 32768
    narrative_rewrite_timeout_seconds: float = 240.0
    # 叙事质量中台任务队列 worker：批量评测/自动改写的持久化 outbox。
    narrative_quality_worker_enabled: bool = True
    narrative_quality_worker_interval: float = 1.0
    narrative_quality_job_max_attempts: int = 3
    narrative_quality_job_retry_seconds: float = 30.0
    # 叙事质量中台·回归长跑：按周期用当前 active 经验重生成跨故事回归集并对比基线。
    # 默认关闭，避免未经配置就周期性消耗真实模型额度；启用需指定 suite_id。
    narrative_regression_worker_enabled: bool = False
    narrative_regression_worker_interval: float = 30.0
    narrative_regression_suite_id: int = 0
    narrative_regression_interval_seconds: float = 86400.0
    narrative_regression_use_llm: bool = True
    narrative_regression_auto_rollout: bool = False
    narrative_regression_experience_mode: str = "active"
    # 每条回归用例的独立生成样本数（多样本聚合，避免单次抽样翻转决策）。
    narrative_regression_samples_per_case: int = 3
    # 回归运行禁用阶段缓存，确保多次采样是独立生成而非命中上次结果。
    narrative_regression_use_stage_cache: bool = False
    # 调度器日常运行默认不重复消耗留出集，留出集用于周期性完整验证。
    narrative_regression_schedule_include_holdout: bool = False
    # 跨故事多样性守卫：候选平均相似度过高或较基线明显上升时阻断 promote。
    narrative_regression_diversity_similarity_limit: float = 0.75
    narrative_regression_diversity_delta_limit: float = 0.2
    # 经验卡单卡归因一次最多消融多少条 active 卡。
    narrative_attribution_max_cards: int = 50
    # 对局试玩采集默认回合与最大回合数。
    narrative_playtest_max_turns: int = 8
    # 回归运行默认不附带试玩，显式传 playtest_turns 时才对生成故事试玩采集。
    narrative_playtest_default_turns: int = 0
    # CoC 失败前进：节点没有配置 failure_effects 时，用时间与压力作为代价。
    coc_failure_forward_enabled: bool = True
    # 普通失败（常规压力）的基础时间代价；低/高压力覆盖值见下。
    coc_failure_clock_min: int = 3
    coc_failure_low_clock_min: int = 2
    coc_failure_high_clock_min: int = 5
    # 大失败在普通失败基础上乘以该倍率。
    coc_critical_failure_clock_multiplier: int = 2
    # CoC 大失败额外世界时间代价（可由节点 critical_failure_world_minutes 覆写）。
    coc_critical_failure_world_minutes: int = 3
    context_recent_messages: int = 12
    # 最近 N 条保留全文，更早的窗口内消息压成短摘要。
    context_recent_full_messages: int = 4
    context_digest_chars: int = 80
    context_message_budget: int = 3000
    memory_summary_every: int = 8
    secret_threads_per_node_limit: int = 1
    worldbook_context_limit: int = 4
    # RAG 总开关（A/B 对照用；默认开启，不改变既有行为）与检索调优 profile。
    retrieval_enabled: bool = True
    rag_retrieval_profile: str = "baseline"
    retrieval_category_limit: int = 2
    cold_archive_enabled: bool = True
    cold_archive_context_limit: int = 2
    memory_highlight_limit: int = 8
    retrieval_top_k: int = 4
    # 动态 top_k：按查询词量在 base±1 内调整，避免短查询浪费上下文。
    retrieval_dynamic_top_k: bool = True
    # 指代查询最多补几条最近对话，避免 recent 挤掉 BM25 命中。
    retrieval_recent_quota: int = 2
    retrieval_context_budget: int = 700
    # 分源配额：摘要/亮点/世界书线索各自限额，避免单一来源吃满上下文。
    memory_summary_context_budget: int = 600
    memory_highlight_context_budget: int = 400
    world_clue_context_limit: int = 8
    # 向量检索接口保留但默认关闭；接入后单独配额，不挤占 BM25。
    retrieval_vector_enabled: bool = False
    retrieval_vector_quota: int = 2
    # RAG 使用判定：确定性关键词/短语匹配 + 可选 embedding 语义判定。
    rag_usage_semantic_enabled: bool = True
    # 默认延迟判定：行动当轮只做确定性词面判定，快照/报告读取时再补齐语义判定，
    # 避免 embedding 网络调用拖慢玩家行动延迟；需要同步判定时可设为 false。
    rag_usage_semantic_deferred: bool = True
    rag_usage_semantic_threshold: float = 0.6
    rag_usage_semantic_model: str = ""
    rag_usage_semantic_timeout_seconds: float = 8.0
    # 14.8B 分层故事记忆：回合层/小阶段/大阶段/全局层；确定性摘要默认启用，
    # LLM 语义摘要默认关闭（可异步版本化替换确定性摘要）。
    story_memory_hierarchical_enabled: bool = True
    story_memory_llm_enabled: bool = False
    story_memory_llm_model: str = ""
    story_memory_llm_max_tokens: int = 512
    story_memory_llm_timeout_seconds: float = 30.0
    story_memory_llm_prompt_snippets: int = 6
    story_memory_llm_prompt_event_chars: int = 160
    story_memory_big_stage_node_span: int = 3
    story_memory_stage_max_chars: int = 420
    story_memory_big_max_chars: int = 360
    story_memory_global_max_chars: int = 400
    memory_turn_layer_messages: int = 4
    memory_small_stage_budget: int = 140
    memory_big_stage_budget: int = 80
    memory_global_budget: int = 200
    # RAG 结构化检索日志（14.8A）：观测先行，不改变默认检索/生成行为。
    rag_log_enabled: bool = True
    rag_log_max_candidates: int = 50
    rag_log_retention_days: int = 30
    rag_log_query_max_chars: int = 1000
    # 可选 OpenAI 兼容 embeddings 服务；配置后启用 HTTP 向量检索，否则用本地哈希向量。
    embedding_api_url: str = ""
    embedding_api_key: str = ""
    embedding_model: str = ""
    embedding_timeout_seconds: float = 15.0
    # LLM 意图预分类：默认关闭；开启后多一次小调用，换取更短的规划提示。
    intent_preclassify_enabled: bool = False
    intent_preclassify_model: str = ""
    intent_preclassify_min_confidence: float = 0.6
    intent_preclassify_max_tokens: int = 160
    intent_preclassify_timeout_seconds: float = 10.0
    # 同类别历史提示缓存：上一轮 LLM hint 与本轮规则标签一致时，
    # 用缓存置信度补强提示裁剪；不额外调用模型。
    intent_cache_ttl_seconds: float = 600.0
    test_room_limit: int = 10
    # 结构化交互埋点与赛后反馈；关闭后不写 interaction_event，反馈接口返回 409。
    analytics_enabled: bool = True
    analytics_salt: str = "dev-analytics-salt"
    content_dir: Path = BASE_DIR / "app" / "content"
    static_dir: Path = BASE_DIR / "app" / "static"
    # 前端入口切换：legacy=现有原生前端（app/static），react=独立 React 构建（web/dist）。
    frontend_mode: str = "legacy"
    web_dist_dir: Path = BASE_DIR / "web" / "dist"
    # A5 诊断词典；不是 NRC-VAD 完整映射，缺省只做情感弧线参考。
    vad_lexicon_path: Path = BASE_DIR / "app" / "content" / "eval" / "vad_zh.json"

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")


settings = Settings()


def _derive_mysql_database_url(base: str, database: str) -> str:
    """把 MySQL 基础连接串派生到指定库，保留账号、端口与 charset。"""
    from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

    parts = urlsplit(base.strip())
    if parts.scheme not in {"mysql", "mysql+pymysql"}:
        raise RuntimeError("TRPG_MYSQL_BASE 必须是 mysql+pymysql:// 连接串")
    query = dict(parse_qsl(parts.query))
    query.setdefault("charset", settings.trpg_mysql_charset)
    return urlunsplit(
        (parts.scheme, parts.netloc, f"/{database}", urlencode(query), parts.fragment)
    )


def resolve_database_url() -> str:
    """解析运行时数据库连接串，只允许 MySQL。

    独立部署模式（APP_MODE=coc/dnd/custom）下优先使用 MODE_DATABASE_URL；
    未显式指定时由 TRPG_MYSQL_BASE 派生 trpg_<mode>。单进程模式使用
    DATABASE_URL，未显式指定时由 TRPG_MYSQL_BASE 派生 trpg_portal。
    SQLite 连接串一律拒绝，避免测试或脚本静默回退到本地文件。
    """
    mode = (settings.app_mode or "").strip().lower()
    if mode:
        if mode not in {"coc", "dnd", "custom"}:
            raise ValueError(f"APP_MODE 必须是 coc/dnd/custom：{settings.app_mode}")
        url = settings.mode_database_url
        if not url:
            base = (settings.trpg_mysql_base or "").strip()
            if base:
                url = _derive_mysql_database_url(
                    base, f"{settings.trpg_mysql_db_prefix}{mode}"
                )
            else:
                raise RuntimeError(
                    f"APP_MODE={mode} 必须配置 MODE_DATABASE_URL 或 TRPG_MYSQL_BASE（MySQL）"
                )
    else:
        url = (settings.database_url or "").strip()
        if not url:
            base = (settings.trpg_mysql_base or "").strip()
            if base:
                url = _derive_mysql_database_url(
                    base, f"{settings.trpg_mysql_db_prefix}portal"
                )
            else:
                raise RuntimeError(
                    "必须配置 DATABASE_URL 或 TRPG_MYSQL_BASE（MySQL）；禁止使用 SQLite"
                )
    if url.lower().startswith("sqlite"):
        raise RuntimeError("运行时禁止使用 SQLite；请配置 MySQL 连接串")
    return url
