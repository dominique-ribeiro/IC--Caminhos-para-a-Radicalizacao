# -*- coding: utf-8 -*-
"""
forest_fire.py: amostra Forest Fire (Leskovec & Faloutsos 2006, "Sampling from large
graphs", KDD; o FF vem de Leskovec et al. 2005) na COLETA COMPLETA, comparada com o que a
nossa coleta (os mais novos, com os limites do coletor) pegou dos mesmos vídeos.

Os dados:
  completo   data_pure/comentarios_completos/<vídeo>.json.gz (coletar_tudo.py): só os
             vídeos com "completo": true.
  nosso      data_pure/comentarios/<vídeo>.json (o cache das caminhadas, como está).
  Vídeos: os completos (com --inicial / --dia, só os da rede inicial / desses dias).

O grafo: bipartido VÍDEOS x COMENTARISTAS, uma aresta (laço) quando o comentarista
comentou no vídeo; cada laço "vale" os comentários dele naquele vídeo.

Forest Fire (não direcionado, como o artigo usa para o objetivo "scale-down"):
  1. escolhe um nó (vídeo ou comentarista) ao acaso, ainda não queimado: a semente;
  2. sorteia x ~ geométrica de média pf/(1-pf) (P(x=k) = (1-pf)·pf^k) e queima x
     vizinhos ainda não queimados, escolhidos ao acaso;
  3. cada vizinho queimado entra na fila e faz o mesmo (em largura);
  4. se o fogo apagar antes do tamanho pedido, recomeça de uma nova semente ao acaso.
  A amostra = o subgrafo INDUZIDO pelos nós queimados: um vídeo "coletado pelo FF" tem
  os comentários dos comentaristas queimados que comentaram nele.
  pf = 0,7 (padrão) é o que o artigo usou para o "scale-down" (queima ~2,3 nós por vez);
  pf = 0,2 é o melhor para o "back-in-time".
  Tamanho: --orcamento igual (padrão) = o MESMO nº de comentários que a nossa coleta tem
  desses vídeos (comparação justa: mesmo custo); ou --fracao-nos 0.15 = 15% dos nós
  (o artigo: amostras boas a partir de ~15-25%).
  --reps sorteios; os números do FF são a média deles.

Atenção: o FF aqui é uma amostra da rede COMPLETA (precisa saber em que outros vídeos
cada comentarista comentou). Serve de referência do que uma boa amostra da rede seria
com o mesmo orçamento; não é algo que o YouTube deixe coletar diretamente.

Saída: data_analysed/analyse-<projeto>/forest_fire/
  por_video.csv                 vídeo, comentários no completo, no nosso, no FF (média)
  comparacao_equivalentes.csv   por faixa: vídeos, comentários, fração e "vídeos inteiros
                                equivalentes" do nosso e do FF (como o comentarios_equivalentes)
  comparacao_equivalentes.png   barras = vídeos na faixa; linhas = vídeos inteiros que o
                                nosso e o FF equivalem
  amostra_ff_<rep>.json         os nós queimados de cada sorteio (para as próximas análises)

Uso (da pasta code/):
  python3 analysing_code/forest_fire.py --inicial
  python3 analysing_code/forest_fire.py --inicial --pf 0.2 --reps 20
  python3 analysing_code/forest_fire.py --fracao-nos 0.15
"""

import os, sys; sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # code/
import caminhos  # noqa: E402,F401  (pastas do código no import; os dados em data_pure/)
import argparse
import csv
import glob
import gzip
import json
from collections import Counter, deque

import numpy as np

import comentarios                                           # walk_helpers_code (o cache de hoje)

ap = argparse.ArgumentParser(description="Forest Fire na coleta completa x a nossa coleta.")
ap.add_argument("--projeto", default="clusters")
ap.add_argument("--inicial", action="store_true", help="só os vídeos da rede inicial (estado.json)")
ap.add_argument("--dia", action="append", default=None, help="só este(s) dia(s) (com --inicial)")
ap.add_argument("--pf", type=float, default=0.7, help="probabilidade de queima (artigo: 0,7 scale-down; 0,2 back-in-time)")
ap.add_argument("--reps", type=int, default=10, help="sorteios do FF (a média entra no gráfico)")
ap.add_argument("--fracao-nos", type=float, default=0.0,
                help="tamanho da amostra em fração dos nós (0: o mesmo nº de comentários da nossa coleta)")
ap.add_argument("--semente", type=int, default=0)
args = ap.parse_args()

PASTA_COMPLETOS = "comentarios_completos"
SAIDA = os.path.join(caminhos.analise(args.projeto), "forest_fire")
FAIXAS = [(1, 100, "1–100"), (101, 1000, "100–1k"), (1001, 5000, "1k–5k"), (5001, 10000, "5k–10k"),
          (10001, 50000, "10k–50k"), (50001, 100000, "50k–100k"), (100001, float("inf"), "> 100k")]


# ---------------------------------------------------------------- dados
def videos_alvo():
    if not args.inicial:
        return None
    with open(os.path.join(args.projeto, "estado.json"), encoding="utf-8") as f:
        dias = json.load(f).get("dias", {})
    return {v for d, dia in dias.items() if not args.dia or d in args.dia
            for v in (dia.get("base") or {}).get("videos") or []}


def carregar():
    """vídeo -> Counter(comentarista -> comentários), do completo e do nosso cache."""
    alvo = videos_alvo()
    completo, nosso = {}, {}
    for arq in sorted(glob.glob(os.path.join(PASTA_COMPLETOS, "*.json.gz"))):
        vid = os.path.basename(arq)[:-len(".json.gz")]
        if alvo is not None and vid not in alvo:
            continue
        try:
            with gzip.open(arq, "rt", encoding="utf-8") as f:
                d = json.load(f)
        except (OSError, ValueError):
            continue
        if not d.get("completo"):
            continue
        completo[vid] = Counter(c["autor"] for c in d.get("comentarios", []) if c.get("autor"))
        hoje = comentarios.carregar(vid) or {}
        nosso[vid] = Counter(c["autor"] for c in hoje.get("comentarios", []) if c.get("autor"))
    return completo, nosso


# ---------------------------------------------------------------- Forest Fire
class Bipartido:
    def __init__(self, completo):
        self.vids = sorted(completo)
        autores = sorted({a for c in completo.values() for a in c})
        self.N, self.M = len(self.vids), len(autores)
        ia = {a: self.N + j for j, a in enumerate(autores)}     # nós: vídeos 0..N-1, autores N..N+M-1
        self.viz = [[] for _ in range(self.N + self.M)]
        self.peso = {}                                           # (vídeo, autor) -> comentários
        for i, v in enumerate(self.vids):
            for a, n in completo[v].items():
                j = ia[a]
                self.viz[i].append(j)
                self.viz[j].append(i)
                self.peso[(i, j)] = n
        self.viz = [np.array(l, dtype=np.int64) for l in self.viz]

    def forest_fire(self, pf, rng, orcamento=None, n_nos=None):
        """Nós queimados até ter `orcamento` comentários no subgrafo induzido (ou `n_nos` nós)."""
        total = self.N + self.M
        queimado = np.zeros(total, dtype=bool)
        n_queimados, comentarios_amostra = 0, 0
        ordem = rng.permutation(total)                           # sementes ao acaso, sem repetir
        k_sem = 0

        def chegou():
            return (comentarios_amostra >= orcamento) if orcamento is not None else (n_queimados >= n_nos)

        def queimar(x):
            nonlocal n_queimados, comentarios_amostra
            queimado[x] = True
            n_queimados += 1
            for y in self.viz[x]:                                # laços com quem já queimou entram
                if queimado[y]:
                    comentarios_amostra += self.peso[(x, y) if x < self.N else (y, x)]

        while not chegou() and n_queimados < total:
            while queimado[ordem[k_sem]]:
                k_sem += 1
            fila = deque([int(ordem[k_sem])])
            queimar(fila[0])
            while fila and not chegou():
                x = fila.popleft()
                livres = self.viz[x][~queimado[self.viz[x]]]
                if not len(livres):
                    continue
                n = rng.geometric(1 - pf) - 1 if pf > 0 else 0   # média pf/(1-pf)
                for y in rng.permutation(livres)[:n]:
                    if chegou():
                        break
                    queimar(int(y))
                    fila.append(int(y))
        return queimado

    def por_video(self, queimado):
        """Comentários de cada vídeo no subgrafo induzido pelos nós queimados."""
        out = np.zeros(self.N, dtype=np.int64)
        for i in range(self.N):
            if queimado[i]:
                vs = self.viz[i]
                out[i] = sum(self.peso[(i, int(j))] for j in vs[queimado[vs]])
        return out


# ---------------------------------------------------------------- gráfico
CINZA_BARRA, AZUL, LARANJA = "#d9d9d9", "#257de0", "#f47230"   # categóricas 1 e 2, em ordem fixa
TEXTO, TEXTO2, GRADE = "#191919", "#666666", "#e6e6e6"


def grafico(eq, arq, titulo):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    fig, ax = plt.subplots(figsize=(10, 5.5), dpi=150)
    x = np.arange(len(eq))
    ax.bar(x, [e["videos"] for e in eq], color=CINZA_BARRA, width=0.65, label="vídeos na faixa (coleta completa)")
    topo = max(e["videos"] for e in eq)
    for i, e in enumerate(eq):
        ax.text(i + 0.3, e["videos"], f"{e['videos']:,} ", ha="right", va="bottom", fontsize=8, color=TEXTO2)
    for chave, cor, rotulo in (("nosso", AZUL, "nossa coleta (os mais novos)"),
                               ("ff", LARANJA, f"Forest Fire (pf={args.pf:g}, média de {args.reps})")):
        ys = [e[f"equivalentes_{chave}"] for e in eq]
        ax.plot(x, ys, "-o", color=cor, lw=2, ms=6, label=rotulo, zorder=3,
                markeredgecolor="white", markeredgewidth=1.5)
        for i, e in enumerate(eq):
            outro = eq[i]["equivalentes_ff" if chave == "nosso" else "equivalentes_nosso"]
            acima = ys[i] >= outro if abs(ys[i] - outro) > topo * 0.04 else chave == "nosso"
            if ys[i] < topo * 0.06 and not acima:      # perto do eixo: o rótulo vai para cima
                pos = dict(xytext=(0, 24), ha="center")   # empilha sobre o outro
            else:
                pos = dict(xytext=(0, 10 if acima else -16), ha="center")
            ax.annotate(f"{e[f'equivalentes_{chave}']:,.1f} ({e[f'fracao_{chave}']:.0%})", (i, ys[i]),
                        textcoords="offset points", **pos, fontsize=7.5, color=TEXTO,
                        bbox=dict(facecolor="white", edgecolor="none", pad=1, alpha=0.85))
    ax.set_xticks(x)
    ax.set_xticklabels([e["faixa"] for e in eq])
    ax.set_ylim(0, topo * 1.15)
    ax.set_xlabel("comentários do vídeo (coleta completa)", fontsize=9, color=TEXTO2)
    ax.set_ylabel("número de vídeos", fontsize=9, color=TEXTO2)
    ax.set_title(titulo, fontsize=10, loc="left", color=TEXTO)
    ax.legend(frameon=False, fontsize=8, loc="upper right")
    ax.grid(axis="y", color=GRADE, lw=0.6)
    ax.set_axisbelow(True)
    for lado in ("top", "right"):
        ax.spines[lado].set_visible(False)
    ax.tick_params(labelsize=8, colors=TEXTO2)
    fig.tight_layout()
    fig.savefig(arq)
    plt.close(fig)


# ---------------------------------------------------------------- principal
def main():
    os.makedirs(SAIDA, exist_ok=True)
    completo, nosso = carregar()
    if not completo:
        raise SystemExit(f"nenhum vídeo completo em {os.path.abspath(PASTA_COMPLETOS)}"
                         + (" da rede inicial" if args.inicial else "") + " (rode coletar_tudo.py antes)")
    g = Bipartido(completo)
    tot_completo = np.array([sum(completo[v].values()) for v in g.vids])
    # o nosso, só o que também está no completo (comentário apagado depois não conta), por vídeo
    tot_nosso = np.array([min(sum(nosso[v].values()), tot_completo[i]) for i, v in enumerate(g.vids)])
    orcamento = int(tot_nosso.sum())
    print(f"{g.N:,} vídeos completos, {g.M:,} comentaristas, {len(g.peso):,} laços, "
          f"{int(tot_completo.sum()):,} comentários; a nossa coleta tem {orcamento:,} "
          f"({orcamento / max(1, tot_completo.sum()):.1%})")
    if args.fracao_nos:
        alvo = dict(n_nos=int(round(args.fracao_nos * (g.N + g.M))))
        print(f"FF: {args.fracao_nos:.0%} dos nós ({alvo['n_nos']:,}), pf={args.pf}, {args.reps} sorteios")
    else:
        alvo = dict(orcamento=orcamento)
        print(f"FF: o mesmo orçamento ({orcamento:,} comentários), pf={args.pf}, {args.reps} sorteios")

    rng = np.random.default_rng(args.semente)
    ff = np.zeros((args.reps, g.N), dtype=np.int64)
    autores_ff = []
    for r in range(args.reps):
        queimado = g.forest_fire(args.pf, rng, **alvo)
        ff[r] = g.por_video(queimado)
        autores_ff.append(int(queimado[g.N:].sum()))
        with open(os.path.join(SAIDA, f"amostra_ff_{r}.json"), "w", encoding="utf-8") as f:
            json.dump({"pf": args.pf, "videos": [g.vids[i] for i in np.flatnonzero(queimado[:g.N])],
                       "n_comentaristas": autores_ff[-1], "comentarios": int(ff[r].sum())}, f)
        print(f"  sorteio {r + 1}/{args.reps}: {int(queimado[:g.N].sum()):,} vídeos e {autores_ff[-1]:,} "
              f"comentaristas queimados, {int(ff[r].sum()):,} comentários", flush=True)
    ff_med = ff.mean(axis=0)

    # resumo: comentaristas e vídeos alcançados
    com_nosso = len({a for v in g.vids for a in nosso[v] if a in completo[v]})
    print(f"\n{'':22s} {'comentários':>12s} {'comentaristas':>14s} {'vídeos com ≥1':>14s}")
    print(f"{'coleta completa':22s} {int(tot_completo.sum()):>12,} {g.M:>14,} {int((tot_completo > 0).sum()):>14,}")
    print(f"{'nossa (mais novos)':22s} {int(tot_nosso.sum()):>12,} {com_nosso:>14,} {int((tot_nosso > 0).sum()):>14,}")
    print(f"{'Forest Fire (média)':22s} {ff_med.sum():>12,.0f} {np.mean(autores_ff):>14,.0f} "
          f"{np.mean((ff > 0).sum(axis=1)):>14,.0f}")

    with open(os.path.join(SAIDA, "por_video.csv"), "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["video_id", "completo", "nosso", "ff_media", "ff_min", "ff_max"])
        for i, v in enumerate(g.vids):
            w.writerow([v, int(tot_completo[i]), int(tot_nosso[i]), round(float(ff_med[i]), 1),
                        int(ff[:, i].min()), int(ff[:, i].max())])

    # por faixa, como o comentarios_equivalentes (a faixa pelo tamanho na coleta completa)
    eq = []
    for lo, hi, rot in FAIXAS:
        m = (tot_completo >= lo) & (tot_completo <= hi)
        if not m.any():
            continue
        total = int(tot_completo[m].sum())
        lin = {"faixa": rot, "videos": int(m.sum()), "comentarios_completo": total}
        for chave, vals in (("nosso", tot_nosso), ("ff", ff_med)):
            col = float(vals[m].sum())
            lin[f"comentarios_{chave}"] = round(col)
            lin[f"fracao_{chave}"] = round(col / total, 4) if total else 0.0
            lin[f"equivalentes_{chave}"] = round(m.sum() * col / total, 2) if total else 0.0
        eq.append(lin)
    print(f"\n{'faixa':>10} {'vídeos':>7} {'completo':>11} {'nosso':>10} {'%':>5} {'= vídeos':>9} "
          f"{'FF':>10} {'%':>5} {'= vídeos':>9}")
    for e in eq:
        print(f"{e['faixa']:>10} {e['videos']:>7,} {e['comentarios_completo']:>11,} {e['comentarios_nosso']:>10,} "
              f"{e['fracao_nosso']:>5.0%} {e['equivalentes_nosso']:>9,.1f} {e['comentarios_ff']:>10,} "
              f"{e['fracao_ff']:>5.0%} {e['equivalentes_ff']:>9,.1f}")
    with open(os.path.join(SAIDA, "comparacao_equivalentes.csv"), "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, list(eq[0]))
        w.writeheader()
        w.writerows(eq)
    grafico(eq, os.path.join(SAIDA, "comparacao_equivalentes.png"),
            "Vídeos por faixa e quantos vídeos inteiros cada amostra equivale\n"
            "(linhas: vídeos x fração da faixa que a amostra tem; entre parênteses, a fração)")
    print(f"\nsaída: {SAIDA}")


if __name__ == "__main__":
    main()