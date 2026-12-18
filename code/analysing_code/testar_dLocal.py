# -*- coding: utf-8 -*-
"""
testar_dlocal.py: com a clusterização calibrada (CPM, γ = dinamico.GAMMA, K comentários
por vídeo), compara QUATRO jeitos de reagrupar um grafo que cresce round a round:

  do_zero     Leiden do zero a cada round (semente fixa)
  quente      Leiden partindo dos clusters do round anterior, TODOS os vídeos livres para
              mudar (vídeo novo começa sozinho)
  atual       o que dinamico.py faz: o quente, trocado pelo do zero se o do zero for
              LIMIAR_REFAZER (1%) melhor
  dlocal      Görke et al. 2013 (dLocal@N_1): parte dos clusters anteriores, mas só os
              vídeos novos e os VIZINHOS deles podem mudar; o resto fica preso
              (leidenalg: is_membership_fixed)

Os vídeos entram na ordem de descoberta (data_pure/comentarios_completos/_primeiros_N.txt,
de coletar_tudo.py): --inicial na rede inicial, depois --lote por round (~ os candidatos
de um round da caminhada).

Medidas por round (média no fim):
  suavidade   ARI entre a partição do round e a anterior, nos vídeos que já existiam e
              estão em cluster nas duas. 1 = os vídeos antigos não mudam de cluster
  qualidade   qualidade CPM / a do do_zero no mesmo grafo (1 = tão bom quanto do zero)
  eventos     o rastreamento de verdade (dinamico.rastrear, θ = dinamico.THETA) entre os
              clusters do round e os anteriores: splits, merges, births e comunidades sem
              casar por round. Menos eventos = menos direções criadas/fechadas à toa
  segundos    tempo do reagrupamento
No fim: ARI entre a partição final de cada um e a do do_zero, clusters e cobertura
(vídeos em clusters com >= 5).

Uso (de code/):
    python3 analysing_code/testar_dlocal.py --primeiros 1000 --k 1500
    python3 analysing_code/testar_dlocal.py --primeiros 1000 --k 1500 --lote 30 --inicial 200
"""

import os, sys; sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # code/
import caminhos  # noqa: E402,F401  (pastas do código no import; os dados em data_pure/)
import argparse
import csv
import gzip
import json
import time
from collections import Counter

import igraph as ig
import leidenalg as la
import numpy as np
import scipy.sparse as sp

import dinamico as D

ap = argparse.ArgumentParser()
ap.add_argument("--projeto", default="dynamic")
ap.add_argument("--primeiros", type=int, default=1000)
ap.add_argument("--k", type=int, default=1500, help="comentários lidos por vídeo")
ap.add_argument("--gamma", type=float, default=D.GAMMA)
ap.add_argument("--inicial", type=int, default=100, help="vídeos da rede inicial")
ap.add_argument("--lote", type=int, default=60, help="vídeos novos por round")
ap.add_argument("--tam-util", type=int, default=5)
args = ap.parse_args()

PASTA = "comentarios_completos"
SAIDA = os.path.join(caminhos.analise(args.projeto), "teste_dlocal")
METODOS = ("do_zero", "quente", "atual", "dlocal")


# ---------------------------------------------------------------- dados (como calibrar_clusterizacao.py)
def autores(vid):
    try:
        with gzip.open(os.path.join(PASTA, f"{vid}.json.gz"), "rt", encoding="utf-8") as f:
            d = json.load(f)
        if d.get("completo") and d.get("ordem", "new") == "new":
            cs = sorted(d.get("comentarios", []), key=lambda c: c.get("pos", 0))
            return [c["autor"] for c in cs if c.get("autor")]
    except (OSError, ValueError):
        pass
    base = os.path.join(PASTA, "_parcial", vid)       # pela metade: serve se já tem os K primeiros
    try:
        with open(base + ".estado.json", encoding="utf-8") as f:
            est = json.load(f)
        with open(base + ".jsonl", "rb") as f:
            bruto = f.read(int(est.get("bytes", 0)))
    except (OSError, ValueError):
        return None
    out, vistos = [], set()
    for l in bruto.decode("utf-8", errors="ignore").splitlines():
        try:
            c = json.loads(l)
        except ValueError:
            continue
        y = c.get("_yid")
        if y is not None and y in vistos:
            continue
        vistos.add(y)
        if c.get("autor"):
            out.append(c["autor"])
    return out if len(out) >= args.k else None


def carregar():
    arq = os.path.join(PASTA, f"_primeiros_{args.primeiros}.txt")
    if not os.path.isfile(arq):
        raise SystemExit(f"não achei {os.path.abspath(arq)} (rode coletar_tudo.py --primeiros {args.primeiros})")
    vids, conj = [], []
    for v in (l.strip() for l in open(arq, encoding="utf-8")):
        a = autores(v) if v else None
        if a:
            vids.append(v)
            conj.append(set(a[:args.k]))
    return vids, conj


def pares(conj):
    idx, lin, col = {}, [], []
    for i, s in enumerate(conj):
        for a in s:
            lin.append(i)
            col.append(idx.setdefault(a, len(idx)))
    B = sp.csr_matrix((np.ones(len(lin)), (lin, col)), shape=(len(conj), len(idx)))
    tam = np.array([len(s) for s in conj], dtype=float)
    P = sp.triu(B @ B.T, k=1).tocoo()
    return P.row, P.col, P.data / np.sqrt(tam[P.row] * tam[P.col])


# ---------------------------------------------------------------- reagrupar
def grafo(n, U, V, W):
    m = (U < n) & (V < n)
    g = ig.Graph(n=n, edges=list(zip(U[m].tolist(), V[m].tolist())))
    g.es["weight"] = W[m].tolist()
    return g


def leiden(g, inicial=None, fixos=None):
    p = la.CPMVertexPartition(g, weights="weight", resolution_parameter=args.gamma, initial_membership=inicial)
    o = la.Optimiser()
    o.set_rng_seed(D.SEMENTE_LEIDEN)
    o.optimise_partition(p, n_iterations=-1, is_membership_fixed=fixos)
    return p.membership, p.quality()


def inicial_de(ant, n):
    """Os clusters anteriores; cada vídeo novo num cluster só dele."""
    prox = (max(ant) + 1) if ant else 0
    return list(ant) + list(range(prox, prox + n - len(ant)))


def reagrupar(metodo, g, ant):
    n = g.vcount()
    if metodo == "do_zero" or ant is None:
        return leiden(g)
    ini = inicial_de(ant, n)
    if metodo == "quente":
        return leiden(g, ini)
    if metodo == "atual":
        mq, qq = leiden(g, ini)
        mz, qz = leiden(g)
        return (mz, qz) if qz > qq * (1 + D.LIMIAR_REFAZER) + 1e-12 else (mq, qq)
    livres = set(range(len(ant), n))                 # dLocal@N_1: os novos e os vizinhos deles
    for v in list(livres):
        livres.update(g.neighbors(v))
    return leiden(g, ini, [i not in livres for i in range(n)])


# ---------------------------------------------------------------- medidas
def clusters(memb):
    cont = Counter(memb)
    out = {}
    for i, m in enumerate(memb):
        if cont[m] >= D.TAM_MIN:
            out.setdefault(m, set()).add(i)
    return out


def suavidade(ant, novo):
    """ARI nos vídeos antigos que estão em cluster nas duas partições."""
    ca, cn = Counter(ant), Counter(novo[:len(ant)])
    idx = [i for i in range(len(ant)) if ca[ant[i]] >= D.TAM_MIN and cn[novo[i]] >= D.TAM_MIN]
    if len(idx) < 2:
        return float("nan")
    return ig.compare_communities([ant[i] for i in idx], [novo[i] for i in idx], method="ari")


def eventos(ant, novo):
    """O rastreamento de verdade: os clusters anteriores como comunidades."""
    fr = {str(k): s for k, s in clusters(ant).items()}
    plano = D.rastrear(fr, {r: (0, int(r)) for r in fr}, clusters(novo), set(range(len(ant))), theta=D.THETA)
    return {"split": sum(1 for ks in plano["n"].values() if len(ks) >= 2),
            "merge": sum(1 for rs in plano["m"].values() if len(rs) >= 2),
            "birth": len(plano["nascem"]), "sem_casar": len(plano["sem_casar"])}


def media(v):
    v = [x for x in v if x == x]
    return float(np.mean(v)) if v else float("nan")


def main():
    os.makedirs(SAIDA, exist_ok=True)
    vids, conj = carregar()
    N = len(vids)
    U, V, W = pares(conj)
    passos = list(range(min(args.inicial, N), N, args.lote)) + [N]
    print(f"{N:,} vídeos (K = {args.k}), CPM γ {args.gamma:g}; rede inicial {passos[0]}, "
          f"{len(passos) - 1} rounds de {args.lote} vídeos", flush=True)
    part = {m: None for m in METODOS}
    por_round = []
    for t, n in enumerate(passos):
        g = grafo(n, U, V, W)
        res = {}
        for m in METODOS:
            t0 = time.time()
            memb, q = reagrupar(m, g, part[m])
            res[m] = (memb, q, time.time() - t0)
        qz = res["do_zero"][1]
        for m in METODOS:
            memb, q, seg = res[m]
            linha = {"round": t, "videos": n, "metodo": m, "segundos": round(seg, 3),
                     "qualidade_rel": q / qz if qz else float("nan"), "clusters": len(clusters(memb))}
            if part[m] is not None:
                linha["suavidade"] = suavidade(part[m], memb)
                linha.update(eventos(part[m], memb))
            por_round.append(linha)
            part[m] = memb
        if t % 5 == 0 or n == N:
            print(f"  round {t}: {n} vídeos  " + "  ".join(
                f"{m} {len(clusters(res[m][0]))} cl" for m in METODOS), flush=True)

    with open(os.path.join(SAIDA, "por_round.csv"), "w", newline="", encoding="utf-8") as f:
        campos = list(dict.fromkeys(k for l in por_round for k in l))
        w = csv.DictWriter(f, fieldnames=campos)
        w.writeheader()
        w.writerows(por_round)

    print(f"\n{'método':>8s} {'suavid.':>8s} {'qualid.':>8s} {'splits':>7s} {'merges':>7s} {'births':>7s} "
          f"{'s/casar':>7s} {'seg':>6s} | {'ARI fim':>7s} {'clust':>5s} {'em>=' + str(args.tam_util):>6s}")
    fim = []
    for m in METODOS:
        ls = [l for l in por_round if l["metodo"] == m and "suavidade" in l]
        memb = part[m]
        cl = clusters(memb)
        util = sum(len(s) for s in cl.values() if len(s) >= args.tam_util) / N
        a = ig.compare_communities(memb, part["do_zero"], method="ari")
        r = {"metodo": m, **{c: media([l[c] for l in ls]) for c in
                             ("suavidade", "qualidade_rel", "split", "merge", "birth", "sem_casar", "segundos")},
             "ari_final_vs_do_zero": a, "clusters_fim": len(cl), "cobertura_util": util}
        fim.append(r)
        print(f"{m:>8s} {r['suavidade']:8.3f} {r['qualidade_rel']:8.3f} {r['split']:7.2f} {r['merge']:7.2f} "
              f"{r['birth']:7.2f} {r['sem_casar']:7.2f} {r['segundos']:6.2f} | {a:7.2f} {len(cl):5d} {util:6.1%}")
    with open(os.path.join(SAIDA, "resumo.csv"), "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(fim[0]))
        w.writeheader()
        w.writerows(fim)
    print("\n(suavidade, splits, merges...: média por round; qualidade: em relação ao do zero no mesmo grafo)")
    print(f"saída: {SAIDA}")


if __name__ == "__main__":
    main()