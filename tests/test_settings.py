"""The settings document: validation, application, writing and the compute endpoint."""

from __future__ import annotations

import copy
import json
import shutil

import pytest
import yaml
from fastapi.testclient import TestClient

from backend.main import app
from scripts import config, settings, views
from tests.conftest import hash_tree

MAX_BODY = 64 * 1024


@pytest.fixture(scope="module")
def client():
    return TestClient(app)


@pytest.fixture(scope="module")
def demo_data():
    return views.load()


@pytest.fixture
def doc(demo_data):
    return copy.deepcopy(settings.current_document(demo_data.plan, demo_data.buckets, demo_data.cfg))


@pytest.fixture(scope="module")
def accounts(demo_data):
    return settings.choices(demo_data.entries, demo_data.cfg)["accounts"]


def rejected(doc, demo_data, accounts) -> list[str]:
    with pytest.raises(settings.SettingsError) as info:
        settings.validate_document(doc, demo_data.cfg, accounts)
    return info.value.errors


def test_the_current_document_validates_and_recomputes_the_same_views(demo_data, doc):
    expected = {name: views.route(name) for name in views.VIEWS}
    assert settings.compute_views(demo_data, doc) == expected
    assert set(expected) == set(views.VIEWS) and "history" not in expected


def test_the_document_has_the_documented_sections(doc):
    assert set(doc) == {"lenses", "planning_lens", "benchmark", "savings_per_month", "goals",
                        "rules", "targets", "buckets"}


def test_choices_list_declared_lenses_benchmarks_and_asset_accounts(demo_data):
    found = settings.choices(demo_data.entries, demo_data.cfg)
    assert {"id", "label", "symbol", "kind"} == set(found["lenses"][0])
    assert {"id", "kind", "label"} == set(found["benchmarks"][0])
    assert found["accounts"] and all(a.startswith("Assets:") for a in found["accounts"])
    assert all(a in found["accounts"] for bucket in settings.current_document(
        demo_data.plan, demo_data.buckets, demo_data.cfg)["buckets"].values() for a in bucket["accounts"])


def test_a_changed_goal_amount_changes_the_goals_view(demo_data, doc):
    doc["goals"][0]["amount"] = 9000
    body = settings.compute_views(demo_data, doc)["goals"]
    assert body["goals"][0]["amount"] == 9000.0
    assert body != views.route("goals")


def test_apply_keeps_notes_and_display(demo_data, doc):
    doc["goals"][0]["name"] = "Renamed"
    plan, buckets = settings.apply_document(doc, demo_data.plan, demo_data.buckets)
    assert plan["notes"] == demo_data.plan["notes"]
    assert buckets["display"] == demo_data.buckets["display"]
    assert plan["goals"][0]["name"] == "Renamed"
    assert demo_data.plan["goals"][0]["name"] != "Renamed"


def test_unknown_account_names_the_goal_and_the_account(demo_data, accounts, doc):
    doc["goals"][0]["accounts"] = ["Assets:X"]
    assert "goal 'emergency': unknown account Assets:X" in rejected(doc, demo_data, accounts)


def test_rule_on_a_missing_bucket_names_the_rule(demo_data, accounts, doc):
    doc["rules"][0]["bucket"] = "nowhere"
    errors = rejected(doc, demo_data, accounts)
    assert any("rule 'europe_equity_cap'" in e and "nowhere" in e for e in errors)


def test_an_account_in_two_goals_is_rejected(demo_data, accounts, doc):
    shared = doc["goals"][0]["accounts"][0]
    doc["goals"][1]["accounts"].append(shared)
    errors = rejected(doc, demo_data, accounts)
    assert any(shared in e and "'emergency'" in e and "'home'" in e for e in errors)


def test_an_account_in_two_buckets_is_rejected(demo_data, accounts, doc):
    shared = doc["buckets"]["bonds"]["accounts"][0]
    doc["buckets"]["cash"]["accounts"].append(shared)
    assert any(shared in e for e in rejected(doc, demo_data, accounts))


def test_goal_amount_must_be_positive(demo_data, accounts, doc):
    doc["goals"][0]["amount"] = 0
    assert any("goal 'emergency'" in e and "amount" in e for e in rejected(doc, demo_data, accounts))


def test_twenty_one_goals_are_rejected(demo_data, accounts, doc):
    doc["goals"] = [{"id": f"g{i}", "name": "G", "amount": 1, "accounts": []} for i in range(21)]
    assert any("goals" in e and "20" in e for e in rejected(doc, demo_data, accounts))


def test_twenty_goals_are_accepted(demo_data, accounts, doc):
    doc["goals"] = [{"id": f"g{i}", "name": "G", "amount": 1, "accounts": []} for i in range(20)]
    doc["targets"] = {}
    settings.validate_document(doc, demo_data.cfg, accounts)


@pytest.mark.parametrize("where, key", [
    ("top", "extra"), ("goal", "extra"), ("rule", "extra"), ("bucket", "extra"), ("target", "extra"),
])
def test_unknown_keys_are_rejected_at_every_level(demo_data, accounts, doc, where, key):
    holder = {"top": doc, "goal": doc["goals"][0], "rule": doc["rules"][0],
              "bucket": doc["buckets"]["bonds"], "target": doc["targets"]["bonds"]}[where]
    holder[key] = 1
    assert any(key in e for e in rejected(doc, demo_data, accounts))


@pytest.mark.parametrize("body", [[], "text", 3, None])
def test_a_document_that_is_not_an_object_is_rejected(demo_data, accounts, body):
    assert rejected(body, demo_data, accounts) == ["the document must be an object"]


@pytest.mark.parametrize("value", [float("nan"), float("inf"), -1, 2e12, True, "5"])
def test_amounts_must_be_finite_numbers_in_range(demo_data, accounts, doc, value):
    doc["savings_per_month"] = value
    assert any("savings_per_month" in e for e in rejected(doc, demo_data, accounts))


def test_nan_in_a_goal_amount_names_the_goal(demo_data, accounts, doc):
    doc["goals"][0]["amount"] = float("nan")
    assert any("goal 'emergency'" in e for e in rejected(doc, demo_data, accounts))


def test_bounds_and_orderings(demo_data, accounts, doc):
    doc["rules"][0]["cap_pct"] = 101
    doc["rules"][1]["target_pct_low"], doc["rules"][1]["target_pct_high"] = 30, 10
    doc["rules"][2]["floor"], doc["rules"][2]["cap"] = 9, 3
    errors = rejected(doc, demo_data, accounts)
    assert any("rule 'europe_equity_cap'" in e and "cap_pct" in e for e in errors)
    assert any("rule 'bonds_range'" in e and "low" in e for e in errors)
    assert any("rule 'euro_reserve_band'" in e and "floor" in e for e in errors)


def test_ids_colors_and_string_lengths(demo_data, accounts, doc):
    doc["goals"][0]["id"] = "Bad Id"
    doc["buckets"]["bonds"]["color"] = "red"
    doc["goals"][1]["name"] = "x" * 201
    errors = rejected(doc, demo_data, accounts)
    assert any("Bad Id" in e for e in errors)
    assert any("bucket 'bonds'" in e and "color" in e for e in errors)
    assert any("goal 'home'" in e and "name" in e for e in errors)


def test_references_to_lenses_benchmarks_goals_and_rules(demo_data, accounts, doc):
    doc["lenses"] = ["XYZ"]
    doc["planning_lens"] = "QQQ"
    doc["benchmark"] = "nothing"
    doc["targets"]["global_equity"]["after_goal"] = "ghost"
    doc["targets"]["euro_reserve"]["rule"] = "ghost_rule"
    errors = rejected(doc, demo_data, accounts)
    for offender in ("XYZ", "QQQ", "nothing", "ghost", "ghost_rule"):
        assert any(offender in e for e in errors), offender


def test_more_than_a_hundred_accounts_per_list_is_rejected(demo_data, accounts, doc):
    doc["buckets"]["cash"]["accounts"] = [f"Assets:A{i}" for i in range(101)]
    assert any("bucket 'cash'" in e and "100" in e for e in rejected(doc, demo_data, accounts))


def test_compute_writes_no_file(client, doc):
    before = hash_tree(config.DEMO_DIR)
    assert client.post("/api/compute", json=doc).status_code == 200
    assert hash_tree(config.DEMO_DIR) == before


def test_compute_returns_every_view_but_history(client, doc):
    body = client.post("/api/compute", json=doc).json()
    assert set(body) == {"views"} and set(body["views"]) == set(views.VIEWS)


def test_compute_answers_422_with_the_messages(client, doc):
    doc["goals"][0]["amount"] = 0
    response = client.post("/api/compute", json=doc)
    assert response.status_code == 422
    assert any("goal 'emergency'" in m for m in response.json()["detail"])


@pytest.mark.parametrize("content", ["[1, 2]", "not json", '"text"'])
def test_compute_rejects_bodies_that_are_not_objects(client, content):
    response = client.post("/api/compute", content=content, headers={"content-type": "application/json"})
    assert response.status_code == 422 and isinstance(response.json()["detail"], list)


def test_compute_rejects_nan_in_the_body(client, doc):
    text = json.dumps(doc).replace('"savings_per_month": 800', '"savings_per_month": NaN')
    assert "NaN" in text
    response = client.post("/api/compute", content=text, headers={"content-type": "application/json"})
    assert response.status_code == 422


def test_a_body_above_64_kib_is_413(client):
    payload = json.dumps({"pad": "x" * (MAX_BODY + 10)})
    assert client.post("/api/compute", content=payload, headers={"content-type": "application/json"}).status_code == 413
    assert client.put("/api/settings", content=payload, headers={"content-type": "application/json"}).status_code in (403, 413)


def test_the_actual_body_length_is_checked_without_a_content_length(client):
    def chunks():
        yield b'{"pad": "'
        yield b"x" * (MAX_BODY + 10)
        yield b'"}'
    assert client.post("/api/compute", content=chunks(), headers={"content-type": "application/json"}).status_code == 413


def test_put_is_forbidden_by_default(client, doc):
    assert client.put("/api/settings", json=doc).status_code == 403


@pytest.fixture
def config_copy(tmp_path, monkeypatch):
    plan, buckets = tmp_path / "plan.yaml", tmp_path / "buckets.yaml"
    shutil.copy(config.plan_file(), plan)
    shutil.copy(config.buckets_file(), buckets)
    monkeypatch.setenv("PLAN_FILE", str(plan))
    monkeypatch.setenv("BUCKETS_FILE", str(buckets))
    monkeypatch.setenv("CONFIG_WRITABLE", "1")
    return plan, buckets


def test_put_round_trips_through_the_config_files(client, doc, config_copy):
    plan_path, buckets_path = config_copy
    doc["goals"][0]["amount"] = 7000
    doc["buckets"]["bonds"]["label"] = "Fixed income"
    response = client.put("/api/settings", json=doc)
    assert response.status_code == 200
    body = response.json()
    assert body["writable"] is True and body["settings"]["goals"][0]["amount"] == 7000
    assert yaml.safe_load(plan_path.read_text(encoding="utf-8"))["goals"][0]["amount"] == 7000
    assert yaml.safe_load(buckets_path.read_text(encoding="utf-8"))["buckets"]["bonds"]["label"] == "Fixed income"
    assert client.get("/api/settings").json()["settings"]["goals"][0]["amount"] == 7000
    assert client.get("/api/goals").json()["goals"][0]["amount"] == 7000.0
    saved = yaml.safe_load(plan_path.read_text(encoding="utf-8"))
    assert saved["notes"] == views.load().plan["notes"]
    assert list(plan_path.parent.glob("*.tmp")) == []


def test_put_rejects_an_invalid_document_without_writing(client, doc, config_copy):
    plan_path, _ = config_copy
    before = plan_path.read_bytes()
    doc["goals"][0]["amount"] = 0
    assert client.put("/api/settings", json=doc).status_code == 422
    assert plan_path.read_bytes() == before


def test_the_settings_view_reports_whether_it_is_writable(client, monkeypatch):
    assert client.get("/api/settings").json()["writable"] is False
    monkeypatch.setenv("CONFIG_WRITABLE", "1")
    assert client.get("/api/settings").json()["writable"] is True


CONFIG_VARS = ("SUPABASE_URL", "NEXT_PUBLIC_SUPABASE_URL", "SUPABASE_ANON_KEY",
               "NEXT_PUBLIC_SUPABASE_ANON_KEY", "SUPABASE_PUBLISHABLE_KEY", "DATABASE_URL",
               "POSTGRES_URL", "REDIS_URL", "KV_URL", "SUPABASE_JWT_SECRET", "ANTHROPIC_API_KEY",
               "CHAT_DAILY_USD_CAP", "CHAT_PRICE_INPUT", "CHAT_PRICE_OUTPUT", "GUARD_PRICE_INPUT",
               "GUARD_PRICE_OUTPUT")


@pytest.fixture
def clean_env(monkeypatch):
    for var in CONFIG_VARS:
        monkeypatch.delenv(var, raising=False)
    return monkeypatch


def test_config_reports_no_auth_without_env(client, clean_env):
    body = client.get("/api/config").json()
    assert (body["supabase_url"], body["supabase_anon_key"], body["auth"], body["assistant"]) == (
        None, None, False, False)


def test_config_reports_auth_with_url_key_and_database(client, clean_env):
    clean_env.setenv("NEXT_PUBLIC_SUPABASE_URL", "https://x.example")
    clean_env.setenv("SUPABASE_PUBLISHABLE_KEY", "anon")
    assert client.get("/api/config").json()["auth"] is False
    # The owner's connection is not the API's database: sign-in needs the restricted role's URL.
    clean_env.setenv("POSTGRES_URL", "postgres://u@h/db")
    assert client.get("/api/config").json()["auth"] is False
    clean_env.setenv("DATABASE_URL", "postgres://bl_api@h/db")
    body = client.get("/api/config").json()
    assert (body["supabase_url"], body["supabase_anon_key"], body["auth"], body["assistant"]) == (
        "https://x.example", "anon", True, False)


def test_environment_fallbacks(clean_env):
    assert config.database_url() is None and config.redis_url() is None
    clean_env.setenv("KV_URL", "redis://k")
    clean_env.setenv("POSTGRES_URL", "pg2")
    assert (config.redis_url(), config.database_url()) == ("redis://k", "pg2")
    clean_env.setenv("REDIS_URL", "redis://r")
    clean_env.setenv("DATABASE_URL", "pg1")
    assert (config.redis_url(), config.database_url()) == ("redis://r", "pg1")
    clean_env.setenv("SUPABASE_JWT_SECRET", "s")
    assert config.supabase_jwt_secret() == "s"
    clean_env.setenv("SUPABASE_PUBLISHABLE_KEY", "c")
    clean_env.setenv("NEXT_PUBLIC_SUPABASE_ANON_KEY", "b")
    assert config.supabase_anon_key() == "b"
    clean_env.setenv("SUPABASE_ANON_KEY", "a")
    assert config.supabase_anon_key() == "a"


# ─── Malformed documents ──────────────────────────────────────────────────────

SUBSTITUTES = ([], {}, None, "x", -1, 10**400, True)


def _paths(node, prefix=()):
    """Every path into a JSON value, containers and leaves alike."""
    yield prefix
    if isinstance(node, dict):
        for key, child in node.items():
            yield from _paths(child, (*prefix, key))
    elif isinstance(node, list):
        for index, child in enumerate(node):
            yield from _paths(child, (*prefix, index))


def _substituted(document, path, value):
    if not path:
        return value
    result = copy.deepcopy(document)
    parent = result
    for step in path[:-1]:
        parent = parent[step]
    parent[path[-1]] = value
    return result


def test_no_wrong_json_type_escapes_validation_as_another_exception(demo_data, accounts, doc):
    checked = 0
    for path in _paths(doc):
        for value in SUBSTITUTES:
            candidate = _substituted(doc, path, value)
            try:
                settings.validate_document(candidate, demo_data.cfg, accounts)
            except settings.SettingsError:
                pass
            checked += 1
    assert checked > 500


@pytest.mark.parametrize("patch", [
    {"benchmark": []},
    {"benchmark": {}},
    {"planning_lens": []},
    {"rules": [{"id": "r", "kind": "max_pct", "bucket": [], "cap_pct": 10}]},
    {"rules": [{"id": "r", "kind": [], "bucket": "core"}]},
    {"targets": {"core": {"phase": "grow", "after_goal": []}}},
    {"targets": {"core": {"phase": "grow", "rule": {}}}},
    {"targets": {"core": {"phase": []}}},
    {"savings_per_month": 10**400},
    {"lenses": [[]]},
])
def test_unhashable_and_huge_values_are_rejected_with_messages(demo_data, accounts, doc, patch):
    assert rejected({**doc, **patch}, demo_data, accounts)


@pytest.mark.parametrize("patch", [
    {"benchmark": []},
    {"rules": [{"id": "r", "kind": [], "bucket": "core"}]},
    {"targets": {"core": {"phase": "grow", "after_goal": []}}},
    {"savings_per_month": 10**400},
])
def test_compute_answers_422_for_malformed_values(client, doc, patch):
    response = client.post("/api/compute", json={**doc, **patch})
    assert response.status_code == 422
    assert isinstance(response.json()["detail"], list) and response.json()["detail"]


def test_deeply_nested_json_is_422(client):
    body = b"[" * 30000
    response = client.post("/api/compute", content=body, headers={"content-type": "application/json"})
    assert response.status_code == 422


def _street_config():
    from scripts import lenses

    return lenses.parse({
        "base": "USD", "planning": "USD",
        "lenses": [{"id": "USD", "kind": "base"}, {"id": "EUR", "kind": "rate"}],
        "benchmarks": [{"id": "cash", "kind": "cash"},
                       {"id": "street", "kind": "cash", "column": "street",
                        "history": {"source": "example"}}],
    })


def test_a_rate_history_benchmark_needs_the_lens_its_rates_are_quoted_in():
    cfg = _street_config()
    base = {"lenses": ["USD", "EUR"], "benchmark": "street"}
    assert settings.validate_document({**base, "planning_lens": "USD"}, cfg, [])["benchmark"] == "street"
    with pytest.raises(settings.SettingsError) as info:
        settings.validate_document({**base, "planning_lens": "EUR"}, cfg, [])
    assert any("street" in m and "USD" in m and "EUR" in m for m in info.value.errors)
    # a benchmark without a rate column is expressed in whichever lens plans
    assert settings.validate_document({"benchmark": "cash", "planning_lens": "EUR"}, cfg, [])
