import app as crusheros


STORAGE_ENV = (
    "AWS_ACCESS_KEY_ID",
    "AWS_SECRET_ACCESS_KEY",
    "AWS_ENDPOINT_URL_S3",
    "AWS_REGION",
)


def clear_storage_env(monkeypatch):
    for key in STORAGE_ENV:
        monkeypatch.delenv(key, raising=False)


def test_object_storage_is_optional_for_legacy_deployments(monkeypatch):
    clear_storage_env(monkeypatch)

    assert crusheros.get_object_storage_client() is None


def test_partial_object_storage_configuration_fails_clearly(monkeypatch):
    clear_storage_env(monkeypatch)
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "test-access-key")

    try:
        crusheros.get_object_storage_client()
    except RuntimeError as exc:
        message = str(exc)
        assert "AWS_SECRET_ACCESS_KEY" in message
        assert "AWS_ENDPOINT_URL_S3" in message
        assert "AWS_REGION" in message
    else:
        raise AssertionError("Partial storage configuration must fail.")


def test_object_storage_uses_path_style_and_neon_environment(monkeypatch):
    clear_storage_env(monkeypatch)

    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "test-access-key")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "test-secret-key")
    monkeypatch.setenv(
        "AWS_ENDPOINT_URL_S3",
        "https://example.storage.neon.tech"
    )
    monkeypatch.setenv("AWS_REGION", "ap-southeast-1")

    captured = {}

    def fake_client(service_name, **kwargs):
        captured["service_name"] = service_name
        captured.update(kwargs)
        return object()

    monkeypatch.setattr(crusheros.boto3, "client", fake_client)

    client = crusheros.get_object_storage_client()

    assert client is not None
    assert captured["service_name"] == "s3"
    assert captured["endpoint_url"] == "https://example.storage.neon.tech"
    assert captured["aws_access_key_id"] == "test-access-key"
    assert captured["aws_secret_access_key"] == "test-secret-key"
    assert captured["region_name"] == "ap-southeast-1"
    assert captured["config"].s3["addressing_style"] == "path"
