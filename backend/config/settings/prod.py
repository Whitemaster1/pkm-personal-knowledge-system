"""生产与多环境模拟配置（支持 MySQL 与 SQLite Lite 切换）。"""

from importlib.util import find_spec

from .base import *
from .base import BASE_DIR, MIDDLEWARE, env

DEBUG = False

ALLOWED_HOSTS = env.list("ALLOWED_HOSTS", default=["127.0.0.1", "localhost"])

# 通过 DATABASE_URL 区分生产 MySQL 与单机 Lite SQLite 模式
DATABASE_URL = env("DATABASE_URL", default=f"sqlite:///{BASE_DIR / 'db.sqlite3'}")
if DATABASE_URL.lower().startswith(("mysql://", "mysql2://")):
    import pymysql

    pymysql.install_as_MySQLdb()

DATABASES = {
    "default": env.db("DATABASE_URL", default=f"sqlite:///{BASE_DIR / 'db.sqlite3'}")
}

# 按需插入 WhiteNoise 静态资源托管（本地未安装 prod.txt 依赖时不阻断单测）
MIDDLEWARE = list(MIDDLEWARE)
if (
    find_spec("whitenoise") is not None
    and "whitenoise.middleware.WhiteNoiseMiddleware" not in MIDDLEWARE
):
    sec_idx = MIDDLEWARE.index("django.middleware.security.SecurityMiddleware")
    MIDDLEWARE.insert(sec_idx + 1, "whitenoise.middleware.WhiteNoiseMiddleware")

CORS_ALLOWED_ORIGINS = env.list("CORS_ALLOWED_ORIGINS", default=[])
CSRF_TRUSTED_ORIGINS = env.list("CSRF_TRUSTED_ORIGINS", default=[])

# 容器与反向代理兼容配置
USE_X_FORWARDED_HOST = env.bool("USE_X_FORWARDED_HOST", default=True)
if env.bool("ENABLE_SECURE_PROXY_SSL_HEADER", default=False) or env.bool(
    "SECURE_PROXY_SSL_HEADER", default=False
):
    SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")

# 可通过环境变量关闭 HTTPS 强制跳转，以兼容本地 HTTP Docker 容器模拟
SECURE_SSL_REDIRECT = env.bool("SECURE_SSL_REDIRECT", default=False)
SESSION_COOKIE_SECURE = env.bool("SESSION_COOKIE_SECURE", default=False)
CSRF_COOKIE_SECURE = env.bool("CSRF_COOKIE_SECURE", default=False)
SECURE_HSTS_SECONDS = env.int("SECURE_HSTS_SECONDS", default=0)
SECURE_CONTENT_TYPE_NOSNIFF = True
# 允许同源 iframe，以兼容 SimpleUI 多标签页工作区
X_FRAME_OPTIONS = "SAMEORIGIN"
