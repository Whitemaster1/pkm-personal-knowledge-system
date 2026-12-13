"""Django 基础公共配置。"""

from datetime import timedelta
from pathlib import Path

import environ

# backend/ 目录路径
BASE_DIR = Path(__file__).resolve().parent.parent.parent

env = environ.Env(
    DEBUG=(bool, False),
    ALLOWED_HOSTS=(list, ["127.0.0.1", "localhost"]),
)

env_file = BASE_DIR / ".env"
if env_file.exists():
    environ.Env.read_env(env_file)

SECRET_KEY = env("DJANGO_SECRET_KEY", default="dev-insecure-change-me-in-prod")
DEBUG = env.bool("DEBUG", default=False)
ALLOWED_HOSTS = env.list("ALLOWED_HOSTS", default=["127.0.0.1", "localhost"])

# 应用定义（simpleui 必须放在 django.contrib.admin 之前）
INSTALLED_APPS = [
    "simpleui",
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    # 第三方扩展
    "corsheaders",
    "rest_framework",
    "rest_framework_simplejwt",
    "django_filters",
    "drf_spectacular",
    # 业务应用
    "apps.common",
    "apps.accounts",
    "apps.notes",
    "apps.attachments",
    "apps.sharing",
    "apps.ai",
]

MIDDLEWARE = [
    "corsheaders.middleware.CorsMiddleware",
    "django.middleware.security.SecurityMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

ROOT_URLCONF = "config.urls"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [BASE_DIR / "templates"],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
            ],
        },
    },
]

WSGI_APPLICATION = "config.wsgi.application"
ASGI_APPLICATION = "config.asgi.application"

# 密码校验
AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator"},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]

# 本地化
LANGUAGE_CODE = "zh-hans"
TIME_ZONE = "Asia/Shanghai"
USE_I18N = True
USE_TZ = True

# 静态文件与媒体上传文件
STATIC_URL = "/static/"
STATIC_ROOT = BASE_DIR / "staticfiles"
MEDIA_URL = "/media/"
MEDIA_ROOT = BASE_DIR / "media"

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

# DRF 全局配置
REST_FRAMEWORK = {
    "DEFAULT_AUTHENTICATION_CLASSES": (
        "rest_framework_simplejwt.authentication.JWTAuthentication",
    ),
    "DEFAULT_PERMISSION_CLASSES": (
        "rest_framework.permissions.IsAuthenticated",
    ),
    "DEFAULT_PAGINATION_CLASS": "apps.common.pagination.StandardPagination",
    "PAGE_SIZE": 20,
    "DEFAULT_FILTER_BACKENDS": (
        "django_filters.rest_framework.DjangoFilterBackend",
        "rest_framework.filters.OrderingFilter",
    ),
    "DEFAULT_SCHEMA_CLASS": "drf_spectacular.openapi.AutoSchema",
}

SIMPLE_JWT = {
    "ACCESS_TOKEN_LIFETIME": timedelta(minutes=30),
    "REFRESH_TOKEN_LIFETIME": timedelta(days=7),
    "ROTATE_REFRESH_TOKENS": True,
    "AUTH_HEADER_TYPES": ("Bearer",),
}

SPECTACULAR_SETTINGS = {
    "TITLE": "个人知识管理系统（PKM）API",
    "DESCRIPTION": "基于 Django 5.2 + DRF + Vue 3 的个人知识管理系统接口文档",
    "VERSION": "0.1.0",
    "SERVE_INCLUDE_SCHEMA": False,
}

# AI 与 OCR 环境变量（未配置 Key 时系统优雅降级，不影响核心功能）
LLM_API_KEY = env("LLM_API_KEY", default="")
LLM_BASE_URL = env("LLM_BASE_URL", default="")
LLM_MODEL = env("LLM_MODEL", default="")
EMBEDDING_MODEL = env("EMBEDDING_MODEL", default="")
VISION_MODEL = env("VISION_MODEL", default="")
CHROMA_PERSIST_DIR = env("CHROMA_PERSIST_DIR", default=str(BASE_DIR / "chroma_data"))
AI_INDEX_SYNC = env.bool("AI_INDEX_SYNC", default=False)
AI_REQUEST_TIMEOUT = env.int("AI_REQUEST_TIMEOUT", default=60)

# 附件限制
MAX_ATTACHMENT_SIZE = 10 * 1024 * 1024  # 10 MB

# SimpleUI 基础与中文菜单设置
SIMPLEUI_HOME_INFO = False
SIMPLEUI_ANALYSIS = False
SIMPLEUI_HOME_QUICK = True
SIMPLEUI_HOME_ACTION = True
SIMPLEUI_DEFAULT_THEME = "admin.lte.css"
SIMPLEUI_CONFIG = {
    "system_keep": False,
    "menu_display": ["用户与权限", "笔记与知识库", "AI 与识图引擎", "分享与附件"],
    "dynamic": False,
    "menus": [
        {
            "name": "用户与权限",
            "icon": "fas fa-users-cog",
            "models": [
                {
                    "name": "用户账号",
                    "icon": "fas fa-user",
                    "url": "/admin/auth/user/",
                },
                {
                    "name": "权限分组",
                    "icon": "fas fa-user-shield",
                    "url": "/admin/auth/group/",
                },
                {
                    "name": "用户资料",
                    "icon": "fas fa-id-card",
                    "url": "/admin/accounts/userprofile/",
                },
            ],
        },
        {
            "name": "笔记与知识库",
            "icon": "fas fa-book-open",
            "models": [
                {
                    "name": "笔记管理",
                    "icon": "fas fa-file-alt",
                    "url": "/admin/notes/note/",
                },
                {
                    "name": "笔记分类",
                    "icon": "fas fa-folder-open",
                    "url": "/admin/notes/category/",
                },
                {
                    "name": "笔记标签",
                    "icon": "fas fa-tags",
                    "url": "/admin/notes/tag/",
                },
                {
                    "name": "双链关系",
                    "icon": "fas fa-project-diagram",
                    "url": "/admin/notes/notelink/",
                },
                {
                    "name": "历史版本",
                    "icon": "fas fa-history",
                    "url": "/admin/notes/noteversion/",
                },
            ],
        },
        {
            "name": "AI 与识图引擎",
            "icon": "fas fa-robot",
            "models": [
                {
                    "name": "AI 问答日志",
                    "icon": "fas fa-comments",
                    "url": "/admin/ai/aiquerylog/",
                },
                {
                    "name": "OCR 识别记录",
                    "icon": "fas fa-camera",
                    "url": "/admin/ai/noteocrrecord/",
                },
            ],
        },
        {
            "name": "分享与附件",
            "icon": "fas fa-share-alt",
            "models": [
                {
                    "name": "公开分享",
                    "icon": "fas fa-link",
                    "url": "/admin/sharing/noteshare/",
                },
                {
                    "name": "附件文件",
                    "icon": "fas fa-paperclip",
                    "url": "/admin/attachments/attachment/",
                },
            ],
        },
    ],
}
