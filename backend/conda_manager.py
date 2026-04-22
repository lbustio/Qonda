import json
import os
import platform
import hashlib
import shutil
import subprocess
import sys
import tempfile
import time
import zipfile
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

ENV_CACHE_SECONDS = 10


class ExportCancelled(Exception):
    pass


class ImportCancelled(Exception):
    pass


class XenvValidationError(Exception):
    pass


class CondaManager:
    def __init__(self, cache_file="stats_cache.json"):
        self.logger = None
        self.cache_file = cache_file
        self._envs_cache = None
        self._envs_cache_at = 0
        self._packages_cache = {}
        self._size_cache = {}

    def _log(self, message):
        if self.logger:
            self.logger(message)
        else:
            print(message)

    def list_envs(self, use_cache=True):
        """
        Return discovered Conda environments as dictionaries sorted by name.
        Uses the Conda-compatible CLI first, then scans common env directories.
        """
        now = time.monotonic()
        if use_cache and self._envs_cache and now - self._envs_cache_at < ENV_CACHE_SECONDS:
            return list(self._envs_cache)

        envs_by_path = {}

        for prefix in self._list_env_prefixes_from_cli():
            self._add_env(envs_by_path, prefix, source="cli")

        for prefix in self._list_env_prefixes_from_known_locations():
            self._add_env(envs_by_path, prefix, source="scan")

        envs = sorted(
            envs_by_path.values(),
            key=lambda env: (env["name"].lower() != "base", env["name"].lower(), env["path"].lower()),
        )
        self._envs_cache = list(envs)
        self._envs_cache_at = now
        return envs

    def get_env_details(self, name, env_path=None, include_size=False):
        env = self.resolve_env(name, env_path)
        if not env:
            return None

        path = Path(env["path"])
        packages = self._packages_for_path(path)
        python_package = _find_package(packages, "python")
        python_path = _python_executable(path)
        size_bytes = self._size_for_path(path) if include_size else None

        return {
            "name": env["name"],
            "path": env["path"],
            "source": env["source"],
            "is_base": env["is_base"],
            "python_version": _python_version(path, python_package),
            "python_path": str(python_path) if python_path else "No encontrado",
            "size": _format_bytes(size_bytes) if size_bytes is not None else "Calculando...",
            "size_bytes": size_bytes,
            "size_pending": size_bytes is None,
            "package_count": len(packages),
            "created": _format_timestamp(_created_timestamp(path, packages)),
            "last_used": _format_timestamp(_last_used_timestamp(path)),
            "platform": _platform_summary(packages),
            "channel_summary": _channel_summary(packages),
        }

    def get_env_size(self, name, env_path=None):
        env = self.resolve_env(name, env_path)
        if not env:
            return None

        size_bytes = self._size_for_path(Path(env["path"]))
        return {
            "name": env["name"],
            "path": env["path"],
            "size": _format_bytes(size_bytes),
            "size_bytes": size_bytes,
        }

    def list_packages(self, name, env_path=None):
        env = self.resolve_env(name, env_path)
        if not env:
            return None

        packages = self._packages_for_path(Path(env["path"]))
        return sorted(
            [
                {
                    "name": pkg.get("name", ""),
                    "version": pkg.get("version", ""),
                    "build": pkg.get("build", ""),
                    "build_string": pkg.get("build_string", pkg.get("build", "")),
                    "channel": _package_channel(pkg),
                }
                for pkg in packages
                if pkg.get("name")
            ],
            key=lambda pkg: pkg["name"].lower(),
        )

    def export_env(self, name, env_path=None, progress=None, should_cancel=None):
        _emit_progress(progress, "Resolviendo entorno seleccionado", "step", name)
        env = self.resolve_env(name, env_path)
        if not env:
            return None

        path = Path(env["path"])
        if not _looks_like_conda_env(path):
            return None

        _check_cancelled(should_cancel)
        _emit_progress(progress, "Leyendo metadata de paquetes", "step", "conda-meta/*.json")
        packages = self._packages_for_path(path)
        _emit_progress(progress, "Metadata de paquetes lista", "success", f"{len(packages)} paquetes detectados")
        temp_root = _export_temp_root()
        temp_dir = Path(tempfile.mkdtemp(prefix="qonda-export-", dir=temp_root))
        archive_name = f"{_safe_filename(env['name'])}.xenv"
        env_zip_path = temp_dir / "environment.zip"
        xenv_path = temp_dir / archive_name

        try:
            _check_cancelled(should_cancel)
            _emit_progress(progress, "Comprimiendo snapshot fisico del entorno", "step", str(path))
            zip_stats = _zip_directory(path, env_zip_path, progress=progress, should_cancel=should_cancel)
            _emit_progress(
                progress,
                "Snapshot fisico comprimido",
                "success",
                f"{zip_stats['file_count']} archivos | {_format_bytes(zip_stats['environment_zip_bytes'])}",
            )

            _check_cancelled(should_cancel)
            _emit_progress(progress, "Calculando checksum del payload", "step", "SHA-256 payload/environment.zip")
            env_zip_checksum = _sha256_file(env_zip_path)
            _emit_progress(progress, "Checksum del payload listo", "success", env_zip_checksum)

            _check_cancelled(should_cancel)
            _emit_progress(progress, "Generando manifest robusto", "step", "restore_policy + rebuild + audit + payload")
            manifest = _export_manifest(env, packages, zip_stats, env_zip_checksum)
            manifest_path = temp_dir / "manifest.json"
            with manifest_path.open("w", encoding="utf-8") as file:
                json.dump(manifest, file, indent=2, sort_keys=True)
            _emit_progress(progress, "Manifest generado", "success", "manifest.json")

            _check_cancelled(should_cancel)
            _emit_progress(progress, "Armando contenedor .xenv", "step", archive_name)
            with zipfile.ZipFile(xenv_path, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as archive:
                archive.write(manifest_path, "manifest.json")
                payload_info = zipfile.ZipInfo("payload/environment.zip")
                payload_info.compress_type = zipfile.ZIP_STORED
                payload_info.file_size = env_zip_path.stat().st_size
                with env_zip_path.open("rb") as payload:
                    archive.writestr(payload_info, payload.read())

            _check_cancelled(should_cancel)
            _emit_progress(progress, "Calculando checksum final del .xenv", "step", "SHA-256 contenedor")
            xenv_size_bytes = xenv_path.stat().st_size
            xenv_sha256 = _sha256_file(xenv_path)
            _emit_progress(progress, "Contenedor .xenv listo", "success", f"{_format_bytes(xenv_size_bytes)} | {xenv_sha256}")
            return {
                "path": str(xenv_path),
                "temp_dir": str(temp_dir),
                "filename": archive_name,
                "manifest": manifest,
                "xenv_size_bytes": xenv_size_bytes,
                "xenv_sha256": xenv_sha256,
            }
        except Exception:
            shutil.rmtree(temp_dir, ignore_errors=True)
            raise

    def import_xenv(self, xenv_path, collision_policy="rename", progress=None, should_cancel=None):
        _emit_progress(progress, "Abriendo contenedor .xenv", "step", str(xenv_path))
        xenv_path = Path(xenv_path)
        if not xenv_path.is_file():
            raise XenvValidationError("El archivo .xenv no existe")

        temp_root = _export_temp_root()
        work_dir = Path(tempfile.mkdtemp(prefix="qonda-import-", dir=temp_root))
        payload_zip_path = work_dir / "environment.zip"
        manifest_path = work_dir / "manifest.json"

        try:
            _check_import_cancelled(should_cancel)
            manifest = _extract_and_validate_xenv(xenv_path, manifest_path, payload_zip_path, progress)
            source_name = _manifest_env_name(manifest)
            target_name = self._resolve_import_name(source_name, collision_policy)
            if target_name != source_name:
                _emit_progress(progress, "Colision de nombre detectada", "warning", f"{source_name} -> {target_name}")
            else:
                _emit_progress(progress, "Nombre disponible para importacion", "success", target_name)

            strategy = _choose_import_strategy(manifest)
            _emit_progress(progress, "Estrategia de importacion seleccionada", "step", strategy)

            if strategy == "payload":
                result = self._restore_xenv_payload(manifest, payload_zip_path, target_name, progress, should_cancel)
            else:
                result = self._rebuild_xenv_from_yaml(manifest, target_name, work_dir, progress, should_cancel)

            self._invalidate_caches()
            result.update({
                "source_name": source_name,
                "target_name": target_name,
                "strategy": strategy,
                "manifest": manifest,
            })
            _emit_progress(progress, "Importacion .xenv completada", "success", f"{target_name} | {strategy}")
            return result
        finally:
            shutil.rmtree(work_dir, ignore_errors=True)

    def install_packages(self, env_name, packages, channels=None, progress=None, should_cancel=None):
        """
        Install packages into an existing Conda environment.
        """
        executable = self._find_conda_executable()
        if not executable:
            raise OSError("No se encontro conda/mamba/micromamba para instalar paquetes")

        _emit_progress(progress, "Iniciando instalacion de paquetes", "step", f"{env_name}: {', '.join(packages)}")
        
        cmd = [executable, "install", "-n", env_name, "-y"]
        if channels:
            for c in channels:
                cmd.extend(["-c", c])
        cmd.extend(packages)

        _emit_progress(progress, "Ejecutando conda install", "step", " ".join(cmd))
        
        try:
            process = subprocess.Popen(
                cmd,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                encoding='utf-8',
                errors='replace',
                text=True,
                bufsize=1,
                universal_newlines=True,
                shell=False
            )

            for line in process.stdout:
                if line.strip():
                    _emit_progress(progress, line.strip(), "info")
                if _import_cancel_requested(should_cancel):
                    process.terminate()
                    raise ImportCancelled("Instalacion cancelada por el usuario")

            process.wait(timeout=60 * 30)
            if process.returncode != 0:
                raise OSError(f"Conda termino con codigo {process.returncode}")

            _emit_progress(progress, "Paquetes instalados con exito", "success", env_name)
            self._invalidate_caches()
            return True
        except Exception as exc:
            raise exc

    def search_packages(self, query):
        """
        Search for packages in online channels using conda search.
        """
        executable = self._find_conda_executable()
        if not executable:
            raise OSError("No se encontro conda/mamba para buscar paquetes")

        # Limitamos la búsqueda a los primeros caracteres para evitar lentitud
        if len(query) < 2:
            return {}

        cmd = [executable, "search", query, "--json"]
        
        try:
            result = subprocess.run(cmd, capture_output=True, text=True, shell=False)
            if result.returncode != 0:
                # Si no encuentra nada, conda search a veces devuelve error 1
                return {}
            
            return json.loads(result.stdout)
        except Exception:
            return {}

    def create_env(self, name, python_version="3.9", packages=None, progress=None, should_cancel=None):
        """
        Create a new Conda environment.
        """
        executable = self._find_conda_executable()
        if not executable:
            raise OSError("No se encontro conda/mamba/micromamba para crear el entorno")

        _emit_progress(progress, "Iniciando creacion de entorno", "step", f"{name} (Python {python_version})")
        
        cmd = [executable, "create", "-n", name, f"python={python_version}", "-y"]
        if packages:
            cmd.extend(packages)

        _emit_progress(progress, "Ejecutando comando Conda", "step", " ".join(cmd))
        _check_import_cancelled(should_cancel)

        try:
            process = subprocess.Popen(
                cmd,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                encoding='utf-8',
                errors='replace',
                text=True,
                bufsize=1,
                universal_newlines=True,
                shell=False
            )

            for line in process.stdout:
                if line.strip():
                    _emit_progress(progress, line.strip(), "info")
                if _import_cancel_requested(should_cancel):
                    process.terminate()
                    raise ImportCancelled("Creacion cancelada por el usuario")

            process.wait(timeout=60 * 30) # 30 min max

            if process.returncode != 0:
                raise OSError(f"Conda termino con codigo {process.returncode}")

            _emit_progress(progress, "Entorno creado exitosamente", "success", name)
            self._invalidate_caches()
            return True

        except subprocess.TimeoutExpired:
            process.kill()
            raise OSError("La creacion del entorno tomo demasiado tiempo")
        except Exception as exc:
            raise exc

    def clone_env(self, old_name, new_name, progress=None, should_cancel=None):
        """
        Clone an existing Conda environment.
        """
        executable = self._find_conda_executable()
        if not executable:
            raise OSError("No se encontro conda/mamba/micromamba para clonar el entorno")

        _emit_progress(progress, "Iniciando clonacion de entorno", "step", f"{old_name} -> {new_name}")
        
        cmd = [executable, "create", "-n", new_name, "--clone", old_name, "-y"]
        _check_import_cancelled(should_cancel)
        
        try:
            process = subprocess.Popen(
                cmd,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                encoding='utf-8',
                errors='replace',
                text=True,
                bufsize=1,
                universal_newlines=True,
                shell=False
            )

            for line in process.stdout:
                if line.strip():
                    _emit_progress(progress, line.strip(), "info")
                if _import_cancel_requested(should_cancel):
                    process.terminate()
                    raise ImportCancelled("Clonacion cancelada por el usuario")

            process.wait(timeout=60 * 30)
            if process.returncode != 0:
                raise OSError(f"Fallo la clonacion (codigo {process.returncode})")

            _emit_progress(progress, "Clonacion completada con exito", "success", new_name)
            self._invalidate_caches()
            return True
        except Exception as exc:
            raise exc

    def rename_env(self, old_name, new_name, progress=None, should_cancel=None):
        """
        Rename a Conda environment by cloning and deleting.
        """
        _emit_progress(progress, "Iniciando renombrado de entorno", "step", f"{old_name} -> {new_name}")
        _emit_progress(progress, "Paso 1: Clonando entorno", "step", "Esto preservara todos los paquetes")
        
        try:
            self.clone_env(old_name, new_name, progress=progress, should_cancel=should_cancel)
            
            # 2. Delete old
            _emit_progress(progress, "Paso 2: Eliminando entorno original", "step", old_name)
            self.delete_env(old_name)
            _emit_progress(progress, "Entorno original eliminado", "success", old_name)
            
            _emit_progress(progress, "Renombrado finalizado con exito", "success", new_name)
            return True

        except Exception as exc:
            raise exc

    def create_env_from_yaml(self, yaml_content, name=None, progress=None, should_cancel=None):
        """
        Create a new environment from a YAML string.
        """
        temp_root = _export_temp_root()
        work_dir = Path(tempfile.mkdtemp(prefix="qonda-yaml-", dir=temp_root))
        yml_path = work_dir / "environment.yml"
        
        try:
            # We assume yaml_content is already validated or we validate here
            # For simplicity, we just write it.
            # If name is provided, we override the name in YAML
            import yaml
            data = yaml.safe_load(yaml_content)
            if name:
                data["name"] = name
            
            yml_path.write_text(_dump_environment_yml(data), encoding="utf-8")
            
            result = self._rebuild_xenv_from_yaml(
                {"rebuild": {"environment_yml": data}}, 
                data["name"], 
                work_dir, 
                progress=progress, 
                should_cancel=should_cancel
            )
            return result
        finally:
            shutil.rmtree(work_dir, ignore_errors=True)

    def remove_package(self, env_name, package_name):
        """
        Remove a package from a Conda environment.
        """
        executable = self._find_conda_executable()
        if not executable:
            raise OSError("No se encontro conda/mamba/micromamba para eliminar el paquete")

        try:
            result = subprocess.run(
                [executable, "remove", "-n", env_name, package_name, "-y"],
                capture_output=True,
                encoding='utf-8',
                errors='replace',
                text=True,
                timeout=60 * 5,
                check=False,
                shell=False
            )
            if result.returncode != 0:
                raise OSError(result.stderr.strip() or f"Conda termino con codigo {result.returncode}")
            
            self._invalidate_caches()
            return True
        except Exception as exc:
            raise exc

    def delete_env(self, name, env_path=None):
        """
        Delete a Conda environment.
        Returns True if deleted successfully, None if environment not found.
        """
        self._log(f"\n[delete_env] Iniciando eliminación del env: {name}")
        
        env = self.resolve_env(name, env_path)
        if not env:
            self._log(f"[delete_env] ✗ Environment no encontrado: {name}")
            return None

        self._log(f"[delete_env] Ambiente encontrado: {env['name']} en {env['path']}")
        
        # Prevent deletion of base environment
        if env["is_base"]:
            self._log(f"[delete_env] ✗ Intento de eliminar environment base")
            raise ValueError("No se puede eliminar el entorno base")

        # Use conda to remove the environment
        self._log(f"[delete_env] Buscando conda ejecutable...")
        executable = self._find_conda_executable()
        if not executable:
            self._log(f"[delete_env] ✗ No se encontró conda ejecutable")
            raise OSError("No se encontró conda/mamba/micromamba para eliminar el entorno")

        self._log(f"[delete_env] Usando: {executable}")
        self._log(f"[delete_env] Ejecutando: {executable} env remove -n {env['name']} -y")
        
        try:
            result = subprocess.run(
                [executable, "env", "remove", "-n", env["name"], "-y"],
                capture_output=True,
                encoding='utf-8',
                errors='replace',
                text=True,
                timeout=60 * 5,
                check=False,
                shell=False,
            )
        except (OSError, subprocess.SubprocessError) as exc:
            self._log(f"[delete_env] ✗ Error ejecutando subprocess: {exc}")
            raise OSError(f"No se pudo ejecutar Conda: {exc}")

        self._log(f"[delete_env] Comando completado con returncode: {result.returncode}")
        
        if result.returncode != 0:
            stderr_msg = result.stderr.strip() if result.stderr else "Error desconocido"
            stdout_msg = result.stdout.strip() if result.stdout else ""
            self._log(f"[delete_env] ✗ Comando falló")
            self._log(f"  stderr: {stderr_msg}")
            self._log(f"  stdout: {stdout_msg}")
            raise OSError(f"Conda termino con codigo {result.returncode}: {stderr_msg}")

        self._log(f"[delete_env] ✓ Environment eliminado exitosamente: {name}")
        
        # Invalidate caches after successful deletion
        self._invalidate_caches()
        self._log(f"[delete_env] ✓ Cachés invalidados")
        return True

    def _resolve_import_name(self, requested_name, collision_policy):
        safe_name = _safe_env_name(requested_name)
        existing = {env["name"].lower() for env in self.list_envs(use_cache=False)}
        if safe_name.lower() not in existing:
            return safe_name
        if collision_policy != "rename":
            raise XenvValidationError(f"Ya existe un entorno llamado {safe_name}")

        base = f"{safe_name}-imported"
        candidate = base
        counter = 2
        while candidate.lower() in existing:
            candidate = f"{base}-{counter}"
            counter += 1
        return candidate

    def _restore_xenv_payload(self, manifest, payload_zip_path, target_name, progress=None, should_cancel=None):
        envs_dir = self._default_envs_dir()
        target_path = (envs_dir / target_name).resolve()
        if envs_dir.resolve() not in target_path.parents:
            raise XenvValidationError("Ruta destino fuera del directorio de entornos")
        if target_path.exists():
            raise XenvValidationError(f"La ruta destino ya existe: {target_path}")

        _emit_progress(progress, "Restaurando snapshot fisico", "step", str(target_path))
        target_path.mkdir(parents=True, exist_ok=False)
        try:
            stats = _extract_zip_safely(payload_zip_path, target_path, progress, should_cancel)
        except Exception:
            shutil.rmtree(target_path, ignore_errors=True)
            raise

        if not _looks_like_conda_env(target_path):
            shutil.rmtree(target_path, ignore_errors=True)
            raise XenvValidationError("El payload restaurado no parece un entorno Conda valido")

        _emit_progress(progress, "Snapshot fisico restaurado", "success", f"{stats['file_count']} archivos")
        return {"path": str(target_path), "file_count": stats["file_count"]}

    def _rebuild_xenv_from_yaml(self, manifest, target_name, work_dir, progress=None, should_cancel=None):
        environment_yml = manifest.get("rebuild", {}).get("environment_yml")
        if not isinstance(environment_yml, dict):
            raise XenvValidationError("El manifest no contiene rebuild.environment_yml")

        executable = self._find_conda_executable()
        if not executable:
            raise XenvValidationError("No se encontro conda/mamba/micromamba para reconstruir el entorno")

        yml_path = work_dir / "environment.yml"
        environment_yml = dict(environment_yml)
        environment_yml["name"] = target_name
        yml_path.write_text(_dump_environment_yml(environment_yml), encoding="utf-8")

        _emit_progress(progress, "Reconstruyendo desde environment.yml", "step", f"{executable} env create -f environment.yml")
        _check_import_cancelled(should_cancel)
        try:
            result = subprocess.run(
                [executable, "env", "create", "-f", str(yml_path)],
                capture_output=True,
                encoding='utf-8',
                errors='replace',
                text=True,
                timeout=60 * 60,
                check=False,
                shell=False,
            )
        except (OSError, subprocess.SubprocessError) as exc:
            raise XenvValidationError(f"No se pudo ejecutar Conda: {exc}")

        if result.stdout.strip():
            _emit_progress(progress, "Salida de Conda", "info", _last_lines(result.stdout))
        if result.stderr.strip():
            _emit_progress(progress, "Salida de Conda stderr", "warning", _last_lines(result.stderr))
        if result.returncode != 0:
            raise XenvValidationError(f"Conda termino con codigo {result.returncode}")

        env = self.resolve_env(target_name)
        return {"path": env["path"] if env else "", "file_count": 0}

    def _find_conda_executable(self):
        """
        Robustly find the conda/mamba executable across Windows, Mac, and Linux.
        """
        # 1. Check environment variable first
        env_exe = os.environ.get("CONDA_EXE")
        if env_exe and os.path.exists(env_exe):
            return env_exe

        # 2. Common names in PATH
        for name in ["micromamba", "mamba", "conda"]:
            found = shutil.which(name)
            if found:
                return found

        # 3. Common installation paths for Mac/Linux if not in PATH
        common_paths = [
            Path.home() / "miniconda3" / "bin" / "conda",
            Path.home() / "anaconda3" / "bin" / "conda",
            Path.home() / "micromamba" / "micromamba",
            Path("/opt/anaconda3/bin/conda"),
            Path("/usr/local/bin/conda"),
            Path("/opt/homebrew/bin/micromamba"), # Mac M1/M2
            Path("/opt/homebrew/bin/mamba"),
            Path("/opt/homebrew/bin/conda"),
        ]
        
        # Windows specific common paths
        if os.name == "nt":
            prog_data = os.environ.get("ProgramData", "C:\\ProgramData")
            common_paths.extend([
                Path(prog_data) / "miniconda3" / "Scripts" / "conda.exe",
                Path(prog_data) / "anaconda3" / "Scripts" / "conda.exe",
                Path.home() / "miniconda3" / "Scripts" / "conda.exe",
                Path.home() / "anaconda3" / "Scripts" / "conda.exe",
            ])

        for p in common_paths:
            if p.exists():
                return str(p)

        return None

    def _default_envs_dir(self):
        for env in self.list_envs(use_cache=False):
            if env.get("is_base"):
                envs_dir = Path(env["path"]) / "envs"
                envs_dir.mkdir(parents=True, exist_ok=True)
                return envs_dir

        active_prefix = os.environ.get("CONDA_PREFIX")
        if active_prefix:
            active_path = Path(active_prefix)
            envs_dir = active_path.parent if active_path.parent.name == "envs" else active_path / "envs"
            envs_dir.mkdir(parents=True, exist_ok=True)
            return envs_dir

        envs_dir = Path.home() / ".conda" / "envs"
        envs_dir.mkdir(parents=True, exist_ok=True)
        return envs_dir

    def _invalidate_caches(self):
        self._envs_cache = None
        self._envs_cache_at = 0
        self._packages_cache.clear()
        self._size_cache.clear()

    def _packages_for_path(self, path):
        cache_key = os.path.normcase(str(path))
        signature = _conda_meta_signature(path)
        cached = self._packages_cache.get(cache_key)
        if cached and cached["signature"] == signature:
            return list(cached["packages"])

        packages = _read_conda_packages(path)
        self._packages_cache[cache_key] = {
            "signature": signature,
            "packages": list(packages),
        }
        return packages

    def _size_for_path(self, path):
        cache_key = os.path.normcase(str(path))
        signature = _env_size_signature(path)
        cached = self._size_cache.get(cache_key)
        if cached and cached["signature"] == signature:
            return cached["size_bytes"]

        size_bytes = _directory_size(path)
        self._size_cache[cache_key] = {
            "signature": signature,
            "size_bytes": size_bytes,
        }
        return size_bytes

    def resolve_env(self, name, env_path=None):
        envs = self.list_envs()

        if env_path:
            try:
                requested_path = os.path.normcase(str(Path(env_path).expanduser().resolve()))
            except OSError:
                requested_path = os.path.normcase(str(Path(env_path).expanduser()))

            for env in envs:
                if os.path.normcase(env["path"]) == requested_path:
                    return env
            return None

        name_lower = name.lower()
        for env in envs:
            if env["name"].lower() == name_lower:
                return env
        return None

    def _list_env_prefixes_from_cli(self):
        for executable in self._candidate_conda_executables():
            try:
                result = subprocess.run(
                    [executable, "env", "list", "--json"],
                    capture_output=True,
                    encoding='utf-8',
                errors='replace',
                text=True,
                    timeout=12,
                    check=False,
                    shell=False,
                )
            except (OSError, subprocess.SubprocessError) as exc:
                if not isinstance(exc, FileNotFoundError):
                    self._log(f"No se pudo consultar {executable}: {exc}")
                continue

            if result.returncode != 0:
                stderr = result.stderr.strip()
                if stderr:
                    self._log(f"{executable} no devolvio entornos: {stderr}")
                continue

            try:
                data = json.loads(result.stdout)
            except json.JSONDecodeError as exc:
                self._log(f"{executable} devolvio JSON invalido: {exc}")
                continue

            envs = data.get("envs", [])
            if isinstance(envs, list):
                return [prefix for prefix in envs if isinstance(prefix, str)]

        return []

    def _candidate_conda_executables(self):
        candidates = []

        conda_exe = os.environ.get("CONDA_EXE")
        if conda_exe:
            candidates.append(conda_exe)

        for name in ("conda", "mamba", "micromamba"):
            candidates.append(name)

        return _dedupe_strings(candidates)

    def _list_env_prefixes_from_known_locations(self):
        prefixes = []

        active_prefix = os.environ.get("CONDA_PREFIX")
        if active_prefix:
            prefixes.append(active_prefix)
            active_path = Path(active_prefix)
            if active_path.name != "envs":
                prefixes.append(active_path.parent)

        executable_prefix = _conda_base_from_executable(os.environ.get("CONDA_EXE"))
        if executable_prefix:
            prefixes.append(str(executable_prefix))

        prefixes.extend(self._common_base_prefixes())

        discovered = []
        for base_prefix in _dedupe_paths(prefixes):
            base_path = Path(base_prefix).expanduser()
            if _looks_like_conda_env(base_path):
                discovered.append(str(base_path))

            envs_dir = base_path / "envs"
            if envs_dir.is_dir():
                discovered.extend(_iter_env_dirs(envs_dir))

        user_envs = Path.home() / ".conda" / "envs"
        if user_envs.is_dir():
            discovered.extend(_iter_env_dirs(user_envs))

        return discovered

    def _common_base_prefixes(self):
        home = Path.home()
        names = (
            "miniconda3",
            "anaconda3",
            "miniforge3",
            "mambaforge",
            "micromamba",
        )

        prefixes = [home / name for name in names]

        if platform.system() == "Windows":
            program_data = os.environ.get("ProgramData")
            local_app_data = os.environ.get("LOCALAPPDATA")
            user_profile = Path(os.environ.get("USERPROFILE", str(home)))

            prefixes.extend(user_profile / name for name in names)
            if program_data:
                prefixes.extend(Path(program_data) / name for name in names)
            if local_app_data:
                prefixes.extend(Path(local_app_data) / name for name in names)
        else:
            prefixes.extend(
                [
                    Path("/opt/conda"),
                    Path("/opt/miniconda3"),
                    Path("/opt/anaconda3"),
                    Path("/usr/local/conda"),
                    Path("/usr/local/miniconda3"),
                ]
            )
            if platform.system() == "Darwin":
                prefixes.extend(
                    [
                        Path("/opt/homebrew/Caskroom/miniconda/base"),
                        Path("/opt/homebrew/anaconda3"),
                        Path("/usr/local/Caskroom/miniconda/base"),
                    ]
                )

        executable_home = Path(sys.executable).resolve().parents
        for parent in executable_home:
            if parent.name in {"bin", "Scripts"}:
                prefixes.append(parent.parent)
                break

        return [str(prefix) for prefix in prefixes]

    def _add_env(self, envs_by_path, prefix, source):
        path = Path(prefix).expanduser()
        if not _looks_like_conda_env(path):
            return

        resolved = str(path.resolve())
        key = os.path.normcase(resolved)
        if key in envs_by_path:
            return

        envs_by_path[key] = {
            "name": _env_name_from_path(path),
            "path": resolved,
            "source": source,
            "is_base": _is_base_env(path),
        }


def _iter_env_dirs(envs_dir):
    try:
        children = list(envs_dir.iterdir())
    except OSError:
        return []
    return [str(child) for child in children if child.is_dir() and _looks_like_conda_env(child)]


def _looks_like_conda_env(path):
    try:
        return path.is_dir() and (path / "conda-meta").is_dir()
    except OSError:
        return False


def _is_base_env(path):
    return path.name.lower() not in {"envs"} and (path / "envs").is_dir()


def _env_name_from_path(path):
    if _is_base_env(path):
        return "base"
    return path.name


def _conda_base_from_executable(conda_exe):
    if not conda_exe:
        return None

    path = Path(conda_exe).expanduser()
    parts = path.parts
    if len(parts) >= 3 and parts[-2].lower() in {"bin", "scripts"}:
        return path.parent.parent
    return None


def _dedupe_strings(items):
    seen = set()
    deduped = []
    for item in items:
        if not item:
            continue
        key = item.lower()
        if key not in seen:
            seen.add(key)
            deduped.append(item)
    return deduped


def _dedupe_paths(items):
    seen = set()
    deduped = []
    for item in items:
        if not item:
            continue
        try:
            key = os.path.normcase(str(Path(item).expanduser().resolve()))
        except OSError:
            key = os.path.normcase(str(Path(item).expanduser()))
        if key not in seen:
            seen.add(key)
            deduped.append(item)
    return deduped


def _read_conda_packages(env_path):
    conda_meta = env_path / "conda-meta"
    packages = []

    try:
        package_files = list(conda_meta.glob("*.json"))
    except OSError:
        return packages

    for package_file in package_files:
        if package_file.name == "history":
            continue
        try:
            with package_file.open("r", encoding="utf-8") as file:
                package = json.load(file)
        except (OSError, json.JSONDecodeError, UnicodeDecodeError):
            continue
        if isinstance(package, dict):
            package["_meta_path"] = str(package_file)
            packages.append(package)

    return packages


def _conda_meta_signature(env_path):
    conda_meta = env_path / "conda-meta"
    try:
        package_files = list(conda_meta.glob("*.json"))
    except OSError:
        return (0, 0)

    latest_mtime = 0
    count = 0
    for package_file in package_files:
        try:
            latest_mtime = max(latest_mtime, package_file.stat().st_mtime_ns)
            count += 1
        except OSError:
            continue
    return (count, latest_mtime)


def _env_size_signature(env_path):
    conda_meta = env_path / "conda-meta"
    history = conda_meta / "history"
    try:
        history_mtime = history.stat().st_mtime_ns
    except OSError:
        history_mtime = 0
    return (_conda_meta_signature(env_path), history_mtime)


def _find_package(packages, name):
    name_lower = name.lower()
    for package in packages:
        if str(package.get("name", "")).lower() == name_lower:
            return package
    return None


def _python_executable(env_path):
    candidates = []
    if platform.system() == "Windows":
        candidates.extend([env_path / "python.exe", env_path / "Scripts" / "python.exe"])
    else:
        candidates.append(env_path / "bin" / "python")

    for candidate in candidates:
        if candidate.exists():
            return candidate
    return None


def _python_version(env_path, python_package):
    if python_package and python_package.get("version"):
        return str(python_package["version"])

    python_exe = _python_executable(env_path)
    if not python_exe:
        return "No encontrado"

    try:
        result = subprocess.run(
            [str(python_exe), "--version"],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
            shell=False,
        )
    except (OSError, subprocess.SubprocessError):
        return "No encontrado"

    version = (result.stdout or result.stderr).strip()
    return version.replace("Python ", "") if version else "No encontrado"


def _directory_size(path):
    total = 0
    for root, dirs, files in os.walk(path, topdown=True, onerror=lambda _err: None):
        dirs[:] = [directory for directory in dirs if directory not in {"pkgs", ".git"}]
        for filename in files:
            file_path = os.path.join(root, filename)
            try:
                if not os.path.islink(file_path):
                    total += os.path.getsize(file_path)
            except OSError:
                continue
    return total


def _format_bytes(size):
    value = float(size)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if value < 1024 or unit == "TB":
            if unit == "B":
                return f"{int(value)} {unit}"
            return f"{value:.1f} {unit}"
        value /= 1024
    return f"{value:.1f} TB"


def _created_timestamp(env_path, packages):
    timestamps = []
    for package in packages:
        meta_path = package.get("_meta_path")
        if not meta_path:
            continue
        try:
            timestamps.append(os.path.getmtime(meta_path))
        except OSError:
            continue

    if timestamps:
        return min(timestamps)

    try:
        return os.path.getctime(env_path)
    except OSError:
        return None


def _last_used_timestamp(env_path):
    python_exe = _python_executable(env_path)
    candidates = [env_path / "conda-meta" / "history"]
    if python_exe:
        candidates.append(python_exe)

    timestamps = []
    for candidate in candidates:
        try:
            timestamps.append(os.path.getmtime(candidate))
        except OSError:
            continue

    if timestamps:
        return max(timestamps)

    try:
        return os.path.getmtime(env_path)
    except OSError:
        return None


def _format_timestamp(timestamp):
    if not timestamp:
        return "Desconocido"
    return datetime.fromtimestamp(timestamp).strftime("%Y-%m-%d %H:%M")


def _platform_summary(packages):
    subdirs = sorted({pkg.get("subdir") for pkg in packages if pkg.get("subdir")})
    if subdirs:
        return ", ".join(subdirs[:3])

    machine = platform.machine() or "unknown"
    return f"{platform.system()} {machine}".strip()


def _channel_summary(packages):
    channels = [_package_channel(pkg) for pkg in packages]
    channels = [channel for channel in channels if channel and channel != "desconocido"]
    if not channels:
        return "Desconocido"

    counts = Counter(channels)
    return ", ".join(channel for channel, _count in counts.most_common(3))


def _package_channel(package):
    channel = package.get("channel")
    if isinstance(channel, str) and channel:
        if channel.startswith("http://") or channel.startswith("https://"):
            return _channel_from_url(channel)
        return channel

    url = package.get("url")
    if isinstance(url, str) and url:
        return _channel_from_url(url)

    return "desconocido"


def _channel_from_url(url):
    parts = [part for part in url.rstrip("/").split("/") if part]
    if len(parts) < 3:
        return "desconocido"

    host = parts[1].lower()
    if host == "conda.anaconda.org" and len(parts) >= 3:
        return parts[2]
    if host == "repo.anaconda.com" and "pkgs" in parts:
        pkgs_index = parts.index("pkgs")
        if len(parts) > pkgs_index + 1:
            return parts[pkgs_index + 1]

    filename = parts[-1]
    platform_part = parts[-2] if len(parts) >= 2 else ""
    if filename.endswith((".conda", ".tar.bz2")) and platform_part:
        return parts[-3] if len(parts) >= 3 else "desconocido"
    return parts[-1]


def _safe_filename(value):
    cleaned = "".join(char if char.isalnum() or char in {"-", "_", "."} else "_" for char in value)
    cleaned = cleaned.strip("._")
    return cleaned or "environment"


def _export_temp_root():
    root = Path.cwd() / ".qonda_tmp"
    root.mkdir(parents=True, exist_ok=True)
    return root


def _zip_directory(source_dir, output_path, progress=None, should_cancel=None):
    source_dir = source_dir.resolve()
    file_count = 0
    bytes_seen = 0
    symlink_count = 0
    skipped_errors = 0
    symlinks = []
    last_progress_at = time.monotonic()

    with zipfile.ZipFile(output_path, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as archive:
        for root, dirs, files in os.walk(source_dir, topdown=True, onerror=lambda _err: None):
            _check_cancelled(should_cancel)
            root_path = Path(root)
            kept_dirs = []
            for directory in dirs:
                dir_path = root_path / directory
                if dir_path.is_symlink():
                    symlink_count += _write_symlink_entry(archive, source_dir, dir_path, symlinks)
                    continue
                kept_dirs.append(directory)
            dirs[:] = kept_dirs

            for filename in files:
                file_path = root_path / filename
                try:
                    _check_cancelled(should_cancel)
                    if file_path.is_symlink():
                        symlink_count += _write_symlink_entry(archive, source_dir, file_path, symlinks)
                        continue
                    resolved = file_path.resolve()
                    if source_dir not in resolved.parents and resolved != source_dir:
                        skipped_errors += 1
                        continue
                    archive_name = file_path.relative_to(source_dir).as_posix()
                    bytes_seen += file_path.stat().st_size
                    archive.write(file_path, archive_name)
                    file_count += 1
                    now = time.monotonic()
                    if file_count == 1 or file_count % 250 == 0 or now - last_progress_at >= 4:
                        _emit_progress(
                            progress,
                            "Comprimiendo archivos del entorno",
                            "info",
                            f"{file_count} archivos | {_format_bytes(bytes_seen)} leidos",
                        )
                        last_progress_at = now
                except OSError:
                    skipped_errors += 1

    return {
        "file_count": file_count,
        "bytes_seen": bytes_seen,
        "symlink_count": symlink_count,
        "symlinks": symlinks,
        "skipped_errors": skipped_errors,
        "complete": skipped_errors == 0,
        "environment_zip_bytes": output_path.stat().st_size,
    }


def _write_symlink_entry(archive, source_dir, link_path, symlinks):
    try:
        archive_name = link_path.relative_to(source_dir).as_posix()
        target = os.readlink(link_path)
        info = zipfile.ZipInfo(archive_name)
        info.create_system = 3
        info.external_attr = 0o120777 << 16
        info.compress_type = zipfile.ZIP_DEFLATED
        archive.writestr(info, target)
        symlinks.append({"path": archive_name, "target": target})
        return 1
    except (AttributeError, OSError, ValueError):
        return 0


def _emit_progress(callback, message, level="info", detail=""):
    if callback:
        callback({"message": message, "level": level, "detail": detail})


def _check_cancelled(should_cancel):
    if should_cancel and should_cancel():
        raise ExportCancelled("Exportacion cancelada")


def _check_import_cancelled(should_cancel):
    if should_cancel and should_cancel():
        raise ImportCancelled("Importacion cancelada")


def _extract_and_validate_xenv(xenv_path, manifest_path, payload_zip_path, progress=None):
    with zipfile.ZipFile(xenv_path) as archive:
        names = set(archive.namelist())
        if "manifest.json" not in names:
            raise XenvValidationError("El .xenv no contiene manifest.json")

        manifest_info = archive.getinfo("manifest.json")
        if manifest_info.file_size > 10 * 1024 * 1024:
            raise XenvValidationError("manifest.json es demasiado grande")

        _emit_progress(progress, "Leyendo manifest.json", "step", f"{manifest_info.file_size} bytes")
        with archive.open("manifest.json") as source:
            manifest_bytes = source.read()
        try:
            manifest = json.loads(manifest_bytes.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise XenvValidationError(f"manifest.json invalido: {exc}")

        _validate_xenv_manifest(manifest)
        payload_file = manifest["payload"]["file"]
        if payload_file not in names:
            raise XenvValidationError(f"El payload declarado no existe: {payload_file}")
        if _unsafe_zip_name(payload_file):
            raise XenvValidationError("Ruta de payload insegura")

        _emit_progress(progress, "Extrayendo payload para verificacion", "step", payload_file)
        digest = hashlib.sha256()
        with archive.open(payload_file) as source, payload_zip_path.open("wb") as target:
            for chunk in iter(lambda: source.read(1024 * 1024), b""):
                digest.update(chunk)
                target.write(chunk)

    expected_sha = manifest["payload"]["sha256"]
    actual_sha = digest.hexdigest()
    if actual_sha != expected_sha:
        raise XenvValidationError("Checksum del payload no coincide")
    _emit_progress(progress, "Checksum del payload verificado", "success", actual_sha)

    with zipfile.ZipFile(payload_zip_path) as payload_archive:
        _validate_zip_members(payload_archive)
    _emit_progress(progress, "Estructura interna del payload validada", "success", "Sin rutas peligrosas")
    return manifest


def _validate_xenv_manifest(manifest):
    if not isinstance(manifest, dict):
        raise XenvValidationError("Manifest debe ser un objeto JSON")
    if manifest.get("format") != "qonda-xenv":
        raise XenvValidationError("Formato .xenv no reconocido")
    if manifest.get("format_version") != 1:
        raise XenvValidationError("Version de .xenv no soportada")
    required_sections = ("compatibility", "restore_policy", "environment", "rebuild", "audit", "payload")
    for section in required_sections:
        if not isinstance(manifest.get(section), dict):
            raise XenvValidationError(f"Manifest sin seccion requerida: {section}")

    payload = manifest["payload"]
    if payload.get("kind") != "filesystem_snapshot":
        raise XenvValidationError("Tipo de payload no soportado")
    if not isinstance(payload.get("file"), str) or not payload["file"]:
        raise XenvValidationError("Payload sin ruta de archivo")
    if not _is_sha256(payload.get("sha256")):
        raise XenvValidationError("Checksum SHA-256 del payload invalido")

    name = _manifest_env_name(manifest)
    _safe_env_name(name)

    environment_yml = manifest.get("rebuild", {}).get("environment_yml")
    if not isinstance(environment_yml, dict):
        raise XenvValidationError("Manifest sin rebuild.environment_yml")
    if not isinstance(environment_yml.get("dependencies"), list):
        raise XenvValidationError("environment_yml.dependencies debe ser una lista")


def _manifest_env_name(manifest):
    name = manifest.get("environment", {}).get("name")
    if not isinstance(name, str) or not name.strip():
        raise XenvValidationError("Manifest sin nombre de entorno")
    return name.strip()


def _choose_import_strategy(manifest):
    compatibility = manifest.get("compatibility", {})
    export_os = str(compatibility.get("export_os", ""))
    platforms = compatibility.get("conda_platforms", [])
    local_platform = _local_conda_platform()
    same_os = export_os.lower() == platform.system().lower()
    same_platform = local_platform in platforms if isinstance(platforms, list) else False
    payload_complete = manifest.get("payload", {}).get("complete") is True
    if same_os and same_platform and payload_complete:
        return "payload"
    return "rebuild.environment_yml"


def _local_conda_platform():
    machine = (platform.machine() or "").lower()
    system = platform.system()
    if system == "Windows":
        return "win-64" if machine in {"amd64", "x86_64"} else "win-32"
    if system == "Darwin":
        return "osx-arm64" if machine in {"arm64", "aarch64"} else "osx-64"
    if system == "Linux":
        return "linux-aarch64" if machine in {"arm64", "aarch64"} else "linux-64"
    return f"{system.lower()}-{machine or 'unknown'}"


def _validate_zip_members(archive):
    for member in archive.infolist():
        if _unsafe_zip_name(member.filename):
            raise XenvValidationError(f"Ruta insegura en zip: {member.filename}")


def _extract_zip_safely(zip_path, target_dir, progress=None, should_cancel=None):
    target_dir = target_dir.resolve()
    file_count = 0
    last_progress_at = time.monotonic()
    with zipfile.ZipFile(zip_path) as archive:
        _validate_zip_members(archive)
        for member in archive.infolist():
            _check_import_cancelled(should_cancel)
            if member.is_dir():
                continue
            destination = (target_dir / member.filename).resolve()
            if target_dir not in destination.parents and destination != target_dir:
                raise XenvValidationError(f"Ruta fuera del destino: {member.filename}")
            destination.parent.mkdir(parents=True, exist_ok=True)

            if _zip_member_is_symlink(member) and platform.system() != "Windows":
                target = archive.read(member).decode("utf-8")
                if not destination.exists():
                    os.symlink(target, destination)
            else:
                with archive.open(member) as source, open(destination, "wb") as target:
                    shutil.copyfileobj(source, target, length=1024 * 1024)
            file_count += 1

            now = time.monotonic()
            if file_count == 1 or file_count % 250 == 0 or now - last_progress_at >= 4:
                _emit_progress(progress, "Restaurando archivos del entorno", "info", f"{file_count} archivos")
                last_progress_at = now
    return {"file_count": file_count}


def _zip_member_is_symlink(member):
    return (member.external_attr >> 16) & 0o170000 == 0o120000


def _unsafe_zip_name(name):
    path = Path(name)
    return (
        not name
        or path.is_absolute()
        or ".." in path.parts
        or "\\" in name
        or name.startswith("/")
    )


def _is_sha256(value):
    return isinstance(value, str) and len(value) == 64 and all(char in "0123456789abcdefABCDEF" for char in value)


def _safe_env_name(value):
    name = _safe_filename(str(value)).replace(".", "_")
    if not name:
        raise XenvValidationError("Nombre de entorno invalido")
    return name[:80]


def _dump_environment_yml(data):
    lines = [f"name: {_yaml_scalar(data.get('name', 'environment'))}"]
    channels = data.get("channels") or []
    lines.append("channels:")
    for channel in channels:
        lines.append(f"  - {_yaml_scalar(channel)}")
    dependencies = data.get("dependencies") or []
    lines.append("dependencies:")
    for dependency in dependencies:
        if isinstance(dependency, str):
            lines.append(f"  - {_yaml_scalar(dependency)}")
        elif isinstance(dependency, dict):
            for key, values in dependency.items():
                lines.append(f"  - {key}:")
                for value in values or []:
                    lines.append(f"      - {_yaml_scalar(value)}")
    return "\n".join(lines) + "\n"


def _yaml_scalar(value):
    text = str(value)
    if not text:
        return "''"
    if any(char in text for char in ":#[]{}&,*?!|>'\"%@`") or text.strip() != text:
        return json.dumps(text)
    return text


def _last_lines(text, limit=8):
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    return " | ".join(lines[-limit:])


def _sha256_file(path):
    digest = hashlib.sha256()
    with open(path, "rb") as file:
        for chunk in iter(lambda: file.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _export_manifest(env, packages, zip_stats, env_zip_checksum):
    installed_packages = _installed_packages_manifest(packages)
    environment_yml = _environment_yml_manifest(env["name"], packages)
    conda_platforms = sorted({pkg.get("subdir") for pkg in packages if pkg.get("subdir")})
    python_version = _python_version(Path(env["path"]), _find_package(packages, "python"))

    return {
        "format": "qonda-xenv",
        "format_version": 1,
        "schema": {
            "name": "qonda-xenv-manifest",
            "version": 1,
        },
        "created_at": datetime.now(timezone.utc).isoformat(),
        "compatibility": {
            "export_os": platform.system(),
            "export_os_release": platform.release(),
            "export_os_version": platform.version(),
            "export_arch": platform.machine() or "unknown",
            "python_runtime": platform.python_version(),
            "conda_platforms": conda_platforms,
        },
        "restore_policy": {
            "same_os_and_platform": "payload",
            "different_os_or_platform": "rebuild.environment_yml",
            "payload_warning": "filesystem snapshots are only safe to restore on matching OS, architecture, and Conda platform",
            "rebuild_warning": "environment_yml is a best-effort portable recipe; audit.installed_packages is the exact installed state",
        },
        "environment": {
            "name": env["name"],
            "source_path_basename": Path(env["path"]).name,
            "absolute_source_path_redacted": True,
            "source": env["source"],
            "is_base": env["is_base"],
        },
        "rebuild": {
            "environment_yml": environment_yml,
            "strategy": "best_effort_full_dependency_rebuild",
            "includes_all_conda_packages": True,
            "excludes_build_strings": True,
        },
        "audit": {
            "count": len(packages),
            "python_version": python_version,
            "channels": environment_yml["channels"],
            "platform": _platform_summary(packages),
            "installed_packages": installed_packages,
        },
        "payload": {
            "kind": "filesystem_snapshot",
            "file": "payload/environment.zip",
            "sha256": env_zip_checksum,
            "compression": "zip-deflated",
            "symlink_encoding": "zip-unix-external-attributes",
            **zip_stats,
        },
    }


def _environment_yml_manifest(name, packages):
    channels = _ordered_channels(packages)
    dependencies = [
        f"{pkg['name']}={pkg['version']}"
        for pkg in _sorted_named_packages(packages)
        if pkg.get("name") and pkg.get("version") and pkg.get("name") != "pip"
    ]

    return {
        "name": name,
        "channels": channels,
        "dependencies": dependencies,
    }


def _installed_packages_manifest(packages):
    installed = []
    for package in _sorted_named_packages(packages):
        installed.append({
            "name": package.get("name", ""),
            "version": package.get("version", ""),
            "build": package.get("build", ""),
            "build_string": package.get("build_string", package.get("build", "")),
            "channel": _package_channel(package),
            "subdir": package.get("subdir", ""),
            "manager": "conda",
            "depends": package.get("depends", []),
            "url": package.get("url", ""),
            "md5": package.get("md5", ""),
            "sha256": package.get("sha256", ""),
        })
    return installed


def _ordered_channels(packages):
    channels = []
    seen = set()
    for package in packages:
        channel = _package_channel(package)
        if not channel or channel == "desconocido":
            continue
        key = channel.lower()
        if key in seen:
            continue
        seen.add(key)
        channels.append(channel)
    return channels


def _sorted_named_packages(packages):
    return sorted(
        [package for package in packages if package.get("name")],
        key=lambda package: str(package.get("name", "")).lower(),
    )
