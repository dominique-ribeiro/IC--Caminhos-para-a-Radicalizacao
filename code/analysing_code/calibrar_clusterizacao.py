# -*- coding: utf-8 -*-
"""
calibrar_clusterizacao.py: escolhe a clusterização do grafo de vídeos (e seus parâmetros)
pelo que importa numa rede que CRESCE: os clusters ficam os mesmos e do mesmo tamanho
quando entram vídeos novos?

O grafo: vídeos ligados pelo cosseno dos conjuntos de comentaristas,
    w(u,v) = |A(u) ∩ A(v)| / sqrt(|A(u)| |A(v)|),
com A(v) = os comentaristas dos primeiros --k comentários do vídeo (a estratégia de coleta
escolhida; 0 = todos), na coleta completa (data_pure/comentarios_completos).

As configurações testadas:
  modularidade  Leiden com modularidade, γ = 1, só com as arestas com w >= w_min e
                |A(u) ∩ A(v)| >= c_min                         (--wmins x --cmins)
  CPM           Leiden com o Constant Potts Model (Traag et al. 2011), resolução γ = a
                densidade mínima: um cluster precisa de cosseno médio >= ~γ entre seus
                vídeos. Livre do limite de resolução: a escala não depende do tamanho do
                grafo                                           (--cpm x --cpm-cmins)
  atual         o que as caminhadas usam hoje: modularidade com γ = (W/W0)^0,3 depois de
                300 vídeos (W = peso total; W0 = o peso com 300 vídeos)

O teste de crescimento: os vídeos entram na ORDEM EM QUE FORAM ACHADOS. Clusteriza os
primeiros 50%, 75% e 100% (--fracoes), cada um do zero, e compara.

As medidas (no grafo com 100% dos vídeos, salvo dito):
  ARIc_X        ARI entre a partição dos primeiros X% e a de 100%, SÓ nos vídeos que estão
                em cluster nas duas (média dos pares de sementes). 1 = entrar vídeo novo
                não mexe nos clusters dos antigos. A MEDIDA PRINCIPAL. Os vídeos soltos
                ficam fora: eles "concordam" de graça e inflavam o ARI de quem deixava quase
                tudo solto (ARI_cresc_X, o ARI com todos os vídeos, fica no CSV).
  mantidos_X    dos pares de vídeos juntos com X%, a fração que segue junta com 100%
                (1 = nenhum cluster antigo se quebrou)
  fundidos_X    dos pares juntos com 100% (entre os vídeos antigos), a fração que estava
                separada com X% (0 = nenhum cluster antigo se fundiu: o limite de resolução)
  piso          o ARIc entre sementes do Leiden no grafo todo: o ruído do próprio Leiden.
                ARIc_X não passa disso (mantidos_sementes: o mesmo para os pares)
  em_util       fração dos vídeos em clusters com >= --tam-util vídeos (as direções que
                valem seguir; n_util: quantos clusters assim; em_10/n_10: com >= 10)
  tam_X         tamanho mediano dos clusters com X% dos vídeos. razao_tam = tam_100 /
                tam_50: 1 = os clusters ficam do mesmo tamanho; 2 = dobraram junto com o
                grafo. DESCRITIVA, não é nota: se os vídeos novos caem nos mesmos temas, é
                normal crescer; o sinal ruim (clusters antigos se fundindo, o limite de
                resolução) aparece no ARI_cresc e no "maior"
  n_clusters    clusters com pelo menos --min-tam vídeos
  maior         fração dos vídeos no maior cluster
  sem_cluster   fração dos vídeos fora de qualquer cluster (sem aresta, ou sozinhos):
                nas caminhadas, recomendações que não caem em direção nenhuma
  arestas, peso fração das ligações (e do peso de cosseno) que o limiar deixa

Saída: data_analysed/analyse-<projeto>/calibracao/
  resultados.csv           uma linha por configuração
  estabilidade_x_cobertura.png  ARIc_50 x em_util, um ponto por configuração (em cima à
                           direita = melhor), cor pela família
  medidas.png              cada medida x γ do CPM, uma linha por c_min; as referências
                           (modularidade e o atual) em pontilhado
  No terminal: a tabela e as configurações eficientes (nenhuma outra é mais estável COM
  a mesma cobertura útil ou maior).

Uso (da pasta code/):
  python3 analysing_code/calibrar_clusterizacao.py --primeiros 1000 --k 3000
  python3 analysing_code/calibrar_clusterizacao.py --primeiros 1000 --k 3000 \
      --wmins 0,0.02,0.05 --cmins 1,2,3      (a varredura da modularidade com limiar)
"""

import os, sys; sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # code/
import caminhos  # noqa: E402,F401  (pastas do código no import; os dados em data_pure/)
import argparse
import csv
import gzip
import json
import time
from collections import Counter
from statistics import median

import numpy as np
import scipy.sparse as sp
import igraph as ig
import leidenalg as la

ap = argparse.ArgumentParser(description="Calibra a clusterização do grafo de vídeos num grafo que cresce.")
ap.add_argument("--projeto", default="clusters")
ap.add_argument("--primeiros", type=int, default=1000,
                help="a lista que coletar_tudo.py --primeiros N gravou (na ordem de descoberta)")
ap.add_argument("--k", type=int, default=3000, help="comentários lidos por vídeo (a estratégia fixo K); 0 = todos")
ap.add_argument("--wmins", default="0", help="w_min da modularidade (referência; a 1ª rodada descartou o limiar)")
ap.add_argument("--cmins", default="1", help="c_min (comentaristas em comum) da modularidade")
ap.add_argument("--cpm", default="0,0.000001,0.000002,0.000005,0.00001,0.00002,0.00003,0.00005,"
                                 "0.000075,0.0001,0.0002,0.0005,0.002",
                help="valores de γ do CPM (0 = cada componente conexo vira um cluster; 0.002 = o de hoje)")
ap.add_argument("--cpm-cmins", default="1,2,3", help="c_min usados com o CPM")
ap.add_argument("--saida", default="calibracao",
                help="subpasta de data_analysed/<projeto>/ (para não sobrescrever uma calibração anterior)")
ap.add_argument("--max-clusters", type=int, default=0,
                help="na lista de eficientes, só configurações com até este nº de clusters >= --tam-util (0 = sem limite)")
ap.add_argument("--tam-util", type=int, default=5,
                help="tamanho mínimo de um cluster ÚTIL (uma direção que vale seguir)")
ap.add_argument("--sem-atual", action="store_true", help="sem a configuração de hoje (γ crescente)")
ap.add_argument("--fracoes", default="0.5,0.75", help="frações dos vídeos (na ordem de descoberta) comparadas com 100%%")
ap.add_argument("--sementes", type=int, default=5, help="sementes do Leiden por grafo")
ap.add_argument("--min-tam", type=int, default=2, help="menor cluster que conta como cluster")
ap.add_argument("--max-maior", type=float, default=0.5,
                help="na lista de eficientes, só configurações cujo maior cluster tem até esta fração dos vídeos")
args = ap.parse_args()

PASTA = "comentarios_completos"
SAIDA = os.path.join(caminhos.analise(args.projeto), args.saida)
FRACOES = sorted(float(x) for x in args.fracoes.split(",") if x.strip())


# ---------------------------------------------------------------- dados
def autores_completo(vid):
    try:
        with gzip.open(os.path.join(PASTA, f"{vid}.json.gz"), "rt", encoding="utf-8") as f:
            d = json.load(f)
    except (OSError, ValueError):
        return None
    if not d.get("completo") or d.get("ordem", "new") != "new":
        return None
    cs = sorted(d.get("comentarios", []), key=lambda c: c.get("pos", 0))
    return [c["autor"] for c in cs if c.get("autor")]


def autores_parcial(vid):
    """O que coletar_tudo.py já salvou de um vídeo pela metade (só o confirmado pelo estado)."""
    base = os.path.join(PASTA, "_parcial", vid)
    try:
        with open(base + ".estado.json", encoding="utf-8") as f:
            est = json.load(f)
        with open(base + ".jsonl", "rb") as f:
            bruto = f.read(int(est.get("bytes", 0)))
    except (OSError, ValueError):
        return None
    if est.get("ordem", "new") != "new":
        return None
    out, vistos = [], set()
    for l in bruto.decode("utf-8", errors="ignore").splitlines():
        try:
            c = json.loads(l)
        except ValueError:
            continue
        y = c.get("_yid")
        if y is not None:
            if y in vistos:
                continue
            vistos.add(y)
        if c.get("autor"):
            out.append(c["autor"])
    return out


def carregar():
    arq = os.path.join(PASTA, f"_primeiros_{args.primeiros}.txt")
    if not os.path.isfile(arq):
        raise SystemExit(f"não achei {os.path.abspath(arq)} (rode coletar_tudo.py --primeiros {args.primeiros})")
    with open(arq, encoding="utf-8") as f:
        lista = [l.strip() for l in f if l.strip()]          # já na ordem de descoberta
    vids, conjuntos, fora = [], [], []
    for v in lista:
        a = autores_completo(v)
        if a is None:
            p = autores_parcial(v)
            # pela metade: serve se já tem os K primeiros (o que a estratégia leria)
            a = p if (p and args.k and len(p) >= args.k) else None
            if a is not None:
                print(f"  + {v}: pela metade, mas já tem os {args.k:,} primeiros comentários: entra")
        if a is None:
            fora.append(v)
            continue
        if args.k:
            a = a[:args.k]
        if a:
            vids.append(v)
            conjuntos.append(set(a))
    return vids, conjuntos, fora


def pares(conjuntos):
    """Todos os pares de vídeos com algum comentarista em comum: (u, v, em comum, cosseno)."""
    idx = {}
    lin, col = [], []
    for i, s in enumerate(conjuntos):
        for a in s:
            lin.append(i)
            col.append(idx.setdefault(a, len(idx)))
    B = sp.csr_matrix((np.ones(len(lin)), (lin, col)), shape=(len(conjuntos), len(idx)))
    tam = np.array([len(s) for s in conjuntos], dtype=float)
    P = sp.triu(B @ B.T, k=1).tocoo()
    c = P.data.astype(int)
    w = P.data / np.sqrt(tam[P.row] * tam[P.col])
    return P.row, P.col, c, w


# ---------------------------------------------------------------- clusterização
def particionar(N, u, v, w, tipo, gamma, semente):
    g = ig.Graph(n=N, edges=list(zip(u.tolist(), v.tolist())))
    cls = la.CPMVertexPartition if tipo == "cpm" else la.RBConfigurationVertexPartition
    if g.ecount() == 0:
        return list(range(N))
    return la.find_partition(g, cls, weights=w.tolist(), resolution_parameter=gamma, seed=semente).membership


def rotulos(memb):
    """Clusters menores que --min-tam viram 'sem cluster' (cada vídeo com rótulo próprio).
    Devolve (rótulos, se cada vídeo está num cluster, tamanhos dos clusters)."""
    cont = Counter(memb)
    prox = max(memb) + 1 if memb else 0
    lab, dentro = [], []
    for m in memb:
        if cont[m] >= args.min_tam:
            lab.append(m)
            dentro.append(True)
        else:
            lab.append(prox)
            dentro.append(False)
            prox += 1
    return lab, dentro, [n for n in cont.values() if n >= args.min_tam]


def _canonica(p):
    m = {}
    return [m.setdefault(x, len(m)) for x in p]


def ari(p, q):
    """ARI; quando uma das partições é trivial o ARI não é definido: 1 se iguais, 0 se não."""
    if len(p) < 2:
        return float("nan")
    r = ig.compare_communities(p, q, method="ari")
    if r != r:
        return 1.0 if _canonica(p) == _canonica(q) else 0.0
    return r


def _pares_juntos(cont):
    return sum(c * (c - 1) // 2 for c in cont.values())


def estabilidade(a, b):
    """a, b: (rótulos, dentro) de duas partições; b pode ter mais vídeos (os primeiros são os
    de a). Só os vídeos em cluster NAS DUAS contam (os soltos concordam de graça). Devolve
    ARI nesses vídeos; 'mantidos' = dos pares juntos em a, quantos seguem juntos em b (sem
    quebra); 'fundidos' = dos pares juntos em b, quantos estavam separados em a (fusão)."""
    la_, da = a
    lb, db = b
    idx = [i for i in range(len(la_)) if da[i] and db[i]]
    if len(idx) < 2:
        return float("nan"), float("nan"), float("nan")
    xa = [la_[i] for i in idx]
    xb = [lb[i] for i in idx]
    pa, pb = _pares_juntos(Counter(xa)), _pares_juntos(Counter(xb))
    pab = _pares_juntos(Counter(zip(xa, xb)))
    return (ari(xa, xb), pab / pa if pa else float("nan"), 1 - pab / pb if pb else float("nan"))


def _media(v):
    v = [x for x in v if x == x]
    return float(np.mean(v)) if v else float("nan")


def avaliar(cfg, N, U, V, C, W, gamma_de):
    """gamma_de(n_videos, peso_total) -> γ (a 'atual' muda γ com o tamanho)."""
    sel = (W >= cfg["wmin"]) & (C >= cfg["cmin"])
    u, v, w = U[sel], V[sel], W[sel]
    res = {"familia": cfg["familia"], "config": cfg["rotulo"], "param": cfg["param"],
           "wmin": cfg["wmin"], "cmin": cfg["cmin"],
           "arestas": float(sel.mean()) if len(sel) else 0.0,
           "peso": float(w.sum() / max(W.sum(), 1e-12))}
    parts = {}                                    # fração -> [(rótulos, dentro), um por semente]
    for f in FRACOES + [1.0]:
        n = N if f == 1.0 else max(2, int(round(f * N)))
        m = (u < n) & (v < n)                    # os primeiros n vídeos achados
        gm = gamma_de(n, float(w[m].sum()))
        ps, tams = [], []
        for s in range(args.sementes):
            lab, dentro, t = rotulos(particionar(n, u[m], v[m], w[m], cfg["tipo"], gm, s))
            ps.append((lab, dentro))
            tams.append(t)
        parts[f] = ps
        t0 = tams[0]
        chave = f"{int(round(f * 100))}"
        res[f"tam_{chave}"] = float(median(t0)) if t0 else 0.0
        res[f"gamma_{chave}"] = round(gm, 4)
        if f == 1.0:
            res["n_clusters"] = len(t0)
            res["maior"] = max(t0) / N if t0 else 0.0
            res["sem_cluster"] = 1 - sum(t0) / N
            res["em_util"] = sum(x for x in t0 if x >= args.tam_util) / N
            res["n_util"] = sum(1 for x in t0 if x >= args.tam_util)
            res["em_10"] = sum(x for x in t0 if x >= 10) / N
            res["n_10"] = sum(1 for x in t0 if x >= 10)
    ps = parts[1.0]
    pares_s = [(ps[i], ps[j]) for i in range(len(ps)) for j in range(i + 1, len(ps))]
    e = [estabilidade(a, b) for a, b in pares_s]
    res["ARI_sementes"] = _media([ari(a[0], b[0]) for a, b in pares_s]) if pares_s else 1.0
    res["piso"] = _media([x[0] for x in e]) if e else 1.0                # ARI nos em cluster
    res["mantidos_sementes"] = _media([x[1] for x in e]) if e else 1.0
    for f in FRACOES:
        c = int(round(f * 100))
        n = len(parts[f][0][0])
        cortadas = [(lab[:n], d[:n]) for lab, d in ps]
        res[f"ARI_cresc_{c}"] = _media([ari(a[0], b[0]) for a in parts[f] for b in cortadas])
        e = [estabilidade(a, b) for a in parts[f] for b in cortadas]
        res[f"ARIc_{c}"] = _media([x[0] for x in e])
        res[f"mantidos_{c}"] = _media([x[1] for x in e])
        res[f"fundidos_{c}"] = _media([x[2] for x in e])
    menor = f"tam_{int(round(FRACOES[0] * 100))}"
    res["razao_tam"] = res["tam_100"] / res[menor] if res[menor] else float("nan")
    return res


def configuracoes():
    out = []
    for c in (int(x) for x in args.cmins.split(",") if x.strip()):
        for wm in (float(x) for x in args.wmins.split(",") if x.strip()):
            out.append({"familia": f"modularidade γ=1, c_min={c}", "tipo": "mod", "gamma": 1.0, "wmin": wm,
                        "cmin": c, "param": wm, "rotulo": f"mod w>={wm:g} c>={c}"})
    for c in (int(x) for x in args.cpm_cmins.split(",") if x.strip()):
        for g in (float(x) for x in args.cpm.split(",") if x.strip()):
            out.append({"familia": f"CPM, c_min={c}", "tipo": "cpm", "gamma": g, "wmin": 0.0, "cmin": c,
                        "param": g, "rotulo": f"CPM γ={g:g} c>={c}"})
    if not args.sem_atual:
        out.append({"familia": "atual (γ crescente)", "tipo": "mod", "gamma": None, "wmin": 0.0, "cmin": 1,
                    "param": 0.0, "rotulo": "atual γ=(W/W0)^0,3"})
    return out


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
    fams = list(dict.fromkeys(l["familia"] for l in linhas))
    cor = {f: CORES[i % len(CORES)] for i, f in enumerate(fams)}
    c = int(round(FRACOES[0] * 100))
    est = f"ARIc_{c}"

    fig, ax = plt.subplots(figsize=(10, 6.5), dpi=150)
    for f in fams:
        ls = sorted((l for l in linhas if l["familia"] == f), key=lambda l: l["param"])
        xs, ys = [l["em_util"] for l in ls], [l[est] for l in ls]
        if f.startswith("CPM"):
            ax.plot(xs, ys, "-", color=cor[f], lw=1.2, alpha=0.6, zorder=2)
        ax.scatter(xs, ys, s=[25 + 300 * l["maior"] for l in ls], color=cor[f], alpha=0.9,
                   edgecolor="white", lw=0.8, label=f, zorder=3)
        for l in ls:
            ax.annotate(f"{l['param']:g}" if f.startswith("CPM") else ("atual" if "atual" in f else "mod"),
                        (l["em_util"], l[est]), xytext=(4, 3), textcoords="offset points", fontsize=6.5, color=cor[f])
    ax.set_xlabel(f"cobertura: fração dos vídeos em clusters com >= {args.tam_util} vídeos", fontsize=9, color=TEXTO2)
    ax.set_ylabel(f"ARI primeiros {c}% x 100%, só vídeos em cluster (estabilidade ao crescer)",
                  fontsize=9, color=TEXTO2)
    ax.set_title("Estabilidade ao crescer x cobertura útil (tamanho do ponto = maior cluster)\n"
                 "em cima à direita = melhor; rótulo = γ do CPM", fontsize=10, loc="left", color=TEXTO)
    estilo(ax)
    ax.legend(frameon=False, fontsize=8)
    fig.tight_layout()
    fig.savefig(os.path.join(SAIDA, "estabilidade_x_cobertura.png"))
    plt.close(fig)

    medidas = [(est, f"ARI {c}% x 100% (só em cluster)", "piso"),
               (f"mantidos_{c}", "pares juntos que seguem juntos (sem quebra)", "mantidos_sementes"),
               (f"fundidos_{c}", "pares juntos que eram separados (fusão)", None),
               ("em_util", f"vídeos em clusters >= {args.tam_util}", None),
               ("n_util", f"nº de clusters >= {args.tam_util}", None),
               ("maior", "maior cluster (fração dos vídeos)", None)]
    cpms = [f for f in fams if f.startswith("CPM")]
    refs = [f for f in fams if not f.startswith("CPM")]
    fig, eixos = plt.subplots(2, 3, figsize=(15, 8.5), dpi=130)
    for ax, (k, nome, piso) in zip(eixos.flat, medidas):
        for f in cpms:
            ls = sorted((l for l in linhas if l["familia"] == f), key=lambda l: l["param"])
            xs = [l["param"] for l in ls]
            ax.plot(xs, [l[k] for l in ls], "-o", color=cor[f], ms=4, lw=1.8, label=f)
            if piso:
                ax.plot(xs, [l[piso] for l in ls], "--", color=cor[f], lw=1, alpha=0.7)
        for f in refs:
            l = [x for x in linhas if x["familia"] == f][0]
            if l[k] == l[k]:
                ax.axhline(l[k], color=cor[f], ls=":", lw=1.3, label=f)
        positivos = [l["param"] for l in linhas if l["familia"].startswith("CPM") and l["param"] > 0]
        ax.set_xscale("symlog", linthresh=min(positivos) if positivos else 1e-6)   # o γ = 0 também aparece
        ax.set_xlabel("γ do CPM (log; o 1º ponto pode ser γ = 0)", fontsize=8, color=TEXTO2)
        todos = [l["param"] for l in linhas if l["familia"].startswith("CPM")]
        if todos:
            ax.set_xlim(min(todos), max(todos) * 1.3)
        ax.set_title(nome + ("\n(tracejado: o mesmo entre sementes = piso)" if piso else ""),
                     fontsize=9, loc="left", color=TEXTO)
        estilo(ax)
    h, lab = eixos.flat[0].get_legend_handles_labels()
    fig.legend(h, lab, loc="lower center", ncol=len(lab), frameon=False, fontsize=8)
    fig.tight_layout(rect=(0, 0.05, 1, 1))
    fig.savefig(os.path.join(SAIDA, "medidas.png"))
    plt.close(fig)


# ---------------------------------------------------------------- principal
def main():
    os.makedirs(SAIDA, exist_ok=True)
    vids, conjuntos, fora = carregar()
    N = len(vids)
    if N < 10:
        raise SystemExit("poucos vídeos com coleta completa")
    t0 = time.time()
    U, V, C, W = pares(conjuntos)
    print(f"{N:,} vídeos (K = {args.k or 'todos'}), {len(W):,} pares com algum comentarista em comum "
          f"({len(W) / (N * (N - 1) / 2):.0%} dos pares); {len(fora):,} da lista fora (sem coleta completa) "
          f"[{time.time() - t0:.0f} s]")
    q = np.percentile(W, [50, 90, 99]) if len(W) else [0, 0, 0]
    print(f"  pares por nº em comum: 1 = {np.mean(C == 1):.0%}, 2 = {np.mean(C == 2):.0%}, "
          f">=3 = {np.mean(C >= 3):.0%};  cosseno: mediana {q[0]:.4f}, p90 {q[1]:.4f}, p99 {q[2]:.4f}")

    m300 = (U < min(300, N)) & (V < min(300, N))
    W0 = float(W[m300].sum()) or 1.0

    c = int(round(FRACOES[0] * 100))
    print(f"\n{'config':>22s} {'clust':>5s} {f'>={args.tam_util}':>5s} {'em >=' + str(args.tam_util):>7s} "
          f"{'sem cl.':>7s} {'maior':>6s} | {f'ARI {c}%':>7s} {'piso':>5s} {'mant.':>6s} {'fund.':>6s}")
    linhas = []
    for cfg in configuracoes():
        t0 = time.time()
        if cfg["gamma"] is None:
            gamma_de = lambda n, peso: 1.0 if n <= 300 else max(1.0, (peso / W0) ** 0.3)  # noqa: E731
        else:
            gamma_de = (lambda g: (lambda n, peso: g))(cfg["gamma"])
        r = avaliar(cfg, N, U, V, C, W, gamma_de)
        linhas.append(r)
        print(f"{r['config']:>22s} {r['n_clusters']:5d} {r['n_util']:5d} {r['em_util']:7.1%} {r['sem_cluster']:7.1%} "
              f"{r['maior']:6.1%} | {r[f'ARIc_{c}']:7.2f} {r['piso']:5.2f} {r[f'mantidos_{c}']:6.2f} "
              f"{r[f'fundidos_{c}']:6.2f}  [{time.time() - t0:.0f} s]", flush=True)

    campos = list(dict.fromkeys(k for l in linhas for k in l))
    with open(os.path.join(SAIDA, "resultados.csv"), "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=campos)
        w.writeheader()
        w.writerows(linhas)
    graficos(linhas)

    est = f"ARIc_{c}"
    ok = [l for l in linhas if l["maior"] <= args.max_maior and l["n_util"] >= 2 and l[est] == l[est]
          and (not args.max_clusters or l["n_util"] <= args.max_clusters)]
    efic = [l for l in ok if not any(o is not l and o["em_util"] >= l["em_util"] and o[est] > l[est] for o in ok)]
    print(f"\nconfigurações eficientes (maior cluster <= {args.max_maior:.0%}"
          + (f", até {args.max_clusters} clusters >= {args.tam_util}" if args.max_clusters else "")
          + "; nenhuma outra é mais estável ao "
          f"crescer COM a mesma cobertura útil ou maior):")
    for l in sorted(efic, key=lambda l: -l["em_util"]):
        print(f"  {l['config']:>22s}: {l['em_util']:.0%} dos vídeos em {l['n_util']} clusters >= {args.tam_util}; "
              f"ARI crescer {l[est]:.2f} (piso {l['piso']:.2f}); pares mantidos {l[f'mantidos_{c}']:.2f}, "
              f"fundidos {l[f'fundidos_{c}']:.2f}; maior {l['maior']:.1%}")
    print(f"\nsaída: {SAIDA}")


if __name__ == "__main__":
    main()