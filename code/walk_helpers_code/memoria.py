# -*- coding: utf-8 -*-
"""
memoria.py

Proteção contra falta de memória (o Linux mata o programa com "Killed" quando
a RAM acaba, sem aviso e sem como tratar):

- reservar: "espaços" de memória. A memória livre vira espaços (ESPACO_MB
  cada); cada tarefa pesada tem um custo (PESOS) e SEGURA os seus espaços
  enquanto roda. Uma tarefa só começa se os espaços livres, menos os que as
  tarefas em andamento seguram, cobrem o custo dela + RESERVA_ESPACOS (sempre
  sobra pelo menos um). Assim duas coisas pesadas não rodam juntas: enquanto
  uma caminhada está no Whisper, a outra não abre navegador nem carrega
  modelo; só continua assistindo. Se a memória estiver baixa (por exemplo, por
  causa de outros programas), a tarefa espera, sem limite de tempo (a não ser
  quando quem chama passa `desistir_apos`, como o Whisper).
- em_perigo: memória livre abaixo de PERIGO_MB. O Whisper confere a cada
  trecho e para no meio (MemoriaBaixa) em vez de derrubar o computador.
- preferir_matar: marca processos (os Chromes) como os primeiros que o Linux
  deve matar se a memória acabar mesmo assim. Um Chrome morto vira um
  "navegador caiu" que a caminhada já sabe reiniciar; o programa continua.
"""

import os, sys; sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # code/
import caminhos  # noqa: E402,F401  (pastas do código no import; os dados em data_pure/)
import threading
import time
from contextlib import contextmanager
from typing import Dict, Optional, Tuple

import psutil

ESPACO_MB = 300                    # 1 "espaço" de memória livre
RESERVA_ESPACOS = 1                # espaços que sempre ficam sobrando
PESOS = {                          # espaços que cada tarefa segura enquanto roda
    "whisper": 5,
    "avaliar": 2,                  # tradução + filtro de eleição + nota do critério
    "navegador": 4,                # abrir um Chrome
    "carregar_modelo": 4,
    "baixar_audio": 1,
}
PERIGO_MB = 400                    # o Whisper para no meio se a memória livre cair abaixo disso
AVISO_ESPERA_SECS = 5 * 60         # numa espera longa, repete o aviso a cada tanto

# Quem chama pode trocar por uma função que mostra no terminal (a caminhada usa `tela`)
avisar = print
# Evento de "programa encerrando" (a caminhada usa o seu PARAR): a espera desiste
parar = None

_cond = threading.Condition()
_reservas: Dict[int, Tuple[str, int]] = {}     # thread -> (tarefa, espaços)


class MemoriaBaixa(Exception):
    """A tarefa desistiu (ou parou no meio) por falta de memória."""


def livre_mb() -> float:
    return psutil.virtual_memory().available / 2 ** 20


def em_perigo() -> bool:
    return livre_mb() < PERIGO_MB


def _cabe(peso: int, eu: int) -> Tuple[bool, int, int]:
    """(cabe?, espaços livres, espaços seguros pelas OUTRAS tarefas)."""
    livres = int(livre_mb() // ESPACO_MB)
    outros = sum(p for t, (_, p) in _reservas.items() if t != eu)
    return livres - outros >= peso + RESERVA_ESPACOS, livres, outros


def em_andamento() -> Dict[str, int]:
    """Tarefas segurando espaços agora: {tarefa: espaços} (para o terminal)."""
    with _cond:
        r: Dict[str, int] = {}
        for tarefa, p in _reservas.values():
            r[tarefa] = r.get(tarefa, 0) + p
        return r


@contextmanager
def reservar(tarefa: str, desistir_apos: Optional[float] = None):
    """
    Segura PESOS[tarefa] espaços durante o bloco `with`, esperando até eles
    existirem. Com `desistir_apos` (segundos), levanta MemoriaBaixa se não der
    nesse tempo. Dentro de uma reserva maior da mesma thread (ex.: carregar o
    Whisper durante o Whisper), não pede de novo.
    """
    eu = threading.get_ident()
    peso = PESOS[tarefa]
    with _cond:
        anterior = _reservas.get(eu)
    if anterior and anterior[1] >= peso:
        yield
        return
    _esperar_vez(tarefa, peso, eu, desistir_apos)
    try:
        yield
    finally:
        with _cond:
            if anterior:
                _reservas[eu] = anterior
            else:
                _reservas.pop(eu, None)
            _cond.notify_all()


def _esperar_vez(tarefa: str, peso: int, eu: int, desistir_apos: Optional[float]) -> None:
    inicio = time.time()
    avisou = None
    with _cond:
        while True:
            cabe, livres, outros = _cabe(peso, eu)
            if cabe or (parar is not None and parar.is_set()):   # encerrando: não fica preso
                break
            if desistir_apos is not None and time.time() - inicio >= desistir_apos:
                raise MemoriaBaixa(
                    f"sem memória para {tarefa} em {desistir_apos / 60:.0f} min "
                    f"({livres} espaços livres, {outros} em uso, precisa de "
                    f"{peso} + {RESERVA_ESPACOS})")
            if avisou is None or time.time() - avisou >= AVISO_ESPERA_SECS:
                ocupado = ", ".join(f"{t} {p}" for t, p in
                                    ((t, p) for x, (t, p) in _reservas.items() if x != eu))
                avisar(f"Pouca memória para {tarefa} ({livre_mb():.0f} MB livres = {livres} "
                       f"espaços; em uso: {ocupado or 'nada'}; precisa de {peso} + "
                       f"{RESERVA_ESPACOS}); esperando...")
                avisou = time.time()
            _cond.wait(5)
        _reservas[eu] = (tarefa, peso)
    if avisou is not None:
        avisar(f"Memória livre de novo ({livre_mb():.0f} MB); seguindo: {tarefa} "
               f"(esperou {(time.time() - inicio) / 60:.0f} min).")


def preferir_matar(pids) -> None:
    """oom_score_adj = 1000 (o 1º da fila se a memória acabar). Os filhos criados depois herdam."""
    for pid in pids:
        try:
            with open(f"/proc/{pid}/oom_score_adj", "w") as f:
                f.write("1000")
        except (OSError, ValueError):
            pass                          # outro sistema, processo já saiu, sem permissão
