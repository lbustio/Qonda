from fastapi import FastAPI, HTTPException, Request, Response, Depends, status, APIRouter
from fastapi.responses import FileResponse, JSONResponse
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from fastapi.security import OAuth2PasswordBearer, OAuth2PasswordRequestForm
from jose import JWTError, jwt
from starlette.background import BackgroundTask
from pydantic import BaseModel
from typing import List, Optional, Any, Dict
from pathlib import Path
from datetime import datetime, timedelta
import shutil
import tempfile
import time
import uuid
import webbrowser
import threading
import json
import os
import sys
import uvicorn
from backend.config import get_int_setting, get_required_setting
from backend.conda_manager import CondaManager, ExportCancelled, ImportCancelled, XenvValidationError
from backend.yaml_validator import validate_and_parse, YAMLValidationError
from backend.auth_manager import AuthManager

app = FastAPI(title="Qonda!")

# Security Configuration
JWT_SECRET = get_required_setting("QONDA_JWT_SECRET")
ALGORITHM = "HS256"
ACCESS_TOKEN_EXPIRE_MINUTES = get_int_setting("QONDA_ACCESS_TOKEN_EXPIRE_MINUTES", 60 * 24)
AUTH_SESSION_ID = uuid.uuid4().hex

manager = CondaManager()
auth = AuthManager()

oauth2_scheme = OAuth2PasswordBearer(tokenUrl="login")

def create_access_token(data: dict):
    to_encode = data.copy()
    expire = datetime.utcnow() + timedelta(minutes=ACCESS_TOKEN_EXPIRE_MINUTES)
    to_encode.update({"exp": expire, "sid": AUTH_SESSION_ID})
    return jwt.encode(to_encode, JWT_SECRET, algorithm=ALGORITHM)

async def get_current_user(token: str = Depends(oauth2_scheme)):
    credentials_exception = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="No se pudo validar las credenciales",
        headers={"WWW-Authenticate": "Bearer"},
    )
    try:
        payload = jwt.decode(token, JWT_SECRET, algorithms=[ALGORITHM])
        username: str = payload.get("sub")
        if username is None:
            print("[AUTH] ❌ Token sin campo 'sub'")
            raise credentials_exception
        if payload.get("sid") != AUTH_SESSION_ID:
            print("[AUTH] Token de una sesion anterior del servidor")
            raise credentials_exception
        return username
    except JWTError as e:
        print(f"[AUTH] ❌ JWTError: {str(e)}")
        raise credentials_exception

# Router for protected endpoints
protected_router = APIRouter(dependencies=[Depends(get_current_user)])
EXPORT_JOBS = {}
EXPORT_JOBS_LOCK = threading.Lock()
IMPORT_JOBS = {}
IMPORT_JOBS_LOCK = threading.Lock()
CREATE_JOBS = {}
CREATE_JOBS_LOCK = threading.Lock()
RENAME_JOBS = {}
RENAME_JOBS_LOCK = threading.Lock()
INSTALL_JOBS = {}
INSTALL_JOBS_LOCK = threading.Lock()
CLONE_JOBS = {}
CLONE_JOBS_LOCK = threading.Lock()

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

def _request_client(request: Request) -> str:
    return request.client.host if request.client else "unknown"

def _safe_len(value: Optional[str]) -> int:
    return len(value or "")

@app.middleware("http")
async def login_trace_middleware(request: Request, call_next):
    if request.url.path in {"/login", "/login-events"}:
        body = await request.body()
        print(
            "[LOGIN TRACE] request "
            f"method={request.method} path={request.url.path} "
            f"client={_request_client(request)} "
            f"content_type={request.headers.get('content-type')} "
            f"content_length={request.headers.get('content-length')} "
            f"body_bytes={len(body)} "
            f"origin={request.headers.get('origin')} "
            f"referer={request.headers.get('referer')} "
            f"user_agent={request.headers.get('user-agent')}"
        )

    response = await call_next(request)

    if request.url.path in {"/login", "/login-events"}:
        print(
            "[LOGIN TRACE] response "
            f"method={request.method} path={request.url.path} "
            f"status={response.status_code}"
        )

    return response

METADATA_FILE = "env_metadata.json"

def load_metadata():
    if os.path.exists(METADATA_FILE):
        with open(METADATA_FILE, "r") as f:
            return json.load(f)
    return {}

def save_metadata(data):
    with open(METADATA_FILE, "w") as f:
        json.dump(data, f)

# Models
class CreateEnvRequest(BaseModel):
    name: str
    python_version: str = "3.9"
    packages: Optional[List[str]] = []

class ImportYamlRequest(BaseModel):
    yaml_content: str
    name: Optional[str] = None

class RenameEnvRequest(BaseModel):
    new_name: str

class UpdateDescriptionRequest(BaseModel):
    description: str

class InstallPackagesRequest(BaseModel):
    packages: List[str]
    channels: Optional[List[str]] = None

class LoginEvent(BaseModel):
    event: str
    username_length: Optional[int] = None
    has_password: Optional[bool] = None
    href: Optional[str] = None
    detail: Optional[str] = None
    extra: Optional[Dict[str, Any]] = None

@protected_router.post("/envs/{name}/packages")
async def install_packages(name: str, request: InstallPackagesRequest):
    job_id = uuid.uuid4().hex
    job = {
        "id": job_id,
        "env_name": name,
        "packages": request.packages,
        "status": "running",
        "created_at": time.time(),
        "updated_at": time.time(),
        "events": [],
        "result": None,
        "error": None,
        "cancel_requested": False,
    }

    with INSTALL_JOBS_LOCK:
        INSTALL_JOBS[job_id] = job

    _add_install_event(job_id, "Iniciando instalacion de paquetes", "system", f"{name}: {', '.join(request.packages)}")
    thread = threading.Thread(
        target=_run_install_job, 
        args=(job_id, name, request.packages, request.channels), 
        daemon=True
    )
    thread.start()
    return {"job_id": job_id, "status": "running"}

@protected_router.get("/install-jobs/{job_id}")
def get_install_job(job_id: str, after: int = -1):
    with INSTALL_JOBS_LOCK:
        job = INSTALL_JOBS.get(job_id)
        if not job:
            raise HTTPException(status_code=404, detail="Job no encontrado")
        events = [event for event in job["events"] if event["index"] > after]
        return {
            "job_id": job_id,
            "status": job["status"],
            "events": events,
            "error": job["error"]
        }

@protected_router.delete("/install-jobs/{job_id}")
def cancel_install_job(job_id: str):
    with INSTALL_JOBS_LOCK:
        job = INSTALL_JOBS.get(job_id)
        if not job:
            raise HTTPException(status_code=404, detail="Job no encontrado")
        job["cancel_requested"] = True
    return {"status": "cancelling"}

def _run_install_job(job_id: str, env_name: str, packages: List[str], channels: Optional[List[str]]):
    try:
        manager.install_packages(
            env_name, 
            packages,
            channels=channels,
            progress=lambda event: _add_install_event(
                job_id, 
                event.get("message", ""), 
                event.get("level", "info"), 
                event.get("detail", "")
            ),
            should_cancel=lambda: _install_cancel_requested(job_id)
        )
        _finish_install_job(job_id, "ready")
    except Exception as exc:
        _add_install_event(job_id, "Error en la instalacion", "error", str(exc))
        _finish_install_job(job_id, "error", error=str(exc))

def _add_install_event(job_id: str, message: str, level: str = "info", detail: str = ""):
    with INSTALL_JOBS_LOCK:
        job = INSTALL_JOBS.get(job_id)
        if not job: return
        event = {
            "index": len(job["events"]),
            "at": time.time(),
            "level": level,
            "message": message,
            "detail": detail,
        }
        job["events"].append(event)
        job["updated_at"] = event["at"]

def _finish_install_job(job_id: str, status: str, error=None):
    with INSTALL_JOBS_LOCK:
        job = INSTALL_JOBS.get(job_id)
        if not job: return
        job["status"] = status
        job["error"] = error
        job["updated_at"] = time.time()

def _install_cancel_requested(job_id: str):
    with INSTALL_JOBS_LOCK:
        job = INSTALL_JOBS.get(job_id)
        return not job or job.get("cancel_requested", False)

class CloneEnvRequest(BaseModel):
    new_name: str

@protected_router.post("/envs/{name}/clone")
async def clone_env(name: str, request: CloneEnvRequest):
    job_id = uuid.uuid4().hex
    job = {
        "id": job_id,
        "old_name": name,
        "new_name": request.new_name,
        "status": "running",
        "created_at": time.time(),
        "updated_at": time.time(),
        "events": [],
        "result": None,
        "error": None,
        "cancel_requested": False,
    }

    with CLONE_JOBS_LOCK:
        CLONE_JOBS[job_id] = job

    _add_clone_event(job_id, "Iniciando clonacion de entorno", "system", f"{name} -> {request.new_name}")
    thread = threading.Thread(
        target=_run_clone_job, 
        args=(job_id, name, request.new_name), 
        daemon=True
    )
    thread.start()
    return {"job_id": job_id, "status": "running"}

@protected_router.get("/clone-jobs/{job_id}")
def get_clone_job(job_id: str, after: int = -1):
    with CLONE_JOBS_LOCK:
        job = CLONE_JOBS.get(job_id)
        if not job:
            raise HTTPException(status_code=404, detail="Job no encontrado")
        events = [event for event in job["events"] if event["index"] > after]
        return {
            "job_id": job_id,
            "status": job["status"],
            "events": events,
            "error": job["error"]
        }

@protected_router.delete("/clone-jobs/{job_id}")
def cancel_clone_job(job_id: str):
    with CLONE_JOBS_LOCK:
        job = CLONE_JOBS.get(job_id)
        if not job:
            raise HTTPException(status_code=404, detail="Job no encontrado")
        job["cancel_requested"] = True
    return {"status": "cancelling"}

def _run_clone_job(job_id: str, old_name: str, new_name: str):
    try:
        manager.clone_env(
            old_name, 
            new_name,
            progress=lambda event: _add_clone_event(
                job_id, 
                event.get("message", ""), 
                event.get("level", "info"), 
                event.get("detail", "")
            ),
            should_cancel=lambda: _clone_cancel_requested(job_id)
        )
        _finish_clone_job(job_id, "ready")
    except Exception as exc:
        _add_clone_event(job_id, "Error en la clonacion", "error", str(exc))
        _finish_clone_job(job_id, "error", error=str(exc))

def _add_clone_event(job_id: str, message: str, level: str = "info", detail: str = ""):
    with CLONE_JOBS_LOCK:
        job = CLONE_JOBS.get(job_id)
        if not job: return
        event = {
            "index": len(job["events"]),
            "at": time.time(),
            "level": level,
            "message": message,
            "detail": detail,
        }
        job["events"].append(event)
        job["updated_at"] = event["at"]

def _finish_clone_job(job_id: str, status: str, error=None):
    with CLONE_JOBS_LOCK:
        job = CLONE_JOBS.get(job_id)
        if not job: return
        job["status"] = status
        job["error"] = error
        job["updated_at"] = time.time()

def _clone_cancel_requested(job_id: str):
    with CLONE_JOBS_LOCK:
        job = CLONE_JOBS.get(job_id)
        return not job or job.get("cancel_requested", False)

@protected_router.get("/envs")
def list_envs(current_user: str = Depends(get_current_user)):
    return {"envs": manager.list_envs()}

@protected_router.get("/packages/search")
def search_packages(q: str, current_user: str = Depends(get_current_user)):
    if not q or len(q) < 2:
        return {"results": {}}
    return {"results": manager.search_packages(q)}

@protected_router.get("/envs/{name}/packages")
def list_packages(name: str, path: Optional[str] = None):
    packages = manager.list_packages(name, path)
    if packages is None:
        raise HTTPException(status_code=404, detail="Entorno no encontrado")
    return packages

@protected_router.get("/envs/{name}/details")
def get_env_details(name: str, path: Optional[str] = None, include_size: bool = False):
    details = manager.get_env_details(name, path, include_size=include_size)
    if details is None:
        raise HTTPException(status_code=404, detail="Entorno no encontrado")

    metadata = load_metadata()
    details["description"] = metadata.get(details["name"], "")
    return details

@protected_router.get("/envs/{name}/details/size")
def get_env_size(name: str, path: Optional[str] = None):
    size = manager.get_env_size(name, path)
    if size is None:
        raise HTTPException(status_code=404, detail="Entorno no encontrado")
    return size

@protected_router.post("/envs/{name}/export-jobs")
def start_export_job(name: str, path: Optional[str] = None):
    job_id = uuid.uuid4().hex
    job = {
        "id": job_id,
        "env_name": name,
        "status": "running",
        "created_at": time.time(),
        "updated_at": time.time(),
        "events": [],
        "result": None,
        "error": None,
        "cancel_requested": False,
    }

    with EXPORT_JOBS_LOCK:
        EXPORT_JOBS[job_id] = job

    _add_export_event(job_id, "Job de exportacion creado", "system", name)
    thread = threading.Thread(target=_run_export_job, args=(job_id, name, path), daemon=True)
    thread.start()
    return {"job_id": job_id, "status": "running"}

@protected_router.get("/export-jobs/{job_id}")
def get_export_job(job_id: str, after: int = -1):
    with EXPORT_JOBS_LOCK:
        job = EXPORT_JOBS.get(job_id)
        if not job:
            raise HTTPException(status_code=404, detail="Job de exportacion no encontrado")
        events = [event for event in job["events"] if event["index"] > after]
        result = job["result"]
        return {
            "job_id": job_id,
            "status": job["status"],
            "events": events,
            "error": job["error"],
            "filename": result["filename"] if result else None,
        }

@protected_router.delete("/export-jobs/{job_id}")
def cancel_export_job(job_id: str):
    with EXPORT_JOBS_LOCK:
        job = EXPORT_JOBS.get(job_id)
        if not job:
            raise HTTPException(status_code=404, detail="Job de exportacion no encontrado")
        job["cancel_requested"] = True
        job["updated_at"] = time.time()
    _add_export_event(job_id, "Cancelacion solicitada", "warning", "Se detendra en el siguiente punto seguro")
    return {"job_id": job_id, "status": "cancelling"}

@protected_router.get("/export-jobs/{job_id}/download")
def download_export_job(job_id: str):
    with EXPORT_JOBS_LOCK:
        job = EXPORT_JOBS.get(job_id)
        if not job:
            raise HTTPException(status_code=404, detail="Job de exportacion no encontrado")
        if job["status"] != "ready" or not job["result"]:
            raise HTTPException(status_code=409, detail="La exportacion aun no esta lista")
        export_data = job["result"]

    manifest = export_data["manifest"]
    return FileResponse(
        export_data["path"],
        media_type="application/octet-stream",
        filename=export_data["filename"],
        headers=_export_response_headers(export_data, manifest),
        background=BackgroundTask(_cleanup_export_job, job_id),
    )

@protected_router.post("/xenv/import-jobs")
async def start_import_job(request: Request, filename: str = "environment.xenv", collision_policy: str = "rename"):
    if collision_policy not in {"rename", "fail"}:
        raise HTTPException(status_code=400, detail="collision_policy debe ser rename o fail")

    job_id = uuid.uuid4().hex
    temp_root = Path.cwd() / ".qonda_tmp"
    temp_root.mkdir(parents=True, exist_ok=True)
    upload_dir = Path(tempfile.mkdtemp(prefix="qonda-upload-", dir=temp_root))
    upload_path = upload_dir / "import.xenv"

    try:
        size = 0
        with upload_path.open("wb") as target:
            async for chunk in request.stream():
                if not chunk:
                    continue
                size += len(chunk)
                target.write(chunk)
    except OSError as exc:
        shutil.rmtree(upload_dir, ignore_errors=True)
        raise HTTPException(status_code=500, detail=f"No se pudo guardar el .xenv: {exc}")

    if size == 0:
        shutil.rmtree(upload_dir, ignore_errors=True)
        raise HTTPException(status_code=400, detail="Archivo .xenv vacio")

    job = {
        "id": job_id,
        "filename": filename,
        "status": "running",
        "created_at": time.time(),
        "updated_at": time.time(),
        "events": [],
        "result": None,
        "error": None,
        "cancel_requested": False,
        "upload_dir": str(upload_dir),
        "upload_path": str(upload_path),
    }

    with IMPORT_JOBS_LOCK:
        IMPORT_JOBS[job_id] = job

    _add_import_event(job_id, "Job de importacion creado", "system", f"{filename} | {_format_bytes(size)}")
    thread = threading.Thread(target=_run_import_job, args=(job_id, str(upload_path), collision_policy), daemon=True)
    thread.start()
    return {"job_id": job_id, "status": "running"}

@protected_router.get("/import-jobs/{job_id}")
def get_import_job(job_id: str, after: int = -1):
    with IMPORT_JOBS_LOCK:
        job = IMPORT_JOBS.get(job_id)
        if not job:
            raise HTTPException(status_code=404, detail="Job de importacion no encontrado")
        events = [event for event in job["events"] if event["index"] > after]
        result = job["result"]
        return {
            "job_id": job_id,
            "status": job["status"],
            "events": events,
            "error": job["error"],
            "result": result,
        }

@protected_router.delete("/import-jobs/{job_id}")
def cancel_import_job(job_id: str):
    with IMPORT_JOBS_LOCK:
        job = IMPORT_JOBS.get(job_id)
        if not job:
            raise HTTPException(status_code=404, detail="Job de importacion no encontrado")
        job["cancel_requested"] = True
        job["updated_at"] = time.time()
    _add_import_event(job_id, "Cancelacion solicitada", "warning", "Se detendra en el siguiente punto seguro")
    return {"job_id": job_id, "status": "cancelling"}

@protected_router.get("/envs/{name}/export")
def export_env(name: str, path: Optional[str] = None):
    try:
        export_data = manager.export_env(name, path)
    except OSError as exc:
        raise HTTPException(status_code=500, detail=f"No se pudo exportar el entorno: {exc}")

    if export_data is None:
        raise HTTPException(status_code=404, detail="Entorno no encontrado")

    manifest = export_data["manifest"]
    return FileResponse(
        export_data["path"],
        media_type="application/octet-stream",
        filename=export_data["filename"],
        headers=_export_response_headers(export_data, manifest),
        background=BackgroundTask(shutil.rmtree, export_data["temp_dir"], ignore_errors=True),
    )

def _run_export_job(job_id: str, name: str, path: Optional[str]):
    try:
        export_data = manager.export_env(
            name,
            path,
            progress=lambda event: _add_export_event(
                job_id,
                event.get("message", ""),
                event.get("level", "info"),
                event.get("detail", ""),
            ),
            should_cancel=lambda: _export_cancel_requested(job_id),
        )
        if export_data is None:
            _finish_export_job(job_id, "error", error="Entorno no encontrado")
            return
        _add_export_event(job_id, "Exportacion lista para guardar", "success", export_data["filename"])
        _finish_export_job(job_id, "ready", result=export_data)
    except ExportCancelled:
        _cleanup_partial_export(job_id)
        _finish_export_job(job_id, "cancelled", error="Exportacion cancelada")
        _add_export_event(job_id, "Exportacion cancelada", "warning", name)
    except Exception as exc:
        _cleanup_partial_export(job_id)
        _finish_export_job(job_id, "error", error=str(exc))
        _add_export_event(job_id, "Fallo la exportacion", "error", str(exc))

def _add_export_event(job_id: str, message: str, level: str = "info", detail: str = ""):
    with EXPORT_JOBS_LOCK:
        job = EXPORT_JOBS.get(job_id)
        if not job:
            return
        event = {
            "index": len(job["events"]),
            "at": time.time(),
            "level": level,
            "message": message,
            "detail": detail,
        }
        job["events"].append(event)
        job["updated_at"] = event["at"]

def _finish_export_job(job_id: str, status: str, result=None, error=None):
    with EXPORT_JOBS_LOCK:
        job = EXPORT_JOBS.get(job_id)
        if not job:
            return
        job["status"] = status
        job["result"] = result
        job["error"] = error
        job["updated_at"] = time.time()

def _export_cancel_requested(job_id: str):
    with EXPORT_JOBS_LOCK:
        job = EXPORT_JOBS.get(job_id)
        return not job or job.get("cancel_requested", False)

def _cleanup_partial_export(job_id: str):
    with EXPORT_JOBS_LOCK:
        job = EXPORT_JOBS.get(job_id)
        result = job.get("result") if job else None
    if result:
        shutil.rmtree(result["temp_dir"], ignore_errors=True)

def _cleanup_export_job(job_id: str):
    with EXPORT_JOBS_LOCK:
        job = EXPORT_JOBS.pop(job_id, None)
    if job and job.get("result"):
        shutil.rmtree(job["result"]["temp_dir"], ignore_errors=True)

def _export_response_headers(export_data, manifest):
    return {
        "X-Qonda-Env-Zip-Sha256": manifest["payload"]["sha256"],
        "X-Qonda-Xenv-Sha256": export_data["xenv_sha256"],
        "X-Qonda-Xenv-Size": str(export_data["xenv_size_bytes"]),
        "X-Qonda-File-Count": str(manifest["payload"]["file_count"]),
        "X-Qonda-Symlink-Count": str(manifest["payload"]["symlink_count"]),
        "X-Qonda-Payload-Complete": str(manifest["payload"]["complete"]).lower(),
    }

def _run_import_job(job_id: str, upload_path: str, collision_policy: str):
    try:
        result = manager.import_xenv(
            upload_path,
            collision_policy=collision_policy,
            progress=lambda event: _add_import_event(
                job_id,
                event.get("message", ""),
                event.get("level", "info"),
                event.get("detail", ""),
            ),
            should_cancel=lambda: _import_cancel_requested(job_id),
        )
        public_result = {key: value for key, value in result.items() if key != "manifest"}
        _add_import_event(job_id, "Importacion lista", "success", public_result.get("target_name", ""))
        _finish_import_job(job_id, "ready", result=public_result)
    except ImportCancelled:
        _finish_import_job(job_id, "cancelled", error="Importacion cancelada")
        _add_import_event(job_id, "Importacion cancelada", "warning")
    except XenvValidationError as exc:
        _finish_import_job(job_id, "error", error=str(exc))
        _add_import_event(job_id, "XENV rechazado", "error", str(exc))
    except Exception as exc:
        _finish_import_job(job_id, "error", error=str(exc))
        _add_import_event(job_id, "Fallo la importacion", "error", str(exc))
    finally:
        _cleanup_import_upload(job_id)

def _add_import_event(job_id: str, message: str, level: str = "info", detail: str = ""):
    with IMPORT_JOBS_LOCK:
        job = IMPORT_JOBS.get(job_id)
        if not job:
            return
        event = {
            "index": len(job["events"]),
            "at": time.time(),
            "level": level,
            "message": message,
            "detail": detail,
        }
        job["events"].append(event)
        job["updated_at"] = event["at"]

def _finish_import_job(job_id: str, status: str, result=None, error=None):
    with IMPORT_JOBS_LOCK:
        job = IMPORT_JOBS.get(job_id)
        if not job:
            return
        job["status"] = status
        job["result"] = result
        job["error"] = error
        job["updated_at"] = time.time()

def _import_cancel_requested(job_id: str):
    with IMPORT_JOBS_LOCK:
        job = IMPORT_JOBS.get(job_id)
        return not job or job.get("cancel_requested", False)

def _cleanup_import_upload(job_id: str):
    with IMPORT_JOBS_LOCK:
        job = IMPORT_JOBS.get(job_id)
        upload_dir = job.get("upload_dir") if job else None
    if upload_dir:
        shutil.rmtree(upload_dir, ignore_errors=True)

def _format_bytes(size):
    value = float(size)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if value < 1024 or unit == "TB":
            return f"{int(value)} {unit}" if unit == "B" else f"{value:.1f} {unit}"
        value /= 1024
    return f"{value:.1f} TB"

@protected_router.post("/envs/{name}/description")
async def update_description(name: str, request: UpdateDescriptionRequest):
    metadata = load_metadata()
    metadata[name] = request.description
    save_metadata(metadata)
    return {"status": "success"}

@protected_router.delete("/envs/{name}/packages/{package_name}")
async def remove_package(name: str, package_name: str):
    try:
        manager.remove_package(name, package_name)
        return {"message": f"Paquete {package_name} eliminado de {name}"}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))

@protected_router.post("/envs")
async def create_env(request: CreateEnvRequest):
    job_id = uuid.uuid4().hex
    job = {
        "id": job_id,
        "name": request.name,
        "status": "running",
        "created_at": time.time(),
        "updated_at": time.time(),
        "events": [],
        "result": None,
        "error": None,
        "cancel_requested": False,
    }

    with CREATE_JOBS_LOCK:
        CREATE_JOBS[job_id] = job

    _add_create_event(job_id, "Iniciando creacion de entorno", "system", request.name)
    thread = threading.Thread(
        target=_run_create_job, 
        args=(job_id, request.name, request.python_version, request.packages), 
        daemon=True
    )
    thread.start()
    return {"job_id": job_id, "status": "running"}

@protected_router.get("/create-jobs/{job_id}")
def get_create_job(job_id: str, after: int = -1):
    with CREATE_JOBS_LOCK:
        job = CREATE_JOBS.get(job_id)
        if not job:
            raise HTTPException(status_code=404, detail="Job no encontrado")
        events = [event for event in job["events"] if event["index"] > after]
        return {
            "job_id": job_id,
            "status": job["status"],
            "events": events,
            "error": job["error"]
        }

@protected_router.delete("/create-jobs/{job_id}")
def cancel_create_job(job_id: str):
    with CREATE_JOBS_LOCK:
        job = CREATE_JOBS.get(job_id)
        if not job:
            raise HTTPException(status_code=404, detail="Job no encontrado")
        job["cancel_requested"] = True
    return {"status": "cancelling"}

def _run_create_job(job_id: str, name: str, python_version: str, packages: List[str]):
    try:
        manager.create_env(
            name, 
            python_version=python_version, 
            packages=packages,
            progress=lambda event: _add_create_event(
                job_id, 
                event.get("message", ""), 
                event.get("level", "info"), 
                event.get("detail", "")
            ),
            should_cancel=lambda: _create_cancel_requested(job_id)
        )
        _finish_create_job(job_id, "ready")
    except Exception as exc:
        _add_create_event(job_id, "Error en la creacion", "error", str(exc))
        _finish_create_job(job_id, "error", error=str(exc))

def _add_create_event(job_id: str, message: str, level: str = "info", detail: str = ""):
    with CREATE_JOBS_LOCK:
        job = CREATE_JOBS.get(job_id)
        if not job: return
        event = {
            "index": len(job["events"]),
            "at": time.time(),
            "level": level,
            "message": message,
            "detail": detail,
        }
        job["events"].append(event)
        job["updated_at"] = event["at"]

def _finish_create_job(job_id: str, status: str, error=None):
    with CREATE_JOBS_LOCK:
        job = CREATE_JOBS.get(job_id)
        if not job: return
        job["status"] = status
        job["error"] = error
        job["updated_at"] = time.time()

def _create_cancel_requested(job_id: str):
    with CREATE_JOBS_LOCK:
        job = CREATE_JOBS.get(job_id)
        return not job or job.get("cancel_requested", False)

@protected_router.post("/envs/import-yaml")
async def import_yaml(request: ImportYamlRequest):
    try:
        # Pre-validate
        validate_and_parse(request.yaml_content)
    except YAMLValidationError as e:
        raise HTTPException(status_code=400, detail=str(e))

    job_id = uuid.uuid4().hex
    job = {
        "id": job_id,
        "name": request.name or "YAML Import",
        "status": "running",
        "created_at": time.time(),
        "updated_at": time.time(),
        "events": [],
        "result": None,
        "error": None,
        "cancel_requested": False,
    }

    with CREATE_JOBS_LOCK:
        CREATE_JOBS[job_id] = job

    _add_create_event(job_id, "Iniciando importacion desde YAML", "system", request.name or "")
    thread = threading.Thread(
        target=_run_yaml_import_job, 
        args=(job_id, request.yaml_content, request.name), 
        daemon=True
    )
    thread.start()
    return {"job_id": job_id, "status": "running"}

def _run_yaml_import_job(job_id: str, yaml_content: str, name: Optional[str]):
    try:
        manager.create_env_from_yaml(
            yaml_content, 
            name=name,
            progress=lambda event: _add_create_event(
                job_id, 
                event.get("message", ""), 
                event.get("level", "info"), 
                event.get("detail", "")
            ),
            should_cancel=lambda: _create_cancel_requested(job_id)
        )
        _finish_create_job(job_id, "ready")
    except Exception as exc:
        _add_create_event(job_id, "Error en la importacion YAML", "error", str(exc))
        _finish_create_job(job_id, "error", error=str(exc))

@protected_router.delete("/envs/{name}")
async def delete_env(name: str, path: Optional[str] = None):
    print(f"\n[DELETE /envs/{name}] Iniciando eliminación...")
    try:
        print(f"[DELETE] Llamando a manager.delete_env('{name}', path='{path}')")
        result = manager.delete_env(name, path)
        
        if result is None:
            print(f"[DELETE] ✗ Environment no encontrado: {name}")
            raise HTTPException(status_code=404, detail="Entorno no encontrado")
        
        print(f"[DELETE] ✓ Environment eliminado: {name}")
        return {"message": f"Entorno {name} eliminado correctamente"}
    except ValueError as e:
        print(f"[DELETE] ✗ ValueError: {str(e)}")
        raise HTTPException(status_code=400, detail=str(e))
    except OSError as e:
        print(f"[DELETE] ✗ OSError: {str(e)}")
        raise HTTPException(status_code=500, detail=f"Error al eliminar el entorno: {str(e)}")
    except Exception as e:
        print(f"[DELETE] ✗ Exception: {type(e).__name__}: {str(e)}")
        raise HTTPException(status_code=500, detail=f"Error inesperado: {str(e)}")


@protected_router.post("/envs/{name}/rename")
async def rename_env(name: str, request: RenameEnvRequest):
    job_id = uuid.uuid4().hex
    job = {
        "id": job_id,
        "old_name": name,
        "new_name": request.new_name,
        "status": "running",
        "created_at": time.time(),
        "updated_at": time.time(),
        "events": [],
        "result": None,
        "error": None,
        "cancel_requested": False,
    }

    with RENAME_JOBS_LOCK:
        RENAME_JOBS[job_id] = job

    _add_rename_event(job_id, "Iniciando renombrado de entorno", "system", f"{name} -> {request.new_name}")
    thread = threading.Thread(
        target=_run_rename_job, 
        args=(job_id, name, request.new_name), 
        daemon=True
    )
    thread.start()
    return {"job_id": job_id, "status": "running"}

@protected_router.get("/rename-jobs/{job_id}")
def get_rename_job(job_id: str, after: int = -1):
    with RENAME_JOBS_LOCK:
        job = RENAME_JOBS.get(job_id)
        if not job:
            raise HTTPException(status_code=404, detail="Job no encontrado")
        events = [event for event in job["events"] if event["index"] > after]
        return {
            "job_id": job_id,
            "status": job["status"],
            "events": events,
            "error": job["error"]
        }

@protected_router.delete("/rename-jobs/{job_id}")
def cancel_rename_job(job_id: str):
    with RENAME_JOBS_LOCK:
        job = RENAME_JOBS.get(job_id)
        if not job:
            raise HTTPException(status_code=404, detail="Job no encontrado")
        job["cancel_requested"] = True
    return {"status": "cancelling"}

def _run_rename_job(job_id: str, old_name: str, new_name: str):
    try:
        manager.rename_env(
            old_name, 
            new_name,
            progress=lambda event: _add_rename_event(
                job_id, 
                event.get("message", ""), 
                event.get("level", "info"), 
                event.get("detail", "")
            ),
            should_cancel=lambda: _rename_cancel_requested(job_id)
        )
        _finish_rename_job(job_id, "ready")
    except Exception as exc:
        _add_rename_event(job_id, "Error en el renombrado", "error", str(exc))
        _finish_rename_job(job_id, "error", error=str(exc))

def _add_rename_event(job_id: str, message: str, level: str = "info", detail: str = ""):
    with RENAME_JOBS_LOCK:
        job = RENAME_JOBS.get(job_id)
        if not job: return
        event = {
            "index": len(job["events"]),
            "at": time.time(),
            "level": level,
            "message": message,
            "detail": detail,
        }
        job["events"].append(event)
        job["updated_at"] = event["at"]

def _finish_rename_job(job_id: str, status: str, error=None):
    with RENAME_JOBS_LOCK:
        job = RENAME_JOBS.get(job_id)
        if not job: return
        job["status"] = status
        job["error"] = error
        job["updated_at"] = time.time()

def _rename_cancel_requested(job_id: str):
    with RENAME_JOBS_LOCK:
        job = RENAME_JOBS.get(job_id)
        return not job or job.get("cancel_requested", False)

@app.post("/login-events")
async def login_events(event: LoginEvent, request: Request):
    print(
        "[LOGIN UI] "
        f"event={event.event} "
        f"client={_request_client(request)} "
        f"username_length={event.username_length} "
        f"has_password={event.has_password} "
        f"href={event.href} "
        f"detail={event.detail} "
        f"extra={event.extra}"
    )
    return {"ok": True}

@app.post("/login")
async def login(form_data: OAuth2PasswordRequestForm = Depends()):
    print(
        "\n[AUTH] Intento de login recibido "
        f"username='{form_data.username}' "
        f"username_length={_safe_len(form_data.username)} "
        f"password_length={_safe_len(form_data.password)}"
    )
    user = auth.authenticate(form_data.username, form_data.password)
    if not user:
        print(f"[AUTH] ❌ Credenciales invalidas para: {form_data.username}")
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Usuario o contraseña incorrectos",
            headers={"WWW-Authenticate": "Bearer"},
        )
    print(f"[AUTH] ✅ Login exitoso para: {form_data.username}")
    access_token = create_access_token(data={"sub": user["username"]})
    return {"access_token": access_token, "token_type": "bearer"}

class UpdateAuthRequest(BaseModel):
    new_username: str
    new_password: Optional[str] = None
    current_password: str

@protected_router.post("/auth/update")
async def update_auth(request: UpdateAuthRequest, current_user: str = Depends(get_current_user)):
    # Verify current password first
    if not auth.authenticate(current_user, request.current_password):
        raise HTTPException(status_code=401, detail="Contraseña actual incorrecta")
    
    auth.update_user(current_user, request.new_username, request.new_password)
    return {"message": "Credenciales actualizadas"}

@protected_router.get("/auth/me")
async def get_me(current_user: str = Depends(get_current_user)):
    return {"username": current_user}

app.include_router(protected_router)

# Serve Frontend
frontend_path = os.path.join(os.getcwd(), "frontend")
if os.path.exists(frontend_path):
    app.mount("/src", StaticFiles(directory=os.path.join(frontend_path, "src")), name="src")

    @app.get("/{full_path:path}")
    async def serve_frontend(full_path: str):
        if full_path.startswith(("envs", "packages", "export-jobs", "import-jobs", "xenv", "docs", "openapi.json")):
            raise HTTPException(status_code=404, detail="Not found")
        file_path = os.path.join(frontend_path, full_path)
        if os.path.isfile(file_path):
            return FileResponse(file_path)
        return FileResponse(os.path.join(frontend_path, "index.html"))

if __name__ == "__main__":
    SERVER_URL = "http://127.0.0.1:8000"
    print(f"\n🛸 Qonda! está arrancando...")
    print(f"👉 Accede a la WebApp aquí: {SERVER_URL}")

    # Abrir el browser 1.5s después de que uvicorn arranque, no antes
    def _open_browser():
        import time
        time.sleep(1.5)
        webbrowser.open(SERVER_URL)

    threading.Thread(target=_open_browser, daemon=True).start()

    # En Windows, SelectorEventLoop evita el alto consumo de CPU del ProactorEventLoop
    if sys.platform == "win32":
        import asyncio
        asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())

    uvicorn.run(app, host="127.0.0.1", port=8000)
