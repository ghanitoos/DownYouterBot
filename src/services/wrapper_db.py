"""Database wrapper reusing `javidnaman_bot`'s database and CRUD helpers.

Exposes async helper functions used by downyouter bot handlers.
"""
from pathlib import Path
import sys
import importlib.util
import types

JAVID_PATH = Path('/home/salman/javidnaman_bot')
javid_src = str(JAVID_PATH / 'src')

# Temporarily override the top-level 'src' package to point to javidnaman_bot/src
backup_src = sys.modules.get('src')
backup_submods = {k: v for k, v in sys.modules.items() if k.startswith('src.')}
temp_src = types.ModuleType('src')
temp_src.__path__ = [javid_src]
sys.modules['src'] = temp_src

try:
    # Import the database helpers from the other repo's package
    from src.database.database import get_db
    from src.database import crud
except Exception as e:
    raise ImportError("Failed to import database wrappers from javidnaman_bot") from e
finally:
    # Remove any src.* modules that were created during the import and restore
    # the original 'src' package if present.
    for k in list(sys.modules.keys()):
        if k.startswith('src.') and k not in backup_submods:
            del sys.modules[k]
    if backup_src is None:
        if 'src' in sys.modules:
            del sys.modules['src']
    else:
        sys.modules['src'] = backup_src

__all__ = [
    "get_db",
    "crud",
]
