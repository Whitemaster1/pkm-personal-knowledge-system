"""用户认证与个人资料序列化器。"""

from django.contrib.auth import get_user_model
from django.contrib.auth.password_validation import validate_password
from django.db import transaction
from rest_framework import serializers
from rest_framework_simplejwt.serializers import TokenObtainPairSerializer

from apps.accounts.models import UserProfile, get_or_create_profile
from apps.accounts.services import seed_onboarding_notes

User = get_user_model()


class UserMeSerializer(serializers.Serializer):
    """当前登录用户基本信息与个人资料序列化器。"""

    id = serializers.IntegerField(read_only=True)
    username = serializers.CharField(read_only=True)
    email = serializers.EmailField(required=False, allow_blank=True)
    nickname = serializers.CharField(max_length=50, required=False, allow_blank=True)
    bio = serializers.CharField(max_length=200, required=False, allow_blank=True)
    auto_tag_on_save = serializers.BooleanField(required=False)
    date_joined = serializers.DateTimeField(read_only=True)

    def to_representation(self, instance) -> dict:
        profile = get_or_create_profile(instance)
        return {
            "id": instance.id,
            "username": instance.username,
            "email": instance.email or "",
            "nickname": profile.nickname,
            "bio": profile.bio,
            "auto_tag_on_save": profile.auto_tag_on_save,
            "date_joined": instance.date_joined.isoformat(),
        }

    def update(self, instance, validated_data: dict):
        profile = get_or_create_profile(instance)

        if "email" in validated_data:
            instance.email = validated_data["email"]
            instance.save(update_fields=["email"])

        profile_fields = []
        for field in ("nickname", "bio", "auto_tag_on_save"):
            if field in validated_data:
                setattr(profile, field, validated_data[field])
                profile_fields.append(field)

        if profile_fields:
            profile_fields.append("updated_at")
            profile.save(update_fields=profile_fields)

        return instance


class RegisterSerializer(serializers.Serializer):
    """用户注册序列化器。"""

    username = serializers.CharField(min_length=3, max_length=30)
    email = serializers.EmailField(required=False, allow_blank=True, default="")
    nickname = serializers.CharField(max_length=50, required=False, allow_blank=True, default="")
    password = serializers.CharField(write_only=True, min_length=6, max_length=128)
    password_confirm = serializers.CharField(write_only=True, min_length=6, max_length=128)

    def validate_username(self, value: str) -> str:
        clean_name = value.strip()
        if User.objects.filter(username=clean_name).exists():
            raise serializers.ValidationError("该用户名已被注册")
        return clean_name

    def validate(self, attrs: dict) -> dict:
        if attrs["password"] != attrs["password_confirm"]:
            raise serializers.ValidationError({"password_confirm": "两次输入的密码不一致"})
        validate_password(attrs["password"])
        return attrs

    def create(self, validated_data: dict):
        with transaction.atomic():
            user = User.objects.create_user(
                username=validated_data["username"],
                email=validated_data.get("email", ""),
                password=validated_data["password"],
            )
            UserProfile.objects.create(
                user=user,
                nickname=validated_data.get("nickname", "").strip(),
            )
            seed_onboarding_notes(user)
        return user


class CustomTokenObtainPairSerializer(TokenObtainPairSerializer):
    """在 JWT 登录响应中附带当前用户完整资料。"""

    def validate(self, attrs: dict) -> dict:
        data = super().validate(attrs)
        data["user"] = UserMeSerializer(self.user).data
        return data


class ChangePasswordSerializer(serializers.Serializer):
    """修改密码序列化器。"""

    old_password = serializers.CharField(write_only=True)
    new_password = serializers.CharField(write_only=True, min_length=6, max_length=128)
    new_password_confirm = serializers.CharField(write_only=True, min_length=6, max_length=128)

    def validate_old_password(self, value: str) -> str:
        user = self.context["request"].user
        if not user.check_password(value):
            raise serializers.ValidationError("原密码不正确")
        return value

    def validate(self, attrs: dict) -> dict:
        if attrs["new_password"] != attrs["new_password_confirm"]:
            raise serializers.ValidationError({"new_password_confirm": "两次输入的新密码不一致"})
        validate_password(attrs["new_password"], user=self.context["request"].user)
        return attrs

    def save(self, **kwargs):
        user = self.context["request"].user
        user.set_password(self.validated_data["new_password"])
        user.save(update_fields=["password"])
        return user
