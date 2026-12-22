"""The OpenAPI document must describe exactly the routes the app exposes."""

import re

import pytest
import yaml

HTTP_METHODS = {"get", "post", "put", "patch", "delete"}


@pytest.fixture()
def spec(client):
    response = client.get("/api/openapi.yaml")
    assert response.status_code == 200
    assert response.mimetype == "application/yaml"
    return yaml.safe_load(response.get_data(as_text=True))


def app_routes(app) -> set[tuple[str, str]]:
    routes = set()
    for rule in app.url_map.iter_rules():
        if rule.endpoint == "static":
            continue
        path = re.sub(r"<(?:[^:>]+:)?([^>]+)>", r"{\1}", rule.rule)
        routes |= {(path, method.lower()) for method in rule.methods & {m.upper() for m in HTTP_METHODS}}
    return routes


def spec_routes(spec) -> set[tuple[str, str]]:
    return {
        (path, method) for path, item in spec["paths"].items() for method in item if method in HTTP_METHODS
    }


def test_spec_is_openapi_3_with_the_package_version(spec):
    from robotica import __version__

    assert spec["openapi"].startswith("3.")
    assert spec["info"]["version"] == __version__


def test_every_route_is_documented_and_nothing_else(app, spec):
    assert spec_routes(spec) == app_routes(app)


def test_every_reference_resolves(spec):
    text = yaml.safe_dump(spec)
    for ref in set(re.findall(r"#/components/(\w+)/(\w+)", text)):
        section, name = ref
        assert name in spec["components"][section], ref


def test_category_enum_matches_the_code(spec):
    from robotica.models import CATEGORIES

    assert spec["components"]["schemas"]["CategoryCode"]["enum"] == list(CATEGORIES)
