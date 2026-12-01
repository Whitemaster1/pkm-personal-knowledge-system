"""用户账户业务服务层。"""

from importlib import import_module


def seed_onboarding_notes(user) -> None:
    """新用户注册时尝试生成《上手指南》示例笔记。

    M2 实现笔记模型与 onboarding 服务后自动生效；在此之前安全跳过，不阻断注册流程。
    """
    try:
        module = import_module("apps.notes.services.onboarding")
    except ModuleNotFoundError:
        return

    create_fn = getattr(module, "create_onboarding_notes", None)
    if callable(create_fn):
        create_fn(user)
