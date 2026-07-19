"""Non-secret user profile context for chat fallback prompts."""

from __future__ import annotations

import os


def user_context_prompt() -> str:
    values = _profile_values()
    if not values:
        return ""

    lines = ["Configured user context:"]
    for label, value in values:
        lines.append(f"- {label}: {value}")

    lines.extend(
        [
            "",
            "Use this context before responding about location/profile details.",
            (
                "For location-dependent requests with no explicit location, default "
                "to the configured home/default location."
            ),
            (
                "Only mention or use an exact street address when it is needed for "
                "the task; otherwise prefer city-level context."
            ),
            "Do not invent missing profile details.",
        ]
    )
    return "\n".join(lines)


def _profile_values() -> list[tuple[str, str]]:
    values: list[tuple[str, str]] = []

    _append_env(values, "Name", ["USER_DISPLAY_NAME", "TEXTYOURMAC_USER_NAME"])
    _append_env(values, "Home address", ["USER_HOME_ADDRESS", "USER_ADDRESS"])
    _append_env(values, "Home city", ["USER_HOME_CITY", "USER_CITY"])
    _append_env(values, "Home region", ["USER_HOME_REGION", "USER_REGION"])
    _append_env(values, "Home country", ["USER_HOME_COUNTRY", "USER_COUNTRY"])
    _append_env(values, "Default location", ["USER_DEFAULT_LOCATION"])
    _append_env(
        values,
        "Current location",
        ["USER_CURRENT_LOCATION", "USER_LOCATION", "USER_DEFAULT_ORIGIN"],
    )
    _append_env(
        values,
        "Default transit origin",
        ["USER_TRANSIT_ORIGIN", "USER_DEFAULT_TRANSIT_ORIGIN"],
    )
    _append_env(values, "Timezone", ["USER_TIMEZONE", "GOOGLE_CALENDAR_TIMEZONE"])
    _append_env(values, "Preferences", ["USER_PREFERENCES"])
    _append_env(values, "Food preferences", ["USER_FOOD_PREFERENCES"])
    _append_env(values, "Notion preferences", ["USER_NOTION_PREFERENCES"])

    return values


def _append_env(
    values: list[tuple[str, str]],
    label: str,
    names: list[str],
) -> None:
    for name in names:
        value = os.getenv(name)
        if isinstance(value, str) and value.strip():
            values.append((label, value.strip()))
            return
