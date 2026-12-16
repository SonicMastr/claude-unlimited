import json

import pytest

import claude_unlimited.oauth_credential as oauth_credential
import claude_unlimited.profiles as profile_repo
from claude_unlimited.config import load_pool

from test_oauth_dedup import FakeSecretStore

ACCOUNT = "11111111-1111-1111-1111-111111111111"
PERSONAL_ORG = "aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa"
TEAM_ORG = "bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb"


@pytest.fixture
def env(monkeypatch, tmp_path):
    store = FakeSecretStore()
    monkeypatch.setattr(profile_repo, "secret_store", store)
    monkeypatch.setattr("claude_unlimited.config.APP_DIR", tmp_path)
    monkeypatch.setattr("claude_unlimited.config.CONFIG_FILE", tmp_path / "config.json")
    monkeypatch.setattr("claude_unlimited.gateway.runtime_state.RUNTIME_STATE_FILE", tmp_path / "runtime_state.json")
    monkeypatch.setattr("claude_unlimited.activity.APP_DIR", tmp_path)
    monkeypatch.setattr("claude_unlimited.activity.ACTIVITY_FILE", tmp_path / "activity.jsonl")
    return store


def _login_dir(tmp_path, name, org_uuid):
    directory = tmp_path / "claude-accounts" / name
    directory.mkdir(parents=True)
    (directory / ".claude.json").write_text(json.dumps({"oauthAccount": {"organizationUuid": org_uuid}}))
    return str(directory)


def _access_token(store, profile):
    return oauth_credential.decode(store.get_token(profile.id)).access_token


def test_same_account_in_two_organizations_is_two_profiles(env):
    personal, _ = profile_repo.upsert_oauth_profile(
        name="me@example.com", account_uuid=ACCOUNT, credential="personal-token", plan="ultra",
        org_uuid=PERSONAL_ORG, org_name="me@example.com's Organization")
    team, reused = profile_repo.upsert_oauth_profile(
        name="me@example.com", account_uuid=ACCOUNT, credential="team-token-long", plan="team",
        org_uuid=TEAM_ORG, org_name="Acme")

    assert reused is False
    assert team.id != personal.id
    assert team.name == "me@example.com (Team)"
    assert team.org_uuid == TEAM_ORG
    assert _access_token(env, personal) == "personal-token"
    assert _access_token(env, team) == "team-token-long"
    assert len(load_pool().profiles) == 2


def test_logging_into_each_organization_again_refreshes_its_own_profile(env):
    personal, _ = profile_repo.upsert_oauth_profile(
        name="me@example.com", account_uuid=ACCOUNT, credential="personal-token", plan="ultra", org_uuid=PERSONAL_ORG)
    team, _ = profile_repo.upsert_oauth_profile(
        name="me@example.com", account_uuid=ACCOUNT, credential="team-token-long", plan="team", org_uuid=TEAM_ORG)

    again, reused = profile_repo.upsert_oauth_profile(
        name="me@example.com", account_uuid=ACCOUNT, credential="team-token-two", plan="team_premium",
        org_uuid=TEAM_ORG)

    assert reused is True
    assert again.id == team.id
    assert again.plan == "team_premium"
    assert _access_token(env, team) == "team-token-two"
    assert _access_token(env, personal) == "personal-token"


def test_profile_saved_before_organizations_keeps_its_login_when_the_other_organization_is_added(env, tmp_path):
    legacy = profile_repo.create_profile(
        name="me@example.com", kind="oauth", credential="personal-token", account_uuid=ACCOUNT, plan="ultra",
        claude_config_dir=_login_dir(tmp_path, "personal-login", PERSONAL_ORG))

    team, reused = profile_repo.upsert_oauth_profile(
        name="me@example.com", account_uuid=ACCOUNT, credential="team-token-long", plan="team",
        org_uuid=TEAM_ORG, claude_config_dir=_login_dir(tmp_path, "team-login", TEAM_ORG))

    assert reused is False
    assert team.id != legacy.id
    assert _access_token(env, legacy) == "personal-token"
    assert load_pool().get(legacy.id).org_uuid == PERSONAL_ORG
    assert (tmp_path / "claude-accounts" / "personal-login").exists()


def test_profile_saved_before_organizations_is_refreshed_by_its_own_organization(env, tmp_path):
    legacy = profile_repo.create_profile(
        name="me@example.com", kind="oauth", credential="personal-token", account_uuid=ACCOUNT, plan="ultra",
        claude_config_dir=_login_dir(tmp_path, "personal-login", PERSONAL_ORG))

    refreshed, reused = profile_repo.upsert_oauth_profile(
        name="me@example.com", account_uuid=ACCOUNT, credential="personal-token-two", plan="ultra",
        org_uuid=PERSONAL_ORG)

    assert reused is True
    assert refreshed.id == legacy.id
    assert refreshed.org_uuid == PERSONAL_ORG


def test_profile_with_no_recorded_organization_is_told_apart_by_plan(env):
    legacy = profile_repo.create_profile(
        name="me@example.com", kind="oauth", credential="personal-token", account_uuid=ACCOUNT, plan="max")

    team, reused = profile_repo.upsert_oauth_profile(
        name="me@example.com", account_uuid=ACCOUNT, credential="team-token-long", plan="team", org_uuid=TEAM_ORG)
    assert reused is False
    assert team.id != legacy.id

    upgraded, reused = profile_repo.upsert_oauth_profile(
        name="me@example.com", account_uuid=ACCOUNT, credential="personal-token-two", plan="ultra",
        org_uuid=PERSONAL_ORG)
    assert reused is True
    assert upgraded.id == legacy.id
    assert upgraded.org_uuid == PERSONAL_ORG


def test_token_without_an_organization_is_refused_when_two_profiles_could_take_it(env):
    profile_repo.upsert_oauth_profile(
        name="me@example.com", account_uuid=ACCOUNT, credential="personal-token", plan="ultra", org_uuid=PERSONAL_ORG)
    profile_repo.upsert_oauth_profile(
        name="me@example.com", account_uuid=ACCOUNT, credential="team-token-long", plan="team", org_uuid=TEAM_ORG)

    with pytest.raises(profile_repo.AmbiguousAccountError):
        profile_repo.find_by_account_uuid(ACCOUNT, kind="oauth")

    assert profile_repo.find_by_account_uuid(ACCOUNT, kind="oauth", plan="team").plan == "team"


def test_both_organizations_survive_an_export_import_round_trip(env, monkeypatch):
    import claude_unlimited.export_import as export_import
    monkeypatch.setattr(export_import, "secret_store", env)
    profile_repo.upsert_oauth_profile(
        name="me@example.com", account_uuid=ACCOUNT, credential="personal-token", plan="ultra", org_uuid=PERSONAL_ORG)
    profile_repo.upsert_oauth_profile(
        name="me@example.com", account_uuid=ACCOUNT, credential="team-token-long", plan="team", org_uuid=TEAM_ORG)
    bundle = export_import.build_export_bundle(
        include_profiles=True, include_settings=False, include_activity=False, passphrase="hunter22")

    parsed = export_import.import_bundle(bundle, passphrase="hunter22")
    onto_existing = export_import.apply_import(parsed, import_profiles=True, import_settings=False,
                                               conflict_strategy="use_imported")
    assert onto_existing["profiles_updated"] == 2
    assert onto_existing["profiles_added"] == 0

    profile_repo.reset_all_profiles()
    export_import.apply_import(parsed, import_profiles=True, import_settings=False)
    assert sorted(p.org_uuid for p in load_pool().profiles) == [PERSONAL_ORG, TEAM_ORG]


def test_reauth_notices_a_login_under_the_other_organization(env):
    from types import SimpleNamespace

    import claude_unlimited.cli as cli
    personal, _ = profile_repo.upsert_oauth_profile(
        name="me@example.com", account_uuid=ACCOUNT, credential="personal-token", plan="ultra", org_uuid=PERSONAL_ORG)
    team, _ = profile_repo.upsert_oauth_profile(
        name="me@example.com", account_uuid=ACCOUNT, credential="team-token-long", plan="team", org_uuid=TEAM_ORG)
    team_login = SimpleNamespace(account_uuid=ACCOUNT, org_uuid=TEAM_ORG)
    personal_login = SimpleNamespace(account_uuid=ACCOUNT, org_uuid=PERSONAL_ORG)

    assert cli._logged_into_other_organization(personal, PERSONAL_ORG, team_login, "team") is True
    assert cli._logged_into_other_organization(personal, PERSONAL_ORG, personal_login, "ultra") is False
    assert cli._logged_into_other_organization(personal, None, team_login, "team") is True
    assert cli._logged_into_other_organization(team, TEAM_ORG, team_login, "team") is False


def test_organization_survives_a_config_round_trip(env):
    profile, _ = profile_repo.upsert_oauth_profile(
        name="me@example.com", account_uuid=ACCOUNT, credential="team-token-long", plan="team", org_uuid=TEAM_ORG)

    assert load_pool().get(profile.id).org_uuid == TEAM_ORG
