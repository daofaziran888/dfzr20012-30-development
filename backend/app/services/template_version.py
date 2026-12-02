"""模板版本历史服务：记录模板办理条件（额度、地区、签约方）的每次变更，
保证凭证绑定的旧版本规则原文仍可复核。"""
from __future__ import annotations

from typing import Any

from app.services.base import BaseModuleService
from app.store import store


class TemplateVersionService(BaseModuleService):
    MODULE = "template_version"
    ENTITY = "模板版本记录"
    OPERATION_TERM = "记录版本"
    LIST_FIELDS = ["模板名称", "原版本号", "版本号", "变更字段", "变更前", "变更后", "操作人", "变更时间", "原因"]
    REQUIRED_FIELDS = ["模板名称", "版本号"]
    STATUS_ORDER = ["已记录"]
    ACTION_RULES: dict[str, str] = {}

    def list_for_template(self, template_id: int) -> list[dict[str, Any]]:
        return [
            row for row in store.rows(self.MODULE)
            if str(row.get("模板ID")) == str(template_id)
        ]

    def add_history(self, record: dict[str, Any]) -> dict[str, Any]:
        """由 TemplateService 在模板变更事务外调用，追加一条版本历史。"""
        with store.edit(self.MODULE):
            rows = store.rows(self.MODULE)
            record = dict(record)
            record["id"] = max((int(row.get("id", 0)) for row in rows), default=0) + 1
            record.setdefault("status", "已记录")
            record.setdefault("pending", False)
            record.setdefault("abnormal", False)
            rows.append(record)
            return record
