# -*- coding: utf-8 -*-
"""
interesse.py: as regras da caminhada "atrás de um cluster" (projeto clusters).

- Rede: vídeos ligados pelos comentaristas em comum (votante.rede); grupos de
  Louvain com 2+ vídeos (votante.agrupar).
- Centro de um grupo: o vídeo mais ligado DENTRO dele (soma dos pesos das
  arestas internas). O título do centro representa o grupo (embedding).
- Numeração: a rede inicial (os 50 da busca) numera os grupos 1..n, do maior
  para o menor. Depois, cada grupo é reconhecido pelo centro que o numerou (a
  âncora): o grupo novo que contém a âncora do grupo k é o grupo k. Grupo sem
  nenhuma âncora = grupo NOVO, com o próximo número (n+1, ...) e o seu centro
  como âncora.
- Candidatos (títulos): só os mais perto do centro do grupo de interesse do
  que de qualquer outro centro; deles, os N de MAIOR distância até o centro
  mais próximo entre os OUTROS grupos. Faltando, completa pela margem.
- Troca de interesse: se o número de grupos mudou, as âncoras originais seguem
  cada uma num grupo diferente e surgiu grupo novo, o interesse vai para o grupo
  novo mais longe dos outros (maior distância mínima do centro dele aos demais).
- Próximo vídeo: entre os candidatos que estão no grupo de interesse, o mais
  longe dos outros grupos; nenhum lá: o de título mais "do" grupo de interesse
  (maior margem).
Distâncias: 1 - cosseno entre embeddings normalizados.
"""

import os, sys; sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # code/
import caminhos  # noqa: E402,F401  (pastas do código no import; os dados em data_pure/)
from typing import Dict, List, Optional, Set, Tuple

Vetor = List[float]


def distancia(a: Vetor, b: Vetor) -> float:
    return 1.0 - sum(x * y for x, y in zip(a, b))


def centro(grupo: Set[str], pesos: Dict[Tuple[str, str], int]) -> str:
    """O vídeo mais ligado dentro do grupo (empate: o menor id, para ser estável)."""
    grau = {v: 0 for v in grupo}
    for (i, j), p in pesos.items():
        if i in grupo and j in grupo:
            grau[i] += p
            grau[j] += p
    return max(sorted(grupo), key=lambda v: grau[v])


def numerar_inicial(grupos: List[Set[str]], pesos) -> Dict[int, str]:
    """Rede inicial: {número: âncora (centro)}, 1 = o maior grupo."""
    return {k + 1: centro(g, pesos) for k, g in enumerate(sorted(grupos, key=lambda g: (-len(g), sorted(g))))}


def atualizar(registro: Dict[int, str], grupos: List[Set[str]], pesos) -> Dict:
    """
    Reconhece os grupos da rede nova pelas âncoras. Devolve {"grupos": {número:
    conjunto}, "registro": {número: âncora} (com os novos), "novos": [números],
    "intactos": bool (cada âncora antiga está num grupo, e nunca duas no mesmo)}.
    """
    grupo_de = {v: k for k, g in enumerate(grupos) for v in g}
    numerados, usados, intactos = {}, {}, True
    for num, ancora in sorted(registro.items()):
        k = grupo_de.get(ancora)
        if k is None:
            intactos = False                          # a âncora ficou fora de qualquer grupo
            continue
        if k in usados:
            intactos = False                          # dois grupos antigos viraram um
            continue
        usados[k] = num
        numerados[num] = grupos[k]
    novo_registro, novos = dict(registro), []
    proximo = max(registro, default=0) + 1
    for k, g in enumerate(grupos):
        if k not in usados:
            novo_registro[proximo] = centro(g, pesos)
            numerados[proximo] = g
            novos.append(proximo)
            proximo += 1
    return {"grupos": numerados, "registro": novo_registro, "novos": novos, "intactos": intactos}


def _distancias(vetor: Vetor, centros: Dict[int, Vetor]) -> Dict[int, float]:
    return {k: distancia(vetor, c) for k, c in centros.items()}


def escolher_candidatos(titulos: Dict[str, Vetor], centros: Dict[int, Vetor], interesse: int,
                        n: int = 5, ordem: Optional[List[str]] = None) -> List[Tuple[str, str]]:
    """
    Os n candidatos pelo embedding do título: os mais perto do centro de
    `interesse` do que de qualquer outro, por maior distância aos outros grupos;
    faltando, os de maior margem (outros - interesse). [(vídeo, motivo)].
    """
    ordem = [v for v in (ordem or list(titulos)) if v in titulos]
    if interesse not in centros or not ordem:
        return [(v, "sem_centro") for v in ordem[:n]]
    outros = [k for k in centros if k != interesse]
    info = {}
    for v in ordem:
        d = _distancias(titulos[v], centros)
        longe = min((d[k] for k in outros), default=1.0)
        info[v] = (d[interesse] <= min(d.values()), longe, longe - d[interesse])
    dentro = sorted((v for v in ordem if info[v][0]), key=lambda v: -info[v][1])
    escolha = [(v, "mais_perto_do_interesse") for v in dentro[:n]]
    if len(escolha) < n:
        resto = sorted((v for v in ordem if not info[v][0]), key=lambda v: -info[v][2])
        escolha += [(v, "margem") for v in resto[:n - len(escolha)]]
    return escolha


def trocar_interesse(antes: int, depois: Dict, centros: Dict[int, Vetor], interesse: int) -> Optional[int]:
    """
    O novo grupo de interesse, ou None: só se o número de grupos mudou, as âncoras
    antigas seguem intactas e há grupo novo (com centro conhecido); vai para o
    grupo novo mais longe dos outros.
    """
    if len(depois["grupos"]) == antes or not depois["intactos"] or not depois["novos"]:
        return None
    novos = [k for k in depois["novos"] if k in centros]
    if not novos:
        return None

    def longe(k):
        return min((distancia(centros[k], centros[j]) for j in centros if j != k), default=0.0)
    return max(novos, key=longe)


def proximo_video(candidatos: List[str], grupos: Dict[int, Set[str]], titulos: Dict[str, Vetor],
                  centros: Dict[int, Vetor], interesse: int) -> Tuple[Optional[str], str]:
    """(vídeo, motivo): do grupo de interesse, o mais longe dos outros grupos."""
    candidatos = [c for c in candidatos if c in titulos]
    if not candidatos:
        return None, "sem_candidato"
    outros = [k for k in centros if k != interesse]

    def longe(v):
        return min((distancia(titulos[v], centros[k]) for k in outros), default=1.0)
    no_grupo = [c for c in candidatos if c in grupos.get(interesse, set())]
    if no_grupo:
        return max(no_grupo, key=longe), "no_cluster_de_interesse"
    if interesse in centros:
        return (max(candidatos, key=lambda v: longe(v) - distancia(titulos[v], centros[interesse])),
                "titulo_mais_do_interesse")
    return candidatos[0], "primeiro_candidato"


# ---------------------------------------------------------------------------
# Pelo público (comentaristas), não pelos títulos: a afinidade é o cosseno das
# ligações da rede (votante.rede_cosseno)
# ---------------------------------------------------------------------------

def vizinhos(pesos) -> Dict[str, Dict[str, float]]:
    """{vídeo: {vizinho: peso}} a partir de {(i, j): peso}."""
    viz: Dict[str, Dict[str, float]] = {}
    for (i, j), p in pesos.items():
        viz.setdefault(i, {})[j] = p
        viz.setdefault(j, {})[i] = p
    return viz


def afinidade(v: str, grupo: Set[str], viz) -> float:
    """O peso médio de v com os vídeos do grupo (sem ligação = 0)."""
    outros = [u for u in grupo if u != v]
    if not outros:
        return 0.0
    dele = viz.get(v, {})
    return sum(dele.get(u, 0.0) for u in outros) / len(outros)


def entre_grupos(a: Set[str], b: Set[str], viz) -> float:
    """O peso médio entre os vídeos de dois grupos."""
    if not a or not b:
        return 0.0
    return sum(viz.get(u, {}).get(v, 0.0) for u in a for v in b) / (len(a) * len(b))


def trocar_interesse_publico(antes: int, depois: Dict, viz) -> Optional[int]:
    """
    Como trocar_interesse, mas pelo público: só se o número de grupos mudou, as
    âncoras antigas seguem intactas e há grupo novo; vai para o grupo novo de
    público mais separado dos outros (a menor afinidade máxima com outro grupo).
    """
    if len(depois["grupos"]) == antes or not depois["intactos"] or not depois["novos"]:
        return None
    grupos = depois["grupos"]

    def perto(k):
        return max((entre_grupos(grupos[k], grupos[j], viz) for j in grupos if j != k), default=0.0)
    return min(depois["novos"], key=lambda k: (perto(k), k))


def proximo_video_publico(candidatos: List[str], grupos: Dict[int, Set[str]], viz,
                          interesse: int) -> Tuple[Optional[str], str]:
    """
    (vídeo, motivo): entre os candidatos que a clusterização pôs no grupo de
    interesse, o de maior afinidade com ele ("no_cluster_de_interesse"); nenhum
    lá: o candidato de maior afinidade com o grupo ("mais_ligado_ao_interesse");
    sem nenhuma ligação: o primeiro ("primeiro_candidato").
    """
    if not candidatos:
        return None, "sem_candidato"
    grupo = grupos.get(interesse, set())
    no_grupo = [c for c in candidatos if c in grupo]
    if no_grupo:
        return max(no_grupo, key=lambda c: afinidade(c, grupo, viz)), "no_cluster_de_interesse"
    melhor = max(candidatos, key=lambda c: afinidade(c, grupo, viz))
    if afinidade(melhor, grupo, viz) > 0:
        return melhor, "mais_ligado_ao_interesse"
    return candidatos[0], "primeiro_candidato"