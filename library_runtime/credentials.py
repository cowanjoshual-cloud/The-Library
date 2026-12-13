"""Read only the named provider credential. Never pass a dotenv file to a shell."""
import os
from pathlib import Path


def secret(name):
    if os.getenv(name):
        return os.environ[name]
    path = Path(os.getenv("LIBRARY_PROVIDER_ENV", "~/.config/the-library/providers.env")).expanduser()
    try:
        for line in path.read_text().splitlines():
            key, _, value = line.partition("=")
            if key.strip() == name:
                return value.strip().strip('"').strip("'")
    except OSError:
        pass
    return ""
