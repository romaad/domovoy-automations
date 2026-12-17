from typing import Any, List, Optional, Type


# Populated at import time by register_app(); consumed by domovoy.__main__
REGISTRY: List[dict] = []


def register_app(app_class: Type, app_name: str, config: Any = None) -> None:
    """Register an app class + its config for the runtime to instantiate."""
    REGISTRY.append({"class": app_class, "name": app_name, "config": config})
