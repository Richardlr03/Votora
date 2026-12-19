from datetime import datetime, timezone


def _fields(response):
    fields = {}
    for line in response.get_data(as_text=True).splitlines():
        if line and not line.startswith("#"):
            key, _, value = line.partition(":")
            fields.setdefault(key.strip(), []).append(value.strip())
    return fields


def test_security_txt_is_served_as_plain_text(client):
    response = client.get("/.well-known/security.txt")

    assert response.status_code == 200
    assert response.mimetype == "text/plain"


def test_security_txt_has_required_fields(client):
    fields = _fields(client.get("/.well-known/security.txt"))

    assert "mailto:security@votora.me" in fields["Contact"]
    assert len(fields["Expires"]) == 1


def test_security_txt_has_not_expired(client):
    fields = _fields(client.get("/.well-known/security.txt"))
    expires = datetime.strptime(fields["Expires"][0], "%Y-%m-%dT%H:%M:%SZ").replace(
        tzinfo=timezone.utc
    )

    assert expires > datetime.now(timezone.utc), (
        "security.txt has expired: update Expires in SECURITY_TXT_LINES "
        "(app/routes/public.py)"
    )
