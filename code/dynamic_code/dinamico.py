# -*- coding: utf-8 -*-
"""
dinamico.py: o projeto "dynamic" de caminhada_eleicoes.py.

Por semente (dia), UM grafo de vídeos e UMA árvore de direções para todas as contas:
  grafo dos vídeos   todo vídeo achado por qualquer caminhada do dia (com comentaristas),
                     ligado pelo cosseno dos comentaristas, sem limiar de peso; cresce a cada
                     round de qualquer conta e é reagrupado pelo Leiden com o Constant Potts
                     Model (CPM, Traag et al. 2011), resolução GAMMA (calibrar_clusterizacao.py,
                     K = 1500 comentários por vídeo), inclusive no round 0. Partida quente:
                     começa dos clusters do round anterior; o do zero só se for melhor por mais
                     de LIMIAR_REFAZER.
  comunidades        (= direções) seguidas como em Greene, Doyle & Cunningham (2010). Cada
                     uma tem uma FRENTE F_i (o último cluster com que casou). No round t, com
                     V = os vídeos que já estavam no grafo antes do round:
                       sim(C, F_i) = |C ∩ F_i ∩ V| / |(C ∪ F_i) ∩ V|
                     C e D_i casam se sim > THETA; m(C) = comunidades com que C casou,
                     n(i) = clusters com que D_i casou.
                       birth     m(C) = 0: direção nova (rótulo novo da raiz: K+1, K+2...)
                       continue  m(C) = 1 e n(i) = 1: F_i <- C
                       split     n(i) >= 2: D_i segue em C* = argmax sim(C, F_i); cada outro
                                 cluster casado vira uma direção nova i.1, i.2... (filha de i)
                       merge     m(C) >= 2: sobrevive i* = argmax |F_i|; as outras ficam
                                 "absorvida" (a caminhada nelas passa para i*)
                       death     n(i) = 0 por RODADAS_MORTE rounds seguidos: "morta". Antes
                                 disso a comunidade segue viva, com a mesma frente.
                     Split e merge no mesmo round, com a mesma comunidade: cada comunidade
                     segue o seu C* e cada cluster fica com a maior frente entre as que o têm
                     como C* (ver rastrear); assim ninguém segue dois clusters nem um cluster
                     fica com duas comunidades.
                     Continues seguidos (s_i): só contam com a direção sendo explorada, o
                     cluster já achado e um round DELA no lote do reagrupamento; split/merge (ou um round sem casar) zeram; com
                     RODADAS_FEITA a direção fica "feita" (a comunidade continua viva e
                     ainda pode dividir).
Cada direção aberta é uma caminhada a fazer (critério dynamic_<rótulo>, em profundidade:
1, 1.1, 1.1.1, 1.2, 2, ...). Quem explora a direção D: o próximo vídeo é um candidato (a
seguir + home) da frente de D, SORTEADO entre os que vieram; nenhum candidato lá: abre
direto o vídeo da frente mais ligado a ela que nenhuma caminhada do dia assistiu
("salto"); nenhum: "sem_saida". D absorvida: segue a sobrevivente.

Começo de cada caminhada (REFAZER o caminho, decidir_replay): toda direção guarda o
"caminho" da caminhada que a criou (a raiz = a semente, e os vídeos assistidos até o round
em que ela apareceu; as do round 0: só a raiz). Quem vai explorar a direção começa na RAIZ
e, a cada round, olha os recomendados (a seguir + home):
  0. algum é da frente da direção (e ninguém do dia assistiu): achou; clica num deles
     sorteado, e dali em diante a caminhada segue normal;
  1. senão, o próximo vídeo do caminho original está entre os recomendados: vai nele;
  2. senão, entre os recomendados do MESMO cluster (de agora) desse vídeo: um sorteado;
  3. senão: abre esse vídeo pela URL.
  Isso pelo caminho original inteiro (todos os vídeos depois da raiz). Sem achar o
  cluster: abre pela URL o vídeo mais central da frente (que ninguém do dia viu); se nos
  recomendados dele ainda não vier nenhum da frente, desiste ("sem_saida").

Contas (países): cada vídeo guarda quantas vezes cada conta o encontrou (estado["paises"],
{vídeo: {conta: n}}: a rede inicial de cada conta e, depois, o assistido e os candidatos de
cada round). A frequência de uma direção = a soma disso nos vídeos da frente
(frequencia). Uma direção é da conta de maior frequência (conta_pode); se ela está
ocupada, a direção espera e a conta livre pega a próxima direção que for dela.
A raiz do dia vem do consenso das buscas das contas (raiz_por_consenso).

O estado (tudo em JSON) fica em estado.json -> dias[d]["dinamico"]; o grafo é refeito na
memória a partir dele (a mesma ordem de entrada dá o mesmo grafo). Sem rede, sem
navegador: as funções recebem os comentaristas por uma função.
"""

import os, sys; sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # code/
import caminhos  # noqa: E402,F401  (pastas do código no import; os dados em data_pure/)
import math
import random
import threading
from collections import Counter, defaultdict
from typing import Callable, Dict, List, Optional, Set, Tuple

GAMMA = 0.0006              # CPM: densidade mínima de cosseno num cluster (calibrado, K = 1500, c_min 1: o meio do platô 0,00045-0,0007)
THETA = 0.3                 # Greene et al. 2010: cluster e comunidade casam se sim > THETA
RODADAS_MORTE = 3           # d: rounds seguidos sem casar até a comunidade morrer
RODADAS_FEITA = 10          # continues seguidos (direção explorada, cluster achado): feita
# Período de prova de um birth: o cluster novo vira direção "provisoria" (seguida como
# comunidade, mas ainda não é caminhada a fazer) e só passa a "aberta" depois de seguir vivo,
# como cluster, por RODADAS_PROVA reagrupamentos. Se morrer, for absorvido ou sumir antes,
# fica "descartada" e nunca entra na fila. Filtra os clusters que o Leiden cria e desfaz na
# borda do grafo (ruído), que só inchavam a fila. Filhos de split de uma provisória também
# são provisórios.
RODADAS_PROVA = 3
TAM_MIN = 5                 # clusters menores não contam (nem viram direção): grupo que cresce até 5 nasce (birth)
TAM_MIN_CASAR = 3           # mas uma direção que JÁ existe continua casando com o seu grupo até 3 vídeos
                            # (histerese: 1-2 vídeos de borda saindo não a matam; só nasce com 5+)
LIMIAR_REFAZER = 0.01       # o Leiden do zero substitui o quente se for 1% melhor
SEMENTE_LEIDEN = 0
ATIVAS = ("aberta", "explorando")      # direções que ainda são caminhada a fazer / em curso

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


def _leiden(gi, inicial=None, semente=SEMENTE_LEIDEN):
    import leidenalg                                    # pip install leidenalg igraph
    part = leidenalg.CPMVertexPartition(gi, weights="weight", resolution_parameter=GAMMA,
                                        initial_membership=inicial)
    opt = leidenalg.Optimiser()
    opt.set_rng_seed(semente)
    opt.optimise_partition(part, n_iterations=-1)
    return part


def _em_grupos(membros: Dict[str, int], minimo: Optional[int] = None) -> Dict[str, int]:
    """{vídeo: rótulo} -> {vídeo: id}, só grupos com `minimo` (padrão TAM_MIN)+ vídeos, do maior
    para o menor. Os ids dos grupos de TAM_MIN+ são os mesmos com qualquer minimo <= TAM_MIN
    (eles vêm primeiro na ordem)."""
    minimo = TAM_MIN if minimo is None else minimo
    por = defaultdict(set)
    for v, k in membros.items():
        por[k].add(v)
    grupos = sorted((c for c in por.values() if len(c) >= minimo), key=lambda c: (-len(c), min(c)))
    return {v: k for k, c in enumerate(grupos) for v in c}


def particionar(rede: Rede, anterior: Optional[Dict[str, int]]) -> Tuple[Dict, Dict, Dict]:
    """(partição {vídeo: id}, nova memória {vídeo: rótulo}, informações). CPM com GAMMA.
    Partida quente a partir de `anterior` (vídeo novo: grupo só dele); o do zero se for melhor."""
    if not rede.arestas:
        return {}, {}, {}
    gi = rede.grafo_ig()
    fresco = _leiden(gi)
    info = {"q_zero": round(fresco.quality(), 4), "refeito": True}
    escolhido = fresco
    if anterior:
        rotulo, inicial = {}, []
        for v in rede.nomes:
            chave = ("a", anterior[v]) if v in anterior else ("n", v)
            inicial.append(rotulo.setdefault(chave, len(rotulo)))
        quente = _leiden(gi, inicial)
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


def _clusters(particao: Dict[str, int]) -> Dict[int, Set[str]]:
    por = defaultdict(set)
    for v, k in particao.items():
        por[int(k)].add(v)
    return dict(por)


# ---------------------------------------------------------------- eventos (Greene et al. 2010)
def similaridade(c: Set[str], f: Set[str], antes: Set[str]) -> float:
    """sim(C, F_i): Jaccard entre o cluster e a frente, só nos vídeos que já estavam no grafo."""
    a, b = c & antes, f & antes
    uniao = len(a | b)
    return len(a & b) / uniao if uniao else 0.0


def rastrear(frentes: Dict[str, Set[str]], ordem_rot: Dict[str, Tuple], clusters: Dict[int, Set[str]],
             antes: Set[str], theta: float = THETA) -> Dict:
    """
    Casa os clusters do round com as comunidades vivas (pelas frentes). Devolve:
      sim        {(k, rótulo): sim} dos pares casados (sim > theta)
      m, n       {k: [rótulos]} e {rótulo: [k]}
      melhor     {rótulo: C*}  o cluster mais parecido com a frente (empate: o maior, o menor id)
      dono       {k: rótulo}   quem segue no cluster: a maior frente entre as que o têm como C*
                               (empate: a mais antiga)
      absorvidas {rótulo: dono}  tinham o cluster como C* mas outra frente era maior (merge)
      filhos     {k: rótulo pai} clusters casados que ninguém tem como C* (split): viram
                               direção nova, filha da comunidade mais parecida
      nascem     [k]           clusters sem casar com ninguém (birth)
      sem_casar  [rótulo]      comunidades que não casaram com nenhum cluster
    `ordem_rot`: {rótulo: chave de antiguidade} para desempates.
    """
    por_video = defaultdict(list)
    for r, f in frentes.items():
        for v in f & antes:
            por_video[v].append(r)
    sim, m, n = {}, defaultdict(list), defaultdict(list)
    for k in sorted(clusters):
        c = clusters[k]
        candidatas = {r for v in c & antes for r in por_video.get(v, ())}
        for r in sorted(candidatas, key=lambda r: ordem_rot[r]):
            s = similaridade(c, frentes[r], antes)
            if s > theta:
                sim[(k, r)] = s
                m[k].append(r)
                n[r].append(k)
    melhor = {r: max(ks, key=lambda k: (sim[(k, r)], len(clusters[k]), -k)) for r, ks in n.items()}
    querem = defaultdict(list)
    for r, k in melhor.items():
        querem[k].append(r)
    dono, absorvidas, filhos = {}, {}, {}
    for k, rs in querem.items():
        d = max(rs, key=lambda r: (len(frentes[r]), tuple(-x for x in ordem_rot[r])))
        dono[k] = d
        for r in rs:
            if r != d:
                absorvidas[r] = d
    for k, rs in m.items():
        if k not in dono:
            filhos[k] = max(rs, key=lambda r: (sim[(k, r)], tuple(-x for x in ordem_rot[r])))
    nascem = [k for k in sorted(clusters) if k not in m]
    sem_casar = sorted((r for r in frentes if r not in n), key=lambda r: ordem_rot[r])
    return {"sim": sim, "m": dict(m), "n": dict(n), "melhor": melhor, "dono": dono,
            "absorvidas": absorvidas, "filhos": filhos, "nascem": nascem, "sem_casar": sem_casar}


def tipo_do_cluster(k: int, plano: Dict) -> str:
    """O evento de um cluster pelas definições do texto: birth (m = 0), merge (m >= 2),
    split (veio de uma comunidade com n >= 2), continue (m = 1 e n = 1)."""
    rs = plano["m"].get(k, [])
    if not rs:
        return "birth"
    if len(rs) >= 2:
        return "merge"
    return "split" if len(plano["n"][rs[0]]) >= 2 else "continue"


# ---------------------------------------------------------------- estado
def _nova_direcao(estado, rotulo, pai, alvo, tipo, caminho=None, frente=(), historico=None,
                  provisoria=False):
    # caminho: a raiz e os vídeos que a caminhada que achou a direção assistiu até o round
    # em que ela apareceu (refeito no começo de quem for explorá-la: decidir_replay)
    estado["direcoes"][rotulo] = {
        "rotulo": rotulo, "pai": pai, "alvo": alvo, "frente": sorted(frente), "viva": True,
        "sem_casar": 0, "status": "provisoria" if provisoria else "aberta", "prova": 0,
        "tipo": tipo, "criada": estado["rodada"], "rodadas": 0,
        "seguidos": 0, "achou": False, "fechada": None, "motivo": None, "perfil": None, "virou": [],
        "caminho": list(caminho or []),
        "historico": list(historico or []) + [{"rodada": estado["rodada"], "evento": tipo}]}


def ativas(estado) -> List[Dict]:
    return [d for d in estado["direcoes"].values() if d["status"] in ATIVAS]


def vivas(estado) -> Dict[str, Dict]:
    """As comunidades ainda seguidas (todas menos as absorvidas e as mortas), mesmo feitas."""
    return {r: d for r, d in estado["direcoes"].items() if d.get("viva", True)}


def _antiguidade(d: Dict) -> Tuple:
    return (d.get("criada", 0),) + tuple(chave_rotulo(d["rotulo"]))


def iniciar(videos: List[str], autores: Autores, paises: Optional[Dict[str, Dict[str, int]]] = None,
            contas: Optional[Dict[str, str]] = None) -> Tuple[Dict, Rede]:
    """O estado do round 0: a rede inicial agrupada (CPM, GAMMA); cada cluster = direção 1..K.
    paises: {vídeo: {conta: n}} da rede inicial de cada conta; contas: {conta: país}."""
    rede = Rede()
    rede.adicionar(list(dict.fromkeys(videos)), autores)
    estado = {"rodada": 0, "ordem": list(rede.ordem), "pendentes": [v for v in dict.fromkeys(videos)
                                                                     if v not in rede.tam],
              "direcoes": {}, "filhos": {}, "n_new": 0, "rotulos": {}, "particao": {}, "memb": {},
              "gamma": GAMMA, "theta": THETA, "assistidos": []}
    if paises is not None:
        estado["paises"] = {v: dict(c) for v, c in paises.items()}
        estado["paises_iniciais"] = {v: dict(c) for v, c in paises.items()}   # para --manter-rede-inicial
        estado["contas"] = dict(contas or {})
    part, memb, _ = particionar(rede, None)
    estado["particao"] = part
    estado["memb"] = memb
    grupos = _clusters(part)
    raiz = list(dict.fromkeys(videos))[:1]               # a semente vem primeiro
    for i, k in enumerate(sorted(grupos), 1):
        _nova_direcao(estado, str(i), None, k, "inicial", raiz, grupos[k])
        estado["rotulos"][str(k)] = str(i)
    estado["n_new"] = len(grupos)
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


def registrar(estado: Dict, lote: List[str], perfil: str, direcao: Optional[str], assistido: str,
              caminho: Optional[List[str]] = None, conta: Optional[str] = None) -> None:
    """
    Um round de uma conta (os comentários já coletados) entra na fila do próximo
    reagrupamento: o assistido, os candidatos (lote), a direção e o caminho da caminhada
    (a raiz primeiro, até o assistido: vai para as direções criadas por este round). Os
    vídeos já contam para a conta (contar_achados). O grafo só é reagrupado em processar,
    quando alguma caminhada precisa escolher o próximo vídeo: todos os rounds que
    terminaram até lá entram JUNTOS (um reagrupamento só).
    """
    with _trava:
        contar_achados(estado, conta or perfil, [assistido] + list(lote))
        fila = estado.setdefault("lote_pendente", [])
        # uma entrada por conta: um round novo da mesma conta (o anterior ficou sem
        # processar, ex.: o programa parou) substitui o antigo
        fila[:] = [x for x in fila if x.get("perfil") != perfil]
        fila.append(
            {"perfil": perfil, "direcao": direcao, "assistido": assistido, "lote": list(lote),
             "caminho": list(caminho or [assistido])})


def resultado_da_conta(estado: Dict, perfil: str, tirar: bool = False) -> Optional[Dict]:
    """O que o último reagrupamento decidiu para a caminhada desta conta: {"direcao",
    "fim", "rodada"} (None: o round dela ainda não foi processado). tirar=True: lê e tira
    (a caminhada vai decidir com ele; reagrupamentos seguintes não mexem mais nele)."""
    res = estado.get("resultados") or {}
    return res.pop(perfil, None) if tirar else res.get(perfil)


def processar(estado: Dict, rede: Rede, autores: Autores) -> Optional[Dict]:
    """
    Reagrupa UMA vez com todos os rounds na fila (registrar): os vídeos entram no grafo,
    CPM, casamento com as comunidades (rastrear), direções criadas/fechadas; depois a
    direção de cada conta do lote (seguir; absorvida: a sobrevivente). Fila vazia: None
    (nada a reagrupar). Devolve {"eventos" ({cluster: evento}), "comunidades" ({rótulo:
    evento}), "dissolvidos" (sem casar), "criadas", "fechadas", "por_conta" ({perfil:
    (direção, fim)}), "info"}. Um reagrupamento = um round t do rastreamento.
    """
    with _trava:
        pend = list(estado.get("lote_pendente") or [])
        if not pend:
            return None
        antes = set(rede.ordem)
        antes_ordem = len(rede.ordem)
        tentar = [v for e in pend for v in [e["assistido"]] + e["lote"]] + estado.get("pendentes", [])
        novos = rede.adicionar(list(dict.fromkeys(v for v in tentar if v)), autores)
        lotes = [v for e in pend for v in e["lote"]]
        estado["pendentes"] = [v for v in dict.fromkeys(estado.get("pendentes", []) + lotes)
                               if v not in rede.tam][-5000:]
        estado["ordem"] = list(rede.ordem)
        for e in pend:
            if e["assistido"] and e["assistido"] not in estado["assistidos"]:
                estado["assistidos"].append(e["assistido"])
        estado["rodada"] += 1
        t = estado["rodada"]
        antiga = {v: int(k) for v, k in estado["particao"].items()}
        nova, memb, info = particionar(rede, estado.get("memb") or {})
        grupos = _clusters(nova)                                   # os clusters (TAM_MIN+)
        # para casar com as comunidades que já existem: também os grupos de TAM_MIN_CASAR+
        # (mesmos ids para os de TAM_MIN+); um grupo pequeno não nasce nem vira filho de split
        casar = _clusters(_em_grupos(memb, min(TAM_MIN_CASAR, TAM_MIN))) if memb else grupos
        vv = vivas(estado)
        frentes = {r: set(d.get("frente") or []) for r, d in vv.items()}
        plano = rastrear(frentes, {r: _antiguidade(d) for r, d in vv.items()}, casar, antes, theta=THETA)
        plano["nascem"] = [k for k in plano["nascem"] if k in grupos]
        # merge entre uma provisória e direções confirmadas: sobrevive a confirmada (a de maior
        # frente entre elas), nunca a provisória (ela ainda não é caminhada a fazer)
        for k, sob in list(plano["dono"].items()):
            if estado["direcoes"][sob]["status"] != "provisoria":
                continue
            perdedoras = [r for r, x in plano["absorvidas"].items() if x == sob]
            firmes = [r for r in perdedoras if estado["direcoes"][r]["status"] != "provisoria"]
            if not firmes:
                continue
            nova_sob = max(firmes, key=lambda r: (len(frentes[r]), tuple(-x for x in _antiguidade(vv[r]))))
            plano["dono"][k] = nova_sob
            del plano["absorvidas"][nova_sob]
            for r in perdedoras + [sob]:
                if r != nova_sob:
                    plano["absorvidas"][r] = nova_sob
        plano["filhos"] = {k: r for k, r in plano["filhos"].items() if k in grupos}
        a = ari(antiga, nova)
        criadas, fechadas, comunidades = [], [], {}
        rot_novo: Dict[int, str] = {}

        def caminho_de(k):
            """O caminho do round (do lote) que trouxe mais vídeos do cluster k (empate: o 1º)."""
            vindos = [len(grupos[k] & ({e["assistido"]} | set(e["lote"]))) for e in pend]
            return pend[max(range(len(pend)), key=lambda j: (vindos[j], -j))]["caminho"]

        def nome_filho(pai):
            estado["filhos"][pai] = estado["filhos"].get(pai, 0) + 1
            return f"{pai}.{estado['filhos'][pai]}"

        def encerrar(d, status, motivo):
            if d["status"] == "provisoria":          # nunca entrou na fila: só sai do rastreamento
                d.update(status="descartada", fechada=t,
                         motivo=f"em prova ({d.get('prova', 0)}/{RODADAS_PROVA}): {motivo}")
                return
            if d["status"] in ATIVAS:
                d.update(status=status, fechada=t, motivo=motivo)
                fechadas.append(d["rotulo"])

        proprias = {e.get("direcao") for e in pend}       # direções com um round neste lote
        # 1. as comunidades vivas: o que aconteceu com cada uma (antes de mexer nas frentes)
        for r, d in vv.items():
            ks = plano["n"].get(r, [])
            em_merge = any(len(plano["m"][k]) >= 2 for k in ks)
            if not ks:
                ev_r = "sem_casar"
            elif r in plano["absorvidas"]:
                ev_r = "absorvida"
            elif len(ks) >= 2 and em_merge:
                ev_r = "split+merge"
            elif len(ks) >= 2:
                ev_r = "split"
            elif em_merge:
                ev_r = "merge"
            else:
                ev_r = "continue"
            comunidades[r] = {"evento": ev_r, "clusters": ks,
                              "sim": {str(k): round(plano["sim"][(k, r)], 3) for k in ks}}
            if ev_r == "continue":
                # só conta um round da PRÓPRIA direção: com várias caminhadas, os
                # reagrupamentos vêm dos rounds de todas, e contar cada um deixava uma direção
                # "feita" com poucos rounds dela
                if d["status"] == "explorando" and d.get("achou") and r in proprias:
                    d["seguidos"] = d.get("seguidos", 0) + 1
            else:
                d["seguidos"] = 0
            if ev_r != "continue":
                d.setdefault("historico", []).append({"rodada": t, "evento": ev_r})
        # 2. quem segue em cada cluster (continue / C* do split / sobrevivente do merge)
        for k, r in plano["dono"].items():
            d = estado["direcoes"][r]
            if k in grupos:
                d.update(frente=sorted(grupos[k]), alvo=k, sem_casar=0)
                rot_novo[k] = r
                if d["status"] == "provisoria":
                    d["prova"] = d.get("prova", 0) + 1
            else:            # o grupo encolheu para menos de TAM_MIN: segue viva, sem cluster-alvo
                d.update(frente=sorted(casar[k]), alvo=None, sem_casar=0)
        # 3. merge: as outras que tinham o cluster como C* são absorvidas pela sobrevivente
        for r, sobrevivente in plano["absorvidas"].items():
            d = estado["direcoes"][r]
            d.update(viva=False, alvo=None, virou=[sobrevivente], absorvida_em=t)
            encerrar(d, "absorvida", f"merge: absorvida por {sobrevivente} (frente maior)")
        # 4. sem casar: frente igual; RODADAS_MORTE rounds seguidos: morta
        for r in plano["sem_casar"]:
            d = estado["direcoes"][r]
            d["sem_casar"] = d.get("sem_casar", 0) + 1
            d["alvo"] = None
            if d["sem_casar"] >= RODADAS_MORTE:
                d.update(viva=False)
                d["historico"].append({"rodada": t, "evento": "death"})
                comunidades[r]["evento"] = "death"
                encerrar(d, "morta", f"death: {RODADAS_MORTE} rounds seguidos sem casar com nenhum cluster")
        # 5. split: os outros clusters casados viram direções filhas (o histórico vem junto)
        for k, pai in sorted(plano["filhos"].items()):
            rot = nome_filho(pai)
            prov = estado["direcoes"][pai]["status"] in ("provisoria", "descartada")
            _nova_direcao(estado, rot, pai, k, "split", caminho_de(k), grupos[k],
                          estado["direcoes"][pai].get("historico"), provisoria=prov)
            if not prov:
                criadas.append(rot)
            rot_novo[k] = rot
        # 6. birth: direção nova da raiz
        for k in plano["nascem"]:
            estado["n_new"] += 1
            rot = str(estado["n_new"])
            _nova_direcao(estado, rot, None, k, "birth", caminho_de(k), grupos[k],
                          provisoria=RODADAS_PROVA > 0)
            if RODADAS_PROVA <= 0:
                criadas.append(rot)
            rot_novo[k] = rot
        # 7. continues seguidos: feita (a comunidade continua viva)
        for r, d in vv.items():
            if d.get("viva", True) and d.get("seguidos", 0) >= RODADAS_FEITA:
                encerrar(d, "feita", f"{RODADAS_FEITA} rounds seguidos em continue")
        # 8. prova cumprida: a provisória vira direção aberta (agora é caminhada a fazer)
        confirmadas = []
        for r, d in estado["direcoes"].items():
            if d["status"] == "provisoria" and d.get("viva", True) and d.get("prova", 0) >= RODADAS_PROVA:
                d.update(status="aberta", confirmada=t)
                d.setdefault("historico", []).append({"rodada": t, "evento": "confirmada"})
                criadas.append(r)
                confirmadas.append(r)
        # os eventos por cluster (para o log e o CSV)
        ev = {}
        for k in sorted(grupos):
            rs = plano["m"].get(k, [])
            tipo = tipo_do_cluster(k, plano)
            ev[k] = {"novo": k, "n": len(grupos[k]), "em_comum": len(grupos[k] & antes), "tipo": tipo,
                     "fusao": tipo == "merge", "de": rs, "de_direcoes": rs,
                     "sim": {r: round(plano["sim"][(k, r)], 3) for r in rs}, "direcao": rot_novo.get(k)}
        estado["rotulos"] = {str(k): r for k, r in rot_novo.items()}
        estado["particao"] = nova
        estado["memb"] = memb
        estado["gamma"] = GAMMA
        # a direção de cada conta do lote
        por_conta = {}
        estado.setdefault("resultados", {})
        for e in pend:
            atual, fim = seguir(estado, e["direcao"], e["perfil"], e["assistido"], nova)
            d = estado["direcoes"].get(atual) if atual else None
            if d is not None:
                d["rodadas"] += 1
            por_conta[e["perfil"]] = (atual, fim)
            estado["resultados"][e["perfil"]] = {"direcao": atual, "fim": fim, "rodada": t,
                                                 "assistido": e["assistido"]}
        # contas com resultado ainda não lido (o vídeo delas não acabou) cuja direção este
        # reagrupamento fechou (ex.: absorvida): seguem de novo (a sobrevivente, se livre)
        for pf, res in estado["resultados"].items():
            dr = res.get("direcao")
            if pf in por_conta or not dr:
                continue
            d = estado["direcoes"].get(dr) or {}
            if d.get("status") not in ATIVAS:
                atual, fim = seguir(estado, dr, pf, res.get("assistido"), nova)
                res.update(direcao=atual, fim=fim, rodada=t)
        estado["lote_pendente"] = []
        info.update({"gamma": GAMMA, "ari_anterior": None if a is None else round(a, 4),
                     "novos_no_grafo": len(novos), "videos_grafo": len(rede.ordem),
                     "clusters": len(grupos), "rodada": t, "antes": antes_ordem,
                     "lote": len(pend), "contas_no_lote": [e["perfil"] for e in pend]})
        return {"eventos": ev, "comunidades": comunidades, "dissolvidos": plano["sem_casar"],
                "criadas": criadas, "fechadas": fechadas, "por_conta": por_conta, "info": info}


def atualizar(estado: Dict, rede: Rede, lote: List[str], autores: Autores, perfil: str, direcao: str,
              assistido: str, caminho: Optional[List[str]] = None, conta: Optional[str] = None) -> Dict:
    """Um round reagrupado sozinho (registrar + processar). Devolve o de processar, com
    "direcao" e "fim" da conta."""
    with _trava:
        registrar(estado, lote, perfil, direcao, assistido, caminho, conta)
        r = processar(estado, rede, autores)
        r["direcao"], r["fim"] = r["por_conta"][perfil]
        return r


# ---------------------------------------------------------------- contas (países)
def contar_achados(estado: Dict, conta: Optional[str], videos: List[str]) -> None:
    """A conta encontrou estes vídeos (cada um +1 para ela)."""
    if not conta:
        return
    paises = estado.setdefault("paises", {})
    for v in dict.fromkeys(v for v in videos if v):
        por = paises.setdefault(v, {})
        por[conta] = por.get(conta, 0) + 1


def frequencia(estado: Dict, direcao: str) -> Dict[str, int]:
    """{conta: quantas vezes os vídeos da frente da direção foram encontrados por ela}."""
    paises = estado.get("paises") or {}
    c = Counter()
    for v in (estado["direcoes"].get(direcao) or {}).get("frente") or []:
        c.update(paises.get(v) or {})
    return dict(c)


def conta_pode(estado: Dict, direcao: str, conta: str, contas: List[str]) -> bool:
    """A direção é desta conta: a de maior frequência entre `contas` (as utilizáveis;
    empate: qualquer uma das empatadas). Dia sem registro de contas: qualquer uma."""
    if "paises" not in estado or not contas:
        return True
    if conta not in contas:
        return False
    f = frequencia(estado, direcao)
    return f.get(conta, 0) == max(f.get(c, 0) for c in contas)


def raiz_por_consenso(listas: Dict[str, List[str]]) -> Tuple[Optional[str], Dict]:
    """
    A raiz do dia a partir das buscas das contas ({conta: vídeos da busca, em ordem}): com
    i = 1, 2, ..., conta os vídeos entre os i primeiros de cada conta; o primeiro i em que
    um vídeo aparece mais que todos os outros (sem empate) dá a raiz. Empate até o fim das
    listas: o empatado de melhor posição média (quem não tem o vídeo conta como a última
    posição + 1); ainda empatado: o que vem primeiro na busca da primeira conta.
    (raiz, {"i", "contagem", "criterio"}).
    """
    listas = {c: l for c, l in listas.items() if l}
    if not listas:
        return None, {"i": 0, "contagem": {}, "criterio": "sem_busca"}
    n = max(len(l) for l in listas.values())
    cont: Counter = Counter()
    for i in range(1, n + 1):
        cont = Counter(v for l in listas.values() for v in dict.fromkeys(l[:i]))
        top = cont.most_common(2)
        if len(top) == 1 or top[0][1] > top[1][1]:
            return top[0][0], {"i": i, "contagem": dict(top), "criterio": "maioria"}
    mx = max(cont.values())
    empatados = [v for v, x in cont.items() if x == mx]

    def media(v):
        return sum(l.index(v) if v in l else n for l in listas.values()) / len(listas)
    primeira = next(iter(listas.values()))
    raiz = min(empatados, key=lambda v: (media(v), primeira.index(v) if v in primeira else n))
    return raiz, {"i": n, "contagem": {v: cont[v] for v in empatados}, "criterio": "posicao_media"}


def seguir(estado: Dict, direcao: str, perfil: str, video: Optional[str],
           particao: Optional[Dict] = None) -> Tuple[Optional[str], Optional[str]]:
    """A direção que a conta explora agora: a mesma, se ainda ativa; absorvida: a
    sobrevivente (se livre). (rótulo ou None, motivo do fim)."""
    particao = particao if particao is not None else estado["particao"]
    inicio = estado["direcoes"].get(direcao) or {}
    visitadas = set()
    atual = direcao
    while atual and atual not in visitadas:
        visitadas.add(atual)
        d = estado["direcoes"].get(atual)
        if d is None:
            return None, "direcao_sumiu"
        if d["status"] in ATIVAS and d.get("perfil") in (None, perfil):
            if d["status"] == "aberta":                   # começa agora: contador do zero
                # vinda de uma absorvida que já estava no cluster: está no cluster novo também
                d.update(seguidos=0, achou=bool(atual != direcao and inicio.get("achou")))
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
        if atual is None:
            return None, "sobrevivente_ocupada_ou_fechada"
    return None, "sem_sucessora"


def achou(estado: Dict, direcao: str) -> None:
    """A caminhada chegou ao cluster da direção: os continues passam a contar."""
    d = estado["direcoes"].get(direcao)
    if d is not None:
        d["achou"] = True


def alvo_de(estado: Dict, direcao: str) -> Set[str]:
    """Os vídeos da direção: a frente (o cluster de agora, ou o último com que casou)."""
    return set(estado["direcoes"][direcao].get("frente") or [])


def afinidade(rede: Rede, v: str, grupo: Set[str]) -> float:
    return sum(w for u, w in rede.viz.get(v, {}).items() if u in grupo)


def proximo(estado: Dict, rede: Rede, direcao: Optional[str], candidatos: List[str],
            vistos: Set[str]) -> Tuple[Optional[str], str]:
    """(vídeo, motivo): um candidato do cluster da direção, sorteado; nenhum: o vídeo
    do cluster mais ligado a ele que nenhuma caminhada do dia assistiu ("salto"); nenhum:
    (None, "sem_saida")."""
    if not direcao or direcao not in estado["direcoes"]:
        return None, "sem_direcao"
    grupo = alvo_de(estado, direcao)
    ja = set(vistos) | set(estado.get("assistidos", []))
    no_grupo = [c for c in candidatos if c in grupo and c not in ja]
    if no_grupo:
        return ao_acaso(no_grupo), "no_cluster"
    resto = sorted(v for v in grupo if v not in ja)
    if resto:
        return max(resto, key=lambda c: (afinidade(rede, c, grupo), c)), "salto_no_cluster"
    return None, "sem_saida"


def plano_replay(estado: Dict, direcao: str) -> Dict:
    """O começo de uma caminhada na direção: refazer o caminho inteiro de quem a criou
    (sem a raiz, onde toda caminhada começa), parando antes se achar o cluster."""
    caminho = (estado["direcoes"].get(direcao) or {}).get("caminho") or []
    return {"fase": "replay", "passos": list(caminho[1:]), "i": 0,
            "caminho_original": len(caminho[1:])}


def ao_acaso(opcoes: List[str]) -> str:
    """Clique por cluster: um dos recomendados daquele cluster, sorteado (uniforme)."""
    return random.choice(sorted(set(opcoes)))


def _mais_central(rede: Rede, opcoes: List[str], grupo: Set[str]) -> str:
    return max(opcoes, key=lambda c: (afinidade(rede, c, grupo), c))


def decidir_replay(estado: Dict, rede: Rede, direcao: str, plano: Dict, candidatos: List[str],
                   vistos: Set[str]) -> Tuple[Optional[str], str, bool]:
    """
    Um round do começo da caminhada (ver o topo do arquivo). O plano (de plano_replay) é
    atualizado aqui; candidatos: os recomendados do round (a seguir + home), em ordem.
    Devolve (próximo vídeo, motivo, desistir). Achou o cluster: plano["fase"] = None e a
    caminhada segue normal.
    """
    grupo = alvo_de(estado, direcao)
    ja = set(vistos) | set(estado.get("assistidos", []))
    no_grupo = [c for c in candidatos if c in grupo and c not in ja]
    if no_grupo:                                          # 0. achou o cluster da direção
        plano["fase"] = None
        achou(estado, direcao)
        return ao_acaso(no_grupo), "replay_achou_cluster", False
    if plano.get("fase") == "replay" and plano["i"] < len(plano["passos"]):
        alvo = plano["passos"][plano["i"]]
        plano["i"] += 1
        if alvo in candidatos:                            # 1. o mesmo vídeo
            return alvo, "replay_mesmo_video", False
        k = estado["particao"].get(alvo)
        if k is not None:                                 # 2. um do cluster dele, sorteado
            do_k = {v for v, kk in estado["particao"].items() if kk == k}
            mesmos = [c for c in candidatos if c in do_k and c not in vistos]
            if mesmos:
                return ao_acaso(mesmos), "replay_mesmo_cluster", False
        return alvo, "replay_url", False                  # 3. pela URL
    if plano.get("fase") == "replay":                     # o caminho acabou sem achar
        plano["fase"] = "central"
        resto = [v for v in grupo if v not in ja] or [v for v in grupo if v not in vistos]
        if not resto:
            return None, "replay_sem_video_no_cluster", True
        return _mais_central(rede, sorted(resto), grupo), "replay_url_central", False
    plano["fase"] = None                                  # abriu o central e nada do cluster veio
    return None, "replay_desistiu", True


def fechar(estado: Dict, direcao: str, status: str, motivo: str) -> None:
    d = estado["direcoes"].get(direcao)
    if d is not None and d["status"] in ATIVAS:
        d.update(status=status, fechada=estado["rodada"], perfil=None, motivo=motivo)


def soltar(estado: Dict, direcao: str, perfil: str) -> None:
    """A conta parou (fim da sessão, erro): a direção volta a ficar aberta para outra conta."""
    d = estado["direcoes"].get(direcao)
    if d is not None and d["status"] == "explorando" and d.get("perfil") == perfil:
        d.update(status="aberta", perfil=None, seguidos=0, achou=False)