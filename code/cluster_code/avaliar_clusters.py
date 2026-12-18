# -*- coding: utf-8 -*-
"""
avaliar_clusters.py: os clusters do fim de uma simulação (simular.py) são bons? Quatro
olhares, por cluster e no geral, para cada pasta de simulação (ex.: as três de
comparar_e.py):

1) ESTRUTURA (só o grafo de comentaristas)
   fração interna    de cada vídeo, quanto do peso das ligações dele fica no próprio cluster
   condutância       peso que sai do cluster / volume dele (menor = mais separado)
   silhueta          pelas ligações: o vídeo é mais ligado ao próprio cluster que ao cluster
                     vizinho mais ligado? (de -1 a 1; negativo = no cluster errado)
   modularidade      Q com gamma = 1, a mesma régua para simulações com gamma diferentes
2) ROBUSTEZ
   bootstrap         --reps vezes: tira 20% dos comentaristas, reagrupa do zero e mede,
                     para cada cluster, o melhor Jaccard com algum cluster novo (Hennig 2007:
                     > 0,75 estável, < 0,5 se desfaz). Também o Jaccard com o Leiden/Louvain
                     do zero sem tirar ninguém (o quanto o cluster vem do caminho, não dos dados)
   perfil de resolução  o grafo final agrupado com gammas de 0,25 a 16 (3 sementes cada):
                     número de clusters e o ARI entre sementes. Patamares (o número quase não
                     muda e o ARI fica alto) são as escalas naturais dos dados
3) VALIDAÇÃO DE FORA (o que a clusterização não viu)
   canais            quantos canais, a fração do maior, e a NMI cluster x canal no geral
   títulos           MiniLM (modelos.embeddings): parecença dentro x entre clusters e a
                     silhueta no espaço dos títulos, contra os rótulos embaralhados
   conteúdo          as 29 notas (grading.py: transcrição inteira; grading_comments.py:
                     média dos comentários do vídeo, mais hate_rate): eta² (quanto da
                     variação fica entre clusters, e o mesmo com os rótulos embaralhados) e o p
                     de Kruskal-Wallis, com Bonferroni
4) DESCOBERTA
   nascimento        o round em que a direção (rótulo) do cluster foi criada; entrada média
                     e primeira entrada dos vídeos dele
   novidade          maior Jaccard dos comentaristas do cluster com os de algum cluster da
                     rede inicial; fração de comentaristas que não comentaram em nenhum vídeo
                     da rede inicial; fração dos vídeos que já estavam na rede inicial; fração
                     do peso das ligações que vai para vídeos da rede inicial

Saída, em <pasta>/avaliacao/: clusters.csv (uma linha por cluster), resolucao.csv,
conteudo.csv (eta² de cada nota), resumo.json e avaliacao.png (seis painéis). Com mais de
uma pasta: clusters/simulacao/avaliacao_resumo.csv, uma linha por simulação.

Uso (de qualquer pasta, com simular.py ao lado; precisa do estado.pkl da simulação):
    python3 avaliar_clusters.py                                   # todas as clusters/simulacao/dia*/
    python3 avaliar_clusters.py clusters/simulacao/dia1_e0.5 --reps 30
    python3 avaliar_clusters.py --sem-titulos                     # sem carregar o MiniLM
"""

import os, sys; sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # code/
import caminhos  # noqa: E402,F401  (pastas do código no import; os dados em data_pure/)
import argparse
import csv
import glob
import json
import math
import multiprocessing
import os
import pickle
import random
import sys
import time
from collections import Counter, defaultdict
from itertools import combinations

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt                  # noqa: E402
import matplotlib.ticker                         # noqa: E402
import networkx as nx                            # noqa: E402
import numpy as np                               # noqa: E402
from scipy.stats import kruskal                  # noqa: E402

ap = argparse.ArgumentParser()
ap.add_argument("pastas", nargs="*")
ap.add_argument("--reps", type=int, default=20, help="sorteios do bootstrap")
ap.add_argument("--tirar", type=float, default=0.2, help="fração dos comentaristas tirada em cada sorteio")
ap.add_argument("--sem-titulos", action="store_true")
ap.add_argument("--permutacoes", type=int, default=20, help="rótulos embaralhados para o eta² ao acaso")
ap.add_argument("--paralelo", type=int, default=3)
meus = ap.parse_args()

sys.argv = ["simular.py"]
import simular                                   # noqa: E402

PASTA = "clusters"
TEMAS = ["moral", "emotions", "hate", "offensive", "personal"]
CORES = {"azul": "#2a78d6", "verm": "#d6452a", "verde": "#2aa876", "roxo": "#b05ad6", "lar": "#d69a2a"}
TINTA_FRACA, GRADE = "#52514e", "#e4e3df"
pastas = meus.pastas or sorted(os.path.dirname(p) for p in glob.glob(os.path.join(caminhos.ANALISE_CLUSTERS, "simulacao", "dia*", "estado.pkl")))
if not pastas:
    raise SystemExit("Nenhuma simulação (estado.pkl) em clusters/simulacao/dia*/")


# ---------------------------------------------------------------- utilidades
def c2(x):
    return x * (x - 1) / 2


def ari(a, b):
    comuns = [v for v in a if v in b]
    n = len(comuns)
    if n < 2:
        return float("nan")
    s_ij = sum(c2(x) for x in Counter((a[v], b[v]) for v in comuns).values())
    s_a = sum(c2(x) for x in Counter(a[v] for v in comuns).values())
    s_b = sum(c2(x) for x in Counter(b[v] for v in comuns).values())
    esp, mx = s_a * s_b / c2(n), (s_a + s_b) / 2
    return 1.0 if mx == esp else (s_ij - esp) / (mx - esp)


def nmi(rot_a, rot_b):
    n = len(rot_a)
    if n == 0:
        return float("nan")
    ca, cb, cab = Counter(rot_a), Counter(rot_b), Counter(zip(rot_a, rot_b))
    h = lambda c: -sum(x / n * math.log(x / n) for x in c.values())  # noqa: E731
    mi = sum(x / n * math.log((x / n) / (ca[a] / n * cb[b] / n)) for (a, b), x in cab.items())
    ha, hb = h(ca), h(cb)
    return mi / math.sqrt(ha * hb) if ha > 0 and hb > 0 else 0.0


def silhueta(D, rot):
    """Silhueta de cada ponto com a matriz de distâncias D e os rótulos (inteiros 0..k-1)."""
    rot = np.asarray(rot)
    k = rot.max() + 1
    M = np.zeros((len(rot), k))
    M[np.arange(len(rot)), rot] = 1
    soma = D @ M
    cont = M.sum(0)
    proprio = soma[np.arange(len(rot)), rot]
    a = np.where(cont[rot] > 1, proprio / np.maximum(cont[rot] - 1, 1), 0)
    outros = soma / np.maximum(cont, 1)
    outros[np.arange(len(rot)), rot] = np.inf
    outros[:, cont == 0] = np.inf
    b = outros.min(1)
    s = (b - a) / np.maximum(np.maximum(a, b), 1e-12)
    return np.where(cont[rot] > 1, s, 0.0)


def silhueta_sim(S, rot, diagonal=0.0):
    """Silhueta com SIMILARIDADES (as ligações do grafo): a = parecença média com o próprio
    cluster, b = a maior parecença média com outro; s = (a - b) / max(a, b). Com a distância
    1 - cosseno a silhueta fica espremida perto de 0 (as ligações são pequenas); aqui não."""
    rot = np.asarray(rot)
    k = rot.max() + 1
    M = np.zeros((len(rot), k))
    M[np.arange(len(rot)), rot] = 1
    soma = S @ M
    cont = M.sum(0)
    proprio = soma[np.arange(len(rot)), rot] - diagonal
    a = np.where(cont[rot] > 1, proprio / np.maximum(cont[rot] - 1, 1), 0)
    outros = soma / np.maximum(cont, 1)
    outros[np.arange(len(rot)), rot] = -np.inf
    outros[:, cont == 0] = -np.inf
    b = outros.max(1)
    s = (a - b) / np.maximum(np.maximum(np.abs(a), np.abs(b)), 1e-12)
    return np.where(cont[rot] > 1, s, 0.0)


def eta2(x, grupos):
    x = np.asarray(x, float)
    tot = ((x - x.mean()) ** 2).sum()
    if tot <= 1e-12 * max(len(x), 1):             # nota constante: não separa nada
        return 0.0
    entre = sum(len(x[grupos == g]) * (x[grupos == g].mean() - x.mean()) ** 2 for g in np.unique(grupos))
    return entre / tot


def estilo(ax, titulo):
    ax.set_title(titulo, fontsize=9.5, loc="left")
    ax.grid(color=GRADE, lw=0.6)
    ax.set_axisbelow(True)
    for lado in ("top", "right"):
        ax.spines[lado].set_visible(False)
    ax.tick_params(labelsize=7.5, colors=TINTA_FRACA)


# ---------------------------------------------------------------- dados de fora (uma vez)
def carregar_conteudo():
    transc, coment = {}, {}
    arq = os.path.join(PASTA, "notas_transcricoes.csv")
    cols = [f"{t}_{n}" for t in TEMAS for n in simular_nomes()[t]]
    if os.path.isfile(arq):
        with open(arq, newline="", encoding="utf-8") as f:
            for r in csv.DictReader(f):
                if r.get("parte") == "total" and r.get(cols[0]) not in (None, ""):
                    transc[r["video_id"]] = [float(r[c]) for c in cols]
    arq = os.path.join(PASTA, "notas_comentarios.jsonl")
    if os.path.isfile(arq):
        soma, cont = defaultdict(lambda: np.zeros(len(cols) + 1)), Counter()
        with open(arq, encoding="utf-8") as f:
            for linha in f:
                try:
                    k, n = json.loads(linha)
                except ValueError:
                    continue
                v = k.split("|", 1)[0]
                try:
                    vet = [x for t in TEMAS for x in n[t]] + [n.get("hate_rate", 0.0)]
                except (KeyError, TypeError):
                    continue
                soma[v] += np.asarray(vet, float)
                cont[v] += 1
        coment = {v: list(soma[v] / cont[v]) for v in cont if cont[v] >= 5}
    return cols, transc, coment


def simular_nomes():
    try:
        import caracteristicas
        return caracteristicas.NOMES
    except ImportError:
        return {"moral": ["care", "fairness", "loyalty", "authority", "sanctity"],
                "emotions": ["anger", "disgust", "fear", "joy", "neutral", "sadness", "surprise"],
                "hate": ["sexism", "racism", "disability", "sexual_orientation", "religion", "origin"],
                "offensive": ["toxicity", "severe_toxicity", "obscene", "identity_attack", "insult", "threat",
                              "sexual_explicit"],
                "personal": ["i", "you", "we", "they"]}


_emb_cache = {}
CACHE_EMB = os.path.join(caminhos.ANALISE_CLUSTERS, "simulacao", "embeddings_titulos.json")


def embeddings_titulos(videos, info):
    if meus.sem_titulos:
        return {}
    if not _emb_cache and os.path.isfile(CACHE_EMB):
        with open(CACHE_EMB, encoding="utf-8") as f:
            _emb_cache.update(json.load(f))
    faltam = [v for v in videos if v not in _emb_cache and (info.get(v) or ("",))[0]]
    if faltam:
        try:
            import modelos
        except Exception as e:                                   # sem torch/transformers etc.
            print(f"  (títulos: não consegui carregar o modelo: {type(e).__name__}: {e}; use --sem-titulos)")
            return {v: _emb_cache[v] for v in videos if v in _emb_cache}
        print(f"  títulos: calculando {len(faltam):,} embeddings (MiniLM)...", flush=True)
        vets = modelos.embeddings([info[v][0] for v in faltam])
        for v, e in zip(faltam, vets):
            _emb_cache[v] = [round(x, 5) for x in e]
        with open(CACHE_EMB, "w", encoding="utf-8") as f:
            json.dump(_emb_cache, f)
    return {v: _emb_cache[v] for v in videos if v in _emb_cache}


# ---------------------------------------------------------------- bootstrap (processos filhos)
_CTX = {}


def _um_bootstrap(rep):
    videos, gamma, tirar = _CTX["videos"], _CTX["gamma"], _CTX["tirar"]
    todos = sorted({x for v in videos for x in simular.aut(v)})
    fora = set(random.Random(1000 + rep).sample(todos, int(tirar * len(todos))))
    sub = {v: simular.aut(v) - fora for v in videos}
    for v in videos:
        simular._aut[v] = frozenset(sub[v])
    r = simular.Rede()
    r.adicionar(videos)
    return simular.particao_fresca(r, gamma, semente=rep), list(r.g.nodes)


def melhor_jaccard(clusters, part, dominio):
    """Para cada cluster (conjunto), o maior Jaccard com algum cluster de `part`, só nos vídeos de `dominio`."""
    por = defaultdict(set)
    for v, k in part.items():
        por[k].add(v)
    dono = {v: k for k, s in por.items() for v in s}
    out = {}
    for c, vs in clusters.items():
        vs = vs & dominio
        if not vs:
            out[c] = float("nan")
            continue
        melhor = 0.0
        for k in {dono[v] for v in vs if v in dono}:
            q = por[k] & dominio
            melhor = max(melhor, len(vs & q) / len(vs | q))
        out[c] = melhor
    return out


# ---------------------------------------------------------------- avaliar uma simulação
def avaliar(pasta, cols, transc, coment):
    t_ini = time.time()
    with open(os.path.join(pasta, "estado.pkl"), "rb") as f:
        E = pickle.load(f)
    cfg = E["config"]
    for k in ("algoritmo", "gamma", "sementes_louvain"):
        if k in cfg:
            setattr(simular.args, k, cfg[k])
    if "algoritmo" not in cfg:
        simular.args.algoritmo = "louvain"
    gamma = E.get("gamma_atual", cfg.get("gamma", 1.0))
    simular.args.dia = cfg["dia"]
    _, base, _, info = simular.carregar_dados()
    print(f"\n== {pasta}: {E['rodada']} rounds, γ final {gamma:.2f}, {cfg.get('algoritmo', 'louvain')}", flush=True)
    rede = simular.Rede()
    for lote in E["adicoes"]:
        rede.adicionar(lote)
    g = rede.g
    nos = list(g.nodes)
    part = E["particao"]
    clusters = defaultdict(set)
    for v, k in part.items():
        clusters[k].add(v)
    ultima = E["fotos"][-1]
    rotulo = {c["id"]: (c.get("rotulo") or f"c{c['id']}") for c in ultima["clusters"]}
    ids = sorted(clusters, key=lambda k: -len(clusters[k]))
    linhas = {k: {"cluster": k, "rotulo": rotulo.get(k, f"c{k}"), "videos": len(clusters[k])} for k in ids}
    vids_cl = [v for k in ids for v in sorted(clusters[k])]
    rot_idx = {k: i for i, k in enumerate(ids)}
    print(f"  {len(nos):,} vídeos no grafo, {len(vids_cl):,} em {len(ids)} clusters", flush=True)

    # ---- 1) estrutura
    grau = dict(g.degree(weight="weight"))
    interna = {}
    for v in vids_cl:
        dentro = sum(a["weight"] for u, a in g[v].items() if part.get(u) == part[v])
        interna[v] = dentro / grau[v] if grau.get(v) else 0.0
    vol_total = sum(grau.values())
    for k in ids:
        vs = clusters[k]
        vol = sum(grau[v] for v in vs)
        dentro2 = sum(a["weight"] for v in vs for u, a in g[v].items() if u in vs)
        corte = vol - dentro2
        linhas[k].update({"fracao_interna": round(float(np.mean([interna[v] for v in vs])), 4),
                          "condutancia": round(corte / max(min(vol, vol_total - vol), 1e-12), 4)})
    idx = {v: i for i, v in enumerate(vids_cl)}
    S = np.zeros((len(vids_cl), len(vids_cl)))
    for v in vids_cl:
        for u, a in g[v].items():
            if u in idx:
                S[idx[v], idx[u]] = a["weight"]
    sil = silhueta_sim(S, [rot_idx[part[v]] for v in vids_cl])
    del S
    for k in ids:
        linhas[k]["silhueta"] = round(float(np.mean([sil[idx[v]] for v in clusters[k]])), 4)
    comunidades = [clusters[k] for k in ids] + [{v} for v in nos if v not in part]
    q1 = nx.community.modularity(g, comunidades, weight="weight", resolution=1.0)
    print(f"  estrutura: Q(γ=1) {q1:.3f}; fração interna média {np.mean(list(interna.values())):.2f}; "
          f"silhueta média {np.mean(sil):.2f}", flush=True)

    # ---- 2) robustez: bootstrap e perfil de resolução
    _CTX.update({"videos": list(rede.ordem), "gamma": gamma, "tirar": meus.tirar})
    dominio = set(nos)
    do_zero = simular.particao_fresca(rede, gamma, semente=0)
    j0 = melhor_jaccard(clusters, do_zero, dominio)
    for k in ids:
        linhas[k]["jaccard_do_zero"] = round(j0[k], 4)
    js = defaultdict(list)
    t0 = time.time()
    with multiprocessing.get_context("fork").Pool(meus.paralelo, maxtasksperchild=1) as pool:
        for i, (p, presentes) in enumerate(pool.imap(_um_bootstrap, range(meus.reps))):
            # só os vídeos que continuam no grafo sem os comentaristas tirados
            for k, x in melhor_jaccard(clusters, p, set(presentes)).items():
                js[k].append(x)
            print(f"\r  bootstrap {i + 1}/{meus.reps} ({time.time() - t0:.0f} s)", end="", flush=True)
    print(flush=True)
    for k in ids:
        x = [y for y in js[k] if not math.isnan(y)]
        linhas[k]["bootstrap_jaccard"] = round(float(np.mean(x)), 4) if x else None
    gammas = sorted(set([round(0.25 * 2 ** (i / 2), 3) for i in range(13)] + [round(gamma, 3)]))
    perfil = []
    for gm in gammas:
        ps = [simular.particao_fresca(rede, gm, semente=s) for s in range(3)]
        aris = [ari(a, b) for a, b in combinations(ps, 2)]
        nk = [len(set(p.values())) for p in ps]
        n5 = [sum(1 for c in Counter(p.values()).values() if c >= 5) for p in ps]
        perfil.append({"gamma": gm, "clusters": float(np.mean(nk)), "clusters_5mais": float(np.mean(n5)),
                       "ARI_sementes": round(float(np.mean(aris)), 4), "final": abs(gm - gamma) < 1e-3})
    print(f"  perfil de resolução: γ de {gammas[0]} a {gammas[-1]} ({len(gammas)} valores)", flush=True)

    # ---- 3) de fora: canais, títulos, conteúdo
    canal = {v: (info.get(v) or ("", ""))[1] for v in vids_cl}
    com_canal = [v for v in vids_cl if canal[v]]
    nmi_canal = nmi([part[v] for v in com_canal], [canal[v] for v in com_canal])
    for k in ids:
        cs = Counter(canal[v] for v in clusters[k] if canal[v])
        tot = sum(cs.values())
        linhas[k].update({"canais": len(cs), "maior_canal": cs.most_common(1)[0][0] if cs else "",
                          "fracao_maior_canal": round(cs.most_common(1)[0][1] / tot, 4) if tot else None})
    emb = embeddings_titulos(vids_cl, info)
    sil_tit = sil_tit_base = None
    if len(emb) > 10:
        ve = [v for v in vids_cl if v in emb]
        X = np.asarray([emb[v] for v in ve])
        S = X @ X.T
        rot = np.asarray([rot_idx[part[v]] for v in ve])
        st = silhueta(1 - S, rot)
        sil_tit = float(st.mean())
        rng = np.random.default_rng(0)
        sil_tit_base = float(np.mean([silhueta(1 - S, rng.permutation(rot)).mean() for _ in range(10)]))
        pos = {v: i for i, v in enumerate(ve)}
        for k in ids:
            ii = [pos[v] for v in clusters[k] if v in pos]
            jj = [pos[v] for v in ve if part[v] != k]
            if len(ii) >= 2:
                dentro = S[np.ix_(ii, ii)]
                linhas[k]["titulos_dentro"] = round(float((dentro.sum() - len(ii)) / (len(ii) * (len(ii) - 1))), 4)
                linhas[k]["titulos_fora"] = round(float(S[np.ix_(ii, jj)].mean()), 4) if jj else None
                linhas[k]["titulos_silhueta"] = round(float(np.mean([st[pos[v]] for v in clusters[k] if v in pos])), 4)
        del S
    conteudo = []
    nomes_coment = cols + ["hate_rate"]
    rng = np.random.default_rng(1)
    for fonte, dados_, nomes in (("transcricao", transc, cols), ("comentarios", coment, nomes_coment)):
        vs = [v for v in vids_cl if v in dados_]
        grandes = {k for k, c in Counter(part[v] for v in vs).items() if c >= 5}
        vs = [v for v in vs if part[v] in grandes]
        if len(grandes) < 2:
            continue
        X = np.asarray([dados_[v] for v in vs])
        grp = np.asarray([rot_idx[part[v]] for v in vs])
        for j, nome in enumerate(nomes):
            obs = eta2(X[:, j], grp)
            perm = [eta2(X[:, j], rng.permutation(grp)) for _ in range(meus.permutacoes)]
            amostras = [X[grp == gi, j] for gi in np.unique(grp)]
            try:                                   # Kruskal-Wallis: as notas não são normais
                p = float(kruskal(*amostras).pvalue)
            except ValueError:                     # todos os valores iguais
                p = 1.0
            conteudo.append({"fonte": fonte, "nota": nome, "eta2": round(obs, 4),
                             "eta2_acaso": round(float(np.mean(perm)), 4), "p": round(p, 4),
                             "videos": len(vs), "clusters": len(grandes)})
        medias = X.mean(0)
        dp = X.std(0) + 1e-12
        for k in grandes:
            m = X[grp == rot_idx[k]].mean(0)
            z = (m - medias) / dp
            top = np.argsort(-np.abs(z))[:3]
            linhas[k][f"{fonte}_destaques"] = "; ".join(f"{nomes[t]} {z[t]:+.1f}dp" for t in top)
            linhas[k][f"{fonte}_videos"] = int((grp == rot_idx[k]).sum())
    n_testes = max(len(conteudo), 1)
    for c in conteudo:
        c["significativo_bonferroni"] = c["p"] < 0.05 / n_testes
    print(f"  de fora: NMI cluster x canal {nmi_canal:.2f}"
          + (f"; silhueta dos títulos {sil_tit:.3f} (embaralhado {sil_tit_base:.3f})" if sil_tit is not None else "")
          + (f"; {sum(c['significativo_bonferroni'] for c in conteudo)} de {len(conteudo)} notas separam os "
             f"clusters (Bonferroni)" if conteudo else "; sem notas de conteúdo"), flush=True)

    # ---- 4) descoberta
    entrada = {}
    ant = 0
    for t, f_ in enumerate(E["fotos"]):
        memb = f_.get("memb")
        if memb is None:
            break
        for i in range(ant, len(memb)):
            entrada[nos[i]] = t
        ant = max(ant, len(memb))
    semente = set(E["adicoes"][0])
    memb0 = E["fotos"][0].get("memb") or []
    grupos0 = defaultdict(set)
    for i, k in enumerate(memb0):
        if k >= 0:
            grupos0[k].add(nos[i])
    aut_grupo0 = [set().union(*(simular.aut(v) for v in vs)) for vs in grupos0.values()]
    aut_semente = set().union(*(simular.aut(v) for v in semente)) if semente else set()
    direcoes = E["direcoes"]
    for k in ids:
        vs = clusters[k]
        au = set().union(*(simular.aut(v) for v in vs))
        jac = max((len(au & a) / len(au | a) for a in aut_grupo0), default=0.0)
        para_semente = [sum(a["weight"] for u, a in g[v].items() if u in semente) / grau[v] if grau.get(v) else 0
                        for v in vs]
        d = direcoes.get(linhas[k]["rotulo"])
        ent = [entrada[v] for v in vs if v in entrada]
        linhas[k].update({
            "nascimento": d["criada"] if d else None, "tipo_direcao": d["tipo"] if d else "",
            "profundidade": linhas[k]["rotulo"].count(".") + 1 if d else None,
            "primeira_entrada": min(ent) if ent else None,
            "entrada_media": round(float(np.mean(ent)), 1) if ent else None,
            "jaccard_semente_max": round(jac, 4),
            "comentaristas_novos": round(len(au - aut_semente) / len(au), 4) if au else None,
            "videos_da_semente": round(len(vs & semente) / len(vs), 4),
            "peso_para_semente": round(float(np.mean(para_semente)), 4)})

    # ---- resumo
    L = [linhas[k] for k in ids]
    bj = [l["bootstrap_jaccard"] for l in L if l["bootstrap_jaccard"] is not None]
    vol = np.asarray([l["videos"] for l in L], float)
    novos = [l for l in L if l["jaccard_semente_max"] < 0.2 and (l["comentaristas_novos"] or 0) > 0.5]
    resumo = {
        "pasta": pasta, "gamma_final": round(gamma, 3), "rounds": E["rodada"], "videos_grafo": len(nos),
        "clusters": len(ids), "clusters_5mais": int(sum(vol >= 5)),
        "estaveis_075": sum(1 for x in bj if x >= 0.75), "instaveis_050": sum(1 for x in bj if x < 0.5),
        "bootstrap_medio": round(float(np.mean(bj)), 3) if bj else None,
        "jaccard_do_zero_medio": round(float(np.nanmean([l["jaccard_do_zero"] for l in L])), 3),
        "fracao_interna_media": round(float(np.mean(list(interna.values()))), 3),
        "videos_maioria_dentro": round(float(np.mean([x > 0.5 for x in interna.values()])), 3),
        "condutancia_media_pond": round(float(np.average([l["condutancia"] for l in L], weights=vol)), 3),
        "silhueta_media": round(float(np.mean(sil)), 3), "Q_gamma1": round(q1, 4),
        "NMI_canal": round(nmi_canal, 3),
        "silhueta_titulos": None if sil_tit is None else round(sil_tit, 4),
        "silhueta_titulos_acaso": None if sil_tit_base is None else round(sil_tit_base, 4),
        "notas_que_separam": sum(c["significativo_bonferroni"] for c in conteudo), "notas_testadas": len(conteudo),
        "eta2_mediano": round(float(np.median([c["eta2"] for c in conteudo])), 4) if conteudo else None,
        "clusters_novos": len(novos), "videos_em_clusters_novos": int(sum(l["videos"] for l in novos)),
        "nascimento_mediano": float(np.median([l["nascimento"] for l in L if l["nascimento"] is not None]))
        if any(l["nascimento"] is not None for l in L) else None,
        "segundos": round(time.time() - t_ini)}

    # ---- arquivos
    saida = os.path.join(pasta, "avaliacao")
    os.makedirs(saida, exist_ok=True)
    campos = list(dict.fromkeys(c for l in L for c in l))
    with open(os.path.join(saida, "clusters.csv"), "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, campos)
        w.writeheader()
        w.writerows(L)
    for nome, ls in (("resolucao.csv", perfil), ("conteudo.csv", conteudo)):
        if ls:
            with open(os.path.join(saida, nome), "w", newline="", encoding="utf-8") as f:
                w = csv.DictWriter(f, list(ls[0]))
                w.writeheader()
                w.writerows(ls)
    with open(os.path.join(saida, "resumo.json"), "w", encoding="utf-8") as f:
        json.dump(resumo, f, ensure_ascii=False, indent=1, default=lambda o: o.item() if hasattr(o, "item") else str(o))

    # ---- gráfico
    fig, eixos = plt.subplots(2, 3, figsize=(16, 9.5), dpi=150)
    a = list(eixos.flat)
    x = [p["gamma"] for p in perfil]
    a[0].plot(x, [p["clusters_5mais"] for p in perfil], "-o", ms=3, color=CORES["azul"], label="clusters (5+ vídeos)")
    a[0].set_xscale("log")
    a[0].set_yscale("log")
    a[0].axvline(gamma, ls=(0, (4, 3)), color=TINTA_FRACA, lw=0.8)
    a[0].set_xlabel("γ (tracejado: o final da simulação)", fontsize=8, color=TINTA_FRACA)
    a0b = a[0].twinx()
    a0b.plot(x, [p["ARI_sementes"] for p in perfil], "-s", ms=3, color=CORES["verm"], label="ARI entre sementes")
    a0b.set_ylim(0, 1.05)
    a0b.tick_params(labelsize=7.5, colors=CORES["verm"])
    a[0].legend(handles=[h for h in a[0].get_lines() + a0b.get_lines() if not h.get_label().startswith("_")],
                frameon=False, fontsize=7.5, loc="lower right")
    a[0].xaxis.set_major_formatter(matplotlib.ticker.FuncFormatter(lambda v, _: f"{v:g}"))
    a[0].yaxis.set_major_formatter(matplotlib.ticker.FuncFormatter(lambda v, _: f"{v:g}"))
    tam = np.asarray([l["videos"] for l in L])
    s = 8 + 120 * tam / tam.max()
    bjv = [l["bootstrap_jaccard"] or 0 for l in L]
    a[1].scatter(tam, bjv, s=s, color=CORES["azul"], alpha=0.7, linewidths=0)
    for y, c in ((0.75, CORES["verde"]), (0.5, CORES["verm"])):
        a[1].axhline(y, ls=(0, (4, 3)), color=c, lw=0.9)
    if tam.max() / max(tam.min(), 1) > 20:          # tamanhos muito diferentes: escala log
        a[1].set_xscale("log")
        a[1].xaxis.set_major_formatter(matplotlib.ticker.FuncFormatter(lambda v, _: f"{v:g}"))
    a[1].set_ylim(0, 1.05)
    a[1].set_xlabel("vídeos no cluster", fontsize=8, color=TINTA_FRACA)
    a[1].set_ylabel("Jaccard médio no bootstrap", fontsize=8, color=TINTA_FRACA)
    a[2].scatter([l["fracao_interna"] for l in L], [l["silhueta"] for l in L], s=s,
                 c=bjv, cmap="RdYlGn", vmin=0.3, vmax=1, alpha=0.85, linewidths=0)
    a[2].axhline(0, color=TINTA_FRACA, lw=0.8)
    a[2].axvline(0.5, color=TINTA_FRACA, lw=0.8, ls=(0, (4, 3)))
    a[2].set_xlabel("fração interna média (cor: bootstrap)", fontsize=8, color=TINTA_FRACA)
    a[2].set_ylabel("silhueta média", fontsize=8, color=TINTA_FRACA)
    if conteudo:
        cs = sorted(conteudo, key=lambda c: -c["eta2"])[:20]
        nomes_b = [f"{'T' if c['fonte'] == 'transcricao' else 'C'}: {c['nota']}" for c in cs][::-1]
        a[3].barh(nomes_b, [c["eta2"] for c in cs][::-1],
                  color=[CORES["verde"] if c["significativo_bonferroni"] else "#b8b8bd" for c in cs][::-1])
        a[3].barh(nomes_b, [c["eta2_acaso"] for c in cs][::-1], color="none", edgecolor=TINTA_FRACA, lw=0.7)
        a[3].tick_params(axis="y", labelsize=6.5)
        a[3].set_xlabel("eta² (verde: separa os clusters; contorno: o esperado ao acaso)", fontsize=8, color=TINTA_FRACA)
    else:
        a[3].text(0.5, 0.5, "sem notas de conteúdo\n(rode grading.py / grading_comments.py)", ha="center",
                  va="center", fontsize=9, color=TINTA_FRACA, transform=a[3].transAxes)
    if any("titulos_dentro" in l for l in L):
        tl = [l for l in L if "titulos_dentro" in l]
        a[4].scatter([l["titulos_fora"] for l in tl], [l["titulos_dentro"] for l in tl],
                     s=[8 + 120 * l["videos"] / tam.max() for l in tl], color=CORES["roxo"], alpha=0.7, linewidths=0)
        lim = [min(min(l["titulos_fora"] for l in tl), min(l["titulos_dentro"] for l in tl)),
               max(max(l["titulos_fora"] for l in tl), max(l["titulos_dentro"] for l in tl))]
        a[4].plot(lim, lim, ls=(0, (4, 3)), color=TINTA_FRACA, lw=0.8)
        a[4].set_xlabel("parecença dos títulos com outros clusters", fontsize=8, color=TINTA_FRACA)
        a[4].set_ylabel("parecença dentro do cluster", fontsize=8, color=TINTA_FRACA)
    else:
        a[4].text(0.5, 0.5, "sem títulos (--sem-titulos ou sem o modelo)", ha="center", va="center", fontsize=9,
                  color=TINTA_FRACA, transform=a[4].transAxes)
    nas = [l for l in L if l["nascimento"] is not None]
    sc = a[5].scatter([l["nascimento"] for l in nas], [l["jaccard_semente_max"] for l in nas],
                      s=[8 + 120 * l["videos"] / tam.max() for l in nas], c=[l["comentaristas_novos"] or 0 for l in nas],
                      cmap="viridis", vmin=0, vmax=1, alpha=0.85, linewidths=0)
    fig.colorbar(sc, ax=a[5], fraction=0.04).set_label("fração de comentaristas novos", fontsize=7.5)
    a[5].set_xlabel("round em que a direção nasceu", fontsize=8, color=TINTA_FRACA)
    a[5].set_ylabel("maior Jaccard com um cluster da rede inicial", fontsize=8, color=TINTA_FRACA)
    titulos = ["Perfil de resolução (patamares = escalas naturais)", "Robustez por cluster (bootstrap)",
               "Estrutura por cluster", "Conteúdo: o que separa os clusters (T = transcrição, C = comentários)",
               "Títulos: dentro x entre clusters (acima da diagonal = coeso)", "Descoberta: quando nasceu x quão novo"]
    for ax, tt in zip(a, titulos):
        estilo(ax, tt)
    fig.suptitle(f"Avaliação dos clusters — {pasta}: {len(ids)} clusters, γ {gamma:.2f}; "
                 f"{resumo['estaveis_075']} estáveis (≥0,75), {resumo['instaveis_050']} instáveis (<0,5); "
                 f"silhueta {resumo['silhueta_media']:.2f}; Q(γ=1) {q1:.3f}", fontsize=10.5, x=0.01, ha="left")
    fig.tight_layout(rect=(0, 0, 1, 0.95))
    fig.savefig(os.path.join(saida, "avaliacao.png"))
    plt.close(fig)
    print(f"  pronto em {saida}/ ({resumo['segundos']} s)", flush=True)
    return resumo


cols, transc, coment = carregar_conteudo()
print(f"notas de conteúdo: {len(transc):,} vídeos com transcrição avaliada, {len(coment):,} com 5+ comentários avaliados")
resumos = [avaliar(p, cols, transc, coment) for p in pastas]
campos = [("pasta", "simulação", "{}"), ("gamma_final", "γ", "{:.2f}"), ("clusters_5mais", "clusters 5+", "{}"),
          ("estaveis_075", "estáveis", "{}"), ("instaveis_050", "instáveis", "{}"), ("bootstrap_medio", "bootstrap", "{:.2f}"),
          ("jaccard_do_zero_medio", "×do zero", "{:.2f}"), ("videos_maioria_dentro", "maioria dentro", "{:.0%}"),
          ("silhueta_media", "silhueta", "{:.2f}"), ("Q_gamma1", "Q(γ=1)", "{:.3f}"), ("NMI_canal", "NMI canal", "{:.2f}"),
          ("silhueta_titulos", "sil. títulos", "{:.3f}"), ("notas_que_separam", "notas", "{}"),
          ("clusters_novos", "novos", "{}"), ("nascimento_mediano", "nasc.", "{:.0f}")]
print("\n" + " | ".join(t for _, t, _ in campos))
for r in resumos:
    print(" | ".join(fmt.format(r[c]) if r.get(c) is not None else "—" for c, _, fmt in campos))
if len(resumos) > 1:
    arq = os.path.join(caminhos.ANALISE_CLUSTERS, "simulacao", "avaliacao_resumo.csv")
    with open(arq, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, list(resumos[0]))
        w.writeheader()
        w.writerows(resumos)
    print(f"\ncomparação em {arq}")