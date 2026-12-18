# -*- coding: utf-8 -*-
"""
caracteristicas.py

Vetores de características de um vídeo (projeto temas), sempre dos mesmos 3
minutos da transcrição (em inglês: sem tradução):

- moral (5): MFormer, care, fairness, loyalty, authority, sanctity; um trecho
  por minuto, média ponderada pelas palavras (como o critério 2 eleitoral).
- emotions (7): j-hartmann (anger, disgust, fear, joy, neutral, sadness,
  surprise), frase a frase.
- hate (6): Cardiff hate multiclass, a probabilidade de cada tipo (sexism,
  racism, disability, sexual_orientation, religion, origin), frase a frase.
- offensive (7): Detoxify unbiased (toxicity, severe_toxicity, obscene,
  identity_attack, insult, threat, sexual_explicit), frase a frase.
- personal (4): taxa de pronomes (fração das palavras) de 1ª pessoa do
  singular (I), 2ª (you), 1ª do plural (we) e 3ª do plural (they).

Nos de frase a frase, o vetor é a média das frases ponderada pelas palavras.
"""

import os, sys; sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # code/
import caminhos  # noqa: E402,F401  (pastas do código no import; os dados em data_pure/)
import re
from typing import List, Optional

import texto_traducao

NOMES = {
    "moral": ["care", "fairness", "loyalty", "authority", "sanctity"],
    "emotions": ["anger", "disgust", "fear", "joy", "neutral", "sadness", "surprise"],
    "hate": ["sexism", "racism", "disability", "sexual_orientation", "religion", "origin"],
    "offensive": ["toxicity", "severe_toxicity", "obscene", "identity_attack", "insult",
                  "threat", "sexual_explicit"],                       # = modelos.TOXICO_ROTULOS
    "personal": ["i", "you", "we", "they"],
}
# Modelos (chaves de modelos.preparar) que cada característica usa
MODELOS = {"moral": [f"mformer-{f}" for f in NOMES["moral"]], "emotions": ["emocao"],
           "hate": ["preconceito"], "offensive": ["toxico"], "personal": []}
PRONOMES = {
    "i": {"i", "me", "my", "mine", "myself"},
    "you": {"you", "your", "yours", "yourself", "yourselves"},
    "we": {"we", "us", "our", "ours", "ourselves"},
    "they": {"they", "them", "their", "theirs", "themselves"},
}
_PALAVRA = re.compile(r"[a-z]+(?:'[a-z]+)?")
# "I'm", "you're", "we've", "they'll"...: conta o pronome antes do apóstrofo
_CONTRACAO = re.compile(r"^(i|you|we|they)'[a-z]+$")


def _media(vetores: List[List[float]], pesos: List[int]) -> List[float]:
    total = max(sum(pesos), 1)
    return [sum(v[i] * p for v, p in zip(vetores, pesos)) / total for i in range(len(vetores[0]))]


def frases(minutos: List[str]) -> List[str]:
    """As frases dos minutos (texto_traducao.frases, sem a limpeza pensada para português)."""
    return [f for m in minutos for f in texto_traducao.frases(m) if f.strip(" .,;")]


def pronomes(minutos: List[str]) -> List[float]:
    """Fração das palavras que são pronomes de cada grupo (I, you, we, they)."""
    palavras = _PALAVRA.findall(" ".join(minutos).lower().replace("’", "'"))
    contagem = {g: 0 for g in PRONOMES}
    for p in palavras:
        base = _CONTRACAO.sub(r"\1", p)
        for g, formas in PRONOMES.items():
            if base in formas:
                contagem[g] += 1
    return [contagem[g] / max(len(palavras), 1) for g in NOMES["personal"]]


def vetor(tema: str, minutos: List[str]) -> Optional[List[float]]:
    """O vetor de `tema` para os minutos da transcrição (None se não há texto)."""
    import modelos                     # aqui dentro: quem só precisa de NOMES não carrega o torch
    minutos = [m for m in minutos if m.strip()]
    if not minutos:
        return None
    if tema == "personal":
        return pronomes(minutos)
    if tema == "moral":
        vetores = [[modelos.mformer(m, f) for f in NOMES["moral"]] for m in minutos]
        return _media(vetores, [len(m.split()) for m in minutos])
    lista = frases(minutos)
    if not lista:
        return None
    if tema == "emotions":
        probs = modelos.emocoes_lote(lista)
    elif tema == "hate":
        probs = modelos.preconceito_lote(lista)
    elif tema == "offensive":
        probs = modelos.toxico_lote(lista)
    else:
        raise ValueError(f"característica desconhecida: {tema}")
    vetores = [[p.get(n, 0.0) for n in NOMES[tema]] for p in probs]
    return _media(vetores, [len(f.split()) for f in lista])
