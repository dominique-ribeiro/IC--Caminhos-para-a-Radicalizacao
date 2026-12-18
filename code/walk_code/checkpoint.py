# -*- coding: utf-8 -*-
"""
checkpoint.py

Guarda o estado da caminhada a cada round completo, para retomar de onde
parou se o script for interrompido (Ctrl+C, crash, notebook desligado).

Um arquivo por conta: checkpoints/<conta>.json

    {
      "session_idx": 3,        # sessão atual (ou a próxima, se concluída)
      "in_progress": true,     # true = caminhada interrompida, retomar
      "round_idx": 7,
      "path_round": [...],
      "rec_round": [...]
    }

Ao retomar, o histórico da conta NÃO é apagado: ele é justamente a
"memória" que o algoritmo tem da caminhada até ali.
"""

import os, sys; sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # code/
import caminhos  # noqa: E402,F401  (pastas do código no import; os dados em data_pure/)
import json
import os
from typing import Dict, List

CHECKPOINT_DIR = "checkpoints"


def _path(account_name: str) -> str:
    return os.path.join(CHECKPOINT_DIR, f"{account_name}.json")


def load_checkpoint(account_name: str) -> Dict:
    """
    Retorna o checkpoint da conta, ou um estado inicial se não houver
    nenhum (primeira execução com essa conta).
    """
    path = _path(account_name)
    if not os.path.isfile(path):
        return {"session_idx": 0, "in_progress": False,
                "round_idx": 0, "path_round": [], "rec_round": []}

    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def _write(account_name: str, data: Dict) -> None:
    """Escrita atômica: um crash no meio da escrita não corrompe o arquivo."""
    os.makedirs(CHECKPOINT_DIR, exist_ok=True)
    path = _path(account_name)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2)
    os.replace(tmp, path)


def save_progress(account_name: str, session_idx: int, round_idx: int,
                  path_round: List[str], rec_round: List[List[str]]) -> None:
    """Salva o estado de uma caminhada em andamento."""
    _write(account_name, {
        "session_idx": session_idx,
        "in_progress": True,
        "round_idx": round_idx,
        "path_round": path_round,
        "rec_round": rec_round,
    })


def mark_session_done(account_name: str, session_idx: int) -> None:
    """
    Marca a caminhada como concluída e registra o número da PRÓXIMA sessão,
    para que a próxima execução do script não reaproveite nomes de CSV.
    """
    _write(account_name, {
        "session_idx": session_idx + 1,
        "in_progress": False,
        "round_idx": 0,
        "path_round": [],
        "rec_round": [],
    })