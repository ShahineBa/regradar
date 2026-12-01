import asyncio
import json
import os
import re
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from dotenv import load_dotenv
from google.adk.runners import Runner
from google.adk.sessions import InMemorySessionService
from google.genai import types

from regradar_agent.agent import create_regradar_pipeline

load_dotenv()

BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "data"
CLIENTS_PATH = DATA_DIR / "clients.json"
TEXTES_PATH = DATA_DIR / "textes.json"
IMPACTS_PATH = DATA_DIR / "impacts.json"
ALERTES_PATH = DATA_DIR / "alertes.json"


def _load_json(path: Path, default: Any = None) -> Any:
    if not path.exists():
        return [] if default is None else default
    with path.open("r", encoding="utf-8") as f:
        return json.load(f)


def _save_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.with_suffix(".json.tmp")
    with tmp_path.open("w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    tmp_path.replace(path)


def parse_json_output(raw: Any, default: Any = None) -> Any:
    if raw is None:
        return default
    if isinstance(raw, (dict, list)):
        return raw
    text = str(raw).strip()
    if not text:
        return default
    # Strip markdown code fences if present
    fenced = re.search(r"```(?:json)?\s*([\s\S]*?)```", text)
    if fenced:
        text = fenced.group(1).strip()
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        # Try finding the outermost JSON object or array
        for open_ch, close_ch in [("[", "]"), ("{", "}")]:
            start = text.find(open_ch)
            end = text.rfind(close_ch)
            if start != -1 and end != -1 and end > start:
                try:
                    return json.loads(text[start : end + 1])
                except json.JSONDecodeError:
                    pass
    return default


async def run_pipeline_async(
    texte_id: str,
    on_step: Optional[Callable[[str, str], None]] = None,
    model_name: Optional[str] = None,
    use_thinking: bool = True,
) -> Dict[str, Any]:
    clients: List[Dict[str, Any]] = _load_json(CLIENTS_PATH, [])
    textes: List[Dict[str, Any]] = _load_json(TEXTES_PATH, [])
    texte = next((t for t in textes if t["id"] == texte_id), None)
    if not texte:
        raise ValueError(f"Texte introuvable : {texte_id}")

    # Strip previous veille enrichment before feeding TEXTE to the agents
    texte_input = {
        k: v
        for k, v in texte.items()
        if k in {"id", "source", "type", "titre", "statut", "date_derniere_etape", "url", "articles"}
    }

    pipeline = create_regradar_pipeline(
        on_step=on_step,
        model_name=model_name,
        use_thinking=use_thinking,
    )
    session_service = InMemorySessionService()
    app_name = "regradar"
    user_id = "regradar_system"
    session_id = f"run_{texte_id}_{uuid.uuid4().hex[:8]}"

    runner = Runner(
        app_name=app_name,
        agent=pipeline,
        session_service=session_service,
        auto_create_session=True,
    )

    prompt_payload = (
        f"TEXTE :\n{json.dumps(texte_input, ensure_ascii=False, indent=2)}\n\n"
        f"CLIENTS :\n{json.dumps(clients, ensure_ascii=False, indent=2)}"
    )
    user_message = types.Content(
        role="user",
        parts=[types.Part(text=prompt_payload)],
    )

    async for _event in runner.run_async(
        user_id=user_id,
        session_id=session_id,
        new_message=user_message,
    ):
        pass

    session = await session_service.get_session(
        app_name=app_name,
        user_id=user_id,
        session_id=session_id,
    )
    state = session.state if session else {}

    veille = parse_json_output(state.get("veille"), {})
    obligations = parse_json_output(state.get("obligations"), [])
    analyse = parse_json_output(state.get("analyse"), [])
    chiffrage = parse_json_output(state.get("chiffrage"), [])
    critique = parse_json_output(state.get("critique"), [])
    alertes_raw = parse_json_output(state.get("alertes"), [])

    if not isinstance(obligations, list):
        obligations = []
    if not isinstance(analyse, list):
        analyse = []
    if not isinstance(chiffrage, list):
        chiffrage = []
    if not isinstance(critique, list):
        critique = []
    if not isinstance(alertes_raw, list):
        alertes_raw = []

    obs_by_id = {o.get("id"): o for o in obligations if isinstance(o, dict) and o.get("id")}
    chiffrage_by_client = {c.get("client_id"): c for c in chiffrage if isinstance(c, dict)}
    critique_by_client = {c.get("client_id"): c for c in critique if isinstance(c, dict)}
    analyse_by_client = {a.get("client_id"): a for a in analyse if isinstance(a, dict)}
    clients_by_id = {c["id"]: c for c in clients}

    now_iso = datetime.now(timezone.utc).isoformat()
    new_impacts: List[Dict[str, Any]] = []

    for client in clients:
        cid = client["id"]
        a = analyse_by_client.get(cid, {})
        concerne = bool(a.get("concerne", False))
        score = int(a.get("score", 0) or 0) if concerne else 0
        ob_ids = a.get("obligations_ids", []) if concerne else []
        if not isinstance(ob_ids, list):
            ob_ids = []

        matched_obs = [obs_by_id[oid] for oid in ob_ids if oid in obs_by_id]
        traductions = [o.get("traduction_concrete", "") for o in matched_obs if o.get("traduction_concrete")]
        refs = []
        for o in matched_obs:
            ref = o.get("reference")
            if ref and ref not in refs:
                refs.append(ref)

        ch = chiffrage_by_client.get(cid, {}) if concerne else {}
        cr = critique_by_client.get(cid, {}) if concerne else {}

        impact_record = {
            "id": f"IMP-{texte_id}-{cid}",
            "client_id": cid,
            "texte_id": texte_id,
            "concerne": concerne,
            "traduction_concrete": " | ".join(traductions) if traductions else (
                "Aucune obligation applicable identifiée pour ce client."
                if not concerne
                else a.get("impact_reel", "")
            ),
            "obligations_detail": matched_obs,
            "impact_reel": a.get("impact_reel", "Client non concerné au regard des seuils et du secteur d'activité.")
            if concerne
            else "Client non concerné au regard des seuils et du secteur d'activité.",
            "ligne_business_touchee": a.get("ligne_business_touchee", "Aucune") if concerne else "Aucune",
            "pct_ca_expose": float(a.get("pct_ca_expose", 0) or 0) if concerne else 0,
            "score": score,
            "justification_score": a.get("justification_score", "Non concerné par les dispositions du texte.")
            if concerne
            else a.get("justification_score", "Secteur ou seuils hors du champ d'application."),
            "amende_max_eur": ch.get("amende_max_eur") if concerne else None,
            "calcul_amende": ch.get("calcul_amende", "Sanction non précisée dans le texte")
            if concerne
            else "Non applicable",
            "cout_conformite_eur": ch.get("cout_conformite_eur", 0) if concerne else 0,
            "calcul_cout": ch.get("calcul_cout", "") if concerne else "Non applicable",
            "ca_expose_eur": ch.get("ca_expose_eur", 0) if concerne else 0,
            "echeance": ch.get("echeance", veille.get("horizon_application", "Non déterminé"))
            if concerne
            else "Non applicable",
            "urgence_mois": ch.get("urgence_mois") if concerne else None,
            "confiance": cr.get("confiance", "élevée" if not concerne else "moyenne"),
            "score_fiabilite_10": cr.get("score_fiabilite_10", 9 if not concerne else 7),
            "points_a_valider": cr.get("points_a_valider", []),
            "corrections": cr.get("corrections", []),
            "references": refs,
            "statut": "nouveau",
            "cree_le": now_iso,
        }
        new_impacts.append(impact_record)

    # Merge into data/impacts.json
    existing_impacts: List[Dict[str, Any]] = _load_json(IMPACTS_PATH, [])
    filtered_impacts = [imp for imp in existing_impacts if imp.get("texte_id") != texte_id]
    filtered_impacts.extend(new_impacts)
    _save_json(IMPACTS_PATH, filtered_impacts)

    # Build and save alerts into data/alertes.json
    new_alerts: List[Dict[str, Any]] = []
    for idx, al in enumerate(alertes_raw, start=1):
        if not isinstance(al, dict):
            continue
        cid = al.get("client_id", "")
        client = clients_by_id.get(cid, {})
        audite = bool(client.get("audite_par_deloitte", False))
        flag_indep = bool(al.get("flag_independance", audite)) or audite
        equipe = al.get("equipe") or client.get("equipe_deloitte", {}).get("nom", "Équipe Deloitte")
        msg = al.get("message", "")
        indep_notice = "⚠️ Client audité par Deloitte : vérifier les règles d'indépendance avant toute proposition de mission."
        if flag_indep and "indépendance" not in msg.lower():
            msg = f"{msg}\n{indep_notice}".strip()

        new_alerts.append(
            {
                "id": f"ALT-{texte_id}-{cid or idx}",
                "texte_id": texte_id,
                "client_id": cid,
                "client_nom": client.get("nom", cid),
                "equipe": equipe,
                "priorite": al.get("priorite", "MOYENNE"),
                "titre": al.get("titre", f"Alerte réglementaire — {client.get('nom', cid)}"),
                "message": msg,
                "action_recommandee": al.get("action_recommandee", ""),
                "flag_independance": flag_indep,
                "score": analyse_by_client.get(cid, {}).get("score", 3),
                "lue": False,
                "cree_le": now_iso,
            }
        )

    existing_alerts: List[Dict[str, Any]] = _load_json(ALERTES_PATH, [])
    filtered_alerts = [a for a in existing_alerts if a.get("texte_id") != texte_id]
    filtered_alerts.extend(new_alerts)
    _save_json(ALERTES_PATH, filtered_alerts)

    # Enrich data/textes.json with veille output
    if isinstance(veille, dict) and veille:
        for t in textes:
            if t["id"] == texte_id:
                t["veille"] = veille
                t["stade"] = veille.get("stade", t.get("stade"))
                t["probabilite_adoption"] = veille.get("probabilite_adoption")
                t["justification_probabilite"] = veille.get("justification_probabilite")
                t["horizon_application"] = veille.get("horizon_application")
                t["resume_3_lignes"] = veille.get("resume_3_lignes")
                t["secteurs_concernes"] = veille.get("secteurs_concernes", [])
                t["analyse_effectuee"] = True
                break
        _save_json(TEXTES_PATH, textes)

    return {
        "texte_id": texte_id,
        "veille": veille,
        "obligations_count": len(obligations),
        "impacts": new_impacts,
        "alertes": new_alerts,
    }


def run_pipeline(
    texte_id: str,
    on_step: Optional[Callable[[str, str], None]] = None,
    model_name: Optional[str] = None,
    use_thinking: bool = True,
) -> Dict[str, Any]:
    return asyncio.run(
        run_pipeline_async(
            texte_id=texte_id,
            on_step=on_step,
            model_name=model_name,
            use_thinking=use_thinking,
        )
    )
