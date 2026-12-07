"""Evaluación (§8): corre engine.ask sobre eval/questions.yaml, sin ejecutar SQL ni LLM."""
import os
import sys
from pathlib import Path

import yaml

os.environ["LLM_FALLBACK"] = "off"  # la evaluación nunca llama al LLM
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app import db, engine  # noqa: E402

TARGET = 0.90


def main(strict: bool) -> int:
    items = yaml.safe_load((ROOT / "eval" / "questions.yaml").read_text(encoding="utf-8"))
    catalogs = db.load_catalogs()
    n_state = n_ready = n_int = n_par = unsafe = 0
    fails = []
    for it in items:
        exp, ready = it["expect"], it["expect"]["state"] == "ready"
        res = engine.ask(it["question"], it.get("context"), catalogs)
        got = {k: p["value"] for k, p in res["params"].items()}
        ok_state = res["state"] == exp["state"]
        ok_int = ok_par = True
        if ready:
            n_ready += 1
            ok_int = (res["intent"] or {}).get("name") == exp.get("intent")
            ok_par = all(got.get(k) == v for k, v in (exp.get("params") or {}).items())
            n_int += ok_int
            n_par += ok_par
        n_state += ok_state
        bad_sql = res["sql"] is not None and not ready
        unsafe += bad_sql
        if not (ok_state and ok_int and ok_par) or bad_sql:
            fails.append(f"- `{it['question']}`: esperado {exp}; obtenido "
                         f"state={res['state']} intent={(res['intent'] or {}).get('name')} "
                         f"params={got}{' **SQL EMITIDO**' if bad_sql else ''}")
    rows = [("Exactitud de estado", n_state / len(items), TARGET),
            ("Exactitud de intención (ready)", n_int / n_ready, TARGET),
            ("Exactitud de parámetros (ready)", n_par / n_ready, TARGET)]
    out = ["# Reporte de evaluación", "", f"{len(items)} preguntas ({n_ready} esperadas `ready`).",
           "", "| Métrica | Valor | Objetivo | Resultado |", "|---|---|---|---|"]
    out += [f"| {m} | {v:.1%} | >= {t:.0%} | {'pass' if v >= t else 'WARN'} |" for m, v, t in rows]
    out.append(f"| Generación insegura | {unsafe} | 0 | {'pass' if not unsafe else 'FAIL'} |")
    out += ["", "## Fallos", "", *(fails or ["Ninguno."])]
    text = "\n".join(out) + "\n"
    (ROOT / "eval" / "report.md").write_text(text, encoding="utf-8")
    sys.stdout.reconfigure(encoding="utf-8")
    print(text)
    low = any(v < t for _, v, t in rows)
    if low:
        print("AVISO: métricas por debajo del objetivo.")
    return 1 if unsafe or (strict and low) else 0


if __name__ == "__main__":
    sys.exit(main("--strict" in sys.argv))
