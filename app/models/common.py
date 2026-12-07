"""Shared naming rules (SPEC 2.5)."""

from __future__ import annotations

import re

INDEX_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{0,254}$")
FIELD_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_.]{0,254}$")


def ensure_index_name(value: str) -> str:
    if not INDEX_RE.match(value):
        raise ValueError(
            "索引名须以小写字母或数字开头，仅含小写字母、数字、点、下划线、连字符，长度 1-255"
        )
    return value


def ensure_field_name(value: str) -> str:
    if not FIELD_RE.match(value):
        raise ValueError("字段名须以字母或下划线开头，仅含字母、数字、点、下划线，长度 1-255")
    return value
