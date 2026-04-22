import re

import yaml
from yaml.events import AliasEvent, DocumentStartEvent

MAX_YAML_BYTES = 512_000  # 512 KB
MAX_YAML_EVENTS = 2_000
MAX_PACKAGE_SPEC_LENGTH = 120

ALLOWED_TOP_LEVEL_KEYS = {"name", "channels", "dependencies"}

# Environment name: only safe filesystem characters.
_NAME_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9_-]{0,79}$")

_VERSION_PART_RE = r"[a-zA-Z0-9][a-zA-Z0-9_.*+!-]*"
_VERSION_SPEC_RE = (
    rf"(?:==|=|!=|<=|>=|<|>){_VERSION_PART_RE}"
    rf"(?:,(?:==|=|!=|<=|>=|<|>)?{_VERSION_PART_RE})*"
)

# Conda package spec: name optionally followed by version constraints.
_PKG_SPEC_RE = re.compile(
    rf"^[a-zA-Z0-9][a-zA-Z0-9_.-]*(?:{_VERSION_SPEC_RE})?$"
)

# Pip spec: package name, optional extras, optional version constraints.
# Direct URLs, local paths, options, markers and VCS refs are rejected.
_PIP_SPEC_RE = re.compile(
    rf"^[a-zA-Z0-9][a-zA-Z0-9_.-]*"
    rf"(?:\[[a-zA-Z0-9_,.-]+\])?"
    rf"(?:{_VERSION_SPEC_RE})?$"
)

SAFE_CHANNELS = {
    "defaults",
    "conda-forge",
    "bioconda",
    "anaconda",
    "pytorch",
    "nvidia",
    "intel",
    "r",
    "fastai",
    "plotly",
    "esri",
    "rapidsai",
    "menpo",
    "pyviz",
    "bokeh",
}

_DANGEROUS_PIP_RE = re.compile(
    r"^(git\+|hg\+|svn\+|bzr\+|https?://|ftp://|file://|-)",
    re.IGNORECASE,
)


class YAMLValidationError(ValueError):
    pass


def validate_and_parse(yaml_content: str) -> dict:
    """
    Parse and validate a conda environment.yml.
    Returns a cleaned dict or raises YAMLValidationError.
    """
    if not isinstance(yaml_content, str):
        raise YAMLValidationError("El contenido YAML debe ser texto.")

    if len(yaml_content.encode("utf-8")) > MAX_YAML_BYTES:
        raise YAMLValidationError(
            f"El archivo es demasiado grande (max {MAX_YAML_BYTES // 1024} KB)."
        )

    if "\x00" in yaml_content:
        raise YAMLValidationError("El YAML contiene caracteres de control no permitidos.")

    _preflight_yaml(yaml_content)

    # safe_load never executes Python constructors (blocks !!python/object etc.).
    try:
        data = yaml.safe_load(yaml_content)
    except yaml.YAMLError as exc:
        raise YAMLValidationError(f"YAML invalido: {exc}") from exc

    if not isinstance(data, dict):
        raise YAMLValidationError("El archivo debe ser un mapa YAML (clave: valor).")

    _check_depth(data, max_depth=5)
    _validate_top_level_keys(data)

    cleaned = {}

    name = _validate_name(data)
    if name is not None:
        cleaned["name"] = name

    channels = _validate_channels(data)
    if channels is not None:
        cleaned["channels"] = channels

    dependencies = _validate_dependencies(data)
    if dependencies is not None:
        cleaned["dependencies"] = dependencies

    return cleaned


def _preflight_yaml(yaml_content: str):
    document_count = 0
    event_count = 0

    try:
        for event in yaml.parse(yaml_content, Loader=yaml.SafeLoader):
            event_count += 1
            if event_count > MAX_YAML_EVENTS:
                raise YAMLValidationError("El YAML contiene demasiados elementos.")
            if isinstance(event, AliasEvent) or getattr(event, "anchor", None):
                raise YAMLValidationError(
                    "No se permiten anchors ni aliases en el YAML importado."
                )
            if isinstance(event, DocumentStartEvent):
                document_count += 1
                if document_count > 1:
                    raise YAMLValidationError("Solo se permite un documento YAML.")
    except YAMLValidationError:
        raise
    except yaml.YAMLError as exc:
        raise YAMLValidationError(f"YAML invalido: {exc}") from exc


def _check_depth(obj, max_depth: int, current: int = 0):
    if current > max_depth:
        raise YAMLValidationError("El YAML tiene demasiados niveles de anidamiento.")
    if isinstance(obj, dict):
        for value in obj.values():
            _check_depth(value, max_depth, current + 1)
    elif isinstance(obj, list):
        for item in obj:
            _check_depth(item, max_depth, current + 1)


def _validate_top_level_keys(data: dict):
    for key in data:
        if not isinstance(key, str):
            raise YAMLValidationError(f"Clave YAML invalida: {key!r}")
        if key not in ALLOWED_TOP_LEVEL_KEYS:
            raise YAMLValidationError(
                f"Clave no permitida en el YAML: '{key}'. "
                "Solo se permiten 'name', 'channels' y 'dependencies'."
            )


def _validate_name(data: dict):
    name = data.get("name")
    if name is None:
        return None
    if not isinstance(name, str):
        raise YAMLValidationError("El campo 'name' debe ser texto.")

    name = name.strip()
    if not _NAME_RE.match(name):
        raise YAMLValidationError(
            f"Nombre de entorno invalido: '{name}'. "
            "Solo se permiten letras, numeros, guiones y guiones bajos."
        )
    return name


def _validate_channels(data: dict):
    channels = data.get("channels")
    if channels is None:
        return None
    if not isinstance(channels, list):
        raise YAMLValidationError("'channels' debe ser una lista.")

    cleaned = []
    for channel in channels:
        if not isinstance(channel, str):
            raise YAMLValidationError(f"Canal invalido: {channel!r}")
        if channel != channel.strip():
            raise YAMLValidationError(f"Canal invalido: {channel!r}")

        channel_lower = channel.lower()
        if channel_lower not in SAFE_CHANNELS:
            raise YAMLValidationError(
                f"Canal no permitido: '{channel}'. "
                f"Canales permitidos: {', '.join(sorted(SAFE_CHANNELS))}."
            )
        cleaned.append(channel_lower)
    return cleaned


def _validate_dependencies(data: dict):
    deps = data.get("dependencies")
    if deps is None:
        return None
    if not isinstance(deps, list):
        raise YAMLValidationError("'dependencies' debe ser una lista.")
    if not deps:
        raise YAMLValidationError("'dependencies' no puede estar vacia.")

    cleaned = []
    for item in deps:
        if isinstance(item, str):
            cleaned.append(_validate_conda_pkg(item))
        elif isinstance(item, dict):
            if any(not isinstance(key, str) for key in item.keys()):
                raise YAMLValidationError("Las claves en dependencies deben ser texto.")

            unexpected_keys = set(item.keys()) - {"pip"}
            if unexpected_keys:
                raise YAMLValidationError(
                    f"Clave inesperada en dependencies: {unexpected_keys}. "
                    "Solo se permite 'pip'."
                )

            pip_list = item.get("pip", [])
            if not isinstance(pip_list, list):
                raise YAMLValidationError("'pip' debe ser una lista.")
            if not pip_list:
                raise YAMLValidationError("'pip' no puede estar vacia.")

            cleaned_pip = []
            for pkg in pip_list:
                if not isinstance(pkg, str):
                    raise YAMLValidationError(f"Dependencia pip invalida: {pkg!r}")
                cleaned_pip.append(_validate_pip_pkg(pkg))
            cleaned.append({"pip": cleaned_pip})
        else:
            raise YAMLValidationError(f"Elemento inesperado en dependencies: {item!r}")
    return cleaned


def _validate_conda_pkg(spec: str):
    spec = spec.strip()
    if not spec:
        raise YAMLValidationError("Especificacion de paquete vacia.")
    if len(spec) > MAX_PACKAGE_SPEC_LENGTH:
        raise YAMLValidationError("Especificacion de paquete demasiado larga.")
    if not _PKG_SPEC_RE.match(spec):
        raise YAMLValidationError(
            f"Especificacion de paquete conda invalida: '{spec}'. "
            "Solo se permiten nombres de paquete y operadores de version."
        )
    return spec


def _validate_pip_pkg(spec: str):
    spec = spec.strip()
    if not spec:
        raise YAMLValidationError("Especificacion de paquete pip vacia.")
    if len(spec) > MAX_PACKAGE_SPEC_LENGTH:
        raise YAMLValidationError("Especificacion de paquete pip demasiado larga.")
    if _DANGEROUS_PIP_RE.match(spec):
        raise YAMLValidationError(
            f"Dependencia pip no permitida: '{spec}'. "
            "No se permiten URLs, VCS, rutas locales ni opciones de pip."
        )
    if not _PIP_SPEC_RE.match(spec):
        raise YAMLValidationError(f"Especificacion de paquete pip invalida: '{spec}'.")
    return spec
