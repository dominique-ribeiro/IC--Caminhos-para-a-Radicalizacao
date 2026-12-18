# -*- coding: utf-8 -*-
"""
kossinets.py: a coleta de comentários basta? As métricas de Kossinets (2006),
"Effects of missing data in social networks", Social Networks 28: 247-268.

Como o artigo vê a rede (e como isso cai na nossa):
  Kossinets: grafo bipartido ATORES x CONTEXTOS; a rede estudada é a projeção nos atores
  (dois atores ligados se dividem >= 1 contexto).
  Aqui: ATORES = VÍDEOS, CONTEXTOS = COMENTARISTAS. A projeção é o grafo dos vídeos (o que
  o cluster/dynamic agrupa): dois vídeos ligados se têm >= 1 comentarista em comum.

Métricas do artigo (seção 3.1, Tabela 1), na projeção:
  z    grau médio                      V    variância do grau
  C    clustering = 3·triângulos/trios conectados (transitividade)
  r_U  assortatividade por grau (Pearson dos graus nas pontas das arestas)
  N_C  nº de componentes                S_L  fração dos vídeos no maior componente
  l_L  caminho médio no maior componente (aqui por amostra de origens, --origens)
  e no bipartido: mu (comentaristas por vídeo), nu (vídeos por comentarista), r_B,
  beta = 1 - z/(mu·nu) (redundância, seção 4.1.1).
  Erro relativo eps = |q - q0| / q0; tolerável se eps <= 10% (para r, que pode ser 0,
  o artigo não usa eps: aqui sai a diferença absoluta).
  A mais (não está no artigo): ARI da partição Leiden no grafo de COSSENO (o que os
  projetos realmente usam) contra a partição com todos os dados. O "piso" é o ARI entre
  duas sementes do Leiden com os dados completos (abaixo dele não dá para cobrar).

Mecanismos de dado faltante (Tabela 2 do artigo, traduzidos):
  BSPA   fração theta dos VÍDEOS fora (vídeo que não entrou / não foi coletado)
  BSPC   fração theta dos COMENTARISTAS fora (comentário apagado, oculto, filtrado)
  FCC    "fixed choice" por contexto: cada ator só registra até K contextos. Aqui: cada
         vídeo só tem os K comentários coletados -> é EXATAMENTE o nosso corte.
           FCC-novos      os K MAIS NOVOS (o que o coletor faz: cada passada começa
                          pelos mais novos; no cache eles vêm primeiro)
           FCC-aleatório  K ao acaso (o que o artigo supõe)
         O artigo dá o corte em unidades de mu (k = K/mu); Tabela 4: no cond-mat o
         corte tolerável para z foi 5,5·mu, C 8·mu, S_L 3,5·mu, l_L 6,5·mu.
  (O NRE, não-resposta, não tem par aqui: um vídeo "não responde" simplesmente não
   tem comentários, e isso já é o BSPA.)

"Verdade" (q0): não temos a rede completa. Duas bases:
  observado   todos os vídeos com comentários, como estão no cache. Os cortes mostram
              se a rede já SATUROU: se cortar em metade do que coletamos quase não muda
              nada, coletar o dobro provavelmente também não mudaria.
  completos   só os vídeos coletados por inteiro (completo_ordem == "new"): aí o corte
              é medido contra a verdade de fato (mas são vídeos menores).

Também: a cobertura real (comentários no cache / nº do YouTube, coluna num_comentarios
dos CSVs, quando existe), o K efetivo e o corte real em unidades de mu verdadeiro.

Saída: data_analysed/analyse-<projeto>/kossinets/[dia<d>|todos]/
  tabela1.csv            propriedades (observado, completos, bipartido aleatório)
  sensibilidade.csv      cada mecanismo x nível x repetição: as métricas e eps
  tolerancia.csv         theta máximo / K mínimo com eps <= 10% (Tabelas 3 e 4)
  cobertura.csv          por vídeo: coletados, no YouTube, cobertura
  perda_<base>.png       métricas x theta (BSPA, BSPC)   (Figs. 6, 8-11)
  corte_<base>.png       métricas x K (FCC-novos, FCC-aleatório)   (Fig. 12)

Uso (da pasta code/ ou de qualquer lugar):
  python3 analysing_code/kossinets.py --projeto clusters --dia 1
  python3 analysing_code/kossinets.py --projeto dynamic --dia 1
  python3 analysing_code/kossinets.py --projeto clusters --todos   (todos os dias juntos; pesado)
"""

import os, sys; sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # code/
import caminhos  # noqa: E402,F401  (pastas do código no import; os dados em data_pure/)
import argparse
import csv
import glob
import json
import math
import re
from collections import defaultdict

import numpy as np
import scipy.sparse as sp
import igraph as ig
import leidenalg as la

ap = argparse.ArgumentParser(description=__doc__.split("\n")[1])
ap.add_argument("--projeto", default="clusters", help="pasta em data_pure/ (clusters, dynamic)")
ap.add_argument("--dia", default=None, help="o dia (chave de estado.json); sem ele: o 1º")
ap.add_argument("--todos", action="store_true", help="todos os dias num grafo só (pode pesar)")
ap.add_argument("--reps", type=int, default=5, help="repetições dos mecanismos aleatórios (artigo: 50)")
ap.add_argument("--thetas", default="0.1,0.2,0.3,0.4,0.5,0.6,0.7,0.8")
ap.add_argument("--cortes", default="25,50,100,250,500,1000,2000,4000,8000",
                help="valores de K (comentários por vídeo)")
ap.add_argument("--origens", type=int, default=300, help="origens das buscas para l_L (0: exato)")
ap.add_argument("--gamma", type=float, default=1.0, help="resolução do Leiden para o ARI")
ap.add_argument("--sem-ari", action="store_true", help="não calcula o ARI (mais rápido)")
ap.add_argument("--sem-completos", action="store_true", help="só a base 'observado'")
ap.add_argument("--min-completos", type=int, default=50, help="mínimo de vídeos para a base 'completos'")
ap.add_argument("--semente", type=int, default=0)
args = ap.parse_args()

import comentarios  # noqa: E402  (walk_helpers_code; o cache em data_pure/comentarios)

PASTA = args.projeto
TOL = 0.10
METRICAS = ["z", "C", "r_U", "S_L", "l_L"]
NOMES = {"z": "grau médio z", "C": "clustering C", "r_U": "assortatividade r_U",
         "S_L": "maior componente S_L", "l_L": "caminho médio l_L", "ARI": "ARI da partição (cosseno)"}
rng_global = np.random.default_rng(args.semente)


# ---------------------------------------------------------------- dados
def dias_do_projeto():
    caminho = os.path.join(PASTA, "estado.json")
    if not os.path.isfile(caminho):
        raise SystemExit(f"não achei {os.path.abspath(caminho)}")
    with open(caminho, encoding="utf-8") as f:
        return list(json.load(f).get("dias", {}))


def videos_e_tamanhos(dia):
    """Vídeos das caminhadas e recomendações (do dia, ou todos) e o nº de comentários do
    YouTube (num_comentarios, se o CSV tiver)."""
    vids, tam = [], {}
    padrao = re.compile(r"^(caminhada|recomendacoes)_(.+)\.csv$")
    do_dia = re.compile(rf"^(caminhada|recomendacoes)_.+?_{re.escape(dia)}_") if dia else None
    for arq in sorted(glob.glob(os.path.join(PASTA, "*.csv"))):
        nome = os.path.basename(arq)
        if not padrao.match(nome) or (do_dia and not do_dia.match(nome)):
            continue
        with open(arq, newline="", encoding="utf-8") as f:
            for r in csv.DictReader(f):
                v = r.get("video_id")
                if not v:
                    continue
                vids.append(v)
                n = (r.get("num_comentarios") or "").strip()
                if n.isdigit():
                    tam[v] = max(tam.get(v, 0), int(n))
    return list(dict.fromkeys(vids)), tam


def ler_cache(vids):
    """vídeo -> lista ordenada dos autores (um por comentário, na ordem do cache: os mais
    novos primeiro), e o conjunto dos vídeos coletados por inteiro."""
    seq, completos = {}, set()
    for v in vids:
        d = comentarios.carregar(v)
        if not d:
            continue
        lista = [c["autor"] for c in d.get("comentarios", []) if c.get("autor")]
        if lista:
            seq[v] = lista
            if d.get("completo_ordem") == "new":
                completos.add(v)
    return seq, completos


# ---------------------------------------------------------------- rede
class Base:
    """Um conjunto de vídeos com seus comentários (a 'verdade' q0 de uma base)."""

    def __init__(self, nome, seq):
        self.nome = nome
        self.vids = sorted(seq)
        self.seq = {v: seq[v] for v in self.vids}
        autores = sorted({a for l in self.seq.values() for a in l})
        self.col = {a: i for i, a in enumerate(autores)}
        self.M = len(autores)
        self.mu_coment = float(np.mean([len(l) for l in self.seq.values()]))   # comentários/vídeo

    def matriz(self, conjuntos):
        """conjuntos: vídeo -> iterável de autores. Linhas na ordem de `conjuntos`."""
        lin, col = [], []
        for i, v in enumerate(conjuntos):
            for a in set(conjuntos[v]):
                lin.append(i)
                col.append(self.col[a])
        B = sp.csr_matrix((np.ones(len(lin), dtype=np.float32), (lin, col)),
                          shape=(len(conjuntos), self.M))
        return list(conjuntos), B


def propriedades(B, nomes_vids, ref=None, calcular_ari=True):
    """As métricas de Kossinets na projeção (e no bipartido) de B (vídeos x comentaristas)."""
    out = {}
    N = B.shape[0]
    gv = np.asarray(B.sum(axis=1)).ravel()               # comentaristas por vídeo
    gc = np.asarray(B.sum(axis=0)).ravel()               # vídeos por comentarista
    E_b = B.nnz
    out["N"] = N
    out["M"] = int((gc > 0).sum())
    out["mu"] = float(gv.mean()) if N else 0.0
    out["nu"] = float(gc[gc > 0].mean()) if out["M"] else 0.0
    if E_b > 1:
        Bc = B.tocoo()
        x, y = gv[Bc.row], gc[Bc.col]
        out["r_B"] = float(np.corrcoef(x, y)[0, 1]) if x.std() > 0 and y.std() > 0 else float("nan")
    else:
        out["r_B"] = float("nan")
    P = (B @ B.T).tocsr()
    P.setdiag(0)
    P.eliminate_zeros()
    Pu = sp.triu(P, k=1).tocoo()
    g = ig.Graph(n=N, edges=list(zip(Pu.row.tolist(), Pu.col.tolist())))
    graus = np.array(g.degree(), dtype=float)
    out["z"] = float(graus.mean()) if N else 0.0
    out["V"] = float(graus.var()) if N else 0.0
    out["C"] = float(g.transitivity_undirected()) if g.ecount() else float("nan")
    out["r_U"] = float(g.assortativity_degree(directed=False)) if g.ecount() > 1 else float("nan")
    comp = g.connected_components()
    out["N_C"] = len(comp)
    maior = max(comp, key=len) if N else []
    out["S_L"] = len(maior) / N if N else 0.0
    out["l_L"] = caminho_medio(g.induced_subgraph(maior)) if len(maior) > 1 else float("nan")
    out["beta"] = 1 - out["z"] / (out["mu"] * out["nu"]) if out["mu"] * out["nu"] > 0 else float("nan")
    if calcular_ari and not args.sem_ari:
        # o grafo que os projetos usam: cosseno = comuns / sqrt(|A||B|)
        w = Pu.data / np.sqrt(gv[Pu.row] * gv[Pu.col])
        part = leiden(g, w)
        out["_part"] = dict(zip(nomes_vids, part))
        if ref is not None:
            comuns = [v for v in nomes_vids if v in ref]
            out["ARI"] = ig.compare_communities([ref[v] for v in comuns],
                                                [out["_part"][v] for v in comuns],
                                                method="ari") if len(comuns) > 1 else float("nan")
    return out


def caminho_medio(g):
    n = g.vcount()
    if args.origens and n > args.origens:
        fontes = rng_global.choice(n, size=args.origens, replace=False).tolist()
    else:
        fontes = list(range(n))
    d = np.array(g.distances(source=fontes), dtype=float)
    d = d[np.isfinite(d) & (d > 0)]
    return float(d.mean()) if d.size else float("nan")


def leiden(g, pesos, semente=0):
    p = la.find_partition(g, la.RBConfigurationVertexPartition, weights=list(pesos),
                          resolution_parameter=args.gamma, seed=semente)
    return p.membership


# ---------------------------------------------------------------- mecanismos
def sem_videos(base, theta, rng):                        # BSPA
    fica = [v for v in base.vids if rng.random() >= theta]
    return {v: base.seq[v] for v in fica}


def sem_comentaristas(base, theta, rng):                 # BSPC
    fora = {a for a in base.col if rng.random() < theta}
    return {v: [a for a in l if a not in fora] for v, l in base.seq.items()}


def corte_novos(base, K, rng=None):                      # FCC-novos (o coletor)
    return {v: l[:K] for v, l in base.seq.items()}


def corte_aleatorio(base, K, rng):                       # FCC-aleatório (o artigo)
    out = {}
    for v, l in base.seq.items():
        out[v] = l if len(l) <= K else [l[i] for i in rng.choice(len(l), size=K, replace=False)]
    return out


def erro(q, q0, metrica):
    if any(isinstance(x, float) and math.isnan(x) for x in (q, q0)):
        return float("nan")
    if metrica == "r_U":
        return abs(q - q0)                                # o artigo não usa eps para r
    return abs(q - q0) / abs(q0) if q0 else float("nan")


def rodar_base(base, linhas):
    print(f"\n[{base.nome}] {len(base.vids):,} vídeos, {base.M:,} comentaristas, "
          f"{base.mu_coment:,.0f} comentários/vídeo em média", flush=True)
    nomes, B = base.matriz(base.seq)
    q0 = propriedades(B, nomes)
    ref = q0.pop("_part", None)
    if ref is not None:                                   # piso: duas sementes, dados completos
        Pu = sp.triu((B @ B.T).tocsr(), k=1).tocoo()
        g = ig.Graph(n=B.shape[0], edges=list(zip(Pu.row.tolist(), Pu.col.tolist())))
        gv = np.asarray(B.sum(axis=1)).ravel()
        outra = leiden(g, Pu.data / np.sqrt(gv[Pu.row] * gv[Pu.col]), semente=1)
        q0["ARI"] = ig.compare_communities([ref[v] for v in nomes], outra, method="ari")
        print(f"  ARI entre duas sementes do Leiden (piso de ruído): {q0['ARI']:.3f}")
    print("  " + "  ".join(f"{k} {q0[k]:.3g}" for k in ["z", "C", "r_U", "S_L", "l_L", "beta"]), flush=True)

    thetas = [float(t) for t in args.thetas.split(",") if t.strip()]
    maior_lista = max(len(l) for l in base.seq.values())
    cortes = [int(k) for k in args.cortes.split(",") if k.strip() and int(k) < maior_lista]
    planos = ([("BSPA", t, sem_videos, args.reps) for t in thetas]
              + [("BSPC", t, sem_comentaristas, args.reps) for t in thetas]
              + [("FCC-novos", k, corte_novos, 1) for k in cortes]
              + [("FCC-aleatorio", k, corte_aleatorio, args.reps) for k in cortes])
    for mec, nivel, f, reps in planos:
        for rep in range(reps):
            rng = np.random.default_rng([args.semente, rep, int(nivel * 1000) if nivel < 1 else int(nivel)])
            nomes, B = base.matriz(f(base, nivel, rng))
            q = propriedades(B, nomes, ref=ref)
            q.pop("_part", None)
            lin = {"base": base.nome, "mecanismo": mec, "nivel": nivel, "rep": rep,
                   "k_em_mu": round(nivel / base.mu_coment, 3) if mec.startswith("FCC") else ""}
            for m in ["N", "M", "mu", "nu", "r_B", "beta"] + METRICAS + (["ARI"] if "ARI" in q else []):
                lin[m] = q.get(m)
            for m in METRICAS:
                lin[f"eps_{m}"] = erro(q[m], q0[m], m)
            linhas.append(lin)
        ult = [l for l in linhas if l["mecanismo"] == mec and l["nivel"] == nivel and l["base"] == base.nome]
        print(f"  {mec:14s} {nivel:>6g}: " + "  ".join(
            f"{m} {np.nanmean([l[m] for l in ult]):.3g}" for m in METRICAS + (["ARI"] if "ARI" in ult[0] else [])),
            flush=True)
    return q0


def tolerancia(linhas, base, q0):
    """Tabelas 3 e 4: theta máximo / K mínimo com eps médio <= 10%, e a direção."""
    out = []
    for mec in ["BSPA", "BSPC", "FCC-novos", "FCC-aleatorio"]:
        ls = [l for l in linhas if l["base"] == base and l["mecanismo"] == mec]
        if not ls:
            continue
        niveis = sorted({l["nivel"] for l in ls}, reverse=mec.startswith("FCC"))   # do menos ao mais faltante
        for m in METRICAS:
            media = {n: np.nanmean([l[f"eps_{m}"] for l in ls if l["nivel"] == n]) for n in niveis}
            valor = {n: np.nanmean([l[m] for l in ls if l["nivel"] == n]) for n in niveis}
            limite = TOL if m != "r_U" else 0.05
            ok = None
            for n in niveis:
                if not (media[n] <= limite):
                    break
                ok = n
            dirs = [np.sign(valor[n] - q0[m]) for n in niveis if not math.isnan(valor[n]) and valor[n] != q0[m]]
            out.append({"base": base, "mecanismo": mec, "metrica": m,
                        "criterio": ("eps<=10%" if m != "r_U" else "|dr|<=0.05"),
                        "tolerado": ("theta max " if not mec.startswith("FCC") else "K min ") + ((
                            f"{ok:g}" if ok is not None else
                            ("< menor theta testado" if not mec.startswith("FCC") else "> maior K testado"))),
                        "direcao": {1: "sobe", -1: "desce"}.get(int(dirs[0]) if dirs else 0, "")})
    return out


# ---------------------------------------------------------------- gráficos
AZUL, LARANJA = "#257de0", "#f47230"                      # categóricas 1 e 2 (ordem fixa)
TEXTO, TEXTO2, GRADE = "#191919", "#666666", "#e6e6e6"


def grafico(linhas, base, q0, mecs, eixo_x, arq, titulo, marcar=None):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    ms = METRICAS + (["ARI"] if "ARI" in q0 else [])
    fig, eixos = plt.subplots(2, 3, figsize=(13, 7.5))
    for ax, m in zip(list(eixos.flat), ms):
        if m != "ARI":
            faixa = (q0[m] - 0.05, q0[m] + 0.05) if m == "r_U" else (q0[m] * (1 - TOL), q0[m] * (1 + TOL))
            ax.axhspan(*faixa, color="#eeeeee", lw=0, zorder=0)
            ax.axhline(q0[m], color=TEXTO2, lw=1, ls="--", zorder=1)
        else:
            ax.axhline(q0["ARI"], color=TEXTO2, lw=1, ls="--", zorder=1)
        for (mec, rotulo), cor in zip(mecs, (AZUL, LARANJA)):
            ls = [l for l in linhas if l["base"] == base and l["mecanismo"] == mec and l.get(m) is not None]
            if not ls:
                continue
            niveis = sorted({l["nivel"] for l in ls})
            ys = [np.nanmean([l[m] for l in ls if l["nivel"] == n]) for n in niveis]
            xs = ([0] + niveis) if eixo_x == "theta" else niveis
            ys = ([q0[m] if m != "ARI" else 1.0] + ys) if eixo_x == "theta" else ys
            ax.plot(xs, ys, color=cor, lw=2, marker="o", ms=5, label=rotulo, zorder=3)
        if eixo_x == "K":
            ax.set_xscale("log")
            if marcar:
                ax.axvline(marcar, color=TEXTO, lw=1, ls=":")
        ax.set_title(NOMES[m], fontsize=11, color=TEXTO, loc="left")
        ax.grid(True, color=GRADE, lw=0.6)
        for s in ("top", "right"):
            ax.spines[s].set_visible(False)
        ax.tick_params(colors=TEXTO2, labelsize=9)
        ax.set_xlabel("fração faltante θ" if eixo_x == "theta" else "K (comentários por vídeo)",
                      fontsize=9, color=TEXTO2)
    for ax in list(eixos.flat)[len(ms):]:
        ax.axis("off")
    h, l = list(eixos.flat)[0].get_legend_handles_labels()
    fig.legend(h, l, loc="upper right", frameon=False, fontsize=10)
    fig.suptitle(titulo, x=0.01, ha="left", fontsize=12, color=TEXTO)
    fig.text(0.01, 0.005, "tracejado = valor com todos os dados (q0); faixa cinza = erro tolerável (±10%; r_U: ±0,05)"
             + ("; pontilhado = K efetivo da coleta" if marcar else ""), fontsize=8.5, color=TEXTO2)
    fig.tight_layout(rect=(0, 0.02, 0.93, 0.95))
    fig.savefig(arq, dpi=130)
    plt.close(fig)


# ---------------------------------------------------------------- principal
def main():
    dias = dias_do_projeto()
    dia = None if args.todos else (args.dia or (dias[0] if dias else None))
    if dia is not None and dia not in dias:
        raise SystemExit(f"dia {dia!r} não está em estado.json (dias: {dias})")
    saida = os.path.join(caminhos.analise(args.projeto), "kossinets", "todos" if dia is None else f"dia{dia}")
    os.makedirs(saida, exist_ok=True)

    vids, tam = videos_e_tamanhos(dia)
    seq, completos = ler_cache(vids)
    print(f"{args.projeto} {'todos os dias' if dia is None else 'dia ' + dia}: {len(vids):,} vídeos nos CSVs, "
          f"{len(seq):,} com comentários no cache, {len(completos):,} coletados por inteiro")
    if len(seq) < 3:
        raise SystemExit("poucos vídeos com comentários para montar a rede")

    # cobertura real (comentários no cache / nº do YouTube)
    cob = []
    for v, l in seq.items():
        t = tam.get(v)
        cob.append({"video_id": v, "coletados": len(l), "no_youtube": t if t else "",
                    "cobertura": round(min(1.0, len(l) / t), 4) if t else "",
                    "completo": int(v in completos)})
    with open(os.path.join(saida, "cobertura.csv"), "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(cob[0]))
        w.writeheader()
        w.writerows(cob)
    com_t = [c for c in cob if c["no_youtube"] != ""]
    k_ef = None
    if com_t:
        tot_c = sum(c["coletados"] for c in com_t)
        tot_y = sum(max(c["no_youtube"], c["coletados"]) for c in com_t)
        mu_y = float(np.mean([max(c["no_youtube"], c["coletados"]) for c in com_t]))
        incompletos = [c["coletados"] for c in com_t if not c["completo"]]
        k_ef = int(np.median(incompletos)) if incompletos else None
        print(f"cobertura real ({len(com_t):,} vídeos com o nº do YouTube): {tot_c:,} de {tot_y:,} comentários "
              f"= {tot_c / tot_y:.1%} (faltam theta = {1 - tot_c / tot_y:.1%} dos laços vídeo-comentário)")
        if k_ef:
            print(f"  K efetivo (mediana dos coletados nos vídeos NÃO completos): {k_ef:,}; "
                  f"mu verdadeiro (média no YouTube): {mu_y:,.0f} -> corte real k = K/mu = {k_ef / mu_y:.2f}·mu "
                  f"(Tabela 4 do artigo, cond-mat: z tolera até 5,5·mu; C 8·mu; S_L 3,5·mu; l_L 6,5·mu)")

    bases = [Base("observado", seq)]
    if not args.sem_completos:
        so = {v: seq[v] for v in completos}
        if len(so) >= args.min_completos:
            bases.append(Base("completos", so))
        else:
            print(f"(base 'completos' pulada: {len(so)} vídeos < --min-completos {args.min_completos})")

    linhas, tab1, tol = [], [], []
    for b in bases:
        q0 = rodar_base(b, linhas)
        tab1.append({"rede": b.nome, **{k: q0[k] for k in ["N", "M", "mu", "nu", "r_B", "z", "V", "C",
                                                          "r_U", "N_C", "S_L", "l_L", "beta"]},
                     "ARI_piso": q0.get("ARI", "")})
        tol += tolerancia(linhas, b.nome, q0)
        grafico(linhas, b.nome, q0, [("BSPA", "BSPA: vídeos faltando"), ("BSPC", "BSPC: comentaristas faltando")],
                "theta", os.path.join(saida, f"perda_{b.nome}.png"),
                f"Kossinets (2006), perda aleatória: {args.projeto}, base {b.nome}")
        grafico(linhas, b.nome, q0, [("FCC-novos", "corte nos K mais novos (o coletor)"),
                                     ("FCC-aleatorio", "corte em K ao acaso (o artigo)")],
                "K", os.path.join(saida, f"corte_{b.nome}.png"),
                f"Kossinets (2006), corte por vídeo: {args.projeto}, base {b.nome}",
                marcar=k_ef if b.nome == "observado" else None)
        if b.nome == "observado":                        # o bipartido aleatório de mesmo tamanho (Tabela 1)
            nomes, B = b.matriz(b.seq)
            E, N, M = B.nnz, B.shape[0], b.M
            nulos = []
            for rep in range(min(args.reps, 3)):
                r = np.random.default_rng([args.semente, 99, rep])
                pares = np.unique(r.integers(0, N, E) * M + r.integers(0, M, E))
                Bn = sp.csr_matrix((np.ones(len(pares), dtype=np.float32), (pares // M, pares % M)), shape=(N, M))
                q = propriedades(Bn, nomes, calcular_ari=False)
                nulos.append(q)
            tab1.append({"rede": "aleatório (mesmo N, M, laços)",
                         **{k: float(np.nanmean([q[k] for q in nulos])) for k in
                            ["N", "M", "mu", "nu", "r_B", "z", "V", "C", "r_U", "N_C", "S_L", "l_L", "beta"]},
                         "ARI_piso": ""})

    for nome, dados in (("tabela1.csv", tab1), ("sensibilidade.csv", linhas), ("tolerancia.csv", tol)):
        campos = list(dict.fromkeys(k for d in dados for k in d))
        with open(os.path.join(saida, nome), "w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=campos)
            w.writeheader()
            w.writerows(dados)

    print("\nTabela 1 (propriedades):")
    for t in tab1:
        print("  " + f"{t['rede']:32s} " + "  ".join(
            f"{k} {t[k]:.3g}" for k in ["N", "mu", "nu", "z", "C", "r_U", "S_L", "l_L", "beta"]))
    print("\nTolerância (eps <= 10%; r_U: |dr| <= 0.05):")
    for t in tol:
        print(f"  {t['base']:10s} {t['mecanismo']:14s} {t['metrica']:4s} {t['tolerado']:28s} {t['direcao']}")
    print(f"\nsaída: {saida}")


if __name__ == "__main__":
    main()