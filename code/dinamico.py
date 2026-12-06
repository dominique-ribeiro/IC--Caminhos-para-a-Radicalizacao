# -*- coding: utf-8 -*-
"""
dinamico.py: o projeto "dynamic" de caminhada_eleicoes.py (a clusterização dinâmica
testada em simular.py, agora nas caminhadas de verdade).

Por semente (dia), UM grafo de vídeos e UMA árvore de direções para todas as contas:
  grafo dos vídeos   todo vídeo achado por qualquer caminhada do dia (com comentaristas),
                     ligado pelo cosseno dos comentaristas (votante.rede_cosseno); cresce
                     a cada round de qualquer conta e é reagrupado:
                     Leiden com PARTIDA QUENTE (começa dos clusters do round anterior; usa o
                     do zero só se for melhor por mais de LIMIAR_REFAZER) e resolução
                     gamma = GAMMA0 * (W / W0)^GAMMA_EXPOENTE depois de GAMMA_DESDE vídeos
                     (W = peso total das ligações; W0 = o peso quando passou de GAMMA_DESDE)
  direções           as "arestas abertas": round 0 = os clusters da rede inicial (1..K).
                     A cada round, cada cluster novo N é comparado com os do round anterior
                     (nos vídeos em comum; f(i) = fração de N vinda do antigo i, g(i) = fração
                     do antigo i que está em N):
                       New (fusão)  2+ antigos com g >= P dentro de N: direção nova K+n; as
                                    direções fundidas ficam "absorvida"
                       Divide(i)    2+ clusters novos com f(i) >= P: direções i.1, i.2, ...
                       Continue(i)  um só, com g(i) >= P;  Inside(i): um só, com g(i) < P
                                    (nos dois a direção segue)
                       New          qualquer outro: direção nova K+n
                     Antigo sem nenhum cluster vindo dele: "dissolvido" (a direção fica, com
                     os vídeos que ele tinha).
Cada direção aberta é uma caminhada a fazer (critério dynamic_<rótulo>, em profundidade:
1, 1.1, 1.1.1, 1.2, 2, ...). Quem explora a direção D: o próximo vídeo é o candidato (a
seguir + home) do cluster de D mais ligado a ele; nenhum candidato lá: abre direto o
vídeo do cluster mais ligado a ele que nenhuma caminhada do dia assistiu ("salto");
nenhum: "sem_saida". D dividiu: segue o filho com o vídeo assistido; D foi fundida: segue
o New. RODADAS_FEITA rounds seguidos sem dividir nem fundir: D "feita".

O estado (tudo em JSON) fica em estado.json -> dias[d]["dinamico"]; o grafo é refeito na
memória a partir dele (a mesma ordem de entrada dá o mesmo grafo). Sem rede, sem
navegador: as funções recebem os comentaristas por uma função.
"""

import math
import threading
from collections import Counter, defaultdict
from typing import Callable, Dict, List, Optional, Set, Tuple

P = 0.5                     # fração para "vem de" / "inteiro dentro"
RODADAS_FEITA = 30          # rounds seguidos sem dividir nem fundir: a direção está feita
GAMMA0 = 1.0
GAMMA_DESDE = 300           # vídeos no grafo antes de a resolução começar a crescer
GAMMA_EXPOENTE = 0.3        # o escolhido (comparar_e.py / avaliar_clusters.py)
LIMIAR_REFAZER = 0.01       # o Leiden do zero substitui o quente se for 1% melhor
SEMENTE_LEIDEN = 0
ATIVAS = ("aberta", "explorando")

Autores = Callable[[str], Set[str]]


# ---------------------------------------------------------------- índices
def _c2(x):
    return x * (x - 1) / 2


def ari(a: Dict, b: Dict) -> Optional[float]:
    comuns = [v for v in a if v in b]
    n = len(comuns)
    if n < 2:
        return None
    s_ij = sum(_c2(x) for x in Counter((a[v], b[v]) for v in comuns).values())
    s_a = sum(_c2(x) for x in Counter(a[v] for v in comuns).values())
    s_b = sum(_c2(x) for x in Counter(b[v] for v in comuns).values())
    esp, mx = s_a * s_b / _c2(n), (s_a + s_b) / 2
    return 1.0 if mx == esp else (s_ij - esp) / (mx - esp)


def chave_rotulo(r: str) -> List[int]:
    return [int(x) for x in r.split(".") if x.isdigit()]


# ---------------------------------------------------------------- grafo (incremental)
class Rede:
    """O cosseno de um par só depende dos dois vídeos: um vídeo novo só cria arestas dele.
    Tudo em ordem: a mesma sequência de entrada dá o mesmo grafo (e o mesmo Leiden)."""

    def __init__(self):
        self.tam: Dict[str, int] = {}
        self.por_autor: Dict[str, List[str]] = defaultdict(list)
        self.ordem: List[str] = []                   # vídeos com comentaristas, na ordem de entrada
        self.viz: Dict[str, Dict[str, float]] = defaultdict(dict)
        self.peso_total = 0.0
        self.idx: Dict[str, int] = {}                # vídeo -> vértice do igraph (só os com ligação)
        self.nomes: List[str] = []
        self.arestas: List[Tuple[int, int]] = []
        self.pesos: List[float] = []

    def _vertice(self, v):
        if v not in self.idx:
            self.idx[v] = len(self.nomes)
            self.nomes.append(v)
        return self.idx[v]

    def adicionar(self, vids: List[str], autores: Autores) -> List[str]:
        """Põe no grafo os vídeos (na ordem) que ainda não estão e têm comentaristas."""
        novos = []
        for v in vids:
            if v in self.tam:
                continue
            a = autores(v)
            if not a:
                continue
            comum = Counter()
            for x in sorted(a):
                for u in self.por_autor[x]:
                    comum[u] += 1
            for u in sorted(comum):
                w = comum[u] / math.sqrt(len(a) * self.tam[u])
                self.viz[u][v] = self.viz[v][u] = w
                self.peso_total += w
                self.arestas.append((self._vertice(u), self._vertice(v)))
                self.pesos.append(w)
            for x in a:
                self.por_autor[x].append(v)
            self.tam[v] = len(a)
            self.ordem.append(v)
            novos.append(v)
        return novos

    def grafo_ig(self):
        import igraph
        g = igraph.Graph(n=len(self.nomes), edges=self.arestas)
        g.es["weight"] = self.pesos
        return g


def _leiden(gi, gamma, inicial=None, semente=SEMENTE_LEIDEN):
    import leidenalg                                    # pip install leidenalg igraph
    part = leidenalg.RBConfigurationVertexPartition(gi, weights="weight", resolution_parameter=gamma,
                                                    initial_membership=inicial)
    opt = leidenalg.Optimiser()
    opt.set_rng_seed(semente)
    opt.optimise_partition(part, n_iterations=-1)
    return part


def _em_grupos(membros: Dict[str, int]) -> Dict[str, int]:
    """{vídeo: rótulo} -> {vídeo: id}, só grupos com 2+ vídeos, do maior para o menor."""
    por = defaultdict(set)
    for v, k in membros.items():
        por[k].add(v)
    grupos = sorted((c for c in por.values() if len(c) >= 2), key=lambda c: (-len(c), min(c)))
    return {v: k for k, c in enumerate(grupos) for v in c}


def particionar(rede: Rede, gamma: float, anterior: Optional[Dict[str, int]]) -> Tuple[Dict, Dict, Dict]:
    """(partição {vídeo: id}, nova memória {vídeo: rótulo}, informações). Partida quente a
    partir de `anterior` (vídeo novo: grupo só dele); o do zero se for melhor."""
    if not rede.arestas:
        return {}, {}, {}
    gi = rede.grafo_ig()
    fresco = _leiden(gi, gamma)
    info = {"q_zero": round(fresco.quality(), 4), "refeito": True}
    escolhido = fresco
    if anterior:
        rotulo, inicial = {}, []
        for v in rede.nomes:
            chave = ("a", anterior[v]) if v in anterior else ("n", v)
            inicial.append(rotulo.setdefault(chave, len(rotulo)))
        quente = _leiden(gi, gamma, inicial)
        qq, qf = quente.quality(), fresco.quality()
        refazer = qf > qq + LIMIAR_REFAZER * abs(qq)
        escolhido = fresco if refazer else quente
        mq = {rede.nomes[i]: m for i, m in enumerate(quente.membership)}
        mf = {rede.nomes[i]: m for i, m in enumerate(fresco.membership)}
        a = ari(mq, mf)
        info.update({"q_quente": round(qq, 4), "refeito": refazer,
                     "ari_quente_zero": None if a is None else round(a, 4)})
    memb = {rede.nomes[i]: m for i, m in enumerate(escolhido.membership)}
    return _em_grupos(memb), memb, info


def gamma_da_rodada(estado: Dict, rede: Rede) -> float:
    if len(rede.ordem) < GAMMA_DESDE or not rede.peso_total:
        return GAMMA0
    if not estado.get("peso0"):
        estado["peso0"] = rede.peso_total
    return GAMMA0 * (rede.peso_total / estado["peso0"]) ** GAMMA_EXPOENTE


# ---------------------------------------------------------------- eventos
def classificar(antiga: Dict[str, int], nova: Dict[str, int], p: float = P):
    """Compara a partição nova com a anterior. ({id novo: evento}, [ids antigos dissolvidos])."""
    tam_antigo = Counter(antiga.values())
    membros = defaultdict(list)
    for v, k in nova.items():
        membros[k].append(v)
    ev, origem = {}, defaultdict(list)
    for k in sorted(membros):
        ms = membros[k]
        inter = Counter(antiga[v] for v in ms if v in antiga)
        comp = sum(inter.values())
        f = {i: c / comp for i, c in inter.items()} if comp else {}
        g = {i: c / tam_antigo[i] for i, c in inter.items()}
        base = {"novo": k, "n": len(ms), "em_comum": comp,
                "f": {str(i): round(x, 3) for i, x in sorted(f.items(), key=lambda x: -x[1])[:3]},
                "g": {str(i): round(x, 3) for i, x in sorted(g.items(), key=lambda x: -x[1])[:3]}}
        inteiros = sorted((i for i, x in g.items() if x >= p), key=lambda i: -tam_antigo[i])
        top = max(f, key=lambda i: (f[i], -i)) if f else None
        if len(inteiros) >= 2:
            ev[k] = {**base, "tipo": "new", "de": inteiros, "fusao": True}
        elif top is not None and f[top] >= p:
            origem[top].append(k)
            ev[k] = {**base, "tipo": None, "de": [top], "g_origem": round(g[top], 3)}
        else:
            ev[k] = {**base, "tipo": "new", "de": [i for i, _ in inter.most_common(3)]}
    for i, ks in origem.items():
        for k in ks:
            if len(ks) >= 2:
                ev[k]["tipo"] = "divide"
            else:
                ev[k]["tipo"] = "continue" if ev[k]["g_origem"] >= p else "inside"
    usados = set(origem) | {i for e in ev.values() if e.get("fusao") for i in e["de"]}
    return ev, sorted(set(tam_antigo) - usados)


# ---------------------------------------------------------------- estado
def _nova_direcao(estado, rotulo, pai, alvo, tipo):
    estado["direcoes"][rotulo] = {
        "rotulo": rotulo, "pai": pai, "alvo": alvo, "congelado": None, "status": "aberta", "tipo": tipo,
        "criada": estado["rodada"], "rodadas": 0, "seguidos": 0, "fechada": None, "motivo": None,
        "perfil": None, "virou": []}


def ativas(estado) -> List[Dict]:
    return [d for d in estado["direcoes"].values() if d["status"] in ATIVAS]


def iniciar(videos: List[str], autores: Autores) -> Tuple[Dict, Rede]:
    """O estado do round 0: a rede inicial agrupada (gamma GAMMA0); cada cluster = direção 1..K."""
    rede = Rede()
    rede.adicionar(list(dict.fromkeys(videos)), autores)
    estado = {"rodada": 0, "ordem": list(rede.ordem), "pendentes": [v for v in dict.fromkeys(videos)
                                                                     if v not in rede.tam],
              "direcoes": {}, "filhos": {}, "n_new": 0, "rotulos": {}, "particao": {}, "memb": {},
              "gamma": GAMMA0, "peso0": None, "assistidos": []}
    part, memb, _ = particionar(rede, GAMMA0, None)
    estado["particao"] = part
    estado["memb"] = memb
    for i, k in enumerate(sorted(set(part.values())), 1):
        _nova_direcao(estado, str(i), None, k, "inicial")
        estado["rotulos"][str(k)] = str(i)
    estado["n_new"] = len(set(part.values()))
    return estado, rede


_redes: Dict[Tuple, Rede] = {}
_trava = threading.RLock()


def rede_do_estado(chave, estado: Dict, autores: Autores) -> Rede:
    """O grafo na memória (refeito do estado se o programa reiniciou ou outra pasta)."""
    with _trava:
        r = _redes.get(chave)
        if r is None or len(r.ordem) != len(estado["ordem"]):
            r = Rede()
            r.adicionar(estado["ordem"], autores)
            _redes[chave] = r
        return r


def atualizar(estado: Dict, rede: Rede, lote: List[str], autores: Autores, perfil: str, direcao: str,
              assistido: str) -> Dict:
    """
    Um round de uma conta: os vídeos do round (o assistido + os candidatos) entram no grafo,
    reagrupa, classifica e atualiza as direções. Depois cuida da direção desta conta:
    seguidos/rodadas, feita, sucessora (dividiu/fundiu). Devolve {"eventos", "dissolvidos",
    "criadas", "fechadas", "direcao" (a que a conta explora agora, ou None), "fim" (motivo),
    "info"}.
    """
    with _trava:
        antes_ordem = len(rede.ordem)
        tentar = [v for v in [assistido] + lote + estado.get("pendentes", []) if v]
        novos = rede.adicionar(list(dict.fromkeys(tentar)), autores)
        estado["pendentes"] = [v for v in dict.fromkeys(estado.get("pendentes", []) + lote)
                               if v not in rede.tam][-5000:]
        estado["ordem"] = list(rede.ordem)
        if assistido and assistido not in estado["assistidos"]:
            estado["assistidos"].append(assistido)
        estado["rodada"] += 1
        t = estado["rodada"]
        gamma = gamma_da_rodada(estado, rede)
        antiga = {v: int(k) for v, k in estado["particao"].items()}
        nova, memb, info = particionar(rede, gamma, estado.get("memb") or {})
        ev, dissolvidos = classificar(antiga, nova)
        a = ari(antiga, nova)
        dono = {d["alvo"]: d for d in ativas(estado) if d["alvo"] is not None}
        rot_antigo = {int(k): r for k, r in estado["rotulos"].items()}
        for e in ev.values():
            e["de_direcoes"] = [rot_antigo.get(i, f"(cluster {i})") for i in e["de"]]
        criadas, fechadas = [], []

        def nome_filho(pai):
            estado["filhos"][pai] = estado["filhos"].get(pai, 0) + 1
            return f"{pai}.{estado['filhos'][pai]}"

        # New (inclusive fusões): direção nova da semente; fundidas ficam absorvidas
        for k, e in sorted(ev.items()):
            if e["tipo"] != "new":
                continue
            estado["n_new"] += 1
            rot = str(estado["n_new"])
            _nova_direcao(estado, rot, None, k, "new")
            e["direcao"] = rot
            criadas.append(rot)
            if e.get("fusao"):
                for i in e["de"]:
                    dd = dono.get(i)
                    if dd is not None and dd["status"] in ATIVAS:
                        dd.update(status="absorvida", fechada=t, alvo=None, virou=[rot],
                                  motivo=f"fundida com {' e '.join(e['de_direcoes'])} no New {rot}")
                        fechadas.append(dd["rotulo"])
        # Divide / Continue / Inside
        por_antigo = defaultdict(list)
        for k, e in ev.items():
            if e["tipo"] in ("continue", "inside", "divide"):
                por_antigo[e["de"][0]].append(k)
        for i, ks in por_antigo.items():
            dd = dono.get(i)
            if dd is None or dd["status"] not in ATIVAS:
                continue
            filhos = sorted((k for k in ks if ev[k]["tipo"] == "divide"), key=lambda k: -ev[k]["n"])
            if filhos:
                rots = []
                for k in filhos:
                    rot = nome_filho(dd["rotulo"])
                    _nova_direcao(estado, rot, dd["rotulo"], k, "divide")
                    ev[k]["direcao"] = rot
                    rots.append(rot)
                    criadas.append(rot)
                dd.update(status="dividida", fechada=t, alvo=None, virou=rots,
                          motivo=f"divide -> {', '.join(rots)}")
                fechadas.append(dd["rotulo"])
            else:
                dd["alvo"] = ks[0]
                ev[ks[0]]["direcao"] = dd["rotulo"]
        for i in dissolvidos:
            dd = dono.get(i)
            if dd is not None and dd["status"] in ATIVAS:
                dd.update(congelado=sorted(v for v, k in antiga.items() if k == i), alvo=None, dissolvido_em=t)
        # nomes dos clusters (seguem Continue/Inside mesmo com a direção acabada)
        rot_novo = {}
        for k, e in ev.items():
            if e.get("direcao"):
                rot_novo[k] = e["direcao"]
            elif e["tipo"] in ("continue", "inside") and e["de"][0] in rot_antigo:
                rot_novo[k] = rot_antigo[e["de"][0]]
        for d in ativas(estado):
            if d["alvo"] is not None:
                rot_novo[d["alvo"]] = d["rotulo"]
        estado["rotulos"] = {str(k): r for k, r in rot_novo.items()}
        estado["particao"] = nova
        estado["memb"] = memb
        estado["gamma"] = gamma
        # a direção desta conta
        atual, fim = seguir(estado, direcao, perfil, assistido, nova)
        d = estado["direcoes"].get(atual) if atual else None
        if d is not None:
            d["rodadas"] += 1
            d["seguidos"] = d["seguidos"] + 1 if atual == direcao else 1
            if d["seguidos"] >= RODADAS_FEITA:
                d.update(status="feita", fechada=t, perfil=None,
                         motivo=f"{RODADAS_FEITA} rounds seguidos sem dividir nem fundir")
                fechadas.append(atual)
                atual, fim = None, "feita"
        info.update({"gamma": round(gamma, 4), "ari_anterior": None if a is None else round(a, 4),
                     "novos_no_grafo": len(novos), "videos_grafo": len(rede.ordem),
                     "clusters": len(set(nova.values())), "rodada": t, "antes": antes_ordem})
        return {"eventos": ev, "dissolvidos": dissolvidos, "criadas": criadas, "fechadas": fechadas,
                "direcao": atual, "fim": fim, "info": info}


def seguir(estado: Dict, direcao: str, perfil: str, video: Optional[str],
           particao: Optional[Dict] = None) -> Tuple[Optional[str], Optional[str]]:
    """A direção que a conta explora agora: a mesma, se ainda ativa; dividiu/fundiu: a
    sucessora (o filho com o vídeo assistido, ou o primeiro livre). (rótulo ou None, motivo do fim)."""
    particao = particao if particao is not None else estado["particao"]
    visitadas = set()
    atual = direcao
    while atual and atual not in visitadas:
        visitadas.add(atual)
        d = estado["direcoes"].get(atual)
        if d is None:
            return None, "direcao_sumiu"
        if d["status"] in ATIVAS and d.get("perfil") in (None, perfil):
            d.update(status="explorando", perfil=perfil)
            return atual, None
        if d["status"] in ATIVAS:                         # outra conta está nela
            return None, "outra_conta"
        if not d.get("virou"):
            return None, d["status"]
        k = particao.get(video) if video else None
        livres = [r for r in d["virou"] if estado["direcoes"][r]["status"] == "aberta"
                  or estado["direcoes"][r].get("perfil") == perfil]
        preferida = [r for r in livres if k is not None and estado["direcoes"][r]["alvo"] == k]
        atual = (preferida or livres or [None])[0]
    return None, "sem_sucessora"


def alvo_de(estado: Dict, direcao: str) -> Set[str]:
    d = estado["direcoes"][direcao]
    if d["alvo"] is not None:
        return {v for v, k in estado["particao"].items() if int(k) == int(d["alvo"])}
    return set(d.get("congelado") or [])


def afinidade(rede: Rede, v: str, grupo: Set[str]) -> float:
    return sum(w for u, w in rede.viz.get(v, {}).items() if u in grupo)


def proximo(estado: Dict, rede: Rede, direcao: Optional[str], candidatos: List[str],
            vistos: Set[str]) -> Tuple[Optional[str], str]:
    """(vídeo, motivo): o candidato do cluster da direção mais ligado a ele; nenhum: o vídeo
    do cluster mais ligado a ele que nenhuma caminhada do dia assistiu ("salto"); nenhum:
    (None, "sem_saida")."""
    if not direcao or direcao not in estado["direcoes"]:
        return None, "sem_direcao"
    grupo = alvo_de(estado, direcao)
    ja = set(vistos) | set(estado.get("assistidos", []))
    no_grupo = [c for c in candidatos if c in grupo and c not in ja]
    if no_grupo:
        return max(no_grupo, key=lambda c: (afinidade(rede, c, grupo), c)), "no_cluster"
    resto = sorted(v for v in grupo if v not in ja)
    if resto:
        return max(resto, key=lambda c: (afinidade(rede, c, grupo), c)), "salto_no_cluster"
    return None, "sem_saida"


def fechar(estado: Dict, direcao: str, status: str, motivo: str) -> None:
    d = estado["direcoes"].get(direcao)
    if d is not None and d["status"] in ATIVAS:
        d.update(status=status, fechada=estado["rodada"], perfil=None, motivo=motivo, alvo=d["alvo"])


def soltar(estado: Dict, direcao: str, perfil: str) -> None:
    """A conta parou (fim da sessão, erro): a direção volta a ficar aberta para outra conta."""
    d = estado["direcoes"].get(direcao)
    if d is not None and d["status"] == "explorando" and d.get("perfil") == perfil:
        d.update(status="aberta", perfil=None)