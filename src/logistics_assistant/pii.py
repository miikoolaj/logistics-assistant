"""Maskowanie danych osobowych w wynikach narzędzi, zanim trafią do zewnętrznego API."""

from __future__ import annotations

import re
from typing import Any

PII_FIELDS = {"driver_name", "driver_phone", "contact_person", "contact_phone", "contact_email"}

_EMAIL = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")
# Telefon: z prefiksem kraju (+48 601 234 567) albo 3×3 cyfry z separatorami (601-234-567).
_PHONE = re.compile(r"(?:\+\d{2,3}[ -]?)\d{3}[ -]?\d{3}[ -]?\d{3}\b|\b\d{3}[ -]\d{3}[ -]\d{3}\b")
_PESEL = re.compile(r"\b\d{11}\b")


def mask_name(name: str) -> str:
    """'Tomasz Wiśniewski' → 'T. W.' (inicjały wystarczą do rozróżnienia osób w rozmowie)."""
    return " ".join(f"{part[0]}." for part in name.split() if part)


def mask_phone(phone: str) -> str:
    """'+48 601 234 567' → '+48 *** *** 567' (ostatnie cyfry pomagają potwierdzić numer)."""
    digits = re.sub(r"\D", "", phone)
    prefix = "+" + digits[:2] + " " if phone.strip().startswith("+") else ""
    return f"{prefix}*** *** {digits[-3:]}"


def mask_email(email: str) -> str:
    """'jan.nowak@example.com' → 'j***@example.com'."""
    local, _, domain = email.partition("@")
    return f"{local[:1]}***@{domain}"


def mask_text(text: str) -> str:
    """Maskuje dane osobowe wykryte wzorcami w dowolnym tekście."""
    text = _EMAIL.sub(lambda m: mask_email(m.group()), text)
    text = _PHONE.sub(lambda m: mask_phone(m.group()), text)
    return _PESEL.sub("***********", text)


def mask_pii(value: Any, field: str | None = None) -> Any:
    """Rekurencyjnie maskuje dane osobowe w słownikach, listach i napisach."""
    if isinstance(value, dict):
        return {k: mask_pii(v, k) for k, v in value.items()}
    if isinstance(value, list):
        return [mask_pii(v, field) for v in value]
    if isinstance(value, str):
        if field in PII_FIELDS:
            if "phone" in field:
                return mask_phone(value)
            if "email" in field:
                return mask_email(value)
            return mask_name(value)
        return mask_text(value)
    return value
