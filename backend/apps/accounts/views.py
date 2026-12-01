"""用户认证、注册与个人中心视图。"""

from drf_spectacular.utils import extend_schema
from rest_framework import serializers, status
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView
from rest_framework_simplejwt.tokens import RefreshToken
from rest_framework_simplejwt.views import TokenObtainPairView, TokenRefreshView

from apps.accounts.serializers import (
    ChangePasswordSerializer,
    CustomTokenObtainPairSerializer,
    RegisterSerializer,
    UserMeSerializer,
)


class AuthResponseSerializer(serializers.Serializer):
    """注册与登录统一返回结构（仅用于 OpenAPI 文档生成）。"""

    access = serializers.CharField()
    refresh = serializers.CharField()
    user = UserMeSerializer()


class RegisterView(APIView):
    """用户注册接口，注册成功直接签发 JWT 双令牌。"""

    permission_classes = (AllowAny,)
    authentication_classes = ()

    @extend_schema(
        summary="用户注册",
        request=RegisterSerializer,
        responses={201: AuthResponseSerializer},
        tags=["认证"],
    )
    def post(self, request):
        serializer = RegisterSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        user = serializer.save()

        refresh = RefreshToken.for_user(user)
        return Response(
            {
                "access": str(refresh.access_token),
                "refresh": str(refresh),
                "user": UserMeSerializer(user).data,
            },
            status=status.HTTP_201_CREATED,
        )


@extend_schema(tags=["认证"], summary="用户登录（获取 JWT）")
class LoginView(TokenObtainPairView):
    """使用用户名与密码换取 JWT Access/Refresh 令牌及用户信息。"""

    permission_classes = (AllowAny,)
    serializer_class = CustomTokenObtainPairSerializer


@extend_schema(tags=["认证"], summary="刷新 JWT Access Token")
class RefreshView(TokenRefreshView):
    """使用 Refresh Token 换取新的 Access Token。"""

    permission_classes = (AllowAny,)


class MeView(APIView):
    """当前登录用户个人资料查询与更新。"""

    permission_classes = (IsAuthenticated,)

    @extend_schema(
        summary="获取当前用户信息",
        responses={200: UserMeSerializer},
        tags=["认证"],
    )
    def get(self, request):
        return Response(UserMeSerializer(request.user).data)

    @extend_schema(
        summary="更新个人资料与 AI 偏好",
        request=UserMeSerializer,
        responses={200: UserMeSerializer},
        tags=["认证"],
    )
    def patch(self, request):
        serializer = UserMeSerializer(instance=request.user, data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        user = serializer.save()
        return Response(UserMeSerializer(user).data)


class ChangePasswordView(APIView):
    """修改当前登录用户密码。"""

    permission_classes = (IsAuthenticated,)

    @extend_schema(
        summary="修改密码",
        request=ChangePasswordSerializer,
        responses={200: serializers.DictField()},
        tags=["认证"],
    )
    def post(self, request):
        serializer = ChangePasswordSerializer(data=request.data, context={"request": request})
        serializer.is_valid(raise_exception=True)
        serializer.save()
        return Response({"detail": "密码修改成功"})
