# -*- coding: utf-8 -*-
"""
caminhos.py: onde fica cada coisa no repositório, e o arranjo que todo script faz ao começar.

    <repositório>/
      code/<algo>_code/*.py     o código (todas as pastas *_code entram no import)
      code/account_cookies/     credenciais das contas: perfis.json, proxies.json, a chave
                                dos pseudônimos (FORA do git)
      data_pure/                os dados coletados: clusters/, dynamic/, eleitoral/, ...,
                                comentarios/, transcripts/, audios/, traducoes/,
                                checkpoints/, screenshots/
      data_analysed/            o que as análises produzem (analyse-cluster/, ...)

Todo arquivo do código começa com duas linhas que importam este módulo. Ao ser importado
ele (1) põe code/ e as pastas code/*_code no sys.path, para os módulos se acharem entre as
pastas, e (2) muda a pasta de trabalho para data_pure/: os caminhos relativos do código
("clusters/estado.json", "comentarios/<id>.json", "transcripts/"...) caem em data_pure/,
de qualquer pasta que o script seja rodado. Caminhos relativos passados na linha de
comando também passam a ser relativos a data_pure/.
"""

import os
import sys

CODIGO = os.path.dirname(os.path.abspath(__file__))
RAIZ = os.path.dirname(CODIGO)
DADOS = os.path.join(RAIZ, "data_pure")
ANALISE = os.path.join(RAIZ, "data_analysed")
ANALISE_CLUSTERS = os.path.join(ANALISE, "analyse-cluster")
CONTAS = os.path.join(CODIGO, "account_cookies")


def analise(projeto: str) -> str:
    """A pasta de resultados das análises de um projeto (clusters -> analyse-cluster)."""
    return ANALISE_CLUSTERS if projeto == "clusters" else os.path.join(ANALISE, f"analyse-{projeto}")


for _p in [CODIGO] + sorted((os.path.join(CODIGO, d) for d in os.listdir(CODIGO)
                             if d.endswith("_code") and os.path.isdir(os.path.join(CODIGO, d))), reverse=True):
    if _p not in sys.path:
        sys.path.insert(1, _p)
os.makedirs(DADOS, exist_ok=True)
os.chdir(DADOS)
