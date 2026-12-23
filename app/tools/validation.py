"""按工具的 input_schema 校验参数。

工具的 input_schema 是 OpenAI function 的 parameters（JSON Schema 子集），
用 Pydantic 动态生成模型来校验：必填、类型、枚举、多余字段都能在**执行前**拦住，
不用等 Python 调函数时抛 TypeError —— 有副作用的工具更不能执行到一半才发现参数错。
"""

from __future__ import annotations

import json
from functools import lru_cache
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, ValidationError, create_model

_TYPE_MAP: dict[str, Any] = {
    "string": str,
    "integer": int,
    "number": float,
    "boolean": bool,
    "array": list[Any],
    "object": dict[str, Any],
}


def _field_type(prop: dict[str, Any]) -> Any:
    values = prop.get("enum")
    if isinstance(values, list) and values:
        with_enum: Any = Literal[tuple(values)]
        return with_enum
    return _TYPE_MAP.get(str(prop.get("type") or "string"), Any)


@lru_cache(maxsize=256)
def _model_for(schema_json: str) -> type[BaseModel]:
    schema = json.loads(schema_json)
    properties: dict[str, Any] = schema.get("properties") or {}
    required = set(schema.get("required") or [])
    fields: dict[str, Any] = {}
    for name, prop in properties.items():
        typ = _field_type(prop or {})
        if name in required:
            fields[name] = (typ, ...)
        else:
            fields[name] = (typ | None, None)

    extra: Literal["allow", "forbid"] = (
        "forbid" if schema.get("additionalProperties") is False else "allow"
    )
    return create_model(
        "ToolArguments",
        __config__=ConfigDict(extra=extra),
        **fields,
    )


def validate_arguments(
    schema: dict[str, Any], arguments: dict[str, Any]
) -> tuple[dict[str, Any] | None, str | None]:
    """校验并轻度归一化参数。

    返回 (校验后的参数, None) 或 (None, 错误说明)。
    只保留调用方实际传了的字段，不把缺省值补进去覆盖函数默认参数。
    """
    schema_json = json.dumps(schema or {}, sort_keys=True, ensure_ascii=False, default=str)
    model = _model_for(schema_json)
    try:
        validated = model.model_validate(arguments)
    except ValidationError as exc:
        parts = []
        for err in exc.errors():
            loc = ".".join(str(x) for x in err.get("loc", ())) or "参数"
            parts.append(f"{loc}: {err.get('msg', '不合法')}")
        return None, "；".join(parts)
    return validated.model_dump(exclude_unset=True), None
