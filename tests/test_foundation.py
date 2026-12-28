from jobrescue import config, db
from jobrescue.models import Filters, Profile, Settings


def test_schema_and_kv_roundtrip():
    with db.session() as conn:
        names = {r["name"] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert {"kv", "tracks", "jobs", "applications", "application_events", "companies"} <= names
    db.kv_set("x", {"a": 1})
    assert db.kv_get("x") == {"a": 1}


def test_settings_defaults_are_safe():
    s = config.get_settings()
    assert s.apply_mode == "review" and s.dry_run is True
    assert s.model == "claude-opus-5-6"
    s.dry_run = False
    assert config.save_settings(s).dry_run is False


def test_profile_filters_roundtrip():
    config.save_profile(Profile(first_name="Asha", last_name="Rao", email="asha.rao@example.com"))
    assert config.get_profile().full_name == "Asha Rao"
    config.save_filters(Filters(locations=["Bengaluru"], min_base_pay=3000000))
    assert config.get_filters().locations == ["Bengaluru"]


def test_secret_store_file_fallback_is_private():
    assert config.has_api_key() is False
    config.set_secret(config.API_KEY_SECRET, "sk-test-not-a-real-key")
    assert config.has_api_key() is True
    path = config.data_dir() / "secrets.json"
    assert path.exists() and (path.stat().st_mode & 0o077) == 0
    config.delete_secret(config.API_KEY_SECRET)
    assert config.has_api_key() is False
    assert isinstance(Settings().model_dump(), dict)
