"""Reads what a telephone number itself says. Works offline: nobody is asked about it."""

from __future__ import annotations

import phonenumbers
from phonenumbers import PhoneNumberFormat, PhoneNumberType, carrier, geocoder, timezone

from .i18n import language, t

_TYPES = {PhoneNumberType.MOBILE: "mobile", PhoneNumberType.FIXED_LINE: "landline",
          PhoneNumberType.FIXED_LINE_OR_MOBILE: "landline or mobile", PhoneNumberType.VOIP: "internet telephony",
          PhoneNumberType.TOLL_FREE: "free of charge", PhoneNumberType.PREMIUM_RATE: "premium rate",
          PhoneNumberType.SHARED_COST: "shared cost", PhoneNumberType.PERSONAL_NUMBER: "personal number",
          PhoneNumberType.PAGER: "pager", PhoneNumberType.UAN: "company number",
          PhoneNumberType.VOICEMAIL: "voicemail"}


def read_number(text: str, country: str = "") -> dict:
    """{"valid", "forms", "facts"}. Raises ValueError if it is no telephone number."""
    text = text.strip()
    if text.startswith("00"):
        text = "+" + text[2:]
    try:
        number = phonenumbers.parse(text, country.strip().upper() or None)
    except phonenumbers.NumberParseException as exc:
        if exc.error_type == phonenumbers.NumberParseException.INVALID_COUNTRY_CODE:
            raise ValueError(t("Write the number with its country code, such as +966, or give the "
                               "country")) from exc
        raise ValueError(t("this is no telephone number: {number}", number=text[:60])) from exc

    def form(kind) -> str:
        return phonenumbers.format_number(number, kind)

    lang = language()
    place = geocoder.description_for_number(number, lang)
    land = geocoder.country_name_for_number(number, lang) or phonenumbers.region_code_for_number(number) or ""
    zones = [z for z in timezone.time_zones_for_number(number) if z != timezone.UNKNOWN_TIMEZONE]
    facts = {"country": land, "area": place if place != land else "",
             "type": t(_TYPES.get(phonenumbers.number_type(number), "unknown")),
             # Numbers can be taken along to another company, so this is the first one only.
             "first carrier": carrier.name_for_number(number, lang) or carrier.name_for_number(number, "en"),
             "time zone": ", ".join(zones[:3]) + (" …" if len(zones) > 3 else "")}
    return {"valid": phonenumbers.is_valid_number(number),
            "forms": list(dict.fromkeys([form(PhoneNumberFormat.E164), form(PhoneNumberFormat.INTERNATIONAL),
                                         form(PhoneNumberFormat.NATIONAL)])),
            "facts": {k: v for k, v in facts.items() if v}}
