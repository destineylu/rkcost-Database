"""Plain-language replacements for the bare 403/404 pages."""
from django.shortcuts import render


def forbidden(request, exception=None):
    return render(request, 'workbench/denied.html', {'title': '当前账号无访问权限', 'message': '您的账号没有打开此页面的权限。如业务需要，请联系系统管理员授权；系统不会因此改变任何数据。', 'nav': ''}, status=403)


def not_found(request, exception=None):
    return render(request, 'workbench/denied.html', {'title': '没有找到该页面', 'message': '链接可能已失效，或该记录不存在、您无权查看。', 'nav': ''}, status=404)
