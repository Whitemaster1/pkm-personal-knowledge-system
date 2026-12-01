"""本地开发环境配置。"""

from .base import *  # noqa: F403,F401
from .base import BASE_DIR

DEBUG = True

# 允许局域网手机真机调试访问
ALLOWED_HOSTS = ["*"]

DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.sqlite3",
        "NAME": BASE_DIR / "db.sqlite3",
    }
}

CORS_ALLOW_ALL_ORIGINS = True
