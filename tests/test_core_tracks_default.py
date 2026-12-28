"""A new role with no title words starts with its own name as the word to look for."""

from tests.test_core_support import client, manager, rematches, runner  # noqa: F401 - fixtures


def test_new_role_without_title_words_uses_its_name(client):  # noqa: F811
    made = client.post("/api/tracks", json={"name": "Backend engineer"}).json()
    assert [w.lower() for w in made["title_keywords"]] == ["backend engineer"]
    kept = client.post("/api/tracks", json={"name": "Platform", "title_keywords": ["sre"]}).json()
    assert kept["title_keywords"] == ["sre"]
    # Clearing them later is the user's choice and is kept.
    cleared = client.put(f"/api/tracks/{made['id']}", json={"name": "Backend engineer", "title_keywords": []}).json()
    assert cleared["title_keywords"] == []
