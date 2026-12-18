# -*- coding: utf-8 -*-
"""
hierarquia.py: as regras da caminhada "hierarchical_clusters" (projeto hierarquico).

- Distância entre dois vídeos (DISTANCIA): 1 - Jaccard dos comentaristas, ou
  Minkowski com p = 3 entre os vetores de comentaristas com peso idf = log(n /
  nº de vídeos que ele comentou) (os muito ativos valem menos).
- Divisão: as distâncias viram coordenadas (MDS clássico) e o agrupamento
  (ALGORITMO) é Ward ou DIVISIVO (top-down: começa com um grupo e parte sempre o
  maior em 2, k-means nas coordenadas), até 8 grupos; de k = 2 a 8, o corte de
  maior silhueta (na distância original), com os grupos menores que 5 vídeos /
  10% deixados de fora.
  A divisão vale (testar_divisao) se a silhueta é maior que a
  de redes ao acaso com os mesmos números, refazendo nelas o mesmo procedimento
  (inclusive a escolha do k)
  (teste de permutação "curveball": cada vídeo com o mesmo nº de comentaristas,
  cada comentarista no mesmo nº de vídeos; p < 0,05). Com comentários, a
  distância fica quase sempre perto de 1, e a silhueta, baixa: um limite fixo
  (como 0,7) quase nunca seria atingido.
- Árvore: {caminho: [vídeos]}, caminhos "1", "2", "1.1", "1.2", "1.1.1"... Um
  vídeo é de um nó e de todos os acima dele.
- Colocar um vídeo novo (Colocador): em cada divisão, a clusterização refeita
  com os membros ORIGINAIS dela + o vídeo (mesma distância e algoritmo,
  cortada no mesmo nº de filhos); o vídeo vai para o filho da maioria dos originais do
  grupo dele e desce; sem comentarista em comum com os originais, para ali.
  (A regra antiga, atribuir/ligacao, somava comentaristas em comum sem
  normalizar e puxava os vídeos para os clusters de vídeos grandes.)
- Ordem de exploração (em largura): pela profundidade, depois pelos números
  ("2" antes de "1.2", que vem antes de "1.1.2").
"""

import os, sys; sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # code/
import caminhos  # noqa: E402,F401  (pastas do código no import; os dados em data_pure/)
from typing import Dict, List, Optional, Set, Tuple

Arvore = Dict[str, List[str]]


def distancia(a: Set[str], b: Set[str]) -> float:
    if not a and not b:
        return 1.0
    return 1.0 - len(a & b) / len(a | b)


# O método da divisão (e da colocação dos vídeos novos): a distância e o algoritmo.
# DISTANCIA: "jaccard" (1 - Jaccard) ou "minkowski3_peso" (Minkowski p = 3, peso idf);
# ALGORITMO: "ward" (nas coordenadas do MDS) ou "top_down" (divisivo, k-means).
# Escolhidos comparando métodos nos dados reais (temp.py): Minkowski 3 com peso + Ward
DISTANCIA = "minkowski3_peso"
ALGORITMO = "ward"
P_MINKOWSKI = 3


def _matriz(vids: List[str], conjuntos: Dict[str, Set[str]], tamanhos: Dict[str, int]):
    """A distância escolhida em DISTANCIA (matriz n x n, numpy)."""
    if DISTANCIA == "jaccard":
        return _matriz_jaccard(vids, conjuntos, tamanhos)
    return _matriz_minkowski(vids, conjuntos, tamanhos)


def _matriz_minkowski(vids: List[str], conjuntos: Dict[str, Set[str]], tamanhos: Dict[str, int]):
    """
    Distâncias de Minkowski (p = P_MINKOWSKI) entre os vetores de comentaristas com
    peso idf = log(n / nº de vídeos do comentarista) (matriz n x n, numpy). Exata
    sem montar os vetores: |x_a - x_b|^p somado = S_p(a) + S_p(b) - 2 C_p(a, b), com
    S_p = soma de w^p dos comentaristas do vídeo e C_p = soma de w^p dos em comum.
    `conjuntos`: só os comentaristas em 2+ vídeos; os outros (tamanhos - conjunto)
    entram nas somas com o peso log(n).
    """
    import math
    import numpy as np
    from scipy.sparse import csr_matrix
    n = len(vids)
    if n == 0:
        return np.zeros((0, 0))
    df: Dict[str, int] = {}
    for v in vids:
        for a in conjuntos[v]:
            df[a] = df.get(a, 0) + 1
    indice = {a: j for j, a in enumerate(df)}
    linhas, colunas = [], []
    for i, v in enumerate(vids):
        for a in conjuntos[v]:
            linhas.append(i)
            colunas.append(indice[a])
    p = P_MINKOWSKI
    wp = np.array([math.log(n / df[a]) for a in indice]) ** p
    sozinhos = np.array([tamanhos[v] - len(conjuntos[v]) for v in vids], dtype=float)
    if indice:
        b = csr_matrix((np.ones(len(linhas)), (linhas, colunas)), shape=(n, len(indice)))
        bw = b.multiply(wp).tocsr()
        sp = np.asarray(bw.sum(1)).ravel()
        cp = (bw @ b.T).toarray()
    else:
        sp, cp = np.zeros(n), np.zeros((n, n))
    sp = sp + sozinhos * math.log(n) ** p
    d = np.maximum(sp[:, None] + sp[None, :] - 2 * cp, 0.0) ** (1.0 / p)
    d = (d + d.T) / 2
    np.fill_diagonal(d, 0.0)
    return d


def _matriz_jaccard(vids: List[str], conjuntos: Dict[str, Set[str]], tamanhos: Dict[str, int]):
    """A distância antiga, 1 - Jaccard (matriz n x n, numpy)."""
    import numpy as np
    from scipy.sparse import csr_matrix
    indice: Dict[str, int] = {}
    linhas, colunas = [], []
    for i, v in enumerate(vids):
        for a in conjuntos[v]:
            linhas.append(i)
            colunas.append(indice.setdefault(a, len(indice)))
    n = len(vids)
    if indice:
        x = csr_matrix((np.ones(len(linhas)), (linhas, colunas)), shape=(n, len(indice)))
        inter = (x @ x.T).toarray()
    else:
        inter = np.zeros((n, n))
    t = np.array([tamanhos[v] for v in vids], dtype=float)
    uniao = t[:, None] + t[None, :] - inter
    d = 1.0 - np.divide(inter, uniao, out=np.zeros_like(inter), where=uniao > 0)
    np.fill_diagonal(d, 0.0)
    return d


def _silhueta(d, rotulos) -> float:
    """
    Silhueta média (Rousseeuw) com qualquer nº de grupos: por vídeo, a = distância
    média ao próprio grupo, b = a menor distância média a outro grupo;
    (b - a) / max(a, b). Vídeo sozinho no grupo conta 0.
    """
    import numpy as np
    rotulos = np.asarray(rotulos)
    nomes, idx = np.unique(rotulos, return_inverse=True)
    if len(nomes) < 2:
        return 0.0
    um = np.eye(len(nomes))[idx]                      # n x g
    somas = d @ um                                    # soma das distâncias de i a cada grupo
    contagem = um.sum(axis=0)
    proprio = contagem[idx]
    a = np.where(proprio > 1, somas[np.arange(len(idx)), idx] / np.maximum(proprio - 1, 1), 0.0)
    medias = somas / contagem
    medias[np.arange(len(idx)), idx] = np.inf
    b = medias.min(axis=1)
    m = np.maximum(a, b)
    s = np.where((proprio > 1) & (m > 0), (b - a) / np.where(m > 0, m, 1), 0.0)
    return float(s.mean())


def _mds(d):
    """Coordenadas (MDS clássico, Torgerson) cujas distâncias imitam d; só as dimensões positivas."""
    import numpy as np
    n = len(d)
    j = np.eye(n) - 1.0 / n
    b = -0.5 * j @ (d ** 2) @ j
    w, v = np.linalg.eigh(b)
    manter = w > 1e-9
    return v[:, manter] * np.sqrt(w[manter])


COBERTURA_MIN = 0.75          # os grupos válidos de um corte têm de cobrir 75% dos vídeos


def _kmeans(x, k: int, rnd, inicios: int = 8, iters: int = 60):
    """k-means (k-means++), o de menor soma dos quadrados entre `inicios`."""
    import numpy as np
    n = len(x)
    melhor, custo = None, np.inf
    for _ in range(inicios):
        c = [x[rnd.randrange(n)]]
        for _ in range(1, k):
            d2 = np.maximum(np.min([((x - ci) ** 2).sum(1) for ci in c], axis=0), 0)
            c.append(x[rnd.choices(range(n), weights=d2)[0]] if d2.sum() > 0 else x[rnd.randrange(n)])
        c = np.array(c)
        rot = np.zeros(n, dtype=int)
        for _ in range(iters):
            dist = (x ** 2).sum(1)[:, None] - 2 * x @ c.T + (c ** 2).sum(1)[None, :]
            rot = dist.argmin(1)
            novo = np.array([x[rot == j].mean(0) if (rot == j).any() else c[j] for j in range(k)])
            if np.allclose(novo, c):
                break
            c = novo
        cst = ((x - c[rot]) ** 2).sum()
        if cst < custo:
            melhor, custo = rot, cst
    return melhor


def _particoes(d, k_max: int = 8) -> Dict[int, "object"]:
    """Os cortes de k = 2 a k_max do algoritmo escolhido em ALGORITMO: {k: rótulos}."""
    if ALGORITMO == "ward":
        return _particoes_ward(d, k_max)
    return _particoes_top_down(d, k_max)


def _particoes_ward(d, k_max: int = 8) -> Dict[int, "object"]:
    """Ward nas coordenadas do MDS, cortado em k = 2 a k_max."""
    from scipy.cluster.hierarchy import cut_tree, linkage
    x = _mds(d)
    if x.shape[1] == 0 or len(d) < 4:
        return {}
    z = linkage(x, method="ward")
    return {k: cut_tree(z, n_clusters=k).ravel() for k in range(2, min(k_max, len(d) - 1) + 1)}


def _particoes_top_down(d, k_max: int = 8) -> Dict[int, "object"]:
    """
    Top-down (divisivo) nas coordenadas do MDS: começa com todos num grupo e parte
    sempre o MAIOR em 2 (k-means), até k_max grupos. {k: rótulos}. Semente fixa:
    o mesmo conjunto de vídeos dá sempre a mesma divisão.
    """
    import random
    import numpy as np
    from collections import Counter
    x = _mds(d)
    n = len(d)
    if x.shape[1] == 0 or n < 4:
        return {}
    rnd = random.Random(0)
    rot = np.zeros(n, dtype=int)
    out = {}
    for k in range(2, min(k_max, n - 1) + 1):
        maior = Counter(rot.tolist()).most_common(1)[0][0]
        idx = np.where(rot == maior)[0]
        if len(idx) < 4:
            break
        lado = _kmeans(x[idx], 2, rnd)
        if lado is None or len(set(lado.tolist())) < 2:
            break
        rot = rot.copy()
        rot[idx[lado == 1]] = rot.max() + 1
        out[k] = rot.copy()
    return out


def _melhor_k(d, minimo: int, k_max: int = 8):
    """
    Top-down (_particoes) e, de k = 2 a k_max, o corte de maior silhueta
    (na distância original), ignorando os grupos com menos de `minimo` vídeos
    (fora). Um corte só conta se os grupos válidos cobrem COBERTURA_MIN dos vídeos
    (senão um k alto "jogaria fora" os vídeos difíceis e ficaria com uma silhueta
    boa de uma sobra limpa). (silhueta, k, rótulos, grupos válidos) ou None.
    """
    import numpy as np
    from collections import Counter
    n = len(d)
    if n < 2 * minimo:
        return None
    melhor = None
    for k, rotulos in sorted(_particoes(d, k_max).items()):
        validos = {r for r, c in Counter(rotulos).items() if c >= minimo}
        if len(validos) < 2:
            continue
        mascara = np.isin(rotulos, list(validos))
        if mascara.sum() < COBERTURA_MIN * n:
            continue
        s = _silhueta(d[np.ix_(mascara, mascara)], rotulos[mascara])
        if melhor is None or s > melhor[0]:
            melhor = (s, k, rotulos, validos)
    return melhor


def _preparar(videos: List[str], autores: Dict[str, Set[str]]):
    """Vídeos com comentaristas; só os comentaristas em 2+ deles entram (os outros não criam
    interseção nem embaralhados); o tamanho original de cada vídeo vale para a união.
    Vídeo sem NENHUM comentarista em comum com os outros fica de fora (não dá para
    agrupá-lo pelo público, e ele só puxaria divisões "1 vídeo x o resto")."""
    vids = [v for v in dict.fromkeys(videos) if autores.get(v)]
    contagem: Dict[str, int] = {}
    for v in vids:
        for a in autores[v]:
            contagem[a] = contagem.get(a, 0) + 1
    conjuntos = {v: {a for a in autores[v] if contagem[a] > 1} for v in vids}
    vids = [v for v in vids if conjuntos[v]]
    conjuntos = {v: conjuntos[v] for v in vids}
    tamanhos = {v: len(autores[v]) for v in vids}
    return vids, conjuntos, tamanhos


def embaralhar(conjuntos: Dict[str, Set[str]], rnd, trocas: Optional[int] = None) -> Dict[str, Set[str]]:
    """
    "Curveball" (Strona et al., 2014): troca comentaristas entre pares de vídeos
    sorteados, mantendo quantos comentaristas cada vídeo tem e em quantos vídeos
    cada comentarista aparece. O resultado é uma rede ao acaso com esses números.
    """
    s = {v: set(c) for v, c in conjuntos.items()}
    vids = [v for v in s if s[v]]
    if len(vids) < 2:
        return s
    for _ in range(trocas or 5 * len(vids)):
        a, b = rnd.sample(vids, 2)
        comum = s[a] & s[b]
        so_a, so_b = s[a] - comum, s[b] - comum
        if not so_a or not so_b:
            continue
        pool = list(so_a | so_b)
        rnd.shuffle(pool)
        s[a] = comum | set(pool[:len(so_a)])
        s[b] = comum | set(pool[len(so_a):])
    return s


def testar_divisao(videos: List[str], autores: Dict[str, Set[str]], rnd, n_perm: int = 200,
                   alfa: float = 0.01, min_lado: int = 5, min_frac: float = 0.10,
                   k_max: int = 8) -> Optional[Dict]:
    """
    Divide em k grupos (top-down + k de 2 a k_max pela silhueta; grupos menores que
    max(min_lado, min_frac do total) ficam de fora) e decide se a divisão é real:
    a silhueta tem de ser maior que a das redes embaralhadas, em que o MESMO
    procedimento (inclusive a escolha do k) é refeito: p = (1 + nº de
    embaralhadas com silhueta >= a real) / (1 + n_perm) < alfa. None se não dá
    para dividir (poucos vídeos, ou nenhum k com 2 grupos do tamanho mínimo).
    Devolve {"grupos" (do maior para o menor), "fora", "k", "silhueta", "p",
    "nula_95", "tamanhos", "dividir", "motivo"}.
    """
    import math
    import numpy as np
    vids, conjuntos, tamanhos = _preparar(videos, autores)
    minimo = max(min_lado, int(math.ceil(min_frac * len(vids))))
    if len(vids) < max(4, 2 * minimo):
        return None
    d = _matriz(vids, conjuntos, tamanhos)
    achado = _melhor_k(d, minimo, k_max)
    if achado is None:
        return None
    s, k, rotulos, validos = achado
    grupos = sorted(({v for v, r in zip(vids, rotulos) if r == g} for g in validos),
                    key=lambda g: (-len(g), sorted(g)))
    fora = {v for v, r in zip(vids, rotulos) if r not in validos}
    nulas = []
    for _ in range(n_perm):
        a = _melhor_k(_matriz(vids, embaralhar(conjuntos, rnd), tamanhos), minimo, k_max)
        nulas.append(a[0] if a else -1.0)
    p = (1 + sum(x >= s for x in nulas)) / (1 + n_perm)
    out = {"grupos": grupos, "fora": fora, "k": len(grupos), "silhueta": s, "p": p,
           "nula_95": float(np.percentile(nulas, 95)), "tamanhos": [len(g) for g in grupos]}
    if p >= alfa:
        return dict(out, dividir=False, motivo=f"não é melhor que o acaso (p = {p:.3f}, k = {len(grupos)})")
    return dict(out, dividir=True, motivo=f"p = {p:.3f}, k = {len(grupos)}")


def dividir(videos: List[str], autores: Dict[str, Set[str]], min_lado: int = 1,
            min_frac: float = 0.0, k_max: int = 8) -> Optional[Dict]:
    """A divisão (top-down, melhor k) sem o teste de permutação: {"grupos", "fora", "k", "silhueta"}."""
    import math
    vids, conjuntos, tamanhos = _preparar(videos, autores)
    minimo = max(min_lado, int(math.ceil(min_frac * len(vids))))
    if len(vids) < max(4, 2 * minimo):
        return None
    achado = _melhor_k(_matriz(vids, conjuntos, tamanhos), minimo, k_max)
    if achado is None:
        return None
    s, k, rotulos, validos = achado
    grupos = sorted(({v for v, r in zip(vids, rotulos) if r == g} for g in validos),
                    key=lambda g: (-len(g), sorted(g)))
    return {"grupos": grupos, "fora": {v for v, r in zip(vids, rotulos) if r not in validos},
            "k": len(grupos), "silhueta": s}


def filhos(arvore: Arvore, caminho: str) -> List[str]:
    """Os filhos diretos de um nó ("" = a raiz: "1", "2")."""
    prefixo = f"{caminho}." if caminho else ""
    return sorted((c for c in arvore if c.startswith(prefixo) and "." not in c[len(prefixo):]
                   and c != caminho), key=chave)


def chave(caminho: str) -> Tuple:
    """Ordem em largura: profundidade, depois os números."""
    partes = [int(x) for x in caminho.split(".")]
    return (len(partes), partes)


def ligacao(v: str, membros: List[str], autores: Dict[str, Set[str]]) -> float:
    """Comentaristas em comum de v com os vídeos do nó, somados, divididos pelo tamanho do nó."""
    av = autores.get(v) or set()
    outros = [u for u in membros if u != v]
    if not av or not outros:
        return 0.0
    return sum(len(av & (autores.get(u) or set())) for u in outros) / len(outros)


def atribuir(v: str, arvore: Arvore, autores: Dict[str, Set[str]]) -> Optional[str]:
    """O caminho mais fundo a que o vídeo pertence (None: sem ligação com 1 nem 2)."""
    caminho = ""
    while True:
        opcoes = filhos(arvore, caminho)
        if not opcoes:
            break
        forcas = {c: ligacao(v, arvore[c], autores) for c in opcoes}
        melhor = max(opcoes, key=lambda c: (forcas[c], -chave(c)[1][-1]))
        if forcas[melhor] <= 0:
            break
        caminho = melhor
    return caminho or None


def incluir(arvore: Arvore, v: str, caminho: Optional[str]) -> None:
    """Põe v no nó e em todos os acima dele."""
    if not caminho:
        return
    partes = caminho.split(".")
    for k in range(1, len(partes) + 1):
        no = ".".join(partes[:k])
        if v not in arvore.setdefault(no, []):
            arvore[no].append(v)


def pertence(caminho: Optional[str], no: str) -> bool:
    """O caminho está no nó (é o nó ou um descendente)."""
    return bool(caminho) and (caminho == no or caminho.startswith(no + "."))


def relativa(v: str, arvore: Arvore, no: str, autores: Dict[str, Set[str]]) -> float:
    """Ligação com o nó de interesse menos a maior com os irmãos dele (para o "mais perto")."""
    pai = no.rsplit(".", 1)[0] if "." in no else ""
    irmaos = [c for c in filhos(arvore, pai) if c != no]
    propria = ligacao(v, arvore.get(no, []), autores)
    return propria - max((ligacao(v, arvore[c], autores) for c in irmaos), default=0.0)


def pureza(v: str, arvore: Arvore, no: str, autores: Dict[str, Set[str]]) -> float:
    """
    Quanto do vídeo é do nó: as arestas dele com os vídeos do nó divididas por
    todas as arestas dele com a árvore (aresta = comentaristas em comum, o peso).
    0 sem nenhuma aresta.
    """
    av = autores.get(v) or set()
    if not av:
        return 0.0
    membros = set(arvore.get(no, []))
    dentro = total = 0
    for u in {x for xs in arvore.values() for x in xs}:
        if u == v:
            continue
        p = len(av & (autores.get(u) or set()))
        total += p
        if u in membros:
            dentro += p
    return dentro / total if total else 0.0


def mais_do_no(candidatos: List[str], arvore: Arvore, no: str,
               autores: Dict[str, Set[str]]) -> Tuple[Optional[str], float]:
    """(o candidato de maior pureza no nó, a pureza); empate: mais arestas no nó."""
    if not candidatos:
        return None, 0.0
    notas = {c: (pureza(c, arvore, no, autores), ligacao(c, arvore.get(no, []), autores))
             for c in candidatos}
    melhor = max(candidatos, key=lambda c: notas[c])
    return melhor, notas[melhor][0]


# ---------------------------------------------------------------------------
# Colocar um vídeo novo na árvore como a clusterização o colocaria
# ---------------------------------------------------------------------------

def divisoes_da_arvore(arvore: Arvore) -> Dict[str, Dict[str, List[str]]]:
    """
    Para árvores antigas (sem as divisões guardadas): {nó: {filho: membros}} de cada
    nó com filhos ("" = as raízes). Os membros são os de agora, não só os originais.
    """
    nos = [""] + list(arvore)
    return {no: {f: list(arvore[f]) for f in filhos(arvore, no)} for no in nos if filhos(arvore, no)}


class Colocador:
    """
    Põe um vídeo novo num filho de uma divisão refazendo a clusterização com os
    membros ORIGINAIS da divisão + ele: a mesma distância (_matriz) e o mesmo
    algoritmo (_particoes), cortado no nº de filhos; o vídeo fica no filho da
    maioria dos originais do grupo dele. Sem nenhum comentarista em comum com os
    originais (ou se o corte não chega a esse nº de grupos): sem lugar (None).
    Resultado guardado por (divisão, vídeo); thread-safe (as caminhadas em paralelo
    dividem o cache).
    """

    def __init__(self, autores, max_divisoes: int = 12):
        self.autores = autores                  # função vídeo -> conjunto de comentaristas
        self._res: Dict = {}
        import threading
        self._trava = threading.Lock()

    def filho(self, chave, filhos_: Dict[str, List[str]], v: str) -> Optional[str]:
        """O filho em que v cairia (None: sem lugar)."""
        with self._trava:
            if (chave, v) in self._res:
                return self._res[(chave, v)]
        from collections import Counter
        origem = {u: f for f, us in filhos_.items() for u in us}
        res = origem.get(v)                     # já é um dos originais
        if res is None:
            videos = list(origem) + [v]
            aut = {u: self.autores(u) or set() for u in videos}
            vids, conjuntos, tamanhos = _preparar(videos, aut)
            k = len(filhos_)
            if v in vids and len(vids) > k:
                rot = _particoes(_matriz(vids, conjuntos, tamanhos), max(k, 2)).get(k)
                if rot is not None:
                    iv = vids.index(v)
                    votos = Counter(origem[u] for i, u in enumerate(vids)
                                    if u in origem and rot[i] == rot[iv])
                    res = votos.most_common(1)[0][0] if votos else None
        with self._trava:
            self._res[(chave, v)] = res
        return res

    def colocar(self, prefixo, divisoes: Dict[str, Dict[str, List[str]]], v: str) -> Optional[str]:
        """
        O caminho mais fundo de v: desce pelas divisões, refazendo a clusterização em
        cada uma; para onde ficaria sem lugar. None = sem lugar já na rede inicial.
        `prefixo` identifica a árvore no cache (ex.: o dia).
        """
        no = ""
        while no in divisoes:
            f = self.filho((prefixo, no), divisoes[no], v)
            if f is None:
                break
            no = f
        return no or None


def mais_diversos(videos: List[str], autores: Dict[str, Set[str]], n: int,
                  excluir=()) -> List[str]:
    """
    Os n vídeos "mais diversos" entre si (fora os de `excluir`), pela distância da
    divisão (_matriz): o mais central (menor distância média a todos os vídeos) e,
    um a um, o mais longe dos já escolhidos (max-min). Só vídeos com algum
    comentarista em comum com outro (os outros não têm distância medível).
    """
    import numpy as np
    vids, conjuntos, tamanhos = _preparar(videos, autores)
    excluir = set(excluir)
    cand = [i for i, v in enumerate(vids) if v not in excluir]
    if not cand or n <= 0:
        return []
    d = _matriz(vids, conjuntos, tamanhos)
    media = d.mean(1)
    esc = [min(cand, key=lambda i: (media[i], vids[i]))]
    resto = [i for i in cand if i != esc[0]]
    longe = d[resto, esc[0]] if resto else None
    while resto and len(esc) < n:
        j = int(longe.argmax())
        esc.append(resto.pop(j))
        longe = np.minimum(np.delete(longe, j), d[resto, esc[-1]]) if resto else None
    return [vids[i] for i in esc]


# ---------------------------------------------------------------------------
# Quando um cluster para de ser dividido: um canal domina e uma clique cobre
# ---------------------------------------------------------------------------

def fracao_canal(membros: List[str], canal_de: Dict[str, Optional[str]]) -> Tuple[float, Optional[str]]:
    """(fração dos vídeos de canal conhecido que são do canal mais comum, esse canal)."""
    from collections import Counter
    canais = Counter(canal_de[v] for v in membros if canal_de.get(v))
    if not canais:
        return 0.0, None
    canal, q = canais.most_common(1)[0]
    return q / sum(canais.values()), canal


def fracao_clique(membros: List[str], autores: Dict[str, Set[str]], limiar: int = 2,
                  prazo: float = 15.0) -> Tuple[float, int, bool]:
    """
    (fração do cluster na maior clique, tamanho dela, busca completa?): o maior grupo
    de vídeos em que TODO par tem pelo menos `limiar` comentaristas em comum
    (Bron-Kerbosch, networkx, até `prazo` segundos; sem terminar, é "pelo menos").
    """
    import time
    import networkx as nx
    import numpy as np
    from scipy.sparse import csr_matrix
    n = len(membros)
    com = [v for v in membros if autores.get(v)]
    if not n or len(com) < 2:
        return (1 / n if com else 0.0), len(com), True
    idx: Dict[str, int] = {}
    li, co = [], []
    for i, v in enumerate(com):
        for a in autores[v]:
            li.append(i)
            co.append(idx.setdefault(a, len(idx)))
    b = csr_matrix((np.ones(len(li)), (li, co)), shape=(len(com), len(idx)))
    m = (b @ b.T).toarray()
    g = nx.Graph()
    g.add_nodes_from(range(len(com)))
    ii, jj = np.nonzero(np.triu(m >= limiar, 1))
    g.add_edges_from(zip(ii.tolist(), jj.tolist()))
    if g.number_of_edges() == 0:
        return 1 / n, 1, True
    teto = max(d for _, d in g.degree()) + 1
    fim = time.time() + prazo
    melhor, completa = 1, True
    for c in nx.find_cliques(g):
        melhor = max(melhor, len(c))
        if melhor >= teto:
            break
        if time.time() > fim:
            completa = False
            break
    return melhor / n, melhor, completa
