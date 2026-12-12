"""Pulls one JSON object out of model text and validates it against a Pydantic contract."""

import json
import re
from typing import TypeVar

from pydantic import BaseModel, ValidationError

T = TypeVar("T", bound=BaseModel)

_THINK = re.compile(r"<think(?:ing)?>.*?(?:</think(?:ing)?>|$)", re.DOTALL | re.IGNORECASE)
_FENCE = re.compile(r"```(?:json)?\s*(.*?)```", re.DOTALL | re.IGNORECASE)


class ModelOutputError(ValueError):
    """The model's text was not one JSON object matching the expected contract."""


def parse_model_json(text: str, contract: type[T]) -> T:
    candidate = _THINK.sub("", text or "").strip()
    fenced = _FENCE.search(candidate)
    if fenced:
        candidate = fenced.group(1).strip()
    start = candidate.find("{")
    if start < 0:
        raise ModelOutputError("no JSON object in the model output")
    try:
        data, _ = json.JSONDecoder().raw_decode(candidate[start:])
    except json.JSONDecodeError as exc:
        raise ModelOutputError(f"invalid JSON: {exc.msg}") from exc
    if not isinstance(data, dict):
        raise ModelOutputError("the JSON value is not an object")
    try:
        return contract.model_validate(data)
    except ValidationError as exc:
        fields = ", ".join(".".join(str(p) for p in e["loc"]) or "object" for e in exc.errors())
        raise ModelOutputError(f"JSON does not match {contract.__name__}: {fields}") from exc
