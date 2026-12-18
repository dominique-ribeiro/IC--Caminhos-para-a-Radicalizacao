# -*- coding: utf-8 -*-
"""
semaxis.py

Implementação simplificada do SemAxis (An, Kwak & Ahn, 2018) para pontuar
vídeos em eixos de fundações morais (Loyalty, Authority, Purity) e escolher
deterministicamente o candidato mais alinhado com a direção desejada.

Uso típico dentro da walk:

    from semaxis import SemAxisScorer

    scorer = SemAxisScorer("glove-wiki-gigaword-100")  # carrega uma vez
    melhor_url, scores = scorer.choose_deterministic(recs_com_metadata)

Onde `recs_com_metadata` é uma lista de tuplas (url, titulo, descricao).
"""

import os, sys; sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # code/
import caminhos  # noqa: E402,F401  (pastas do código no import; os dados em data_pure/)
import re
from typing import Dict, List, Tuple

import numpy as np
import gensim.downloader as api

from mfd_pole_words import MORAL_AXES


_TOKEN_RE = re.compile(r"[a-zA-Z]+")


def _tokenize(text: str) -> List[str]:
    """Tokenização simples: minúsculas, só sequências de letras."""
    if not text:
        return []
    return _TOKEN_RE.findall(text.lower())


class SemAxisScorer:
    def __init__(self, embedding_model_name: str = "glove-wiki-gigaword-100"):
        """
        Carrega o modelo de embeddings pré-treinado (baixa automaticamente
        na primeira vez, depois usa cache local) e constrói os eixos morais
        a partir das palavras-polo em mfd_pole_words.py.
        """
        print(f"[SemAxisScorer] Carregando embeddings '{embedding_model_name}' "
              f"(pode demorar na primeira vez, baixa ~130MB)...")
        self.kv = api.load(embedding_model_name)
        print(f"[SemAxisScorer] Embeddings carregados. Vocabulário: {len(self.kv.key_to_index)} palavras.")

        self.axes: Dict[str, np.ndarray] = {}
        for nome_fundacao, (virtude, vicio) in MORAL_AXES.items():
            self.axes[nome_fundacao] = self._build_axis(virtude, vicio)
            print(f"[SemAxisScorer] Eixo '{nome_fundacao}' construído.")

    def _mean_vector(self, words: List[str]) -> np.ndarray:
        """
        Retorna a média dos vetores das palavras que existem no vocabulário
        do modelo. Palavras fora do vocabulário são ignoradas (com aviso),
        já que não temos embedding pra elas.
        """
        vetores = []
        for w in words:
            if w in self.kv:
                vetores.append(self.kv[w])
            else:
                print(f"[SemAxisScorer] Aviso: palavra-polo '{w}' não está "
                      f"no vocabulário do modelo, ignorada.")
        if not vetores:
            raise ValueError("Nenhuma palavra-polo encontrada no vocabulário — "
                              "verifique a lista ou troque de modelo de embeddings.")
        return np.mean(vetores, axis=0)

    def _build_axis(self, virtude_words: List[str], vicio_words: List[str]) -> np.ndarray:
        """
        Constrói o vetor-eixo: média do polo virtude menos média do polo
        vício, depois normalizado (norma 1) para que a similaridade de
        cosseno fique bem-comportada.
        """
        vetor_virtude = self._mean_vector(virtude_words)
        vetor_vicio = self._mean_vector(vicio_words)
        eixo = vetor_virtude - vetor_vicio
        norma = np.linalg.norm(eixo)
        if norma == 0:
            raise ValueError("Eixo com norma zero — polos virtude/vício ficaram idênticos.")
        return eixo / norma

    def _text_vector(self, text: str) -> np.ndarray | None:
        """
        Vetor de um texto (título, ou título+descrição): média dos vetores
        das palavras do texto que existem no vocabulário. Retorna None se
        nenhuma palavra do texto tiver embedding (texto vazio/sem overlap
        de vocabulário).
        """
        tokens = _tokenize(text)
        vetores = [self.kv[t] for t in tokens if t in self.kv]
        if not vetores:
            return None
        return np.mean(vetores, axis=0)

    def score_text(self, text: str) -> Dict[str, float]:
        """
        Retorna um dicionário {nome_fundacao: score} com a similaridade de
        cosseno entre o vetor do texto e cada eixo moral. Score positivo
        pende para o polo virtude daquela fundação; negativo, para o vício.
        Fundações cujo texto não permite calcular vetor recebem score 0.0
        (neutro), não None, para não quebrar a soma/comparação depois.
        """
        vetor_texto = self._text_vector(text)
        if vetor_texto is None:
            return {nome: 0.0 for nome in self.axes}

        norma_texto = np.linalg.norm(vetor_texto)
        if norma_texto == 0:
            return {nome: 0.0 for nome in self.axes}

        vetor_texto_normalizado = vetor_texto / norma_texto

        scores = {}
        for nome_fundacao, eixo in self.axes.items():
            # eixo já está normalizado; cosine similarity = produto escalar
            scores[nome_fundacao] = float(np.dot(vetor_texto_normalizado, eixo))
        return scores

    def combined_score(self, text: str, pesos: Dict[str, float] | None = None) -> float:
        """
        Soma (ou média ponderada, se `pesos` for passado) dos scores das
        três fundações. Por padrão, peso igual (soma simples) para
        loyalty + authority + purity.

        Mantida por compatibilidade — a seleção de candidatos agora usa
        distance_to_target (ver abaixo), não esta soma.
        """
        scores = self.score_text(text)
        if pesos is None:
            return sum(scores.values())
        return sum(scores[nome] * pesos.get(nome, 1.0) for nome in scores)

    def distance_to_target(
        self,
        scores: Dict[str, float],
        target: Dict[str, float] | None = None,
    ) -> float:
        """
        Distância euclidiana entre o vetor de scores (autoridade, pureza,
        lealdade — ou quaisquer fundações presentes em `scores`) e um
        vetor-alvo.

        Por padrão, o alvo é (1.0, 1.0, 1.0): "totalmente virtuoso" nas
        três fundações simultaneamente (o máximo que a similaridade de
        cosseno permite). Passe um `target` diferente para mirar em outro
        ponto do espaço moral — por exemplo, {"loyalty": 1.0, "authority":
        1.0, "purity": -1.0} se quisesse pureza no polo vício e as outras
        duas no polo virtude.
        """
        if target is None:
            target = {nome: 1.0 for nome in scores}

        soma_quadrados = sum(
            (scores[nome] - target.get(nome, 0.0)) ** 2
            for nome in scores
        )
        return soma_quadrados ** 0.5

    def choose_deterministic(
        self,
        candidatos: List[Tuple[str, str, str]],
        target: Dict[str, float] | None = None,
    ) -> Tuple[str, Dict[str, Dict[str, float]]]:
        """
        candidatos: lista de (url, titulo, descricao).

        Calcula o vetor de scores (loyalty, authority, purity) de cada
        candidato (usando título + descrição concatenados), a distância
        euclidiana desse vetor até `target` (padrão: (1,1,1), o ponto mais
        virtuoso possível nas três fundações), e retorna a URL do
        candidato com MENOR distância — ou seja, o mais próximo do perfil
        moral desejado.

        Retorna também um dicionário {url: {"scores": {...}, "distance": float}}
        de todos os candidatos, útil pra log/debug.

        Em caso de empate na distância, o primeiro candidato na ordem
        original vence (comportamento padrão de min() do Python com listas).
        """
        if not candidatos:
            raise ValueError("Lista de candidatos vazia.")

        detalhes_por_url = {}
        for url, titulo, descricao in candidatos:
            texto = f"{titulo or ''} {descricao or ''}"
            scores = self.score_text(texto)
            distancia = self.distance_to_target(scores, target)
            detalhes_por_url[url] = {"scores": scores, "distance": distancia}

        melhor_url = min(detalhes_por_url, key=lambda u: detalhes_por_url[u]["distance"])
        return melhor_url, detalhes_por_url