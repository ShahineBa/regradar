import os
from typing import Callable, Optional
from google.adk.agents import LlmAgent, SequentialAgent
from google.adk.agents.callback_context import CallbackContext
from google.genai import types

DEFAULT_MODEL = os.getenv("REGRADAR_MODEL", "gemini-4-hydrogen")


def _make_config(thinking_level: str, use_thinking: bool = True) -> types.GenerateContentConfig:
    kwargs = {"response_mime_type": "application/json"}
    if use_thinking:
        kwargs["thinking_config"] = types.ThinkingConfig(thinking_level=thinking_level)
    return types.GenerateContentConfig(**kwargs)


def create_regradar_pipeline(
    on_step: Optional[Callable[[str, str], None]] = None,
    model_name: Optional[str] = None,
    use_thinking: bool = True,
) -> SequentialAgent:
    model = model_name or DEFAULT_MODEL

    def before_cb(callback_context: CallbackContext):
        if on_step:
            on_step(callback_context.agent_name, "en_cours")
        return None

    def after_cb(callback_context: CallbackContext):
        if on_step:
            on_step(callback_context.agent_name, "termine")
        return None

    veille = LlmAgent(
        name="veille",
        model=model,
        description="Analyse le statut législatif, la probabilité d'adoption et le résumé du texte.",
        instruction=(
            "Tu es l'agent Veille de RegRadar. Tu reçois un texte législatif français (TEXTE).\n"
            "Produis un JSON valide uniquement (sans markdown) :\n"
            '{"texte_id":"...","titre":"...","type":"...","statut":"...",'
            '"stade":"voté|en cours","probabilite_adoption":"élevée|moyenne|faible",'
            '"justification_probabilite":"1 phrase basée sur le statut",'
            '"horizon_application":"date ou estimation","resume_3_lignes":"...",'
            '"secteurs_concernes":["..."]}\n'
            'N\'invente rien. Si une information manque : "Non déterminé".'
        ),
        generate_content_config=_make_config("low", use_thinking),
        output_key="veille",
        before_agent_callback=before_cb,
        after_agent_callback=after_cb,
    )

    traducteur = LlmAgent(
        name="traducteur",
        model=model,
        description="Extrait les obligations concrètes pour les entreprises.",
        instruction=(
            "Tu es l'agent Traducteur juridique de RegRadar. À partir de TEXTE et de {veille}, "
            "extrais au maximum 8 obligations pour les entreprises.\n"
            "Produis un JSON valide uniquement (une liste JSON) :\n"
            '[{"id":"O1","resume_juridique":"...","traduction_concrete":"ce que l\'entreprise doit FAIRE, '
            'en une phrase simple qu\'un dirigeant de PME comprend",'
            '"entreprises_visees":"seuils effectif/CA/secteur","date_application":"...",'
            '"sanction_prevue":"telle qu\'écrite dans le texte, sinon \'Non précisée dans le texte\'",'
            '"reference":"Art. X"}]\n'
            "Chaque obligation cite un article de TEXTE. Aucune connaissance extérieure."
        ),
        generate_content_config=_make_config("high", use_thinking),
        output_key="obligations",
        before_agent_callback=before_cb,
        after_agent_callback=after_cb,
    )

    analyste = LlmAgent(
        name="analyste",
        model=model,
        description="Évalue l'impact business réel et attribue un score sur 5 pour chaque client.",
        instruction=(
            "Tu es l'agent Analyste business de RegRadar. Tu connais le business model de chaque client "
            "de CLIENTS (secteur, effectif, CA, répartition du CA en %, activités sensibles).\n"
            "Pour CHAQUE client de CLIENTS, avec {obligations} :\n"
            "1. Le client est-il concerné ? Vérifie les seuils et le secteur. Ne force jamais un impact : "
            "un client non concerné est un résultat normal.\n"
            "2. Si oui : décris l'impact RÉEL et concret (quelle ligne de revenu est touchée et quel % du CA, "
            "quel process change, quel coût apparaît).\n"
            "3. Donne un SCORE sur 5 : 1 = négligeable, 2 = faible (administratif), 3 = modéré (process à changer, "
            "coût notable), 4 = fort (offre ou marges touchées), 5 = critique (modèle économique menacé). "
            "Justifie-le en 1 phrase qui cite la ligne de business model.\n"
            "Produis un JSON valide uniquement (une liste couvrant TOUS les clients de CLIENTS) :\n"
            '[{"client_id":"C01","concerne":true,"obligations_ids":["O1"],"impact_reel":"...",'
            '"ligne_business_touchee":"...","pct_ca_expose":0,"score":0,"justification_score":"..."}] '
            "(score = 0, pct_ca_expose = 0, obligations_ids = [] si non concerné)"
        ),
        generate_content_config=_make_config("high", use_thinking),
        output_key="analyse",
        before_agent_callback=before_cb,
        after_agent_callback=after_cb,
    )

    chiffrage = LlmAgent(
        name="chiffrage",
        model=model,
        description="Chiffre les amendes maximales, coûts de conformité et CA exposé.",
        instruction=(
            "Tu es l'agent Chiffrage de RegRadar. Pour chaque client concerné (concerne=true) dans {analyse}, "
            "en utilisant le CA en M€ (ca_meur * 1 000 000 €) de CLIENTS et {obligations} :\n"
            "1. amende_max_eur : uniquement d'après sanction_prevue de {obligations}. Si c'est un % du CA, "
            "calcule-le sur le CA du client et montre le calcul. Si aucune sanction n'est précisée : null, "
            'avec "Sanction non précisée dans le texte".\n'
            "2. cout_conformite_eur : grille TJM = 1200 €, jours par score {1:0, 2:3, 3:10, 4:25, 5:45}. "
            "Montre le calcul.\n"
            "3. ca_expose_eur = CA en euros x pct_ca_expose / 100.\n"
            "4. urgence_mois (entier) avant la date d'application (nous sommes en novembre 2026).\n"
            "Étiquette chaque chiffre FAIT (issu du texte) ou HYPOTHÈSE (issu de la grille).\n"
            "Produis un JSON valide uniquement :\n"
            '[{"client_id":"C01","amende_max_eur":null,"calcul_amende":"...","cout_conformite_eur":0,'
            '"calcul_cout":"...","ca_expose_eur":0,"echeance":"...","urgence_mois":12}]'
        ),
        generate_content_config=_make_config("high", use_thinking),
        output_key="chiffrage",
        before_agent_callback=before_cb,
        after_agent_callback=after_cb,
    )

    critique = LlmAgent(
        name="critique",
        model=model,
        description="Vérifie les références d'articles, seuils, calculs et cohérence des scores.",
        instruction=(
            "Tu es l'agent Critique de RegRadar. Relis {obligations}, {analyse} et {chiffrage}. "
            "Pour chaque client concerné, vérifie les références d'articles dans TEXTE, les seuils d'applicabilité, "
            "les calculs (refais-les) et la cohérence du score avec l'impact décrit. "
            "Si le texte est encore en navette ({veille}), signale qu'il peut évoluer.\n"
            "Produis un JSON valide uniquement :\n"
            '[{"client_id":"C01","corrections":[],"confiance":"élevée|moyenne|faible",'
            '"score_fiabilite_10":8,"points_a_valider":[]}]'
        ),
        generate_content_config=_make_config("high", use_thinking),
        output_key="critique",
        before_agent_callback=before_cb,
        after_agent_callback=after_cb,
    )

    alerte = LlmAgent(
        name="alerte",
        model=model,
        description="Génère les alertes actionnables pour les équipes Deloitte.",
        instruction=(
            "Tu es l'agent Alerte de RegRadar. Pour chaque client dont le score est >= 3 dans {analyse}, "
            "en utilisant {chiffrage} et CLIENTS :\n"
            "priorité : 5 = CRITIQUE, 4 = HAUTE, 3 = MOYENNE. Destinataire : equipe_deloitte.nom du client. "
            "Message de 3 lignes max (ce qui change, impact pour le client, échéance) + 1 action recommandée.\n"
            "Si audite_par_deloitte = true dans CLIENTS : flag_independance = true et ajoute à la fin du message : "
            '"⚠️ Client audité par Deloitte : vérifier les règles d\'indépendance avant toute proposition de mission."\n'
            "Produis un JSON valide uniquement :\n"
            '[{"client_id":"C01","equipe":"...","priorite":"CRITIQUE|HAUTE|MOYENNE","titre":"...",'
            '"message":"...","action_recommandee":"...","flag_independance":false}]'
        ),
        generate_content_config=_make_config("low", use_thinking),
        output_key="alertes",
        before_agent_callback=before_cb,
        after_agent_callback=after_cb,
    )

    return SequentialAgent(
        name="regradar_pipeline",
        description="Pipeline multi-agent RegRadar (6 agents séquentiels).",
        sub_agents=[veille, traducteur, analyste, chiffrage, critique, alerte],
    )


root_agent = create_regradar_pipeline()
