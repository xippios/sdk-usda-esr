"""Fixtures that several test modules share."""

from collections.abc import Callable

import pytest
from xippios.core import UpstreamModel

# Core's plugin keeps the default run offline and free of real keys (sdk-core ADR-0035),
# runs anyio tests on asyncio and serves the family check in tests/test_family.py; it reads a
# key's variable from ENV_VARS in _client.py and sets it to its placeholder, not here.
pytest_plugins = ["xippios.core.testing.plugin"]

FieldsCheck = Callable[[type[UpstreamModel], object, str], None]
"""``assert_fields_read(model, payload, operation)``, the check of one decoded answer."""


def _read_by(model: type[UpstreamModel]) -> set[str]:
    """The names under which ``model`` reads a field: its validation alias and its own name."""
    names = set(model.model_fields)
    aliases = {info.validation_alias for info in model.model_fields.values()}
    return names | {alias for alias in aliases if isinstance(alias, str)}


@pytest.fixture
def assert_fields_read() -> FieldsCheck:
    """``assert_fields_read(model, payload, operation)``: fail naming each field that ESR sends
    in the records of a decoded answer and ``model`` does not read, never a value.

    ESR documents no schema, so every field of a model is read from a recording, and a model
    ignores a field it does not know (``UpstreamModel``): this check is the one place a field
    that ESR adds is noticed (https://github.com/xippios/sdk-usda-esr/issues/71). It compares
    the names of every record's fields with those the model reads, its validation aliases,
    and fails the test with the names alone, since the log of the live run is public
    (conventions §10). An answer without records holds no name to compare and fails too.
    """

    def check(model: type[UpstreamModel], payload: object, operation: str) -> None:
        if not isinstance(payload, list) or not payload:
            pytest.fail(f"{operation}: the answer holds no record to compare", pytrace=False)
        records = [record for record in payload if isinstance(record, dict)]
        if len(records) != len(payload):
            pytest.fail(f"{operation}: the answer holds an item that is no record", pytrace=False)
        unread = sorted({str(name) for record in records for name in record} - _read_by(model))
        if unread:
            pytest.fail(
                f"{operation}: ESR sends {', '.join(unread)}, which {model.__name__} does not "
                "read; add each to the model",
                pytrace=False,
            )

    return check
