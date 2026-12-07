"""Index and mapping models (SPEC 5.1, 5.3)."""

from __future__ import annotations

from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.models.common import ensure_field_name


class FieldType(StrEnum):
    keyword = "keyword"
    text = "text"
    long = "long"
    integer = "integer"
    short = "short"
    byte = "byte"
    double = "double"
    float = "float"
    boolean = "boolean"
    date = "date"
    datetime = "datetime"
    timestamp = "timestamp"
    object = "object"
    nested = "nested"
    vector = "vector"


SPACE_TYPES = ("l2", "cosinesimil", "innerproduct")
METHODS = ("hnsw", "ivf")
ENGINES = ("lucene", "faiss", "nmslib")


class FieldDef(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str
    type: FieldType
    dimension: int | None = Field(default=None, ge=1, le=4096)
    space_type: str | None = None
    method: str | None = None
    engine: str | None = None
    format: str | None = None
    with_keyword_subfield: bool = False

    @field_validator("name")
    @classmethod
    def _check_name(cls, value: str) -> str:
        return ensure_field_name(value)

    @field_validator("space_type")
    @classmethod
    def _check_space_type(cls, value: str | None) -> str | None:
        if value is not None and value not in SPACE_TYPES:
            raise ValueError(f"space_type 只能是 {', '.join(SPACE_TYPES)}")
        return value

    @field_validator("method")
    @classmethod
    def _check_method(cls, value: str | None) -> str | None:
        if value is not None and value not in METHODS:
            raise ValueError(f"method 只能是 {', '.join(METHODS)}")
        return value

    @field_validator("engine")
    @classmethod
    def _check_engine(cls, value: str | None) -> str | None:
        if value is not None and value not in ENGINES:
            raise ValueError(f"engine 只能是 {', '.join(ENGINES)}")
        return value

    @model_validator(mode="after")
    def _check_vector(self) -> FieldDef:
        if self.type is FieldType.vector and self.dimension is None:
            raise ValueError(f"向量字段 {self.name} 必须提供 dimension")
        if self.type is not FieldType.vector and self.dimension is not None:
            raise ValueError(f"字段 {self.name} 不是 vector 类型，不能设置 dimension")
        return self


class IndexSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")

    number_of_shards: int | None = Field(default=None, ge=1, le=1024)
    number_of_replicas: int | None = Field(default=None, ge=0, le=64)
    refresh_interval: str | None = None
    knn: bool | None = None


class CreateIndexRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    fields: list[FieldDef] = Field(min_length=1)
    settings: IndexSettings | None = None

    @model_validator(mode="after")
    def _no_duplicate_fields(self) -> CreateIndexRequest:
        names = [field.name for field in self.fields]
        duplicates = sorted({name for name in names if names.count(name) > 1})
        if duplicates:
            raise ValueError("字段名重复：" + ", ".join(duplicates))
        return self


class AddFieldsRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    fields: list[FieldDef] = Field(min_length=1)

    @model_validator(mode="after")
    def _no_duplicate_fields(self) -> AddFieldsRequest:
        names = [field.name for field in self.fields]
        duplicates = sorted({name for name in names if names.count(name) > 1})
        if duplicates:
            raise ValueError("字段名重复：" + ", ".join(duplicates))
        return self


class DeleteFieldsRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    fields: list[str] = Field(min_length=1)

    @field_validator("fields")
    @classmethod
    def _check_names(cls, value: list[str]) -> list[str]:
        for item in value:
            ensure_field_name(item)
        return value
