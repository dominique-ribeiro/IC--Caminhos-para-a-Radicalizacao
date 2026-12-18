# -*- coding: utf-8 -*-
"""
estrategias_coleta.py: qual estratégia de coleta de comentários guarda melhor a rede, e a
que custo. Na COLETA COMPLETA (data_pure/comentarios_completos, coletar_tudo.py), simula
cada estratégia (o que ela teria lido de cada vídeo, na ordem "mais novos primeiro") e mede
a distância entre a rede que ela daria e a rede completa, como Leskovec & Faloutsos (2006).

As estratégias (de cada vídeo, os primeiros comentários na ordem "mais novos", com as
respostas logo depois de cada conversa, como a coleta lê):
  fixo K       os K primeiros comentários (vídeos menores: todos)          --fixos
  p%           os primeiros p% dos comentários do vídeo (pelo menos 1)      --pcts
  p% até C     os primeiros p%, mas no máximo C comentários                 --cortes
               (o corte limita o custo nos vídeos gigantes)

A rede: bipartida VÍDEOS x COMENTARISTAS, um laço quando o comentarista comentou no vídeo.
A amostra tem SÓ os laços dos comentários lidos (os que a coleta de fato veria), não o
subgrafo induzido: um comentarista lido no vídeo A não ganha o laço com B se o comentário
dele em B não foi lido.

As medidas (D de Kolmogorov-Smirnov, D = max_x |F'(x) - F(x)|: 0 = mesma distribuição,
1 = nada a ver; a média das quatro primeiras é a coluna "D_media"):
  grau_video     comentaristas distintos por vídeo              (L&F S1/S2: graus)
  grau_coment    vídeos por comentarista                         (S1/S2)
  componentes    tamanho dos componentes conexos (S3). Todos os vídeos estão em toda
                 amostra, então, para cada vídeo, a fração dos VÍDEOS que está no
                 componente dele, e a distância é a média de |completo - amostra| nos
                 vídeos (0 = os vídeos ficam juntos como no completo). O D de KS sobre a
                 lista de tamanhos não serve aqui: o completo é praticamente um componente
                 só, e qualquer diferença mínima (98% x 100%) dava D = 1.
  hops           pares alcançáveis a h passos ou menos (hop-plot, S5), por --origens
                 origens ao acaso
  A mais, porque é o que o projeto USA (a rede de vídeos ligada pelos comentaristas em
  comum, clusterizada com Leiden):
  cosseno        D entre os pesos de cosseno de todos os pares de vídeos
  recall_peso    recall PONDERADO das ligações vídeo-vídeo: das ligações do completo
                 (pares com algum comentarista em comum), a fração do PESO total (soma dos
                 cossenos do completo) que fica em pares ainda ligados na amostra. Perder uma
                 ligação fraca custa pouco; perder uma forte custa muito (1 = tudo)
  ARI            partições Leiden dos vídeos (grafo de cosseno, resolução --gamma) da
                 amostra x as do completo, média de --rodadas-leiden x --rodadas-leiden
                 sementes (1 = igual). O Leiden não é estável neste grafo, então também:
  ARI_piso       o "piso de ruído": o ARI médio entre rodadas do Leiden com sementes
                 diferentes NO PRÓPRIO COMPLETO. Nenhuma amostra passa disso.
  ARI_rel        ARI / ARI_piso (1 = tão parecida com o completo quanto o completo é
                 consigo mesmo). ARI_dp: o desvio-padrão do ARI entre os pares de sementes.
  E as outras do artigo (fora da média): val_singulares (S8), vet_singular (S7),
  clustering (S9).
  Custo: comentários lidos (e % do total) e o máximo lido num vídeo.

Vídeos pela metade (coletar_tudo.py ainda coletando, em comentarios_completos/_parcial/):
entram se o que já foi salvo cobre o que TODA estratégia leria deles, ou seja, pelo menos
o maior p de --pcts/--pcts-corte (0,5 = metade) do total real do vídeo. Senão, ficam fora
(e o terminal diz quanto falta). O total real vem do estado do parcial (num_api), da API
(commentCount, 1 unidade; precisa de YOUTUBE_API_KEY) ou de --totais VID=N. Nesses vídeos,
p% é calculado sobre o total real; a "rede completa" usa o que já foi coletado deles.

Saída: data_analysed/analyse-<projeto>/estrategias/
  resultados.csv        uma linha por estratégia x parâmetro: custo e todas as medidas
  d_x_custo.png         D média x % dos comentários lidos, uma linha por família (o gráfico
                        que decide: a mais baixa no mesmo custo é a melhor)
  medidas_x_custo.png   cada medida x custo, um painel por medida
  No terminal: a tabela e as estratégias "eficientes" (nenhuma outra é melhor E mais barata).

Uso (da pasta code/):
  python3 analysing_code/estrategias_coleta.py --primeiros 1000
  python3 analysing_code/estrategias_coleta.py --primeiros 1000 --fixos 500,1000,2000 --pcts 0.1,0.2 --cortes 1000
"""

import os, sys; sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # code/
import caminhos  # noqa: E402,F401  (pastas do código no import; os dados em data_pure/)
import argparse
import csv
import glob
import gzip
import json
import time
from collections import Counter

import numpy as np
import scipy.sparse as sp
from scipy.sparse.linalg import svds
from scipy.stats import ks_2samp
import igraph as ig

ap = argparse.ArgumentParser(description="Compara estratégias de coleta de comentários com a coleta completa.")
ap.add_argument("--projeto", default="clusters")
ap.add_argument("--primeiros", type=int, default=0,
                help="só os N primeiros achados (a lista que coletar_tudo.py --primeiros N gravou)")
ap.add_argument("--fixos", default="100,250,500,1000,1500,2000,3000,5000",
                help="K da estratégia 'fixo K' (comentários por vídeo)")
ap.add_argument("--pcts", default="0.05,0.1,0.15,0.2,0.3,0.4,0.5",
                help="p da estratégia 'p%%' (fração dos comentários de cada vídeo)")
ap.add_argument("--cortes", default="500,1000,1500,2000",
                help="C da estratégia 'p%% até C' (cada p de --pcts-corte com cada C)")
ap.add_argument("--pcts-corte", default="0.1,0.15,0.2,0.3",
                help="os p combinados com os cortes")
ap.add_argument("--origens", type=int, default=200, help="origens das buscas do hop-plot")
ap.add_argument("--k-svd", type=int, default=30, help="quantos valores singulares comparar")
ap.add_argument("--gamma", type=float, default=1.0, help="resolução do Leiden para o ARI")
ap.add_argument("--rodadas-leiden", type=int, default=10,
                help="sementes do Leiden por rede (para o ARI e o piso de ruído)")
ap.add_argument("--totais", default="",
                help="total real de comentários de vídeos pela metade: VID=N,VID2=N2 (senão vem do "
                     "estado do parcial ou da API)")
ap.add_argument("--sem-parciais", action="store_true", help="ignora os vídeos pela metade")
ap.add_argument("--semente", type=int, default=0)
args = ap.parse_args()

PASTA_COMPLETOS = "comentarios_completos"
SAIDA = os.path.join(caminhos.analise(args.projeto), "estrategias")
MEDIA = ["grau_video", "grau_coment", "componentes", "hops"]
DISTANCIAS = MEDIA + ["cosseno", "val_singulares", "vet_singular", "clustering"]


# ---------------------------------------------------------------- dados
def p_max():
    ps = [float(x) for x in (args.pcts + "," + args.pcts_corte).split(",") if x.strip()]
    return max(ps) if ps else 0.0


def total_real(vid, est):
    """O total de comentários do vídeo: --totais, o estado do parcial, ou a API."""
    for par in (x for x in args.totais.split(",") if "=" in x):
        v, n = par.split("=", 1)
        if v.strip() == vid and n.strip().isdigit():
            return int(n), "--totais"
    if str(est.get("num_api") or "").isdigit():
        return int(est["num_api"]), "estado do parcial"
    chave = os.environ.get("YOUTUBE_API_KEY")
    if chave:
        try:
            from googleapiclient.discovery import build
            api = build("youtube", "v3", developerKey=chave, cache_discovery=False)
            it = api.videos().list(part="statistics", id=vid).execute().get("items", [])
            n = (it[0].get("statistics") or {}).get("commentCount") if it else None
            if n is not None and str(n).isdigit():
                return int(n), "API"
        except Exception as e:                       # quota, rede: sem total
            print(f"  ({vid}: a API não deu o total: {type(e).__name__})")
    return None, None


def carregar_parcial(vid):
    """Os autores do que coletar_tudo.py já salvou do vídeo (na ordem da coleta), ou None.
    Lê só o que o estado confirma (uma página gravada pela metade fica fora)."""
    base = os.path.join(PASTA_COMPLETOS, "_parcial", vid)
    try:
        with open(base + ".estado.json", encoding="utf-8") as f:
            est = json.load(f)
        with open(base + ".jsonl", "rb") as f:
            bruto = f.read(int(est.get("bytes", 0)))
    except (OSError, ValueError):
        return None, None
    if est.get("ordem", "new") != "new":
        return None, None
    autores, vistos = [], set()
    for l in bruto.decode("utf-8", errors="ignore").splitlines():
        try:
            c = json.loads(l)
        except ValueError:
            continue
        y = c.get("_yid")
        if y is not None:                            # depois de um recomeço pode repetir
            if y in vistos:
                continue
            vistos.add(y)
        if c.get("autor"):
            autores.append(c["autor"])
    return autores, est


def carregar():
    """vídeo -> autores dos comentários na ordem da coleta (mais novos primeiro, cada
    conversa seguida das suas respostas); vídeo -> total real (só dos que entraram pela
    metade)."""
    alvo = None
    if args.primeiros:
        arq = os.path.join(PASTA_COMPLETOS, f"_primeiros_{args.primeiros}.txt")
        if not os.path.isfile(arq):
            raise SystemExit(f"não achei {os.path.abspath(arq)} (rode coletar_tudo.py --primeiros "
                             f"{args.primeiros} antes)")
        with open(arq, encoding="utf-8") as f:
            alvo = {l.strip() for l in f if l.strip()}
    ordem, fora = {}, []
    for arq in sorted(glob.glob(os.path.join(PASTA_COMPLETOS, "*.json.gz"))):
        vid = os.path.basename(arq)[:-len(".json.gz")]
        if alvo is not None and vid not in alvo:
            continue
        try:
            with gzip.open(arq, "rt", encoding="utf-8") as f:
                d = json.load(f)
        except (OSError, ValueError):
            fora.append(vid)
            continue
        if not d.get("completo"):
            fora.append(vid)
            continue
        if d.get("ordem", "new") != "new":
            fora.append(vid)                           # só a ordem "mais novos"
            continue
        cs = sorted(d.get("comentarios", []), key=lambda c: c.get("pos", 0))
        lista = [c["autor"] for c in cs if c.get("autor")]
        if lista:
            ordem[vid] = lista
    reais = {}
    candidatos = (alvo if alvo is not None else
                  {os.path.basename(a)[:-len(".estado.json")]
                   for a in glob.glob(os.path.join(PASTA_COMPLETOS, "_parcial", "*.estado.json"))})
    for vid in sorted(set(candidatos) - set(ordem)) if not args.sem_parciais else []:
        autores, est = carregar_parcial(vid)
        if not autores:
            continue
        total, fonte = total_real(vid, est)
        pm = p_max()
        if total is None:
            print(f"  - {vid} (pela metade, {len(autores):,} comentários): sem o total real, fica fora "
                  f"(passe --totais {vid}=N)")
            continue
        total = max(total, len(autores))
        frac = len(autores) / total
        if frac + 1e-9 < pm:
            print(f"  - {vid} (pela metade): {len(autores):,} de {total:,} comentários ({frac:.0%}, total: "
                  f"{fonte}). As estratégias leem até {pm:.0%}: fica FORA. Entraria com mais "
                  f"{int(np.ceil(pm * total)) - len(autores):,} comentários, ou com --pcts e --pcts-corte "
                  f"até {int(frac * 100)}%.")
            continue
        ordem[vid] = autores
        reais[vid] = total
        print(f"  + {vid} (pela metade): {len(autores):,} de {total:,} comentários ({frac:.0%}, total: {fonte}) "
              f"cobre todas as estratégias (até {pm:.0%}): ENTRA. Na rede completa ficam só os "
              f"{len(autores):,} já coletados.")
    faltam = len(alvo - set(ordem)) if alvo is not None else 0
    return ordem, faltam, reais


class Rede:
    """Vídeos 0..N-1; comentaristas indexados 0..M-1 (a biadjacência é N x M)."""

    def __init__(self, ordem, reais=None):
        self.vids = sorted(ordem)
        autores = sorted({a for l in ordem.values() for a in l})
        self.ia = {a: j for j, a in enumerate(autores)}
        self.N, self.M = len(self.vids), len(autores)
        self.cod = [np.fromiter((self.ia[a] for a in ordem[v]), dtype=np.int64, count=len(ordem[v]))
                    for v in self.vids]          # os comentaristas de cada vídeo, na ordem da coleta
        self.n = np.array([len(c) for c in self.cod])
        reais = reais or {}
        self.n_real = np.array([max(reais.get(v, 0), k) for v, k in zip(self.vids, self.n)])  # p% usa este
        self.parciais = [v for v in self.vids if v in reais]
        self.total = int(self.n.sum())

    def amostra(self, lidos):
        """lidos[i] = quantos comentários (do começo) do vídeo i a estratégia leu. A
        biadjacência só com os laços desses comentários (com as colunas de todos os
        comentaristas, os não vistos ficam vazios)."""
        lin = np.concatenate([np.full(k, i, dtype=np.int64) for i, k in enumerate(lidos)])
        col = np.concatenate([c[:k] for c, k in zip(self.cod, lidos)])
        B = sp.csr_matrix((np.ones(len(lin)), (lin, col)), shape=(self.N, self.M))
        B.data[:] = 1.0                               # vários comentários do mesmo par: um laço
        return B

    def completo(self):
        return self.amostra(self.n)


def estrategias(rede):
    """(família, rótulo, parâmetro, nº lido de cada vídeo)."""
    n, nr = rede.n, rede.n_real                     # nr: o total real (vídeos pela metade)
    out = []
    for K in (int(x) for x in args.fixos.split(",") if x.strip()):
        out.append(("fixo K", f"K={K}", K, np.minimum(n, K)))
    for p in (float(x) for x in args.pcts.split(",") if x.strip()):
        out.append(("p%", f"{p:.0%}", p, np.minimum(np.maximum(1, np.ceil(p * nr)), n).astype(int)))
    for C in (int(x) for x in args.cortes.split(",") if x.strip()):
        for p in (float(x) for x in args.pcts_corte.split(",") if x.strip()):
            out.append((f"p% até {C}", f"{p:.0%} até {C}", (p, C),
                        np.minimum(np.minimum(np.maximum(1, np.ceil(p * nr)), C), n).astype(int)))
    return out


# ---------------------------------------------------------------- medidas
def d_ks(a, b):
    a, b = np.asarray(a, dtype=float), np.asarray(b, dtype=float)
    if len(a) == 0 or len(b) == 0:
        return 1.0
    return float(ks_2samp(a, b).statistic)


def d_curvas(a, b):
    """D entre duas distribuições dadas por contagens em h = 1, 2, 3... (o hop-plot)."""
    L = max(len(a), len(b))
    fa = np.cumsum(np.pad(a, (0, L - len(a)))) / max(a.sum(), 1e-12)
    fb = np.cumsum(np.pad(b, (0, L - len(b)))) / max(b.sum(), 1e-12)
    return float(np.max(np.abs(fa - fb)))


def grafo_ig(B):
    """Só os nós com algum laço (comentaristas não vistos ficam fora). Vídeos 0..N-1."""
    N = B.shape[0]
    C = B.tocoo()
    usados = np.unique(C.col)
    nova = np.full(B.shape[1], -1, dtype=np.int64)
    nova[usados] = np.arange(len(usados)) + N
    return ig.Graph(n=N + len(usados), edges=np.column_stack([C.row, nova[C.col]]).tolist())


def hop_plot(g, rng):
    n = g.vcount()
    cont = Counter()
    for s in rng.choice(n, size=min(args.origens, n), replace=False):
        _, camadas, _ = g.bfs(int(s))
        for h in range(1, len(camadas) - 1):
            cont[h] += camadas[h + 1] - camadas[h]
    if not cont:
        return np.array([1.0])
    return np.array([cont.get(h, 0) for h in range(1, max(cont) + 1)], dtype=float)


def medidas(B, rng):
    N = B.shape[0]
    out = {}
    gv = np.asarray(B.sum(axis=1)).ravel()
    gc = np.asarray(B.sum(axis=0)).ravel()
    out["grau_video"] = gv
    out["grau_coment"] = gc[gc > 0]
    g = grafo_ig(B)
    memb = np.array(g.connected_components().membership)
    vid_por_comp = Counter(memb[:N].tolist())
    out["_comp_video"] = np.array([vid_por_comp[c] for c in memb[:N]], dtype=float) / N
    out["_maior_comp"] = max(vid_por_comp.values()) / N
    out["hops"] = hop_plot(g, rng)
    k = min(args.k_svd, min(B.shape) - 1)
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
    w = Pu.data / np.sqrt(gv[Pu.row] * gv[Pu.col]) if Pu.nnz else np.array([])
    cos = np.zeros(N * (N - 1) // 2)                  # todos os pares (0 = nada em comum)
    cos[:len(w)] = w
    out["cosseno"] = cos
    out["_pesos"] = dict(zip(zip(Pu.row.tolist(), Pu.col.tolist()), w.tolist()))
    gp = ig.Graph(n=N, edges=list(zip(Pu.row.tolist(), Pu.col.tolist())))
    out["clustering"] = np.array(gp.transitivity_local_undirected(mode="zero"), dtype=float)
    out["_parts"] = []
    if gp.ecount():
        import leidenalg as la
        out["_parts"] = [la.find_partition(gp, la.RBConfigurationVertexPartition, weights=list(w),
                                           resolution_parameter=args.gamma, seed=s).membership
                         for s in range(args.rodadas_leiden)]
    return out


def ari(p, q):
    return ig.compare_communities(p, q, method="ari")


def piso_ari(m0):
    """ARI entre rodadas do Leiden (sementes diferentes) no próprio completo: média e dp."""
    ps = m0["_parts"]
    v = [ari(ps[i], ps[j]) for i in range(len(ps)) for j in range(i + 1, len(ps))]
    return [float(np.mean(v)), float(np.std(v))] if v else [1.0, 0.0]


def comparar(m0, m):
    d = {}
    for k in ("grau_video", "grau_coment", "cosseno", "val_singulares", "vet_singular", "clustering"):
        d[k] = d_ks(m0[k], m[k])
    d["componentes"] = float(np.mean(np.abs(m0["_comp_video"] - m["_comp_video"])))
    d["hops"] = d_curvas(m0["hops"], m["hops"])
    d["D_media"] = float(np.mean([d[k] for k in MEDIA]))
    p0 = m0["_pesos"]
    d["recall_peso"] = sum(p0[e] for e in m["_pesos"] if e in p0) / max(sum(p0.values()), 1e-12)
    d["maior_comp_videos"] = m["_maior_comp"]
    v = [ari(a, b) for a in m0["_parts"] for b in m["_parts"]]
    d["ARI"] = float(np.mean(v)) if v else 0.0
    d["ARI_dp"] = float(np.std(v)) if v else 0.0
    d["ARI_rel"] = d["ARI"] / PISO[0] if PISO[0] > 0 else 0.0
    return d


PISO = [1.0, 0.0]          # (média, dp) do ARI entre sementes no completo; preenchido no main


# ---------------------------------------------------------------- gráficos
CORES = ["#257de0", "#f47230", "#00b894", "#f2a600", "#ee7fac", "#008a17", "#6a4ce2", "#ec4647"]
TEXTO, TEXTO2, GRADE = "#191919", "#666666", "#e6e6e6"


def estilo(ax):
    ax.grid(True, color=GRADE, lw=0.6)
    ax.set_axisbelow(True)
    for s in ("top", "right"):
        ax.spines[s].set_visible(False)
    ax.tick_params(colors=TEXTO2, labelsize=8)


def graficos(linhas):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    familias = list(dict.fromkeys(l["familia"] for l in linhas))
    cor = {f: CORES[i % len(CORES)] for i, f in enumerate(familias)}

    def desenhar(ax, chave, rotulos=False):
        for f in familias:
            ls = sorted((l for l in linhas if l["familia"] == f), key=lambda l: l["pct_lidos"])
            xs, ys = [l["pct_lidos"] for l in ls], [l[chave] for l in ls]
            ax.plot(xs, ys, "-o", color=cor[f], lw=2, ms=5, label=f, markeredgecolor="white", markeredgewidth=1)
            if rotulos:
                for l, x, y in zip(ls, xs, ys):
                    ax.annotate(l["rotulo"].split(" até")[0], (x, y), xytext=(3, 3), textcoords="offset points",
                                fontsize=6.5, color=cor[f])
        if chave == "ARI":
            ax.axhline(PISO[0], color=TEXTO2, ls="--", lw=1, label=f"piso de ruído do ARI ({PISO[0]:.2f})")
            ax.axhspan(PISO[0] - PISO[1], PISO[0] + PISO[1], color=GRADE, alpha=0.6, lw=0)
        ax.set_xscale("log")
        ax.xaxis.set_major_locator(matplotlib.ticker.FixedLocator([0.5, 1, 2, 5, 10, 20, 30, 50, 70, 100]))
        ax.xaxis.set_major_formatter(matplotlib.ticker.FuncFormatter(lambda v, _: f"{v:g}%"))
        ax.xaxis.set_minor_formatter(matplotlib.ticker.NullFormatter())
        estilo(ax)

    fig, ax = plt.subplots(figsize=(10, 6), dpi=150)
    desenhar(ax, "D_media", rotulos=True)
    ax.set_xlabel("custo: % dos comentários lidos (escala log)", fontsize=9, color=TEXTO2)
    ax.set_ylabel("D média (graus, componentes, hops); 0 = igual ao completo", fontsize=9, color=TEXTO2)
    ax.set_title("Distância à rede completa x custo da coleta\nmais baixo no mesmo custo = melhor",
                 fontsize=10, loc="left", color=TEXTO)
    ax.legend(frameon=False, fontsize=8)
    fig.tight_layout()
    fig.savefig(os.path.join(SAIDA, "d_x_custo.png"))
    plt.close(fig)

    painel = [("grau_video", "D graus dos vídeos"), ("grau_coment", "D graus dos comentaristas"),
              ("componentes", "componentes (dif. média por vídeo)"), ("hops", "D hop-plot"),
              ("cosseno", "D pesos de cosseno (extra)"), ("recall_peso", "peso das ligações mantido (extra)"),
              ("ARI", "ARI dos clusters, média das sementes (extra)"), ("clustering", "D clustering (artigo)")]
    fig, eixos = plt.subplots(2, 4, figsize=(19, 8), dpi=130)
    for ax, (k, titulo) in zip(eixos.flat, painel):
        desenhar(ax, k)
        ax.set_title(titulo, fontsize=10, loc="left", color=TEXTO)
        ax.set_ylim(0, 1.02)
    h, lab = eixos.flat[6].get_legend_handles_labels()       # o do ARI tem também o piso
    fig.legend(h, lab, loc="lower center", ncol=len(lab), frameon=False, fontsize=9)
    fig.suptitle("Cada medida x custo (% dos comentários lidos, log). Distâncias: 0 = igual; recall e ARI: 1 = igual",
                 x=0.01, ha="left", fontsize=11, color=TEXTO)
    fig.tight_layout(rect=(0, 0.05, 1, 0.96))
    fig.savefig(os.path.join(SAIDA, "medidas_x_custo.png"))
    plt.close(fig)


# ---------------------------------------------------------------- principal
def main():
    os.makedirs(SAIDA, exist_ok=True)
    ordem, faltam, reais = carregar()
    if len(ordem) < 3:
        raise SystemExit(f"poucos vídeos completos em {os.path.abspath(PASTA_COMPLETOS)} (rode coletar_tudo.py antes)")
    rede = Rede(ordem, reais)
    print(f"rede completa: {rede.N:,} vídeos, {rede.M:,} comentaristas, {rede.total:,} comentários"
          + (f" ({len(rede.parciais)} pela metade)" if rede.parciais else "")
          + (f"  ({faltam:,} vídeo(s) da lista ainda sem coleta completa ficam fora)" if faltam else ""))
    t0 = time.time()
    rng = np.random.default_rng(args.semente)
    m0 = medidas(rede.completo(), rng)
    PISO[:] = piso_ari(m0)
    print(f"  medidas do completo em {time.time() - t0:.0f} s; maior componente com "
          f"{m0['_maior_comp']:.1%} dos vídeos; {len(m0['_pesos']):,} ligações vídeo-vídeo")
    print(f"  piso de ruído do ARI (Leiden no completo, {args.rodadas_leiden} sementes): "
          f"{PISO[0]:.3f} ± {PISO[1]:.3f}")

    linhas = []
    for fam, rot, par, lidos in estrategias(rede):
        t0 = time.time()
        m = medidas(rede.amostra(lidos), np.random.default_rng([args.semente, len(linhas)]))
        d = comparar(m0, m)
        linhas.append({"familia": fam, "rotulo": rot, "lidos": int(lidos.sum()),
                       "pct_lidos": round(100.0 * lidos.sum() / rede.total, 3), "max_por_video": int(lidos.max()),
                       **{k: round(v, 4) for k, v in d.items()}})
        l = linhas[-1]
        print(f"  {rot:>14s}: {l['pct_lidos']:6.2f}% lidos  D média {l['D_media']:.3f}  ARI {l['ARI']:.2f}  "
              f"({l['ARI_rel']:.0%} do piso)  peso mantido {l['recall_peso']:.0%}  [{time.time() - t0:.0f} s]", flush=True)

    todas = linhas
    campos = list(dict.fromkeys(k for l in todas for k in l))
    with open(os.path.join(SAIDA, "resultados.csv"), "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=campos)
        w.writeheader()
        w.writerows(todas)
    graficos(linhas)

    cols = ["grau_video", "grau_coment", "componentes", "hops", "D_media", "cosseno", "recall_peso", "ARI", "ARI_rel"]
    print(f"\n{'estratégia':>14s} {'% lidos':>8s} {'máx/víd':>8s} " + " ".join(f"{c[:11]:>11s}" for c in cols))
    for l in sorted(todas, key=lambda l: l["pct_lidos"]):
        print(f"{l['rotulo']:>14s} {l['pct_lidos']:>7.2f}% {str(l['max_por_video']):>8s} "
              + " ".join(f"{l[c]:>11.3f}" for c in cols))
    # eficientes: nenhuma outra é ao mesmo tempo mais barata (ou igual) e melhor
    efic = [l for l in linhas if not any(o is not l and o["pct_lidos"] <= l["pct_lidos"]
                                         and o["D_media"] < l["D_media"] for o in linhas)]
    print("\nestratégias eficientes (nenhuma outra tem D média menor gastando o mesmo ou menos):")
    for l in sorted(efic, key=lambda l: l["pct_lidos"]):
        print(f"  {l['rotulo']:>14s}: {l['pct_lidos']:6.2f}% dos comentários, D média {l['D_media']:.3f}, ARI {l['ARI']:.2f} "
              f"({l['ARI_rel']:.0%} do piso), peso mantido {l['recall_peso']:.0%}")
    print(f"\nsaída: {SAIDA}")


if __name__ == "__main__":
    main()