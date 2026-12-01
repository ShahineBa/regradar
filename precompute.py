import json
from pathlib import Path
from pipeline import TEXTES_PATH, run_pipeline


def main():
    with Path(TEXTES_PATH).open("r", encoding="utf-8") as f:
        textes = json.load(f)

    targets = [t for t in textes if not t.get("demo", False)]
    print(f"Pré-calcul sur {len(targets)} textes (hors texte démo)...")

    for t in targets:
        tid = t["id"]
        print(f"\n=== Analyse de {tid} : {t['titre']} ===")
        result = run_pipeline(
            tid,
            on_step=lambda agent, statut: print(f"  [{tid}] {agent} -> {statut}"),
        )
        concerned = [i for i in result["impacts"] if i["concerne"]]
        print(
            f"Terminé {tid}: {len(concerned)}/{len(result['impacts'])} clients concernés, "
            f"{len(result['alertes'])} alertes générées."
        )


if __name__ == "__main__":
    main()
