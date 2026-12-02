from app.config import settings
from app.infrastructure.llm.base import LLMClient
from app.infrastructure.llm.mock import MockLLMClient
from app.infrastructure.llm.openai_compat import OpenAICompatibleClient


def get_llm_client() -> LLMClient:
    if settings.llm_provider == "mock" or not settings.deepseek_api_key:
        return MockLLMClient()
    return OpenAICompatibleClient()
