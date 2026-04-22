from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from starlette.background import BackgroundTask
from pydantic import BaseModel
from typing import List, Optional
from pathlib import Path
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
from backend.conda_manager import CondaManager, ExportCancelled, ImportCancelled, XenvValidationError
from backend.yaml_validator import validate_and_parse, YAMLValidationError

app = FastAPI(title="Qonda")

manager = CondaManager()
EXPORT_JOBS = {}
EXPORT_JOBS_LOCK = threading.Lock()
IMPORT_JOBS = {}
IMPORT_JOBS_LOCK = threading.Lock()

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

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

# --- Stubs (to be rebuilt) ---

@app.get("/envs")
def list_envs():
    return {"envs": manager.list_envs()}

@app.get("/envs/{name}/packages")
def list_packages(name: str, path: Optional[str] = None):
    packages = manager.list_packages(name, path)
    if packages is None:
        raise HTTPException(status_code=404, detail="Entorno no encontrado")
    return packages

@app.get("/envs/{name}/details")
def get_env_details(name: str, path: Optional[str] = None, include_size: bool = False):
    details = manager.get_env_details(name, path, include_size=include_size)
    if details is None:
        raise HTTPException(status_code=404, detail="Entorno no encontrado")

    metadata = load_metadata()
    details["description"] = metadata.get(details["name"], "")
    return details

@app.get("/envs/{name}/details/size")
def get_env_size(name: str, path: Optional[str] = None):
    size = manager.get_env_size(name, path)
    if size is None:
        raise HTTPException(status_code=404, detail="Entorno no encontrado")
    return size

@app.post("/envs/{name}/export-jobs")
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

@app.get("/export-jobs/{job_id}")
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

@app.delete("/export-jobs/{job_id}")
def cancel_export_job(job_id: str):
    with EXPORT_JOBS_LOCK:
        job = EXPORT_JOBS.get(job_id)
        if not job:
            raise HTTPException(status_code=404, detail="Job de exportacion no encontrado")
        job["cancel_requested"] = True
        job["updated_at"] = time.time()
    _add_export_event(job_id, "Cancelacion solicitada", "warning", "Se detendra en el siguiente punto seguro")
    return {"job_id": job_id, "status": "cancelling"}

@app.get("/export-jobs/{job_id}/download")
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

@app.post("/xenv/import-jobs")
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

@app.get("/import-jobs/{job_id}")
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

@app.delete("/import-jobs/{job_id}")
def cancel_import_job(job_id: str):
    with IMPORT_JOBS_LOCK:
        job = IMPORT_JOBS.get(job_id)
        if not job:
            raise HTTPException(status_code=404, detail="Job de importacion no encontrado")
        job["cancel_requested"] = True
        job["updated_at"] = time.time()
    _add_import_event(job_id, "Cancelacion solicitada", "warning", "Se detendra en el siguiente punto seguro")
    return {"job_id": job_id, "status": "cancelling"}

@app.get("/envs/{name}/export")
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

@app.post("/envs/{name}/description")
async def update_description(name: str, request: UpdateDescriptionRequest):
    metadata = load_metadata()
    metadata[name] = request.description
    save_metadata(metadata)
    return {"status": "success"}

@app.delete("/envs/{name}/packages/{package_name}")
async def remove_package(name: str, package_name: str):
    raise HTTPException(status_code=501, detail="Not implemented yet")

@app.post("/envs")
async def create_env(request: CreateEnvRequest):
    raise HTTPException(status_code=501, detail="Not implemented yet")

@app.post("/envs/import-yaml")
async def import_yaml(request: ImportYamlRequest):
    try:
        validate_and_parse(request.yaml_content)
    except YAMLValidationError as e:
        raise HTTPException(status_code=400, detail=str(e))
    raise HTTPException(status_code=501, detail="Not implemented yet")

@app.delete("/envs/{name}")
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


@app.post("/envs/{name}/rename")
async def rename_env(name: str, request: RenameEnvRequest):
    raise HTTPException(status_code=501, detail="Not implemented yet")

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
    print(f"\n🛸 QONDA está arrancando...")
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
