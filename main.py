import asyncio
import json
from pathlib import Path
from typing import Any, Dict, List, Optional

from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field
from sse_starlette.sse import EventSourceResponse

from pipeline import (
    ALERTES_PATH,
    CLIENTS_PATH,
    IMPACTS_PATH,
    TEXTES_PATH,
    _load_json,
    _save_json,
    run_pipeline_async,
)

BASE_DIR = Path(__file__).resolve().parent
STATIC_DIR = BASE_DIR / "static"

app = FastAPI(title="RegRadar API", version="1.0.0")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)


class ImpactStatusUpdate(BaseModel):
    statut: str = Field(..., pattern="^(nouveau|vu|traité)$")


class AlertReadUpdate(BaseModel):
    lue: bool = True


@app.get("/api/stats")
def get_stats(equipe: Optional[str] = Query(default=None)):
    clients: List[Dict[str, Any]] = _load_json(CLIENTS_PATH, [])
    textes: List[Dict[str, Any]] = _load_json(TEXTES_PATH, [])
    impacts: List[Dict[str, Any]] = _load_json(IMPACTS_PATH, [])
    alertes: List[Dict[str, Any]] = _load_json(ALERTES_PATH, [])

    if equipe:
        allowed_cids = {
            c["id"] for c in clients if c.get("equipe_deloitte", {}).get("nom") == equipe
        }
        impacts = [i for i in impacts if i.get("client_id") in allowed_cids]
        alertes = [a for a in alertes if a.get("equipe") == equipe]

    impacted_clients = {
        i["client_id"] for i in impacts if i.get("concerne") and (i.get("score") or 0) >= 1
    }
    exposition_totale = sum(
        float(i["amende_max_eur"])
        for i in impacts
        if i.get("concerne") and isinstance(i.get("amende_max_eur"), (int, float))
    )
    ca_expose_total = sum(
        float(i["ca_expose_eur"])
        for i in impacts
        if i.get("concerne") and isinstance(i.get("ca_expose_eur"), (int, float))
    )
    cout_conformite_total = sum(
        float(i["cout_conformite_eur"])
        for i in impacts
        if i.get("concerne") and isinstance(i.get("cout_conformite_eur"), (int, float))
    )
    alertes_critiques = sum(1 for i in impacts if (i.get("score") or 0) >= 4)

    return {
        "textes_suivis": len(textes),
        "clients_impactes": len(impacted_clients),
        "exposition_totale_eur": round(exposition_totale),
        "ca_expose_total_eur": round(ca_expose_total),
        "cout_conformite_total_eur": round(cout_conformite_total),
        "alertes_critiques": alertes_critiques,
        "alertes_non_lues": sum(1 for a in alertes if not a.get("lue", False)),
    }


@app.get("/api/clients")
def get_clients():
    return _load_json(CLIENTS_PATH, [])


@app.get("/api/clients/{client_id}")
def get_client(client_id: str):
    clients: List[Dict[str, Any]] = _load_json(CLIENTS_PATH, [])
    client = next((c for c in clients if c["id"] == client_id), None)
    if not client:
        raise HTTPException(status_code=404, detail="Client introuvable")
    impacts: List[Dict[str, Any]] = _load_json(IMPACTS_PATH, [])
    client_impacts = [i for i in impacts if i.get("client_id") == client_id]
    return {**client, "impacts": client_impacts}


@app.get("/api/textes")
def get_textes():
    textes: List[Dict[str, Any]] = _load_json(TEXTES_PATH, [])
    impacts: List[Dict[str, Any]] = _load_json(IMPACTS_PATH, [])
    result = []
    for t in textes:
        tid = t["id"]
        t_impacts = [i for i in impacts if i.get("texte_id") == tid]
        touches = sum(1 for i in t_impacts if i.get("concerne") and (i.get("score") or 0) >= 1)
        result.append(
            {
                **t,
                "clients_touches": touches,
                "analyse_disponible": len(t_impacts) > 0,
            }
        )
    return result


@app.get("/api/impacts")
def get_impacts(
    client_id: Optional[str] = Query(default=None),
    texte_id: Optional[str] = Query(default=None),
    equipe: Optional[str] = Query(default=None),
):
    impacts: List[Dict[str, Any]] = _load_json(IMPACTS_PATH, [])
    if client_id:
        impacts = [i for i in impacts if i.get("client_id") == client_id]
    if texte_id:
        impacts = [i for i in impacts if i.get("texte_id") == texte_id]
    if equipe:
        clients = _load_json(CLIENTS_PATH, [])
        allowed_cids = {
            c["id"] for c in clients if c.get("equipe_deloitte", {}).get("nom") == equipe
        }
        impacts = [i for i in impacts if i.get("client_id") in allowed_cids]
    return impacts


@app.get("/api/alertes")
def get_alertes(equipe: Optional[str] = Query(default=None)):
    alertes: List[Dict[str, Any]] = _load_json(ALERTES_PATH, [])
    if equipe:
        alertes = [a for a in alertes if a.get("equipe") == equipe]
    # Sort unread first, then highest score
    priority_rank = {"CRITIQUE": 3, "HAUTE": 2, "MOYENNE": 1}
    alertes.sort(
        key=lambda a: (
            0 if not a.get("lue", False) else 1,
            -priority_rank.get(a.get("priorite", "MOYENNE"), 0),
        )
    )
    return alertes


@app.patch("/api/impacts/{impact_id}")
def update_impact(impact_id: str, payload: ImpactStatusUpdate):
    impacts: List[Dict[str, Any]] = _load_json(IMPACTS_PATH, [])
    for imp in impacts:
        if imp.get("id") == impact_id:
            imp["statut"] = payload.statut
            _save_json(IMPACTS_PATH, impacts)
            return imp
    raise HTTPException(status_code=404, detail="Impact introuvable")


@app.patch("/api/alertes/{alerte_id}")
def update_alerte(alerte_id: str, payload: Optional[AlertReadUpdate] = None):
    alertes: List[Dict[str, Any]] = _load_json(ALERTES_PATH, [])
    lue = payload.lue if payload is not None else True
    for al in alertes:
        if al.get("id") == alerte_id:
            al["lue"] = lue
            _save_json(ALERTES_PATH, alertes)
            return al
    raise HTTPException(status_code=404, detail="Alerte introuvable")


@app.get("/api/analyse/{texte_id}/stream")
async def stream_analyse(texte_id: str):
    textes: List[Dict[str, Any]] = _load_json(TEXTES_PATH, [])
    if not any(t["id"] == texte_id for t in textes):
        raise HTTPException(status_code=404, detail="Texte introuvable")

    queue: asyncio.Queue = asyncio.Queue()

    def on_step(agent_name: str, statut: str) -> None:
        queue.put_nowait({"agent": agent_name, "statut": statut})

    async def runner_task():
        try:
            res = await run_pipeline_async(texte_id, on_step=on_step)
            await queue.put(
                {
                    "done": True,
                    "texte_id": texte_id,
                    "alertes_count": len(res.get("alertes", [])),
                    "clients_concernes": sum(1 for i in res.get("impacts", []) if i.get("concerne")),
                }
            )
        except Exception as exc:
            await queue.put({"done": True, "error": str(exc)})

    async def event_generator():
        task = asyncio.create_task(runner_task())
        try:
            while True:
                item = await queue.get()
                yield {"data": json.dumps(item, ensure_ascii=False)}
                if item.get("done"):
                    break
        finally:
            if not task.done():
                task.cancel()

    return EventSourceResponse(event_generator())


if STATIC_DIR.exists():
    app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


@app.get("/")
def serve_dashboard():
    index_path = STATIC_DIR / "index.html"
    if not index_path.exists():
        raise HTTPException(status_code=404, detail="Dashboard non trouvé")
    return FileResponse(str(index_path))
