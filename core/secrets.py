"""API keys in the OS keychain (Windows Credential Manager / macOS Keychain).

Never write keys to config files, logs or tests.
"""

from __future__ import annotations

SERVICE = "LiveSubtitleOverlay"


def get_key(engine: str) -> str | None:
    import keyring

    try:
        return keyring.get_password(SERVICE, engine)
    except Exception:
        return None


def set_key(engine: str, value: str) -> None:
    import keyring

    keyring.set_password(SERVICE, engine, value)


def delete_key(engine: str) -> None:
    import keyring

    try:
        keyring.delete_password(SERVICE, engine)
    except Exception:
        pass


def has_key(engine: str) -> bool:
    return bool(get_key(engine))
