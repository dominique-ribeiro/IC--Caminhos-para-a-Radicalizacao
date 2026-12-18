# -*- coding: utf-8 -*-
"""
varredura_amostras.py: o experimento de Leskovec & Faloutsos (2006), "Sampling from large
graphs" (KDD), seções 4.2 e 4.4, na nossa COLETA COMPLETA: qual método de amostragem
guarda melhor a rede e QUÃO PEQUENA a amostra pode ser.

O grafo (a "verdade"): bipartido VÍDEOS x COMENTARISTAS da coleta completa
(data_pure/comentarios_completos, coletar_tudo.py), um laço quando o comentarista
comentou no vídeo. Com --inicial / --dia: só os vídeos da rede inicial.

Os métodos (seção 3.3 do artigo; todos dão um conjunto de nós, e a amostra é o
subgrafo INDUZIDO por eles):
  RN       Random Node: nós ao acaso.
  RW       Random Walk: começa num nó ao acaso e anda; a cada passo, com prob. 0,15
           volta ao nó de partida; se em 100·n passos não chegar ao tamanho, recomeça
           de outro nó.
  FF       Forest Fire, pf = 0,7 (o melhor para "scale-down" no artigo) e pf = 0,2
           (o melhor para "back-in-time"): ver forest_fire.py.
  NOVOS    a NOSSA técnica: os K comentários mais novos de cada vídeo (todos os vídeos
           entram); K é escolhido para dar o mesmo nº de nós do tamanho pedido.
  PCT: os p% mais novos dos comentários de CADA vídeo (a estratégia candidata: coletar
  até ter p% de cada vídeo); p é escolhido para dar o mesmo nº de nós do tamanho pedido.
  E um ponto à parte, "nossa coleta real": o cache de hoje (data_pure/comentarios),
  com os limites que o coletor de fato teve.

O tamanho: fração dos nós (vídeos + comentaristas) do grafo completo (--tamanhos).

As propriedades comparadas (seção 3.2.1; cada uma como uma distribuição):
  grau_video        comentaristas por vídeo           (S1/S2: graus)
  grau_coment       vídeos por comentarista
  wcc               tamanhos dos componentes conexos  (S3), em fração dos nós, cada nó
                    contando o tamanho do seu componente (com o grafo completo num
                    componente só, a lista crua de tamanhos daria sempre D = 1)
  hops              pares alcançáveis a h passos ou menos (hop-plot, S5; por amostra
                    de --origens origens)
  val_singulares    valores singulares da matriz vídeo x comentarista x posto (S8)
  vet_singular      o 1º vetor singular (os vídeos) x posto (S7)
  clustering        clustering local dos vídeos na projeção vídeo-vídeo (S9)
  A mais (fora da média, porque não estão no artigo):
  grau_projecao     grau dos vídeos na projeção vídeo-vídeo, em fração dos outros vídeos
  cosseno           os pesos de cosseno entre os pares de vídeos (o grafo que agrupamos)
  A distância entre a amostra e o completo é a estatística D de Kolmogorov-Smirnov,
  D = max_x |F'(x) - F(x)| (0 = iguais, 1 = nada a ver); a média das D é a coluna
  "AVG" da Tabela 1 do artigo (as 7 do artigo MENOS o wcc, que aqui não distingue nada). Como no artigo ("scale-down"), compara a FORMA das
  distribuições, não a escala.
  A mais (não está no artigo): ARI da partição Leiden no grafo de cosseno dos vídeos
  (o que o projeto usa) contra a do completo, nos vídeos que a amostra tem.

Saída: data_analysed/analyse-<projeto>/amostragem/
  resultados.csv         método x tamanho x repetição: todas as D, a média e o ARI
  tabela.csv             média por método x tamanho (a Tabela 1 do artigo, por tamanho)
  d_x_tamanho.png        D média x tamanho, um traço por método (a Figura 3 do artigo),
                         com a nossa coleta real marcada
  d_por_propriedade.png  o mesmo, uma propriedade por painel
  No terminal: o menor tamanho com D média <= --limiar-d em cada método (o "quão
  pequena pode ser"; o limiar é escolha nossa: o artigo não fixa um).

Uso (da pasta code/):
  python3 analysing_code/varredura_amostras.py --inicial
  python3 analysing_code/varredura_amostras.py --inicial --reps 10 --tamanhos 0.05,0.1,0.2,0.4
"""

import os, sys; sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # code/
import caminhos  # noqa: E402,F401  (pastas do código no import; os dados em data_pure/)
import argparse
import csv
import glob
import gzip
import json
import time
from collections import Counter, deque

import numpy as np
import scipy.sparse as sp
from scipy.sparse.linalg import svds
from scipy.stats import ks_2samp
import igraph as ig

import comentarios                                          # walk_helpers_code (o cache de hoje)

ap = argparse.ArgumentParser(description="Leskovec & Faloutsos (2006) na coleta completa.")
ap.add_argument("--projeto", default="clusters")
ap.add_argument("--inicial", action="store_true", help="só os vídeos da rede inicial (estado.json)")
ap.add_argument("--dia", action="append", default=None, help="só este(s) dia(s) (com --inicial)")
ap.add_argument("--primeiros", type=int, default=0,
                help="só os N primeiros achados (a lista que coletar_tudo.py --primeiros N gravou)")
ap.add_argument("--tamanhos", default="0.05,0.1,0.15,0.2,0.3,0.4,0.5,0.7",
                help="frações dos nós (vídeos + comentaristas)")
ap.add_argument("--metodos", default="RN,RW,FF0.7,FF0.2,NOVOS,PCT")
ap.add_argument("--reps", type=int, default=5, help="repetições de cada método aleatório (artigo: 10)")
ap.add_argument("--origens", type=int, default=200, help="origens das buscas do hop-plot")
ap.add_argument("--k-svd", type=int, default=30, help="quantos valores singulares comparar")
ap.add_argument("--limiar-d", type=float, default=0.10, help="D média tolerada para o 'menor tamanho bom'")
ap.add_argument("--sem-ari", action="store_true")
ap.add_argument("--gamma", type=float, default=1.0, help="resolução do Leiden para o ARI")
ap.add_argument("--semente", type=int, default=0)
args = ap.parse_args()

PASTA_COMPLETOS = "comentarios_completos"
SAIDA = os.path.join(caminhos.analise(args.projeto), "amostragem")
PROPS_ARTIGO = ["grau_video", "grau_coment", "wcc", "hops", "val_singulares", "vet_singular", "clustering"]
EXTRAS = ["grau_projecao", "cosseno"]                       # não estão no artigo: fora da média
# a média (AVG) sem o wcc: o grafo completo é um componente só e o wcc dá ~0,99 para todo
# método e tamanho (não distingue nada, só soma uma constante)
PROPS_MEDIA = [k for k in PROPS_ARTIGO if k != "wcc"]
PROPS = PROPS_ARTIGO + EXTRAS
VOLTA_RW = 0.15


# ---------------------------------------------------------------- dados
def videos_alvo():
    if args.primeiros:
        arq = os.path.join(PASTA_COMPLETOS, f"_primeiros_{args.primeiros}.txt")
        if not os.path.isfile(arq):
            raise SystemExit(f"não achei {os.path.abspath(arq)} (rode coletar_tudo.py --primeiros "
                             f"{args.primeiros} antes)")
        with open(arq, encoding="utf-8") as f:
            return {l.strip() for l in f if l.strip()}
    if not args.inicial:
        return None
    with open(os.path.join(args.projeto, "estado.json"), encoding="utf-8") as f:
        dias = json.load(f).get("dias", {})
    return {v for d, dia in dias.items() if not args.dia or d in args.dia
            for v in (dia.get("base") or {}).get("videos") or []}


def carregar():
    """vídeo -> autores na ordem da coleta completa (mais novos primeiro), e o cache de hoje."""
    alvo = videos_alvo()
    ordem, hoje = {}, {}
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
        cs = sorted(d.get("comentarios", []), key=lambda c: c.get("pos", 0))
        lista = [c["autor"] for c in cs if c.get("autor")]
        if lista:
            ordem[vid] = lista
            hoje[vid] = {c["autor"] for c in (comentarios.carregar(vid) or {}).get("comentarios", [])
                         if c.get("autor")}
    return ordem, hoje


class Grafo:
    """Nós 0..N-1 = vídeos, N..N+M-1 = comentaristas."""

    def __init__(self, ordem):
        self.vids = sorted(ordem)
        self.ordem = [ordem[v] for v in self.vids]
        autores = sorted({a for l in self.ordem for a in l})
        self.N, self.M = len(self.vids), len(autores)
        self.T = self.N + self.M
        self.ia = {a: self.N + j for j, a in enumerate(autores)}
        lin, col = [], []
        for i, l in enumerate(self.ordem):
            for a in set(l):
                lin.append(i)
                col.append(self.ia[a] - self.N)
        self.B = sp.csr_matrix((np.ones(len(lin), dtype=np.float64), (lin, col)), shape=(self.N, self.M))
        Bt = self.B.T.tocsr()
        self.viz = [self.B.indices[self.B.indptr[i]:self.B.indptr[i + 1]] + self.N for i in range(self.N)] + \
                   [Bt.indices[Bt.indptr[j]:Bt.indptr[j + 1]] for j in range(self.M)]

    def induzido(self, mascara):
        """A biadjacência do subgrafo induzido pelos nós marcados."""
        lv = np.flatnonzero(mascara[:self.N])
        lc = np.flatnonzero(mascara[self.N:])
        return self.B[lv][:, lc], lv

    # -- métodos
    def rn(self, n, rng):
        m = np.zeros(self.T, dtype=bool)
        m[rng.choice(self.T, size=n, replace=False)] = True
        return m

    def rw(self, n, rng):
        m = np.zeros(self.T, dtype=bool)
        feitos = 0
        while feitos < n:
            inicio = int(rng.integers(self.T))
            x, passos = inicio, 0
            if not m[x]:
                m[x], feitos = True, feitos + 1
            sorteios = rng.random(100 * n + 1)
            while feitos < n and passos < 100 * n:
                viz = self.viz[x]
                if sorteios[passos] < VOLTA_RW or not len(viz):
                    x = inicio
                else:
                    x = int(viz[rng.integers(len(viz))])
                    if not m[x]:
                        m[x], feitos = True, feitos + 1
                passos += 1
        return m

    def ff(self, n, rng, pf):
        m = np.zeros(self.T, dtype=bool)
        feitos = 0
        sementes = rng.permutation(self.T)
        k = 0
        while feitos < n:
            while m[sementes[k]]:
                k += 1
            fila = deque([int(sementes[k])])
            m[fila[0]], feitos = True, feitos + 1
            while fila and feitos < n:
                x = fila.popleft()
                livres = self.viz[x][~m[self.viz[x]]]
                if not len(livres):
                    continue
                q = rng.geometric(1 - pf) - 1 if pf > 0 else 0      # média pf/(1-pf)
                for y in rng.permutation(livres)[:q]:
                    if feitos >= n:
                        break
                    m[y], feitos = True, feitos + 1
                    fila.append(int(y))
        return m

    def novos_k(self, K):
        m = np.zeros(self.T, dtype=bool)
        m[:self.N] = True
        for l in self.ordem:
            for a in l[:K]:
                m[self.ia[a]] = True
        return m

    def pct_p(self, p):
        """Os p (fração) mais novos dos COMENTÁRIOS de cada vídeo (pelo menos 1)."""
        m = np.zeros(self.T, dtype=bool)
        m[:self.N] = True
        for l in self.ordem:
            for a in l[:max(1, int(np.ceil(p * len(l))))]:
                m[self.ia[a]] = True
        return m

    def pct(self, n):
        """O menor p cujos p% mais novos de cada vídeo dão >= n nós (bisseção)."""
        lo, hi = 0.0, 1.0
        if self.pct_p(lo).sum() >= n:
            return self.pct_p(lo), 0.0
        for _ in range(25):
            meio = (lo + hi) / 2
            if self.pct_p(meio).sum() >= n:
                hi = meio
            else:
                lo = meio
        return self.pct_p(hi), hi

    def novos(self, n):
        """O menor K cujos K mais novos de cada vídeo dão >= n nós (busca binária)."""
        lo, hi = 1, max(len(l) for l in self.ordem)
        if self.novos_k(lo).sum() >= n:
            return self.novos_k(lo), lo
        while lo < hi:
            meio = (lo + hi) // 2
            if self.novos_k(meio).sum() >= n:
                hi = meio
            else:
                lo = meio + 1
        return self.novos_k(lo), lo

    def mascara_hoje(self, hoje):
        m = np.zeros(self.T, dtype=bool)
        m[:self.N] = True
        for v in self.vids:
            for a in hoje.get(v, ()):
                if a in self.ia:
                    m[self.ia[a]] = True
        return m


# ---------------------------------------------------------------- propriedades
def ig_bipartido(B):
    N, M = B.shape
    C = B.tocoo()
    return ig.Graph(n=N + M, edges=list(zip(C.row.tolist(), (C.col + N).tolist())))


def hop_plot(g, rng):
    """Pares (origem, alvo) por distância h, a partir de --origens origens ao acaso."""
    n = g.vcount()
    if n < 2:
        return np.array([1.0])
    cont = Counter()
    for s in rng.choice(n, size=min(args.origens, n), replace=False):
        _, camadas, _ = g.bfs(int(s))
        for h in range(1, len(camadas) - 1):
            cont[h] += camadas[h + 1] - camadas[h]
    if not cont:
        return np.array([1.0])
    hs = np.arange(1, max(cont) + 1)
    return np.array([cont.get(h, 0) for h in hs], dtype=float)


def d_curvas(a, b):
    """D entre duas distribuições dadas por contagens em 1, 2, 3... (o hop-plot)."""
    L = max(len(a), len(b))
    fa = np.cumsum(np.pad(a, (0, L - len(a)))) / max(a.sum(), 1e-12)
    fb = np.cumsum(np.pad(b, (0, L - len(b)))) / max(b.sum(), 1e-12)
    return float(np.max(np.abs(fa - fb)))


def d_ponderado(a, b):
    """D entre duas distribuições com pesos ((valores, pesos)): a dos componentes."""
    (va, pa), (vb, pb) = a, b
    xs = np.union1d(va, vb)
    fa = np.array([pa[va <= x].sum() for x in xs]) / max(pa.sum(), 1e-12)
    fb = np.array([pb[vb <= x].sum() for x in xs]) / max(pb.sum(), 1e-12)
    return float(np.max(np.abs(fa - fb)))


def d_amostras(a, b):
    a, b = np.asarray(a, dtype=float), np.asarray(b, dtype=float)
    if len(a) == 0 or len(b) == 0:
        return 1.0
    return float(ks_2samp(a, b).statistic)


def propriedades(B, rng):
    """As distribuições de um grafo (completo ou amostra) e a partição dos vídeos."""
    out = {}
    N, M = B.shape
    gv = np.asarray(B.sum(axis=1)).ravel()
    gc = np.asarray(B.sum(axis=0)).ravel()
    out["grau_video"] = gv[gv > 0]
    out["grau_coment"] = gc[gc > 0]
    g = ig_bipartido(B)
    tam = np.array([len(c) for c in g.connected_components()], dtype=float)
    out["wcc"] = (tam / max(tam.sum(), 1), tam)              # valores e pesos (nós em cada um)
    out["hops"] = hop_plot(g, rng)
    k = min(args.k_svd, min(N, M) - 1)
    if k >= 2 and B.nnz:
        u, s, _ = svds(B, k=k)
        o = np.argsort(-s)
        out["val_singulares"] = s[o] / s[o][0]
        v1 = np.abs(u[:, o[0]])
        out["vet_singular"] = v1 * np.sqrt(len(v1)) / max(np.linalg.norm(v1), 1e-12)
    else:
        out["val_singulares"] = out["vet_singular"] = np.array([])
    P = (B @ B.T).tocsr()
    P.setdiag(0)
    P.eliminate_zeros()
    Pu = sp.triu(P, k=1).tocoo()
    gp = ig.Graph(n=N, edges=list(zip(Pu.row.tolist(), Pu.col.tolist())))
    out["grau_projecao"] = np.array(gp.degree(), dtype=float) / max(N - 1, 1)
    cos = np.zeros(N * (N - 1) // 2)                           # todos os pares (0 = nada em comum)
    if Pu.nnz:
        cos[:Pu.nnz] = Pu.data / np.sqrt(gv[Pu.row] * gv[Pu.col])
    out["cosseno"] = cos
    out["clustering"] = np.array(gp.transitivity_local_undirected(mode="zero"), dtype=float)
    out["_part"] = None
    if not args.sem_ari and gp.ecount():
        import leidenalg as la
        w = Pu.data / np.sqrt(gv[Pu.row] * gv[Pu.col])
        out["_part"] = la.find_partition(gp, la.RBConfigurationVertexPartition, weights=list(w),
                                         resolution_parameter=args.gamma, seed=0).membership
    return out


def comparar(p0, p, lv):
    d = {}
    for k in PROPS:
        d[k] = (d_curvas(p0[k], p[k]) if k == "hops" else d_ponderado(p0[k], p[k]) if k == "wcc"
                else d_amostras(p0[k], p[k]))
    d["AVG"] = float(np.mean([d[k] for k in PROPS_MEDIA]))
    if p0["_part"] is not None and p["_part"] is not None and len(lv) > 1:
        d["ARI"] = ig.compare_communities([p0["_part"][i] for i in lv], p["_part"], method="ari")
    elif p0["_part"] is not None:
        d["ARI"] = 0.0
    return d


# ---------------------------------------------------------------- gráficos
CORES = ["#257de0", "#f47230", "#00b894", "#f2a600", "#ee7fac", "#008a17", "#6a4ce2", "#ec4647"]
TEXTO, TEXTO2, GRADE = "#191919", "#666666", "#e6e6e6"
NOMES = {"RN": "RN (nós ao acaso)", "RW": "RW (passeio aleatório)", "FF0.7": "FF pf=0,7",
         "FF0.2": "FF pf=0,2", "NOVOS": "NOVOS (K mais novos/vídeo)", "PCT": "PCT (p% mais novos/vídeo)"}


def estilo(ax):
    ax.grid(True, color=GRADE, lw=0.6)
    ax.set_axisbelow(True)
    for s in ("top", "right"):
        ax.spines[s].set_visible(False)
    ax.tick_params(colors=TEXTO2, labelsize=8)


def graficos(tab, real, metodos):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    cor = {m: CORES[i] for i, m in enumerate(metodos)}            # cor fixa por método

    def linha(ax, chave):
        for m in metodos:
            ls = sorted((t["tamanho"], t[chave]) for t in tab if t["metodo"] == m and t.get(chave) is not None)
            if ls:
                ax.plot([x for x, _ in ls], [y for _, y in ls], "-o", color=cor[m], lw=2, ms=5,
                        label=NOMES.get(m, m), markeredgecolor="white", markeredgewidth=1)
        if real and real.get(chave) is not None:
            ax.plot([real["tamanho"]], [real[chave]], marker="*", ms=14, color=TEXTO, ls="none",
                    label="nossa coleta real", zorder=5)

    fig, eixos = plt.subplots(1, 2 if not args.sem_ari else 1, figsize=(13 if not args.sem_ari else 7, 5), dpi=150)
    eixos = np.atleast_1d(eixos)
    linha(eixos[0], "AVG")
    eixos[0].set_title("D média das 7 propriedades do artigo (0 = mesma forma do completo)", fontsize=10, loc="left", color=TEXTO)
    eixos[0].axhline(args.limiar_d, color=TEXTO2, ls=":", lw=1)
    eixos[0].set_ylabel("D de Kolmogorov-Smirnov (média das propriedades)", fontsize=9, color=TEXTO2)
    if not args.sem_ari:
        linha(eixos[1], "ARI")
        eixos[1].set_title("ARI da partição dos vídeos x a do completo (1 = igual)", fontsize=10, loc="left", color=TEXTO)
    for ax in eixos:
        estilo(ax)
        ax.set_xlabel("tamanho da amostra (fração dos nós)", fontsize=9, color=TEXTO2)
    eixos[0].legend(frameon=False, fontsize=8)
    fig.suptitle("Leskovec & Faloutsos (2006), Figura 3, na nossa coleta completa", x=0.01, ha="left",
                 fontsize=11, color=TEXTO)
    fig.tight_layout()
    fig.savefig(os.path.join(SAIDA, "d_x_tamanho.png"))
    plt.close(fig)

    fig, eixos = plt.subplots(2, 5, figsize=(19, 7.5), dpi=130)
    for ax in list(eixos.flat)[len(PROPS):]:
        ax.axis("off")
    for ax, k in zip(eixos.flat, PROPS):
        linha(ax, k)
        ax.set_title(k + ("  (extra)" if k in EXTRAS else ""), fontsize=10, loc="left", color=TEXTO)
        ax.set_ylim(0, 1)
        estilo(ax)
    h, l = eixos.flat[0].get_legend_handles_labels()
    fig.legend(h, l, loc="lower center", ncol=len(l), frameon=False, fontsize=9)
    fig.suptitle("D de Kolmogorov-Smirnov por propriedade x tamanho da amostra", x=0.01, ha="left",
                 fontsize=11, color=TEXTO)
    fig.tight_layout(rect=(0, 0.05, 1, 0.96))
    fig.savefig(os.path.join(SAIDA, "d_por_propriedade.png"))
    plt.close(fig)


# ---------------------------------------------------------------- principal
def main():
    os.makedirs(SAIDA, exist_ok=True)
    ordem, hoje = carregar()
    if len(ordem) < 3:
        raise SystemExit(f"poucos vídeos completos em {os.path.abspath(PASTA_COMPLETOS)}"
                         + (" da rede inicial" if args.inicial else "") + " (rode coletar_tudo.py antes)")
    G = Grafo(ordem)
    print(f"grafo completo: {G.N:,} vídeos, {G.M:,} comentaristas ({G.T:,} nós), {G.B.nnz:,} laços")
    rng = np.random.default_rng(args.semente)
    t0 = time.time()
    p0 = propriedades(G.B, rng)
    print(f"  propriedades do completo em {time.time() - t0:.0f} s")

    metodos = [m.strip() for m in args.metodos.split(",") if m.strip()]
    tamanhos = [float(t) for t in args.tamanhos.split(",") if t.strip()]
    linhas = []
    for tam in tamanhos:
        n = max(2, int(round(tam * G.T)))
        for met in metodos:
            reps = 1 if met in ("NOVOS", "PCT") else args.reps
            for r in range(reps):
                rr = np.random.default_rng([args.semente, r, int(tam * 1000), metodos.index(met)])
                extra = ""
                if met == "RN":
                    m = G.rn(n, rr)
                elif met == "RW":
                    m = G.rw(n, rr)
                elif met.startswith("FF"):
                    m = G.ff(n, rr, float(met[2:]))
                elif met == "NOVOS":
                    m, K = G.novos(n)
                    extra = K
                    if m.sum() > 1.5 * n:                  # nem K = 1 cabe: só os vídeos já passam
                        print(f"  NOVOS {tam:.0%}: mesmo K = 1 dá {m.sum():,} nós (> {n:,}); fica esse")
                elif met == "PCT":
                    m, p = G.pct(n)
                    extra = round(p, 4)
                else:
                    raise SystemExit(f"método desconhecido: {met}")
                B, lv = G.induzido(m)
                d = comparar(p0, propriedades(B, rr), lv)
                linhas.append({"metodo": met, "tamanho": tam, "rep": r, "nos": int(m.sum()),
                               "K": extra, **{k: round(v, 4) for k, v in d.items()}})
            ult = [l for l in linhas if l["metodo"] == met and l["tamanho"] == tam]
            print(f"  {tam:>5.0%} {met:6s} D média {np.mean([l['AVG'] for l in ult]):.3f}"
                  + (f"  ARI {np.mean([l['ARI'] for l in ult]):.2f}" if "ARI" in ult[0] else "")
                  + (f"  (K = {ult[0]['K']})" if met == "NOVOS" else "")
                  + (f"  (os {ult[0]['K']:.1%} mais novos de cada vídeo)" if met == "PCT" else ""), flush=True)

    # a nossa coleta real
    m = G.mascara_hoje(hoje)
    no_cache = len({a for v in G.vids for a in hoje.get(v, ())})
    achados = int(m[G.N:].sum())
    if no_cache and achados < 0.5 * no_cache:
        print(f"  !!! só {achados:,} dos {no_cache:,} comentaristas do cache estão na coleta completa: "
              f"os pseudônimos não batem (chave HMAC diferente entre as duas coletas?). "
              f"A linha 'nossa coleta real' não vale.")
    B, lv = G.induzido(m)
    dr = comparar(p0, propriedades(B, rng), lv)
    real = {"metodo": "nossa coleta real", "tamanho": round(m.sum() / G.T, 4), **{k: round(v, 4) for k, v in dr.items()}}
    print(f"  nossa coleta real: {m.sum():,} nós = {m.sum() / G.T:.0%}, D média {real['AVG']:.3f}"
          + (f", ARI {real['ARI']:.2f}" if "ARI" in real else ""))

    tab = []
    for met in metodos:
        for tam in tamanhos:
            ls = [l for l in linhas if l["metodo"] == met and l["tamanho"] == tam]
            if ls:
                tab.append({"metodo": met, "tamanho": tam,
                            **{k: round(float(np.mean([l[k] for l in ls])), 4)
                               for k in PROPS + ["AVG"] + (["ARI"] if "ARI" in ls[0] else [])}})
    tab.append(real)
    for nome, dados in (("resultados.csv", linhas + [real]), ("tabela.csv", tab)):
        campos = list(dict.fromkeys(k for d in dados for k in d))
        with open(os.path.join(SAIDA, nome), "w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=campos)
            w.writeheader()
            w.writerows(dados)
    graficos(tab[:-1], real, metodos)

    print(f"\nTabela (média das D por propriedade; a última coluna é a média, 'AVG' no artigo):")
    print(f"{'método':8s} {'tam.':>5s} " + " ".join(f"{k[:9]:>9s}" for k in PROPS) + f" {'AVG':>6s}"
          + (f" {'ARI':>5s}" if "ARI" in real else ""))
    for t in tab:
        print(f"{t['metodo'][:8]:8s} {t['tamanho']:>5.0%} " + " ".join(f"{t[k]:>9.3f}" for k in PROPS)
              + f" {t['AVG']:>6.3f}" + (f" {t['ARI']:>5.2f}" if "ARI" in t else ""))
    print(f"\nmenor tamanho com D média <= {args.limiar_d} (e que continua assim nos maiores):")
    for met in metodos:
        ls = sorted((t["tamanho"], t["AVG"]) for t in tab if t["metodo"] == met)
        bom = None
        for tam, d in reversed(ls):
            if d > args.limiar_d:
                break
            bom = tam
        print(f"  {met:6s} {f'{bom:.0%}' if bom is not None else 'nenhum dos testados'}")
    print(f"\nsaída: {SAIDA}")


if __name__ == "__main__":
    main()