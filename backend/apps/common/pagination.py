"""标准分页器定义。"""

from rest_framework.pagination import PageNumberPagination


class StandardPagination(PageNumberPagination):
    """全站统一分页格式：支持 page_size 动态调整，上限 100。"""

    page_size = 20
    page_size_query_param = "page_size"
    max_page_size = 100
