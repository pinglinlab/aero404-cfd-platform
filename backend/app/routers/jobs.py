from __future__ import annotations

import json
import shutil
import os
import re
import tempfile
from pathlib import Path
from threading import Lock

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile
from pydantic import BaseModel

from ..dependencies import admin_user, current_user, job_editor_user, manager
from ..config import settings
from ..jobs.models import CoreMode, JobStatus
from ..jobs.workflow import WorkflowExecutor
from ..session import Session

router = APIRouter(prefix="/api/jobs", tags=["jobs"])
workflow = WorkflowExecutor()
_owner_lock = Lock()


def _owners_path() -> Path:
    return Path(settings.DATA_DIR) / "case_owners.json"


def _read_owners() -> dict:
    try:
        data = json.loads(_owners_path().read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _write_owners(owners: dict) -> None:
    path = _owners_path()
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(owners, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, path)


def case_owner(queue, case_name: str) -> str | None:
    """Creator of a case: the remembered owner, else the newest job record's author."""
    with _owner_lock:
        owner = _read_owners().get(case_name)
    if owner:
        return owner
    records = [j for j in queue.list_jobs() if j.case_name == case_name]
    return max(records, key=lambda j: j.created_at).added_by if records else None


def remember_owner(case_name: str, owner: str, *, replace: bool) -> None:
    """Keep ownership after a job record is deleted, so the creator can still overwrite."""
    with _owner_lock:
        owners = _read_owners()
        if replace or case_name not in owners:
            owners[case_name] = owner
            _write_owners(owners)


def can_manage_case(queue, user: Session, case_name: str) -> bool:
    return user.role == "admin" or (user.role == "user" and case_owner(queue, case_name) == user.name)


def job_json(job) -> dict:
    data = job.to_dict()
    data["runtime_seconds"] = job.runtime_seconds()
    return data


@router.get("")
def list_jobs(server: str | None = None, status: JobStatus | None = None,
              user: Session = Depends(current_user), queue=Depends(manager)):
    return [job_json(job) for job in queue.list_jobs(server_name=server, status=status)]


@router.post("")
async def create_job(
    case_name: str = Form(...), simulation_type: int = Form(...),
    server_name: str = Form(...), mode: CoreMode = Form(...),
    parameters: str = Form(...), force: bool = Form(False),
    note: str = Form(""),
    upload: UploadFile | None = File(default=None),
    user: Session = Depends(job_editor_user), queue=Depends(manager),
):
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}", case_name) or ".." in case_name:
        raise HTTPException(422, "Case name may only contain letters, numbers, dots, underscores, and hyphens")
    allowed, reason = queue.check_can_overwrite(case_name)
    if not allowed:
        raise HTTPException(409, reason)
    may_overwrite = force and can_manage_case(queue, user, case_name)
    try:
        parameter_data = json.loads(parameters)
        if not isinstance(parameter_data, dict):
            raise ValueError
        parameter_data = {str(k): str(v) for k, v in parameter_data.items()}
    except (json.JSONDecodeError, ValueError):
        raise HTTPException(422, "parameters must be a JSON object")
    parameter_data["simulation_type"] = str(simulation_type)

    temp_path: Path | None = None
    upload_name: str | None = None
    try:
        if upload and upload.filename:
            upload_name = Path(upload.filename).name
            if any(sep in upload.filename for sep in ("/", "\\")) or upload_name != upload.filename or not workflow.validate_uploaded_filename(upload_name):
                raise HTTPException(422, "Uploaded filename does not match the required pattern")
            max_bytes = int(settings.get_app_settings().get("max_upload_size_mb", 500)) * 1024 * 1024
            with tempfile.NamedTemporaryFile(delete=False, suffix=".x_t") as handle:
                temp_path = Path(handle.name)
                size = 0
                while chunk := await upload.read(1024 * 1024):
                    size += len(chunk)
                    if size > max_bytes:
                        raise HTTPException(413, "Uploaded file exceeds the size limit")
                    handle.write(chunk)

        result = workflow.prepare_case(
            case_name, simulation_type, server_name, temp_path, upload_name,
            parameter_data, force_overwrite=may_overwrite,
        )
        if not result.ok:
            if force and not may_overwrite and result.error.startswith("FOLDER_EXISTS:"):
                raise HTTPException(403, "You can only overwrite cases you created. Ask an admin for this one.")
            code = 409 if result.error.startswith("FOLDER_EXISTS:") else 422
            raise HTTPException(code, result.error)
        job = queue.add_job(
            case_name, server_name, mode, user.name,
            command_template=result.command_template, work_dir=result.case_folder,
            simulation_type=simulation_type, note=note.strip() or None,
        )
        remember_owner(case_name, user.name, replace=True)
        return job_json(job)
    finally:
        if temp_path:
            temp_path.unlink(missing_ok=True)


def _num(text) -> str:
    """Round to 2 decimals and drop trailing zeros: 1.50 -> 1.5, 40.0 -> 40, -0 -> 0."""
    out = f"{round(float(text), 2):.2f}".rstrip("0").rstrip(".")
    return "0" if out in ("-0", "") else out


def aeromap_family(simulation_type: int) -> str:
    """Straight and Yaw share the 's' family (same attitude point = same case); Cornering is 'c'."""
    return "c" if simulation_type == 3 else "s"


def aeromap_name(prefix: str, simulation_type: int, p: dict) -> str:
    return (f"{prefix}{aeromap_family(simulation_type)}_pitch{_num(p['pitch'])}_roll{_num(p['roll'])}"
            f"_yaw{_num(p['yaw'])}_RH{_num(p['rh_mm'])}_v{_num(p['v'])}")


def _aeromap_folder() -> str:
    return str(settings.get_app_settings().get("aeromap_folder", "Aeromap"))


def _aeromap_points(prefix: str, simulation_type: int, points: str) -> list[dict]:
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,80}", prefix) or ".." in prefix:
        raise HTTPException(422, "Name prefix may only contain letters, numbers, dots, underscores, and hyphens")
    if simulation_type not in (1, 2, 3):
        raise HTTPException(422, "Invalid simulation type")
    try:
        raw = json.loads(points)
        if not isinstance(raw, list) or not raw:
            raise ValueError
        pts = [{k: round(float(p[k]), 2) for k in ("pitch", "roll", "yaw", "rh_mm", "v")} for p in raw]
    except (ValueError, TypeError, KeyError, AttributeError, json.JSONDecodeError):
        raise HTTPException(422, "Invalid aeromap points")
    if any(not all(x == x and abs(x) < 1e6 for x in p.values()) for p in pts):
        raise HTTPException(422, "Aeromap values must be finite numbers")
    tilted = any(p["roll"] != 0 or p["yaw"] != 0 for p in pts)
    if tilted and simulation_type == 1:
        raise HTTPException(422, "Roll or yaw is not zero: choose Yaw or Cornering, not Straight")
    if not tilted and simulation_type != 1:
        raise HTTPException(422, "Roll and yaw are all zero: an aeromap without roll/yaw runs as Straight")
    return pts


def aeromap_plan(queue, prefix: str, simulation_type: int, pts: list[dict], force: bool) -> list[dict]:
    """One row per point: action is create / overwrite / skip. Raises 422 if any name is invalid."""
    host_folder = Path(settings.get_host_nfs_root()) / _aeromap_folder()
    plan, seen, bad = [], set(), []
    for p in pts:
        name = aeromap_name(prefix, simulation_type, p)
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}", name):
            bad.append(name)
            continue
        if name in seen:
            continue  # rounding produced the same point twice
        seen.add(name)
        allowed, _ = queue.check_can_overwrite(name)
        if not allowed:
            action, reason = "skip", "Already queued or running"
        elif (host_folder / name).exists():
            action, reason = ("overwrite", "Exists - will be overwritten") if force else ("skip", "Exists - skipped")
        else:
            action, reason = "create", ""
        plan.append({"case_name": name, **p, "action": action, "reason": reason})
    if bad:
        raise HTTPException(422, "Generated case name too long or invalid: " + ", ".join(bad[:5]))
    return plan


@router.post("/aeromap/preview")
def preview_aeromap(prefix: str = Form(...), simulation_type: int = Form(...), points: str = Form(...),
                    force: bool = Form(False), user: Session = Depends(job_editor_user), queue=Depends(manager)):
    return {"plan": aeromap_plan(queue, prefix, simulation_type, _aeromap_points(prefix, simulation_type, points), force)}


@router.post("/aeromap")
async def create_aeromap(
    prefix: str = Form(...), simulation_type: int = Form(...),
    server_name: str = Form(...), mode: CoreMode = Form(...),
    base_parameters: str = Form(...), points: str = Form(...),
    force: bool = Form(False), note: str = Form(""),
    upload: UploadFile | None = File(default=None),
    user: Session = Depends(job_editor_user), queue=Depends(manager),
):
    """Create the batch in the Aeromap folder. Overlapping cases are skipped, or overwritten when
    `force` is set (any owner, by design). Any other problem creates nothing."""
    pts = _aeromap_points(prefix, simulation_type, points)
    try:
        base = {str(k): str(v) for k, v in json.loads(base_parameters).items()}
    except (ValueError, AttributeError, json.JSONDecodeError):
        raise HTTPException(422, "Invalid base parameters")
    folder = _aeromap_folder()
    plan = aeromap_plan(queue, prefix, simulation_type, pts, force)
    todo = [row for row in plan if row["action"] != "skip"]
    skipped = [{"case_name": r["case_name"], "reason": r["reason"]} for r in plan if r["action"] == "skip"]
    if not todo:
        return {"created": [], "skipped": skipped}

    temp_path: Path | None = None
    upload_name: str | None = None
    prepared, new_folders = [], []
    try:
        if upload and upload.filename:
            upload_name = Path(upload.filename).name
            if any(sep in upload.filename for sep in ("/", "\\")) or upload_name != upload.filename or not workflow.validate_uploaded_filename(upload_name):
                raise HTTPException(422, "Uploaded filename does not match the required pattern")
            max_bytes = int(settings.get_app_settings().get("max_upload_size_mb", 500)) * 1024 * 1024
            with tempfile.NamedTemporaryFile(delete=False, suffix=".x_t") as handle:
                temp_path = Path(handle.name)
                size = 0
                while chunk := await upload.read(1024 * 1024):
                    size += len(chunk)
                    if size > max_bytes:
                        raise HTTPException(413, "Uploaded file exceeds the size limit")
                    handle.write(chunk)
        host_folder = Path(settings.get_host_nfs_root()) / folder
        # Phase 1: prepare every case folder. Nothing is queued until all of them succeed.
        for row in todo:
            params = dict(base)
            params.update({"simulation_type": str(simulation_type), "pitch_angle": _num(row["pitch"]),
                           "roll_angle": _num(row["roll"]), "yaw_angle": _num(row["yaw"]),
                           "ride_height": f"{row['rh_mm'] / 1000:.5f}".rstrip("0").rstrip("."),
                           "free_stream_velocity": _num(row["v"])})
            result = workflow.prepare_case(row["case_name"], simulation_type, server_name, temp_path, upload_name,
                                           params, force_overwrite=row["action"] == "overwrite", case_folder_name=folder)
            if not result.ok:
                for created in new_folders:  # roll back folders made by this request (overwritten ones cannot be restored)
                    shutil.rmtree(host_folder / created, ignore_errors=True)
                raise HTTPException(422, f"{row['case_name']}: {result.error}. No case was created.")
            if row["action"] == "create":
                new_folders.append(row["case_name"])
            prepared.append((row, result))
        # Phase 2: queue them all.
        created = []
        for row, result in prepared:
            job = queue.add_job(row["case_name"], server_name, mode, user.name, command_template=result.command_template,
                                work_dir=result.case_folder, simulation_type=simulation_type,
                                note=note.strip() or None, folder=folder)
            remember_owner(row["case_name"], user.name, replace=True)
            created.append({"case_name": row["case_name"], "id": job.id, "status": job.status.value,
                            "action": row["action"]})
        return {"created": created, "skipped": skipped}
    finally:
        if temp_path:
            temp_path.unlink(missing_ok=True)


@router.delete("/failed")
def clear_failed(server: str | None = None, user: Session = Depends(admin_user), queue=Depends(manager)):
    """一鍵清除所有 FAILED 的 job 紀錄；帶 ?server=xxx 只清那台 server 的。
    注意：這個路由必須排在 /{job_id} 前面，不然 FastAPI 會把 "failed" 當成
    job_id 傳給 /{job_id} 那個路由（因為 FastAPI 依註冊順序比對路徑）。"""
    removed = queue.clear_failed(server)
    return {"removed": removed}


@router.delete("/{job_id}")
def kill_job(job_id: str, user: Session = Depends(job_editor_user), queue=Depends(manager)):
    """admin ????????user ????????????visitor ???"""
    job = queue.get_job(job_id)
    if job is None:
        raise HTTPException(404, f"Job {job_id} not found")
    if user.role != "admin" and job.added_by != user.name:
        raise HTTPException(403, "You can only kill jobs you created")
    try:
        queue.kill_job(job_id)
    except ValueError as exc:
        raise HTTPException(409, str(exc))
    return {"ok": True}


@router.delete("/{job_id}/record")
def remove_job_record(job_id: str, user: Session = Depends(job_editor_user), queue=Depends(manager)):
    """從歷史紀錄裡永久刪除一筆 DONE/FAILED 的 job（不是 kill，是真的刪掉紀錄）。

    admin 可刪任何紀錄；user 只能刪自己建立的。刪除前先記住 case 的建立者，
    這樣建立者之後仍能以同名覆蓋重建。
    """
    job = queue.get_job(job_id)
    if job is None:
        raise HTTPException(404, f"Job {job_id} not found")
    if user.role != "admin" and job.added_by != user.name:
        raise HTTPException(403, "You can only delete jobs you created")
    remember_owner(job.case_name, case_owner(queue, job.case_name) or job.added_by, replace=False)
    try:
        queue.remove_job(job_id)
    except ValueError as exc:
        raise HTTPException(409, str(exc))
    return {"ok": True}


class ReorderBody(BaseModel):
    server_name: str
    job_ids: list[str]


@router.put("/reorder")
def reorder(body: ReorderBody, user: Session = Depends(admin_user), queue=Depends(manager)):
    queue.reorder_queue(body.server_name, body.job_ids)
    return {"ok": True}


class MoveBody(BaseModel):
    server_name: str


@router.put("/{job_id}/server")
def move_job(job_id: str, body: MoveBody, user: Session = Depends(admin_user), queue=Depends(manager)):
    """Admin only: reassign a WAITING job to another server."""
    try:
        queue.move_job(job_id, body.server_name)
    except ValueError as exc:
        raise HTTPException(409, str(exc))
    return {"ok": True}


class NoteBody(BaseModel):
    note: str


@router.put("/{job_id}/note")
def update_note(job_id: str, body: NoteBody, user: Session = Depends(job_editor_user), queue=Depends(manager)):
    """更新備註 —— admin 和 user 都可以編輯，visitor（唯讀帳號）不行。"""
    try:
        queue.set_note(job_id, body.note.strip())
    except ValueError as exc:
        raise HTTPException(404, str(exc))
    return {"ok": True}


# ---- LOGKILL_PATCH ----
@router.get("/{job_id}/log")
def job_log(job_id: str, lines: int = 300, page: int = 0,
            user: Session = Depends(current_user), queue=Depends(manager)):
    """Tail of workflow.log for a job (all logged-in roles, read-only)."""
    lines = max(10, min(int(lines), 2000))
    job = queue.get_job(job_id)
    if job is None or not job.work_dir:
        raise HTTPException(404, "Job not found")
    reader = getattr(queue.runner, "read_log_page", None)
    if reader is None:
        raise HTTPException(501, "This runner cannot read logs")
    res = reader(job.server_name, Path(job.work_dir) / "workflow.log", lines, page)
    if res is None:
        raise HTTPException(404, "workflow.log not found or server unreachable")
    text, cur, pages, total = res
    return {"job_id": job.id, "case_name": job.case_name, "status": job.status.value,
            "lines": lines, "page": cur, "pages": pages, "total": total, "text": text}
# ---- /LOGKILL_PATCH ----
