# -*- coding: utf-8 -*-
"""
votante.py

Critério "voter" (projeto feminismo): rede de comentaristas + modelo do votante.

- Rede: nós = vídeos (com quadro moral de 5 dimensões, do MFormer sobre a
  transcrição); aresta entre dois vídeos se alguém comentou nos dois, com
  peso = quantos comentaristas eles têm em comum (comentários e respostas,
  pelo pseudônimo do autor, comentarios.py).
- Modelo do votante (voter model): a cada passo, um vídeo sorteado (entre os
  que têm vizinhos) COPIA o vetor inteiro de um vizinho, sorteado com
  probabilidade proporcional ao peso da aresta. VARREDURAS * (nº de nós) passos
  por rodada; o "spin" de cada vídeo é a média do vetor final em RODADAS
  rodadas independentes (o sorteio tem semente: o resultado se repete).
  Vídeo sem vizinhos fica com o próprio vetor.
- Agrupamento (critério "cluster"): Louvain com os pesos (networkx), rodado
  RODADAS_LOUVAIN vezes com sementes fixas; fica a divisão de maior
  modularidade. Só grupos com 2+ vídeos contam (vídeo sem vizinhos não forma
  grupo). Para cada grupo, v_a = média dos spins; vence o grupo de maior
  max(v_a). Escolhido: entre os candidatos DO grupo vencedor, o de spin mais
  perto (euclidiana) de v_a; nenhum candidato no grupo: o candidato mais perto
  de v_a.
- Modelo de Axelrod (projeto temas; Axelrod 1997, como em Peres & Fontanari
  2010, mas na rede de comentaristas): cada característica contínua vira um
  traço discreto de Q_AXELROD níveis (quantis: as Q faixas têm o mesmo número
  de vídeos daquela rede). A cada passo, um vídeo sorteado (entre os que têm
  vizinhos) e um vizinho (proporcional ao peso) interagem com probabilidade =
  fração de traços iguais; se interagem, o vídeo copia UM traço sorteado entre
  os diferentes. Vídeos totalmente diferentes nunca interagem; roda até
  congelar (nenhuma aresta com vídeos parcialmente parecidos) ou até
  MAX_VARREDURAS_AXELROD varreduras. Cada traço final vale a mediana dos
  valores originais da sua faixa; o spin é a média disso em RODADAS rodadas.
"""

import os, sys; sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # code/
import caminhos  # noqa: E402,F401  (pastas do código no import; os dados em data_pure/)
import bisect
import math
import random
import time
from collections import Counter
from itertools import combinations
from typing import Dict, Iterable, List, Optional, Set, Tuple

VARREDURAS = 10
RODADAS = 20
RODADAS_LOUVAIN = 20
# Resolução do Louvain (gamma da modularidade): 1 = a modularidade clássica; > 1 dá
# grupos menores e mais numerosos, < 1 maiores (ver temp4.py para o efeito na rede)
RESOLUCAO_LOUVAIN = 1.0
Q_AXELROD = 5                    # níveis (quantis) de cada traço
MAX_VARREDURAS_AXELROD = 2000    # teto de segurança, se não congelar antes

Vetor = List[float]
Pesos = Dict[Tuple[str, str], int]


def rede(comentaristas: Dict[str, Set[str]]) -> Pesos:
    """{vídeo: comentaristas} -> {(vídeo i, vídeo j): comentaristas em comum}, i < j."""
    videos_do_autor: Dict[str, List[str]] = {}
    for vid, autores in comentaristas.items():
        for a in autores:
            videos_do_autor.setdefault(a, []).append(vid)
    pesos: Counter = Counter()
    for lista in videos_do_autor.values():
        for i, j in combinations(sorted(set(lista)), 2):
            pesos[(i, j)] += 1
    return dict(pesos)


def modelo_do_votante(vetores: Dict[str, Vetor], pesos: Pesos, varreduras: int = VARREDURAS,
                      rodadas: int = RODADAS, semente: int = 0) -> Dict[str, Vetor]:
    """Spin de cada vídeo: o vetor médio depois do modelo do votante (ver o topo do arquivo)."""
    vizinhos: Dict[str, List[Tuple[str, int]]] = {}
    for (i, j), p in pesos.items():
        if i in vetores and j in vetores and p > 0:
            vizinhos.setdefault(i, []).append((j, p))
            vizinhos.setdefault(j, []).append((i, p))
    ativos = sorted(vizinhos)
    soma = {v: [0.0] * len(vec) for v, vec in vetores.items()}
    rng = random.Random(semente)
    for _ in range(rodadas):
        opiniao = {v: list(vec) for v, vec in vetores.items()}
        for _ in range(varreduras * len(vetores) if ativos else 0):
            no = rng.choice(ativos)
            outros, ps = zip(*vizinhos[no])
            opiniao[no] = opiniao[rng.choices(outros, weights=ps)[0]]
        for v, vec in opiniao.items():
            soma[v] = [s + x for s, x in zip(soma[v], vec)]
    return {v: [s / rodadas for s in vec] for v, vec in soma.items()}


def distancia(a: Iterable[float], b: Iterable[float]) -> float:
    return sum((x - y) ** 2 for x, y in zip(a, b)) ** 0.5


def atualizar_opiniao(opiniao: Vetor, spin_atual: Optional[Vetor], conviccao: float = 0.7) -> Vetor:
    """Opinião do usuário: conviccao * a própria + (1 - conviccao) * spin do vídeo assistido."""
    if spin_atual is None:
        return list(opiniao)
    return [conviccao * a + (1 - conviccao) * b for a, b in zip(opiniao, spin_atual)]


def agrupar(pesos: Pesos, rodadas: int = RODADAS_LOUVAIN,
            resolucao: float = RESOLUCAO_LOUVAIN) -> List[Set[str]]:
    """
    Grupos (Louvain, os de maior modularidade em `rodadas` sementes) com 2+ vídeos.
    As arestas entram no grafo em ORDEM (ordenadas): o resultado do Louvain depende
    da ordem dos nós, e a ordem de um set muda a cada execução do Python (hash
    aleatório), então sem ordenar a mesma rede podia dar grupos diferentes.
    """
    import networkx as nx                       # pip install networkx
    g = nx.Graph()
    g.add_weighted_edges_from(sorted((min(i, j), max(i, j), p) for (i, j), p in pesos.items() if p > 0))
    if not g.number_of_edges():
        return []
    melhor = None
    for semente in range(rodadas):
        grupos = nx.community.louvain_communities(g, weight="weight", resolution=resolucao, seed=semente)
        q = nx.community.modularity(g, grupos, weight="weight", resolution=resolucao)
        if melhor is None or q > melhor[0]:
            melhor = (q, grupos)
    return sorted((set(x) for x in melhor[1] if len(x) >= 2), key=lambda x: (-len(x), sorted(x)))


def media(vetores: List[Vetor]) -> Vetor:
    return [sum(col) / len(vetores) for col in zip(*vetores)]


def escolher_por_grupo(spins: Dict[str, Vetor], grupos: List[Set[str]],
                       candidatos: List[str]) -> Optional[Dict]:
    """
    O grupo de maior max(v_a) e o candidato escolhido (ver o topo do arquivo).
    None se não há grupos ou candidatos com spin. Devolve {"escolhido",
    "membro" (estava no grupo?), "grupo" (índice), "v_a", "tamanho", "distancias"}.
    """
    candidatos = [c for c in candidatos if c in spins]
    grupos = [g for g in grupos if all(v in spins for v in g)]
    if not grupos or not candidatos:
        return None
    v_a = [media([spins[v] for v in g]) for g in grupos]
    k = max(range(len(grupos)), key=lambda i: max(v_a[i]))      # empate: o maior grupo
    distancias = {c: distancia(spins[c], v_a[k]) for c in candidatos}
    membros = [c for c in candidatos if c in grupos[k]]
    escolhido = min(membros or candidatos, key=distancias.get)
    return {"escolhido": escolhido, "membro": bool(membros), "grupo": k, "v_a": v_a[k],
            "tamanho": len(grupos[k]), "n_grupos": len(grupos), "distancias": distancias,
            "grupo_de": {v: i for i, g in enumerate(grupos) for v in g}}


def _faixas(valores: List[float], q: int) -> Tuple[List[float], List[float]]:
    """
    Cortes dos quantis (q faixas com o mesmo número de valores; valores iguais
    ficam sempre na mesma faixa, então pode haver menos de q) e o valor de cada
    faixa: a mediana dos valores originais que caíram nela. Um valor igual a um
    corte começa a faixa seguinte (bisect_right), como em tracos().
    """
    ordenados = sorted(valores)
    n = len(ordenados)
    cortes = sorted({ordenados[min(n - 1, (k * n) // q)] for k in range(1, q)})
    cortes = [c for c in cortes if c > ordenados[0]]          # sem faixa vazia no começo
    grupos: List[List[float]] = [[] for _ in range(len(cortes) + 1)]
    for v in ordenados:
        grupos[bisect.bisect_right(cortes, v)].append(v)
    return cortes, [g[(len(g) - 1) // 2] / 2 + g[len(g) // 2] / 2 for g in grupos]


def tracos(vetores: Dict[str, Vetor], q: int = Q_AXELROD):
    """Traço (faixa) de cada característica de cada vídeo + o valor de cada faixa."""
    nos = sorted(vetores)
    dims = len(next(iter(vetores.values())))
    cortes, medianas = [], []
    for k in range(dims):
        c, m = _faixas([vetores[v][k] for v in nos], q)
        cortes.append(c)
        medianas.append(m)
    t = {v: [bisect.bisect_right(cortes[k], vetores[v][k]) for k in range(dims)] for v in nos}
    return t, medianas


def axelrod(vetores: Dict[str, Vetor], pesos: Pesos, q: int = Q_AXELROD, rodadas: int = RODADAS,
            semente: int = 0, max_varreduras: int = MAX_VARREDURAS_AXELROD,
            tempo_max: Optional[float] = None, min_rodadas: int = 3) -> Dict:
    """
    Modelo de Axelrod (ver o topo do arquivo). Devolve {"spins": {vídeo: vetor
    médio}, "tracos": traços iniciais, "congelou": fração das rodadas que
    congelaram, "varreduras": média de varreduras, "culturas": média de
    culturas (vetores de traços) diferentes no fim, "rodadas": quantas rodaram}.
    Com tempo_max (segundos): para de começar rodadas novas depois desse tempo
    (mas faz pelo menos min_rodadas); o spin é a média das que rodaram.

    Como em Peres & Fontanari (2010, seção 3), o vídeo-alvo é sorteado só entre
    os ATIVOS (com algum vizinho parcialmente parecido): os outros não podem
    mudar, então sorteá-los só gastaria tempo; o resultado segue a mesma regra.
    A lista de ativos é atualizada a cada troca de traço; congelou = sem ativos.
    Uma "varredura" = n tentativas (n = vídeos na rede).
    """
    if not vetores:
        return {"spins": {}, "tracos": {}, "congelou": 1.0, "varreduras": 0.0, "culturas": 0.0,
                "rodadas": 0}
    comeco = time.time()
    inicio, medianas = tracos(vetores, q)
    dims = len(medianas)
    nomes = sorted(vetores)
    pos = {v: k for k, v in enumerate(nomes)}
    n = len(nomes)
    arestas = [(pos[i], pos[j], p) for (i, j), p in sorted(pesos.items())
               if i in pos and j in pos and p > 0 and i != j]
    viz: List[List[Tuple[int, int]]] = [[] for _ in range(n)]        # (vizinho, aresta)
    for e, (i, j, _) in enumerate(arestas):
        viz[i].append((j, e))
        viz[j].append((i, e))
    acumulado = []                                                   # pesos acumulados por vídeo
    for i in range(n):
        total, cw = 0, []
        for _, e in viz[i]:
            total += arestas[e][2]
            cw.append(total)
        acumulado.append(cw)
    soma = [[0.0] * dims for _ in range(n)]
    rng = random.Random(semente)
    congelaram, varreduras, culturas, feitas = 0, 0.0, 0.0, 0
    for _ in range(rodadas):
        if tempo_max is not None and feitas >= min_rodadas and time.time() - comeco > tempo_max:
            break
        feitas += 1
        t = [list(inicio[v]) for v in nomes]
        iguais = [sum(a == b for a, b in zip(t[i], t[j])) for i, j, _ in arestas]
        ativas_do = [0] * n                      # arestas ativas (0 < iguais < dims) de cada vídeo
        for e, (i, j, _) in enumerate(arestas):
            if 0 < iguais[e] < dims:
                ativas_do[i] += 1
                ativas_do[j] += 1
        ativos = [i for i in range(n) if ativas_do[i]]
        lugar = {i: k for k, i in enumerate(ativos)}

        def entra(i):
            lugar[i] = len(ativos)
            ativos.append(i)

        def sai(i):
            k = lugar.pop(i)
            ultimo = ativos.pop()
            if ultimo != i:
                ativos[k] = ultimo
                lugar[ultimo] = k

        passos, teto = 0, max_varreduras * n
        while ativos and passos < teto:
            passos += 1
            i = ativos[rng.randrange(len(ativos))]
            j, e = rng.choices(viz[i], cum_weights=acumulado[i])[0]
            if not (0 < iguais[e] < dims) or rng.random() >= iguais[e] / dims:
                continue
            k = rng.choice([f for f in range(dims) if t[i][f] != t[j][f]])
            velho, novo = t[i][k], t[j][k]
            t[i][k] = novo
            for m, e2 in viz[i]:                 # só as arestas de i mudam
                delta = (t[m][k] == novo) - (t[m][k] == velho)
                if not delta:
                    continue
                antes = 0 < iguais[e2] < dims
                iguais[e2] += delta
                depois = 0 < iguais[e2] < dims
                if antes != depois:
                    for x in (i, m):
                        ativas_do[x] += 1 if depois else -1
                        if depois and ativas_do[x] == 1:
                            entra(x)
                        elif not depois and ativas_do[x] == 0:
                            sai(x)
        congelaram += not ativos
        varreduras += passos / n
        culturas += len({tuple(x) for x in t})
        for i in range(n):
            for k in range(dims):
                soma[i][k] += medianas[k][t[i][k]]
    return {"spins": {v: [x / feitas for x in soma[pos[v]]] for v in nomes}, "tracos": inicio,
            "congelou": congelaram / feitas, "varreduras": varreduras / feitas,
            "culturas": culturas / feitas, "rodadas": feitas}


def escolher_considerados(elegiveis: List[str], vetores: Dict[str, Vetor],
                          n: int = 5) -> List[Tuple[str, str]]:
    """
    Os candidatos do round pelo vetor do TÍTULO (projeto temas): o 1º da barra,
    os 2 de maior intensidade (norma) e os 2 de maior valor máximo, sem repetir
    vídeo (se um vídeo ganha duas vagas, a segunda vai para o próximo daquela
    lista); faltando, completa na ordem da barra. `elegiveis` na ordem da barra;
    `vetores` só dos que têm título. Devolve [(vídeo, motivo)].
    """
    escolhidos: List[Tuple[str, str]] = []
    usados: Set[str] = set()

    def pegar(lista, motivos):
        for motivo in motivos:
            for v in lista:
                if v not in usados:
                    usados.add(v)
                    escolhidos.append((v, motivo))
                    break

    com_vetor = [v for v in elegiveis if vetores.get(v)]
    norma = sorted(com_vetor, key=lambda v: -sum(x * x for x in vetores[v]))     # empate: a barra
    maximo = sorted(com_vetor, key=lambda v: -max(vetores[v]))
    pegar(elegiveis, ["primeiro_da_barra"])
    pegar(norma, ["maior_vetor", "2o_maior_vetor"])
    pegar(maximo, ["maior_max", "2o_maior_max"])
    pegar(elegiveis, ["barra"] * max(0, n - len(escolhidos)))
    return escolhidos[:n]


def escolher_top_titulo(elegiveis: List[str], vetores: Dict[str, Vetor], n: int = 10,
                        alvo: Optional[Vetor] = None) -> List[Tuple[str, str]]:
    """
    Os n candidatos do round pelo vetor do TÍTULO de todos os elegíveis da barra
    (projeto feminismo): sem `alvo`, os de maior intensidade (norma); com `alvo`
    (a opinião do usuário), os de título mais perto dele. Empate: a ordem da
    barra; sem vetor de título: no fim, na ordem da barra. Devolve [(vídeo, motivo)].
    """
    com = [v for v in elegiveis if vetores.get(v)]
    if alvo is not None:
        ordem = sorted(com, key=lambda v: distancia(vetores[v], alvo))
    else:
        ordem = sorted(com, key=lambda v: -math.sqrt(sum(x * x for x in vetores[v])))
    ordem += [v for v in elegiveis if v not in vetores or not vetores[v]]
    return [(v, f"titulo_{k + 1}" if v in com else "barra_sem_titulo")
            for k, v in enumerate(ordem[:n])]


def escolher_por_grupo_titulo(spins: Dict[str, Vetor], grupos: List[Set[str]],
                              candidatos: List[str], titulos: Dict[str, Vetor]) -> Optional[Dict]:
    """
    Projeto feminismo: entre os grupos com algum candidato, o de maior
    intensidade (norma) da média dos spins (de todos os vídeos do grupo); nele,
    o candidato de maior intensidade do vetor do TÍTULO (empate: a ordem da
    barra). Nenhum candidato em grupo: o de maior título entre todos. Mesmo
    formato de escolher_por_grupo (+ "motivo").
    """
    candidatos = [c for c in candidatos if c in spins]
    if not candidatos:
        return None

    def norma(v):
        return math.sqrt(sum(x * x for x in v))

    def pelo_titulo(lista):
        return max(lista, key=lambda c: (norma(titulos[c]) if titulos.get(c) else -1.0,
                                         -candidatos.index(c)))

    grupo_de = {v: i for i, g in enumerate(grupos) for v in g}
    com_cand = [i for i, g in enumerate(grupos) if any(c in g for c in candidatos)]
    if not com_cand:
        escolhido = pelo_titulo(candidatos)
        v_a = spins[escolhido]
        return {"escolhido": escolhido, "membro": False, "grupo": -1, "v_a": v_a, "tamanho": 1,
                "n_grupos": len(grupos), "grupo_de": grupo_de, "motivo": "cluster_sem_grupo_titulo",
                "distancias": {c: distancia(spins[c], v_a) for c in candidatos}}
    v_a = {i: media([spins[v] for v in grupos[i] if v in spins]) for i in com_cand}
    k = max(com_cand, key=lambda i: (norma(v_a[i]), len(grupos[i])))       # empate: o maior grupo
    escolhido = pelo_titulo([c for c in candidatos if c in grupos[k]])
    return {"escolhido": escolhido, "membro": True, "grupo": k, "v_a": v_a[k],
            "tamanho": len(grupos[k]), "n_grupos": len(grupos), "grupo_de": grupo_de,
            "motivo": "cluster_media_titulo",
            "distancias": {c: distancia(spins[c], v_a[k]) for c in candidatos}}


def rede_cosseno(comentaristas: Dict[str, Set[str]]) -> Dict[Tuple[str, str], float]:
    """
    {(vídeo i, vídeo j): cosseno}, i < j: comentaristas em comum / raiz(|A| x |B|).
    Corrige o tamanho: na contagem bruta (rede), os vídeos grandes viram centros de
    tudo; aqui um vídeo pequeno cujo público está todo num grande fica bem ligado a ele.
    """
    tam = {v: len(a) for v, a in comentaristas.items()}
    return {(i, j): n / math.sqrt(tam[i] * tam[j]) for (i, j), n in rede(comentaristas).items()
            if tam[i] and tam[j]}