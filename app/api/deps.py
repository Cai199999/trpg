"""API 依赖：本轮用请求头模拟“当前档案”。

接入真实登录后，把 profile_header 换成 session/cookie 解析即可，
业务服务不需要改。
"""

from fastapi import Header


def profile_header(
    x_profile_id: int | None = Header(default=None, alias="X-Profile-Id"),
) -> int | None:
    return x_profile_id
