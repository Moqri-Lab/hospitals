from scripts.validate_domains import validate_domains


def test_valid_entry():
    domains = [
        {"ccn": "054122", "domains": "example.org", "source": "manual"}
    ]
    hospitals = [{"ccn": "054122"}]

    errors, warnings = validate_domains(domains, hospitals)

    assert errors == []
    assert warnings == []


def test_duplicate_ccn():
    row = {"ccn": "054122", "domains": "example.org", "source": "manual"}
    domains = [row, row]
    hospitals = [{"ccn": "054122"}]

    errors, warnings = validate_domains(domains, hospitals)

    assert "Duplicate CCN: 054122" in errors


def test_invalid_ccn():
    domains = [
        {"ccn": "123", "domains": "example.org", "source": "manual"}
    ]

    errors, warnings = validate_domains(domains, [])

    assert "Invalid CCN: 123" in errors


def test_missing_domain():
    domains = [
        {"ccn": "054122", "domains": "", "source": "manual"}
    ]

    errors, warnings = validate_domains(domains, [{"ccn": "054122"}])

    assert "Missing domain: 054122" in errors


def test_unmatched_ccn():
    domains = [
        {"ccn": "054122", "domains": "example.org", "source": "manual"}
    ]

    errors, warnings = validate_domains(domains, [])

    assert errors == []
    assert "CCN not in hospital registry: 054122" in warnings


def test_missing_source():
    domains = [
        {"ccn": "054122", "domains": "example.org", "source": ""}
    ]

    errors, warnings = validate_domains(domains, [{"ccn": "054122"}])

    assert "Missing source: 054122" in warnings