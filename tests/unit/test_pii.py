from logistics_assistant.pii import mask_email, mask_name, mask_phone, mask_pii, mask_text


def test_mask_name_keeps_only_initials() -> None:
    assert mask_name("Tomasz Wiśniewski") == "T. W."


def test_mask_phone_keeps_country_prefix_and_last_digits() -> None:
    assert mask_phone("+48 601 234 567") == "+48 *** *** 567"
    assert mask_phone("601-234-567") == "*** *** 567"


def test_mask_email() -> None:
    assert mask_email("jan.nowak@example.com") == "j***@example.com"


def test_mask_text_detects_patterns_in_free_text() -> None:
    text = "Kontakt: jan.nowak@example.com, tel. +48 601 234 567, PESEL 90010112345."
    masked = mask_text(text)
    assert "jan.nowak" not in masked
    assert "601 234" not in masked
    assert "90010112345" not in masked


def test_mask_text_does_not_touch_business_identifiers() -> None:
    # Numery zamówień, lokacje, SKU i numery przesyłek NIE są danymi osobowymi.
    text = "Zamówienie 4471, lokacja B-03-12-2, SKU AGD-PRL-0007, przesyłka TPL-PL-88412093"
    assert mask_text(text) == text


def test_mask_pii_recursively_by_field_name() -> None:
    data = {
        "order": {"order_number": 4472},
        "shipment": {"driver_name": "Tomasz Wiśniewski", "driver_phone": "+48 601 234 567", "dock_door": "D3"},
        "contacts": [{"contact_email": "a.b@example.com"}],
    }
    masked = mask_pii(data)
    assert masked["shipment"] == {"driver_name": "T. W.", "driver_phone": "+48 *** *** 567", "dock_door": "D3"}
    assert masked["contacts"][0]["contact_email"] == "a***@example.com"
    assert masked["order"]["order_number"] == 4472
