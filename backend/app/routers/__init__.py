"""业务路由汇总：模板适用流程路由优先注册，通用资源路由按模块 key 分派。"""
from app.routers import resource, template_flow

# 顺序即匹配顺序：template_flow 的显式路径（如 /template/applicable）
# 必须先于 resource 的 /api/{module}/{entry_id} 动态路由注册。
# main.py 按模块读取各自的 ``router`` 属性并 include。
ROUTERS = [template_flow, resource]
