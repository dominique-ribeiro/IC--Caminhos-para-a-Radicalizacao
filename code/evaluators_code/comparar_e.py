# -*- coding: utf-8 -*-
"""
comparar_e.py: a mesma simulação (simular.py, Leiden com partida quente, gamma por
round no modo raiz) com valores diferentes do expoente e em gamma = gamma0 * (W/W0)^e,
e a comparação entre elas.

Cada e roda num processo próprio (em paralelo: o Leiden usa um núcleo só) e grava numa
pasta própria, clusters/simulacao/dia<d>_e<e>/, com a página dela (simulacao.html) e os
CSVs. Cada simulação continua de onde parou se o programa for interrompido. No fim:
  clusters/simulacao/comparar_e_dia<d>.png   seis painéis, uma cor por e
  clusters/simulacao/comparar_e_dia<d>.csv   uma linha por e
e a tabela no terminal.

Uso (de qualquer pasta, com simular.py ao lado):
    python3 comparar_e.py                          # e = 0,3 / 0,5 / 0,7, com --estabilidade
    python3 comparar_e.py --es 0.2,0.5,1 --sem-estabilidade
    python3 comparar_e.py --so-comparar            # só refaz a comparação com o que já rodou
    python3 comparar_e.py -- --r 15 --p 0.5         # depois de "--": vai direto para o simular.py
"""

import os, sys; sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # code/
import caminhos  # noqa: E402,F401  (pastas do código no import; os dados em data_pure/)
import argparse
import csv
import os
import subprocess
import sys
import time

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt                  # noqa: E402
import matplotlib.ticker                         # noqa: E402

argv = sys.argv[1:]
extra = []
if "--" in argv:
    extra = argv[argv.index("--") + 1:]
    argv = argv[:argv.index("--")]
ap = argparse.ArgumentParser()
ap.add_argument("--dia", default="1")
ap.add_argument("--es", default="0.3,0.5,0.7")
ap.add_argument("--sem-estabilidade", action="store_true")
ap.add_argument("--so-comparar", action="store_true")
ap.add_argument("--paralelo", type=int, default=3, help="quantas simulações ao mesmo tempo")
args = ap.parse_args(argv)
ES = [float(x) for x in args.es.split(",")]
BASE = os.path.join(caminhos.ANALISE_CLUSTERS, "simulacao")
CORES = ["#2a78d6", "#d6452a", "#2aa876", "#b05ad6", "#d69a2a", "#1d1d1f"]
TINTA_FRACA, GRADE = "#52514e", "#e4e3df"


def pasta(e):
    return os.path.join(BASE, f"dia{args.dia}_e{e:g}")


# ---------------------------------------------------------------- rodar
if not args.so_comparar:
    fila = list(ES)
    rodando = {}
    while fila or rodando:
        while fila and len(rodando) < args.paralelo:
            e = fila.pop(0)
            os.makedirs(pasta(e), exist_ok=True)
            cmd = [sys.executable, os.path.join(caminhos.CODIGO, "analysing_code", "simular.py"), "--dia", args.dia, "--algoritmo", "leiden-quente",
                   "--gamma-modo", "raiz", "--gamma-expoente", str(e), "--pasta-saida", pasta(e)]
            cmd += [] if args.sem_estabilidade else ["--estabilidade"]
            cmd += extra
            log = open(os.path.join(pasta(e), "log.txt"), "a", encoding="utf-8")
            rodando[e] = (subprocess.Popen(cmd, stdout=log, stderr=subprocess.STDOUT), log, time.time())
            print(f"e = {e:g}: rodando (acompanhe em {os.path.join(pasta(e), 'log.txt')})", flush=True)
        time.sleep(5)
        for e, (proc, log, t0) in list(rodando.items()):
            if proc.poll() is not None:
                log.close()
                del rodando[e]
                print(f"e = {e:g}: {'terminou' if proc.returncode == 0 else f'PAROU com erro {proc.returncode}'} "
                      f"({(time.time() - t0) / 60:.0f} min)", flush=True)


# ---------------------------------------------------------------- ler
def ler(e, nome):
    arq = os.path.join(pasta(e), nome)
    if not os.path.isfile(arq):
        return []
    with open(arq, newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def num(x, padrao=0.0):
    try:
        return float(x)
    except (TypeError, ValueError):
        return padrao


dados = {}
for e in ES:
    rod = ler(e, "rodadas.csv")
    if not rod:
        print(f"e = {e:g}: sem rodadas.csv em {pasta(e)} (rodou?)")
        continue
    dados[e] = {"rod": rod, "dir": ler(e, "direcoes.csv"), "est": ler(e, "estabilidade.csv")}
if not dados:
    raise SystemExit("Nada para comparar.")

linhas = []
for e, d in dados.items():
    rod = d["rod"][1:]
    ult = d["rod"][-1]
    st = {}
    for r in d["dir"]:
        st[r["status"]] = st.get(r["status"], 0) + 1
    soma = lambda c: int(sum(num(r.get(c)) for r in rod))  # noqa: E731
    aris = [num(r["ARI_anterior"]) for r in rod if r.get("ARI_anterior") not in ("", None)]
    qf = [num(r["ARI_quente_fresco"]) for r in rod if r.get("ARI_quente_fresco") not in ("", None)]
    est = {}
    for r in d["est"]:
        est.setdefault(r["teste"], []).append(num(r["ARI"]))
    linhas.append({
        "e": e, "rounds": len(rod), "videos_grafo": int(num(ult["videos_grafo"])),
        "gamma_final": round(num(ult.get("gamma"), 1), 2), "clusters_final": int(num(ult["clusters"])),
        "direcoes": len(d["dir"]), "feita": st.get("feita", 0), "sem_saida": st.get("sem_saida", 0),
        "absorvida": st.get("absorvida", 0), "dividida": st.get("dividida", 0),
        "divide": soma("n_divide"), "new": soma("n_new"), "fusoes": soma("n_fusoes"), "inside": soma("n_inside"),
        "dissolvidos": soma("dissolvidos"),
        "eventos_por_round": round((soma("n_divide") + soma("n_new") + soma("dissolvidos")) / max(len(rod), 1), 2),
        "ARI_round_medio": round(sum(aris) / len(aris), 3) if aris else None,
        "ARI_quente_zero": round(sum(qf) / len(qf), 3) if qf else None,
        "rounds_do_zero": sum(1 for r in rod if r.get("refeito") == "True"),
        "ARI_sementes": round(sum(est["semente"]) / len(est["semente"]), 3) if est.get("semente") else None,
        "ARI_sem_20pct": round(sum(est["comentaristas"]) / len(est["comentaristas"]), 3)
        if est.get("comentaristas") else None,
    })

with open(os.path.join(BASE, f"comparar_e_dia{args.dia}.csv"), "w", newline="", encoding="utf-8") as f:
    w = csv.DictWriter(f, list(linhas[0]))
    w.writeheader()
    w.writerows(linhas)

campos = [("e", "e", "{:g}"), ("rounds", "rounds", "{}"), ("videos_grafo", "vídeos", "{:,}"),
          ("gamma_final", "γ final", "{:.2f}"), ("clusters_final", "clusters", "{}"), ("direcoes", "direções", "{}"),
          ("feita", "feitas", "{}"), ("divide", "divide", "{}"), ("new", "new", "{}"), ("fusoes", "fusões", "{}"),
          ("dissolvidos", "dissolv.", "{}"), ("eventos_por_round", "ev/round", "{:.2f}"),
          ("ARI_round_medio", "ARI round", "{:.2f}"), ("ARI_quente_zero", "quente×zero", "{:.2f}"),
          ("ARI_sementes", "ARI sem.", "{:.2f}"), ("ARI_sem_20pct", "ARI -20%", "{:.2f}")]
print("\n" + " ".join(f"{t:>11}" for _, t, _ in campos))
for l in linhas:
    print(" ".join(f"{(fmt.format(l[c]) if l[c] is not None else '—'):>11}" for c, _, fmt in campos))

# ---------------------------------------------------------------- gráfico
fig, eixos = plt.subplots(2, 3, figsize=(16, 9), dpi=150)
a = list(eixos.flat)
for i, (e, d) in enumerate(sorted(dados.items())):
    c = CORES[i % len(CORES)]
    rod = d["rod"]
    t = [int(num(r["rodada"])) for r in rod]
    a[0].plot(t, [num(r.get("gamma"), 1) for r in rod], color=c, lw=1.8, label=f"e = {e:g}")
    a[1].plot([num(r["videos_grafo"]) for r in rod], [num(r["clusters"]) for r in rod], color=c, lw=1.6, label=f"e = {e:g}")
    acum, s = [], 0
    for r in rod:
        s += num(r.get("n_divide")) + num(r.get("n_new")) + num(r.get("dissolvidos"))
        acum.append(s)
    a[2].plot(t, acum, color=c, lw=1.8, label=f"e = {e:g}")
    aris = [(int(num(r["rodada"])), num(r["ARI_anterior"])) for r in rod if r.get("ARI_anterior") not in ("", None)]
    jan = 15
    med = [(aris[k][0], sum(x for _, x in aris[max(0, k - jan + 1):k + 1]) / len(aris[max(0, k - jan + 1):k + 1]))
           for k in range(len(aris))]
    a[3].plot([x for x, _ in med], [y for _, y in med], color=c, lw=1.8, label=f"e = {e:g}")
ls = sorted(linhas, key=lambda l: l["e"])
nomes = [f"e = {l['e']:g}" for l in ls]
base = [0] * len(ls)
for st, cor in (("feita", "#2aa876"), ("dividida", "#d69a2a"), ("absorvida", "#b05ad6"), ("sem_saida", "#9aa3b2")):
    v = [l[st] for l in ls]
    a[4].bar(nomes, v, bottom=base, color=cor, label=st, width=0.6)
    base = [b + x for b, x in zip(base, v)]
a[4].set_ylim(0, max(base) * 1.3 if max(base) else 1)
largura = 0.25
for j, (col, rot, cor) in enumerate((("ARI_round_medio", "round a round", "#2a78d6"),
                                     ("ARI_quente_zero", "quente × do zero", "#2aa876"),
                                     ("ARI_sem_20pct", "sem 20% dos comentaristas", "#d6452a"))):
    xs = [k + (j - 1) * largura for k in range(len(ls))]
    a[5].bar(xs, [l[col] or 0 for l in ls], width=largura, color=cor, label=rot)
a[5].set_xticks(range(len(ls)))
a[5].set_xticklabels(nomes)
a[5].set_ylim(0, 1.3)
a[5].set_yticks([0, 0.2, 0.4, 0.6, 0.8, 1.0])
titulos = ["γ ao longo dos rounds", "clusters × tamanho do grafo (vídeos)",
           "eventos acumulados (divide + new + dissolvidos)", "ARI round a round (média móvel de 15)",
           "como as direções acabaram", "estabilidade (ARI)"]
for ax, tt in zip(a, titulos):
    ax.set_title(tt, fontsize=10, loc="left")
    ax.grid(color=GRADE, lw=0.6)
    ax.set_axisbelow(True)
    for lado in ("top", "right"):
        ax.spines[lado].set_visible(False)
    ax.tick_params(labelsize=8, colors=TINTA_FRACA)
    ax.legend(frameon=False, fontsize=7.5, **({"loc": "upper center", "ncol": 3} if ax is a[5] else
                                               {"loc": "upper center", "ncol": 4} if ax is a[4] else {}))
for ax in (a[0], a[2], a[3]):
    ax.set_xlabel("round", fontsize=8, color=TINTA_FRACA)
fig.suptitle(f"Expoente e em γ = γ0·(W/W0)^e — dia {args.dia}, Leiden com partida quente", fontsize=11, x=0.01, ha="left")
fig.tight_layout(rect=(0, 0, 1, 0.96))
saida = os.path.join(BASE, f"comparar_e_dia{args.dia}.png")
fig.savefig(saida)
plt.close(fig)
print(f"\ngráfico em {saida}; tabela em {saida[:-4]}.csv; a página de cada e em {pasta(ES[0])}/simulacao.html etc.")