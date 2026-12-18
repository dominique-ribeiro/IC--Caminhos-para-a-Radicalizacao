# -*- coding: utf-8 -*-
"""
simular.py: SIMULA, com os dados já coletados pelo projeto clusters, o critério novo
de exploração por eventos de cluster (Continue / Inside / Divide / Union / New).

Dois grafos:
  grafo da caminhada  nós = rounds (o nó 0 é a semente); aresta = o clique que levou
                      de um round ao outro, com o rótulo da direção seguida
  grafo dos vídeos    todos os vídeos já achados (um nó cada), ligados pelo cosseno
                      dos comentaristas (como votante.rede_cosseno); reagrupado
                      (Louvain, resolução --gamma) a cada round

"YouTube" da simulação: o que as caminhadas de verdade gravaram. Clicar num vídeo traz
os "a seguir" (posicao_barra) que foram lidos quando alguma caminhada ASSISTIU esse vídeo
(recomendacoes_*.csv + caminhada_*.csv, pelo passo). Só dá para clicar em vídeos que
alguma caminhada assistiu: os outros não têm lista gravada (é o limite da simulação).
Vídeo sem comentários no cache não entra no grafo dos vídeos (como na caminhada).

Round 0: a rede inicial do dia (base.videos) entra no grafo dos vídeos e é agrupada em
K clusters: direções 1..K saindo da semente. A cada round: escolhe na direção sendo
explorada o vídeo clicável (não assistido na simulação) mais ligado ao cluster dela,
"assiste", os "a seguir" dele entram no grafo, reagrupa e compara cada cluster novo N
com os clusters do round anterior (nos vídeos em comum):

  f(i) = fração dos vídeos de N (que já existiam) vindos do antigo i
  g(i) = fração dos vídeos do antigo i que estão em N
  REGRAS DE AGORA (padrão): Divide / Continue / Inside como abaixo; qualquer outro cluster
  é New, inclusive a FUSÃO (dois ou mais antigos com g >= p dentro de N): as direções
  dos fundidos ficam "absorvida" e quem explorava uma delas segue no New. Sem Union e sem
  Indefinido. As regras antigas (abaixo) com --com-union.

Algoritmo (--algoritmo): louvain (do zero a cada round, o padrão) ou leiden-quente: o
Leiden (Traag et al. 2019) começando dos clusters do round anterior (Aynaud & Guillaume
2010: partida quente dá comunidades bem mais estáveis entre um passo e outro), cada vídeo
novo num grupo só dele; só muda o que melhora a qualidade (modularidade com a mesma
resolução). Também roda do zero e fica com o do zero se ele for melhor por mais de
--limiar-refazer (1%). Por round: ARI entre o quente e o do zero (o quanto o resultado
depende do caminho). Precisa de pip install leidenalg igraph.

Resolução por round (--gamma-modo): fixo (--gamma); raiz: gamma0 * (W/W0)^0,5, W = peso
total das arestas e W0 = o peso quando o grafo passou de --gamma-desde vídeos (antes disso,
--gamma fixo) (o limite de resolução da modularidade cresce com a raiz de W: assim o
menor grupo que o Louvain separa não cresce junto com o grafo); tamanho: o gamma que dá
--tamanho-alvo vídeos por cluster, mudando no máximo 5% por round.
  Union(a, b)  exatamente dois antigos com g >= p (nada deles se perde): o maior dos dois
               segue como a direção nova "<maior>.<n>"; a do outro é largada; quem
               explorava qualquer um continua na nova
  origem i     max f(i) >= p. Se dois ou mais N vêm do mesmo i: Divide(i), as direções
               i.1, i.2, ... (quem explorava i segue o filho com o vídeo assistido). Se
               só um: Continue(i) se g(i) >= p, senão Inside(i) (o cluster continua
               essencialmente o mesmo, mas menor); nos dois a direção não muda
  New          a fração dos vídeos de N que não estavam em nenhum cluster antigo é >=
               p * (1 - vídeos novos do round / vídeos do round anterior): direção nova
               K+n saindo da semente (--regra-novo par: New = nenhum par de antigos
               cobre p dos vídeos de N)
  Indefinido   nenhum dos casos acima (contado; não vira direção)
  Dissolvido   antigo i sem nenhum N vindo dele nem em Union: a direção dele fica, com
               os vídeos que ele tinha (contado; o ideal é ser raro)

Uma direção explorada por r rounds seguidos sem dividir nem unir (Continue/Inside) é
dada como feita. Sem vídeo clicável no cluster dela: "sem saída". Acabada uma direção,
a próxima é a primeira aberta em profundidade (1, 1.1, 1.1.1, 1.2, 2, ...), partindo da
semente (no grafo da caminhada: uma aresta "salto" da semente).

Estabilidade: por round, ARI (e RI) entre a clusterização nova e a anterior nos vídeos
em comum; com --estabilidade, no grafo final, ARI entre sementes do Louvain e sem 20%
dos comentaristas (cada sorteio num processo filho, pela memória).

Saída em clusters/simulacao/dia<d>/: rodadas.csv, eventos.csv, direcoes.csv,
videos.csv (cluster final de cada vídeo), estabilidade.csv e simulacao.html (os dois
grafos round a round, com um controle de tempo). O progresso fica em estado.pkl: se o
programa parar, rodar de novo continua de onde parou (--recomecar começa do zero).

Uso (de qualquer pasta):
    python3 simular.py                       # dia 1, p = 0,5, r = 30, Leiden com partida quente,
                                             # gamma por round (raiz, expoente 0,3; o escolhido)
    python3 simular.py --algoritmo louvain --gamma-modo fixo   # como era antes
    python3 simular.py --dia 1 --p 0.85 --r 20 --gamma 1.5 --max-rodadas 300
    python3 simular.py --so-contar           # só a cobertura: quantos vídeos são clicáveis
    python3 simular.py --estabilidade        # + ARI entre sementes e sem 20% no grafo final
    python3 simular.py --so-html             # refaz só a página com o que já foi simulado
"""

import os, sys; sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # code/
import caminhos  # noqa: E402,F401  (pastas do código no import; os dados em data_pure/)
import argparse
import csv
import gc
import glob
import json
import math
import multiprocessing
import os
import pickle
import random
import re
import time
from collections import Counter, defaultdict
from itertools import combinations

import networkx as nx

import comentarios

PASTA = "clusters"

ap = argparse.ArgumentParser()
ap.add_argument("--dia", default="1")
ap.add_argument("--p", type=float, default=0.5)
ap.add_argument("--r", type=int, default=30, help="rounds seguidos na mesma direção sem dividir/unir: feita")
ap.add_argument("--gamma", type=float, default=1.0, help="resolução do Louvain (no round 0, nos modos que mudam)")
ap.add_argument("--gamma-modo", choices=("fixo", "raiz", "tamanho"), default="raiz",
                help="fixo: --gamma sempre; raiz: gamma0 * (W/W0)^expoente (W = peso total das arestas); "
                     "tamanho: o gamma que dá clusters com --tamanho-alvo vídeos em média")
ap.add_argument("--gamma-desde", type=int, default=300,
                help="raiz/tamanho: gamma fixo (--gamma) até o grafo ter este número de vídeos; daí em diante muda")
ap.add_argument("--gamma-expoente", type=float, default=0.3, help="modo raiz: o expoente (0,3: o escolhido na comparação com 0,5 e 0,7; 1 manteria o menor grupo detectável do mesmo tamanho)")
ap.add_argument("--tamanho-alvo", type=float, default=30, help="modo tamanho: vídeos por cluster, em média")
ap.add_argument("--gamma-passo-max", type=float, default=0.05,
                help="modo tamanho: o gamma muda no máximo esta fração por round")
ap.add_argument("--algoritmo", choices=("louvain", "leiden-quente"), default="leiden-quente",
                help="louvain: do zero a cada round; leiden-quente: Leiden começando dos clusters do round "
                     "anterior (pip install leidenalg igraph)")
ap.add_argument("--limiar-refazer", type=float, default=0.01,
                help="leiden-quente: usa o Leiden do zero se a qualidade dele passar a do quente nesta fração")
ap.add_argument("--sementes-louvain", type=int, default=1,
                help="execuções do Louvain por round (fica a de maior modularidade)")
ap.add_argument("--max-rodadas", type=int, default=500)
ap.add_argument("--n-barra", type=int, default=30, help="quantos 'a seguir' cada clique traz")
ap.add_argument("--com-home", action="store_true", help="o clique traz também a home gravada naquele round")
ap.add_argument("--lookup", choices=("todos", "dia"), default="todos",
                help="listas 'a seguir' de todas as caminhadas do projeto, ou só das do dia")
ap.add_argument("--regra-novo", choices=("normalizada", "par"), default="normalizada",
                help="só com --com-union: o que separa New de Indefinido")
ap.add_argument("--com-union", action="store_true",
                help="as regras antigas (com Union e Indefinido); sem isto: o que não é Divide, "
                     "Continue nem Inside é New")
ap.add_argument("--so-contar", action="store_true")
ap.add_argument("--so-html", action="store_true")
ap.add_argument("--recomecar", action="store_true")
ap.add_argument("--estabilidade", action="store_true")
ap.add_argument("--pasta-saida", help="onde gravar (padrão: clusters/simulacao/dia<d>)")
ap.add_argument("--reps", type=int, default=3, help="sorteios sem 20%% dos comentaristas (--estabilidade)")
args = ap.parse_args()

SAIDA = args.pasta_saida or os.path.join(caminhos.ANALISE_CLUSTERS, "simulacao", f"dia{args.dia}")
ESTADO = os.path.join(SAIDA, "estado.pkl")
CONFIG = {k: getattr(args, k) for k in ("dia", "p", "r", "gamma", "sementes_louvain", "n_barra", "com_home",
                                        "lookup", "regra_novo", "com_union", "gamma_modo", "gamma_expoente",
                                        "tamanho_alvo", "gamma_passo_max", "gamma_desde",
                                        "algoritmo", "limiar_refazer")}
CONFIG["versao_regras"] = 3                       # mudou a lógica das regras: o estado salvo não vale


# ---------------------------------------------------------------- índices
def c2(x):
    return x * (x - 1) / 2


def indices(a, b):
    """(RI, ARI, n) entre duas partições {vídeo: grupo}, nos vídeos em comum."""
    comuns = [v for v in a if v in b]
    n = len(comuns)
    if n < 2:
        return None, None, n
    s_ij = sum(c2(x) for x in Counter((a[v], b[v]) for v in comuns).values())
    s_a = sum(c2(x) for x in Counter(a[v] for v in comuns).values())
    s_b = sum(c2(x) for x in Counter(b[v] for v in comuns).values())
    tot = c2(n)
    ri = (tot + 2 * s_ij - s_a - s_b) / tot
    esp, mx = s_a * s_b / tot, (s_a + s_b) / 2
    return ri, (1.0 if mx == esp else (s_ij - esp) / (mx - esp)), n


# ---------------------------------------------------------------- dados gravados
def num(r, col):
    x = (r.get(col) or "").strip()
    try:
        return int(float(x)) if x not in ("", "None") else None
    except ValueError:
        return None


def a_seguir(linhas):
    """Os "a seguir" de um round, em ordem. posicao_barra só existe nos CSVs criados depois
    que a coluna entrou (o cabeçalho de um CSV não muda); nos antigos: os de origem "barra"
    ou "barra+home" (sem origem: todos), na ordem da coluna posicao (a barra vem primeiro)."""
    barra = sorted((num(r, "posicao_barra"), r["video_id"]) for r in linhas if num(r, "posicao_barra") is not None)
    if barra:
        return [v for _, v in barra[:args.n_barra]], "posicao_barra"
    da_barra = [r for r in linhas if (r.get("origem") or "barra") in ("barra", "barra+home", "a_seguir")]
    return ([v for _, v in sorted((num(r, "posicao") or 0, r["video_id"]) for r in da_barra)][:args.n_barra],
            "origem_e_posicao" if any(r.get("origem") for r in da_barra) else "posicao")


def id_semente(dia):
    s = dia.get("semente")
    return s.get("video_id") if isinstance(s, dict) else s



def carregar_dados():
    with open(os.path.join(PASTA, "estado.json"), encoding="utf-8") as f:
        est = json.load(f)
    dia = est["dias"][args.dia]
    base = dia.get("base") or {}
    assistido = {}                                  # (sufixo, passo) -> (vídeo, timestamp)
    info = {}
    for arq in glob.glob(os.path.join(PASTA, "caminhada_*.csv")):
        suf = os.path.basename(arq)[len("caminhada_"):-4]
        if "_cluster_interest_" not in suf:
            continue
        with open(arq, newline="", encoding="utf-8") as f:
            for r in csv.DictReader(f):
                if r.get("video_id") and (r.get("passo") or "").lstrip("-").isdigit():
                    assistido[(suf, int(r["passo"]))] = (r["video_id"], r.get("timestamp") or "")
                    if r.get("titulo"):
                        info.setdefault(r["video_id"], (r["titulo"], r.get("canal") or ""))
    listas = {}                                     # vídeo assistido -> (timestamp, [candidatos])
    diag = Counter({"rounds_assistidos": len(assistido)})
    rec = re.compile(r"^recomendacoes_(?!sem_login_)(.+)\.csv$")
    do_dia = re.compile(rf"^.+?_{re.escape(args.dia)}_cluster_interest_")
    for arq in glob.glob(os.path.join(PASTA, "recomendacoes_*.csv")):
        m = rec.match(os.path.basename(arq))
        if not m or "_cluster_interest_" not in m.group(1):
            continue
        suf = m.group(1)
        por_passo = defaultdict(list)
        with open(arq, newline="", encoding="utf-8") as f:
            for r in csv.DictReader(f):
                v = r.get("video_id")
                if not v:
                    continue
                if r.get("titulo"):
                    info.setdefault(v, (r["titulo"], r.get("canal") or ""))
                if (r.get("passo") or "").lstrip("-").isdigit():
                    por_passo[int(r["passo"])].append(r)
        if args.lookup == "dia" and not do_dia.match(suf):
            continue
        for passo, linhas in por_passo.items():
            diag["rounds_gravados"] += 1
            if (suf, passo) not in assistido:
                diag["rounds_sem_caminhada"] += 1
                continue
            vid, ts = assistido[(suf, passo)]
            cands, fonte = a_seguir(linhas)
            diag[f"lista_por_{fonte}"] += 1
            if args.com_home:
                home = sorted((num(r, "posicao_home"), r["video_id"]) for r in linhas
                              if num(r, "posicao_home") is not None)
                if not home:                           # CSV antigo: os da home, na ordem da coluna posicao
                    home = sorted((num(r, "posicao") or 0, r["video_id"]) for r in linhas
                                  if (r.get("origem") or "") == "home")
                cands += [v for _, v in home[:args.n_barra] if v not in cands]
            if cands and (vid not in listas or ts < listas[vid][0]):
                listas[vid] = (ts, cands)
    if args.so_contar:
        print("  diagnóstico: " + ", ".join(f"{k} {n:,}" for k, n in sorted(diag.items())))
    return dia, base, {v: c for v, (_, c) in listas.items()}, info


_aut = {}


def aut(v):
    if v not in _aut:
        _aut[v] = frozenset(c["autor"] for c in (comentarios.carregar(v) or {}).get("comentarios", [])
                            if c.get("autor"))
    return _aut[v]


# ---------------------------------------------------------------- grafo dos vídeos (incremental)
class Rede:
    """O cosseno de um par só depende dos dois vídeos: um vídeo novo só cria arestas dele.
    Tudo em ordem (autores e vizinhos ordenados): a mesma sequência dá o mesmo grafo."""

    def __init__(self):
        self.g = nx.Graph()
        self.tam = {}
        self.por_autor = defaultdict(list)
        self.ordem = []                                 # vídeos na ordem em que entraram
        self.peso_total = 0.0
        self.idx = {}                                   # vídeo -> vértice do igraph (ordem de entrada no grafo)
        self.nomes = []
        self.arestas_ig = []
        self.pesos_ig = []

    def _vertice(self, v):
        if v not in self.idx:
            self.idx[v] = len(self.nomes)
            self.nomes.append(v)
        return self.idx[v]

    def grafo_ig(self):
        import igraph
        g = igraph.Graph(n=len(self.nomes), edges=self.arestas_ig)
        g.es["weight"] = self.pesos_ig
        return g

    def adicionar(self, vids):
        novos = []
        for v in vids:
            if v in self.tam:
                continue
            a = aut(v)
            if not a:
                continue
            comum = Counter()
            for x in sorted(a):
                for u in self.por_autor[x]:
                    comum[u] += 1
            for u in sorted(comum):
                w = comum[u] / math.sqrt(len(a) * self.tam[u])
                self.g.add_edge(min(u, v), max(u, v), weight=w)
                self.peso_total += w
                self.arestas_ig.append((self._vertice(u), self._vertice(v)))
                self.pesos_ig.append(w)
            for x in a:
                self.por_autor[x].append(v)
            self.tam[v] = len(a)
            self.ordem.append(v)
            novos.append(v)
        return novos


def gamma_da_rodada(E, rede):
    """A resolução deste round. raiz: cresce com a raiz do peso total da rede (o limite de
    resolução da modularidade cresce assim; com expoente 0,5 o menor grupo que dá para ver
    fica do mesmo tamanho). tamanho: procura (bissecção em log) o gamma cujos clusters têm
    em média --tamanho-alvo vídeos, sem mudar mais que --gamma-passo-max por round."""
    if args.gamma_modo == "fixo" or not rede.peso_total or len(rede.tam) < args.gamma_desde:
        return args.gamma                          # rede pequena: o tamanho dela ainda não diz nada
    if args.gamma_modo == "raiz":
        w0 = E.setdefault("peso0", rede.peso_total)  # a referência: quando passou de --gamma-desde
        return args.gamma * (rede.peso_total / w0) ** args.gamma_expoente
    anterior = E.get("gamma_atual", args.gamma)

    def tam_medio(gm):
        part = agrupar(rede.g, gm, 1)
        n = len(set(part.values()))
        return len(part) / n if n else float("inf")
    lo, hi = math.log(0.2), math.log(50.0)
    for _ in range(12):                            # tamanho médio cai quando gamma sobe
        meio = (lo + hi) / 2
        if tam_medio(math.exp(meio)) > args.tamanho_alvo:
            lo = meio
        else:
            hi = meio
    alvo = math.exp((lo + hi) / 2)
    teto = args.gamma_passo_max
    return min(max(alvo, anterior * (1 - teto)), anterior * (1 + teto))


def em_grupos(membros):
    """{vídeo: rótulo qualquer} -> {vídeo: id}, só grupos com 2+ vídeos, numerados do maior
    para o menor (como agrupar)."""
    por = defaultdict(set)
    for v, k in membros.items():
        por[k].add(v)
    grupos = sorted((c for c in por.values() if len(c) >= 2), key=lambda c: (-len(c), min(c)))
    return {v: k for k, c in enumerate(grupos) for v in c}


def leiden(gi, gamma, inicial=None, semente=0):
    try:
        import leidenalg
    except ImportError:
        raise SystemExit("--algoritmo leiden-quente precisa de: pip install leidenalg igraph")
    part = leidenalg.RBConfigurationVertexPartition(gi, weights="weight", resolution_parameter=gamma,
                                                    initial_membership=inicial)
    opt = leidenalg.Optimiser()
    opt.set_rng_seed(semente)
    opt.optimise_partition(part, n_iterations=-1)
    return part


def particao_fresca(rede, gamma, semente=0):
    """A clusterização do zero, no algoritmo escolhido (para a estabilidade do grafo final)."""
    if args.algoritmo == "louvain":
        com = nx.community.louvain_communities(rede.g, weight="weight", resolution=gamma, seed=semente)
        return {v: k for k, c in enumerate(com) if len(c) >= 2 for v in c}
    if not rede.arestas_ig:
        return {}
    part = leiden(rede.grafo_ig(), gamma, semente=semente)
    return em_grupos({rede.nomes[i]: m for i, m in enumerate(part.membership)})


def particionar(E, rede, gamma):
    """A clusterização do round. louvain: do zero (agrupar). leiden-quente: o Leiden começa
    dos grupos do round anterior (cada vídeo novo sozinho) e só muda o que melhora a
    qualidade; também roda do zero, e fica com o do zero se a qualidade dele for maior que a
    do quente por mais de --limiar-refazer. Devolve (partição, informações do round)."""
    if args.algoritmo == "louvain":
        return agrupar(rede.g, gamma, args.sementes_louvain), {}
    if not rede.arestas_ig:
        return {}, {}
    gi = rede.grafo_ig()
    fresco = leiden(gi, gamma)
    info = {"q_fresco": round(fresco.quality(), 4)}
    anterior = E.get("memb")
    if anterior is None:
        escolhido = fresco
        info["refeito"] = True
    else:
        rotulo, inicial = {}, []
        for v in rede.nomes:                          # rótulos 0..k-1; vídeo novo: um grupo só dele
            chave = ("antigo", anterior[v]) if v in anterior else ("novo", v)
            inicial.append(rotulo.setdefault(chave, len(rotulo)))
        quente = leiden(gi, gamma, inicial)
        qq, qf = quente.quality(), fresco.quality()
        refazer = qf > qq + args.limiar_refazer * abs(qq)
        escolhido = fresco if refazer else quente
        m_q = {rede.nomes[i]: m for i, m in enumerate(quente.membership)}
        m_f = {rede.nomes[i]: m for i, m in enumerate(fresco.membership)}
        _, ari_qf, _ = indices(m_q, m_f)
        info.update({"q_quente": round(qq, 4), "refeito": refazer,
                     "ARI_quente_fresco": None if ari_qf is None else round(ari_qf, 4)})
    E["memb"] = {rede.nomes[i]: m for i, m in enumerate(escolhido.membership)}
    return em_grupos(E["memb"]), info


def agrupar(g, gamma, sementes):
    """{vídeo: id do cluster} (só grupos com 2+ vídeos, numerados do maior para o menor)."""
    if not g.number_of_edges():
        return {}
    melhor = None
    for s in range(sementes):
        com = nx.community.louvain_communities(g, weight="weight", resolution=gamma, seed=s)
        q = nx.community.modularity(g, com, weight="weight", resolution=gamma) if sementes > 1 else 0
        if melhor is None or q > melhor[0]:
            melhor = (q, com)
    grupos = sorted((c for c in melhor[1] if len(c) >= 2), key=lambda c: (-len(c), min(c)))
    return {v: k for k, c in enumerate(grupos) for v in c}


# ---------------------------------------------------------------- eventos
def classificar(antiga, nova, n_novos, p, regra, com_union=None):
    """Compara a clusterização nova com a anterior. Devolve (eventos por cluster novo,
    dissolvidos). evento = {"novo": id, "tipo", "de": [ids antigos], "f", "g", "n"}.
    Regras de agora (padrão): Divide / Continue / Inside pela origem (f >= p); qualquer
    outro cluster é New. com_union=True: as antigas (Union, e New x Indefinido por `regra`)."""
    if com_union is None:
        com_union = args.com_union
    tam_antigo = Counter(antiga.values())
    membros = defaultdict(list)
    for v, k in nova.items():
        membros[k].append(v)
    n_antes = len(antiga)
    limiar_novo = max(0.0, p * (1 - n_novos / n_antes)) if n_antes else 0.0
    ev, origem = {}, defaultdict(list)
    for k in sorted(membros):
        ms = membros[k]
        inter = Counter(antiga[v] for v in ms if v in antiga)
        comp = sum(inter.values())
        f = {i: c / comp for i, c in inter.items()} if comp else {}
        gg = {i: c / tam_antigo[i] for i, c in inter.items()}
        base = {"novo": k, "n": len(ms), "em_comum": comp,
                "f": {i: round(x, 3) for i, x in sorted(f.items(), key=lambda x: -x[1])[:3]},
                "g": {i: round(x, 3) for i, x in sorted(gg.items(), key=lambda x: -x[1])[:3]}}
        inteiros = sorted((i for i, x in gg.items() if x >= p), key=lambda i: -tam_antigo[i])
        top = max(f, key=lambda i: (f[i], -i)) if f else None
        if com_union and len(inteiros) == 2:
            ev[k] = {**base, "tipo": "union", "de": inteiros}
        elif not com_union and len(inteiros) >= 2:
            # fusão: dois ou mais antigos quase inteiros (g >= p) dentro de N -> é algo novo
            ev[k] = {**base, "tipo": "new", "de": inteiros, "fusao": True}
        elif top is not None and f[top] >= p:
            origem[top].append(k)
            ev[k] = {**base, "tipo": None, "de": [top], "g_origem": round(gg[top], 3)}
        elif not com_union:
            ev[k] = {**base, "tipo": "new", "de": [i for i, _ in inter.most_common(3)]}
        else:
            if regra == "normalizada":
                fora = (len(ms) - comp) / len(ms)
                novo = fora >= limiar_novo
            else:
                par = sum(c for _, c in inter.most_common(2))
                novo = par / len(ms) < p
            ev[k] = {**base, "tipo": "new" if novo else "indefinido", "de": [i for i, _ in inter.most_common(3)]}
    for i, ks in origem.items():
        for k in ks:
            if len(ks) >= 2:
                ev[k]["tipo"] = "divide"
            else:
                ev[k]["tipo"] = "continue" if ev[k]["g_origem"] >= p else "inside"
    usados = set(origem) | {i for e in ev.values() if e["tipo"] == "union" or e.get("fusao") for i in e["de"]}
    dissolvidos = sorted(set(tam_antigo) - usados)
    return ev, dissolvidos, limiar_novo


def chave_rotulo(r):
    return [int(x) for x in r.split(".")]


# ---------------------------------------------------------------- a simulação
def novo_estado(dia, base):
    return {"config": CONFIG, "rodada": 0, "particao": {}, "direcoes": {}, "filhos": Counter(), "n_new": 0,
            "nos": [{"id": 0, "rodada": 0, "video": id_semente(dia), "direcao": None}],
            "arestas": [], "atual": None, "no_atual": 0, "assistidos": [], "adicoes": [],
            "rodadas": [], "eventos": [], "fotos": [], "fim": None, "rotulos": {}}


def nova_direcao(E, rotulo, pai, alvo, tipo, no):
    E["direcoes"][rotulo] = {"rotulo": rotulo, "pai": pai, "alvo": alvo, "congelado": None, "status": "aberta",
                             "tipo": tipo, "criada": E["rodada"], "no_origem": no, "rodadas": 0,
                             "seguidos": 0, "fechada": None, "motivo": None}


def ativas(E):
    return [d for d in E["direcoes"].values() if d["status"] in ("aberta", "explorando")]


def foto(E, rede, eventos_por_cluster):
    """Resumo do round para a página: clusters (tamanho, direção, evento) e as ligações
    mais fortes entre clusters."""
    part = E["particao"]
    tam = Counter(part.values())
    rot = E["rotulos"]
    peso = Counter()
    for u, v, w in rede.g.edges(data="weight"):
        a, b = part.get(u), part.get(v)
        if a is not None and b is not None and a != b:
            peso[(min(a, b), max(a, b))] += w
    melhores = defaultdict(list)
    for (a, b), w in peso.items():
        melhores[a].append((w, a, b))
        melhores[b].append((w, a, b))
    arestas = {(a, b): w for lst in melhores.values() for w, a, b in sorted(lst, reverse=True)[:3]}
    return {"t": E["rodada"],
            "clusters": [{"id": k, "n": n, "rotulo": rot.get(k, ""),
                          "evento": (eventos_por_cluster.get(k) or {}).get("tipo", "inicial"),
                          "de": (eventos_por_cluster.get(k) or {}).get("de", [])}
                         for k, n in sorted(tam.items())],
            "arestas": [[a, b, round(w, 3)] for (a, b), w in sorted(arestas.items())],
            # o cluster de cada vídeo (-1: fora de cluster), na ordem dos nós do grafo
            "memb": [part.get(v, -1) for v in rede.g.nodes]}


def posicoes_dos_videos(E):
    """Uma posição fixa por vídeo para a página: o grafo final refeito (os mesmos vídeos, na
    mesma ordem), só com as 8 ligações mais fortes de cada vídeo, e um layout de forças
    (vídeos com mais comentaristas em comum ficam perto). Devolve (vídeos, posições 0..1,
    pares ligados)."""
    rede = Rede()
    for lote in E["adicoes"]:
        rede.adicionar(lote)
    nos = list(rede.g.nodes)
    idx = {v: i for i, v in enumerate(nos)}
    pares = set()
    for v in nos:
        viz = sorted(rede.g[v].items(), key=lambda x: (-x[1]["weight"], x[0]))[:8]
        for u, _ in viz:
            pares.add((min(idx[u], idx[v]), max(idx[u], idx[v])))
    pares = sorted(pares)
    pesos = [rede.g[nos[i]][nos[j]]["weight"] for i, j in pares]
    try:                                               # igraph (vem com o leidenalg): rápido
        import igraph
        random.seed(0)
        igraph.set_random_number_generator(random)
        gi = igraph.Graph(n=len(nos), edges=pares)
        xy = [tuple(p) for p in gi.layout_fruchterman_reingold(weights=pesos, niter=1000)]
    except ImportError:                                # sem igraph: networkx (mais lento)
        h = nx.Graph()
        h.add_nodes_from(range(len(nos)))
        h.add_weighted_edges_from((i, j, w) for (i, j), w in zip(pares, pesos))
        lay = nx.spring_layout(h, seed=0, iterations=150, weight="weight")
        xy = [tuple(lay[i]) for i in range(len(nos))]
    if not xy:
        return nos, [], []
    xs, ys = [p[0] for p in xy], [p[1] for p in xy]
    x0, x1, y0, y1 = min(xs), max(xs), min(ys), max(ys)
    pos = [[round((x - x0) / ((x1 - x0) or 1), 4), round((y - y0) / ((y1 - y0) or 1), 4)] for x, y in xy]
    return nos, pos, [list(p) for p in pares]


def proxima_direcao(E):
    abertas = sorted((d for d in ativas(E) if d["status"] == "aberta"), key=lambda d: chave_rotulo(d["rotulo"]))
    return abertas[0]["rotulo"] if abertas else None


def escolher_video(E, rede, d, listas):
    if d["alvo"] is not None:
        alvo = {v for v, k in E["particao"].items() if k == d["alvo"]}
    else:
        alvo = set(d["congelado"] or [])
    vistos = set(E["assistidos"])
    melhor = None
    for v in sorted(alvo):
        if v in vistos or v not in listas or v not in rede.g:
            continue
        lig = sum(w for u, w in ((u, a["weight"]) for u, a in rede.g[v].items()) if u in alvo)
        if melhor is None or lig > melhor[0]:
            melhor = (lig, v)
    return melhor[1] if melhor else None


def salvar(E):
    tmp = ESTADO + ".tmp"
    with open(tmp, "wb") as f:
        pickle.dump(E, f)
    os.replace(tmp, ESTADO)


def simular(dia, base, listas, info):
    os.makedirs(SAIDA, exist_ok=True)
    # a "impressão" dos dados: se as listas gravadas mudarem (caminhadas novas, outra leitura
    # dos CSVs), o estado salvo não vale mais
    import hashlib
    impressao = hashlib.md5(json.dumps([[v, listas[v]] for v in sorted(listas)]).encode()).hexdigest()
    rede = Rede()
    E = None
    if os.path.isfile(ESTADO) and not args.recomecar:
        with open(ESTADO, "rb") as f:
            E = pickle.load(f)
        if E.get("config") != CONFIG or E.get("dados") != impressao:
            print("  (estado.pkl é de outra configuração ou de outros dados gravados: começando do zero)")
            E = None
        else:
            for lote in E["adicoes"]:
                rede.adicionar(lote)
            if (E["fim"] or "").startswith("max_rodadas"):
                E["fim"] = None                       # parou pelo limite: o limite novo vale
            print(f"  continuando do round {E['rodada']} ({len(rede.tam):,} vídeos no grafo)", flush=True)
    if E is None:
        E = novo_estado(dia, base)
        E["dados"] = impressao
        lote = rede.adicionar(list(dict.fromkeys(base.get("videos", []))))
        E["adicoes"].append(lote)
        E["gamma_atual"] = gamma_da_rodada(E, rede)
        E["particao"], _ = particionar(E, rede, E["gamma_atual"])
        k_ini = sorted(set(E["particao"].values()))
        for i, k in enumerate(k_ini, 1):
            nova_direcao(E, str(i), None, k, "inicial", 0)
            E["rotulos"][k] = str(i)
        E["n_new"] = len(k_ini)
        E["fotos"].append(foto(E, rede, {}))
        E["rodadas"].append({"rodada": 0, "direcao": "", "video": id_semente(dia), "videos_grafo": len(rede.tam),
                             "novos_no_grafo": len(lote), "clusters": len(k_ini), "ARI_anterior": None,
                             "RI_anterior": None, "dissolvidos": 0, "gamma": round(E["gamma_atual"], 4), "segundos": 0})
        print(f"  round 0: γ {E['gamma_atual']:.2f}; {len(lote)} vídeos da rede inicial no grafo, {len(k_ini)} clusters -> direções "
              f"1..{len(k_ini)}", flush=True)
        salvar(E)
    while E["fim"] is None:
        if E["rodada"] >= args.max_rodadas:
            E["fim"] = f"max_rodadas ({args.max_rodadas})"
            break
        if E["atual"] is None or E["direcoes"][E["atual"]]["status"] != "explorando":
            prox = proxima_direcao(E)
            if prox is None:
                E["fim"] = "sem direções abertas"
                break
            E["atual"] = prox
            E["direcoes"][prox]["status"] = "explorando"
            E["no_atual"] = 0                         # uma caminhada nova parte da semente
        d = E["direcoes"][E["atual"]]
        vid = escolher_video(E, rede, d, listas)
        if vid is None:
            d.update(status="sem_saida", fechada=E["rodada"], motivo="nenhum vídeo clicável no cluster")
            E["atual"] = None
            salvar(E)
            continue
        t0 = time.time()
        E["rodada"] += 1
        t = E["rodada"]
        E["assistidos"].append(vid)
        no = {"id": len(E["nos"]), "rodada": t, "video": vid, "direcao": d["rotulo"]}
        E["arestas"].append({"de": E["no_atual"], "para": no["id"], "rotulo": d["rotulo"],
                             "tipo": "salto" if E["no_atual"] == 0 and d["rodadas"] == 0 else "clique"})
        E["nos"].append(no)
        E["no_atual"] = no["id"]
        lote = rede.adicionar([vid] + listas[vid])
        E["adicoes"].append(lote)
        antiga = E["particao"]
        E["gamma_atual"] = gamma_da_rodada(E, rede)
        nova, info_alg = particionar(E, rede, E["gamma_atual"])
        ev, dissolvidos, limiar = classificar(antiga, nova, len(lote), args.p, args.regra_novo)
        ri, ari, _ = indices(antiga, nova)
        # ---- as direções seguem os eventos
        por_antigo = defaultdict(list)
        for k, e in ev.items():
            for i in e["de"]:
                if e["tipo"] in ("continue", "inside", "divide", "union"):
                    por_antigo[i].append(k)
        dono = {dd["alvo"]: dd for dd in ativas(E) if dd["alvo"] is not None}
        nome = lambda i: E["rotulos"].get(i, f"(cluster {i} sem direção)")  # noqa: E731
        for e in ev.values():
            e["de_direcoes"] = [nome(i) for i in e["de"]]
        atual_vai = E["atual"]
        for k, e in sorted(ev.items()):
            if e["tipo"] == "union":
                a, b = e["de"]                         # a = o maior antigo
                da, db = dono.get(a), dono.get(b)
                pai = da or db
                if pai is None:
                    continue                           # dois clusters sem direção: nada a seguir
                E["filhos"][pai["rotulo"]] += 1
                rot = f"{pai['rotulo']}.{E['filhos'][pai['rotulo']]}"
                nova_direcao(E, rot, pai["rotulo"], k, "union", no["id"])
                for dd, st in ((da, "unida"), (db, "largada")) if da else ((db, "unida"),):
                    if dd is not None:
                        if atual_vai == dd["rotulo"]:
                            atual_vai = rot
                        dd.update(status=st, fechada=t, motivo=f"union de {' e '.join(e['de_direcoes'])} -> {rot}",
                                  alvo=None)
                e["direcao"] = rot
            elif e["tipo"] == "new":
                E["n_new"] += 1
                rot = str(E["n_new"])
                nova_direcao(E, rot, None, k, "new", 0)
                e["direcao"] = rot
                if e.get("fusao"):                     # os antigos fundidos nele: nada se perde
                    for i in e["de"]:
                        dd = dono.get(i)
                        if dd is not None and dd["status"] in ("aberta", "explorando"):
                            if atual_vai == dd["rotulo"]:
                                atual_vai = rot
                            dd.update(status="absorvida", fechada=t, alvo=None,
                                      motivo=f"fundida com {' e '.join(e['de_direcoes'])} no New {rot}")
        for i, ks in por_antigo.items():
            dd = dono.get(i)
            if dd is None or dd["status"] not in ("aberta", "explorando"):
                continue
            tipos = {ev[k]["tipo"] for k in ks}
            if "divide" in tipos:
                filhos = sorted((k for k in ks if ev[k]["tipo"] == "divide"), key=lambda k: -ev[k]["n"])
                seguir = nova.get(vid)
                rots = []
                for k in filhos:
                    E["filhos"][dd["rotulo"]] += 1
                    rot = f"{dd['rotulo']}.{E['filhos'][dd['rotulo']]}"
                    nova_direcao(E, rot, dd["rotulo"], k, "divide", no["id"])
                    ev[k]["direcao"] = rot
                    rots.append((k, rot))
                if atual_vai == dd["rotulo"]:
                    atual_vai = next((r for k, r in rots if k == seguir), rots[0][1])
                dd.update(status="dividida", fechada=t, motivo=f"divide -> {', '.join(r for _, r in rots)}", alvo=None)
            else:
                cont = [k for k in ks if ev[k]["tipo"] in ("continue", "inside")]
                if cont:
                    dd["alvo"] = cont[0]
                    ev[cont[0]]["direcao"] = dd["rotulo"]
        for i in dissolvidos:
            dd = dono.get(i)
            if dd is not None and dd["status"] in ("aberta", "explorando"):
                dd["congelado"] = sorted(v for v, k in antiga.items() if k == i)
                dd["alvo"] = None
                dd["dissolvido_em"] = t
        # ---- o nome de cada cluster novo: o da direção que o segue, senão o herdado do antigo
        rot_novo = {}
        for k, e in ev.items():
            if e.get("direcao"):
                rot_novo[k] = e["direcao"]
            elif e["tipo"] in ("continue", "inside") and e["de"][0] in E["rotulos"]:
                rot_novo[k] = E["rotulos"][e["de"][0]]
        for dd in ativas(E):
            if dd["alvo"] is not None:
                rot_novo[dd["alvo"]] = dd["rotulo"]
        E["rotulos"] = rot_novo
        # ---- a direção explorada: continua, troca de nome (divide/union) ou acaba por r
        E["particao"] = nova
        if atual_vai != E["atual"]:
            E["direcoes"][atual_vai]["status"] = "explorando"
            E["atual"] = atual_vai
        da = E["direcoes"][E["atual"]]
        da["rodadas"] += 1
        da["seguidos"] = da["seguidos"] + 1 if atual_vai == d["rotulo"] else 1
        if da["seguidos"] >= args.r:
            da.update(status="feita", fechada=t, motivo=f"{args.r} rounds seguidos sem dividir nem unir")
            E["atual"] = None
        for k, e in ev.items():
            E["eventos"].append({"rodada": t, **e})
        cont = Counter("new (fusão)" if e.get("fusao") else e["tipo"] for e in ev.values())
        E["rodadas"].append({"rodada": t, "direcao": d["rotulo"], "video": vid, "videos_grafo": len(rede.tam),
                             "novos_no_grafo": len(lote), "clusters": len(set(nova.values())),
                             "ARI_anterior": None if ari is None else round(ari, 4),
                             "RI_anterior": None if ri is None else round(ri, 4),
                             **{f"n_{x}": cont.get(x, 0) for x in
                                ("continue", "inside", "divide", "union", "new", "indefinido")},
                             "n_new": cont.get("new", 0) + cont.get("new (fusão)", 0),
                             "n_fusoes": cont.get("new (fusão)", 0),
                             "dissolvidos": len(dissolvidos), "limiar_new": round(limiar, 3),
                             "direcoes_abertas": sum(1 for x in ativas(E) if x["status"] == "aberta"),
                             "gamma": round(E["gamma_atual"], 4), **info_alg,
                             "segundos": round(time.time() - t0, 1)})
        E["fotos"].append(foto(E, rede, ev))
        resumo = ", ".join(f"{x} {n}" for x, n in cont.most_common())
        print(f"  round {t}: {d['rotulo']} -> {vid} (+{len(lote)}; grafo {len(rede.tam):,}); "
              f"{len(set(nova.values()))} clusters [{resumo}]"
              + (f"; dissolvidos {len(dissolvidos)}" if dissolvidos else "")
              + ("" if ari is None else f"; ARI {ari:.2f}") + f"; γ {E['gamma_atual']:.2f}"
              + ("" if "q_quente" not in info_alg else
                 (" [Leiden do zero]" if info_alg["refeito"] else "")
                 + f"; quente x zero {info_alg['ARI_quente_fresco']:.2f}") + f" ({time.time() - t0:.0f} s)",
              flush=True)
        salvar(E)
    salvar(E)
    print(f"  fim: {E['fim']} (round {E['rodada']})", flush=True)
    return E, rede


# ---------------------------------------------------------------- estabilidade do grafo final
def _sorteio(rep, videos, fila, gamma_final):
    todos = sorted({x for v in videos for x in aut(v)})
    fora = set(random.Random(rep).sample(todos, int(0.2 * len(todos))))
    r = Rede()
    _aut_sub = {v: aut(v) - fora for v in videos}
    for v in videos:                                     # mesma ordem, sem os autores tirados
        _aut[v] = _aut_sub[v]
    r.adicionar(videos)
    fila.put(particao_fresca(r, gamma_final))


def estabilidade(E, rede):
    linhas = []
    parts = []
    for s in range(5):
        parts.append(particao_fresca(rede, E.get("gamma_atual", args.gamma), semente=s))
        print(f"  estabilidade: semente {s + 1}/5", flush=True)
    for a, b in combinations(range(len(parts)), 2):
        ri, ari, n = indices(parts[a], parts[b])
        linhas.append({"teste": "semente", "nivel": f"{'Louvain' if args.algoritmo == 'louvain' else 'Leiden'} (do zero), entre sementes", "ARI": round(ari, 4), "RI": round(ri, 4), "n": n})
    final = E["particao"]
    videos = list(rede.ordem)
    del parts
    gc.collect()
    ctx = multiprocessing.get_context("fork")
    for rep in range(args.reps):
        fila = ctx.Queue()
        filho = ctx.Process(target=_sorteio, args=(rep, videos, fila, E.get("gamma_atual", args.gamma)))
        filho.start()
        res = None
        while filho.is_alive() or not fila.empty():
            try:
                res = fila.get(timeout=5)
                break
            except Exception:
                continue
        filho.join()
        if res is None:
            print(f"  sorteio {rep + 1}: o processo morreu (código {filho.exitcode}); parando os sorteios", flush=True)
            break
        ri, ari, n = indices(final, res)
        linhas.append({"teste": "comentaristas", "nivel": "-20%", "ARI": round(ari, 4), "RI": round(ri, 4), "n": n})
        print(f"  estabilidade: sorteio sem 20% dos comentaristas {rep + 1}/{args.reps}: ARI {ari:.2f}", flush=True)
    with open(os.path.join(SAIDA, "estabilidade.csv"), "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, ["teste", "nivel", "ARI", "RI", "n"])
        w.writeheader()
        w.writerows(linhas)
    return linhas


# ---------------------------------------------------------------- saídas
def escrever_csvs(E, info):
    def csv_de(nome, linhas, campos=None):
        if not linhas:
            return
        campos = campos or list(dict.fromkeys(k for l in linhas for k in l))
        with open(os.path.join(SAIDA, nome), "w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, campos, extrasaction="ignore")
            w.writeheader()
            w.writerows(linhas)
    csv_de("rodadas.csv", E["rodadas"])
    csv_de("eventos.csv", [{**e, "de": "/".join(map(str, e["de"])),
                            "de_direcoes": "/".join(e.get("de_direcoes", [])), "f": json.dumps(e["f"]),
                            "g": json.dumps(e["g"])} for e in E["eventos"]])
    csv_de("direcoes.csv", [{k: v for k, v in d.items() if k != "congelado"}
                            for d in sorted(E["direcoes"].values(), key=lambda d: chave_rotulo(d["rotulo"]))])
    with open(os.path.join(SAIDA, "videos.csv"), "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["video_id", "cluster_final", "titulo", "canal", "assistido_na_simulacao"])
        vistos = set(E["assistidos"])
        for v, k in sorted(E["particao"].items(), key=lambda x: (x[1], x[0])):
            t, c = info.get(v, ("", ""))
            w.writerow([v, k, t, c, v in vistos])


def resumo(E):
    tipos = Counter("new (fusão)" if e.get("fusao") else e["tipo"] for e in E["eventos"])
    status = Counter(d["status"] for d in E["direcoes"].values())
    diss = sum(r.get("dissolvidos", 0) for r in E["rodadas"])
    aris = [r["ARI_anterior"] for r in E["rodadas"] if r.get("ARI_anterior") is not None]
    print(f"\nrounds: {E['rodada']}; direções: {len(E['direcoes'])} ({', '.join(f'{s} {n}' for s, n in status.most_common())})")
    print(f"eventos: {', '.join(f'{t} {n}' for t, n in tipos.most_common())}; clusters dissolvidos: {diss}")
    if aris:
        print(f"ARI round a round (nova x anterior): média {sum(aris) / len(aris):.2f}, mínimo {min(aris):.2f}")
    qf = [r for r in E["rodadas"] if r.get("ARI_quente_fresco") is not None]
    if qf:
        print(f"Leiden quente x do zero: ARI médio {sum(r['ARI_quente_fresco'] for r in qf) / len(qf):.2f}; "
              f"do zero escolhido em {sum(1 for r in qf if r.get('refeito'))} de {len(qf)} rounds")


def escrever_html(E, info, estab):
    titulos = {}
    for n in E["nos"]:
        if isinstance(n["video"], dict):              # estados antigos: a semente inteira
            n["video"] = n["video"].get("video_id")
        if n["video"]:
            titulos[n["video"]] = info.get(n["video"], (n["video"], ""))
    # os vídeos de cada cluster no último round (os 8 mais ligados não dá sem o grafo: os 8 primeiros)
    finais = defaultdict(list)
    for v, k in E["particao"].items():
        finais[k].append(v)
    exemplos = {k: [[v] + list(info.get(v, (v, ""))) for v in sorted(vs, key=lambda v: (v not in titulos, v))[:8]]
                for k, vs in finais.items()}
    tem_memb = all("memb" in f for f in E["fotos"])
    vids, vpos, vlig = posicoes_dos_videos(E) if tem_memb else ([], [], [])
    assistidos = set(E["assistidos"])
    dados_videos = {"ids": vids, "pos": vpos, "lig": vlig,
                    "info": [list(info.get(v, ("", ""))) for v in vids],
                    "assistido": [1 if v in assistidos else 0 for v in vids]}
    dados = {"config": E["config"], "fim": E["fim"], "nos": E["nos"], "arestas": E["arestas"], "videos": dados_videos,
             "direcoes": [{k: v for k, v in d.items() if k != "congelado"} for d in E["direcoes"].values()],
             "rodadas": E["rodadas"], "fotos": E["fotos"], "eventos": E["eventos"],
             "titulos": titulos, "exemplos": exemplos, "estabilidade": estab or []}
    with open(os.path.join(SAIDA, "simulacao.html"), "w", encoding="utf-8") as f:
        f.write(PAGINA.replace("__DADOS__", json.dumps(dados, ensure_ascii=False).replace("</", "<\\/")))


PAGINA = r"""<!doctype html>
<html lang="pt-BR"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Simulação por eventos</title>
<style>
:root{--bg:#f7f7f5;--painel:#fff;--texto:#1d1d1f;--fraco:#6b6b70;--linha:#e3e3e0;--acento:#2f6fdf;
--continue:#9aa3b2;--inside:#2a78d6;--divide:#d69a2a;--union:#b05ad6;--new:#2aa876;--indefinido:#1d1d1f;--inicial:#7aa7ff}
@media (prefers-color-scheme:dark){:root:not([data-theme="light"]){--bg:#141416;--painel:#1e1e21;--texto:#ececef;
--fraco:#9a9aa2;--linha:#2e2e33;--acento:#7aa7ff;--indefinido:#ececef}}
:root[data-theme="dark"]{--bg:#141416;--painel:#1e1e21;--texto:#ececef;--fraco:#9a9aa2;--linha:#2e2e33;--acento:#7aa7ff;--indefinido:#ececef}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--texto);font:13px/1.45 system-ui,sans-serif}
header{padding:12px 16px;border-bottom:1px solid var(--linha);background:var(--painel)}
h1{font-size:16px;margin:0}.sub{color:var(--fraco);font-size:12px}
.tempo{display:flex;gap:10px;align-items:center;padding:10px 16px;background:var(--painel);border-bottom:1px solid var(--linha);flex-wrap:wrap}
.tempo input[type=range]{flex:1;min-width:160px}button{font:inherit;border:1px solid var(--linha);background:transparent;color:var(--texto);border-radius:6px;padding:4px 10px;cursor:pointer}
main{display:grid;grid-template-columns:1fr 1fr;gap:12px;padding:12px 16px}
@media (max-width:900px){main{grid-template-columns:1fr}}
section{background:var(--painel);border:1px solid var(--linha);border-radius:10px;padding:10px;min-width:0}
h2{font-size:13px;margin:0 0 6px}svg{width:100%;display:block}
.leg span{display:inline-flex;align-items:center;gap:4px;margin-right:10px;font-size:11px;color:var(--fraco)}
.leg i{width:10px;height:10px;border-radius:50%;display:inline-block}
table{border-collapse:collapse;width:100%;font-size:11.5px}td,th{border-bottom:1px solid var(--linha);padding:3px 5px;text-align:left;vertical-align:top}
.rolar{max-height:300px;overflow:auto}.full{grid-column:1/-1}.num{font-variant-numeric:tabular-nums}
button.on{background:var(--acento);border-color:var(--acento);color:#fff}
.legc{cursor:pointer}.legc.off{opacity:.35}
.tip{position:fixed;pointer-events:none;background:var(--painel);border:1px solid var(--linha);border-radius:6px;padding:6px 8px;font-size:12px;max-width:360px;display:none;z-index:9}
</style></head><body>
<header><h1>Simulação do critério por eventos de cluster</h1><div class="sub" id="sub"></div></header>
<div class="tempo"><button id="play">▶</button><span>round</span><input type="range" id="t" min="0" value="0"><b id="tlabel" class="num"></b><span id="tinfo" class="sub"></span></div>
<main>
<section><h2>Grafo da caminhada <span class="sub">(nó = round; aresta = clique; tracejado = direção ainda não explorada)</span></h2><svg id="gw"></svg>
<div class="leg" id="legw"></div></section>
<section><h2>Grafo dos vídeos <span class="sub" id="gvsub"></span></h2>
<div style="display:flex;gap:6px;align-items:center;margin-bottom:6px;flex-wrap:wrap"><button id="bvid">vídeos</button><button id="bclu">clusters</button>
<label class="sub" id="lliga"><input type="checkbox" id="cliga"> ligações mais fortes</label><span class="sub" id="selinfo"></span></div>
<canvas id="cv" style="width:100%;height:460px;display:block;cursor:crosshair"></canvas><svg id="gv"></svg>
<div class="leg" id="legv"></div><div id="det" class="sub"></div></section>
<section><h2>Eventos ao longo dos rounds</h2><svg id="ge" height="190"></svg><div class="leg" id="lege"></div></section>
<section><h2>Estabilidade</h2><svg id="gs" height="150"></svg><div id="tabs"></div></section>
<section class="full"><h2>Direções</h2><div class="rolar"><table id="tdir"></table></div></section>
<section class="full"><h2>Eventos do round</h2><div class="rolar"><table id="tev"></table></div></section>
</main><div class="tip" id="tip"></div>
<script>
const D = __DADOS__;
const cor = t => getComputedStyle(document.documentElement).getPropertyValue('--' + t).trim() || '#999';
const TIPOS = ['continue','inside','divide','union','new','indefinido'];
const NS = 'http://www.w3.org/2000/svg';
function el(tag, at, pai){const e=document.createElementNS(NS,tag);for(const k in at)e.setAttribute(k,at[k]);if(pai)pai.appendChild(e);return e}
const tip = document.getElementById('tip');
function dica(e, html){tip.innerHTML=html;tip.style.display='block';tip.style.left=Math.min(e.clientX+12,innerWidth-370)+'px';tip.style.top=(e.clientY+12)+'px'}
function semDica(){tip.style.display='none'}
const esc = s => String(s??'').replace(/[&<>"]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));
const titulo = v => (D.titulos[v]||[v])[0] || v;
const cfg = D.config;
document.getElementById('sub').textContent = `dia ${cfg.dia} · ${cfg.algoritmo==='leiden-quente' ? 'Leiden com partida quente' : 'Louvain'} · p = ${cfg.p} · r = ${cfg.r} · γ = ${cfg.gamma_modo==='fixo' ? cfg.gamma : cfg.gamma_modo + (cfg.gamma_modo==='raiz' ? ' (γ0 ' + cfg.gamma + ', expoente ' + cfg.gamma_expoente + ')' : ' (alvo ' + cfg.tamanho_alvo + ' vídeos/cluster)')} · ${cfg.com_union ? 'regras antigas (Union; New: ' + cfg.regra_novo + ')' : 'regras: Divide / Continue / Inside, o resto é New'} · ${D.rodadas.length-1} rounds · fim: ${D.fim||'em andamento'}`;
const PRESENTES = TIPOS.filter(t => D.eventos.some(e => e.tipo === t));
for (const [id, tipos] of [['legv',['inicial',...PRESENTES]],['lege',PRESENTES]]) document.getElementById(id).innerHTML = tipos.map(t=>`<span><i style="background:${cor(t)}"></i>${t}</span>`).join('');
document.getElementById('legw').innerHTML = ['aberta','feita','sem_saida','dividida','unida','largada','absorvida'].filter(s=>D.direcoes.some(d=>d.status===s)).map(s=>`<span>${s}: ${D.direcoes.filter(d=>d.status===s).length}</span>`).join('');
const T = document.getElementById('t'); T.max = D.rodadas.length - 1;

// ---- grafo da caminhada: cada caminhada (saída da semente) é uma fileira; x = round
const fileira = {}; let nFil = 0, col = {};
for (const a of D.arestas) { if (a.de === 0) { fileira[a.para] = nFil++; } else fileira[a.para] = fileira[a.de]; }
function desenharCaminhada(t){
  const svg = document.getElementById('gw'); svg.innerHTML='';
  const W = svg.clientWidth || 600, H = Math.max(160, 18*nFil + 40); svg.setAttribute('height', H);
  const maxT = Math.max(1, D.rodadas.length-1), x = r => 30 + (W-50)*r/maxT, y = f => 24 + 18*f;
  const pos = {0:[14, H/2]};
  for (const n of D.nos) if (n.id) pos[n.id] = [x(n.rodada), y(fileira[n.id])];
  for (const a of D.arestas) { const nb = D.nos[a.para]; if (nb.rodada > t) continue;
    const [x1,y1]=pos[a.de], [x2,y2]=pos[a.para];
    const l = el('line',{x1,y1,x2,y2,stroke:a.tipo==='salto'?cor('linha'):cor('acento'),'stroke-width':a.tipo==='salto'?1:1.6},svg);
    l.addEventListener('mousemove',e=>dica(e,`<b>${esc(a.rotulo)}</b> (${a.tipo})`)); l.addEventListener('mouseleave',semDica); }
  for (const d of D.direcoes) { if (d.criada > t) continue; const fech = d.fechada!=null && d.fechada <= t;
    const st = fech ? d.status : (d.status==='explorando' || (d.fechada!=null && d.fechada>t) ? 'aberta' : d.status);
    if (st !== 'aberta' && st !== 'sem_saida') continue; const [x1,y1] = pos[d.no_origem] || pos[0];
    const l = el('line',{x1,y1,x2:x1+14,y2:y1-10,stroke:st==='sem_saida'?'#d6452a':cor('fraco'),'stroke-dasharray':'3 3'},svg);
    l.addEventListener('mousemove',e=>dica(e,`direção <b>${esc(d.rotulo)}</b>: ${st}${d.motivo?'<br>'+esc(d.motivo):''}`)); l.addEventListener('mouseleave',semDica); }
  for (const n of D.nos) { if (n.rodada > t) continue; const [cx,cy] = pos[n.id];
    const c = el('circle',{cx,cy,r:n.id?3.5:6,fill:n.id?(n.rodada===t?'#d6452a':cor('acento')):cor('texto')},svg);
    c.addEventListener('mousemove',e=>dica(e,n.id?`round ${n.rodada} · direção <b>${esc(n.direcao)}</b><br>${esc(titulo(n.video))}`:`semente<br>${esc(titulo(n.video))}`)); c.addEventListener('mouseleave',semDica); }
}

// ---- grafo dos vídeos (nível de cluster): força simples, posições herdadas do round anterior
let posAnt = {};
function desenharVideos(t, iters=160){
  const F = D.fotos[t]; const svg = document.getElementById('gv'); svg.innerHTML='';
  const W = svg.clientWidth || 600, H = 380; svg.setAttribute('height', H);
  const ant = t ? D.fotos[t-1] : null, posPrev = posAnt[t-1] || {};
  const nos = F.clusters.map(c=>{ let p = posPrev[c.id];
    if (!p && c.de && c.de.length && posPrev[c.de[0]]) { const q = posPrev[c.de[0]]; p = [q[0]+Math.random()*20-10, q[1]+Math.random()*20-10]; }
    if (!p) p = [W/2+Math.random()*80-40, H/2+Math.random()*80-40];
    return {...c, x:p[0], y:p[1], rad: 4+Math.sqrt(c.n)*1.1}; });
  const idx = Object.fromEntries(nos.map((n,i)=>[n.id,i]));
  const ars = F.arestas.filter(a=>a[0] in idx && a[1] in idx); const wmax = Math.max(...ars.map(a=>a[2]), 1e-9);
  for (let it=0; it<iters; it++){ const k = 0.06*(1-it/iters);
    for (let i=0;i<nos.length;i++) for (let j=i+1;j<nos.length;j++){ const a=nos[i], b=nos[j];
      let dx=b.x-a.x, dy=b.y-a.y, d=Math.hypot(dx,dy)||1, m=a.rad+b.rad+6, f=(m*m*4)/(d*d)*k*2; dx/=d; dy/=d; a.x-=dx*f; a.y-=dy*f; b.x+=dx*f; b.y+=dy*f; }
    for (const [u,v,w] of ars){ const a=nos[idx[u]], b=nos[idx[v]]; const dx=b.x-a.x, dy=b.y-a.y; const f=k*0.05*(w/wmax);
      a.x+=dx*f; a.y+=dy*f; b.x-=dx*f; b.y-=dy*f; }
    for (const n of nos){ n.x += (W/2-n.x)*k*0.05; n.y += (H/2-n.y)*k*0.05;
      n.x=Math.max(n.rad+2,Math.min(W-n.rad-2,n.x)); n.y=Math.max(n.rad+2,Math.min(H-n.rad-2,n.y)); } }
  posAnt[t] = Object.fromEntries(nos.map(n=>[n.id,[n.x,n.y]]));
  for (const [u,v,w] of ars){ const a=nos[idx[u]], b=nos[idx[v]]; el('line',{x1:a.x,y1:a.y,x2:b.x,y2:b.y,stroke:cor('linha'),'stroke-width':0.5+2.5*w/wmax},svg); }
  const ultimo = t === D.fotos.length-1;
  for (const n of nos){ const c = el('circle',{cx:n.x,cy:n.y,r:n.rad,fill:cor(n.evento),'fill-opacity':0.85,stroke:n.rotulo?cor('texto'):'none','stroke-width':1.2},svg);
    if (n.rotulo) { const tx = el('text',{x:n.x,y:n.y-n.rad-3,'text-anchor':'middle','font-size':10,fill:cor('texto')},svg); tx.textContent=n.rotulo; }
    c.addEventListener('mousemove',e=>dica(e,`cluster ${n.id} · ${n.n} vídeos<br>evento: <b>${n.evento}</b>${n.de&&n.de.length?' de '+n.de.join(', '):''}${n.rotulo?'<br>direção '+esc(n.rotulo):''}`));
    c.addEventListener('mouseleave',semDica);
    c.addEventListener('click',()=>{ const ex = ultimo ? (D.exemplos[n.id]||[]) : [];
      document.getElementById('det').innerHTML = `<b>cluster ${n.id}</b> (${n.n} vídeos)` + (ex.length ? '<br>' + ex.map(([v,ti,ca])=>`${esc(ti||v)} <span class="sub">${esc(ca)}</span>`).join('<br>') : (ultimo?'':' · exemplos de vídeos só no último round')); }); }
}

// ---- grafo dos vídeos, vídeo a vídeo: posição fixa (layout do grafo final), cor = cluster do round
const V = D.videos; const temVid = V && V.ids && V.ids.length && D.fotos.every(f => f.memb);
let modo = temVid ? 'videos' : 'clusters', selecionado = null;
const entrada = new Array(temVid ? V.ids.length : 0).fill(0);
if (temVid) { let ant = 0; D.fotos.forEach((f, t) => { for (let i = ant; i < f.memb.length; i++) entrada[i] = t; ant = Math.max(ant, f.memb.length); }); }
function corRotulo(r){ if (!r) return '#a9a9ad'; let h = 0; for (const c of r) h = (h*31 + c.charCodeAt(0)) >>> 0;
  return `hsl(${(h*137.508)%360},${55+h%25}%,${42+(h>>3)%16}%)`; }
let pontos = [];
function desenharVideosPontos(t){
  const cv = document.getElementById('cv'), F = D.fotos[t], dpr = devicePixelRatio || 1;
  const W = cv.clientWidth || 600, H = 460; cv.width = W*dpr; cv.height = H*dpr; const g = cv.getContext('2d'); g.scale(dpr, dpr);
  g.clearRect(0,0,W,H);
  const rot = {}; for (const c of F.clusters) rot[c.id] = c.rotulo || ('c' + c.id);
  const m = F.memb, n = m.length, pad = 12, X = i => pad + V.pos[i][0]*(W-2*pad), Y = i => pad + V.pos[i][1]*(H-2*pad);
  if (document.getElementById('cliga').checked) { g.strokeStyle = cor('linha'); g.lineWidth = 0.5; g.beginPath();
    for (const [a,b] of V.lig) if (a < n && b < n) { g.moveTo(X(a),Y(a)); g.lineTo(X(b),Y(b)); } g.stroke(); }
  pontos = [];
  const ordem = [...Array(n).keys()].sort((a,b)=>(m[a]>=0)-(m[b]>=0));
  for (const i of ordem) { const k = m[i], r = k >= 0 ? rot[k] : null; const x = X(i), y = Y(i);
    const apagado = selecionado !== null && r !== selecionado;
    g.globalAlpha = apagado ? 0.12 : (k >= 0 ? 0.9 : 0.5);
    g.fillStyle = k >= 0 ? corRotulo(r) : cor('linha');
    const novo = entrada[i] === t && t > 0, rad = novo ? 4.2 : (k >= 0 ? 3 : 2);
    g.beginPath(); g.arc(x, y, rad, 0, 7); g.fill();
    if (novo && !apagado) { g.globalAlpha = 1; g.strokeStyle = cor('texto'); g.lineWidth = 1; g.stroke(); }
    pontos.push([x, y, i, r]); }
  g.globalAlpha = 1;
  const r0 = D.rodadas[t]; const iv = r0 && V.ids.indexOf(r0.video);
  if (t > 0 && iv >= 0 && iv < n) { g.strokeStyle = '#d6452a'; g.lineWidth = 2.2; g.beginPath(); g.arc(X(iv), Y(iv), 8, 0, 7); g.stroke(); }
  // legenda: os maiores clusters do round
  const tam = {}; for (const k of m) if (k >= 0) tam[rot[k]] = (tam[rot[k]]||0) + 1;
  const top = Object.entries(tam).sort((a,b)=>b[1]-a[1]);
  document.getElementById('legv').innerHTML = top.slice(0, 24).map(([r,c])=>`<span class="legc${selecionado!==null&&selecionado!==r?' off':''}" data-r="${esc(r)}"><i style="background:${corRotulo(r)}"></i>${esc(r)} (${c})</span>`).join('') + (top.length > 24 ? `<span>+${top.length-24} clusters</span>` : '');
  for (const s of document.querySelectorAll('#legv .legc')) s.onclick = () => { selecionado = selecionado === s.dataset.r ? null : s.dataset.r; ir(T.value); };
  const fora = m.filter(k=>k<0).length;
  document.getElementById('selinfo').textContent = selecionado !== null ? `mostrando só o cluster ${selecionado} (clique de novo para ver todos)` : '';
  document.getElementById('gvsub').textContent = `(cada ponto é um vídeo; posição fixa = layout do grafo final, perto = comentaristas em comum; cor = cluster neste round; contorno = entrou neste round; anel vermelho = o vídeo assistido; ${n} vídeos, ${fora} fora de cluster)`;
}
(function(){ const cv = document.getElementById('cv');
  const achar = e => { const r = cv.getBoundingClientRect(), x = e.clientX - r.left, y = e.clientY - r.top; let melhor = null, d = 64;
    for (const p of pontos) { const dd = (p[0]-x)**2 + (p[1]-y)**2; if (dd < d) { d = dd; melhor = p; } } return melhor; };
  cv.addEventListener('mousemove', e => { const p = achar(e); if (!p) return semDica(); const i = p[2], inf = V.info[i];
    dica(e, `<b>${esc(inf[0] || V.ids[i])}</b><br>${esc(inf[1]||'')}<br>cluster: <b>${esc(p[3] || 'nenhum')}</b> · entrou no round ${entrada[i]}${V.assistido[i] ? ' · assistido na simulação' : ''}`); });
  cv.addEventListener('mouseleave', semDica);
  cv.addEventListener('click', e => { const p = achar(e); selecionado = p && p[3] && selecionado !== p[3] ? p[3] : null; ir(T.value); });
})();
function trocarModo(m){ modo = m; document.getElementById('bvid').classList.toggle('on', m==='videos'); document.getElementById('bclu').classList.toggle('on', m==='clusters');
  document.getElementById('cv').style.display = m==='videos' ? 'block' : 'none'; document.getElementById('gv').style.display = m==='clusters' ? 'block' : 'none';
  document.getElementById('lliga').style.display = m==='videos' ? '' : 'none'; document.getElementById('det').textContent = ''; ir(T.value); }
document.getElementById('bvid').onclick = () => temVid ? trocarModo('videos') : alert('Esta simulação foi feita antes desta versão: rode de novo (--recomecar) para ver os vídeos.');
document.getElementById('bclu').onclick = () => trocarModo('clusters');
document.getElementById('cliga').onchange = () => ir(T.value);

// ---- eventos por round (barras empilhadas) e estabilidade
function desenharEventos(t){
  const svg = document.getElementById('ge'); svg.innerHTML=''; const W = svg.clientWidth||600, H=190, R = D.rodadas.slice(1);
  if (!R.length) return; const tot = R.map(r=>TIPOS.reduce((s,k)=>s+(r['n_'+k]||0),0)); const mx = Math.max(...tot,1);
  const bw = (W-40)/R.length;
  R.forEach((r,i)=>{ let y = H-20; for (const k of TIPOS){ const h = (r['n_'+k]||0)/mx*(H-40); if(!h) continue;
    el('rect',{x:30+i*bw,y:y-h,width:Math.max(bw-0.5,0.5),height:h,fill:cor(k),opacity:r.rodada<=t?1:0.25},svg); y-=h; } });
  el('line',{x1:30,x2:W-10,y1:H-20,y2:H-20,stroke:cor('linha')},svg);
  const a = el('text',{x:30,y:12,'font-size':10,fill:cor('fraco')},svg); a.textContent = `máx. ${mx} clusters num round`;
  const d = R.reduce((s,r)=>s+(r.dissolvidos||0),0); const b = el('text',{x:W-10,y:12,'text-anchor':'end','font-size':10,fill:cor('fraco')},svg); b.textContent = `dissolvidos (total): ${d}`;
}
function desenharEstab(t){
  const svg = document.getElementById('gs'); svg.innerHTML=''; const W = svg.clientWidth||600, H=150;
  const R = D.rodadas.filter(r=>r.ARI_anterior!=null); const maxT = Math.max(1,D.rodadas.length-1);
  const x = r => 30+(W-40)*r/maxT, y = v => H-18-(H-30)*v;
  for (const v of [0,0.5,1]){ el('line',{x1:30,x2:W-10,y1:y(v),y2:y(v),stroke:cor('linha')},svg); const tx=el('text',{x:4,y:y(v)+3,'font-size':9,fill:cor('fraco')},svg); tx.textContent=v; }
  if (R.length){ el('polyline',{points:R.map(r=>x(r.rodada)+','+y(r.ARI_anterior)).join(' '),fill:'none',stroke:cor('acento'),'stroke-width':1.5},svg);
    el('line',{x1:x(t),x2:x(t),y1:10,y2:H-18,stroke:'#d6452a','stroke-dasharray':'2 3'},svg); }
  const l = el('text',{x:34,y:12,'font-size':10,fill:cor('fraco')},svg); l.textContent='ARI: clusterização do round x a do round anterior (vídeos em comum)' + (cfg.gamma_modo!=='fixo' ? '; laranja: γ (eixo à direita)' : '');
  const QF = D.rodadas.filter(r=>r.ARI_quente_fresco!=null);
  if (QF.length){ el('polyline',{points:QF.map(r=>x(r.rodada)+','+y(r.ARI_quente_fresco)).join(' '),fill:'none',stroke:cor('new'),'stroke-width':1.2,'stroke-dasharray':'3 2'},svg);
    const tq = el('text',{x:34,y:24,'font-size':10,fill:cor('new')},svg); tq.textContent='tracejado verde: Leiden quente x do zero (o quanto o resultado depende do caminho)'; }
  if (cfg.gamma_modo !== 'fixo') { const G = D.rodadas.filter(r=>r.gamma!=null); const gm = Math.max(...G.map(r=>r.gamma), 1e-9);
    el('polyline',{points:G.map(r=>x(r.rodada)+','+y(r.gamma/gm)).join(' '),fill:'none',stroke:cor('divide'),'stroke-width':1.5},svg);
    const tg = el('text',{x:W-10,y:y(1)+10,'text-anchor':'end','font-size':9,fill:cor('divide')},svg); tg.textContent = 'γ máx ' + gm.toFixed(2); }
  const E = D.estabilidade; const por = {};
  for (const e of E){ (por[e.teste+' '+e.nivel] = por[e.teste+' '+e.nivel] || []).push(e.ARI); }
  document.getElementById('tabs').innerHTML = E.length ? '<table><tr><th>grafo final</th><th>ARI médio</th><th>mín</th><th>n</th></tr>' + Object.entries(por).map(([k,v])=>`<tr><td>${esc(k)}</td><td class="num">${(v.reduce((a,b)=>a+b,0)/v.length).toFixed(2)}</td><td class="num">${Math.min(...v).toFixed(2)}</td><td class="num">${v.length}</td></tr>`).join('') + '</table>' : '<span class="sub">rode com --estabilidade para o ARI entre sementes e sem 20% dos comentaristas no grafo final</span>';
}
function tabelas(t){
  const ds = D.direcoes.filter(d=>d.criada<=t).sort((a,b)=>{const A=a.rotulo.split('.').map(Number),B=b.rotulo.split('.').map(Number);for(let i=0;i<Math.max(A.length,B.length);i++){if((A[i]??-1)!==(B[i]??-1))return (A[i]??-1)-(B[i]??-1)}return 0});
  document.getElementById('tdir').innerHTML = '<tr><th>direção</th><th>criada</th><th>por</th><th>status</th><th>rounds</th><th>motivo</th></tr>' + ds.map(d=>{ const fech = d.fechada!=null && d.fechada<=t;
    return `<tr><td><b>${esc(d.rotulo)}</b></td><td class="num">${d.criada}</td><td>${d.tipo}</td><td>${fech?d.status:(d.status==='explorando'||d.fechada!=null?'aberta':d.status)}</td><td class="num">${d.rodadas}</td><td>${fech?esc(d.motivo||''):''}${d.dissolvido_em!=null&&d.dissolvido_em<=t?' (cluster dissolvido no round '+d.dissolvido_em+')':''}</td></tr>`}).join('');
  const ev = D.eventos.filter(e=>e.rodada===t);
  document.getElementById('tev').innerHTML = ev.length ? '<tr><th>cluster novo</th><th>vídeos</th><th>evento</th><th>de (direções)</th><th>f (fração do novo)</th><th>g (fração do antigo)</th><th>direção</th></tr>' + ev.map(e=>`<tr><td>${e.novo}</td><td class="num">${e.n}</td><td><i style="display:inline-block;width:9px;height:9px;border-radius:50%;background:${cor(e.tipo)}"></i> ${e.tipo}${e.fusao ? ' (fusão)' : ''}</td><td>${esc((e.de_direcoes||e.de||[]).join(', '))}</td><td>${esc(JSON.stringify(e.f))}</td><td>${esc(JSON.stringify(e.g))}</td><td>${esc(e.direcao||'')}</td></tr>`).join('') : '<tr><td class="sub">round 0: a clusterização inicial</td></tr>';
}
function ir(t){ t=+t; T.value=t; const r = D.rodadas[t]||{};
  document.getElementById('tlabel').textContent = t;
  document.getElementById('tinfo').textContent = t ? `direção ${r.direcao} · ${titulo(r.video)} · grafo ${r.videos_grafo} vídeos, ${r.clusters} clusters` + (r.gamma!=null ? ` · γ ${r.gamma}` : '') : `rede inicial: ${r.videos_grafo} vídeos, ${r.clusters} clusters`;
  desenharCaminhada(t);
  if (modo === 'videos') desenharVideosPontos(t);
  else { for (let s=0; s<t; s++) if (!posAnt[s]) desenharVideos(s, 25); desenharVideos(t);
    document.getElementById('legv').innerHTML = ['inicial',...PRESENTES].map(x=>`<span><i style="background:${cor(x)}"></i>${x}</span>`).join('');
    document.getElementById('gvsub').textContent = '(nó = cluster, tamanho = vídeos; cor = evento do round)'; document.getElementById('selinfo').textContent = ''; }
  desenharEventos(t); desenharEstab(t); tabelas(t); }
T.addEventListener('input', ()=>ir(T.value));
let tocando = null; document.getElementById('play').onclick = function(){ if (tocando){clearInterval(tocando);tocando=null;this.textContent='▶';return}
  this.textContent='❚❚'; tocando = setInterval(()=>{ if (+T.value >= +T.max){clearInterval(tocando);tocando=null;document.getElementById('play').textContent='▶';return} ir(+T.value+1) }, 500); };
let rz; addEventListener('resize', ()=>{clearTimeout(rz); rz=setTimeout(()=>{posAnt={}; ir(T.value)},200)});
trocarModo(modo);
ir(D.rodadas.length-1);
</script></body></html>
"""


def main():
    dia, base, listas, info = carregar_dados()
    for v in base.get("videos", []):
        aut(v)
    clicaveis = [v for v in listas if aut(v)]
    print(f"dia {args.dia}: rede inicial com {len(base.get('videos', []))} vídeos; "
          f"{len(listas):,} vídeos com lista 'a seguir' gravada (clicáveis), {len(clicaveis):,} deles com "
          f"comentaristas; listas de {'todas as caminhadas' if args.lookup == 'todos' else 'caminhadas do dia'}")
    if listas:
        tam = [len(c) for c in listas.values()]
        print(f"  cada lista: {min(tam)} a {max(tam)} vídeos (média {sum(tam) / len(tam):.1f})")
    if args.so_contar:
        return
    if args.so_html:
        with open(ESTADO, "rb") as f:
            E = pickle.load(f)
        estab = []
        if os.path.isfile(os.path.join(SAIDA, "estabilidade.csv")):
            with open(os.path.join(SAIDA, "estabilidade.csv"), newline="", encoding="utf-8") as f:
                estab = [{**r, "ARI": float(r["ARI"]), "RI": float(r["RI"])} for r in csv.DictReader(f)]
        escrever_html(E, info, estab)
        print(f"página em {os.path.join(SAIDA, 'simulacao.html')}")
        return
    E, rede = simular(dia, base, listas, info)
    escrever_csvs(E, info)
    resumo(E)
    estab = []
    if args.estabilidade:
        estab = estabilidade(E, rede)
    elif os.path.isfile(os.path.join(SAIDA, "estabilidade.csv")):
        with open(os.path.join(SAIDA, "estabilidade.csv"), newline="", encoding="utf-8") as f:
            estab = [{**r, "ARI": float(r["ARI"]), "RI": float(r["RI"])} for r in csv.DictReader(f)]
    escrever_html(E, info, estab)
    print(f"\nCSVs e página em {SAIDA}/ (abra simulacao.html no navegador)")


if __name__ == "__main__":
    main()