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


def test_repo_application_lifecycle():
    from jobrescue import repo
    from jobrescue.models import FilledField, PendingRequest

    ts = db.now()
    with db.session() as conn:
        conn.execute(
            "INSERT INTO jobs (ats, company, company_token, external_id, title, url, first_seen_at, last_seen_at) "
            "VALUES ('demo','Acme','acme','1','Backend Engineer','http://127.0.0.1/demo/1',?,?)",
            (ts, ts),
        )
    job = repo.get_job(1)
    assert job and job.title == "Backend Engineer" and job.application_id is None
    app = repo.create_application(1, None, "review", True)
    repo.update_application(
        app.id,
        status="needs_answer",
        pending=PendingRequest(kind="answer", prompt="Notice period?"),
        filled=[FilledField(label="Email", value="asha.rao@example.com")],
    )
    repo.add_event(app.id, "question", "Notice period?")
    got = repo.get_application(app.id, with_events=True)
    assert got.status == "needs_answer" and got.pending.prompt == "Notice period?"
    assert got.filled[0].label == "Email" and got.events[0].kind == "question" and got.job.company == "Acme"
    assert repo.get_job(1).application_status == "needs_answer"
    a1 = repo.add_answer("Notice  period?", "60 days")
    a2 = repo.add_answer("notice period?", "30 days")
    answers = repo.list_answers()
    assert len(answers) == 1 and answers[0].answer == "30 days" and a1.id != a2.id


def test_credential_source_sees_env_and_ant_profile(tmp_path, monkeypatch):
    assert config.credential_source() == ""
    creds = tmp_path / "ant" / "credentials"
    creds.mkdir(parents=True)
    (creds / "default.json").write_text("{}")
    monkeypatch.setenv("ANTHROPIC_CONFIG_DIR", str(tmp_path / "ant"))
    assert config.credential_source() == "profile" and config.get_settings().api_key_set is True
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-test-not-a-real-key")
    assert config.credential_source() == "environment"
    config.set_secret(config.API_KEY_SECRET, "sk-test-not-a-real-key-2")
    assert config.credential_source() == "saved"
    assert "credential_source" not in db.kv_get("settings", {})
