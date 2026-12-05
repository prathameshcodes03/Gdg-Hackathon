import pytest

from app.services.patient_service import normalized_phone_key


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("+91123456789", "123456789"),      # +91 country code + 9-digit local
        ("91123456789", "123456789"),
        ("123456789", "123456789"),
        ("1 2 3 4 5 6 7 8 9", "123456789"),
        ("+91 12345 6789", "123456789"),
        ("+919876543210", "9876543210"),    # standard Indian mobile
        ("09876543210", "9876543210"),
        ("9000000101", "9000000101"),
    ],
)
def test_phone_normalization_canonicalizes_country_code_and_spacing(raw: str, expected: str) -> None:
    assert normalized_phone_key(raw) == expected
