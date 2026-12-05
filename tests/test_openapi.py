from pathlib import Path

from scraper.api import create_app, openapi_document

SPEC = Path(__file__).parent.parent / "docs" / "openapi.json"


def test_committed_spec_is_up_to_date():
    assert SPEC.read_text(encoding="utf-8") == openapi_document(), (
        "run: python -m scraper openapi"
    )


def test_every_json_response_is_typed():
    for path, operations in create_app().openapi()["paths"].items():
        for method, operation in operations.items():
            content = operation["responses"]["200"]["content"]
            if "application/json" in content:
                assert "$ref" in content["application/json"]["schema"], (method, path)
