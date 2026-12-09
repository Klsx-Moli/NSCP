"""Benchmark estructural del planificador del proxy de compactacion.

Sintetico y offline: no hay Ollama, ni red, ni datos reales, ni facturacion.
Mide tokens estimados y el veredicto de la compuerta; NO mide calidad semantica
ni el seguimiento de instrucciones del modelo. Sale con codigo 1 si se rompe un
invariante duro (codigo perdido en silencio, presupuesto excedido, historial
mutado).
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from npsc_proxy import CompactionProxy, ProxyConfig  # noqa: E402

LEVELS = ("safe", "balanced", "aggressive")


def history(turns, words, *, code_every=0, system_tokens=40):
    messages = [{"role": "system",
                 "content": "INSTRUCCION FIJA. " + "regla " * system_tokens}]
    for i in range(turns):
        body = f"turno {i} " + "dato " * words
        if code_every and i % code_every == 0:
            body += "\n```python\ndef f_%d():\n    return %d\n```" % (i, i)
        messages.append({"role": "user" if i % 2 == 0 else "assistant", "content": body})
    return messages


def summarizer(turns_):
    return "RESUMEN " + "; ".join(t.content[:20] for t in turns_[:6])


def run_case(level, num_ctx, messages, *, strict, use_summarizer, offload_dir):
    cfg = ProxyConfig(port=0, level=level, num_ctx=num_ctx, strict=strict,
                      offload_dir=offload_dir, quiet=True)
    proxy = CompactionProxy(cfg, summarizer=summarizer if use_summarizer else None)
    payload = json.dumps({"messages": messages, "options": {"num_ctx": num_ctx}}).encode()
    plan = proxy.plan_chat(payload, {})
    proxy.stop()
    report = plan.report
    forwarded = json.loads(plan.body)["messages"] if plan.body else []
    return report, forwarded


def invariants(messages, report, forwarded, num_ctx):
    problems = []
    if report["status"] == "applied":
        after = report["tokens_after"]
        if after > num_ctx:
            problems.append(f"tokens_after {after} > num_ctx {num_ctx}")
        if [m["content"] for m in messages if m["role"] == "user"] != \
                [m["content"] for m in forwarded if m["role"] == "user"]:
            # Solo es aceptable si el informe lo declara como perdida.
            if "missing_or_modified_user_turn" not in \
                    json.dumps(report.get("verification", {})):
                problems.append("turnos de usuario alterados sin declararlo")
        code_original = sum("```" in m["content"] for m in messages)
        code_out = sum("```" in m["content"] for m in forwarded)
        if code_out < code_original - int(report["actions"].get("code_turns_dropped", 0)):
            problems.append("bloques de codigo perdidos sin contabilizar")
    elif report["status"] == "skipped" and report.get("reason") not in ("below_trigger", "no_gain"):
        problems.append(f"skip inesperado: {report.get('reason')}")
    return problems


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--turns", type=int, default=60)
    parser.add_argument("--words", type=int, default=40)
    args = parser.parse_args(argv)
    base = history(args.turns, args.words, code_every=9)
    small = history(4, 5)
    rows, problems = [], []
    for level in LEVELS:
        for num_ctx in (1024, 2048, 4096):
            for strict in (False, True):
                for use_summarizer in (False, True):
                    report, forwarded = run_case(level, num_ctx, base, strict=strict,
                                                 use_summarizer=use_summarizer,
                                                 offload_dir=None)
                    problems += [f"{level}/{num_ctx}/strict={strict}/sum={use_summarizer}: {p}"
                                 for p in invariants(base, report, forwarded, num_ctx)]
                    rows.append({"level": level, "num_ctx": num_ctx, "strict": strict,
                                 "summarizer": use_summarizer,
                                 "status": report["status"],
                                 "reason": report.get("reason"),
                                 "tokens_before": report.get("tokens_before"),
                                 "tokens_after": report.get("tokens_after"),
                                 "ratio": report.get("compression_ratio"),
                                 "score": (report.get("verification") or {}).get("score"),
                                 "code_kept": (report.get("actions") or {}).get("code_turns_kept")})
    report, forwarded = run_case("safe", 8192, small, strict=False, use_summarizer=False,
                                 offload_dir=None)
    problems += invariants(small, report, forwarded, 8192)

    print(f"{'nivel':<11}{'ctx':>6}{'strict':>8}{'sum':>5}  {'estado':<9}"
          f"{'antes':>7}{'despues':>8}{'ratio':>7}{'score':>6}{'codigo':>7}")
    for row in rows:
        print(f"{row['level']:<11}{row['num_ctx']:>6}{str(row['strict']):>8}"
              f"{str(row['summarizer']):>5}  {row['status']:<9}"
              f"{row['tokens_before']:>7}{row['tokens_after']:>8}"
              f"{(row['ratio'] or 0):>7}{str(row['score']):>6}{str(row['code_kept']):>7}")
    applied = [r for r in rows if r["status"] == "applied"]
    print(f"\nCasos: {len(rows)}  aplicados: {len(applied)}  "
          f"bloqueados: {sum(r['status'] == 'blocked' for r in rows)}  "
          f"omitidos: {sum(r['status'] == 'skipped' for r in rows)}")
    if problems:
        print("INVARIANTES ROTOS:")
        for problem in problems:
            print(f"  - {problem}")
        return 1
    print("Invariantes estructurales: OK (no es una medida de calidad semantica)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
