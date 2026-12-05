from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import Any

from app.core.i18n import register_messages, t

KEY_REQUIRED = "validation.required"
KEY_NOT_ALLOWED = "validation.not_allowed"
KEY_TEXT = "validation.text"
KEY_TEXT_TOO_SHORT = "validation.text_too_short"
KEY_TEXT_TOO_LONG = "validation.text_too_long"
KEY_PATTERN = "validation.pattern"
KEY_INTEGER = "validation.integer"
KEY_NUMBER = "validation.number"
KEY_BOOLEAN = "validation.boolean"
KEY_GREATER_THAN = "validation.greater_than"
KEY_GREATER_THAN_EQUAL = "validation.greater_than_equal"
KEY_LESS_THAN = "validation.less_than"
KEY_LESS_THAN_EQUAL = "validation.less_than_equal"
KEY_MULTIPLE_OF = "validation.multiple_of"
KEY_TOO_FEW_ITEMS = "validation.too_few_items"
KEY_TOO_MANY_ITEMS = "validation.too_many_items"
KEY_CHOICE = "validation.choice"
KEY_DATE = "validation.date"
KEY_DATETIME = "validation.datetime"
KEY_TIME = "validation.time"
KEY_URL = "validation.url"
KEY_EMAIL = "validation.email"
KEY_JSON = "validation.json"
KEY_TYPE = "validation.type"
KEY_INVALID = "validation.invalid"

TYPE_STRING_TOO_SHORT = "string_too_short"
TYPE_VALUE_ERROR = "value_error"
EMAIL_HINT = "email address"

VALIDATION_MESSAGES: dict[str, dict[str, str]] = {
    KEY_REQUIRED: {"en": "This field is required.", "id": "Kolom ini wajib diisi."},
    KEY_NOT_ALLOWED: {"en": "This field is not allowed.", "id": "Kolom ini tidak diizinkan."},
    KEY_TEXT: {"en": "Enter text.", "id": "Masukkan teks."},
    KEY_TEXT_TOO_SHORT: {"en": "Enter at least {min_length} characters.", "id": "Isi minimal {min_length} karakter."},
    KEY_TEXT_TOO_LONG: {"en": "Enter at most {max_length} characters.", "id": "Isi maksimal {max_length} karakter."},
    KEY_PATTERN: {"en": "The format is not valid.", "id": "Formatnya tidak valid."},
    KEY_INTEGER: {"en": "Enter a whole number.", "id": "Masukkan bilangan bulat."},
    KEY_NUMBER: {"en": "Enter a number.", "id": "Masukkan angka."},
    KEY_BOOLEAN: {"en": "Choose yes or no.", "id": "Pilih ya atau tidak."},
    KEY_GREATER_THAN: {"en": "Enter a value greater than {gt}.", "id": "Masukkan nilai lebih besar dari {gt}."},
    KEY_GREATER_THAN_EQUAL: {"en": "Enter a value of at least {ge}.", "id": "Masukkan nilai minimal {ge}."},
    KEY_LESS_THAN: {"en": "Enter a value less than {lt}.", "id": "Masukkan nilai kurang dari {lt}."},
    KEY_LESS_THAN_EQUAL: {"en": "Enter a value of at most {le}.", "id": "Masukkan nilai maksimal {le}."},
    KEY_MULTIPLE_OF: {"en": "Enter a multiple of {multiple_of}.", "id": "Masukkan kelipatan {multiple_of}."},
    KEY_TOO_FEW_ITEMS: {"en": "Add at least {min_length} item(s).", "id": "Tambahkan minimal {min_length} item."},
    KEY_TOO_MANY_ITEMS: {"en": "Add at most {max_length} item(s).", "id": "Tambahkan maksimal {max_length} item."},
    KEY_CHOICE: {"en": "Choose one of the allowed options.", "id": "Pilih salah satu opsi yang tersedia."},
    KEY_DATE: {"en": "Enter a valid date.", "id": "Masukkan tanggal yang valid."},
    KEY_DATETIME: {"en": "Enter a valid date and time.", "id": "Masukkan tanggal dan waktu yang valid."},
    KEY_TIME: {"en": "Enter a valid time.", "id": "Masukkan waktu yang valid."},
    KEY_URL: {"en": "Enter a valid URL.", "id": "Masukkan URL yang valid."},
    KEY_EMAIL: {"en": "Enter a valid email address.", "id": "Masukkan alamat email yang valid."},
    KEY_JSON: {"en": "The request body is not valid JSON.", "id": "Isi permintaan bukan JSON yang valid."},
    KEY_TYPE: {"en": "This value has the wrong type.", "id": "Jenis nilai ini tidak sesuai."},
    KEY_INVALID: {"en": "This value is not valid.", "id": "Nilai ini tidak valid."},
}

TYPE_KEYS: dict[str, str] = {
    "missing": KEY_REQUIRED,
    "missing_argument": KEY_REQUIRED,
    "extra_forbidden": KEY_NOT_ALLOWED,
    "string_type": KEY_TEXT,
    TYPE_STRING_TOO_SHORT: KEY_TEXT_TOO_SHORT,
    "string_too_long": KEY_TEXT_TOO_LONG,
    "string_pattern_mismatch": KEY_PATTERN,
    "int_type": KEY_INTEGER,
    "int_parsing": KEY_INTEGER,
    "int_from_float": KEY_INTEGER,
    "float_type": KEY_NUMBER,
    "float_parsing": KEY_NUMBER,
    "finite_number": KEY_NUMBER,
    "decimal_type": KEY_NUMBER,
    "decimal_parsing": KEY_NUMBER,
    "bool_type": KEY_BOOLEAN,
    "bool_parsing": KEY_BOOLEAN,
    "greater_than": KEY_GREATER_THAN,
    "greater_than_equal": KEY_GREATER_THAN_EQUAL,
    "less_than": KEY_LESS_THAN,
    "less_than_equal": KEY_LESS_THAN_EQUAL,
    "multiple_of": KEY_MULTIPLE_OF,
    "too_short": KEY_TOO_FEW_ITEMS,
    "too_long": KEY_TOO_MANY_ITEMS,
    "literal_error": KEY_CHOICE,
    "enum": KEY_CHOICE,
    "date_type": KEY_DATE,
    "date_parsing": KEY_DATE,
    "date_from_datetime_parsing": KEY_DATE,
    "date_from_datetime_inexact": KEY_DATE,
    "datetime_type": KEY_DATETIME,
    "datetime_parsing": KEY_DATETIME,
    "datetime_from_date_parsing": KEY_DATETIME,
    "time_type": KEY_TIME,
    "time_parsing": KEY_TIME,
    "url_type": KEY_URL,
    "url_parsing": KEY_URL,
    "url_scheme": KEY_URL,
    "url_syntax_violation": KEY_URL,
    "json_invalid": KEY_JSON,
    "json_type": KEY_JSON,
    "list_type": KEY_TYPE,
    "dict_type": KEY_TYPE,
    "tuple_type": KEY_TYPE,
    "set_type": KEY_TYPE,
    "model_type": KEY_TYPE,
    "model_attributes_type": KEY_TYPE,
}

register_messages(VALIDATION_MESSAGES)


def validation_key(error: Mapping[str, Any]) -> str:
    error_type = str(error.get("type", ""))
    ctx = error.get("ctx") if isinstance(error.get("ctx"), Mapping) else {}
    if error_type == TYPE_STRING_TOO_SHORT and str(ctx.get("min_length")) == "1":
        return KEY_REQUIRED
    if error_type == TYPE_VALUE_ERROR and EMAIL_HINT in str(error.get("msg", "")):
        return KEY_EMAIL
    return TYPE_KEYS.get(error_type, KEY_INVALID)


def validation_message(error: Mapping[str, Any], locale: str | None) -> str:
    ctx = error.get("ctx") if isinstance(error.get("ctx"), Mapping) else {}
    return t(validation_key(error), locale, **{str(key): value for key, value in ctx.items()})


def localized_details(errors: Iterable[Mapping[str, Any]], locale: str | None) -> list[dict[str, Any]]:
    return [
        {
            "loc": [part if isinstance(part, (int, str)) else str(part) for part in error.get("loc", ())],
            "msg": validation_message(error, locale),
            "type": str(error.get("type", "")),
        }
        for error in errors
    ]


__all__ = ["VALIDATION_MESSAGES", "localized_details", "validation_key", "validation_message"]
