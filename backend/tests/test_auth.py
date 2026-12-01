"""M1 用户认证、JWT 刷新、个人资料与用户数据隔离测试。"""

import pytest
from django.contrib.auth import get_user_model
from rest_framework.test import APIClient

from apps.accounts.models import UserProfile

User = get_user_model()


@pytest.mark.django_db
def test_register_success_and_validation():
    """注册成功返回 JWT 与资料，重复用户名或密码不一致返回 400。"""
    client = APIClient()

    # 正常注册
    resp = client.post(
        "/api/auth/register/",
        {
            "username": "alice",
            "email": "alice@example.com",
            "nickname": "爱丽丝",
            "password": "StrongPassword123!",
            "password_confirm": "StrongPassword123!",
        },
        format="json",
    )
    assert resp.status_code == 201
    data = resp.json()
    assert "access" in data
    assert "refresh" in data
    assert data["user"]["username"] == "alice"
    assert data["user"]["nickname"] == "爱丽丝"
    assert UserProfile.objects.filter(user__username="alice").exists()

    # 重复用户名
    dup_resp = client.post(
        "/api/auth/register/",
        {
            "username": "alice",
            "password": "StrongPassword123!",
            "password_confirm": "StrongPassword123!",
        },
        format="json",
    )
    assert dup_resp.status_code == 400

    # 两次密码不一致
    mismatch_resp = client.post(
        "/api/auth/register/",
        {
            "username": "bob",
            "password": "StrongPassword123!",
            "password_confirm": "DifferentPass123!",
        },
        format="json",
    )
    assert mismatch_resp.status_code == 400


@pytest.mark.django_db
def test_login_and_jwt_refresh():
    """登录成功返回令牌与用户信息，错误密码 401，refresh 可换新 access。"""
    user = User.objects.create_user(username="bob", password="BobPassword123!")
    UserProfile.objects.create(user=user, nickname="鲍勃")
    client = APIClient()

    # 密码错误
    bad_login = client.post(
        "/api/auth/login/",
        {"username": "bob", "password": "wrong"},
        format="json",
    )
    assert bad_login.status_code == 401

    # 正常登录
    ok_login = client.post(
        "/api/auth/login/",
        {"username": "bob", "password": "BobPassword123!"},
        format="json",
    )
    assert ok_login.status_code == 200
    tokens = ok_login.json()
    assert tokens["user"]["nickname"] == "鲍勃"

    # 使用 refresh 换新 access
    refresh_resp = client.post(
        "/api/auth/refresh/",
        {"refresh": tokens["refresh"]},
        format="json",
    )
    assert refresh_resp.status_code == 200
    new_access = refresh_resp.json()["access"]

    # 用新 access 访问受保护接口
    client.credentials(HTTP_AUTHORIZATION=f"Bearer {new_access}")
    me_resp = client.get("/api/auth/me/")
    assert me_resp.status_code == 200
    assert me_resp.json()["username"] == "bob"


@pytest.mark.django_db
def test_me_requires_auth_and_isolates_users():
    """未登录访问 /api/auth/me/ 返回 401；用户 A 修改资料不影响用户 B。"""
    client = APIClient()
    assert client.get("/api/auth/me/").status_code == 401

    user_a = User.objects.create_user(username="user_a", password="PasswordA123!")
    user_b = User.objects.create_user(username="user_b", password="PasswordB123!")
    UserProfile.objects.create(user=user_a, nickname="用户A")
    UserProfile.objects.create(user=user_b, nickname="用户B")

    # 用户 A 登录并修改自己资料
    login_a = client.post(
        "/api/auth/login/",
        {"username": "user_a", "password": "PasswordA123!"},
        format="json",
    ).json()
    client.credentials(HTTP_AUTHORIZATION=f"Bearer {login_a['access']}")

    patch_resp = client.patch(
        "/api/auth/me/",
        {
            "email": "a_new@example.com",
            "nickname": "A改名了",
            "bio": "专注于后端架构",
            "auto_tag_on_save": True,
        },
        format="json",
    )
    assert patch_resp.status_code == 200
    assert patch_resp.json()["nickname"] == "A改名了"
    assert patch_resp.json()["auto_tag_on_save"] is True

    # 验证用户 B 的资料完全未受影响
    client.credentials()
    login_b = client.post(
        "/api/auth/login/",
        {"username": "user_b", "password": "PasswordB123!"},
        format="json",
    ).json()
    client.credentials(HTTP_AUTHORIZATION=f"Bearer {login_b['access']}")
    me_b = client.get("/api/auth/me/").json()
    assert me_b["username"] == "user_b"
    assert me_b["nickname"] == "用户B"
    assert me_b["auto_tag_on_save"] is False


@pytest.mark.django_db
def test_change_password_flow():
    """修改密码需校验旧密码，成功后旧密码失效、新密码可登录。"""
    User.objects.create_user(username="carol", password="OldPassword123!")
    client = APIClient()

    access = client.post(
        "/api/auth/login/",
        {"username": "carol", "password": "OldPassword123!"},
        format="json",
    ).json()["access"]
    client.credentials(HTTP_AUTHORIZATION=f"Bearer {access}")

    # 旧密码错误
    bad_change = client.post(
        "/api/auth/change-password/",
        {
            "old_password": "WrongOldPassword!",
            "new_password": "NewPassword456!",
            "new_password_confirm": "NewPassword456!",
        },
        format="json",
    )
    assert bad_change.status_code == 400

    # 正常修改
    ok_change = client.post(
        "/api/auth/change-password/",
        {
            "old_password": "OldPassword123!",
            "new_password": "NewPassword456!",
            "new_password_confirm": "NewPassword456!",
        },
        format="json",
    )
    assert ok_change.status_code == 200

    # 验证旧密码失效、新密码可登录
    client.credentials()
    assert (
        client.post(
            "/api/auth/login/",
            {"username": "carol", "password": "OldPassword123!"},
            format="json",
        ).status_code
        == 401
    )
    assert (
        client.post(
            "/api/auth/login/",
            {"username": "carol", "password": "NewPassword456!"},
            format="json",
        ).status_code
        == 200
    )
