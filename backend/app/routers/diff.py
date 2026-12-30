from __future__ import annotations

import subprocess
import sys
from pathlib import Path
from threading import Lock

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import Response
from pydantic import BaseModel, Field

from ..dependencies import current_user
from ..session import Session
from .viewer import _case, _child

router = APIRouter(prefix='/api/diff', tags=['diff'])
WORKER = Path(__file__).resolve().parents[3] / 'image_diff' / 'worker.py'
SUPPORTED_FILE = 'UT_static_p.png'
NO_CACHE = {'Cache-Control': 'no-store, private', 'X-Accel-Buffering': 'no'}
_active: set[str] = set()
_lock = Lock()


class Pair(BaseModel):
    main: str = Field(max_length=500)
    sub: str = Field(max_length=500)


class Generate(Pair):
    file: str = Field(max_length=160)
    low: float = Field(default=-0.5, ge=-6, lt=0)
    high: float = Field(default=0.5, gt=0, le=6)


def folders(pair: Pair):
    if not all(case.startswith('@case:') for case in (pair.main, pair.sub)):
        raise HTTPException(400, 'Select Main and Sub from Cases.')
    a, b = (_child(_case(case), 'y_direction') for case in (pair.main, pair.sub))
    if a == b:
        raise HTTPException(400, 'Choose two different cases.')
    return a, b


@router.post('/options')
def options(pair: Pair, user: Session = Depends(current_user)):
    a, b = folders(pair)

    paths = [folder / SUPPORTED_FILE for folder in (a, b)]
    return {'files': [SUPPORTED_FILE] if all(not p.is_symlink() and p.is_file() for p in paths) else []}


@router.post('/generate')
def generate(body: Generate, user: Session = Depends(current_user)):
    if body.file != SUPPORTED_FILE:
        raise HTTPException(400, 'Signed Diff currently supports UT_static_p.png only.')
    with _lock:
        if user.name in _active or len(_active) >= 2:
            raise HTTPException(429, 'Diff is busy. Try Generate again in a moment.', headers={'Retry-After': '3'})
        _active.add(user.name)
    try:
        a, b = folders(body)
        paths = []
        for folder in (a, b):
            path = _child(folder, body.file)
            if (folder / body.file).is_symlink() or not path.is_file():
                raise HTTPException(404, 'The PNG is not available in both y_direction folders.')
            if path.stat().st_size > 32 * 1024 * 1024:
                raise HTTPException(422, 'Source PNG exceeds the size limit.')
            paths.append(str(path))
        try:
            run = subprocess.run([sys.executable, str(WORKER), *paths, str(body.low), str(body.high)],
                                 capture_output=True, timeout=25, check=False)
        except subprocess.TimeoutExpired:
            raise HTTPException(504, 'Diff took too long. Try another slice or try again.') from None
        if run.returncode in (3, 4, 5, 6):
            raise HTTPException(422, {3: 'PNG dimensions differ; the images cannot be aligned.',
                                      4: 'Source PNG exceeds the pixel limit.',
                                      5: 'A source PNG could not be read.',
                                      6: 'The PNGs do not match the supported UT Cp color bar. Use same-view exports with the reference Cp −5 to +1 scale.'}[run.returncode])
        if run.returncode or not run.stdout.startswith(b'\x89PNG\r\n\x1a\n'):
            raise HTTPException(503, 'Diff engine is unavailable.')
        return Response(run.stdout, media_type='image/png', headers=NO_CACHE)
    finally:
        with _lock:
            _active.remove(user.name)
