# -*- coding: utf-8 -*-
"""
ff_porcentagem.py: % dos comentários coletados por faixa de tamanho do vídeo, a nossa
coleta x o Forest Fire. Lê o por_video.csv que o forest_fire.py já gravou (não refaz o FF).

  eixo x: faixas de nº de comentários do vídeo (na coleta completa)
  eixo y: % dos comentários da faixa que cada amostra tem
          padrão: soma coletada na faixa / soma completa na faixa
          --media-por-video: a média das % de cada vídeo (cada vídeo pesa igual; sem
          isso, os maiores da faixa pesam mais)
  barras: azul = nossa coleta (os mais novos), laranja = Forest Fire (média dos sorteios);
          embaixo de cada faixa, quantos vídeos ela tem.

Um gráfico POR FAIXA (pasta porcentagem_por_faixa/): cada vídeo da faixa no eixo x (do
menor para o maior; o rótulo é o nº de comentários dele), a % dos comentários DELE que cada
amostra pegou no eixo y; a linha tracejada de cada cor é a % da faixa inteira (a barra do
gráfico geral).

Saída: data_analysed/analyse-<projeto>/forest_fire/porcentagem_por_faixa.png e .csv,
       e porcentagem_por_faixa/<nº>_<faixa>.png (um por faixa)
(o forest_fire.py também gera este gráfico no fim de cada execução).

Uso (da pasta code/):
  python3 analysing_code/ff_porcentagem.py
  python3 analysing_code/ff_porcentagem.py --media-por-video
  python3 analysing_code/ff_porcentagem.py --projeto dynamic
"""

import os, sys; sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # code/
import caminhos  # noqa: E402,F401  (pastas do código no import; os dados em data_pure/)
import argparse
import csv
from typing import Dict, List

FAIXAS = [(1, 100, "1–100"), (101, 1000, "100–1k"), (1001, 5000, "1k–5k"), (5001, 10000, "5k–10k"),
          (10001, 50000, "10k–50k"), (50001, 100000, "50k–100k"), (100001, float("inf"), "> 100k")]
AZUL, LARANJA = "#257de0", "#f47230"                  # categóricas 1 e 2, a mesma ordem do forest_fire
TEXTO, TEXTO2, GRADE = "#191919", "#666666", "#e6e6e6"


def por_faixa(linhas: List[Dict], media_por_video: bool = False) -> List[Dict]:
    """linhas: dicts com completo, nosso, ff_media (números). Uma linha por faixa não vazia."""
    saida = []
    for lo, hi, rot in FAIXAS:
        vs = [l for l in linhas if lo <= l["completo"] <= hi]
        if not vs:
            continue
        total = sum(l["completo"] for l in vs)
        lin = {"faixa": rot, "videos": len(vs), "comentarios_completo": int(total),
               "comentarios_nosso": int(sum(l["nosso"] for l in vs)),
               "comentarios_ff": round(sum(l["ff_media"] for l in vs))}
        for chave, col in (("nosso", "nosso"), ("ff", "ff_media")):
            if media_por_video:
                pct = 100.0 * sum(l[col] / l["completo"] for l in vs) / len(vs)
            else:
                pct = 100.0 * sum(l[col] for l in vs) / total
            lin[f"pct_{chave}"] = round(pct, 2)
        saida.append(lin)
    return saida


def grafico(fx: List[Dict], arq: str, rotulo_ff: str, media_por_video: bool = False) -> None:
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    import numpy as np
    fig, ax = plt.subplots(figsize=(10, 5.5), dpi=150)
    x = np.arange(len(fx))
    larg = 0.36
    topo = max(max(e["pct_nosso"], e["pct_ff"]) for e in fx)
    for k, (chave, cor, rotulo) in enumerate((("nosso", AZUL, "nossa coleta (os mais novos)"),
                                              ("ff", LARANJA, rotulo_ff))):
        xs = x + (k - 0.5) * (larg + 0.02)               # 2px de folga entre as barras do par
        ys = [e[f"pct_{chave}"] for e in fx]
        ax.bar(xs, ys, width=larg, color=cor, label=rotulo, zorder=3)
        for xi, yi in zip(xs, ys):
            ax.annotate(f"{yi:.0f}%" if yi >= 10 else f"{yi:.1f}%", (xi, yi), textcoords="offset points",
                        xytext=(0, 3), ha="center", va="bottom", fontsize=7.5, color=TEXTO)
    ax.set_xticks(x)
    ax.set_xticklabels([f"{e['faixa']}\n{e['videos']:,} vídeo{'s' if e['videos'] != 1 else ''}" for e in fx])
    ax.set_ylim(0, min(100, topo * 1.15) if topo < 87 else 105)
    ax.yaxis.set_major_formatter(matplotlib.ticker.FuncFormatter(lambda v, _: f"{v:.0f}%"))
    ax.set_xlabel("comentários do vídeo (coleta completa)", fontsize=9, color=TEXTO2)
    ax.set_ylabel("% dos comentários coletados" + (" (média por vídeo)" if media_por_video else ""),
                  fontsize=9, color=TEXTO2)
    ax.set_title("Quanto de cada faixa cada amostra pegou\n"
                 + ("média das % de cada vídeo da faixa" if media_por_video
                    else "comentários coletados na faixa / comentários da faixa na coleta completa"),
                 fontsize=10, loc="left", color=TEXTO)
    ax.legend(frameon=False, fontsize=8, loc="lower right", bbox_to_anchor=(1, 1.0), ncol=1)
    ax.grid(axis="y", color=GRADE, lw=0.6)
    ax.set_axisbelow(True)
    for lado in ("top", "right"):
        ax.spines[lado].set_visible(False)
    ax.tick_params(labelsize=8, colors=TEXTO2)
    fig.tight_layout()
    fig.savefig(arq)
    plt.close(fig)


def _arquivo_faixa(i: int, rot: str) -> str:
    limpo = rot.replace("–", "-").replace("> ", "mais_de_").replace(" ", "")
    return f"{i + 1}_{limpo}.png"


def graficos_por_video(linhas: List[Dict], pasta: str, rotulo_ff: str) -> List[str]:
    """Um gráfico por faixa: cada vídeo (x, do menor para o maior) e a % coletada dele (y)."""
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    import numpy as np
    sub = os.path.join(pasta, "porcentagem_por_faixa")
    os.makedirs(sub, exist_ok=True)
    feitos = []
    for i, (lo, hi, rot) in enumerate(FAIXAS):
        vs = sorted((l for l in linhas if lo <= l["completo"] <= hi),
                    key=lambda l: (l["completo"], l.get("video_id", "")))
        if not vs:
            continue
        n = len(vs)
        fig, ax = plt.subplots(figsize=(max(7.0, min(18.0, 2.5 + 0.55 * n)), 5.0), dpi=150)
        x = np.arange(n)
        larg = 0.38
        total = sum(l["completo"] for l in vs)
        for k, (col, cor, rotulo) in enumerate((("nosso", AZUL, "nossa coleta (os mais novos)"),
                                                ("ff_media", LARANJA, rotulo_ff))):
            ys = [100.0 * l[col] / l["completo"] for l in vs]
            ax.bar(x + (k - 0.5) * (larg + 0.02), ys, width=larg, color=cor, label=rotulo, zorder=3)
            faixa = 100.0 * sum(l[col] for l in vs) / total
            ax.axhline(faixa, color=cor, lw=1.2, ls=(0, (4, 3)), zorder=4)
            ax.annotate(f"faixa inteira: {faixa:.1f}%", (1.0, faixa), xycoords=("axes fraction", "data"),
                        xytext=(4, 0), textcoords="offset points", va="center", ha="left",
                        fontsize=7.5, color=TEXTO)
            if n <= 15:                                # poucos vídeos: o valor em cima de cada barra
                for xi, yi in zip(x + (k - 0.5) * (larg + 0.02), ys):
                    ax.annotate(f"{yi:.0f}%" if yi >= 10 else f"{yi:.1f}%", (xi, yi),
                                textcoords="offset points", xytext=(0, 3), ha="center",
                                va="bottom", fontsize=6.5, color=TEXTO)
        ax.set_xticks(x)
        ax.set_xticklabels([f"{int(l['completo']):,}" for l in vs], rotation=45 if n > 10 else 0,
                           ha="right" if n > 10 else "center", rotation_mode="anchor")
        ax.set_ylim(0, 108)
        ax.yaxis.set_major_formatter(matplotlib.ticker.FuncFormatter(lambda v, _: f"{v:.0f}%"))
        ax.set_xlabel("vídeos da faixa, pelo nº de comentários (coleta completa)", fontsize=9, color=TEXTO2)
        ax.set_ylabel("% dos comentários do vídeo coletados", fontsize=9, color=TEXTO2)
        ax.set_title(f"Faixa {rot} comentários: {n} vídeo{'s' if n != 1 else ''}\n"
                     "barras: % de cada vídeo; tracejado: % da faixa inteira",
                     fontsize=10, loc="left", color=TEXTO)
        ax.legend(frameon=False, fontsize=8, loc="lower right", bbox_to_anchor=(1, 1.0))
        ax.grid(axis="y", color=GRADE, lw=0.6)
        ax.set_axisbelow(True)
        for lado in ("top", "right"):
            ax.spines[lado].set_visible(False)
        ax.tick_params(labelsize=8, colors=TEXTO2)
        fig.tight_layout()
        arq = os.path.join(sub, _arquivo_faixa(i, rot))
        fig.savefig(arq)
        plt.close(fig)
        feitos.append(arq)
    return feitos


def gravar(fx: List[Dict], pasta: str, rotulo_ff: str, media_por_video: bool = False) -> str:
    nome = "porcentagem_por_faixa" + ("_media_por_video" if media_por_video else "")
    with open(os.path.join(pasta, nome + ".csv"), "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, list(fx[0]))
        w.writeheader()
        w.writerows(fx)
    arq = os.path.join(pasta, nome + ".png")
    grafico(fx, arq, rotulo_ff, media_por_video)
    return arq


def main():
    ap = argparse.ArgumentParser(description="% coletado por faixa: nossa coleta x Forest Fire.")
    ap.add_argument("--projeto", default="clusters")
    ap.add_argument("--media-por-video", action="store_true",
                    help="média das % de cada vídeo (cada vídeo pesa igual), em vez da soma da faixa")
    args = ap.parse_args()
    pasta = os.path.join(caminhos.analise(args.projeto), "forest_fire")
    arq_csv = os.path.join(pasta, "por_video.csv")
    if not os.path.isfile(arq_csv):
        raise SystemExit(f"não achei {os.path.abspath(arq_csv)} (rode forest_fire.py antes)")
    with open(arq_csv, encoding="utf-8") as f:
        linhas = [{"video_id": r["video_id"], "completo": float(r["completo"]), "nosso": float(r["nosso"]),
                   "ff_media": float(r["ff_media"])} for r in csv.DictReader(f)]
    linhas = [l for l in linhas if l["completo"] > 0]
    fx = por_faixa(linhas, args.media_por_video)
    print(f"{'faixa':>10} {'vídeos':>7} {'completo':>11} {'nosso':>10} {'%':>6} {'FF':>10} {'%':>6}")
    for e in fx:
        print(f"{e['faixa']:>10} {e['videos']:>7,} {e['comentarios_completo']:>11,} {e['comentarios_nosso']:>10,} "
              f"{e['pct_nosso']:>5.1f}% {e['comentarios_ff']:>10,} {e['pct_ff']:>5.1f}%")
    print("saída:", gravar(fx, pasta, "Forest Fire (média dos sorteios)", args.media_por_video))
    for arq in graficos_por_video(linhas, pasta, "Forest Fire (média dos sorteios)"):
        print("       ", arq)


if __name__ == "__main__":
    main()