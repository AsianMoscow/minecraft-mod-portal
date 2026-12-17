import json
import logging

from config.logging import JsonFormatter


def test_json_formatter_outputs_valid_json():
    record = logging.LogRecord(
        name="apps.test",
        level=logging.INFO,
        pathname=__file__,
        lineno=1,
        msg="hello %s",
        args=("world",),
        exc_info=None,
    )
    payload = json.loads(JsonFormatter().format(record))
    assert payload["level"] == "INFO"
    assert payload["logger"] == "apps.test"
    assert payload["message"] == "hello world"
    assert payload["ts"]
