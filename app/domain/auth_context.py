"""请求级当前用户上下文。

仓库层仍保留 demo 用户兜底；一旦请求携带有效 token，
`current_user_id` 会被设置，现有服务无需逐个改签名即可切换到真实账号。
"""

from contextvars import ContextVar

current_user_id: ContextVar[int | None] = ContextVar("current_user_id", default=None)
