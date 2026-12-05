from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

BASE_DIR = Path(__file__).resolve().parent.parent


class Settings(BaseSettings):
    """应用配置，全部从环境变量读取，便于后续替换数据库与模型。"""

    trpg_env: str = "dev"
    database_url: str = "sqlite:///./data/trpg.db"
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
    # 故事 draft 使用便宜模型；正式开局仍用主模型/规则生成。
    story_draft_model: str = "deepseek-chat"
    deepseek_api_key: str = ""
    deepseek_base_url: str = "https://api.deepseek.com/v1"
    deepseek_model: str = "deepseek-chat"
    # 0 表示每次检定使用系统随机源；正整数仅用于测试/回放。
    dice_seed: int = 0
    # 卡关提示：真实时间与交互轮次同时满足后才给一次独立提示。
    hint_idle_seconds: int = 180
    hint_turns: int = 3
    context_recent_messages: int = 12
    context_message_budget: int = 3000
    memory_summary_every: int = 8
    memory_highlight_limit: int = 8
    retrieval_top_k: int = 5
    retrieval_context_budget: int = 800
    test_room_limit: int = 10
    # 结构化交互埋点与赛后反馈；关闭后不写 interaction_event，反馈接口返回 409。
    analytics_enabled: bool = True
    analytics_salt: str = "dev-analytics-salt"
    content_dir: Path = BASE_DIR / "app" / "content"
    static_dir: Path = BASE_DIR / "app" / "static"

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")


settings = Settings()


def resolve_database_url() -> str:
    """把相对 SQLite 路径转成绝对路径。

    Alembic 与应用可能从不同工作目录启动；相对路径会让它们连到不同的库。
    统一基于项目根目录解析，保证迁移和运行时指向同一个文件。
    """
    url = settings.database_url
    prefix = "sqlite:///"
    if url.startswith(prefix) and not url.startswith("sqlite:////"):
        raw = url[len(prefix) :]
        if raw and raw != ":memory:" and not Path(raw).is_absolute():
            return prefix + str((BASE_DIR / raw).resolve())
    return url
