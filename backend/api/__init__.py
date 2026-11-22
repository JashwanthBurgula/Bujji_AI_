"""api package -- bridges backend/api and root api/ directory."""
import pathlib

_root_api = pathlib.Path(__file__).resolve().parent.parent.parent / "api"
if _root_api.exists() and str(_root_api) not in __path__:
    __path__.append(str(_root_api))
