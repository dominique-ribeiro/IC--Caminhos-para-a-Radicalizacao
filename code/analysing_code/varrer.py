# -*- coding: utf-8 -*-
"""
varrer_p.py: quantos Continue / Inside / Divide / Union / New / Indefinido (e
clusters dissolvidos) a simulação (simular.py) dá para cada p, de 0% a 100% de 2 em 2.

Duas medidas, porque mudar p muda duas coisas ao mesmo tempo:
  resimulada   a simulação inteira rodada de novo com cada p: os rótulos mudam e, com
               eles, as direções e o caminho (é o que se teria de verdade com aquele p)
  caminho fixo as clusterizações de UMA simulação (com --p-base, 0,5) e só a
               classificação refeita com cada p: mostra o efeito de p sozinho nos
               rótulos, sem o caminho mudar junto

Nada da simulação normal é tocado (nem estado.pkl, nem a página). Saída em
clusters/simulacao/dia<d>/varredura_p.csv e varredura_p.png.

Uso (de qualquer pasta, com simular.py ao lado):
    python3 varrer_p.py
    python3 varrer_p.py --passo 0.05 --gamma 1.5 --regra-novo par --r 30 --max-rodadas 300
"""

import os, sys; sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # code/
import caminhos  # noqa: E402,F401  (pastas do código no import; os dados em data_pure/)
import argparse
import contextlib
import csv
import io
import os
import sys
import time
from collections import Counter

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt                  # noqa: E402
import matplotlib.ticker                         # noqa: E402

ap = argparse.ArgumentParser()
ap.add_argument("--dia", default="1")
ap.add_argument("--passo", type=float, default=0.02)
ap.add_argument("--p-base", type=float, default=0.5, help="p da simulação cujo caminho fica fixo")
ap.add_argument("--gamma", default="1.0")
ap.add_argument("--r", default="30")
ap.add_argument("--regra-novo", default="normalizada")
ap.add_argument("--max-rodadas", default="500")
ap.add_argument("--com-union", action="store_true", help="as regras antigas (com Union e Indefinido)")
meus = ap.parse_args()

# simular.py lê os argumentos ao ser importado: entrega os desta varredura
sys.argv = ["simular.py", "--dia", meus.dia, "--gamma", meus.gamma, "--r", meus.r,
            "--regra-novo", meus.regra_novo, "--max-rodadas", meus.max_rodadas, "--recomecar"] + (
    ["--com-union"] if meus.com_union else [])
import simular                                   # noqa: E402

simular.salvar = lambda E: None                  # sem estado.pkl: nada da simulação normal muda
simular.ESTADO = os.path.join(simular.SAIDA, "_nao_existe_varredura.pkl")
TIPOS = ["continue", "inside", "divide", "union", "new", "indefinido"]
CORES = {"continue": "#9aa3b2", "inside": "#2a78d6", "divide": "#d69a2a", "union": "#b05ad6",
         "new": "#2aa876", "indefinido": "#1d1d1f", "dissolvidos": "#d6452a"}
ps = [round(i * meus.passo, 4) for i in range(int(round(1 / meus.passo)) + 1)]

dia, base, listas, info = simular.carregar_dados()
print(f"dia {meus.dia}: {len(listas):,} vídeos clicáveis; {len(ps)} valores de p", flush=True)


def rodar(p, gravar=None):
    simular.args.p = p
    simular.CONFIG["p"] = p
    original = simular.agrupar
    if gravar is not None:
        def agrupar_gravando(g, gamma, sementes):
            part = original(g, gamma, sementes)
            gravar.append(part)
            return part
        simular.agrupar = agrupar_gravando
    try:
        with contextlib.redirect_stdout(io.StringIO()):
            E, _ = simular.simular(dia, base, listas, info)
    finally:
        simular.agrupar = original
    return E


linhas = []
# ---------------------------------------------------------------- caminho fixo
t0 = time.time()
parts = []
E_base = rodar(meus.p_base, gravar=parts)
novos = [r["novos_no_grafo"] for r in E_base["rodadas"]]
print(f"caminho fixo (p = {meus.p_base}): {E_base['rodada']} rounds ({time.time() - t0:.0f} s)", flush=True)
for p in ps:
    cont, diss = Counter(), 0
    for t in range(1, len(parts)):
        ev, dissolvidos, _ = simular.classificar(parts[t - 1], parts[t], novos[t], p, meus.regra_novo)
        cont.update(e["tipo"] for e in ev.values())
        diss += len(dissolvidos)
    linhas.append({"modo": "caminho_fixo", "p": p, **{t: cont.get(t, 0) for t in TIPOS}, "dissolvidos": diss,
                   "rounds": E_base["rodada"]})

# ---------------------------------------------------------------- resimulada
for p in ps:
    t0 = time.time()
    E = rodar(p)
    cont = Counter(e["tipo"] for e in E["eventos"])
    st = Counter(d["status"] for d in E["direcoes"].values())
    linhas.append({"modo": "resimulada", "p": p, **{t: cont.get(t, 0) for t in TIPOS},
                   "dissolvidos": sum(r.get("dissolvidos", 0) for r in E["rodadas"]), "rounds": E["rodada"],
                   "direcoes": len(E["direcoes"]), "sem_saida": st.get("sem_saida", 0), "feitas": st.get("feita", 0),
                   "fim": E["fim"]})
    print(f"p = {p:.0%}: {E['rodada']} rounds, {len(E['direcoes'])} direções; "
          + ", ".join(f"{t} {cont.get(t, 0)}" for t in TIPOS) + f" ({time.time() - t0:.0f} s)", flush=True)

os.makedirs(simular.SAIDA, exist_ok=True)
campos = list(dict.fromkeys(k for l in linhas for k in l))
with open(os.path.join(simular.SAIDA, "varredura_p.csv"), "w", newline="", encoding="utf-8") as f:
    w = csv.DictWriter(f, campos)
    w.writeheader()
    w.writerows(linhas)

# ---------------------------------------------------------------- gráfico
fig, eixos = plt.subplots(1, 3, figsize=(16, 4.8), dpi=150, gridspec_kw={"width_ratios": [1, 1, 0.75]})
for ax, modo, titulo in ((eixos[0], "caminho_fixo", f"Caminho fixo (o da simulação com p = {meus.p_base:.0%})"),
                         (eixos[1], "resimulada", "Simulação refeita com cada p")):
    ls = [l for l in linhas if l["modo"] == modo]
    for tp in TIPOS + ["dissolvidos"]:
        ax.plot([l["p"] for l in ls], [l[tp] for l in ls], lw=1.8, color=CORES[tp], label=tp,
                ls="--" if tp == "dissolvidos" else "-")
    # continue tem centenas e o resto poucos: escala log (linear perto de zero, para mostrar o 0)
    ax.set_yscale("symlog", linthresh=1)
    ax.yaxis.set_major_formatter(matplotlib.ticker.FuncFormatter(lambda y, _: f"{y:g}"))
    ax.axvline(meus.p_base, ls=(0, (4, 3)), lw=0.8, color="#52514e")
    ax.set_title(titulo, fontsize=10, loc="left")
    ax.set_ylabel("eventos (soma de todos os rounds, escala log)", fontsize=8, color="#52514e")
ls = [l for l in linhas if l["modo"] == "resimulada"]
eixos[2].plot([l["p"] for l in ls], [l["rounds"] for l in ls], "-", lw=1.8, color="#2a78d6", label="rounds")
eixos[2].plot([l["p"] for l in ls], [l["direcoes"] for l in ls], "-", lw=1.8, color="#2aa876", label="direções")
eixos[2].plot([l["p"] for l in ls], [l["sem_saida"] for l in ls], "--", lw=1.5, color="#d6452a", label="sem saída")
eixos[2].set_title("Simulação refeita: tamanho", fontsize=10, loc="left")
for ax in eixos:
    ax.set_xlabel("p", fontsize=8, color="#52514e")
    ax.xaxis.set_major_formatter(matplotlib.ticker.PercentFormatter(1.0))
    ax.grid(color="#e4e3df", lw=0.6)
    ax.set_axisbelow(True)
    for lado in ("top", "right"):
        ax.spines[lado].set_visible(False)
    ax.tick_params(labelsize=8, colors="#52514e")
    ax.legend(frameon=False, fontsize=7.5, loc="center right")
fig.suptitle(f"Eventos x p — dia {meus.dia}, γ = {meus.gamma}, "
             + (f"regras antigas (New: {meus.regra_novo})" if meus.com_union else "sem Union: o resto é New"), fontsize=11,
             x=0.01, ha="left")
fig.tight_layout(rect=(0, 0, 1, 0.95))
fig.savefig(os.path.join(simular.SAIDA, "varredura_p.png"))
plt.close(fig)

print(f"\n{'p':>5} " + " ".join(f"{t[:10]:>10}" for t in TIPOS + ["dissolvidos"]) + "   (caminho fixo)")
for l in linhas:
    if l["modo"] == "caminho_fixo" and round(l["p"] * 100) % 10 == 0:
        print(f"{l['p']:>5.0%} " + " ".join(f"{l[t]:>10}" for t in TIPOS + ["dissolvidos"]))
print(f"\nCSV e gráfico em {simular.SAIDA}/varredura_p.csv e varredura_p.png")
