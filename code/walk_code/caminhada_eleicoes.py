# -*- coding: utf-8 -*-
"""
caminhada_eleicoes.py

Caminhadas eleitorais com vários critérios de escolha, rodando em N_WORKERS
threads (N caminhadas ao mesmo tempo, cada uma num perfil; --workers N).
Plano completo em plano_caminhada_eleitoral.txt; resumo:

- "dia" = uma rodada completa de TODOS os critérios, todos a partir da MESMA
  semente (o 1º vídeo da busca anônima por "eleições", sem filtro de
  duração). Não é o dia do calendário.
- Cada caminhada fica presa ao seu perfil (o estado dela é o histórico da
  conta) e anda em sessões que acabam quando muda o PERÍODO do dia: diurno
  (6–14 h), tarde (14–22 h) e noite/madrugada (22–6 h). Um vídeo só começa
  se der para assisti-lo antes do fim do período; senão a sessão acaba ali.
  Entre sessões o perfil descansa (DESCANSO_MIN_SECS) e a thread pega outro
  perfil livre.
- Até MAX_CAMINHADAS_ABERTAS caminhadas abertas ao mesmo tempo (dias
  diferentes). Thread livre pega, nesta ordem: a caminhada que já rodou
  NESTE período; uma caminhada NOVA (dia seguinte, perfil sem caminhada), se
  houver vaga; a caminhada parada há mais tempo. Com 2 threads e 4
  caminhadas, os dias se revezam a cada período.
- Toda vez que uma thread precisa de um perfil (ao começar e sempre que uma
  sessão acaba), o terminal mostra as opções possíveis (continuar uma
  caminhada; começar uma nova com semente nova ou com a mesma semente de um
  dia em andamento) e avisa por notificação. A opção 1 é a que as regras
  acima escolheriam: Enter, ou nenhuma resposta em ESPERA_ESCOLHA_SECS, fica com ela.
- Rodízio: o perfil pega, entre os critérios pendentes do dia, o que ele
  fez menos vezes.
- Login caiu: a caminhada é salva, você é notificada, e a thread segue com
  outro perfil. Se o perfil ficar sem login por mais de 12 h, a caminhada
  dele é dada como incompleta e o critério recomeça do zero em outro perfil.
- A caminhada termina quando a soma do tempo de VÍDEO assistido chega a
  META_ASSISTIDO_SECS (24 h; anúncios e replays não contam).
- Só VÍDEOS comuns contam (semente, considerados, próximo): não shorts, não
  lives (ao vivo, agendadas, nem gravações de lives). Os outros vão para o
  CSV com o tipo, mas não concorrem.
- A cada round: assiste o vídeo INTEIRO (no máximo 1 h de vídeo = 30 min), a 2x,
  coletando os comentários e as respostas que carregarem enquanto isso e
  tirando screenshots (dynamic: um a cada 10 s de vídeo; outros: 10 por vídeo). Enquanto isso, em segundo
  plano, avalia os 5 primeiros recomendados ainda não assistidos (os
  "considerados"). De cada um só se lê o que entra nas notas: comentários
  até somar 250 palavras e 1 min da transcrição em 25%, 50% e 75% do vídeo
  (sem transcrição no YouTube, o Whisper transcreve só esses 3 minutos do
  áudio); só isso é traduzido para o inglês (opus-mt), cada frase uma vez,
  em lotes (todas as frases que faltam de um candidato vão juntas).
  Filtro de eleição: título + 5 comentários + os 3 minutos. Escolhe o de
  maior nota entre os que são sobre eleições; se nenhum for, o de maior
  probabilidade de ser sobre eleições.
  O vídeo segue tocando até isso ficar pronto; o tempo REAL assistido vai
  para o CSV.
- Critérios (entre os considerados sobre eleições):
  1 (engajamento ativo): prop_comentarios = comentários / views e
    prop_likes = likes / views. Se o vídeo de maior prop_comentarios e o de
    maior prop_likes forem o mesmo, é ele; se forem diferentes, o de maior
    prop_comentarios.
  2 (moralização): quadro moral (MFormer, 5 fundamentos) dos 3 minutos de
    transcrição e o dos comentários, com o MESMO número de palavras de cada
    lado; escolhe o vídeo em que os dois quadros são mais parecidos.
  3 (linguagem ofensiva): os 3 minutos de transcrição, frase a frase
    (traduzidas), no classificador de linguagem ofensiva; escolhe o vídeo com
    MAIS frases ofensivas (nenhuma em todos: o primeiro da barra).
  4 (preconceito): as mesmas frases no classificador de ódio por tipo
    (sexismo, racismo, deficiência, orientação sexual, religião, origem);
    nota = a maior fração de frases de um mesmo tipo; escolhe a maior nota.
  Os critérios 3 e 4 usam SÓ a transcrição (os comentários não entram).
- Projeto "feminismo" (--projeto feminismo; pasta feminismo/, sementes da
  busca por "feminism", só vídeos em inglês, sem tradução nem filtro de
  eleição; as contas são as mesmas, mas cada projeto guarda a sua caminhada
  num campo próprio do perfil). Critério "voter" (votante.py): cada vídeo
  tem o quadro moral (MFormer) dos 3 minutos da transcrição e até
  MAX_COMENTARIOS_VOTER comentários (com respostas); os vídeos da caminhada
  formam uma rede (aresta = comentaristas em comum) onde roda o modelo do
  votante; a opinião do usuário = CONVICCAO * a dele + (1 - CONVICCAO) * spin
  do vídeo assistido (começa em 0.5 nos 5 fundamentos); o próximo vídeo é o
  candidato cujo spin está mais perto (distância euclidiana) dessa opinião.
  Critério "cluster": a mesma rede e os mesmos spins (e a opinião, registrada);
  a rede é agrupada (Louvain, só grupos de 2+ vídeos), v_a = média dos spins
  de cada grupo; vence o grupo de maior max(v_a); o próximo vídeo é o
  candidato do grupo vencedor mais perto de v_a (nenhum candidato no grupo:
  o candidato mais perto de v_a).
- Projeto "temas" (--projeto temas; pasta temas/): uma lista de
  palavras-semente (PROJETOS["temas"]["termos"]); cada palavra dá UMA semente
  (um "dia"), usada uma vez por cada um dos 10 critérios, na ordem fixa
  voter_moral, cluster_moral, voter_emotions, cluster_emotions, voter_hate,
  ..., cluster_personal. Cada critério = um vetor de características
  (caracteristicas.py: moral 5, emotions 7, hate 6, offensive 7, personal 4)
  x um modo de escolha ("voter" = o mais perto da opinião do usuário,
  "cluster" = o grupo de maior max(v_a)), com o modelo de AXELROD na rede de
  comentaristas (votante.axelrod). A opinião do usuário começa no spin da
  semente. A cada round fica o retrato da rede (rede_nos_*, rede_arestas_*;
  gephi_rede.py monta a linha do tempo para o Gephi).
- Duas threads rodam, quando dá, critérios DIFERENTES ao mesmo tempo (ex.:
  "voter" numa e "cluster" na outra, ou 3 e 4 no projeto eleições).
- A cada vídeo: o mesmo vídeo é aberto SEM login (navegador anônimo) e os
  20 recomendados da barra são guardados, para comparar com os da conta;
  e, na própria aba da conta (o vídeo já acabou), os 50 primeiros vídeos da home.
- A cada 10 vídeos: os 50 primeiros da busca por "eleições" (aba da conta).

ANTES DE RODAR (uma vez): pip install faster-whisper yt-dlp e baixe os
modelos novos: python3 code/download_models.py traducao whisper

ANTES DE RODAR (uma vez por conta): em myactivity.google.com > Histórico do
YouTube, desmarque "Incluir suas pesquisas no YouTube". Assim as buscas da
fotografia não entram no histórico da conta (mais seguro do que apagá-las
uma a uma depois).

Uso (de dentro de code/; o projeto da pesquisa é o dynamic):

  # antes de começar: fecha navegadores que sobraram de uma execução anterior
  pkill -f chromedriver; pkill -f "remote-debugging-port"

  # recomeçar do zero (faz backup; pede para digitar "sim")
  python3 walk_code/caminhada_eleicoes.py --projeto dynamic --zerar
  # ou: recomeçar reaproveitando a rede inicial (raiz, homes, países); só reclusteriza
  python3 walk_code/caminhada_eleicoes.py --projeto dynamic --zerar --manter-rede-inicial

  # a caminhada: 3 em paralelo, sem menu, mostrando tudo no terminal
  python3 walk_code/caminhada_eleicoes.py --projeto dynamic --workers 3 --automatico --detalhado

Opções:
  --projeto dynamic   o projeto (dados em data_pure/dynamic)
  --workers N         caminhadas em paralelo (2 a 5; 1 para testar)
  --perfis C1 C2 ...  só estas contas (o teste curto: duas contas)
  --automatico        sem menu: as regras escolhem sempre
  --janelas-visiveis  não minimiza as janelas do Chrome (por padrão minimizam e o foco
                      volta para a sua janela; um captcha sempre vem para a frente)
  --detalhado         tudo o que vai para o log também no terminal: cada vídeo, cada
                      coleta de comentários, o reagrupamento, as direções, os erros
  --status            mostra dias, critérios, direções e perfis
  --zerar             recomeça do zero (com backup)
  --manter-rede-inicial  com --zerar: guarda a rede inicial de cada semente e a reaproveita
                      (sem navegador); clusterização, direções e caminhadas recomeçam
  --liberar PERFIL    solta um perfil que ficou preso como "em uso"

Ctrl+C UMA vez: encerra as caminhadas com calma (progresso e cookies salvos);
espere fechar. O log completo fica em data_pure/dynamic/logs/completo.log.
"""

if __name__ == "__main__":       # torch, transformers e a API do Google levam alguns segundos
    print("Carregando as bibliotecas (torch, transformers...)...", flush=True)

import os, sys; sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # code/
import caminhos  # noqa: E402,F401  (pastas do código no import; os dados em data_pure/)
import argparse
import ast
import contextlib
import csv
import fcntl
import glob
import hashlib
import importlib.util
import json
import os
import random
import re
import select
import shutil
import signal
import subprocess
import sys
import threading
import time
import traceback
import urllib.error
import urllib.parse
import urllib.request
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from typing import Dict, Iterable, List, Optional, Set

from googleapiclient.discovery import build
from selenium.common.exceptions import WebDriverException
from selenium.webdriver.common.action_chains import ActionChains

import browser_session
import caracteristicas
import coletor_rapido
import comentarios
import dinamico
import hierarquia
import interesse
import memoria
import modelos
import texto_traducao
import votante
from account_cookies import (LoginFalhou, LoginIncerto, _new_driver, estado_login_conferido,
                             fechar_navegadores_orfaos,
                             falha_de_login, get_profile, load_profiles, mark_cookies,
                             release_profile, reserve_profile, seconds_since, snapshot_cookies,
                             update_profile, cookies_usable, is_active, last_session)
from browser_session import (fechar_abas_extras, next_restart_threshold, print_da_pagina,
                             restart_session, safe_get,
                             save_screenshot,
                             shutdown_session, start_session, wait_for_playback)
from language_filter import decide_language
from prefetch_eleicoes import CandidatePrefetcher
from transcripts import (apagar_audios, audio_baixado, audios_baixados, falta_transcrever,
                         load_cached, salvar_whisper)
from walk import (API_RETRIES, YOUTUBE_API_KEY, _metadata_from_item, clean_recommended,
                  clear_watch_history, current_video_id, get_recommended_urls, human_delay,
                  play_video, random_mouse_jiggle, random_scroll, skip_ad, _extract_video_id)

# ---------------------------------------------------------------------------
# Parâmetros
# ---------------------------------------------------------------------------

# A caminhada termina quando o tempo de VÍDEO assistido (soma de
# assistido_video_seg: anúncios e replays não contam) chega a isto
META_ASSISTIDO_SECS = 24 * 3600
# 1 = engajamento ativo, 2 = moralização, 3 = linguagem ofensiva, 4 = preconceito.
# Critérios fora desta lista (os antigos 2.2, 3.x e 4.x) são ignorados no estado
# (não impedem o dia de fechar) e caminhadas deles em andamento são canceladas.
CRITERIOS = ["1", "2", "3", "4"]
# Foco: se não vazio, só caminhadas destes critérios rodam (as dos outros ficam
# PAUSADAS nos seus perfis, sem perder nada). Na linha de comando, --criterios
# troca o foco (ex.: --criterios 1 2 3 4 para todos).
FOCO: List[str] = ["3", "4"]


def _alvo() -> List[str]:
    """Critérios que podem rodar agora (o foco, ou todos)."""
    return [c for c in CRITERIOS if c in FOCO] if FOCO else list(CRITERIOS)


def _motivos_perfis(fora_do_foco=()) -> str:
    """Uma linha dizendo por que cada perfil não pôde ser usado."""
    partes = []
    for p in load_profiles():
        w = p.get(CHAVE_CAMINHADA)
        if is_active(p):
            motivo = "em uso agora"
        elif not cookies_usable(p):
            motivo = "sem login (recapturar)"
        elif p["id"] in fora_do_foco:
            motivo = f"pausado no {w['criterio']}"
        elif NAO_CABE.get(p["id"]) == periodo_atual():
            motivo = "próximo vídeo não cabe no período"
        else:
            falta = DESCANSO_MIN_SECS - seconds_since(last_session(p))
            motivo = f"descansando (+{falta / 60:.0f} min)" if falta > 0 else "livre?"
        partes.append(f"{p['id']}: {motivo}")
    return "[" + "; ".join(partes) + "]"
N_WORKERS = 4                        # caminhadas em paralelo (ou --workers N)

# Períodos do dia (hora de início, hora de fim, nome): a sessão acaba quando
# o período muda. Uma caminhada que começa de manhã para quando vira tarde.
PERIODOS = [(6, 14, "diurno"), (14, 22, "tarde"), (22, 6, "noite")]
# Folga somada à estimativa de cada round (anúncios, abrir a página, escolher o
# próximo) ao decidir se o vídeo cabe no que resta do período
FOLGA_ROUND_SECS = 1 * 60
DESCANSO_MIN_SECS = 1 * 60          # descanso mínimo de um perfil entre sessões
# Caminhadas abertas (não concluídas) ao mesmo tempo, em dias diferentes
MAX_CAMINHADAS_ABERTAS = 4
SO_PERFIS: set = set()               # --perfis: só estes perfis rodam (vazio: todos)
# Menu de escolha do perfil: sem resposta nesse tempo, fica a opção padrão (1).
# 0 = não pergunta (sempre automático)
ESPERA_ESCOLHA_SECS = 1 * 60
LIMITE_SEM_LOGIN_SECS = 12 * 3600    # depois disso, a caminhada do perfil é abandonada
ESPERA_SEM_PERFIL_SECS = 1 * 60      # thread sem perfil livre espera e tenta de novo

TERMO_BUSCA = "eleições"

N_BARRA = 20                         # recomendados lidos da barra lateral (todos vão para o CSV)
# Considerados: os N_CONSIDERADOS primeiros recomendados ainda não assistidos nesta
# caminhada, na ordem da barra. Todos são avaliados; o próximo é o de maior nota
# entre os que passam no filtro de eleição.
N_CONSIDERADOS = 5
# selecao_por_titulo "top" (projeto feminismo): quantos, pelo título, de toda a barra
N_CONSIDERADOS_TITULO = 10
# Projeto clusters: prazo da coleta de comentários da rede inicial (50 vídeos da
# busca) e de cada round (os candidatos); quantos candidatos por round
PRAZO_BASE_SECS = 60 * 60
PRAZO_ROUND_SECS = 10 * 60
# Projeto clusters: um grupo novo com pelo menos tantos vídeos, que a caminhada não
# segue, vira uma caminhada nova (como os ramos do hierarquico)
MIN_GRUPO_RAMO = 5
# Rede inicial (og_clusters): os primeiros N_HOME_OG vídeos da home (depois de abrir a
# semente); se a home vier quase vazia, até MAX_A_SEGUIR recomendados "a seguir" dela
N_HOME_OG = 50
N_BUSCA_CONSENSO = 20    # dynamic: vídeos da busca de cada conta para o consenso da raiz
MAX_A_SEGUIR = 100
# Projeto hierarquico: rede inicial = os N_BUSCA_HIER primeiros vídeos da busca anônima
# + os N_A_SEGUIR_BASE "a seguir" (anônimos) de cada um (até ~930 vídeos), com os
# comentários coletados até PRAZO_BASE_HIER_SECS; cada cluster: N_ASSISTIR_LOTE dos
# vídeos dele sorteados e assistidos (um lote), depois a nova tentativa de divisão
N_BUSCA_HIER = 30
N_A_SEGUIR_BASE = 30
PRAZO_BASE_HIER_SECS = 6 * 3600
N_ASSISTIR_LOTE = 30
# Como o lote é escolhido entre os vídeos do cluster ainda não assistidos: "diverso"
# (o mais central e, um a um, o mais longe dos já escolhidos; hierarquia.mais_diversos)
# ou "aleatorio" (sorteio)
ESCOLHA_LOTE = "diverso"
# Fim do lote: o cluster é uma FOLHA (a caminhada acaba) só se o canal mais comum tem
# >= FRAC_CANAL_PARAR dos vídeos E a maior clique (todo par com >= LIMIAR_CLIQUE
# comentaristas em comum) cobre >= FRAC_CLIQUE_PARAR deles. Senão é dividido (o melhor
# k, sem o teste de permutação); sem divisão possível, outro lote do mesmo cluster,
# até MAX_LOTES_SEM_DIVISAO seguidos
FRAC_CANAL_PARAR = 0.5
FRAC_CLIQUE_PARAR = 0.5
LIMIAR_CLIQUE = 2
PRAZO_CLIQUE_SECS = 15
MAX_LOTES_SEM_DIVISAO = 3
# Divisão de um cluster (hierarquia.testar_divisao): cada lado com pelo menos MIN_LADO
# vídeos e MIN_LADO_FRAC do total, e silhueta maior que a de N_PERMUTACOES redes
# embaralhadas com p < ALFA_DIVISAO (rigoroso: o mesmo cluster é testado a cada round)
N_PERMUTACOES = 200
ALFA_DIVISAO = 0.01
MIN_LADO = 5
MIN_LADO_FRAC = 0.10
K_MAX = 8                         # k de 2 a K_MAX (hierarquia.ALGORITMO; o k de maior silhueta)
# A caminhada de um cluster acaba depois de tantos rounds SEGUIDOS em que o próximo vídeo
# veio do cluster de interesse, OU tantos seguidos em que não veio (trocar de cluster
# recomeça as duas contas; sem limite de horas)
RODADAS_PRESO = 30
LIMIAR_ELEICAO = 0.2
# Filtro de eleição: UMA pergunta só ao zero-shot ("This text is about Brazilian
# elections, Lula or Bolsonaro."), uma passada do modelo por parte do texto. Antes
# eram 3 rótulos separados ("brazilian elections", "Lula", "Bolsonaro", com o
# máximo entre eles), 3 passadas: ~3x mais lento. A chave do cache muda junto,
# então vídeos já avaliados são reavaliados com a pergunta nova.
ROTULOS_ELEICAO = ["Brazilian elections, Lula or Bolsonaro"]
EXIGIR_TRANSCRICAO = True            # candidato sem transcrição (nem do Whisper) não concorre
IDIOMAS = ("pt",)
# False: candidatos de QUALQUER língua concorrem (o filtro de eleição já seleciona
# o tema; o detector de língua às vezes errava). A coluna "portugues" continua no
# CSV, só como informação. A SEMENTE continua sendo um vídeo em português.
FILTRAR_PORTUGUES = False
PALAVRAS_POR_PARTE = 150             # cada parte (1 min de fala ≈ 130–160 palavras)

# Assiste o vídeo inteiro, até ASSISTIR_MAX_VIDEO_SECS em TEMPO DE VÍDEO (a 2x,
# 1 h de vídeo = 30 min de relógio). Vídeos mais longos podem ser escolhidos e
# abertos, mas a caminhada para aí. Depois disso (ou se o vídeo acabar), segue
# assim que a escolha do próximo estiver pronta.
ASSISTIR_MAX_VIDEO_SECS = 1 * 3600
# Projeto dynamic: enquanto a caminhada REFAZ o caminho até a direção (da raiz até achar o
# cluster), cada vídeo é assistido só até REPLAY_ASSISTIR_SECS de vídeo (a 2x: metade disso
# em tempo real). Esses rounds só levam a conta até lá; dentro do cluster, vídeo inteiro.
# None = vídeo inteiro também no replay.
REPLAY_ASSISTIR_SECS = 60
VELOCIDADE = 2.0
TICK_SECS = 2.0
# True: todas as janelas do Chrome (contas, candidatos, comentários) minimizam logo depois de
# abrir, e o foco volta para a janela em que você estava (dá para usar o computador). O vídeo
# continua tocando. --janelas-visiveis desliga: a página fica 'visível' para o YouTube, como para
# quem assiste de verdade, mas as janelas ficam na frente. Um captcha sempre vem para a frente.
MINIMIZAR_JANELAS = True
# Segurança: round que passe do tempo do vídeo (a 2x) + isto escolhe com o que tiver
LIMITE_ROUND_FOLGA_SECS = 30 * 60
# Prazo para dar o vídeo por visto: duração / VELOCIDADE * PRAZO_FOLGA + PRAZO_FOLGA_SECS de
# tempo real SEM anúncios (buffer e página lenta cabem na folga)
PRAZO_FOLGA = 1.25
PRAZO_FOLGA_SECS = 30
# Mais que isto em anúncios num round (anúncio que não acaba): desiste do round
ANUNCIOS_MAX_SECS = 10 * 60
# Memória (espaços: memoria.py): quanto o Whisper espera por memória antes de
# desistir do vídeo (fica sem transcrição; as caminhadas seguem assistindo)
ESPERA_WHISPER_SECS = 10 * 60
# Qualidade do vídeo na caminhada ("small" = 240p, "medium" = 360p, "large" = 480p,
# None = automática). Fixar poupa processador e internet; não muda o que é assistido.
QUALIDADE_VIDEO = "large"                  # 480p
COMENTARIOS_ASSISTIDO = None        # None = sem limite (o máximo que carregar enquanto assiste)
# Vídeo da caminhada: comentários E respostas, os que carregarem enquanto o vídeo
# toca e enquanto as notas dos considerados ficam prontas (não espera por mais)
N_SCREENSHOTS = 10                   # screenshots por vídeo (projetos antigos), em intervalos regulares
# Projeto dynamic: um screenshot a cada SCREENSHOT_A_CADA_SECS de VÍDEO (no meio de cada
# trecho: 5 s, 15 s, 25 s...; a 2x, um a cada 5 s de relógio). Vídeo de 1 h: 360 screenshots.
SCREENSHOT_A_CADA_SECS = 10

FOTO_HOME_A_CADA = 1                 # a cada quantos vídeos lê a home (aba da conta)
FOTO_BUSCA_A_CADA = 10               # a cada quantos vídeos lê a busca por TERMO_BUSCA
N_FOTO = 50

# Reinício do navegador a cada 5 ± 1 vídeos, com pausa curta (as sessões já
# têm descanso entre si)
browser_session.RESTART_EVERY_BASE = 5
browser_session.RESTART_PAUSE_BASE_SECS = 90
browser_session.RESTART_PAUSE_JITTER_SECS = 60
MAX_CRASHES = 3

FUNDAMENTOS_MORAIS = ("care", "fairness", "loyalty", "authority", "sanctity")
# Modelos que cada critério usa (além de tradução e zero-shot, usados por todos)
MODELOS_CRITERIO = {"1": [], "2": [f"mformer-{f}" for f in FUNDAMENTOS_MORAIS],
                    "3": ["ofensivo"], "4": ["preconceito"],
                    "voter": [f"mformer-{f}" for f in FUNDAMENTOS_MORAIS],
                    "cluster": [f"mformer-{f}" for f in FUNDAMENTOS_MORAIS]}
# Critérios de rede (votante.py): critério -> (modo, característica, modelo, opinião inicial).
# modo "perto": o candidato mais perto da opinião do usuário; "cluster": o do grupo de
# maior max(v_a). Característica: caracteristicas.NOMES. Modelo: "votante" (voter
# model) ou "axelrod". Opinião inicial: "fixa" (OPINIAO_INICIAL) ou "semente" (o spin
# da semente no round 1)
ESPEC_REDE = {"voter": ("perto", "moral", "votante", "fixa"),          # projeto feminismo
              "cluster": ("cluster", "moral", "votante", "fixa")}
for _tema in caracteristicas.NOMES:                                       # projeto temas
    for _modo, _nome in (("perto", "voter"), ("cluster", "cluster")):
        ESPEC_REDE[f"{_nome}_{_tema}"] = (_modo, _tema, "axelrod", "semente")
        MODELOS_CRITERIO[f"{_nome}_{_tema}"] = caracteristicas.MODELOS[_tema]
CRITERIOS_VOTANTE = tuple(ESPEC_REDE)
# Critério "voter" (projeto feminismo; ver votante.py): comentários lidos por vídeo
# (com respostas), opinião inicial do usuário e quanto ele mantém a própria
MAX_COMENTARIOS_VOTER = 1000
OPINIAO_INICIAL = [0.5] * len(FUNDAMENTOS_MORAIS)
CONVICCAO = 0.7
# Axelrod (projeto temas): tempo máximo de rodadas por round (faz pelo menos 3); o
# cálculo começa em segundo plano assim que os candidatos estão avaliados, com o vídeo
# ainda tocando, então quase sempre já está pronto quando o vídeo acaba
TEMPO_MAX_AXELROD_SECS = 90
# Critério 3: frase ofensiva = probabilidade de "offensive" >= isto
LIMIAR_OFENSIVO = 0.5

# Critério 2: quadro moral = vetor das 5 probabilidades do MFormer, média dos
# trechos ponderada pelas palavras. Lado do vídeo: os 3 minutos da transcrição
# (FRACOES_TRANSCRICAO), um trecho por minuto. Lado dos comentários: na ordem da
# página, agrupados em trechos de até PALAVRAS_POR_PARTE palavras. Os dois lados
# entram com o MESMO número de palavras (o menor dos dois, até PALAVRAS_MORAL).
# Menos de MIN_PALAVRAS_MORAL de um dos lados: o vídeo não concorre.
PALAVRAS_MORAL = 250
MIN_PALAVRAS_MORAL = 50
# "cosseno" (direção do quadro) ou "l1" (1 - média das diferenças absolutas,
# considera também a intensidade). As duas vão para o CSV; esta decide.
SIMILARIDADE_MORAL = "cosseno"

# Considerados: comentários lidos até somar estas palavras (nos dois critérios)
PALAVRAS_COMENTARIOS_CONSIDERADOS = 250
# Minutos da transcrição usados nas notas (1 min começando em cada fração do
# vídeo); o Whisper transcreve só eles
FRACOES_TRANSCRICAO = (0.25, 0.50, 0.75)

# Projetos: cada um com a sua pasta, estado, sementes, termo de busca,
# critérios e língua. As contas são as mesmas, mas cada projeto guarda a sua
# caminhada num campo próprio do perfil (CHAVE_CAMINHADA): um projeto nunca
# continua, cancela ou abandona a caminhada do outro. --projeto escolhe.
PROJETOS = {
    "eleicoes": {"pasta": "eleitoral", "prefixo": "eleitoral", "termo": "eleições",
                 "criterios": ["1", "2", "3", "4"], "foco": ["3", "4"], "idiomas": ("pt",),
                 "filtrar_idioma": False, "chave": "caminhada_atual",
                 "modelos_base": ["traducao", "whisper", "zeroshot"]},
    # Rede de comentaristas + Axelrod; só vídeos em inglês (sem tradução nem filtro de
    # eleição). Cada semente (nova busca por "feminism" quando a anterior já foi
    # pega por todos) é caminhada pelos 3 critérios, nesta ordem (2 em paralelo, o
    # 3º espera): moral e offensive escolhem pelo grupo de maior média dos spins
    # (nele, o de maior título); emotions, o spin mais perto do usuário (que começa
    # no spin da semente). Os considerados são os N_CONSIDERADOS_TITULO de melhor
    # título entre TODOS os da barra; comentários lidos no modo rápido.
    # (Dias antigos, com os critérios "voter" e "cluster", ficam como estão.)
    "feminismo": {"pasta": "feminismo", "prefixo": "feminismo", "termo": "feminism",
                  "criterios": ["cluster_moral", "cluster_offensive", "voter_emotions"],
                  "foco": [], "idiomas": ("en",), "filtrar_idioma": True,
                  "chave": "caminhada_atual_feminismo", "modelos_base": ["whisper"],
                  "ordem_fixa": True, "selecao_por_titulo": "top", "cluster_por_titulo": True,
                  "comentarios_rapidos": True,
                  # a cada 3 rounds os candidatos vêm da HOME da conta, não da barra
                  "home_a_cada": 3},
    # Caminhadas "atrás de um cluster" (interesse.py). Cada semente (dia): a CONTA
    # da 1ª caminhada (logada, histórico limpo) busca "feminism", abre o 1º
    # resultado (a semente) e lê a HOME: a semente + os N_HOME_OG primeiros da home
    # têm TODOS os comentários coletados (coletor_rapido, até PRAZO_BASE_SECS),
    # viram a rede e são agrupados (Louvain): os og_clusters. n og_clusters ->
    # n caminhadas, cluster_interest_1..n (em ordem; uma semente por vez). Cada caminhada começa no 1º vídeo da busca da CONTA
    # (logada) e, a cada round, coleta os comentários de TODOS os candidatos: os 30
    # primeiros "a seguir" E os 30 primeiros da home da conta (até PRAZO_ROUND_SECS), refaz a rede (ligação = cosseno:
    # comentaristas em comum / raiz(|A| x |B|)) e os grupos (Louvain) COM eles: um
    # candidato é do grupo de interesse se a clusterização o põe lá (pelo público, não
    # pelo título). Próximo vídeo: o do grupo de interesse mais ligado a ele. Quando o
    # interesse troca para um grupo novo k (o de público mais separado), a caminhada
    # passa a gravar em ..._cluster_interest_i_k_<conta>.csv; os OUTROS grupos novos
    # (com >= MIN_GRUPO_RAMO vídeos) viram caminhadas novas (cluster_interest_i.k), que
    # começam na âncora deles: a semente só acaba quando todos foram explorados.
    "clusters": {"pasta": "clusters", "prefixo": "feminism", "termo": "feminism",
                 "criterios": [], "foco": [], "idiomas": ("en",), "filtrar_idioma": True,
                 "chave": "caminhada_atual_clusters", "modelos_base": [],
                 "ordem_fixa": True, "modo": "clusters",
                 # a cada round os candidatos são os n_barra primeiros "a seguir" E os
                 # n_barra primeiros da HOME da conta (no lugar de "home a cada 3 rounds")
                 "home_e_barra": True, "n_barra": 30,
                 # sem períodos do dia: a caminhada segue até acabar; menu sem aviso no desktop
                 "sem_periodo": True, "avisar_menu": False},
    # Clusterização DINÂMICA (dinamico.py). Cada palavra-chave ("termos", a tabela do texto)
    # é um dia: TODAS as contas (uma por país) limpam o histórico e buscam a palavra; a raiz
    # sai do consenso das buscas (dinamico.raiz_por_consenso); cada conta abre a raiz e lê a
    # home, e a rede inicial é a raiz + as homes de todas (rede_inicial_paises). UM grafo e
    # UMA árvore de direções por dia, para todas as contas: a cada round de qualquer conta o
    # grafo cresce e é reagrupado (Leiden, CPM gamma 0,0006, clusters de 5+ vídeos, partida quente) e os clusters
    # são casados com as direções como em Greene et al. (2010): birth / continue / split /
    # merge / death criam e fecham direções. Cada direção aberta é uma caminhada (critério
    # dynamic_<rótulo>, em profundidade), feita pela conta que mais encontrou os vídeos dela
    # (dinamico.conta_pode). Próximo vídeo: um candidato da direção, sorteado, aberto com um
    # CLIQUE na miniatura (barra ou home); nenhum lá: abre direto o vídeo da direção mais
    # ligado a ela que nenhuma caminhada do dia viu. Ver dinamico.py.
    "dynamic": {"pasta": "dynamic", "prefixo": "feminism", "termo": "feminism",
                "termos": ["Cornell Seven", "Male Loneliness", "Clavicular", "GTA VI", "Gender Wars",
                           "Men", "Women", "Male", "Female", "Gender", "Marriage", "Feminism",
                           "High Value Man", "Feminine Modesty", "Incel", "Feminine Homemaking"],
                "criterios": [], "foco": [], "idiomas": ("en",), "filtrar_idioma": False,
                "chave": "caminhada_atual_dynamic", "modelos_base": [],
                "ordem_fixa": True, "modo": "dynamic",
                "home_e_barra": True, "n_barra": 30,
                "sem_periodo": True, "avisar_menu": False},
    # hierarchical_clusters (hierarquia.py). Cada semente (dia): rede inicial = os
    # N_BUSCA_HIER primeiros vídeos da busca anônima por "feminism" + os N_A_SEGUIR_BASE
    # "a seguir" (anônimos) de cada um; comentários (até PRAZO_BASE_HIER_SECS) e 1ª
    # divisão (hierarquia.DISTANCIA e ALGORITMO): caminhadas h_1, h_2... Caminhada do cluster X:
    # escolhe N_ASSISTIR_LOTE vídeos de X (ESCOLHA_LOTE: os mais diversos entre si) e
    # assiste um por round (abrindo o vídeo direto, sem
    # clicar); os "a seguir" de cada um têm os comentários coletados e entram na árvore
    # como a clusterização os poria (hierarquia.Colocador: originais da divisão + o
    # vídeo). No fim do lote (decidir_cluster): se um canal tem >= 50% dos vídeos de X E
    # a maior clique cobre >= 50% deles, X é folha e a caminhada acaba; senão X é
    # dividido (o melhor k): a caminhada segue X.1 (o maior grupo) com um lote novo e
    # X.2, X.3... viram caminhadas novas (sem refazer nada); sem divisão possível, outro
    # lote de X (até MAX_LOTES_SEM_DIVISAO seguidos). A home não é usada para escolher: só é
    # registrada a cada foto_home_a_cada vídeos. Caminhadas novas: em largura.
    "hierarquico": {"pasta": "hierarquico", "prefixo": "feminism", "termo": "feminism",
                    "criterios": [], "foco": [], "idiomas": ("en",), "filtrar_idioma": True,
                    "chave": "caminhada_atual_hier", "modelos_base": [], "ordem_fixa": True,
                    "modo": "hierarquico", "n_barra": 30, "sem_periodo": True,
                    "avisar_menu": False,
                    # língua: basta 1 palavra em inglês no título (PALAVRAS_INGLES)
                    "idioma_simples": True, "foto_home_a_cada": 5,
                    # 4 caminhadas ao mesmo tempo; as que sobram esperam ramos novos
                    "workers": 4},
    # Lista de palavras-semente: cada palavra dá UMA semente (um "dia"), usada uma
    # vez por cada critério; critérios em ordem fixa; modelo de Axelrod (votante.py)
    "temas": {"pasta": "temas", "prefixo": "temas", "termo": "feminism",
              "termos": ["feminism"],
              "criterios": [f"{modo}_{tema}" for tema in caracteristicas.NOMES
                            for modo in ("voter", "cluster")],
              "foco": [], "idiomas": ("en",), "filtrar_idioma": True,
              "chave": "caminhada_atual_temas", "modelos_base": ["whisper"], "ordem_fixa": True,
              # Os 5 considerados saem do vetor do TÍTULO de todos os da barra
              # (votante.escolher_considerados), não dos 5 primeiros da barra
              "selecao_por_titulo": True},
}
PROJETO = "eleicoes"
CHAVE_CAMINHADA = "caminhada_atual"
PREFIXO = "eleitoral"
PASTA = "eleitoral"
ESTADO_PATH = os.path.join(PASTA, "estado.json")
TRACKER_CSV = os.path.join(PASTA, "tracker_eleitoral.csv")
SEMENTES_CSV = os.path.join(PASTA, "sementes_eleitoral.csv")
LOG_DIR = os.path.join(PASTA, "logs")
SCREENSHOTS_DIR = os.path.join(PASTA, "screenshots")

PARAR = threading.Event()

# ---------------------------------------------------------------------------
# Log, notificação e CSV
# ---------------------------------------------------------------------------

_trava_log = threading.Lock()
_TERMINAL = sys.__stdout__
# --detalhado: tudo o que vai para o log também aparece no terminal, com [caminhada] na frente
DETALHADO = False
COMPLETO_LOG = os.path.join(LOG_DIR, "completo.log")


def _arquivo(linha: str, nome: str) -> None:
    os.makedirs(LOG_DIR, exist_ok=True)
    with open(os.path.join(LOG_DIR, f"{nome}.log"), "a", encoding="utf-8") as f:
        f.write(linha + "\n")


def log(msg: str) -> None:
    """Só para o arquivo de log (detalhes que não precisam aparecer no terminal)."""
    nome = threading.current_thread().name
    linha = f"{datetime.now():%H:%M:%S} [{nome}] {msg}"
    with _trava_log:
        _arquivo(linha, nome)
        _arquivo(linha, "completo")
        if DETALHADO:
            _TERMINAL.write(linha + "\n")
            _TERMINAL.flush()


RECURSOS_SECS = 600            # a cada quantos segundos o uso da máquina vai para o log


def iniciar_monitor_recursos(parar: threading.Event) -> None:
    """
    A cada RECURSOS_SECS, uma linha no log (e num CSV) com o que pode ir se
    acumulando numa execução longa (na pasta de logs, recursos.csv): memória livre, a memória deste programa, os processos
    do Chrome/chromedriver na máquina, os navegadores no registro, as threads e os arquivos
    abertos. Se a máquina "pesa" com o tempo, a coluna que sobe diz o que está sobrando.
    """
    import psutil
    from account_cookies import _ler_navegadores

    def medir():
        eu = psutil.Process()
        chrome = driver = 0
        for q in psutil.process_iter(["name"]):
            nome = (q.info.get("name") or "").lower()
            if "chromedriver" in nome or nome.startswith("undetected"):
                driver += 1
            elif "chrome" in nome or "chromium" in nome:
                chrome += 1
        try:
            arquivos = eu.num_fds()
        except Exception:
            arquivos = None
        filhos = eu.children(recursive=True)
        return {"timestamp": agora(),
                "ram_livre_mb": int(psutil.virtual_memory().available / 2 ** 20),
                "swap_usado_mb": int(psutil.swap_memory().used / 2 ** 20),
                "programa_mb": int(eu.memory_info().rss / 2 ** 20),
                "filhos_mb": int(sum(_rss(f) for f in filhos) / 2 ** 20),
                "processos_chrome": chrome, "processos_chromedriver": driver,
                "navegadores_registrados": len(_ler_navegadores()),
                "threads": threading.active_count(), "arquivos_abertos": arquivos,
                "carga_1min": round(os.getloadavg()[0], 2)}

    def _rss(q):
        try:
            return q.memory_info().rss
        except psutil.Error:
            return 0

    def laco():
        while True:
            try:
                r = medir()
                log("[recursos] " + ", ".join(f"{k} {v}" for k, v in r.items() if k != "timestamp"))
                anexar_csv(os.path.join(LOG_DIR, "recursos.csv"), list(r), [r])
            except Exception as e:
                log(f"[recursos] não deu para medir ({type(e).__name__}).")
            if parar.wait(RECURSOS_SECS):
                return

    threading.Thread(target=laco, name="recursos", daemon=True).start()


def tela(msg: str) -> None:
    """Aparece no terminal (o que importa acompanhar) e vai para o log."""
    nome = threading.current_thread().name.replace("-prefetch", "")
    linha = f"{datetime.now():%H:%M:%S} {msg}"
    with _trava_log:
        _TERMINAL.write((f"{datetime.now():%H:%M:%S} [{nome}] {msg}" if DETALHADO else linha) + "\n")
        _TERMINAL.flush()
        _arquivo(f"{datetime.now():%H:%M:%S} [{nome}] {msg}", nome)
        _arquivo(linha, "completo")


class _SaidaSilenciosa:
    """
    Substitui stdout/stderr: TUDO vai para eleitoral/logs/completo.log; no
    terminal só passam erros (linhas com Erro/Error/Exception/falha/!!! e os
    tracebacks inteiros). Avisos de bibliotecas, barras de progresso e
    mensagens de rotina ficam só no arquivo.
    """
    _ERRO = re.compile(r"Traceback|Error|Erro|ERRO|Exception|falh(a|ou)|!!!", re.I)

    def __init__(self):
        self._buf = threading.local()
        self._em_traceback = False

    def write(self, s: str) -> int:
        buf = getattr(self._buf, "v", "") + s
        *linhas, resto = buf.split("\n")
        self._buf.v = resto
        for linha in linhas:
            with _trava_log:
                _arquivo(linha, "completo")
                mostrar = bool(self._ERRO.search(linha)) or (DETALHADO and linha.startswith("["))
                if linha.startswith("Traceback"):
                    self._em_traceback = True
                elif self._em_traceback:
                    mostrar = True
                    if linha and not linha.startswith((" ", "\t", "During", "The above")):
                        self._em_traceback = False       # linha final do traceback
                if mostrar and linha.strip():
                    _TERMINAL.write(linha + "\n")
                    _TERMINAL.flush()
        return len(s)

    def flush(self) -> None:
        pass

    def isatty(self) -> bool:
        return False


def _seg(x) -> str:
    """Segundos para o log detalhado ('?' se desconhecido)."""
    return "?" if x is None else f"{float(x):.0f} s"


def notificar(msg: str) -> None:
    tela("!!! " + msg)
    _TERMINAL.write("\a")
    _TERMINAL.flush()
    if shutil.which("notify-send"):
        try:
            subprocess.run(["notify-send", "-u", "critical", "Caminhada eleitoral", msg], timeout=5)
        except Exception:
            pass


# Verificação de robô (captcha) em qualquer página: browser_session.safe_get espera a
# pessoa resolver sem recarregar; aqui ela ganha a notificação e para de esperar no Ctrl+C
browser_session.AVISO_CAPTCHA = notificar
browser_session.PARAR_ESPERA = PARAR.is_set

_trava_csv = threading.Lock()


def anexar_csv(path: str, campos: List[str], linhas: List[Dict]) -> None:
    if not linhas:
        return
    with _trava_csv:
        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
        novo = not os.path.isfile(path)
        if not novo:                         # arquivo de versão anterior: segue o cabeçalho dele
            with open(path, newline="", encoding="utf-8") as f:
                campos = next(csv.reader(f), None) or campos
        with open(path, "a", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=campos, extrasaction="ignore")
            if novo:
                w.writeheader()
            w.writerows(linhas)


def arquivo_caminhada(tipo: str, w: Dict, perfil: str) -> str:
    # projeto clusters: cada troca de interesse (k) acrescenta "_k" ao nome
    trilha = "".join(f"_{k}" for k in w.get("trilha", []))
    return os.path.join(PASTA, f"{tipo}_{PREFIXO}_{w['dia']}_{w['criterio']}{trilha}_{perfil}.csv")


def videos_assistidos(w: Dict, perfil: str) -> set:
    """Vídeos já assistidos nesta caminhada (lidos do CSV dela; vale depois de reiniciar)."""
    path = arquivo_caminhada("caminhada", w, perfil)
    vistos = set()
    if os.path.isfile(path):
        with _trava_csv, open(path, newline="", encoding="utf-8") as f:
            vistos = {row["video_id"] for row in csv.DictReader(f) if row.get("video_id")}
    # projeto clusters: a caminhada troca de arquivo quando troca de interesse
    return (vistos | set((w.get("clusters") or {}).get("assistidos", []))
            | set((w.get("dyn") or {}).get("assistidos", [])))


# Metadados guardados de TODOS os vídeos (caminhada, recomendados, fotografias, sementes)
CAMPOS_META = ["titulo", "canal", "data_publicacao", "duracao", "num_views", "num_likes",
               "num_comentarios"]
# prob_eleicao = nota do tópico (eleição); nota_criterio = nota do critério da caminhada
CAMPOS_ENGAJAMENTO = ["prop_comentarios", "prop_likes"]
# Critério "voter": quadro moral e spin do vídeo assistido, opinião do usuário depois
# deste vídeo e distância do escolhido até ela (vazios nos outros critérios)
CAMPOS_VOTER = ["moral_video", "vetor", "spin_assistido", "opiniao_usuario", "distancia_escolhido",
                # Tamanho da rede e (Axelrod) fração das rodadas que congelaram, varreduras
                # e culturas diferentes no fim, em média
                "rede_videos", "rede_arestas", "axelrod_congelou", "axelrod_varreduras",
                "axelrod_culturas", "axelrod_rodadas",
                # Critério "cluster": o grupo vencedor (média dos spins, tamanho), quantos
                # grupos de 2+ vídeos havia e se o escolhido era do grupo (senão: o mais perto)
                "cluster_va", "cluster_tamanho", "n_clusters", "escolhido_no_cluster"]
# Projeto hierarquico: a divisão tentada no round, o ramo novo, as tentativas sem divisão
CAMPOS_HIER = ["lote", "no_lote", "membros_interesse", "novos_no_interesse", "sem_lugar_round",
               "frac_canal", "canal_dominante", "frac_clique", "lotes_sem_divisao",
               "k", "silhueta", "p_permutacao", "silhueta_nula_95", "lados", "motivo_divisao",
               "dividiu_em", "ramo_novo", "escolha_hier"]
# Projeto hierarquico: de onde veio cada vídeo da rede inicial
CAMPOS_REDE_INICIAL = ["video_id", "origem", "posicao", "a_seguir_de", "titulo", "canal",
                       "entrou", "motivo_fora"]
# Projeto clusters: o interesse no round, o grupo do escolhido, a rede e as trocas
CAMPOS_CLUSTERS = ["interesse", "proximo_cluster", "n_clusters_rede", "videos_rede", "arestas_rede",
                   "clusters_novos", "trocou_interesse_para", "ramos_novos",
                   "seguidos_no_cluster", "seguidos_fora_do_cluster", "comentarios_round",
                   "segundos_comentarios"]
# Projeto dynamic: a direção, a escolha e o estado do grafo compartilhado no round
CAMPOS_DINAMICO = ["direcao", "motivo_dinamico", "gamma", "clusters_rede", "videos_rede_dinamica",
                   "eventos_round", "direcoes_abertas", "seguidos_direcao", "refeito_do_zero",
                   "ari_quente_zero", "ari_round_anterior",
                   "rodada_dinamica"]   # o reagrupamento (dinamico.processar) deste round: visualizar_dinamico.py
CAMPOS_EVENTOS_DINAMICO = ["rodada", "timestamp", "perfil", "direcao_da_conta", "cluster_novo", "videos",
                           "em_comum", "tipo", "fusao", "de", "de_direcoes", "sim", "direcao"]
CAMPOS_CAMINHADA = (["passo", "timestamp", "video_id"] + CAMPOS_META + CAMPOS_ENGAJAMENTO
                    + ["prob_eleicao", "nota_criterio", "assistido_video_seg",
                       "assistido_acumulado_seg", "recomendados_sem_login",
                       "assistido_real_seg", "assistido_alvo_seg", "ads",
                       "comentarios_coletados", "respostas_coletadas", "screenshots",
                       "next_video", "proximo_autoplay", "candidatos_avaliados", "escolha",
                       "origem",        # de onde vieram os candidatos: "barra" ou "home"
                       "aberto_por"]    # dynamic: clique_barra / clique_home / url (e por quê)
                    + CAMPOS_VOTER + CAMPOS_CLUSTERS + CAMPOS_HIER + CAMPOS_DINAMICO)
CAMPOS_MORAL = ["moral_video", "moral_comentarios", "sim_cosseno", "sim_l1", "palavras_moral"]
# Critérios 3 e 4 (só a transcrição): frases avaliadas, ofensivas, preconceito por tipo
CAMPOS_ODIO = ["frases_avaliadas", "frases_ofensivas", "prob_ofensiva_media",
               "preconceito_tipo", "preconceito_partes"]
CAMPOS_RECOMENDACOES = (["passo", "timestamp", "posicao", "video_id"] + CAMPOS_META
                        + CAMPOS_ENGAJAMENTO
                        + ["tipo", "portugues", "considerado", "avaliado", "status", "tem_transcricao",
                           "fonte_transcricao", "prob_eleicao", "nota_criterio"] + CAMPOS_MORAL
                        + CAMPOS_ODIO + ["vetor", "spin", "comentaristas", "cluster",
                                         # projeto temas: vetor do título e por que foi considerado
                                         "vetor_titulo", "motivo_considerado",
                                         # "barra" ou "home" (projeto feminismo: home a cada 3);
                                         # clusters: também "barra+home" e a posição (0 = 1ª) em cada uma
                                         "origem", "posicao_barra", "posicao_home"])
CAMPOS_FOTO = ["passo", "timestamp", "posicao", "video_id"] + CAMPOS_META
# Critérios de rede: retrato da rede a cada round (gephi_rede.py monta a linha do tempo)
CAMPOS_REDE_NOS = ["passo", "timestamp", "video_id", "papel", "escolhido", "vetor", "spin",
                   "cluster", "comentaristas"]
CAMPOS_REDE_ARESTAS = ["passo", "origem", "destino", "peso"]
CAMPOS_TRACKER = ["dia", "criterio", "perfil", "passo", "timestamp", "video_id"]
CAMPOS_SEMENTES = ["dia", "video_id"] + CAMPOS_META + ["tipo", "timestamp"]


CAMPOS_SEM_LOGIN = ["passo", "timestamp", "video_assistido", "posicao", "video_id"]


def assistido_no_csv(w: Dict, perfil: str) -> float:
    """Tempo de vídeo já assistido pela caminhada (soma da coluna assistido_video_seg do CSV)."""
    path = arquivo_caminhada("caminhada", w, perfil)
    if not os.path.isfile(path):
        return 0.0
    with _trava_csv, open(path, newline="", encoding="utf-8") as f:
        return sum(_float(r.get("assistido_video_seg")) or 0.0 for r in csv.DictReader(f))


TEMPOS_CSV = os.path.join(PASTA, "tempos.csv")
CAMPOS_TEMPOS = ["timestamp", "perfil", "dia", "criterio", "passo", "etapa", "video_id", "segundos"]


def registrar_tempos(w: Dict, perfil: str, passo: int, tempos: Dict[str, float],
                     video_id: str = "") -> None:
    """Quanto cada etapa levou (eleitoral/tempos.csv), para achar os gargalos."""
    ts = agora()
    anexar_csv(TEMPOS_CSV, CAMPOS_TEMPOS, [
        {"timestamp": ts, "perfil": perfil, "dia": w["dia"], "criterio": w["criterio"],
         "passo": passo, "etapa": etapa, "video_id": video_id, "segundos": round(seg, 2)}
        for etapa, seg in tempos.items()])


def _float(x):
    try:
        return float(x)
    except (TypeError, ValueError):
        return None


def agora() -> str:
    return datetime.now().isoformat(timespec="seconds")


# ---------------------------------------------------------------------------
# Períodos do dia
# ---------------------------------------------------------------------------

def _periodo(t: datetime):
    """(nome, início, fim) do período de PERIODOS que contém t."""
    def em(dia, hora):
        return dia.replace(hour=hora, minute=0, second=0, microsecond=0)
    for ini, fim, nome in PERIODOS:
        if ini < fim and ini <= t.hour < fim:
            return nome, em(t, ini), em(t, fim)
        if ini > fim and t.hour >= ini:                    # passa da meia-noite (22–6)
            return nome, em(t, ini), em(t + timedelta(days=1), fim)
        if ini > fim and t.hour < fim:
            return nome, em(t - timedelta(days=1), ini), em(t, fim)
    raise ValueError(f"Nenhum período de PERIODOS contém {t:%H:%M}.")


def periodo_atual() -> str:
    """Ex.: "2026-10-19 tarde" (a noite leva a data em que começou)."""
    nome, inicio, _ = _periodo(datetime.now())
    return f"{inicio:%Y-%m-%d} {nome}"


def fim_do_periodo() -> float:
    return _periodo(datetime.now())[2].timestamp()


def inicio_periodo_atual() -> str:
    """Início do período atual (ISO): ordena os períodos no tempo."""
    return _periodo(datetime.now())[1].isoformat(timespec="seconds")


# Perfil -> período em que o próximo vídeo dele não coube (fica de fora até o
# período mudar; a thread pega outro perfil)
NAO_CABE: Dict[str, str] = {}


# ---------------------------------------------------------------------------
# Metadados (API do YouTube; cliente por thread, o da biblioteca não é thread-safe)
# ---------------------------------------------------------------------------

_local = threading.local()
_cache_meta: Dict[str, Optional[List]] = {}
_trava_meta = threading.Lock()


# Quota da API acabou: a caminhada NÃO para. Os metadados de quem falta saem do oEmbed
# do YouTube (sem quota, sem chave: só título e canal), o bastante para a língua (pelo
# título) e o tipo (short: e_short; live não dá para saber). Esses vídeos vão para
# <PASTA>/metadados_pendentes.json; quando a quota volta, a primeira chamada de metadados
# já busca os pendentes junto e grava os completos em <PASTA>/metadados_tardios.csv (os
# CSVs dos rounds ficam como foram gravados, com os campos que faltaram vazios; a
# análise junta os dois pelo video_id).
CAMPOS_TARDIOS = ["video_id", "coletado_em", "titulo", "descricao", "num_likes", "num_views",
                  "num_comentarios", "data_publicacao", "canal", "categoria", "idioma", "duracao",
                  "live", "foi_live"]
_provisorios: Set[str] = set()          # no cache só com o oEmbed (refaz pela API quando der)


class _QuotaMeta(Exception):
    pass


def _pendentes_path() -> str:
    return os.path.join(PASTA, "metadados_pendentes.json")


def _pendentes(somar: Iterable[str] = (), tirar: Iterable[str] = ()) -> List[str]:
    """A lista de vídeos sem metadados completos (com trava; somar/tirar antes de devolver)."""
    os.makedirs(PASTA, exist_ok=True)
    with open(_pendentes_path() + ".lock", "w") as lk:
        fcntl.flock(lk, fcntl.LOCK_EX)
        try:
            with open(_pendentes_path(), encoding="utf-8") as f:
                lista = json.load(f)
        except (OSError, ValueError):
            lista = []
        somar, tirar = list(somar), set(tirar)
        if somar or tirar:
            lista = [v for v in dict.fromkeys(lista + somar) if v not in tirar]
            tmp = _pendentes_path() + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(lista, f)
            os.replace(tmp, _pendentes_path())
        return lista


def _videos_list(lote: List[str]) -> Dict:
    """videos().list de até 50 vídeos (1 unidade de quota, no contador do dia). Quota
    acabou: _QuotaMeta (a API fica de lado até a meia-noite do Pacífico)."""
    from googleapiclient.errors import HttpError
    if not coletor_rapido.api_disponivel():
        raise _QuotaMeta()
    try:
        coletor_rapido.registrar_gasto(1)
        return _local.api.videos().list(part="snippet,statistics,contentDetails,liveStreamingDetails",
                                        id=",".join(lote)).execute(num_retries=API_RETRIES)
    except HttpError as e:
        try:
            motivo = json.loads(e.content)["error"]["errors"][0]["reason"]
        except (ValueError, KeyError, IndexError, TypeError):
            motivo = ""
        if motivo in ("quotaExceeded", "dailyLimitExceeded"):
            if coletor_rapido._pausar_api():
                tela("!!! A quota da API acabou: as caminhadas seguem com título e canal do oEmbed "
                     "(sem quota); o resto dos metadados fica pendente até a meia-noite do Pacífico "
                     f"({_pendentes_path()}).")
            raise _QuotaMeta() from None
        # só o código e o motivo: str(e) tem a URL com a chave da API
        raise RuntimeError(f"API (metadados): HTTP {e.resp.status} {motivo}".strip()) from None


def _meta_oembed(vid: str) -> Optional[List]:
    """Título e canal pelo oEmbed (sem quota); None = removido / privado / sem resposta."""
    url = ("https://www.youtube.com/oembed?format=json&url="
           + urllib.parse.quote(f"https://www.youtube.com/watch?v={vid}", safe=""))
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"}),
                                    timeout=10) as r:
            d = json.loads(r.read().decode("utf-8"))
    except Exception:
        return None
    return [d.get("title"), None, None, None, None, None, d.get("author_name"),
            None, None, None, None, None, False]


def _gravar_tardios(achados: Dict[str, List]) -> None:
    arq = os.path.join(PASTA, "metadados_tardios.csv")
    novo = not os.path.isfile(arq)
    with open(arq, "a", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        if novo:
            w.writerow(CAMPOS_TARDIOS)
        for v, m in achados.items():
            w.writerow([v, agora(), m[0], m[1], m[2], m[3], m[4], m[5], m[6], m[7], m[8],
                        duracao_segundos(m[9]), m[11], m[12]])


def metadados(ids: List[str]) -> Dict[str, Optional[List]]:
    """{id: [titulo, descricao, likes, views, comentarios, data, canal, categoria, idioma, duracao,
    rating, live, foi_live]}. Sem quota: só título e canal (oEmbed), e o vídeo fica pendente."""
    if not hasattr(_local, "api"):
        _local.api = build("youtube", "v3", developerKey=YOUTUBE_API_KEY)
    with _trava_meta:
        faltando = [v for v in dict.fromkeys(ids) if v not in _cache_meta or v in _provisorios]
    pendentes = _pendentes() if coletor_rapido.api_disponivel() else []
    pedir = list(dict.fromkeys(faltando + pendentes))
    sem_quota: List[str] = []
    for i in range(0, len(pedir), 50):
        lote = pedir[i:i + 50]
        if sem_quota:
            sem_quota += lote
            continue
        try:
            resp = _videos_list(lote)
        except _QuotaMeta:
            sem_quota += lote
            continue
        # + [11] liveBroadcastContent ("live", "upcoming", "none"), [12] já foi live
        achados = {it["id"]: _metadata_from_item(it)
                   + [it.get("snippet", {}).get("liveBroadcastContent"),
                      "liveStreamingDetails" in it]
                   for it in resp.get("items", [])}
        tardios = {v: achados[v] for v in lote if v in achados and (v in _provisorios or v in pendentes)}
        if tardios:
            _gravar_tardios(tardios)
        resolvidos = [v for v in lote if v in pendentes or v in _provisorios]
        if resolvidos:
            _pendentes(tirar=resolvidos)                 # removido / privado também sai
        with _trava_meta:
            for v in lote:
                _cache_meta[v] = achados.get(v)
                _provisorios.discard(v)
    falta = [v for v in sem_quota if v in set(faltando)]
    if falta:
        with ThreadPoolExecutor(max_workers=8) as ex:
            provis = dict(zip(falta, ex.map(_meta_oembed, falta)))
        with _trava_meta:
            for v, m in provis.items():
                if v not in _cache_meta or v in _provisorios:
                    _cache_meta[v] = m
                    _provisorios.add(v)
        _pendentes(somar=[v for v, m in provis.items() if m is not None])
    with _trava_meta:
        return {v: _cache_meta.get(v) for v in ids}


# Só VÍDEOS comuns contam (semente, considerados, próximo): não shorts, não lives
# (ao vivo agora, agendadas, nem gravações de lives que já passaram)
_cache_short: Dict[str, Optional[bool]] = {}


class _SemRedirecionar(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None                            # a resposta 30x volta como erro, sem seguir


def e_short(vid: str) -> Optional[bool]:
    """
    youtube.com/shorts/<id> abre (200) num short e redireciona (30x) para /watch
    num vídeo comum. None = não deu para saber (rede).
    """
    if vid not in _cache_short:
        pedido = urllib.request.Request(f"https://www.youtube.com/shorts/{vid}", method="HEAD",
                                        headers={"User-Agent": "Mozilla/5.0"})
        try:
            urllib.request.build_opener(_SemRedirecionar).open(pedido, timeout=10)
            _cache_short[vid] = True
        except urllib.error.HTTPError as e:
            _cache_short[vid] = False if 300 <= e.code < 400 else None
        except Exception:
            _cache_short[vid] = None
    return _cache_short[vid]


def tipo_video(vid: str, meta: Optional[List], url: str = "") -> str:
    """video | short | live (ao vivo agora) | agendado | live_gravada | sem_dados."""
    if not meta:
        return "sem_dados"                     # removido, privado...
    transmissao = meta[11] if len(meta) > 11 else None
    if transmissao == "live":
        return "live"
    if transmissao == "upcoming":
        return "agendado"
    if len(meta) > 12 and meta[12]:
        return "live_gravada"
    if "/shorts/" in url:
        return "short"
    short = e_short(vid)
    if short is None:                          # sem resposta: shorts têm até 3 min
        dur = duracao_segundos(meta[9])
        short = dur is not None and dur <= 60
    return "short" if short else "video"


def tipos_videos(ids: List[str], metas: Dict, urls: Dict[str, str] = None) -> Dict[str, str]:
    """tipo_video de vários vídeos, em paralelo (a checagem de short é uma requisição)."""
    urls = urls or {}
    with ThreadPoolExecutor(max_workers=8) as ex:
        return dict(zip(ids, ex.map(lambda v: tipo_video(v, metas.get(v), urls.get(v, "")), ids)))


def duracao_segundos(iso: Optional[str]) -> Optional[float]:
    m = re.fullmatch(r"P(?:(\d+)D)?T?(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?", iso or "")
    if not m or not iso:
        return None
    d, h, mi, s = (int(x or 0) for x in m.groups())
    return float(d * 86400 + h * 3600 + mi * 60 + s)


def campos_meta(meta: Optional[List]) -> Dict:
    """As colunas de CAMPOS_META a partir dos metadados da API."""
    m = meta or [None] * 11
    return {"titulo": m[0], "num_likes": m[2], "num_views": m[3],
            "num_comentarios": m[4], "data_publicacao": m[5], "canal": m[6],
            "duracao": duracao_segundos(m[9])}


def segundos_estimados(vid: str) -> float:
    """Tempo de relógio estimado para um round com este vídeo."""
    m = metadados([vid])[vid]
    dur = (duracao_segundos(m[9]) if m else None) or 0
    return min(dur, ASSISTIR_MAX_VIDEO_SECS) / VELOCIDADE + FOLGA_ROUND_SECS


def cabe_no_periodo(vid: str) -> bool:
    if PROJETOS[PROJETO].get("sem_periodo"):    # projeto sem períodos: sempre cabe
        return True
    return time.time() + segundos_estimados(vid) <= fim_do_periodo()


def em_ingles(meta: Optional[List]) -> bool:
    """Idioma declarado do vídeo (API) é inglês: o texto vai direto aos classificadores."""
    return bool(meta) and str(meta[8] or "").lower().startswith("en")


# Filtro simples de inglês (projeto com "idioma_simples"): basta UMA destas palavras no
# título. Ficaram de fora as que também são comuns em português/espanhol/francês
# ("a", "no", "me", "do", "on", "son", "as", "de", "e", "en", "la", "por"...)
PALAVRAS_INGLES = frozenset("""
the and of to in is are was were be been being this that these those with for from about
what why how when who where which you your yours i i'm im my we our they their them he his
she her it it's its not don't dont doesn't can't cant won't isn't aren't will would should
could have has had does did get gets got just all more most than then there here out up
down over after before into against between without because but or if so like really
women woman men man feminist feminists feminism girl girls boy boys people world life love
truth best new ever every never always talk talks debate interview story news watch react
reacts reaction explained explains think know want need make makes say says said first
time day way right wrong rights equality gender modern toxic masculinity dating marriage
wife husband mother mom dad father kids children good bad end must still even also only
why's what's here's there's let's you're they're we're she's he's
""".split())


def tem_palavra_inglesa(titulo: Optional[str]) -> bool:
    return any(w in PALAVRAS_INGLES for w in re.findall(r"[a-z']+", (titulo or "").lower()))


def em_portugues(meta: Optional[List]) -> bool:
    """O vídeo é da língua do projeto (IDIOMAS); com "idioma_simples": 1 palavra em inglês no título."""
    if meta is None:
        return False
    if PROJETOS[PROJETO].get("idioma_simples"):
        return tem_palavra_inglesa(meta[0])
    return decide_language(meta[0], "", meta[8], IDIOMAS, False)[0]      # sem a descrição


# ---------------------------------------------------------------------------
# Estado dos dias (eleitoral/estado.json)
# ---------------------------------------------------------------------------

_trava_estado = threading.RLock()
_trava_dia_novo = threading.Lock()


@contextlib.contextmanager
def estado_travado():
    """Lê o estado com trava (threads e processos) e grava ao sair."""
    os.makedirs(PASTA, exist_ok=True)
    with _trava_estado, open(ESTADO_PATH + ".lock", "w") as lk:
        fcntl.flock(lk, fcntl.LOCK_EX)
        try:
            est = {"dias": {}}
            if os.path.isfile(ESTADO_PATH):
                with open(ESTADO_PATH, encoding="utf-8") as f:
                    est = json.load(f)
            yield est
            tmp = ESTADO_PATH + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(est, f, ensure_ascii=False, indent=1)
            os.replace(tmp, ESTADO_PATH)
        finally:
            fcntl.flock(lk, fcntl.LOCK_UN)


def _ultimo_dia(est) -> Optional[int]:
    return max((int(d) for d in est["dias"]), default=None)


def buscar_semente(termo: Optional[str] = None, perfil: Optional[str] = None) -> Dict:
    """
    1º VÍDEO comum (não short, não live) da busca anônima por TERMO_BUSCA (sem
    filtro de duração; de língua só no projeto que filtra a língua, ex.:
    feminismo, só inglês). Projeto clusters, com `perfil`: a busca é feita pela
    CONTA (logada, histórico limpo), que abre o 1º resultado e lê a HOME: os
    og_clusters vêm desses vídeos (ver videos_og).
    """
    logado = bool(_modo_clusters() and perfil)
    if logado:
        driver = start_session(perfil)
        if not clear_watch_history(driver, 10):
            log(f"{perfil}: não consegui limpar o histórico antes da rede inicial.")
    else:
        driver = _new_driver(incognito=True)
    minimizar(driver)
    try:
        termo = termo or TERMO_BUSCA
        safe_get(driver, "https://www.youtube.com/results?search_query=" + termo)
        time.sleep(random.uniform(3, 5))
        ids = ids_na_pagina(driver, "ytd-search", 2 * N_BUSCA_HIER if _modo_hier() else 20)
        metas = metadados(ids)
        if _modo_hier():                       # a rede inicial: busca + "a seguir" de cada um
            return _semente_hier(driver, termo, ids, metas)
        for vid in ids:                        # na ordem da busca: o 1º que for vídeo
            tipo = tipo_video(vid, metas.get(vid))
            if tipo == "video" and FILTRAR_PORTUGUES and not em_portugues(metas.get(vid)):
                tipo = f"lingua_errada ({IDIOMAS})"
            if tipo == "video":
                extra = {}
                if _modo_clusters():           # og_clusters: a semente + os vídeos da home
                    extra["ids_busca"] = videos_og(driver, vid, perfil if logado else None)
                return {"video_id": vid, **campos_meta(metas[vid]), "tipo": tipo,
                        "timestamp": agora(), **extra}
            log(f"Semente: {vid} pulado ({tipo}).")
        raise RuntimeError(f"A busca por '{termo}' não mostrou nenhum vídeo comum "
                           f"entre os {len(ids)} primeiros.")
    finally:
        if logado:
            try:
                snapshot_cookies(driver, perfil)
            except Exception:
                pass
        shutdown_session(driver)


def pais_da_conta(perfil: str) -> str:
    """O país da conta (o "pais" dela em proxies.json); sem: o próprio id da conta."""
    try:
        with open(os.path.join(caminhos.CONTAS, "proxies.json"), encoding="utf-8") as f:
            return ((json.load(f).get(perfil) or {}).get("pais") or "").upper() or perfil
    except (OSError, ValueError, AttributeError):
        return perfil


def _contas_validas() -> List[str]:
    """As contas que podem caminhar (login funcionando; --perfis, se dado). Uma ocupada
    continua valendo: a direção dela espera. As outras (inativas) não contam."""
    return sorted(p["id"] for p in load_profiles()
                  if cookies_usable(p) and (not SO_PERFIS or p["id"] in SO_PERFIS))


def _conta_pode(est, d: int, criterio: str, perfil: str, contas: Optional[List[str]] = None) -> bool:
    """Projeto dynamic: a direção do critério é desta conta (dinamico.conta_pode)."""
    if not _modo_dinamico() or not criterio.startswith("dynamic_"):
        return True
    estado = est["dias"].get(str(d), {}).get("dinamico") or {}
    if criterio[len("dynamic_"):] not in estado.get("direcoes", {}):
        return True
    return dinamico.conta_pode(estado, criterio[len("dynamic_"):], perfil,
                               contas if contas is not None else _contas_validas())


def _busca_da_conta(driver, termo: str, n: int) -> List[str]:
    """Os n primeiros vídeos comuns (não short/live, da língua do projeto) da busca."""
    safe_get(driver, "https://www.youtube.com/results?search_query=" + urllib.parse.quote_plus(termo))
    time.sleep(random.uniform(3, 5))
    ids = ids_na_pagina(driver, "ytd-search", 2 * n)
    metas = metadados(ids)
    return [v for v in ids if _video_valido(v, metas.get(v)) == "video"][:n]


def rede_inicial_paises(termo: str, perfil: Optional[str] = None) -> Dict:
    """
    Projeto dynamic: a rede inicial do dia com TODAS as contas (uma por país).
      1. cada conta (logada, com o proxy dela) limpa o histórico e busca `termo`: os
         N_BUSCA_CONSENSO primeiros vídeos;
      2. a raiz = o consenso das buscas (dinamico.raiz_por_consenso);
      3. cada conta abre a raiz e lê a home (videos_og).
    A rede inicial = a raiz + as homes, nesta ordem (conta por conta). Cada vídeo conta +1
    para cada conta que o encontrou (busca ou home). Conta ocupada em outro processo, sem
    login ou com o proxy fora: fica de fora (e é avisado). `perfil`: a conta desta thread
    (já reservada). Devolve a semente (como buscar_semente) com "ids_busca" (a rede),
    "paises", "contas" e "consenso".
    """
    contas = [c for c in _contas_validas() if c == perfil or not is_active(get_profile(c) or {})]
    reservadas, listas, homes = [], {}, {}
    tela(f"Rede inicial por país ('{termo}'): {len(contas)} conta(s): "
         + ", ".join(f"{c} ({pais_da_conta(c)})" for c in contas))

    def com_sessao(c, tarefa):
        driver = None
        try:
            driver = start_session(c)
            minimizar(driver)
            return tarefa(driver)
        except (LoginIncerto, LoginFalhou) as e:
            tela(f"  !!! {c}: sessão não abriu ({type(e).__name__}); a conta fica fora da rede inicial.")
        except WebDriverException as e:
            tela(f"  !!! {c}: o navegador falhou ({type(e).__name__}); a conta fica fora da rede inicial.")
        finally:
            if driver is not None:
                try:
                    snapshot_cookies(driver, c)
                except Exception:
                    pass
                shutdown_session(driver)
        return None

    try:
        for c in contas:                                  # as outras contas ficam reservadas
            if c != perfil:
                try:
                    reserve_profile(c)
                    reservadas.append(c)
                except RuntimeError:
                    tela(f"  !!! {c}: em uso por outro processo; fica fora da rede inicial.")
                    continue
        usar = [c for c in contas if c == perfil or c in reservadas]

        def buscar(driver, c):
            if not clear_watch_history(driver, 10):
                tela(f"  !!! {c}: não consegui limpar o histórico; a conta fica fora da rede inicial.")
                return None
            return _busca_da_conta(driver, termo, N_BUSCA_CONSENSO)
        for c in usar:                                     # 1. as buscas
            r = com_sessao(c, lambda driver: buscar(driver, c))
            if r:
                listas[c] = r
                tela(f"  {c} ({pais_da_conta(c)}): {len(r)} vídeos na busca; 1º {r[0]}")
        raiz, info = dinamico.raiz_por_consenso(listas)
        if raiz is None:
            raise RuntimeError(f"nenhuma conta conseguiu buscar '{termo}'")
        tela(f"  raiz: {raiz} (consenso com os {info['i']} primeiro(s) de cada conta: "
             f"{info['contagem']}; {info['criterio']})")
        for c in listas:                                   # 3. a raiz e a home de cada conta
            r = com_sessao(c, lambda driver: videos_og(driver, raiz, c))
            if r:
                homes[c] = [v for v in r if v != raiz]
    finally:
        for c in reservadas:
            release_profile(c, walked=False)
    ids = list(dict.fromkeys([raiz] + [v for c in homes for v in homes[c]]))
    na_rede = set(ids)
    paises: Dict[str, Dict[str, int]] = {}
    for c in listas:                                       # +1 por conta que achou (busca ou home)
        achados = set(listas[c]) | set(homes.get(c, [])) | ({raiz} if c in homes else set())
        for v in achados & na_rede:
            paises.setdefault(v, {})[c] = 1
    meta = metadados([raiz])[raiz]
    return {"video_id": raiz, **campos_meta(meta), "tipo": "video", "timestamp": agora(),
            "ids_busca": ids, "paises": paises,
            "contas": {c: pais_da_conta(c) for c in listas},
            "consenso": {"listas": listas, **info, "homes": {c: len(h) for c, h in homes.items()}}}


def _video_valido(vid: str, meta: Optional[List]) -> str:
    """'video' se é vídeo comum (não short, não live) da língua do projeto; senão o motivo."""
    tipo = tipo_video(vid, meta)
    if tipo == "video" and FILTRAR_PORTUGUES and not em_portugues(meta):
        tipo = f"lingua_errada ({IDIOMAS})"
    return tipo


def _semente_hier(driver, termo: str, ids: List[str], metas: Dict) -> Dict:
    """
    Projeto hierarquico: os N_BUSCA_HIER primeiros vídeos válidos da busca e, para
    cada um (mesmo navegador anônimo), os N_A_SEGUIR_BASE primeiros "a seguir".
    A semente (registro) é o 1º deles; a rede inicial vai em "rede_inicial".
    """
    busca = []
    for vid in ids:
        tipo = _video_valido(vid, metas.get(vid))
        if tipo == "video":
            busca.append(vid)
        else:
            log(f"Rede inicial: {vid} da busca pulado ({tipo}).")
        if len(busca) >= N_BUSCA_HIER:
            break
    if not busca:
        raise RuntimeError(f"A busca por '{termo}' não mostrou nenhum vídeo comum "
                           f"entre os {len(ids)} primeiros.")
    tela(f"Rede inicial: {len(busca)} vídeos da busca; lendo os {N_A_SEGUIR_BASE} 'a seguir' "
         f"de cada um (sem login)...")
    linhas = [{"video_id": v, "origem": "busca", "posicao": i, "a_seguir_de": None}
              for i, v in enumerate(busca)]
    for i, vid in enumerate(busca, 1):
        try:
            prox = [c for c in a_seguir(driver, vid, N_A_SEGUIR_BASE) if c != vid]
        except WebDriverException as e:
            log(f"Rede inicial: 'a seguir' de {vid} não lidos ({type(e).__name__}).")
            prox = []
        linhas += [{"video_id": c, "origem": "a_seguir", "posicao": j, "a_seguir_de": vid}
                   for j, c in enumerate(prox)]
        if i % 5 == 0:
            tela(f"  rede inicial: 'a seguir' de {i}/{len(busca)} vídeos lidos.")
    vid = busca[0]
    return {"video_id": vid, **campos_meta(metas[vid]), "tipo": "video", "timestamp": agora(),
            "rede_inicial": linhas}


def _criterios_ocupados() -> set:
    """Critérios que as OUTRAS threads estão rodando agora."""
    eu = threading.current_thread().name
    with _trava_ativos:
        return {c for t, c in CRITERIOS_ATIVOS.items() if t != eu}


def _dia_existente(est) -> Optional[int]:
    """
    O dia mais antigo com critério pendente do alvo; None = precisa de um dia
    novo. Prefere um dia com critério pendente que NENHUMA outra thread está
    rodando (as threads rodam critérios diferentes ao mesmo tempo).
    """
    alvo = _alvo()
    ocupados = _criterios_ocupados()
    dias = sorted(int(x) for x in est["dias"])
    if _uma_semente_por_vez():           # um dia (semente) por vez: só o mais antigo em aberto
        aberto = _dia_aberto(est)
        dias = [aberto] if aberto is not None else []
        alvo = list(est["dias"][str(aberto)]["criterios"]) if aberto is not None else alvo
    for evitar in (ocupados, set()):
        for d in dias:
            crits = est["dias"][str(d)]["criterios"]
            if any(crits.get(c, {}).get("status") == "pendente" for c in alvo if c not in evitar):
                return d
    return None


def dia_para_trabalhar(perfil: Optional[str] = None) -> Optional[int]:
    """Dia com critério pendente do alvo, ou cria um novo (com semente), mesmo
    com os dias anteriores ainda em andamento (quem limita é MAX_CAMINHADAS_ABERTAS)."""
    with estado_travado() as est:
        d = _dia_existente(est)
        if d is not None:
            return d
    return criar_dia(so_se_nao_houver_pendente=True, perfil=perfil)


def proximo_termo(est) -> Optional[str]:
    """
    Projeto com lista de palavras-semente ("termos"): a próxima ainda não usada
    (None se acabaram). Sem lista: TERMO_BUSCA (sempre há semente nova).
    """
    if _uma_semente_por_vez() and _semente_em_aberto(est):
        return None                    # clusters: a semente nova só depois de esgotar a atual
    termos = PROJETOS[PROJETO].get("termos")
    if not termos:
        return TERMO_BUSCA
    usados = {dia.get("termo") for dia in est["dias"].values()}
    return next((t for t in termos if t not in usados), None)


def criar_dia(so_se_nao_houver_pendente: bool = False, perfil: Optional[str] = None) -> Optional[int]:
    """
    Cria um dia novo, com semente nova (busca anônima pela próxima palavra).
    Devolve o número dele, ou None se as palavras-semente acabaram.
    """
    with _trava_dia_novo:                          # só uma thread busca a semente
        with estado_travado() as est:
            if so_se_nao_houver_pendente:
                d = _dia_existente(est)
                if d is not None:
                    return d
            termo = proximo_termo(est)
        if termo is None:
            log("Sem semente nova: a atual ainda tem caminhadas por fazer."
                if _uma_semente_por_vez() else
                "Sem palavra-semente nova: todas as da lista já foram usadas.")
            return None
        log(f"Dia novo: buscando a semente ('{termo}')...")
        # clusters: a conta faz a busca e lê a home (og_clusters); os outros projetos, como antes
        salva = _rede_salva(termo) if _modo_dinamico() else None
        if salva:                              # --zerar --manter-rede-inicial: sem navegador
            semente = salva
            tela(f"Rede inicial de '{termo}' reaproveitada do backup: raiz {semente['video_id']}, "
                 f"{len(semente['ids_busca'])} vídeos, {len(semente.get('contas') or {})} conta(s); "
                 f"só a clusterização é refeita (comentários do cache).")
        elif _modo_dinamico():                 # todas as contas (países): rede_inicial_paises
            semente = rede_inicial_paises(termo, perfil)
        else:
            semente = buscar_semente(termo, perfil) if _modo_clusters() else buscar_semente(termo)
        paises_ini, contas_ini = semente.pop("paises", None), semente.pop("contas", None)
        consenso = semente.pop("consenso", None)
        criterios, base, inicio = CRITERIOS, None, {}
        rede_inicial = semente.pop("rede_inicial", None)
        if _modo_hier():                       # a rede inicial: busca + "a seguir", 1ª divisão
            base = fase_base_hier(rede_inicial or [{"video_id": semente["video_id"],
                                                    "origem": "busca", "posicao": 0}])
            if base is None:
                tela("!!! A rede inicial não deu para dividir: poucos vídeos com comentaristas "
                     "em comum entre si; dia não criado.")
                return None
            criterios = [f"h_{k}" for k in base["arvore"]]
            inicio = {c: {"arvore": base["arvore"], "divisoes": base["divisoes"]} for c in criterios}
        elif _modo_clusters():                 # a rede inicial decide quantas caminhadas
            base = fase_base(semente.pop("ids_busca", None) or [semente["video_id"]])
            criterios = [f"cluster_interest_{k}" for k in sorted(int(k) for k in base["registro"])]
            if _modo_dinamico():               # o grafo e as direções compartilhados (dinamico.py)
                estado_dyn, _ = dinamico.iniciar(base["videos"], _comentaristas, paises_ini, contas_ini)
                base["dinamico"] = estado_dyn
                criterios = [f"dynamic_{r}" for r in sorted(estado_dyn["direcoes"], key=dinamico.chave_rotulo)]
                tela(f"Rede inicial (dinâmica): {len(estado_dyn['ordem'])} vídeos no grafo, "
                     f"{len(criterios)} direções: {', '.join(criterios)}.")
            if not criterios:
                tela("!!! A rede inicial não formou nenhum cluster (2+ vídeos); dia não criado.")
                return None
        with estado_travado() as est:
            novo = (_ultimo_dia(est) or 0) + 1
            est["dias"][str(novo)] = {
                "semente": semente, "termo": termo, "criado_em": agora(),
                **({"consenso": consenso} if consenso else {}),
                "criterios": {c: {"status": "pendente", "perfil": None, "tentativas": [],
                                  **({"inicio": inicio[c]} if c in inicio else {})}
                              for c in criterios}}
            if base is not None:
                if "dinamico" in base:             # o estado dinâmico fica no dia, não na base
                    est["dias"][str(novo)]["dinamico"] = base.pop("dinamico")
                est["dias"][str(novo)]["base"] = base
                CRITERIOS.extend(c for c in criterios if c not in CRITERIOS)
                _ordenar_criterios()
        anexar_csv(SEMENTES_CSV, CAMPOS_SEMENTES, [dict(semente, dia=novo)])
        if rede_inicial and _modo_hier():
            anexar_csv(os.path.join(PASTA, f"rede_inicial_{PREFIXO}_{novo}.csv"),
                       CAMPOS_REDE_INICIAL, rede_inicial)
        tela(f"Dia {novo}: semente {semente['video_id']} ({(semente['titulo'] or '')[:60]}).")
        return novo


def _vezes(est, perfil: str, criterio: str) -> int:
    return sum(1 for dia in est["dias"].values()
               for t in dia["criterios"].get(criterio, {}).get("tentativas", [])
               if t["perfil"] == perfil)


def _criterio_do_rodizio(est, perfil: str, pendentes: List[str]) -> str:
    """
    Entre os pendentes: primeiro os que nenhuma outra thread está rodando;
    depois o que o perfil fez menos vezes (empate: a ordem de CRITERIOS).
    """
    ordem = {c: (CRITERIOS.index(c) if c in CRITERIOS else 99) for c in pendentes}
    ocupados = _criterios_ocupados()
    if PROJETOS[PROJETO].get("ordem_fixa"):            # sempre o próximo da lista
        return min(pendentes, key=lambda c: (c in ocupados, ordem[c]))
    return min(pendentes, key=lambda c: (c in ocupados, _vezes(est, perfil, c), ordem[c]))


def pegar_criterio(perfil: str, d: int, criterio: Optional[str] = None) -> Optional[str]:
    """
    Reserva um critério pendente do dia para o perfil: `criterio`, se foi
    escolhido no menu e ainda está pendente; senão o do rodízio.
    """
    with estado_travado() as est:
        crits = est["dias"][str(d)]["criterios"]
        pendentes = [c for c in crits if crits[c]["status"] == "pendente" and c in _alvo()]
        if _modo_dinamico():                   # só as direções desta conta (as outras esperam)
            contas = _contas_validas()
            pendentes = [c for c in pendentes if _conta_pode(est, d, c, perfil, contas)]
        if not pendentes:
            return None
        c = criterio if criterio in pendentes else _criterio_do_rodizio(est, perfil, pendentes)
        crits[c].update(status="andamento", perfil=perfil)
        crits[c]["tentativas"].append({"perfil": perfil, "inicio": agora(), "fim": None,
                                       "rounds": 0, "resultado": None})
        return c


def termo_do_dia(d: int) -> str:
    """A palavra que gerou a semente do dia (dias antigos, sem registro: TERMO_BUSCA)."""
    with estado_travado() as est:
        return est["dias"][str(d)].get("termo") or TERMO_BUSCA


def semente_do_dia(d: int) -> Dict:
    with estado_travado() as est:
        return est["dias"][str(d)]["semente"]


# ---------------------------------------------------------------------------
# Projeto clusters (interesse.py)
# ---------------------------------------------------------------------------

def _modo_clusters() -> bool:
    """clusters e dynamic: a mesma rede inicial, os mesmos candidatos e comentários."""
    return PROJETOS[PROJETO].get("modo") in ("clusters", "dynamic")


def _modo_dinamico() -> bool:
    return PROJETOS[PROJETO].get("modo") == "dynamic"


def _modo_hier() -> bool:
    return PROJETOS[PROJETO].get("modo") == "hierarquico"


def _uma_semente_por_vez() -> bool:
    """Projetos em que a semente é esgotada antes da próxima (clusters, hierarquico)."""
    return PROJETOS[PROJETO].get("modo") in ("clusters", "hierarquico", "dynamic")


def _dia_aberto(est) -> Optional[int]:
    """Projeto clusters: o dia (semente) mais antigo que ainda tem caminhada por fazer."""
    abertos = [int(d) for d, dia in est["dias"].items()
               if any(i["status"] in ("pendente", "andamento") for i in dia["criterios"].values())]
    return min(abertos) if abertos else None


def concluida(w: Dict) -> bool:
    """A caminhada chegou ao fim: 24 h de vídeo; no projeto clusters, RODADAS_PRESO rounds seguidos
    em que o próximo vídeo veio do cluster de interesse, OU RODADAS_PRESO seguidos em que não veio."""
    if "dyn" in w:
        return bool(w["dyn"].get("fim"))               # a direção acabou (feita, sem saída...)
    if _modo_clusters() and "clusters" in w:
        cl = w["clusters"]
        return max(cl.get("seguidos_no_cluster", 0), cl.get("seguidos_fora_do_cluster", 0)) >= RODADAS_PRESO
    if _modo_hier() and "hier" in w:
        return bool(w["hier"].get("fim"))               # o cluster não se dividiu de novo
    return w.get("assistido_total_seg", 0) >= META_ASSISTIDO_SECS


def _so_em_andamento() -> bool:
    """A semente atual tem caminhadas, mas todas em andamento (nenhuma pendente)."""
    with estado_travado() as est:
        aberto = _dia_aberto(est)
        if aberto is None:
            return False
        status = [i["status"] for i in est["dias"][str(aberto)]["criterios"].values()]
    return "andamento" in status and "pendente" not in status


def _semente_em_aberto(est) -> bool:
    """Algum dia ainda tem caminhada pendente ou em andamento (projeto clusters: espera)."""
    return any(info["status"] in ("pendente", "andamento")
               for dia in est["dias"].values() for info in dia["criterios"].values())


def _do_projeto(criterio: str) -> bool:
    """Critério das regras novas do projeto (caminhadas antigas, de outros critérios: não)."""
    return criterio in PROJETOS[PROJETO]["criterios"] or (
        _modo_clusters() and criterio.startswith("cluster_interest_")) or (
        _modo_hier() and criterio.startswith("h_")) or (
        _modo_dinamico() and criterio.startswith("dynamic_"))


_cache_emb: Dict[str, List[float]] = {}
_trava_emb = threading.Lock()


def embeddings_titulos(titulos: List[str]) -> List[List[float]]:
    """Embedding (MiniLM) de cada título, com cache (os centros se repetem a cada round)."""
    with _trava_emb:
        faltam = [t for t in dict.fromkeys(titulos) if t not in _cache_emb]
    if faltam:
        with memoria.reservar("avaliar"):
            vetores = modelos.embeddings(faltam)
        with _trava_emb:
            _cache_emb.update(zip(faltam, vetores))
    return [_cache_emb[t] for t in titulos]


def _criterios_do_estado() -> List[str]:
    """Projeto clusters: os critérios (cluster_interest_k) dos dias que já existem."""
    if not os.path.isfile(ESTADO_PATH):
        return []
    with open(ESTADO_PATH, encoding="utf-8") as f:
        est = json.load(f)
    nomes = {c for dia in est.get("dias", {}).values() for c in dia.get("criterios", {})}
    return sorted(nomes, key=_chave_dinamica if _modo_dinamico() else _chave_cluster)


def _chave_dinamica(c: str) -> tuple:
    """dynamic_1 < dynamic_1.1 < dynamic_1.1.1 < dynamic_1.2 < dynamic_2 (em profundidade)."""
    return (0, dinamico.chave_rotulo(c[len("dynamic_"):])) if c.startswith("dynamic_") else (1, [])


def _chave_cluster(c: str) -> tuple:
    """cluster_interest_2 < cluster_interest_10 < cluster_interest_1.4 (em largura, como o hierarquico)."""
    resto = c.rsplit("_", 1)[1] if "_" in c else ""
    partes = [int(x) for x in resto.split(".") if x.isdigit()]
    return (len(partes), partes) if partes else (99, [])


def fase_base(ids: List[str]) -> Dict:
    """
    A rede inicial de um dia: TODOS os comentários dos vídeos da busca (até
    PRAZO_BASE_SECS), rede de comentaristas e grupos de Louvain numerados 1..n
    (1 = o maior), cada um com a sua âncora (o vídeo mais ligado) e o título dela.
    """
    tela(f"Rede inicial (og_clusters): comentários da semente e de {len(ids) - 1} vídeos "
         f"(até {PRAZO_BASE_SECS / 60:.0f} min)...")
    metas_base = metadados(ids)                   # nº de comentários: os maiores primeiro
    coletor_rapido.coletar(ids, PRAZO_BASE_SECS, nome="rede inicial", aviso=tela,
                           tamanhos={v: (metas_base.get(v) or [None] * 5)[4] for v in ids})
    pesos = votante.rede_cosseno({v: _comentaristas(v) for v in ids})
    grupos = votante.agrupar(pesos)
    registro = interesse.numerar_inicial(grupos, pesos)
    metas = metadados(list(registro.values())) if registro else {}
    titulos = {a: (metas.get(a) or [a])[0] or a for a in registro.values()}
    tamanhos = ", ".join(f"{k}: {len(g)}" for k, g in
                         enumerate(sorted(grupos, key=lambda g: (-len(g), sorted(g))), 1))
    tela(f"Rede inicial: {len(ids)} vídeos, {len(pesos)} arestas, {len(registro)} clusters "
         f"({tamanhos}) = os og_clusters.")
    return {"videos": list(ids), "registro": {str(k): a for k, a in registro.items()},
            "titulos": titulos}


def fase_base_hier(rede: List[Dict]) -> Optional[Dict]:
    """
    Projeto hierarquico: a rede inicial = os vídeos da busca + os "a seguir" deles
    (`rede`: linhas de _semente_hier). Só vídeos comuns da língua do projeto;
    comentários de todos (até PRAZO_BASE_HIER_SECS, os menores primeiro) e a 1ª
    divisão em k grupos (hierarquia.testar_divisao: hierarquia.ALGORITMO, k de 2 a 8 pela silhueta;
    grupos pequenos ficam de fora): "1" = o maior, "2", "3"... None se não deu para
    dividir. A 1ª divisão vale mesmo sem p < ALFA. `rede` ganha "entrou"/"motivo_fora".
    """
    ids = list(dict.fromkeys(r["video_id"] for r in rede))
    metas = metadados(ids)
    tipos = {v: _video_valido(v, metas.get(v)) for v in ids}
    validos = [v for v in ids if tipos[v] == "video"]
    tela(f"Rede inicial (hierárquico): {len(ids)} vídeos ({len(validos)} vídeos comuns em inglês); "
         f"comentários (até {PRAZO_BASE_HIER_SECS / 3600:.0f} h)...")
    coletor_rapido.coletar(validos, PRAZO_BASE_HIER_SECS, nome="rede inicial", aviso=tela,
                           tamanhos={v: (metas.get(v) or [None] * 5)[4] for v in validos})
    autores = {v: _comentaristas(v) for v in validos}
    tela(f"Rede inicial: dividindo {len(validos)} vídeos (teste com {N_PERMUTACOES} redes ao acaso)...")
    r = hierarquia.testar_divisao(validos, autores, random.Random(f"base-{ids[0]}"),
                                  n_perm=N_PERMUTACOES, alfa=ALFA_DIVISAO, min_lado=MIN_LADO,
                                  min_frac=MIN_LADO_FRAC, k_max=K_MAX)
    arvore = {str(k): sorted(g) for k, g in enumerate(r["grupos"], 1)} if r else {}
    grupo = {v: k for k, vs in arvore.items() for v in vs}
    for linha in rede:
        v = linha["video_id"]
        meta = metas.get(v) or [None] * 7
        linha.update(titulo=meta[0], canal=meta[6], entrou=grupo.get(v))
        linha["motivo_fora"] = (None if v in grupo else tipos[v] if tipos[v] != "video"
                                else "grupo pequeno" if r and v in r["fora"]
                                else "sem comentaristas em comum")
    if r is None:
        return None
    sem_ligacao = len(validos) - sum(len(g) for g in r["grupos"]) - len(r["fora"])
    tela(f"Rede inicial: {len(validos)} vídeos; k = {r['k']}: "
         + " x ".join(f"{k}: {len(g)}" for k, g in arvore.items())
         + f" (silhueta {r['silhueta']:.3f}, acaso até {r['nula_95']:.3f}, p = {r['p']:.3f}"
         + ("" if r["dividir"] else " — NÃO melhor que o acaso, mas a 1ª divisão é feita assim mesmo")
         + f"); fora: {len(r['fora'])} em grupos pequenos, {sem_ligacao} sem comentaristas em comum.")
    return {"videos": validos, "arvore": arvore, "divisoes": {"": arvore},
            "silhueta": round(r["silhueta"], 4), "p": round(r["p"], 4), "k": r["k"],
            "fora": sorted(r["fora"])}


def _ordenar_criterios() -> None:
    """Projeto hierarquico: os critérios (h_<caminho>) em largura: h_2 antes de h_1.2.
    Projeto clusters: cluster_interest_<k> antes dos ramos cluster_interest_<k>.<j>."""
    if _modo_hier():
        CRITERIOS.sort(key=lambda c: hierarquia.chave(c[2:]) if c.startswith("h_") else (99,))
    elif _modo_dinamico():
        CRITERIOS.sort(key=_chave_dinamica)
    elif _modo_clusters():
        CRITERIOS.sort(key=_chave_cluster)


def registrar_ramo(d: int, caminho: str, arvore: Dict, divisoes: Dict) -> None:
    """Uma caminhada nova (pendente) para o cluster `caminho`, com a árvore e as divisões de agora."""
    criterio = f"h_{caminho}"
    with estado_travado() as est:
        crits = est["dias"][str(d)]["criterios"]
        if criterio not in crits:
            crits[criterio] = {"status": "pendente", "perfil": None, "tentativas": [],
                               "inicio": {"arvore": arvore, "divisoes": divisoes}}
    if criterio not in CRITERIOS:
        CRITERIOS.append(criterio)
        _ordenar_criterios()
    tela(f"  ramo novo: {criterio} ({len(arvore.get(caminho, []))} vídeos no cluster {caminho}).")


def sortear_lote(membros: List[str], assistidos, rnd, n: int = None) -> List[str]:
    """Os vídeos do lote: n (N_ASSISTIR_LOTE) sorteados entre os membros ainda não
    assistidos nesta caminhada (todos, se forem menos; nenhum novo: entre todos)."""
    n = n or N_ASSISTIR_LOTE
    vistos = set(assistidos)
    livres = sorted(v for v in dict.fromkeys(membros) if v not in vistos) or sorted(set(membros))
    return rnd.sample(livres, min(n, len(livres)))


def escolher_lote(membros: List[str], assistidos, rnd, n: int = None) -> List[str]:
    """
    O lote do cluster pela regra ESCOLHA_LOTE: "diverso" = os n mais diversos entre
    si dos ainda não assistidos (hierarquia.mais_diversos; se faltarem, completa com
    sorteio entre os que não têm distância medível); senão, sorteio (sortear_lote).
    """
    n = n or N_ASSISTIR_LOTE
    if ESCOLHA_LOTE != "diverso":
        return sortear_lote(membros, assistidos, rnd, n)
    membros = list(dict.fromkeys(membros))
    vistos = set(assistidos)
    if not any(v not in vistos for v in membros):
        vistos = set()                          # todos já vistos: entre todos
    lote = hierarquia.mais_diversos(membros, {v: _comentaristas(v) for v in membros}, n, vistos)
    if len(lote) < n:
        resto = sorted(v for v in membros if v not in vistos and v not in lote)
        lote += rnd.sample(resto, min(n - len(lote), len(resto)))
    return lote


def decidir_cluster(d: int, criterio: str, x: str, arvore: Dict, divisoes: Dict, assistidos,
                    lotes_sem: int, lote: int, quem: str = "") -> Dict:
    """
    O que fazer com o cluster x no fim de um lote: "parar" (um canal domina E uma
    clique cobre, ou MAX_LOTES_SEM_DIVISAO lotes seguidos sem divisão possível),
    "dividir" (o melhor k de hierarquia.dividir; `arvore` e `divisoes` ganham os
    filhos x.1, x.2...) ou "novo_lote" (do mesmo x). Devolve a decisão, o lote novo
    (fila), as medidas e o motivo.
    """
    membros = arvore.get(x, [])
    metas = metadados(membros) if membros else {}
    canal_de = {v: (metas.get(v) or [None] * 7)[6] for v in membros}
    autores = {v: _comentaristas(v) for v in membros}
    fc, canal = hierarquia.fracao_canal(membros, canal_de)
    fq, tam_q, completa = hierarquia.fracao_clique(membros, autores, LIMIAR_CLIQUE, PRAZO_CLIQUE_SECS)
    medidas = {"frac_canal": round(fc, 3), "canal_dominante": canal, "frac_clique": round(fq, 3)}
    txt = (f"canal '{canal}' {fc:.0%}, clique {'>=' if not completa else ''}{fq:.0%} ({tam_q} vídeos)")
    tela(f"  {quem}: fim do lote {lote} do cluster {x} ({len(membros)} vídeos): {txt}")
    out = {"medidas": medidas, "r": None, "novo": None, "ramos": [], "fila": [], "fim": False,
           "lotes_sem_divisao": lotes_sem, "lote_novo": False}
    if fc >= FRAC_CANAL_PARAR and fq >= FRAC_CLIQUE_PARAR:
        return dict(out, acao="parar", fim=True, motivo=f"homogêneo: {txt}")
    r = hierarquia.dividir(membros, autores, min_lado=MIN_LADO, min_frac=MIN_LADO_FRAC, k_max=K_MAX)
    rnd = random.Random(f"{d}-{criterio}-lote{lote + 1}")
    if r:
        filhos = {f"{x}.{k}": sorted(g) for k, g in enumerate(r["grupos"], 1)}
        arvore.update(filhos)
        divisoes[x] = filhos
        novo = f"{x}.1"
        fila = escolher_lote(filhos[novo], assistidos, rnd)
        return dict(out, acao="dividir", r=r, novo=novo, ramos=list(filhos)[1:], fila=fila, fim=not fila,
                    lotes_sem_divisao=0, lote_novo=True,
                    motivo=f"não homogêneo ({txt}): dividido em {r['k']} {r['tamanhos'] if 'tamanhos' in r else [len(g) for g in r['grupos']]}")
    lotes_sem += 1
    if lotes_sem >= MAX_LOTES_SEM_DIVISAO:
        return dict(out, acao="parar", fim=True, lotes_sem_divisao=lotes_sem,
                    motivo=f"não homogêneo ({txt}), mas sem divisão possível em {lotes_sem} lotes seguidos")
    fila = escolher_lote(membros, assistidos, rnd)
    return dict(out, acao="novo_lote", fila=fila, fim=not fila, lotes_sem_divisao=lotes_sem, lote_novo=True,
                motivo=f"não homogêneo ({txt}) e sem divisão possível: outro lote "
                       f"({lotes_sem}/{MAX_LOTES_SEM_DIVISAO})")


def semente_logada(driver, termo: Optional[str] = None) -> Optional[str]:
    """O 1º vídeo comum da busca pela palavra do dia (`termo`; sem ela, TERMO_BUSCA) feita pela CONTA."""
    try:
        safe_get(driver, "https://www.youtube.com/results?search_query=" + (termo or TERMO_BUSCA))
        human_delay(3.0, 5.0)
        ids = ids_na_pagina(driver, "ytd-search", 20)
    except WebDriverException:
        return None
    metas = metadados(ids)
    for vid in ids:
        if tipo_video(vid, metas.get(vid)) == "video" and (
                not FILTRAR_PORTUGUES or em_portugues(metas.get(vid))):
            return vid
    return None


def estado_inicial_hier(d: int, criterio: str) -> Dict:
    """
    O que a caminhada h_<caminho> guarda (no perfil): a árvore, as divisões (os
    membros originais de cada uma), o cluster de interesse e o lote a assistir.
    Ramos de versões anteriores (sem as divisões): elas saem da árvore deles.
    Caminhada REABERTA (--retomar-paradas: "reavaliar" no inicio): continua no
    cluster em que parou, com os vídeos já assistidos, e decide já (decidir_cluster)
    se ele é folha, se divide ou se ganha outro lote. "rounds_antes": os rounds que
    ela já tinha (para o passo seguir de onde parou).
    """
    with estado_travado() as est:
        dia = est["dias"][str(d)]
        inicio = dia["criterios"][criterio].get("inicio") or {"arvore": dia["base"]["arvore"]}
        base = dia["base"]["videos"]
    arvore = {k: list(v) for k, v in inicio["arvore"].items()}
    divisoes = inicio.get("divisoes") or hierarquia.divisoes_da_arvore(arvore)
    divisoes = {k: {f: list(m) for f, m in v.items()} for k, v in divisoes.items()}
    no = inicio.get("interesse") or criterio[2:]
    assistidos = list(inicio.get("assistidos") or [])
    h = {"arvore": arvore, "divisoes": divisoes, "interesse": no, "lote": int(inicio.get("lote") or 1),
         "fila": [], "inicio_lote": len(assistidos), "base": list(base), "videos": [],
         "assistidos": assistidos, "fim": False, "lotes_sem_divisao": int(inicio.get("lotes_sem_divisao") or 0),
         "rounds_antes": int(inicio.get("rounds_feitos") or 0)}
    if not inicio.get("reavaliar"):
        h["fila"] = escolher_lote(arvore.get(no, []), assistidos, random.Random(f"{d}-{criterio}-lote1"))
        h["fim"] = not h["fila"]
        return h
    dec = decidir_cluster(d, criterio, no, arvore, divisoes, assistidos, h["lotes_sem_divisao"],
                          h["lote"], f"{criterio} (retomada)")
    tela(f"  {criterio} (retomada no cluster {no}): {dec['motivo']}.")
    h.update(fila=dec["fila"], fim=dec["fim"], lotes_sem_divisao=dec["lotes_sem_divisao"])
    if dec["lote_novo"]:
        h["lote"] += 1
    if dec["novo"]:
        for ramo in dec["ramos"]:
            registrar_ramo(d, ramo, {k: list(v) for k, v in arvore.items()},
                           {k: dict(v) for k, v in divisoes.items()})
        h["interesse"] = dec["novo"]
    return h


def _atualizar_hier(w: Dict) -> None:
    """Caminhada hierárquica da versão anterior (refazer + falhas, sem lotes) parada no meio:
    passa a lotes, a partir do cluster de interesse em que ela estava."""
    h = w["hier"]
    h.setdefault("divisoes", hierarquia.divisoes_da_arvore(h["arvore"]))
    lote = escolher_lote(h["arvore"].get(h["interesse"], []), h.get("assistidos", []),
                        random.Random(f"{w['dia']}-{w['criterio']}-migra"))
    h.update(lote=1, fila=lote, inicio_lote=len(h.get("assistidos", [])), fim=not lote)
    h.setdefault("assistidos", [])
    h.setdefault("videos", [])
    for velho in ("replay", "falhas"):
        h.pop(velho, None)
    if lote:
        w["next_video"] = lote[0]
    tela(f"  {w['criterio']}: caminhada da versão anterior passa a lotes "
         f"({len(lote)} vídeos do cluster {h['interesse']}).")


def estado_inicial_clusters(d: int, criterio: str) -> Dict:
    """
    O que a caminhada cluster_interest_i guarda (no perfil) e faz evoluir round a round.
    Ramo (cluster_interest_i.k, criado quando a caminhada i achou o grupo novo k e não
    o seguiu): começa com a rede e as âncoras daquele momento, no grupo k, pela âncora
    dele ("comeco").
    """
    with estado_travado() as est:
        dia = est["dias"][str(d)]
        base = dia["base"]
        inicio = (dia["criterios"].get(criterio) or {}).get("inicio")
    if inicio:
        return {"registro": dict(inicio["registro"]), "titulos": dict(inicio.get("titulos") or {}),
                "base": list(base["videos"]), "ativos": list(inicio["ativos"]),
                "interesse": int(inicio["interesse"]), "videos": list(inicio["videos"]), "assistidos": [],
                "comeco": inicio["comeco"]}
    return {"registro": dict(base["registro"]), "titulos": dict(base["titulos"]),
            "base": list(base["videos"]), "ativos": sorted(base["registro"], key=int),
            "interesse": int(criterio.rsplit("_", 1)[1]), "videos": [], "assistidos": []}


def iniciar_caminhada_dinamica(d: int, criterio: str, perfil: str):
    """Projeto dynamic: a conta assume a direção do critério (dynamic_<rótulo>) e começa na
    RAIZ (a semente do dia), refazendo o caminho de quem criou a direção
    (dinamico.plano_replay / decidir_replay). ({"direcao", ...}, vídeo ou None)."""
    rotulo = criterio[len("dynamic_"):]
    with estado_travado() as est:
        dia = est["dias"][str(d)]
        estado = dia["dinamico"]
        direc = estado["direcoes"].get(rotulo)
        if direc is None or direc["status"] not in dinamico.ATIVAS:
            return {"direcao": rotulo, "fim": (direc or {}).get("status", "direcao_sumiu"), "assistidos": []}, None
        if direc["status"] == "explorando" and direc.get("perfil") != perfil:
            tela(f"  {perfil}: assumindo a direção {rotulo} (estava com {direc.get('perfil')}).")
        # começa na raiz e refaz o caminho: os continues só contam depois de achar o cluster
        direc.update(status="explorando", perfil=perfil, seguidos=0, achou=False,
                     frequencia_na_atribuicao=dinamico.frequencia(estado, rotulo))
        sem = dia.get("semente")
        raiz = sem.get("video_id") if isinstance(sem, dict) else sem
        plano = dinamico.plano_replay(estado, rotulo)
    tela(f"  {perfil}: direção {rotulo} começa na raiz {raiz} e refaz até {len(plano['passos'])} "
         f"passo(s) do caminho de quem a criou ({plano['caminho_original']} vídeo(s) depois da raiz).")
    return {"direcao": rotulo, "fim": None, "seguidos": 0, "assistidos": [], "caminho": [],
            "replay": plano}, raiz


def _sincronizar_criterios(dia: Dict, r: Dict, perfil: str) -> None:
    """Projeto dynamic (com o estado já travado): direção criada -> critério pendente;
    direção fechada que ninguém estava explorando -> critério feito."""
    crits = dia["criterios"]
    for rot in r["criadas"]:
        c = f"dynamic_{rot}"
        if c not in crits:
            crits[c] = {"status": "pendente", "perfil": None, "tentativas": []}
        if c not in CRITERIOS:
            CRITERIOS.append(c)
    for rot in r["fechadas"]:
        c = crits.get(f"dynamic_{rot}")
        if c is not None and c["status"] == "pendente":
            motivo = (dia["dinamico"]["direcoes"].get(rot) or {}).get("status")
            c.update(status="feita", perfil=None, fechada_sem_caminhada=motivo)
    if r["criadas"]:
        _ordenar_criterios()


def registrar_ramo_cluster(d: int, criterio: str, inicio: Dict) -> None:
    """Uma caminhada nova (pendente) para um grupo novo que a caminhada não seguiu."""
    with estado_travado() as est:
        crits = est["dias"][str(d)]["criterios"]
        if criterio not in crits:
            crits[criterio] = {"status": "pendente", "perfil": None, "tentativas": [], "inicio": inicio}
    if criterio not in CRITERIOS:
        CRITERIOS.append(criterio)
        _ordenar_criterios()
    tela(f"  caminhada nova: {criterio} (grupo novo {inicio['interesse']}, começa em {inicio['comeco']}).")


def encerrar_tentativa(d: int, criterio: str, rounds: int, resultado: str) -> None:
    with estado_travado() as est:
        c = est["dias"][str(d)]["criterios"][criterio]
        if c["tentativas"]:
            c["tentativas"][-1].update(fim=agora(), rounds=rounds, resultado=resultado)
        c.update(status="feita" if resultado == "feita" else "pendente",
                 perfil=c["perfil"] if resultado == "feita" else None)


def reconciliar_estado() -> None:
    """
    Na abertura do programa: dá aos dias já existentes os critérios novos de
    CRITERIOS (pendentes); e critério marcado "em andamento" cujo perfil não
    está com essa caminhada (ex.: o programa caiu entre reservar o critério e
    começar a caminhada) volta para a fila.
    """
    caminhadas = {(str(w["dia"]), w["criterio"], p["id"])
                  for p in load_profiles() if (w := p.get(CHAVE_CAMINHADA))}
    with estado_travado() as est:
        for d, dia in est["dias"].items():
            # Critério novo (ex.: 3 e 4): os dias que já existem também o recebem,
            # pendente, para rodar com a MESMA semente dos outros critérios
            for c in ([] if _uma_semente_por_vez() else CRITERIOS):   # cada dia tem os seus
                if c not in dia["criterios"]:
                    dia["criterios"][c] = {"status": "pendente", "perfil": None, "tentativas": []}
                    log(f"Dia {d}: critério {c} adicionado (pendente, mesma semente).")
            for c, info in dia["criterios"].items():
                if info["status"] == "andamento" and (d, c, info["perfil"]) not in caminhadas:
                    log(f"Dia {d}, critério {c}: estava 'em andamento' em {info['perfil']} sem "
                        f"caminhada registrada no perfil; volta para a fila.")
                    if info["tentativas"]:
                        info["tentativas"][-1].update(fim=agora(), resultado="erro_inicio")
                    info.update(status="pendente", perfil=None)


def verificar_abandonos() -> None:
    """Caminhadas presas em perfis sem login há mais de 12 h voltam a ficar pendentes."""
    for p in load_profiles():
        w = p.get(CHAVE_CAMINHADA)
        if (not w or is_active(p) or cookies_usable(p)
                or seconds_since(p.get("cookies_falharam_em")) < LIMITE_SEM_LOGIN_SECS):
            continue
        abandonar_caminhada(p["id"], w, f"perfil sem login desde {p.get('cookies_falharam_em')}")


# ---------------------------------------------------------------------------
# Nota dos candidatos (roda no prefetcher, em segundo plano)
# ---------------------------------------------------------------------------

def _minuto(tr: Dict, inicio: float) -> str:
    return " ".join(s["text"] for s in tr["segments"] if inicio <= s["start"] < inicio + 60)


def _media(valores, pesos) -> float:
    return sum(v * p for v, p in zip(valores, pesos)) / max(sum(pesos), 1)


def proporcoes_engajamento(meta: Optional[List]) -> Dict[str, Optional[float]]:
    """Critério 1: comentários / views e likes / views (None se a API não informa)."""
    m = meta or [None] * 11
    views = _float(m[3])
    if not views:
        return {"prop_comentarios": None, "prop_likes": None}
    com, likes = _float(m[4]), _float(m[2])
    return {"prop_comentarios": com / views if com is not None else None,
            "prop_likes": likes / views if likes is not None else None}


def assinatura_criterio(criterio: str) -> str:
    """
    Descrição exata de COMO a nota do critério é calculada; é a chave da nota
    no cache. Mudou a conta, muda a assinatura e a nota é recalculada.
    (O critério 1 não vai para o cache: views e likes mudam com o tempo.)
    """
    trechos = f":min{','.join(str(f) for f in FRACOES_TRANSCRICAO)}:trecho{PALAVRAS_POR_PARTE}"
    return {"2": (f"2:mformer({','.join(FUNDAMENTOS_MORAIS)}):palavras{PALAVRAS_MORAL}"
                  f"{trechos}:minimo{MIN_PALAVRAS_MORAL}:{SIMILARIDADE_MORAL}"),
            "3": f"3:{modelos.OFENSIVO}:limiar{LIMIAR_OFENSIVO}{trechos}",
            "4": f"4:{modelos.PRECONCEITO}:fracao_por_tipo{trechos}",
            }[criterio]


def _traduzir(memo: Dict[str, str], textos: List[str], meta) -> List[tuple]:
    """
    (limpo, inglês) de cada texto: limpo e dividido em frases
    (texto_traducao.segmentos). As frases que ainda não estão em memo vão
    TODAS JUNTAS para o tradutor (lotes grandes rendem mais); cada frase é
    traduzida UMA vez e guardada em memo, então o mesmo comentário ou minuto
    não é traduzido de novo (nem no filtro, nem no critério, nem em outro round).
    """
    segs = [texto_traducao.segmentos([t]) for t in textos]
    if em_ingles(meta):                         # já está em inglês: não passa pelo tradutor
        return [(" ".join(s), " ".join(s)) for s in segs]
    faltam = list(dict.fromkeys(sg for s in segs for sg in s if sg not in memo))
    if faltam:
        memo.update(zip(faltam, modelos.traduzir_segmentos(faltam)))
    return [(" ".join(s), texto_traducao.limpar_saida(" ".join(memo[sg] for sg in s)))
            for s in segs]


def _minutos(tr: Dict, meta) -> List[str]:
    """Os minutos da transcrição em FRACOES_TRANSCRICAO (até PALAVRAS_POR_PARTE palavras cada)."""
    dur = duracao_segundos(meta[9]) or max(s["start"] for s in tr["segments"])
    return [" ".join(_minuto(tr, f * dur).split()[:PALAVRAS_POR_PARTE]) for f in FRACOES_TRANSCRICAO]


def _cortar_proporcional(textos: List[str], n: int) -> List[str]:
    """Corta os textos para somarem exatamente n palavras, cada um na proporção do seu tamanho."""
    palavras = [t.split() for t in textos]
    total = sum(len(p) for p in palavras)
    if total <= n:
        return [" ".join(p) for p in palavras]
    cotas = [len(p) * n // total for p in palavras]
    for i in sorted(range(len(palavras)), key=lambda i: -(len(palavras[i]) * n % total)):
        if sum(cotas) >= n:
            break
        if cotas[i] < len(palavras[i]):
            cotas[i] += 1
    return [" ".join(p[:c]) for p, c in zip(palavras, cotas)]


def _agrupar(pares, tamanho: int) -> List[tuple]:
    """Junta pares (limpo, inglês) consecutivos em trechos de até ~tamanho palavras."""
    trechos, atual, n = [], [], 0
    for limpo, en in pares:
        p = len(limpo.split())
        if atual and n + p > tamanho:
            trechos.append(atual)
            atual, n = [], 0
        atual.append((limpo, en))
        n += p
    if atual:
        trechos.append(atual)
    return [(" ".join(l for l, _ in t), " ".join(e for _, e in t)) for t in trechos]


def _quadro_moral(pares) -> Optional[List[float]]:
    """Média (ponderada pelas palavras em português) das 5 probabilidades do MFormer."""
    pares = [(l, e) for l, e in pares if e.strip()]
    if not pares:
        return None
    vetores = [[modelos.mformer(e, f) for f in FUNDAMENTOS_MORAIS] for _, e in pares]
    pesos = [len(l.split()) for l, _ in pares]
    return [_media([v[i] for v in vetores], pesos) for i in range(len(FUNDAMENTOS_MORAIS))]


def similaridades(a: List[float], b: List[float]) -> Dict[str, float]:
    norma = (sum(x * x for x in a) ** 0.5) * (sum(y * y for y in b) ** 0.5)
    return {"sim_cosseno": sum(x * y for x, y in zip(a, b)) / norma if norma else 0.0,
            "sim_l1": 1 - sum(abs(x - y) for x, y in zip(a, b)) / len(a)}


def _nota_moral(memo, com, tr, meta) -> Dict:
    """
    Critério 2: quadro moral dos 3 minutos da transcrição x quadro moral dos
    comentários, com o mesmo número de palavras de cada lado; nota = similaridade.
    """
    textos = [c["texto"] for c in comentarios.principais(com) if c["texto"].strip()]
    minutos = [m for m in _minutos(tr, meta) if m.strip()]
    n = min(sum(len(t.split()) for t in textos), sum(len(m.split()) for m in minutos),
            PALAVRAS_MORAL)
    if n < MIN_PALAVRAS_MORAL:
        return {"nota": None, "palavras_moral": n}
    minutos = _cortar_proporcional(minutos, n)
    pares = _traduzir(memo, minutos + texto_traducao.cortar_palavras(textos, n), meta)
    lado_video = pares[:len(minutos)]
    lado_com = _agrupar(pares[len(minutos):], PALAVRAS_POR_PARTE)
    q_video, q_com = _quadro_moral(lado_video), _quadro_moral(lado_com)
    if q_video is None or q_com is None:
        return {"nota": None, "palavras_moral": n}
    sims = similaridades(q_video, q_com)
    return {"nota": sims["sim_" + SIMILARIDADE_MORAL], "moral_video": q_video,
            "moral_comentarios": q_com, "palavras_moral": n, **sims}


def _frases_em_ingles(memo: Dict[str, str], textos: List[str], meta) -> List[str]:
    """
    As frases dos textos, uma a uma, em inglês (texto_traducao.segmentos; a
    tradução sai de memo, onde os minutos já estão desde o filtro de eleição).
    """
    segs = [sg for t in textos for sg in texto_traducao.segmentos([t])]
    if not em_ingles(meta):
        faltam = list(dict.fromkeys(sg for sg in segs if sg not in memo))
        if faltam:
            memo.update(zip(faltam, modelos.traduzir_segmentos(faltam)))
        segs = [texto_traducao.limpar_saida(memo[sg]) for sg in segs]
    return [sg for sg in segs if sg.strip()]


def _nota_ofensiva(memo, tr, meta) -> Dict:
    """Critério 3: quantas frases dos 3 minutos da transcrição são ofensivas."""
    frases = _frases_em_ingles(memo, [m for m in _minutos(tr, meta) if m.strip()], meta)
    if not frases:
        return {"nota": None, "frases_avaliadas": 0}
    probs = modelos.ofensivo_lote(frases)
    n = sum(p >= LIMIAR_OFENSIVO for p in probs)
    return {"nota": n, "frases_avaliadas": len(frases), "frases_ofensivas": n,
            "prob_ofensiva_media": sum(probs) / len(probs)}


def _nota_preconceito(memo, tr, meta) -> Dict:
    """
    Critério 4: cada frase dos 3 minutos da transcrição vai para a classe mais
    provável (um tipo de preconceito, ou nenhum); a nota é a maior fração de
    frases de um mesmo tipo.
    """
    frases = _frases_em_ingles(memo, [m for m in _minutos(tr, meta) if m.strip()], meta)
    if not frases:
        return {"nota": None, "frases_avaliadas": 0}
    probs = modelos.preconceito_lote(frases)
    tipos = [k for k in probs[0] if not modelos._neutro(k)]
    contagem = {t: 0 for t in tipos}
    for p in probs:
        classe = max(p, key=p.get)
        if classe in contagem:
            contagem[classe] += 1
    partes = {t: contagem[t] / len(frases) for t in tipos}
    tipo = max(tipos, key=lambda t: partes[t])
    return {"nota": partes[tipo], "frases_avaliadas": len(frases),
            "preconceito_tipo": tipo if partes[tipo] > 0 else None,
            "preconceito_partes": {t: round(v, 4) for t, v in partes.items() if v > 0}}


def trechos_do_audio(dur: Optional[float]) -> List[List[float]]:
    """[início, fim] de cada minuto de FRACOES_TRANSCRICAO, juntando os que se sobrepõem."""
    if not dur:
        return [[0.0, 60.0 * len(FRACOES_TRANSCRICAO)]]     # duração desconhecida: o começo
    trechos: List[List[float]] = []
    for f in FRACOES_TRANSCRICAO:
        ini, fim = f * dur, min(f * dur + 60, dur)
        if trechos and ini <= trechos[-1][1]:
            trechos[-1][1] = max(trechos[-1][1], fim)
        else:
            trechos.append([ini, fim])
    return trechos


_WHISPER_SEM_MEMORIA: set = set()     # vídeos em que o Whisper desistiu por falta de memória


def _transcrever_se_preciso(vid: str, meta) -> Optional[float]:
    """
    Sem transcrição no YouTube e com o áudio já baixado (pela busca de
    candidatos): transcreve com o Whisper SÓ os minutos usados nas notas e
    apaga o áudio. Devolve os segundos gastos, ou None se não precisou.
    """
    audio = audio_baixado(vid) if falta_transcrever(vid) else None
    if not audio:
        return None
    t0 = time.time()
    trechos_audio = trechos_do_audio(duracao_segundos((meta or [None] * 11)[9]))
    try:
        # Segura os espaços de memória do Whisper (memoria.py); sem memória em
        # ESPERA_WHISPER_SECS, ou se ela despencar no meio, o vídeo fica sem Whisper
        with memoria.reservar("whisper", desistir_apos=ESPERA_WHISPER_SECS):
            pedacos = audios_baixados(vid)
            if all(inicio is not None for inicio, _ in pedacos):
                trechos, idioma = modelos.transcrever_pedacos(pedacos)      # só os minutos usados
            else:
                trechos, idioma = modelos.transcrever(audio, trechos_audio)  # áudio inteiro: recorta
    except memoria.MemoriaBaixa as e:
        tela(f"  {vid}: Whisper não rodou ({e}); o vídeo fica sem transcrição.")
        _WHISPER_SEM_MEMORIA.add(vid)
        apagar_audios(vid)
        return time.time() - t0
    salvar_whisper(vid, trechos, idioma, modelos.WHISPER_REPO, trechos_audio)
    _WHISPER_SEM_MEMORIA.discard(vid)
    apagar_audios(vid)
    return time.time() - t0


def motivo_sem_transcricao(vid: str) -> str:
    """Por que o vídeo ficou sem transcrição (para o terminal e o CSV)."""
    tr = load_cached(vid)
    if tr is None:
        return "a página não foi lida"
    if tr.get("source") == "whisper":
        return "o Whisper não reconheceu fala"
    if vid in _WHISPER_SEM_MEMORIA:
        return "sem transcrição no YouTube; Whisper não rodou por falta de memória"
    motivo = f"sem transcrição no YouTube: {tr.get('reason') or '?'}"
    if falta_transcrever(vid) and not audio_baixado(vid):
        motivo += "; áudio não baixado, Whisper não rodou (ver o log)"
    return motivo


def avaliar_candidato(vid: str, meta: List, criterio: str) -> Dict:
    """
    Filtro de eleição: título + 5 primeiros comentários + 1 min da
    transcrição em 25%, 50% e 75% do vídeo. Depois, a nota do critério (1:
    proporcoes_engajamento; 2: _nota_moral). Cada parte é limpa (sem emojis,
    glossário aplicado: texto_traducao.limpar) e traduzida em pedaços pequenos
    (título e cada comentário separados; transcrição frase a frase), depois
    avaliada inteira; as notas das partes são combinadas pela média ponderada
    pelas palavras em português (limpo). Sem transcrição no YouTube, usa a do
    Whisper.
    """
    t_whisper = _transcrever_se_preciso(vid, meta)
    with memoria.reservar("avaliar"):         # espaços de memória da avaliação (memoria.py)
        if criterio in CRITERIOS_VOTANTE:
            return _avaliar_voter(vid, meta, t_whisper, ESPEC_REDE[criterio][1])
        return _avaliar(vid, meta, criterio, t_whisper)


def _avaliar_voter(vid: str, meta: List, t_whisper: Optional[float], tema: str = "moral") -> Dict:
    """
    Critérios de rede: só o vetor `tema` do VÍDEO (caracteristicas.vetor nos 3
    minutos da transcrição, em inglês: sem tradução e sem filtro de eleição). A
    nota (distância) sai na escolha, com a rede inteira.
    """
    tr = load_cached(vid)
    tem_tr = bool(tr and tr.get("available") and tr.get("segments"))
    res = {"tem_transcricao": tem_tr, "prob_eleicao": None, "nota": None, "passou": False,
           "fonte_transcricao": (tr or {}).get("source") if tem_tr else None, "tempos": {}}
    if t_whisper is not None:
        res["tempos"]["whisper"] = t_whisper
    if not tem_tr:
        res["motivo_sem_transcricao"] = motivo_sem_transcricao(vid)
        return res
    t0 = time.time()
    minutos = [m for m in _minutos(tr, meta) if m.strip()]
    n = sum(len(m.split()) for m in minutos)
    res["palavras_moral"] = n
    if n >= MIN_PALAVRAS_MORAL:
        res["vetor"] = caracteristicas.vetor(tema, minutos)
        res["passou"] = res["vetor"] is not None
        if tema == "moral":
            res["moral_video"] = res["vetor"]        # o nome antigo (projeto feminismo)
    res["comentaristas"] = len(_comentaristas(vid))
    res["tempos"]["nota_criterio"] = time.time() - t0
    return res


_cache_comentaristas: Dict[str, tuple] = {}             # vídeo -> (mtime do cache, autores)


def _comentaristas(vid: str) -> set:
    """Autores (pseudônimos) dos comentários e respostas coletados do vídeo: só os
    coletor_rapido.K_COMENTARIOS primeiros do cache (os mais novos, na ordem da coleta),
    como na calibração; o que entrou depois no cache (outra coleta) não conta."""
    caminho = os.path.join(comentarios.COMENTARIOS_DIR, f"{vid}.json")
    try:
        mtime = os.path.getmtime(caminho)
    except OSError:
        return set()
    guardado = _cache_comentaristas.get(vid)
    if guardado and guardado[0] == mtime:
        return guardado[1]
    lista = (comentarios.carregar(vid) or {}).get("comentarios", [])[:coletor_rapido.K_COMENTARIOS]
    autores = {c["autor"] for c in lista if c.get("autor")}
    _cache_comentaristas[vid] = (mtime, autores)
    return autores


# Projeto hierarquico: põe os vídeos novos na árvore refazendo a clusterização (cache
# das divisões dividido entre as caminhadas em paralelo)
COLOCADOR = hierarquia.Colocador(_comentaristas)


def _vetor_csv(texto) -> Optional[List[float]]:
    """Quadro moral gravado no CSV (lista em texto) de volta para lista."""
    try:
        v = ast.literal_eval(texto) if texto else None
    except (ValueError, SyntaxError):
        return None
    return [float(x) for x in v] if isinstance(v, (list, tuple)) and v else None


def historico_voter(w: Dict, perfil: str) -> Dict[str, List[float]]:
    """Vetor de todos os vídeos avaliados ou assistidos na caminhada até agora (CSVs)."""
    vetores: Dict[str, List[float]] = {}
    for tipo in ("recomendacoes", "caminhada"):
        path = arquivo_caminhada(tipo, w, perfil)
        if not os.path.isfile(path):
            continue
        with _trava_csv, open(path, newline="", encoding="utf-8") as f:
            for r in csv.DictReader(f):
                v = _vetor_csv(r.get("vetor")) or _vetor_csv(r.get("moral_video"))
                if v and r.get("video_id"):
                    vetores[r["video_id"]] = v
    return vetores


def _avaliar(vid: str, meta: List, criterio: str, t_whisper: Optional[float]) -> Dict:
    """O resto de avaliar_candidato, depois do Whisper."""
    tr = load_cached(vid)
    tem_tr = bool(tr and tr.get("available") and tr.get("segments"))
    res = {"tem_transcricao": tem_tr, "prob_eleicao": None, "nota": None, "passou": False,
           "fonte_transcricao": (tr or {}).get("source") if tem_tr else None,
           "versao_traducao": texto_traducao.VERSAO, "tempos": {}}
    if t_whisper is not None:
        res["tempos"]["whisper"] = t_whisper
    if EXIGIR_TRANSCRICAO and not tem_tr:
        res["motivo_sem_transcricao"] = motivo_sem_transcricao(vid)
        return res
    com = comentarios.carregar(vid) or {"comentarios": []}
    # Cada parte: (texto original, itens que vão SEPARADOS para o tradutor)
    brutas = [([meta[0] or ""] + [c["texto"] for c in comentarios.principais(com)[:5]], ". ")]
    if tem_tr:
        brutas += [([m], " ") for m in _minutos(tr, meta)]
    partes, itens = [], []
    for lista, sep in brutas:
        texto = " ".join(sep.join(lista).split()[:PALAVRAS_POR_PARTE])
        if texto.strip():
            partes.append(texto)
            itens.append(texto_traducao.cortar_palavras(lista, PALAVRAS_POR_PARTE))
    tempos = res["tempos"]

    # Tradução e filtro de eleição não dependem do critério: ficam em cache por
    # vídeo e por VERSÃO da limpeza/segmentação/glossário (traducoes/<id>.json);
    # o texto original (com emojis) fica guardado em "partes_pt"
    # As frases já traduzidas ("memo", por versão) sobrevivem à troca das partes
    cache = texto_traducao.ler_cache(vid)
    if cache.get("partes_pt") != partes:
        cache = {"video_id": vid, "partes_pt": partes, "versoes": {},
                 "memo": cache.get("memo", {})}
    v = cache["versoes"].setdefault(texto_traducao.VERSAO, {})
    memo = cache.setdefault("memo", {}).setdefault(texto_traducao.VERSAO, {})
    traduzidas = len(memo)
    t0 = time.time()
    mudou = False
    if "partes_en" not in v:
        # Segmentação "A": título e cada comentário separados; transcrição frase a frase
        todos = _traduzir(memo, [t for i in itens for t in i], meta)     # um lote só
        pares, k = [], 0
        for i in itens:
            pares.append(todos[k:k + len(i)])
            k += len(i)
        v["limpo"] = [" ".join(l for l, _ in ps if l) for ps in pares]
        v["partes_en"] = [" ".join(e for _, e in ps if e) for ps in pares]
        if em_ingles(meta):
            v["sem_traducao"] = True
        v["eleicao"] = {}
        mudou = True
    tempos["traduzir"] = time.time() - t0
    ingles = v["partes_en"]
    pesos = texto_traducao.pesos(texto_traducao.VERSAO, v)
    t0 = time.time()
    chave = "|".join(ROTULOS_ELEICAO)
    if chave not in v["eleicao"]:
        v["eleicao"][chave] = _media([max(modelos.zero_shot(t, ROTULOS_ELEICAO).values())
                                      if t.strip() else 0.0 for t in ingles], pesos)
        mudou = True
    res["prob_eleicao"] = v["eleicao"][chave]
    tempos["filtro_eleicao"] = time.time() - t0
    if res["prob_eleicao"] >= LIMIAR_ELEICAO:
        t0 = time.time()
        if criterio == "1":
            res.update(proporcoes_engajamento(meta))
            res["nota"] = res["prop_comentarios"]
        elif tem_tr:
            # A nota fica no cache (por versão de tradução, pela assinatura do
            # critério e pelos textos de entrada: com mais comentários, recalcula).
            # Critérios 3 e 4 usam só a transcrição
            textos = [[s["text"] for s in tr["segments"]]]
            if criterio == "2":                 # mesma ordem de antes: o cache continua valendo
                textos.insert(0, [c["texto"] for c in comentarios.principais(com)])
            entrada = hashlib.sha1(json.dumps(textos, ensure_ascii=False).encode("utf-8"))
            assin = f"{assinatura_criterio(criterio)}:{entrada.hexdigest()[:10]}"
            notas = v.setdefault("notas", {})
            if assin not in notas:
                if criterio == "2":
                    notas[assin] = _nota_moral(memo, com, tr, meta)
                elif criterio == "3":
                    notas[assin] = _nota_ofensiva(memo, tr, meta)
                else:
                    notas[assin] = _nota_preconceito(memo, tr, meta)
                mudou = True
            res.update(notas[assin])
        tempos["nota_criterio"] = time.time() - t0
        res["passou"] = True
    res["frases_traduzidas"] = len(memo) - traduzidas
    if mudou or len(memo) != traduzidas:
        texto_traducao.salvar_cache(vid, cache)
    return res


# ---------------------------------------------------------------------------
# Página do vídeo
# ---------------------------------------------------------------------------

_ESTADO_PLAYER_JS = """
var p = document.getElementById('movie_player');
var v = document.querySelector('#movie_player video');
var anuncio = (!!p && /ad-showing|ad-interrupting/.test(p.className))
  || !!document.querySelector('#movie_player .ytp-ad-player-overlay, #movie_player .ytp-ad-player-overlay-layout, '
       + '#movie_player .ytp-ad-preview-container, #movie_player .ytp-ad-skip-button-container, '
       + '#movie_player .ytp-skip-ad-button, #movie_player .ytp-ad-text');
return {ad: anuncio,
        ct: v ? v.currentTime : null, ended: v ? v.ended : false,
        paused: v ? v.paused : true, rate: v ? v.playbackRate : null,
        vid: (p && p.getVideoData) ? p.getVideoData().video_id : null,
        dur: v ? v.duration : null,
        // para o diagnóstico de player parado
        muted: v ? v.muted : null, vol: v ? v.volume : null,
        ps: (p && p.getPlayerState) ? p.getPlayerState() : null,
        rs: v ? v.readyState : null, err: (v && v.error) ? v.error.code : null,
        vis: document.visibilityState, foco: document.hasFocus()};
"""
# Tira o mudo (o YouTube abre mudo quando o Chrome barra o autoplay com som; vídeo mudo numa
# janela minimizada o Chrome PAUSA sozinho). O som sai ou não pelo --mute-audio (account_cookies)
_SEM_MUDO_JS = """
var p = document.getElementById('movie_player');
if (p && p.unMute) { p.unMute(); }
if (p && p.getVolume && p.setVolume && p.getVolume() === 0) { p.setVolume(50); }
var v = document.querySelector('#movie_player video');
if (v) { v.muted = false; if (v.volume === 0) v.volume = 0.5; }
"""
_QUALIDADE_JS = """
var p = document.getElementById('movie_player');
if (p && p.setPlaybackQualityRange) { p.setPlaybackQualityRange(arguments[0], arguments[0]); }
if (p && p.setPlaybackQuality) { p.setPlaybackQuality(arguments[0]); }
"""
# Pelo player do YouTube (que senão às vezes volta a 1x sozinho) e no <video>
_VELOCIDADE_JS = """
var p = document.getElementById('movie_player');
if (p && p.setPlaybackRate) { p.setPlaybackRate(arguments[0]); }
var v = document.querySelector('#movie_player video');
if (v) { v.playbackRate = arguments[0]; }
"""
_AUTOPLAY_JS = """
var b = document.querySelector('.ytp-autonav-toggle-button');
if (b && b.getAttribute('aria-checked') === 'true') {
  (b.closest('button') || b).click(); return true;
}
return false;
"""
# Vídeo que o YouTube tocaria em seguida (autoplay), dos dados da página; null
# se os dados não são deste vídeo ou o formato mudou
_PROXIMO_AUTOPLAY_JS = """
var vid = arguments[0];
function achar(r) {
  try {
    if (r.currentVideoEndpoint && r.currentVideoEndpoint.watchEndpoint.videoId !== vid) return null;
    return r.contents.twoColumnWatchNextResults.autoplay.autoplay.sets[0]
            .autoplayVideo.watchEndpoint.videoId || null;
  } catch (e) { return null; }
}
var f = document.querySelector('ytd-watch-flexy');
return achar(window.ytInitialData || {}) || (f && f.data ? achar(f.data) : null);
"""
_LER_MAIS_JS = """
var bs = Array.from(document.querySelectorAll('ytd-comment-thread-renderer #more'))
  .filter(function (b) { var r = b.getBoundingClientRect();
                         return b.offsetParent !== null && r.top > 0 && r.bottom < innerHeight; });
if (!bs.length) return false;
bs[Math.floor(Math.random() * bs.length)].click(); return true;
"""
_IDS_JS = """
var raiz = document.querySelector(arguments[0]) || document;
var out = [], visto = {};
raiz.querySelectorAll('a[href*="/watch?v="]').forEach(function (a) {
  if (a.closest('ytd-ad-slot-renderer, ytd-in-feed-ad-layout-renderer, '
                + 'ytd-promoted-video-renderer, ytd-promoted-sparkles-web-renderer')) return;
  var m = a.href.match(/[?&]v=([\\w-]{11})/);
  if (m && !visto[m[1]]) { visto[m[1]] = 1; out.push(m[1]); }
});
return out;
"""


def _rolar(driver, total: int) -> None:
    """Rola `total` px (negativo = para cima) em passos irregulares, como uma roda de mouse."""
    sinal, feito = (1 if total > 0 else -1), 0
    while feito < abs(total):
        passo = random.randint(40, 120)
        driver.execute_script("window.scrollBy(0, arguments[0]);", sinal * passo)
        feito += passo
        time.sleep(random.uniform(0.03, 0.15))
    time.sleep(random.uniform(0.3, 1.2))


def minimizar(driver) -> None:
    """Minimiza a janela do Chrome (o vídeo continua tocando normalmente)."""
    if MINIMIZAR_JANELAS:
        import account_cookies
        account_cookies.minimizar_janela(driver)     # pronto: o vigia o mantém minimizado


def videos_og(driver, vid: str, perfil: Optional[str]) -> List[str]:
    """
    Os vídeos da rede inicial (og_clusters): a semente + os N_HOME_OG primeiros
    da HOME, lida depois de abrir a semente (na conta logada, se houver). Home
    quase vazia (comum sem login): os recomendados "a seguir" da semente.
    """
    safe_get(driver, f"https://www.youtube.com/watch?v={vid}")
    human_delay(5.0, 8.0)                          # a semente abre (e conta para a home)
    safe_get(driver, "https://www.youtube.com/")
    human_delay(3.0, 5.0)
    home = [c for c in ids_na_pagina(driver, "ytd-rich-grid-renderer", N_HOME_OG + 1)
            if c != vid][:N_HOME_OG]                # a semente pode aparecer na home
    quem = f"conta {perfil}" if perfil else "sem login"
    if len(home) >= 10:
        tela(f"Rede inicial: {len(home)} vídeos da home ({quem}) depois de abrir a semente.")
        return [vid] + home
    tela(f"!!! Home ({quem}) só com {len(home)} vídeos; uso os \"a seguir\" da semente.")
    return [vid] + [c for c in a_seguir(driver, vid) if c != vid]


def a_seguir(driver, vid: str, maximo: Optional[int] = None) -> List[str]:
    """
    TODOS os recomendados "a seguir" (barra lateral) de `vid`, abrindo o vídeo
    no navegador e rolando até a barra parar de crescer (4 tentativas) ou chegar
    a `maximo` (MAX_A_SEGUIR). Só vídeos /watch (shorts ficam de fora).
    """
    maximo = maximo or MAX_A_SEGUIR
    safe_get(driver, f"https://www.youtube.com/watch?v={vid}")
    time.sleep(random.uniform(3.0, 5.0))
    try:                                          # o vídeo não precisa tocar
        driver.execute_script("var v = document.querySelector('#movie_player video');"
                              "if (v) { v.muted = true; v.pause(); }")
    except WebDriverException:
        pass
    ids: List[str] = []
    parado = 0
    for _ in range(60):
        novos = []
        for u in get_recommended_urls(driver, n=maximo * 2):
            if "/watch" in u:
                c = _extract_video_id(u)
                if c not in novos:
                    novos.append(c)
        if len(novos) >= maximo:
            return novos[:maximo]
        parado = parado + 1 if len(novos) <= len(ids) else 0
        ids = novos
        if parado >= 4:
            break
        driver.execute_script("window.scrollTo(0, document.documentElement.scrollHeight);")
        time.sleep(random.uniform(1.2, 2.0))
    return ids


def ids_na_pagina(driver, raiz: str, n: int) -> List[str]:
    """
    Primeiros n vídeos (/watch) da página, rolando para carregar mais: primeiro
    como uma pessoa, depois até o fim da página (a busca e a home carregam ~20
    por vez). Para quando chega a n ou a página para de crescer (4 tentativas).
    """
    ids: List[str] = []
    parado = 0
    for tentativa in range(40):
        novos = driver.execute_script(_IDS_JS, raiz) or []
        if len(novos) >= n:
            return novos[:n]
        parado = parado + 1 if len(novos) <= len(ids) else 0
        ids = novos
        if parado >= 4:
            break
        if tentativa < 3:
            random_scroll(driver, 600, 1400)
        else:
            driver.execute_script("window.scrollTo(0, document.documentElement.scrollHeight);")
            time.sleep(random.uniform(1.2, 2.0))
    return ids[:n]


class VideoNaoAbre(Exception):
    pass


def abrir_video(driver, vid: str) -> None:
    """Garante que o player está no vídeo certo e tocando; senão levanta erro."""
    for tentativa in range(3):
        if current_video_id(driver) != vid:
            safe_get(driver, f"https://www.youtube.com/watch?v={vid}")
            human_delay(2.0, 4.0)
        if current_video_id(driver) != vid:
            continue
        skip_ad(driver)
        play_video(driver)
        if wait_for_playback(driver):
            return
        save_screenshot(driver, "travado", vid)
        safe_get(driver, f"https://www.youtube.com/watch?v={vid}")
    raise VideoNaoAbre(f"Vídeo {vid} não abriu/tocou depois de 3 tentativas.")


# Clique de verdade (projeto dynamic): o próximo vídeo é aberto clicando na miniatura dele
# na barra "a seguir" (página do vídeo que acabou) ou na home (lida numa 2ª aba enquanto o
# vídeo tocava). Sem a miniatura, ou se o clique não levar ao vídeo: pela URL.
RAIZES_BARRA = ["#related", "ytd-watch-next-secondary-results-renderer"]
RAIZES_HOME = ["ytd-rich-grid-renderer"]

_MINIATURA_JS = """
var sels = arguments[0], id = arguments[1];
for (var i = 0; i < sels.length; i++) {
  var raiz = document.querySelector(sels[i]);
  if (!raiz) continue;
  var melhor = null, area = -1;
  raiz.querySelectorAll('a[href*="v=' + id + '"]').forEach(function (a) {
    if (a.closest('ytd-ad-slot-renderer, ytd-in-feed-ad-layout-renderer, '
                  + 'ytd-promoted-video-renderer, ytd-promoted-sparkles-web-renderer')) return;
    var m = a.href.match(/[?&]v=([\\w-]{11})/);
    if (!m || m[1] !== id || /[?&]list=/.test(a.href)) return;
    var r = a.getBoundingClientRect(), ar = r.width * r.height;   // a miniatura é o maior link
    if (ar > area) { area = ar; melhor = a; }
  });
  if (melhor) return melhor;
}
return null;
"""


def clicar_video(driver, vid: str, raizes: List[str], espera: float = 15.0) -> bool:
    """Clica (mouse de verdade, ActionChains) na miniatura de `vid` dentro de `raizes` e
    confere que o player foi para ele. False: não achou a miniatura ou o clique não levou."""
    for tentativa in range(2):
        try:
            el = driver.execute_script(_MINIATURA_JS, raizes, vid)
            if el is None:
                return False
            driver.execute_script("arguments[0].scrollIntoView({block: 'center'});", el)
            time.sleep(random.uniform(0.6, 1.4))
            ActionChains(driver).move_to_element(el).pause(random.uniform(0.2, 0.6)).click().perform()
        except WebDriverException as e:
            log(f"clique em {vid} falhou ({type(e).__name__}); tentativa {tentativa + 1}/2.")
            continue
        fim = time.time() + espera
        while time.time() < fim:
            if current_video_id(driver) == vid:
                return True
            time.sleep(0.5)
        return False                           # clicou e não foi: abre pela URL
    return False


def so_uma_aba(driver, manter: Optional[str] = None) -> None:
    """Fecha as outras abas e fica em `manter` (padrão: a aba atual)."""
    manter = manter or driver.current_window_handle
    for h in list(driver.window_handles):
        if h != manter:
            driver.switch_to.window(h)
            driver.close()
    driver.switch_to.window(manter)
    minimizar(driver)                  # trocar de aba traz a janela para a frente


# ---------------------------------------------------------------------------
# Caminhada
# ---------------------------------------------------------------------------

CRITERIOS_ATIVOS: Dict[str, str] = {}     # thread -> critério da sessão em andamento
_trava_ativos = threading.Lock()


def em_replay(w: Dict) -> bool:
    """Projeto dynamic: a caminhada ainda está refazendo o caminho até a direção (não achou
    o cluster dela)."""
    dy = w.get("dyn") if isinstance(w, dict) else None
    return bool(dy and (dy.get("replay") or {}).get("fase"))


class SemLogin(Exception):
    pass


# Vídeo que não abre: 1ª vez, a sessão PAUSA (outra caminhada assume); na volta,
# se ainda não abrir, troca pelo SUBSTITUTO: a próxima melhor opção do round
# anterior (ver substituto_do_round). Sem substituto possível: caminhada abandonada.
SUBSTITUICOES_CSV = os.path.join(PASTA, "substituicoes_eleitoral.csv")
CAMPOS_SUBSTITUICOES = ["timestamp", "dia", "criterio", "perfil", "passo", "video_falhou",
                        "substituto", "escolha", "nota_substituto"]


def substituto_do_round(w: Dict, perfil: str, excluir: set):
    """
    A "segunda opção" do round anterior, pelos candidatos registrados no CSV de
    recomendações (sem reabrir nada): entre os que passaram no filtro de
    eleição, o de MAIOR nota (no "voter", a MENOR distância) que não falhou e
    não foi assistido. Sem nenhum
    válido: o primeiro candidato em português ainda não assistido, na ordem da
    barra. Devolve (video_id, escolha, linha do CSV) ou None.
    """
    path = arquivo_caminhada("recomendacoes", w, perfil)
    if not os.path.isfile(path) or not w.get("rounds_feitos"):
        return None
    with _trava_csv, open(path, newline="", encoding="utf-8") as f:
        linhas = [r for r in csv.DictReader(f) if r.get("passo") == str(w["rounds_feitos"])]
    linhas = [r for r in linhas if r["video_id"] not in excluir]
    validas = [r for r in linhas if r.get("status") == "passou" and r.get("nota_criterio")]
    if validas:
        # No critério "voter" a nota é uma distância: a melhor é a MENOR
        melhor = min if w["criterio"] in CRITERIOS_VOTANTE else max
        r = melhor(validas, key=lambda r: float(r["nota_criterio"]))
        return r["video_id"], "substituto_criterio", r
    com_prob = [r for r in linhas if _float(r.get("prob_eleicao")) is not None]
    if com_prob:
        r = max(com_prob, key=lambda r: _float(r["prob_eleicao"]))
        return r["video_id"], "substituto_prob_eleicao", r
    pt = sorted((r for r in linhas if (r.get("portugues") == "True" or not FILTRAR_PORTUGUES)
                 and r.get("tipo", "video") == "video"),
                key=lambda r: int(r["posicao"]))
    if pt:
        return pt[0]["video_id"], "substituto_barra", pt[0]
    return None


class BuscaBloqueada(Exception):
    """O YouTube barrou a busca de candidatos e ninguém resolveu a verificação a tempo."""


def abandonar_caminhada(perfil: str, w: Dict, motivo: str) -> None:
    """Grava a caminhada como INCOMPLETA e devolve o critério para a fila do dia."""
    tela(f"!!! Caminhada de {perfil} (dia {w['dia']}, critério {w['criterio']}, "
        f"{w['rounds_feitos']} rounds) INCOMPLETA: {motivo}. O critério recomeça do zero.")
    with open(arquivo_caminhada("caminhada", w, perfil).replace(".csv", "_INCOMPLETA.txt"),
              "w", encoding="utf-8") as f:
        f.write(f"Abandonada em {agora()} após {w['rounds_feitos']} rounds: {motivo}.\n")
    encerrar_tentativa(w["dia"], w["criterio"], w["rounds_feitos"], "abandonada")
    update_profile(perfil, **{CHAVE_CAMINHADA: None})


NOVA = "__nova__"                         # em NAO_CABE: a semente do dia novo não cabe no período
_trava_escolha = threading.Lock()
_novas_em_curso: set = set()              # perfis reservados para começar uma caminhada nova


def _ranking(alvo, excluir) -> List:
    """
    Perfis que podem rodar agora, na ordem das regras: (chave, perfil, é nova).
    1º a caminhada que já rodou NESTE período; depois uma caminhada NOVA (perfis
    sem caminhada, o que descansou mais primeiro), se houver menos de
    MAX_CAMINHADAS_ABERTAS abertas; depois a caminhada parada há mais tempo
    (pelo início do último período em que rodou). Chamar com _trava_escolha.
    """
    P = load_profiles()
    atual = inicio_periodo_atual()
    # Critério que outra thread já está rodando vai para o fim (se há outro livre):
    # as threads rodam critérios diferentes ao mesmo tempo
    ocupados = _criterios_ocupados()
    tem_livre = bool(set(alvo) - ocupados)

    def repetido(c) -> int:
        return int(tem_livre and c in ocupados)

    def livre(p):
        return (not is_active(p) and p["id"] not in excluir and cookies_usable(p)
                and seconds_since(last_session(p)) >= DESCANSO_MIN_SECS
                and (not SO_PERFIS or p["id"] in SO_PERFIS))
    abertas = len(_novas_em_curso) + sum(
        1 for p in P if (w := p.get(CHAVE_CAMINHADA)) and w["criterio"] in alvo)
    opcoes = []
    for p in P:
        w = p.get(CHAVE_CAMINHADA)
        if not livre(p):
            continue
        if w and w["criterio"] not in CRITERIOS:
            opcoes.append(((0, 0, ""), p, False))      # critério retirado: cancela logo
        elif w and w["criterio"] in alvo:
            ultimo = w.get("periodo_inicio") or ""
            agora_ = ultimo == atual or PROJETOS[PROJETO].get("sem_periodo")   # sem períodos: retoma 1º
            opcoes.append(((repetido(w["criterio"]), 0 if agora_ else 2, ultimo), p, False))
    if abertas < MAX_CAMINHADAS_ABERTAS and NAO_CABE.get(NOVA) != periodo_atual():
        novos = sorted((p for p in P if not p.get(CHAVE_CAMINHADA) and livre(p)),
                       key=lambda p: last_session(p) or "")      # quem descansou mais primeiro
        opcoes += [((0, 1, last_session(p) or ""), p, True) for p in novos]
    return sorted(opcoes, key=lambda o: o[0])


def _opcoes(alvo, excluir) -> List[Dict]:
    """
    As opções do menu, a 1ª sendo a que as regras escolheriam. Cada uma:
    {"perfil", "tipo": continuar | semente_nova | mesma_semente, "dia", "criterio", "texto"}.
    """
    ranking = _ranking(alvo, excluir)
    with estado_travado() as est:
        pendentes = [(int(d), c, dia["semente"]) for d, dia in sorted(est["dias"].items(),
                                                                       key=lambda x: int(x[0]))
                     for c, info in dia["criterios"].items()
                     if info["status"] == "pendente" and c in alvo]
        if _uma_semente_por_vez():       # um dia por vez: só o mais antigo em aberto
            aberto = _dia_aberto(est)
            pendentes = [x for x in pendentes if x[0] == aberto]
        opcoes = []
        for _, p, nova in ranking:
            w = p.get(CHAVE_CAMINHADA)
            if not nova:
                if w["criterio"] not in CRITERIOS:
                    texto = f"{p['id']} – cancelar a caminhada do critério retirado {w['criterio']}"
                else:
                    texto = (f"{p['id']} – continuar: dia {w.get('dia', '?')}, critério {w['criterio']}, "
                             f"round {w.get('rounds_feitos', 0) + 1}, "
                             f"{w.get('assistido_total_seg', 0) / 3600:.1f}/{META_ASSISTIDO_SECS / 3600:.0f} h")
                opcoes.append({"perfil": p["id"], "tipo": "continuar", "texto": texto})
                continue
            # Perfil sem caminhada: a MESMA semente de um dia com critério pendente
            # (o dia mais antigo e, nele, o critério do rodízio primeiro, como nas
            # regras), ou uma semente NOVA
            vezes = {c: _vezes(est, p["id"], c) for c in alvo}
            ocupados = _criterios_ocupados()
            fixa = PROJETOS[PROJETO].get("ordem_fixa")
            ordenados = sorted(pendentes, key=lambda x: (x[1] in ocupados, x[0],
                                                         0 if fixa else vezes.get(x[1], 0),
                                                         CRITERIOS.index(x[1])))
            if _modo_dinamico():           # dynamic: só as direções desta conta (país)
                contas = _contas_validas()
                ordenados = [x for x in ordenados if _conta_pode(est, x[0], x[1], p["id"], contas)]
            if fixa:                       # ordem fixa: para cada perfil, só o próximo critério
                ordenados = ordenados[:1]
            for d, c, semente in ordenados:
                opcoes.append({"perfil": p["id"], "tipo": "mesma_semente", "dia": d, "criterio": c,
                               "texto": f"{p['id']} – nova caminhada com a MESMA semente do dia {d} "
                                        f"(\"{(semente.get('titulo') or semente['video_id'])[:45]}\"), "
                                        f"critério {c}"})
            termo = proximo_termo(est)
            if termo is not None:                      # ainda há palavra-semente
                # projeto clusters: os critérios só existem depois da rede inicial do dia
                c = (_criterio_do_rodizio(est, p["id"], list(alvo)) if alvo
                     else "h_1" if _modo_hier() else "cluster_interest_1")
                opcoes.append({"perfil": p["id"], "tipo": "semente_nova", "criterio": c,
                               "texto": f"{p['id']} – nova caminhada com semente NOVA (dia novo, "
                                        f"busca por \"{termo}\"), critério {c}"})
    return opcoes


_trava_menu = threading.Lock()


def _avisar_desktop(msg: str) -> None:
    _TERMINAL.write("\a")
    _TERMINAL.flush()
    if shutil.which("notify-send"):
        try:
            subprocess.run(["notify-send", "-u", "critical", "Caminhada eleitoral", msg], timeout=5)
        except Exception:
            pass


def perguntar(titulo: str, textos: List[str], padrao: int = 0) -> int:
    """
    Mostra as opções no terminal e espera a escolha até ESPERA_ESCOLHA_SECS
    (Enter = padrão). Sem terminal, sem resposta ou com Ctrl+C: o padrão.
    Chamar com _trava_menu (uma pergunta por vez; as threads esperam a vez).
    """
    if ESPERA_ESCOLHA_SECS <= 0 or not sys.stdin or not sys.stdin.isatty():
        return padrao
    if PARAR.is_set():
        return padrao
    n = len(textos)
    linhas = [f"\n=== {titulo} ==="]
    linhas += [f"  {i + 1}- {t}{'   <- padrão' if i == padrao else ''}" for i, t in enumerate(textos)]
    linhas.append(f"Escolha 1-{n} e Enter (só Enter = {padrao + 1}; sem resposta em "
                  f"{ESPERA_ESCOLHA_SECS / 60:.0f} min, fica a {padrao + 1}): ")
    with _trava_log:
        _TERMINAL.write("\n".join(linhas))
        _TERMINAL.flush()
        _arquivo("\n".join(linhas), "completo")
    if PROJETOS[PROJETO].get("avisar_menu", True):
        _avisar_desktop(f"{titulo}: escolha no terminal ({ESPERA_ESCOLHA_SECS / 60:.0f} min).")
    fim = time.time() + ESPERA_ESCOLHA_SECS
    while time.time() < fim and not PARAR.is_set():
        pronto, _, _ = select.select([sys.stdin], [], [], 1.0)
        if not pronto:
            continue
        linha = sys.stdin.readline()
        if not linha:                              # stdin fechado
            break
        linha = linha.strip()
        if not linha:
            return padrao
        if linha.isdigit() and 1 <= int(linha) <= n:
            return int(linha) - 1
        with _trava_log:
            _TERMINAL.write(f"Opção inválida; digite um número de 1 a {n}: ")
            _TERMINAL.flush()
    if not PARAR.is_set():
        tela(f"(sem resposta: ficou a opção {padrao + 1})")
    return padrao


def _opcoes_fora_do_periodo(alvo, excluir, fora_periodo) -> List[Dict]:
    """
    Caminhadas paradas porque o próximo vídeo não cabe no período: no menu, como
    opção EXTRA de continuar mesmo assim (nunca a padrão).
    """
    fim = datetime.fromtimestamp(fim_do_periodo())
    opcoes = []
    for p in load_profiles():
        w = p.get(CHAVE_CAMINHADA)
        if (p["id"] not in fora_periodo or p["id"] in excluir or not w or w["criterio"] not in alvo
                or is_active(p) or not cookies_usable(p)):
            continue
        opcoes.append({"perfil": p["id"], "tipo": "continuar", "ignorar_periodo": True,
                       "texto": f"{p['id']} – continuar MESMO FORA DO PERÍODO: dia {w.get('dia', '?')}, "
                                f"critério {w['criterio']}, round {w.get('rounds_feitos', 0) + 1} "
                                f"(próximo vídeo ~{segundos_estimados(w['next_video']) / 60:.0f} min, "
                                f"passa das {fim:%H:%M})"})
    return opcoes


# Thread que respondeu "esperar o próximo período" -> período (não pergunta de novo nele)
SO_ESPERAR: Dict[str, str] = {}


def escolher_perfil(alvo, excluir, titulo: str, fora_periodo=frozenset()) -> Optional[tuple]:
    """
    Pergunta no menu (ou escolhe sozinho, pelas regras) e reserva o perfil.
    Devolve (perfil, opção escolhida) ou None se não há o que rodar.
    `fora_periodo`: perfis cujo próximo vídeo não cabe no período; entram no
    menu só como opção extra (continuar ignorando o período).
    """
    # Menu inteiro (opções, pergunta, reserva) numa vez só: a outra thread espera
    # e monta as SUAS opções depois, já sem o perfil escolhido aqui
    with _trava_menu:
        with _trava_escolha:
            opcoes = _opcoes(alvo, excluir | set(fora_periodo))
            extras = _opcoes_fora_do_periodo(alvo, excluir, fora_periodo)
        if not opcoes:
            # Só sobraram caminhadas fora do período: a padrão é esperar (e, se a
            # resposta for essa, não pergunta de novo neste período)
            fio = threading.current_thread().name
            if not extras or SO_ESPERAR.get(fio) == periodo_atual():
                return None
            opcoes = [{"perfil": None, "tipo": "esperar",
                       "texto": "não rodar nada agora: esperar o próximo período"}]
        opcoes = opcoes + extras
        i = perguntar(titulo, [o["texto"] for o in opcoes])
        if PARAR.is_set():
            return None
        escolhida = opcoes[i]
        if escolhida["tipo"] == "esperar":
            SO_ESPERAR[threading.current_thread().name] = periodo_atual()
            tela(f"→ {escolhida['texto']}")
            return None
        # A escolha; se outro PROCESSO pegou o perfil enquanto o menu estava
        # aberto, as outras opções na ordem das regras (as extras, fora do
        # período, só se tiverem sido a escolha)
        for o in [escolhida] + [o for o in opcoes
                                if o is not escolhida and o["tipo"] != "esperar"
                                and not o.get("ignorar_periodo")]:
            with _trava_escolha:
                try:
                    reserve_profile(o["perfil"])
                except RuntimeError:
                    continue
                if o["tipo"] != "continuar":
                    _novas_em_curso.add(o["perfil"])
            tela(f"→ {o['texto']}")
            return o["perfil"], _firmar_escolha(o)
        return None


def _firmar_escolha(o: Dict) -> Dict:
    """
    Faz a escolha valer JÁ, antes do menu da outra thread (ainda dentro de
    _trava_menu): o critério conta como "rodando" (a outra thread prefere outro)
    e, se for semente nova, o dia é criado agora (a outra thread vê o dia e
    oferece a MESMA semente com o próximo critério, em vez de outra semente
    nova). Se a busca da semente falhar aqui, a sessão tenta de novo depois.
    """
    criterio = o.get("criterio")
    if o["tipo"] == "continuar":
        criterio = ((get_profile(o["perfil"]) or {}).get(CHAVE_CAMINHADA) or {}).get("criterio")
    if criterio:
        with _trava_ativos:
            CRITERIOS_ATIVOS[threading.current_thread().name] = criterio
    if o["tipo"] == "semente_nova":
        try:
            d = criar_dia(perfil=o["perfil"])
        except Exception as e:                       # a sessão tenta de novo (e trata o erro)
            log(f"Semente nova na escolha falhou ({type(e).__name__}: {e}); a sessão tenta depois.")
            return o
        if d is not None:
            return dict(o, tipo="mesma_semente", dia=d)
    return o


def marcar_nao_cabe(perfil: str, vid: str) -> None:
    """O próximo vídeo do perfil não cabe no que resta do período: fica de fora até ele mudar."""
    NAO_CABE[perfil] = periodo_atual()
    tela(f"⏸ {perfil}: o próximo vídeo ({segundos_estimados(vid) / 60:.0f} min estimados) não cabe "
         f"antes das {datetime.fromtimestamp(fim_do_periodo()):%H:%M} (fim do período); "
         f"continua no próximo período.")


class Worker(threading.Thread):
    def __init__(self, idx: int):
        super().__init__(name=f"caminhada{idx}")
        self.driver = None
        self.perfil: Optional[str] = None
        self.prefetcher: Optional[CandidatePrefetcher] = None
        self._vistos: set = set()            # vídeos já assistidos na caminhada atual
        self._tipos: Dict[str, str] = {}     # recomendado -> video | short | live...
        self._ignorar_periodo_ate = 0.0      # até quando a regra do período fica de lado

    # -- Loop principal ---------------------------------------------------

    def run(self) -> None:
        self.prefetcher = CandidatePrefetcher(nome=f"{self.name}-prefetch")
        try:
            while not PARAR.is_set():
                try:
                    verificar_abandonos()
                    if not self._uma_sessao():
                        PARAR.wait(ESPERA_SEM_PERFIL_SECS)
                except Exception as e:
                    if PARAR.is_set():               # erro no meio do encerramento (Ctrl+C)
                        log(f"Sessão encerrada no Ctrl+C ({type(e).__name__}).")
                        continue
                    tela(f"ERRO na sessão ({getattr(self, '_ultimo_perfil', '-')}): "
                         f"{type(e).__name__}: {e}")
                    log(traceback.format_exc())
                    PARAR.wait(60)
        finally:
            self.prefetcher.close()

    def _uma_sessao(self) -> bool:
        """Uma sessão num perfil. False se não havia perfil/critério disponível."""
        alvo = _alvo()
        # Caminhada de critério fora do foco: perfil fica de fora (pausado)
        fora_do_foco = {p["id"] for p in load_profiles()
                        if (w := p.get(CHAVE_CAMINHADA)) and w["criterio"] in CRITERIOS
                        and w["criterio"] not in alvo}
        periodo = periodo_atual()
        nao_cabem = {p for p, per in list(NAO_CABE.items()) if per == periodo}
        escolha = escolher_perfil(alvo, fora_do_foco, f"{self.name}: o que esta thread roda agora?",
                                  fora_periodo=nao_cabem)
        self.perfil = self._ultimo_perfil = escolha[0] if escolha else None
        plano = escolha[1] if escolha else {}
        # Escolhida no menu "mesmo fora do período": a regra do período fica de lado
        # até o período atual acabar (depois, vale de novo para o período seguinte)
        self._ignorar_periodo_ate = fim_do_periodo() if plano.get("ignorar_periodo") else 0.0
        if self.perfil is None:
            if _uma_semente_por_vez() and _so_em_andamento():
                # a semente só tem caminhadas rodando: espera um ramo novo (avisa uma vez)
                msg = (f"{self.name}: esperando um cluster novo para explorar (as caminhadas "
                       f"desta semente estão todas em andamento).")
                if getattr(self, "_avisou_espera", None) != msg:
                    tela(msg)
                    self._avisou_espera = msg
                else:
                    log(msg)
                return False
            self._avisou_espera = None
            tela(f"Nenhum perfil livre agora; esperando {ESPERA_SEM_PERFIL_SECS / 60:.0f} min. "
                 + _motivos_perfis(fora_do_foco))
            return False
        self._avisou_espera = None
        self._abriu = False
        try:
            # Antes de abrir o navegador: o próximo vídeo cabe no que resta do período?
            # Se não, o perfil fica de fora (sem descanso) e a thread pega outro
            w0 = get_profile(self.perfil).get(CHAVE_CAMINHADA)
            if w0:                                   # já conta como "rodando" para as outras threads
                with _trava_ativos:
                    CRITERIOS_ATIVOS[self.name] = w0["criterio"]
            if (w0 and w0["criterio"] in CRITERIOS and not plano.get("ignorar_periodo")
                    and not cabe_no_periodo(w0["next_video"])):
                marcar_nao_cabe(self.perfil, w0["next_video"])
                return True
            d_novo = None
            if w0 is None:
                # Caminhada nova, no dia escolhido no menu (mesma semente), num dia
                # novo (semente nova) ou, sem menu, no dia das regras.
                # A semente cabe no que resta do período?
                if plano.get("tipo") == "semente_nova":
                    d_novo = criar_dia(perfil=self.perfil)
                    if d_novo is None and _uma_semente_por_vez():
                        d_novo = dia_para_trabalhar(self.perfil)   # a semente atual ainda tem cluster
                elif plano.get("tipo") == "mesma_semente":
                    d_novo = plano["dia"]
                else:
                    d_novo = dia_para_trabalhar(self.perfil)
                d = d_novo
                if d is None:
                    if _uma_semente_por_vez():
                        tela(f"{self.perfil}: nada a fazer agora — a semente atual só tem caminhadas "
                             f"em andamento; a próxima semente vem quando todas acabarem.")
                    else:
                        tela("Sem caminhada nova possível: todas as palavras-semente já foram usadas "
                             "(acrescente palavras em PROJETOS['" + PROJETO + "']['termos']).")
                    return False
                semente = semente_do_dia(d)["video_id"]
                if not cabe_no_periodo(semente):
                    NAO_CABE[NOVA] = periodo
                    tela(f"⏸ Caminhada nova (dia {d}) fica para o próximo período: a semente "
                         f"({segundos_estimados(semente) / 60:.0f} min estimados) não cabe antes das "
                         f"{datetime.fromtimestamp(fim_do_periodo()):%H:%M}.")
                    return True
            try:
                self.driver = start_session(self.perfil)
                minimizar(self.driver)
            except LoginIncerto:
                # Página lenta: não se sabe se o login vale. A conta NÃO é marcada
                # como sem login; tenta de novo depois
                tela(f"  {self.perfil}: não deu para confirmar o login (página lenta); "
                     f"a conta continua valendo, tento de novo daqui a pouco.")
                return False
            except LoginFalhou:
                if falha_de_login(self.perfil):
                    notificar(f"Precisa fazer login no perfil {self.perfil}! (2 sessões seguidas "
                              f"sem login; python3 account_cookies.py capture {self.perfil})")
                else:
                    tela(f"  !!! {self.perfil}: login não confirmado (1ª vez seguida; print em "
                         f"screenshots/). A conta continua valendo e é tentada de novo; se falhar "
                         f"outra vez, é marcada sem login.")
                return True
            mark_cookies(self.perfil, True)
            self._abriu = True

            w = get_profile(self.perfil).get(CHAVE_CAMINHADA)
            if w is not None and w["criterio"] not in CRITERIOS:
                # Critério retirado (ex.: 2.1): a caminhada dele é encerrada
                encerrar_tentativa(w["dia"], w["criterio"], w["rounds_feitos"], "cancelada")
                update_profile(self.perfil, **{CHAVE_CAMINHADA: None})
                tela(f"✖ {self.perfil}: caminhada do critério {w['criterio']} (retirado) cancelada "
                     f"no round {w['rounds_feitos']}.")
                w = None
            if w is None:
                d = d_novo if d_novo is not None else dia_para_trabalhar(self.perfil)
                crit = pegar_criterio(self.perfil, d, plano.get("criterio")) if d is not None else None
                if crit is None and d_novo is not None:
                    d = dia_para_trabalhar(self.perfil)   # o critério escolhido foi pego: outro
                    crit = pegar_criterio(self.perfil, d) if d is not None else None
                if crit is None:
                    log(f"Dia {d}: nenhum critério pendente (os restantes estão em andamento).")
                    return False
                with _trava_ativos:
                    CRITERIOS_ATIVOS[self.name] = crit
                try:
                    if not clear_watch_history(self.driver, 10):
                        raise RuntimeError("Não consegui limpar o histórico; caminhada não iniciada.")
                    semente = semente_do_dia(d)
                    w = {"dia": d, "criterio": crit, "rounds_feitos": 0,
                         "next_video": semente["video_id"], "nota_next": None, "inicio": agora(),
                         "termo": termo_do_dia(d)}
                    if _modo_dinamico():            # a direção e o 1º vídeo do cluster dela
                        w["dyn"], primeiro = iniciar_caminhada_dinamica(d, crit, self.perfil)
                        w["next_video"] = primeiro or semente["video_id"]
                        w["trilha"] = []
                    elif _modo_clusters():          # 1º vídeo da busca da CONTA; estado da rede
                        w["clusters"] = estado_inicial_clusters(d, crit)
                        w["next_video"] = (w["clusters"].pop("comeco", None)       # ramo: a âncora
                                           or semente_logada(self.driver, termo_do_dia(d))
                                           or semente["video_id"])
                        w["trilha"] = []
                    elif _modo_hier():              # a árvore e o 1º lote do cluster
                        w["hier"] = estado_inicial_hier(d, crit)
                        w["rounds_feitos"] = w["hier"].pop("rounds_antes", 0)
                        w["next_video"] = (w["hier"]["fila"] or [semente["video_id"]])[0]
                    update_profile(self.perfil, **{CHAVE_CAMINHADA: w})
                except BaseException:
                    encerrar_tentativa(d, crit, 0, "erro_inicio")   # critério volta para a fila
                    raise
                finally:
                    with _trava_escolha:
                        _novas_em_curso.discard(self.perfil)        # já conta como aberta
                tela(f"▶ {self.perfil}: começou caminhada NOVA — dia {d}, critério {crit}.")
            else:
                if _modo_hier() and "hier" in w and "fila" not in w["hier"]:
                    _atualizar_hier(w)              # caminhada da versão anterior (sem lotes)
                    update_profile(self.perfil, **{CHAVE_CAMINHADA: w})
                tela(f"▶ {self.perfil}: retomando dia {w['dia']}, critério {w['criterio']}, "
                    f"round {w['rounds_feitos'] + 1}.")
            # Modelos carregados ANTES de começar a assistir: assim nenhum round fica
            # esperando um carregamento (ou download) no meio do vídeo
            base = PROJETOS[PROJETO]["modelos_base"]
            chaves = base + MODELOS_CRITERIO.get(w["criterio"], [])
            with _trava_ativos:
                CRITERIOS_ATIVOS[self.name] = w["criterio"]
                todos = set(base).union(
                    *(MODELOS_CRITERIO.get(c, []) for c in CRITERIOS_ATIVOS.values()))
            modelos.manter(todos)                    # libera os modelos de critérios que pararam
            t0 = time.time()
            modelos.preparar(chaves)
            if time.time() - t0 > 5:
                tela(f"  {self.perfil}: modelos prontos em {time.time() - t0:.0f}s.")
            self._sessao(w)
            return True
        finally:
            if self.driver is not None:
                try:
                    snapshot_cookies(self.driver, self.perfil)
                except Exception:
                    pass
                shutdown_session(self.driver)
                self.driver = None
            # Só conta como sessão (e o perfil descansa) se o navegador chegou a abrir logado
            with _trava_ativos:
                CRITERIOS_ATIVOS.pop(self.name, None)
            with _trava_escolha:
                _novas_em_curso.discard(self.perfil)
            # Ctrl+C não conta como fim de sessão: o perfil não entra em descanso
            release_profile(self.perfil, walked=self._abriu and not PARAR.is_set())
            self.perfil = None

    def _sessao(self, w: Dict) -> None:
        criterio = w["criterio"]
        perfil = self.perfil

        def avaliar(vid, meta):
            titulo = ((meta or [vid])[0] or vid)[:55]
            tela(f"  {perfil}: analisando candidato: {titulo}")
            t0 = time.time()
            r = avaliar_candidato(vid, meta, criterio)
            if criterio in CRITERIOS_VOTANTE:
                if not r["tem_transcricao"]:
                    veredito = f"sem transcrição ({r.get('motivo_sem_transcricao', '?')}), não concorre"
                elif not r["passou"]:
                    veredito = f"transcrição curta ({r.get('palavras_moral', 0)} palavras), não concorre"
                else:
                    veredito = (f"{ESPEC_REDE[criterio][1]} [{', '.join(f'{x:.2f}' for x in r['vetor'])}], "
                                f"{r.get('comentaristas', 0)} comentaristas")
            elif not r["tem_transcricao"]:
                veredito = (f"sem transcrição ({r.get('motivo_sem_transcricao', '?')}), "
                            f"não concorre")
            elif not r["passou"]:
                veredito = f"não é sobre eleição ({r['prob_eleicao']:.2f})"
            elif r["nota"] is None:
                veredito = "sobre eleição, mas sem nota (faltam dados), não concorre"
            else:
                veredito = f"sobre eleição, nota {r['nota']:.4g}"
            if r["tempos"].get("whisper") is not None:
                veredito += f" (transcrito pelo Whisper em {r['tempos']['whisper']:.0f}s)"
            tela(f"  {perfil}:   -> {veredito} [{time.time() - t0:.0f}s]")
            return r
        self.prefetcher.set_avaliar(avaliar)
        self.prefetcher.trechos_audio = lambda meta: trechos_do_audio(
            duracao_segundos((meta or [None] * 11)[9]))
        self.prefetcher.palavras_comentarios = PALAVRAS_COMENTARIOS_CONSIDERADOS
        self.prefetcher.max_comentarios = (MAX_COMENTARIOS_VOTER if criterio in CRITERIOS_VOTANTE
                                           else None)
        self.prefetcher.comentarios_rapidos = bool(PROJETOS[PROJETO].get("comentarios_rapidos"))
        self.prefetcher.aviso = lambda msg, urgente: (notificar if urgente else tela)(f"{perfil}: {msg}")
        if PROJETOS[PROJETO].get("sem_periodo"):  # sem períodos: a sessão vai até a caminhada acabar
            log(f"{perfil}: sessão sem limite de horário (vai até a caminhada acabar; "
                f"depois a conta volta para o fim da fila).")
        else:                                       # a sessão vai até o fim do período do dia
            log(f"{perfil}: sessão até {datetime.fromtimestamp(fim_do_periodo()):%H:%M} "
                f"(fim do período {periodo_atual()}).")
        desde_reinicio, limite_reinicio, crashes = 0, next_restart_threshold(), 0
        if "assistido_total_seg" not in w:          # caminhada de versão anterior: soma do CSV
            w["assistido_total_seg"] = assistido_no_csv(w, perfil)

        while not PARAR.is_set() and not concluida(w):
            # Só começa o vídeo se der para assisti-lo antes do período acabar (a não
            # ser que, no menu, a escolha tenha sido continuar mesmo fora do período)
            if time.time() >= self._ignorar_periodo_ate and not cabe_no_periodo(w["next_video"]):
                marcar_nao_cabe(perfil, w["next_video"])
                break
            if w.get("periodo_inicio") != inicio_periodo_atual():
                w["periodo_inicio"] = inicio_periodo_atual()       # para o revezamento
                update_profile(perfil, **{CHAVE_CAMINHADA: w})
            try:
                self._round(w)
                crashes = 0
                w["falhas_abrir"] = 0
            except SemLogin:
                self._login_caiu()
                return
            except LoginIncerto:
                tela(f"⏸ {self.perfil}: não deu para confirmar o login (página lenta); fim da sessão "
                     f"no round {w['rounds_feitos']}, sem marcar a conta (retoma neste vídeo).")
                return
            except BuscaBloqueada:
                tela(f"⏸ {self.perfil}: verificação de robô não resolvida; fim da sessão no round "
                     f"{w['rounds_feitos']} (retoma neste vídeo depois). Outra caminhada começa.")
                return
            except VideoNaoAbre as e:
                w["falhas_abrir"] = w.get("falhas_abrir", 0) + 1
                if w["falhas_abrir"] == 1 and "hier" not in w:
                    # 1ª falha: pausa esta caminhada (o perfil descansa) e outra assume
                    update_profile(self.perfil, **{CHAVE_CAMINHADA: w})
                    tela(f"⏸ {self.perfil}: {e} Pausando esta caminhada; na volta tenta de novo "
                         f"e, se não abrir, troca pela 2ª opção do round anterior.")
                    return
                if not self._substituir(w):
                    abandonar_caminhada(self.perfil, w, f"vídeo {w['next_video']} não abre e "
                                                        f"não há outra opção no round anterior")
                    return
                continue                        # tenta o substituto agora mesmo
            except WebDriverException as e:
                crashes += 1
                tela(f"ERRO {self.perfil}: navegador caiu ({crashes}/{MAX_CRASHES}): {type(e).__name__}; reiniciando.")
                if crashes >= MAX_CRASHES:
                    raise
                if not self._reiniciar(salvar_cookies=False):
                    return
                desde_reinicio, limite_reinicio = 0, next_restart_threshold()
                continue

            update_profile(self.perfil, **{CHAVE_CAMINHADA: w})
            snapshot_cookies(self.driver, self.perfil)
            desde_reinicio += 1
            if not concluida(w) and desde_reinicio >= limite_reinicio:
                t0 = time.time()
                if not self._reiniciar(salvar_cookies=True):
                    return
                registrar_tempos(w, self.perfil, w["rounds_feitos"],
                                 {"reiniciar_navegador": time.time() - t0})
                desde_reinicio, limite_reinicio = 0, next_restart_threshold()

        if PARAR.is_set():
            return                  # Ctrl+C: na volta, retoma neste vídeo
        if concluida(w):
            criterio = w["criterio"]                    # dynamic: pode ter trocado de direção
            encerrar_tentativa(w["dia"], criterio, w["rounds_feitos"], "feita")
            update_profile(self.perfil, **{CHAVE_CAMINHADA: None})
            fim = f" ({w['dyn']['fim']})" if "dyn" in w else ""
            tela(f"✔ {self.perfil}: caminhada dia {w['dia']} critério {criterio} CONCLUÍDA{fim}.")
        else:
            tela(f"⏸ {self.perfil}: fim da sessão no round {w['rounds_feitos']} "
                 f"({w['assistido_total_seg'] / 3600:.1f} h de vídeo); o perfil descansa.")

    def _substituir(self, w: Dict) -> bool:
        """Troca o next_video que não abre pela 2ª opção do round anterior (ver substituto_do_round).
        Projeto hierarquico: pelo próximo vídeo do lote (ou um sorteado do cluster)."""
        falhou = w["next_video"]
        w.setdefault("falharam", []).append(falhou)
        if "hier" in w:
            h = w["hier"]
            h["fila"] = [v for v in h["fila"] if v != falhou] or sortear_lote(
                [v for v in h["arvore"].get(h["interesse"], []) if v not in w["falharam"]],
                h["assistidos"], random.Random(f"{w['dia']}-{w['criterio']}-sub{len(w['falharam'])}"), 1)
            if not h["fila"]:
                return False
            w.update(next_video=h["fila"][0], falhas_abrir=0)
            update_profile(self.perfil, **{CHAVE_CAMINHADA: w})
            anexar_csv(SUBSTITUICOES_CSV, CAMPOS_SUBSTITUICOES, [{
                "timestamp": agora(), "dia": w["dia"], "criterio": w["criterio"], "perfil": self.perfil,
                "passo": w["rounds_feitos"], "video_falhou": falhou, "substituto": h["fila"][0],
                "escolha": "proximo_do_lote", "nota_substituto": None}])
            tela(f"↪ {self.perfil}: {falhou} não abre; indo para o próximo vídeo do lote.")
            return True
        excluir = set(w["falharam"]) | videos_assistidos(w, self.perfil)
        sub = substituto_do_round(w, self.perfil, excluir)
        if sub is None:
            update_profile(self.perfil, **{CHAVE_CAMINHADA: w})
            return False
        novo, escolha, linha = sub
        w.update(next_video=novo, falhas_abrir=0,
                 nota_next={"prob_eleicao": _float(linha.get("prob_eleicao")),
                            "nota": _float(linha.get("nota_criterio"))})
        update_profile(self.perfil, **{CHAVE_CAMINHADA: w})
        anexar_csv(SUBSTITUICOES_CSV, CAMPOS_SUBSTITUICOES, [{
            "timestamp": agora(), "dia": w["dia"], "criterio": w["criterio"], "perfil": self.perfil,
            "passo": w["rounds_feitos"], "video_falhou": falhou, "substituto": novo,
            "escolha": escolha, "nota_substituto": linha.get("nota_criterio")}])
        tela(f"↪ {self.perfil}: {falhou} continua sem abrir; indo para a 2ª opção do round "
             f"{w['rounds_feitos']}: {(linha.get('titulo') or novo)[:60]} ({escolha}).")
        return True

    def _login_caiu(self) -> None:
        try:
            if self.driver is not None:
                save_screenshot(self.driver, f"login_caiu_{self.perfil}")
        except Exception:
            pass
        if falha_de_login(self.perfil):
            notificar(f"O login do perfil {self.perfil} caiu no meio da caminhada! (2 sessões "
                      f"seguidas sem login; python3 account_cookies.py capture {self.perfil})")
        else:
            tela(f"  !!! {self.perfil}: o login parece ter caído (1ª vez seguida; print em "
                 f"screenshots/). A conta continua valendo e é tentada de novo; se falhar outra "
                 f"vez, é marcada sem login.")

    def _reiniciar(self, salvar_cookies: bool) -> bool:
        """Reinicia o navegador (com a pausa curta). False se o login não voltou."""
        self._clique_pendente, self._abas = None, None      # as abas antigas morreram
        try:
            self.driver = restart_session(self.driver, self.perfil, save_cookies=salvar_cookies)
            minimizar(self.driver)
            return True
        except LoginIncerto:
            self.driver = None            # o antigo já foi fechado pelo restart_session
            tela(f"  {self.perfil}: não deu para confirmar o login ao reabrir (página lenta); "
                 f"fim da sessão, a conta continua valendo.")
            return False
        except LoginFalhou:
            self.driver = None
            self._login_caiu()
            return False

    # -- Um round ----------------------------------------------------------

    def _round(self, w: Dict) -> None:
        d = self.driver
        passo = w["rounds_feitos"] + 1
        vid = w["next_video"]
        tempos: Dict[str, float] = {}
        # Round de home (home_a_cada): os candidatos vêm da home da conta, lida na
        # própria aba ANTES de abrir o vídeo (a home de depois do vídeo anterior);
        # assim eles são avaliados enquanto o vídeo toca, como os da barra
        # Projeto com "home_e_barra" (clusters): a home é lida em TODO round e os candidatos
        # são os da barra E os da home
        ids_home: List[str] = []
        home_lida: List[str] = []                       # a home como veio (vale como a foto da home)
        home_lida_em = None
        a_cada = PROJETOS[PROJETO].get("home_a_cada")
        home_e_barra = bool(PROJETOS[PROJETO].get("home_e_barra")) and _do_projeto(w["criterio"])
        # dynamic (clique de verdade): a home é lida DEPOIS de abrir o vídeo, numa 2ª aba que
        # fica aberta até o fim do round (o próximo pode ser clicado nela); ver _abrir_dinamico
        clique = _modo_dinamico() and "dyn" in w
        if not clique and ((a_cada and passo % a_cada == 0 and _do_projeto(w["criterio"]))
                           or home_e_barra):
            t0 = time.time()
            try:
                safe_get(d, "https://www.youtube.com/")
                human_delay(3.0, 5.0)
                home_lida, home_lida_em = ids_na_pagina(d, "ytd-rich-grid-renderer", N_FOTO), agora()
                ids_home = [c for c in home_lida if c != vid]
            except WebDriverException as e:
                log(f"{self.perfil}: não li a home ({type(e).__name__}); candidatos da barra.")
            tempos["ler_home"] = time.time() - t0
            if not ids_home:
                log(f"{self.perfil}: home sem vídeos neste round; candidatos da barra.")
        t0 = time.time()
        aberto_por = self._abrir_dinamico(w, vid) if clique else None
        if not clique:
            abrir_video(d, vid)
        logado = estado_login_conferido(d, timeout=20)       # vídeo já aberto: menos espera
        if logado is False:
            raise SemLogin()                    # a página pediu login: os cookies morreram
        if logado is None:
            raise LoginIncerto()                # página lenta: não marca a conta
        tempos["abrir_video"] = time.time() - t0
        if clique and home_e_barra:
            t0 = time.time()
            home_lida, home_lida_em = self._ler_home_em_aba(vid)
            ids_home = [c for c in home_lida if c != vid]
            tempos["ler_home"] = time.time() - t0
            if not ids_home:
                log(f"{self.perfil}: home sem vídeos neste round; candidatos da barra.")

        meta = metadados([vid])[vid] or [None] * 11
        progresso = (f"direção {w['dyn']['direcao']}, seguidos {w['dyn'].get('seguidos', 0)} "
                     f"(feita em {dinamico.RODADAS_FEITA})" if "dyn" in w else
                     f"interesse {w['clusters']['interesse']}, "
                     f"seguidos {w['clusters'].get('seguidos_no_cluster', 0)} no cluster / "
                     f"{w['clusters'].get('seguidos_fora_do_cluster', 0)} fora (para em {RODADAS_PRESO})"
                     if "clusters" in w else
                     (f"cluster {w['hier']['interesse']}, lote {w['hier']['lote']}: "
                      f"faltam {len(w['hier']['fila'])} vídeo(s)") if "hier" in w else
                     f"{w.get('assistido_total_seg', 0) / 3600:.1f}/{META_ASSISTIDO_SECS / 3600:.0f} h")
        tela(f"{self.perfil} [dia {w['dia']} · crit {w['criterio']} · round {passo} · {progresso}] "
             f"assistindo: {(meta[0] or vid)[:70]}")
        estado = d.execute_script(_ESTADO_PLAYER_JS) or {}
        # Sem a duração da API (quota acabou: só oEmbed), lê do player, mas NUNCA durante um
        # anúncio (seria a duração do anúncio: 15, 30, 60 s); aí _assistir lê depois dele
        dur = duracao_segundos(meta[9]) or (0 if estado.get("ad") else (estado.get("dur") or 0))
        try:
            autoplay = d.execute_script(_PROXIMO_AUTOPLAY_JS, vid)
        except WebDriverException:
            autoplay = None
        human_delay(1.5, 3.0)

        t0 = time.time()
        urls = {}
        n_barra = PROJETOS[PROJETO].get("n_barra", N_BARRA)
        clusters = _modo_clusters() and "clusters" in w
        hier = _modo_hier() and "hier" in w
        dyn = _modo_dinamico() and "dyn" in w
        sem_anonimo = clusters or hier or dyn            # sem a leitura sem login (economiza um navegador)
        for u in clean_recommended(get_recommended_urls(d, n=n_barra)):
            urls.setdefault(_extract_video_id(u), u)
        candidatos = [c for c in urls if c != vid][:n_barra]
        tempos["ler_barra"] = time.time() - t0
        origem = "barra"
        origem_de = {c: "barra" for c in candidatos}     # de onde veio cada candidato
        pos_barra = {c: i for i, c in enumerate(candidatos)}   # posição (0 = 1ª) na barra / na home
        pos_home: Dict[str, int] = {}
        if ids_home and home_e_barra:
            home = [c for c in ids_home if c != vid][:n_barra]
            pos_home = {c: i for i, c in enumerate(home)}
            for c in home:
                origem_de[c] = "barra+home" if c in origem_de else "home"
                urls.setdefault(c, f"https://www.youtube.com/watch?v={c}")
            candidatos = list(dict.fromkeys(candidatos + home))
            origem = "barra+home"
            log(f"{self.perfil}: round {passo}: {sum(1 for c in candidatos if origem_de[c] != 'home')} "
                f"da barra + {sum(1 for c in candidatos if origem_de[c] == 'home')} só da home.")
        elif ids_home:
            candidatos, origem = ids_home, "home"
            origem_de = {c: "home" for c in candidatos}
            pos_barra, pos_home = {}, {c: i for i, c in enumerate(candidatos)}
            urls = {c: f"https://www.youtube.com/watch?v={c}" for c in candidatos}
            tela(f"  {self.perfil}: round {passo}: candidatos da HOME ({len(candidatos)} vídeos).")
        self._origem_de = origem_de
        self._candidatos_round = list(candidatos)        # dynamic: o replay procura entre todos
        # O mesmo vídeo SEM login (navegador anônimo, passa na frente dos candidatos);
        # no projeto clusters, não (economiza um navegador)
        if not sem_anonimo:
            self.prefetcher.request_anonimo(vid, N_BARRA)
        t0 = time.time()
        metas = metadados(candidatos)
        pt = {c: em_portugues(metas.get(c)) for c in candidatos}
        tempos["metadados_idioma"] = time.time() - t0
        t0 = time.time()
        self._tipos = tipos_videos(candidatos, metas, urls)     # só vídeos comuns concorrem
        tempos["tipos_videos"] = time.time() - t0
        # Considerados: os N_CONSIDERADOS primeiros da barra ainda não assistidos
        # NESTA caminhada (sem ciclos); no projeto temas, escolhidos pelo vetor do
        # título de todos os elegíveis. Todos são pedidos de uma vez
        self._criterio = w["criterio"]
        self._vistos = videos_assistidos(w, self.perfil) | {vid}
        elegiveis = [c for c in candidatos if (pt[c] or not FILTRAR_PORTUGUES)
                     and self._tipos[c] == "video" and c not in self._vistos]
        self._lista = elegiveis[:N_CONSIDERADOS]
        if DETALHADO:
            self._detalhar_candidatos(passo, candidatos, metas, pt, origem_de, elegiveis)
        self._motivos, self._vet_titulo = {}, {}
        if (PROJETOS[PROJETO].get("selecao_por_titulo") and w["criterio"] in ESPEC_REDE
                and _do_projeto(w["criterio"])):                        # caminhadas antigas: não
            t0 = time.time()
            self._considerar_por_titulo(elegiveis, metas, ESPEC_REDE[w["criterio"]][1], w, meta[0])
            tempos["vetores_titulos"] = time.time() - t0
        self._metas = metas
        self._w, self._vid, self._voter, self._rede = w, vid, None, None
        self._calculo = None                     # cálculo da rede em segundo plano (critérios de rede)
        self._cl, self._cl_csv, self._cl_thread = None, {}, None
        if clusters:
            t0 = time.time()
            self._preparar_clusters(w, vid, elegiveis, metas)     # candidatos + coleta em 2º plano
            tempos["embeddings_titulos"] = time.time() - t0
        if hier:
            self._preparar_hier(w, vid, elegiveis, metas, passo)   # coleta + árvore em 2º plano
        if dyn:
            self._preparar_dinamico(w, vid, elegiveis)              # coleta + grafo compartilhado
        pedidos = [] if sem_anonimo else [(c, metas[c]) for c in self._lista]
        # Critério "voter": o vídeo assistido também precisa de quadro moral e
        # comentários (a semente, ou um vídeo escolhido sem quadro)
        self._extra = []
        if w["criterio"] in CRITERIOS_VOTANTE and vid not in historico_voter(w, self.perfil):
            self._extra = [vid]
            pedidos.append((vid, meta))
        self.prefetcher.request(pedidos)

        inicio = time.time()
        visto = self._assistir(w, passo, vid, dur)
        real = time.time() - inicio
        if DETALHADO:
            m = meta or []
            log(f"{self.perfil}: round {passo}: ASSISTIU {vid} \"{(m[0] if m else '?')}\" "
                f"(canal {m[6] if len(m) > 6 else '?'}): {_seg(visto['assistido'])} de vídeo de "
                f"{_seg(visto['alvo'])} pedidos (duração {_seg(dur)}), {real / 60:.1f} min reais; "
                f"anúncios {visto['em_anuncio'] / 60:.1f} min; {visto['screenshots']} screenshots; "
                f"{visto['comentarios']} comentários + {visto['respostas']} respostas visíveis na página")
        if visto["alvo"] and visto["assistido"] < 0.8 * visto["alvo"]:
            tela(f"!!! {self.perfil}: round {passo}: só {_seg(visto['assistido'])} de "
                 f"{_seg(visto['alvo'])} de {vid} foram assistidos ({real / 60:.1f} min reais): "
                 f"{visto['em_anuncio'] / 60:.1f} min em anúncios): o player travou ou não tocou; "
                 f"o round conta como visto.")
        tempos["assistir"] = real
        tempos["assistir_ate_fim_do_video"] = visto["ate_fim_do_video"]
        tempos["assistir_depois_do_video"] = visto["depois_do_video"]
        if visto["velocidade"] is not None:
            tempos["velocidade_media_x"] = visto["velocidade"]      # não é segundos: 2.0 = 2x
            if visto["velocidade"] < 0.8 * VELOCIDADE:
                tela(f"!!! {self.perfil}: o vídeo tocou a {visto['velocidade']:.2f}x em média "
                     f"(deveria ser {VELOCIDADE:g}x); o player estava em {VELOCIDADE:g}x em "
                     f"{(visto['checagens_a_2x'] or 0):.0%} das checagens.")
        if PARAR.is_set():
            return                                   # round não conta; retoma neste vídeo

        proximo, escolha, avaliados = self._escolher(candidatos)
        res = self.prefetcher.resultados
        t0 = time.time()
        sem_login = None if sem_anonimo else self.prefetcher.wait_anonimo(vid, timeout=120)
        tempos["esperar_sem_login"] = time.time() - t0
        if sem_login is None and not sem_anonimo:
            tela(f"!!! {self.perfil}: recomendados sem login de {vid} não foram lidos neste round.")
        total = w.get("assistido_total_seg", 0.0) + visto["assistido"]
        t0 = time.time()
        ts = agora()
        anexar_csv(arquivo_caminhada("caminhada", w, self.perfil), CAMPOS_CAMINHADA, [{
            "passo": passo, "timestamp": ts, "video_id": vid, **campos_meta(meta),
            **proporcoes_engajamento(meta), "duracao": dur or None,
            "prob_eleicao": (w.get("nota_next") or {}).get("prob_eleicao"),
            "nota_criterio": (w.get("nota_next") or {}).get("nota"),
            "assistido_video_seg": round(visto["assistido"]), "assistido_acumulado_seg": round(total),
            "recomendados_sem_login": len(sem_login) if sem_login is not None else None,
            "assistido_real_seg": round(real),
            "assistido_alvo_seg": round(visto["alvo"] or 0), "ads": visto["ads"],
            "comentarios_coletados": visto["comentarios"], "respostas_coletadas": visto["respostas"],
            "screenshots": visto["screenshots"], "next_video": proximo,
            "proximo_autoplay": autoplay, "candidatos_avaliados": avaliados,
            # "_home": o próximo saiu da home (vale também nos CSVs antigos, sem "origem")
            "escolha": f"{escolha}_home" if origem_de.get(proximo, origem) == "home" else escolha,
            "origem": origem, "aberto_por": aberto_por,
            **(self._voter or {}), **(self._cl_csv or {})}])
        linhas = []
        for pos, c in enumerate(candidatos):
            r = res.get(c) if c in self._lista else None
            linhas.append({"passo": passo, "timestamp": ts, "posicao": pos, "video_id": c,
                           **campos_meta(metas.get(c)),
                           **proporcoes_engajamento(metas.get(c)), "tipo": self._tipos[c],
                           "portugues": pt[c],
                           "considerado": c in self._lista,
                           "avaliado": bool(r) and "erro" not in r,
                           "status": self._status(c, pt, r),
                           "tem_transcricao": r["tem_transcricao"] if r else None,
                           "fonte_transcricao": r.get("fonte_transcricao") if r else None,
                           "prob_eleicao": r["prob_eleicao"] if r else None,
                           "nota_criterio": r["nota"] if r else None,
                           **{k: (r or {}).get(k)
                              for k in CAMPOS_MORAL + CAMPOS_ODIO
                              + ["vetor", "spin", "comentaristas", "cluster"]},
                           "vetor_titulo": ([round(x, 4) for x in self._vet_titulo[c]]
                                            if c in self._vet_titulo else None),
                           "motivo_considerado": (f"home:{self._motivos[c]}" if origem_de.get(c) == "home"
                                                  and c in self._motivos
                                                  and not self._motivos[c].startswith("home")
                                                  else self._motivos.get(c)),
                           "origem": origem_de.get(c, origem),
                           "posicao_barra": pos_barra.get(c), "posicao_home": pos_home.get(c)})
        if self._cl:                                     # projeto clusters: o grupo de cada um
            for linha in linhas:
                linha["cluster"] = self._cl["grupo_de"].get(linha["video_id"], -1)
        anexar_csv(arquivo_caminhada("recomendacoes", w, self.perfil), CAMPOS_RECOMENDACOES, linhas)
        if self._rede:
            self._salvar_rede(w, passo, ts, proximo)
        anexar_csv(arquivo_caminhada("recomendacoes_sem_login", w, self.perfil), CAMPOS_SEM_LOGIN,
                   [{"passo": passo, "timestamp": ts, "video_assistido": vid, "posicao": i,
                     "video_id": c} for i, c in enumerate(sem_login or [])])
        anexar_csv(TRACKER_CSV, CAMPOS_TRACKER, [{"dia": w["dia"], "criterio": w["criterio"],
                                                  "perfil": self.perfil, "passo": passo,
                                                  "timestamp": ts, "video_id": vid}])
        tempos["salvar_csv"] = time.time() - t0
        a_cada_home = PROJETOS[PROJETO].get("foto_home_a_cada", FOTO_HOME_A_CADA)
        foto_home = passo % a_cada_home == 0
        if foto_home and home_lida:
            # a home já foi lida neste round (candidatos da home): ela mesma vira a foto, sem abrir
            # a home de novo (menos acessos ao YouTube; é a home de antes deste vídeo)
            metas_h = metadados(home_lida)
            anexar_csv(arquivo_caminhada("homePage", w, self.perfil), CAMPOS_FOTO,
                       [{"passo": passo, "timestamp": home_lida_em, "posicao": i, "video_id": v,
                         **campos_meta(metas_h.get(v))} for i, v in enumerate(home_lida)])
            foto_home = False
        paginas = ((["homePage"] if foto_home else [])
                   + (["SearchWord"] if passo % FOTO_BUSCA_A_CADA == 0 else []))
        if paginas:
            t0 = time.time()
            if clique:                                  # numa aba à parte: a barra e a home ficam
                self._fotografar_em_aba(w, passo, paginas)
            else:
                self._fotografar(w, passo, paginas)
            tempos["fotografar"] = time.time() - t0

        registrar_tempos(w, self.perfil, passo, tempos, vid)
        for c in self._lista:                            # tempos de cada considerado
            pt_c = dict(getattr(self.prefetcher, "tempos", {}).get(c, {}))
            pt_c.update((res.get(c) or {}).get("tempos", {}))
            if pt_c:
                registrar_tempos(w, self.perfil, passo, {f"cand_{k}": v for k, v in pt_c.items()}, c)

        if clusters:
            self._aplicar_clusters(w, vid)              # depois dos CSVs: troca de arquivo vale já
        if dyn:
            self._aplicar_dinamico(w, vid)              # troca de direção / fim
        if hier:
            self._aplicar_hier(w, vid)
            if w["hier"]["fila"]:
                proximo = w["hier"]["fila"][0]          # o próximo é sempre o do lote
        w.update(rounds_feitos=passo, next_video=proximo, nota_next=res.get(proximo),
                 assistido_total_seg=total)
        if clique:          # o próximo round abre `proximo` clicando onde ele apareceu
            self._clique_pendente = {"vid": proximo, "origem": origem_de.get(proximo),
                                     "driver": id(d), "caminhada": (w["dia"], w["criterio"], passo)}
        if self._voter:
            w["opiniao"] = self._voter["opiniao_usuario"]
        prox_tit = (self._metas.get(proximo) or [proximo])[0] or proximo
        nota = (res.get(proximo) or {}).get("nota")
        tela(f"  {self.perfil}: próximo -> {prox_tit[:60]} "
             f"({escolha}{f', nota {nota:.4g}' if nota is not None else ''})")

    def _status(self, c: str, pt: Dict, r: Optional[Dict]) -> str:
        """Por que o recomendado tem (ou não tem) nota."""
        if FILTRAR_PORTUGUES and not pt[c]:
            return "nao_portugues"
        if self._tipos.get(c, "video") != "video":
            return "nao_e_video: " + self._tipos[c]
        if c in self._vistos:
            return "ja_assistido"
        if c not in self._lista:
            return "nao_considerado"
        if r is None:
            return "nao_terminou"
        if "erro" in r:
            return "erro: " + r["erro"]
        if not r["tem_transcricao"]:
            return "sem_transcricao: " + r.get("motivo_sem_transcricao", "?")
        if not r["passou"]:
            return "nao_e_eleicao"
        return "passou" if r.get("nota") is not None else "sem_nota"

    def _votante(self, res: Dict) -> None:
        """
        Critérios de rede (ESPEC_REDE, votante.py): rede de TODOS os vídeos com
        vetor da caminhada até agora + os deste round, ligados por comentaristas
        em comum; modelo do votante ou de Axelrod, que dá o spin de cada vídeo;
        a opinião do usuário vira CONVICCAO * a dele + (1 - CONVICCAO) * spin do
        vídeo assistido (começa em OPINIAO_INICIAL ou, "semente", no spin da
        semente). Modo "perto": a nota de cada candidato é a distância
        (euclidiana) do spin dele até a opinião (menor = escolhido). Modo
        "cluster": a escolha vem dos grupos da rede (votante.escolher_por_grupo,
        em self._grupo); a nota é a distância até o v_a do grupo vencedor.
        Guarda em self._voter o que vai para o CSV da caminhada e em self._rede
        o retrato da rede neste round (para o Gephi).
        """
        w, vid = self._w, self._vid
        modo, tema, modelo, inicio = ESPEC_REDE[self._criterio]
        vetores = historico_voter(w, self.perfil)
        for c in self._lista + self._extra:
            if (res.get(c) or {}).get("vetor"):
                vetores[c] = res[c]["vetor"]
        pesos = votante.rede({v: _comentaristas(v) for v in vetores})
        passo = w["rounds_feitos"] + 1
        estat = {}
        if modelo == "axelrod":
            r = votante.axelrod(vetores, pesos, semente=passo, tempo_max=TEMPO_MAX_AXELROD_SECS)
            spins = r["spins"]
            estat = {"axelrod_congelou": r["congelou"], "axelrod_varreduras": round(r["varreduras"], 1),
                     "axelrod_culturas": round(r["culturas"], 1), "axelrod_rodadas": r["rodadas"]}
        else:
            spins = votante.modelo_do_votante(vetores, pesos, semente=passo)
        anterior = w.get("opiniao")
        if anterior is None:
            anterior = spins.get(vid) if inicio == "semente" else OPINIAO_INICIAL
        opiniao = votante.atualizar_opiniao(anterior or OPINIAO_INICIAL, spins.get(vid), CONVICCAO)
        validos = [c for c in self._lista if c in spins and (res.get(c) or {}).get("passou")]
        self._grupo = None
        grupos = votante.agrupar(pesos) if (modo == "cluster" or modelo == "axelrod") else []
        if modo == "cluster":
            # Grupos da rede; a nota de cada candidato é a distância até o v_a do vencedor
            if (PROJETOS[PROJETO].get("cluster_por_titulo")
                    and self._criterio in PROJETOS[PROJETO]["criterios"]):
                # grupo de maior intensidade da média; nele, o de maior título
                self._grupo = votante.escolher_por_grupo_titulo(spins, grupos, validos,
                                                                getattr(self, "_vet_titulo", {}))
            else:
                self._grupo = votante.escolher_por_grupo(spins, grupos, validos)
            alvo = self._grupo["v_a"] if self._grupo else None
        else:
            alvo = opiniao
        grupo_de = {v: i for i, g in enumerate(grupos) for v in g}
        for c in validos:
            res[c]["spin"] = [round(x, 4) for x in spins[c]]
            if alvo is not None:
                res[c]["nota"] = votante.distancia(spins[c], alvo)
            if grupos:
                res[c]["cluster"] = grupo_de.get(c, -1)
        notas = [res[c]["nota"] for c in validos if res[c].get("nota") is not None]
        g = self._grupo
        self._voter = {"vetor": vetores.get(vid),
                       "spin_assistido": [round(x, 4) for x in spins[vid]] if vid in spins else None,
                       "opiniao_usuario": [round(x, 4) for x in opiniao],
                       "distancia_escolhido": (g["distancias"][g["escolhido"]] if g
                                               else min(notas) if notas else None),
                       "rede_videos": len(vetores), "rede_arestas": len(pesos), **estat}
        if tema == "moral":
            self._voter["moral_video"] = vetores.get(vid)
        if g:
            self._voter.update(cluster_va=[round(x, 4) for x in g["v_a"]],
                               cluster_tamanho=g["tamanho"], n_clusters=g["n_grupos"],
                               escolhido_no_cluster=g["membro"])
        # Retrato da rede neste round (salvo pelo _round, já com o escolhido)
        self._rede = {"vetores": vetores, "spins": spins, "pesos": pesos, "grupo_de": grupo_de,
                      "opiniao": opiniao}
        log(f"{self.perfil}: rede ({modelo}, {tema}) com {len(vetores)} vídeos e {len(pesos)} "
            f"arestas; opinião {self._voter['opiniao_usuario']} {estat}")

    def _considerar_por_titulo(self, elegiveis: List[str], metas: Dict, tema: str,
                               w: Optional[Dict] = None, titulo_assistido: Optional[str] = None) -> None:
        """
        O vetor `tema` do TÍTULO de cada vídeo elegível da barra e, por ele, os
        considerados do round. Projeto temas: N_CONSIDERADOS (votante.
        escolher_considerados: o 1º da barra, os 2 de maior vetor e os 2 de
        maior máximo). selecao_por_titulo "top" (feminismo): os
        N_CONSIDERADOS_TITULO de maior intensidade do título, ou, no modo
        "perto", os de título mais perto da opinião do usuário (no 1º round,
        sem opinião ainda: do título do vídeo assistido, a semente). Se der
        erro, ficam os primeiros da barra (como nos outros projetos).
        """
        try:
            with memoria.reservar("avaliar"):
                for c in elegiveis:
                    titulo = (metas.get(c) or [None])[0]
                    if titulo:
                        v = caracteristicas.vetor(tema, [titulo])
                        if v:
                            self._vet_titulo[c] = v
        except Exception as e:
            log(f"{self.perfil}: vetores dos títulos falharam ({type(e).__name__}: {e}); "
                f"ficam os primeiros da barra.")
            return
        if PROJETOS[PROJETO].get("selecao_por_titulo") == "top":
            alvo = None
            if ESPEC_REDE[self._criterio][0] == "perto":
                alvo = (w or {}).get("opiniao")
                if alvo is None and titulo_assistido:
                    try:
                        with memoria.reservar("avaliar"):
                            alvo = caracteristicas.vetor(tema, [titulo_assistido])
                    except Exception as e:
                        log(f"{self.perfil}: vetor do título assistido falhou ({e}).")
            escolha = votante.escolher_top_titulo(elegiveis, self._vet_titulo,
                                                  N_CONSIDERADOS_TITULO, alvo)
        else:
            escolha = votante.escolher_considerados(elegiveis, self._vet_titulo, N_CONSIDERADOS)
        self._lista = [v for v, _ in escolha]
        self._motivos = dict(escolha)
        log(f"{self.perfil}: considerados pelos títulos ({tema}): {escolha}")

    def _preparar_clusters(self, w: Dict, vid: str, elegiveis: List[str], metas: Dict) -> None:
        """
        Projeto clusters: TODOS os elegíveis (barra ou home) são candidatos. Os
        comentários deles, a rede nova e os grupos são calculados em segundo plano
        (_calcular_clusters), enquanto o vídeo toca.
        """
        self._lista = list(elegiveis)
        origem_de = getattr(self, "_origem_de", {})
        self._motivos = {c: "home" if origem_de.get(c) == "home" else "a_seguir" for c in self._lista}
        log(f"{self.perfil}: interesse {w['clusters']['interesse']}; {len(self._lista)} candidatos")
        self._cl_thread = threading.Thread(target=self._calcular_clusters, args=(w, vid),
                                           name=f"{self.name}-clusters", daemon=True)
        self._cl_thread.start()

    def _calcular_clusters(self, w: Dict, vid: str) -> None:
        """
        Em segundo plano: os comentários de todos os candidatos (até PRAZO_ROUND_SECS,
        coletor_rapido), a rede da caminhada (a inicial + tudo o que ela já viu e
        considerou + os candidatos; ligação = cosseno) e os grupos (Louvain) de novo,
        reconhecidos pelas âncoras. Um candidato é do grupo em que a clusterização o
        pôs. Troca de interesse, os grupos novos que viram caminhadas e o próximo
        vídeo, tudo pelo público (interesse.*_publico).
        """
        try:
            cl = w["clusters"]
            t0 = time.time()
            coletados = coletor_rapido.coletar(
                self._lista, PRAZO_ROUND_SECS, nome=self.perfil, aviso=log,
                tamanhos={c: (self._metas.get(c) or [None] * 5)[4] for c in self._lista}
            ) if self._lista else {}
            segundos = time.time() - t0
            rede = list(dict.fromkeys(cl["base"] + cl["videos"] + self._lista + [vid]))
            pesos = votante.rede_cosseno({v: _comentaristas(v) for v in rede})
            grupos = votante.agrupar(pesos)
            depois = interesse.atualizar({int(k): a for k, a in cl["registro"].items()}, grupos, pesos)
            viz = interesse.vizinhos(pesos)
            novo = interesse.trocar_interesse_publico(len(cl["ativos"]), depois, viz)
            alvo = novo or cl["interesse"]
            proximo, motivo = interesse.proximo_video_publico(
                [c for c in self._lista if c not in self._vistos], depois["grupos"], viz, alvo)
            grupo_de = {v: k for k, g in depois["grupos"].items() for v in g}
            # os outros grupos novos (grandes o bastante) viram caminhadas novas
            ramos = [k for k in depois["novos"] if k != novo and len(depois["grupos"][k]) >= MIN_GRUPO_RAMO]
            titulos = dict(cl["titulos"])
            faltam = [a for a in depois["registro"].values() if a not in titulos]
            if faltam:
                metas = metadados(faltam)
                for a in faltam:
                    titulos[a] = (self._metas.get(a) or metas.get(a) or [a])[0] or a
            numeros = sorted(depois["grupos"])
            # as sequências: rounds seguidos em que o próximo vídeo veio (ou não) do cluster de
            # interesse; trocar de cluster recomeça as duas
            dentro = motivo == "no_cluster_de_interesse"
            d0, f0 = (0, 0) if novo else (cl.get("seguidos_no_cluster", 0), cl.get("seguidos_fora_do_cluster", 0))
            seguidos = (d0 + 1, 0) if dentro else (0, f0 + 1)
            self._cl = {"proximo": proximo, "motivo": motivo, "novo": novo, "grupo_de": grupo_de,
                        "seguidos": seguidos,
                        "registro": depois["registro"], "ativos": numeros, "ramos": ramos, "rede": rede,
                        "titulos": {a: titulos[a] for a in depois["registro"].values()}}
            self._cl_csv = {"interesse": cl["interesse"], "proximo_cluster": grupo_de.get(proximo, -1),
                            "n_clusters_rede": len(numeros), "videos_rede": len(rede),
                            "arestas_rede": len(pesos), "clusters_novos": depois["novos"] or None,
                            "trocou_interesse_para": novo, "ramos_novos": ramos or None,
                            "seguidos_no_cluster": seguidos[0], "seguidos_fora_do_cluster": seguidos[1],
                            "comentarios_round": sum(n or 0 for n in coletados.values()),
                            "segundos_comentarios": round(segundos)}
            log(f"{self.perfil}: rede {len(rede)} vídeos, {len(pesos)} arestas, {len(numeros)} "
                f"clusters (novos: {depois['novos']}, âncoras intactas: {depois['intactos']}); "
                f"próximo {proximo} ({motivo}, cluster {grupo_de.get(proximo, -1)})"
                + (f"; INTERESSE {cl['interesse']} -> {novo}" if novo else "")
                + (f"; caminhadas novas: {ramos}" if ramos else ""))
        except Exception as e:
            log(f"{self.perfil}: cálculo dos clusters falhou ({type(e).__name__}: {e}); "
                f"escolhe o primeiro considerado.")
            self._cl = None

    def _aplicar_clusters(self, w: Dict, vid: str) -> None:
        """Depois de gravar o round: a rede cresce, os grupos/âncoras e, se trocou, o interesse."""
        cl = w["clusters"]
        cl["videos"] = list(dict.fromkeys(cl["videos"] + self._lista + [vid]))
        cl["assistidos"] = list(dict.fromkeys(cl["assistidos"] + [vid]))
        if not self._cl:
            return                                   # o cálculo falhou: as sequências não andam
        cl["seguidos_no_cluster"], cl["seguidos_fora_do_cluster"] = self._cl["seguidos"]
        cl.pop("rounds_mesmo_interesse", None)       # (a regra antiga)
        cl["registro"] = {str(k): a for k, a in self._cl["registro"].items()}
        cl["ativos"] = [str(k) for k in self._cl["ativos"]]
        cl["titulos"].update(self._cl["titulos"])
        for k in self._cl.get("ramos") or []:          # os grupos novos que esta caminhada não segue
            registrar_ramo_cluster(w["dia"], f"{w['criterio']}.{k}", {
                "registro": dict(cl["registro"]), "ativos": list(cl["ativos"]), "interesse": k,
                "titulos": dict(cl["titulos"]), "videos": [v for v in self._cl["rede"] if v not in cl["base"]],
                "comeco": self._cl["registro"][k]})
        if self._cl["novo"]:
            tela(f"  {self.perfil}: cluster de interesse {cl['interesse']} -> {self._cl['novo']} "
                 f"(novo cluster); a caminhada continua em outro arquivo.")
            cl["interesse"] = self._cl["novo"]
            w.setdefault("trilha", []).append(self._cl["novo"])

    def _preparar_dinamico(self, w: Dict, vid: str, elegiveis: List[str]) -> None:
        """Projeto dynamic: todos os elegíveis (barra e home) são candidatos; comentários,
        grafo compartilhado, eventos e o próximo vídeo em segundo plano (_calcular_dinamico)."""
        self._lista = list(elegiveis)
        origem_de = getattr(self, "_origem_de", {})
        self._motivos = {c: "home" if origem_de.get(c) == "home" else "a_seguir" for c in self._lista}
        self._dyn = None
        self._decidir = threading.Event()        # o vídeo acabou: hora de reagrupar e escolher
        self._cl_thread = threading.Thread(target=self._calcular_dinamico, args=(w, vid),
                                           name=f"{self.name}-dinamico", daemon=True)
        self._cl_thread.start()

    def _calcular_dinamico(self, w: Dict, vid: str) -> None:
        """
        Em segundo plano: os comentários de todos os candidatos (até PRAZO_ROUND_SECS); o round
        entra na fila do reagrupamento (dinamico.registrar). Depois ESPERA a hora de escolher
        (o vídeo acabou: self._decidir) e só então, com o estado travado, reagrupa uma vez
        com TODOS os rounds que terminaram até agora, desta e das outras caminhadas
        (dinamico.processar; se outra caminhada já reagrupou com o round desta e nada novo
        chegou, não reagrupa de novo). Depois: o próximo vídeo (decidir_replay / proximo) e os
        critérios das direções criadas/fechadas.
        """
        try:
            t0 = time.time()
            # o assistido também (aberto pela URL no replay, ele não foi candidato antes: sem
            # isto, entraria no grafo sem os K comentários mais novos)
            para_coletar = list(dict.fromkeys(self._lista + [vid]))
            coletados = coletor_rapido.coletar(
                para_coletar, PRAZO_ROUND_SECS, nome=self.perfil, aviso=log,
                tamanhos={c: (self._metas.get(c) or [None] * 5)[4] for c in para_coletar})
            segundos = time.time() - t0
            d, direcao = w["dia"], w["dyn"]["direcao"]
            caminho = list(w["dyn"].get("caminho") or []) + [vid]         # a raiz primeiro
            with estado_travado() as est:
                dinamico.registrar(est["dias"][str(d)]["dinamico"], self._lista, self.perfil, direcao, vid,
                                   caminho=caminho, conta=self.perfil)
            # a hora de escolher: os rounds que terminarem até lá entram JUNTOS no reagrupamento
            espera_max = time.time() + ASSISTIR_MAX_VIDEO_SECS / VELOCIDADE + LIMITE_ROUND_FOLGA_SECS
            while not self._decidir.wait(5):
                if PARAR.is_set() or time.time() > espera_max:
                    break
            if PARAR.is_set():
                return                                 # o round fica na fila (outra conta processa)
            with estado_travado() as est:
                dia = est["dias"][str(d)]
                estado = dia["dinamico"]
                rede = dinamico.rede_do_estado((PASTA, d), estado, _comentaristas)
                r = dinamico.processar(estado, rede, _comentaristas)
                if r is None:                          # outra caminhada já reagrupou com este round
                    r = {"eventos": {}, "comunidades": {}, "dissolvidos": [], "criadas": [], "fechadas": [],
                         "info": {"rodada": estado["rodada"], "gamma": dinamico.GAMMA, "lote": 0,
                                  "videos_grafo": len(rede.ordem),
                                  "clusters": len(set(estado["particao"].values()))}}
                meu = dinamico.resultado_da_conta(estado, self.perfil, tirar=True) or {}
                r["direcao"], r["fim"] = meu.get("direcao"), meu.get("fim", "sem_resultado")
                prox, motivo = None, r["fim"]
                plano = json.loads(json.dumps(w["dyn"].get("replay") or {}))
                if r["direcao"] and plano.get("fase"):          # começo: refazendo o caminho
                    prox, motivo, desistir = dinamico.decidir_replay(
                        estado, rede, r["direcao"], plano, list(getattr(self, "_candidatos_round", [])),
                        self._vistos | {vid})
                    if desistir:
                        dinamico.fechar(estado, r["direcao"], "sem_saida",
                                        f"refazendo o caminho, nenhum recomendado no cluster ({motivo})")
                        r["fechadas"].append(r["direcao"])
                        r["fim"] = "sem_saida"
                elif r["direcao"]:
                    prox, motivo = dinamico.proximo(estado, rede, r["direcao"], self._lista,
                                                    self._vistos | {vid})
                    if prox is None:
                        dinamico.fechar(estado, r["direcao"], "sem_saida", "nenhum vídeo do cluster por ver")
                        r["fechadas"].append(r["direcao"])
                        r["fim"] = "sem_saida"
                _sincronizar_criterios(dia, r, self.perfil)
                rot = estado["rotulos"]
                grupo_de = {v: rot.get(str(k), f"c{k}") for v, k in estado["particao"].items()}
                abertas = sum(1 for x in estado["direcoes"].values() if x["status"] == "aberta")
                snap = self._instantaneo_dinamico(estado, r) if DETALHADO else None
                seguidos = (estado["direcoes"].get(r["direcao"]) or {}).get("seguidos", 0) if r["direcao"] else 0
            ev = r["eventos"]
            cont = Counter(e["tipo"] for e in ev.values())
            cont_com = Counter(c["evento"] for c in r.get("comunidades", {}).values())
            info = r["info"]
            self._dyn = {"r": r, "proximo": prox, "motivo": motivo, "seguidos": seguidos, "replay": plano}
            self._cl = {"proximo": prox, "motivo": motivo or "dinamico", "grupo_de": grupo_de}
            self._cl_csv = {"direcao": direcao, "motivo_dinamico": motivo, "proximo_cluster": grupo_de.get(prox),
                            "gamma": info.get("gamma"), "clusters_rede": info.get("clusters"),
                            "videos_rede_dinamica": info.get("videos_grafo"),
                            "eventos_round": "; ".join(f"{t} {n}" for t, n in cont.most_common()) or None,
                            "direcoes_abertas": abertas, "seguidos_direcao": seguidos,
                            "refeito_do_zero": info.get("refeito"), "ari_quente_zero": info.get("ari_quente_zero"),
                            "ari_round_anterior": info.get("ari_anterior"),
                            "rodada_dinamica": info.get("rodada"),
                            "comentarios_round": sum(n or 0 for n in coletados.values()),
                            "segundos_comentarios": round(segundos)}
            anexar_csv(os.path.join(PASTA, f"eventos_dynamic_{PREFIXO}_{d}.csv"), CAMPOS_EVENTOS_DINAMICO, [
                {"rodada": info.get("rodada"), "timestamp": agora(), "perfil": self.perfil,
                 "direcao_da_conta": direcao, "cluster_novo": k, "videos": e["n"], "em_comum": e["em_comum"],
                 "tipo": e["tipo"], "fusao": bool(e.get("fusao")), "de": "/".join(map(str, e["de"])),
                 "de_direcoes": "/".join(e.get("de_direcoes", [])), "sim": json.dumps(e["sim"]),
                 "direcao": e.get("direcao")}
                for k, e in sorted(ev.items()) if e["tipo"] != "continue"])
            log(f"{self.perfil}: grafo {info.get('videos_grafo')} vídeos, {info.get('clusters')} clusters, "
                f"CPM γ {info.get('gamma')}; "
                + (f"reagrupado com {info.get('lote')} round(s) ({', '.join(info.get('contas_no_lote', []))}); "
                   if info.get("lote") else "já reagrupado por outra caminhada; ")
                + f"clusters: {dict(cont)}; comunidades: {dict(cont_com)}; "
                f"direção {direcao} -> {r['direcao']}"
                f"{' (fim: ' + str(r['fim']) + ')' if r['fim'] else ''}; próximo {prox} ({motivo})"
                + (f"; direções novas: {r['criadas']}" if r["criadas"] else ""))
            if DETALHADO:
                self._detalhar_dinamico(r, snap, coletados, prox, motivo, grupo_de, direcao)
        except Exception as e:
            tela(f"!!! {self.perfil}: cálculo dinâmico falhou ({type(e).__name__}: {e}); "
                 f"escolhe o primeiro considerado (detalhes no log).")
            log(traceback.format_exc())
            self._dyn, self._cl = None, None

    # -- --detalhado --------------------------------------------------------

    def _detalhar_candidatos(self, passo, candidatos, metas, pt, origem_de, elegiveis) -> None:
        """Os candidatos do round: de onde vieram, de onde vieram os metadados, quem saiu e por quê."""
        orig = Counter(origem_de.get(c, "?") for c in candidatos)
        sem = [c for c in candidatos if not metas.get(c)]
        prov = [c for c in candidatos if c in _provisorios and metas.get(c)]
        log(f"{self.perfil}: round {passo}: {len(candidatos)} candidatos ("
            + ", ".join(f"{o} {n}" for o, n in orig.most_common()) + "); metadados: "
            f"API {len(candidatos) - len(sem) - len(prov)}, só oEmbed (sem quota) {len(prov)}, "
            f"sem dados {len(sem)}")
        titulo = lambda c: ((metas.get(c) or ["?"])[0] or "?")[:60]
        fora_idioma = [c for c in candidatos if FILTRAR_PORTUGUES and not pt[c]]
        if fora_idioma:
            log(f"{self.perfil}:   fora pelo idioma: {len(fora_idioma)} (ex.: "
                + "; ".join(f'"{titulo(c)}"' for c in fora_idioma[:3]) + ")")
        tipos = Counter(self._tipos[c] for c in candidatos if self._tipos[c] != "video")
        if tipos:
            log(f"{self.perfil}:   fora pelo tipo: " + ", ".join(f"{t} {n}" for t, n in tipos.most_common()))
        vistos = sum(1 for c in candidatos if c in self._vistos)
        if vistos:
            log(f"{self.perfil}:   fora por já terem sido assistidos nesta caminhada: {vistos}")
        log(f"{self.perfil}:   elegíveis: {len(elegiveis)}")
        if sem:
            log(f"{self.perfil}:   !!! sem metadados (nem API nem oEmbed): {', '.join(sem[:10])}"
                + (" ..." if len(sem) > 10 else ""))

    def _instantaneo_dinamico(self, estado: Dict, r: Dict) -> Dict:
        """Cópia (dentro da trava) do que o bloco detalhado mostra: as direções ativas e as
        fechadas neste reagrupamento, e quem está explorando cada uma."""
        mostrar = [x for x in estado["direcoes"].values()
                   if x["status"] in dinamico.ATIVAS or x["rotulo"] in r.get("fechadas", [])]
        dirs = []
        for x in sorted(mostrar, key=lambda x: dinamico.chave_rotulo(x["rotulo"])):
            f = dinamico.frequencia(estado, x["rotulo"])
            topo = max(f, key=f.get) if f else None
            dirs.append({"rotulo": x["rotulo"], "status": x["status"], "perfil": x.get("perfil"),
                         "frente": len(x.get("frente") or []), "seguidos": x.get("seguidos", 0),
                         "sem_casar": x.get("sem_casar", 0), "achou": x.get("achou"),
                         "tipo": x.get("tipo"), "motivo": x.get("motivo"),
                         "conta_freq": f"{topo} ({pais_da_conta(topo)}, {f[topo]})" if topo else "-"})
        tam = Counter(estado["particao"].values())
        return {"dirs": dirs, "tamanhos": sorted(tam.values(), reverse=True),
                "no_grafo": len(estado["ordem"]), "pendentes": len(estado.get("pendentes", []))}

    def _detalhar_dinamico(self, r, snap, coletados, prox, motivo, grupo_de, direcao) -> None:
        """O reagrupamento (se foi esta caminhada que o fez) e a decisão desta caminhada."""
        info, P = r["info"], self.perfil
        falhou = [v for v, n in coletados.items() if n is None]
        vazios = [v for v, n in coletados.items() if n == 0]
        log(f"{P}: comentários do round: {len(coletados)} vídeos, "
            f"{sum(n or 0 for n in coletados.values()):,} comentários; falharam {len(falhou)}"
            + (f" ({', '.join(falhou[:8])})" if falhou else "") + f"; sem nenhum comentário {len(vazios)}")
        if info.get("lote"):
            tam = snap["tamanhos"]
            soltos = (info.get("videos_grafo") or 0) - sum(tam)    # a partição só guarda os de TAM_MIN+
            log(f"{P}: === REAGRUPAMENTO {info.get('rodada')} (rounds de {', '.join(info.get('contas_no_lote', []))}) ===")
            log(f"{P}:   grafo: {info.get('antes')} -> {info.get('videos_grafo')} vídeos "
                f"(+{info.get('novos_no_grafo')}); {snap['pendentes']} esperando comentaristas "
                f"(fora do grafo por enquanto)")
            log(f"{P}:   CPM γ {info.get('gamma')}: {info.get('clusters')} clusters; maiores {tam[:8]}; "
                f"{soltos} vídeos fora de cluster (sozinhos ou em grupo < {dinamico.TAM_MIN}); "
                f"clusters com 5+ vídeos: {sum(1 for t in tam if t >= 5)} ({sum(t for t in tam if t >= 5)} vídeos)")
            if "q_quente" in info:
                log(f"{P}:   qualidade: partida quente {info['q_quente']}, do zero {info['q_zero']} -> "
                    f"{'REFEITO do zero' if info.get('refeito') else 'ficou a quente'}; "
                    f"ARI quente x zero {info.get('ari_quente_zero')}; ARI com o reagrupamento anterior "
                    f"{info.get('ari_anterior')}")
            for k, e in sorted(r["eventos"].items(), key=lambda x: -x[1]["n"]):
                if e["tipo"] == "continue":
                    continue
                log(f"{P}:   cluster {k} ({e['n']} vídeos, {e['em_comum']} já estavam): {e['tipo'].upper()}"
                    + (f" de {', '.join(map(str, e['de_direcoes']))} sim {e['sim']}" if e["de_direcoes"] else "")
                    + (f" -> direção {e['direcao']}" if e.get("direcao") else ""))
            for rot, c in sorted(r.get("comunidades", {}).items(), key=lambda x: dinamico.chave_rotulo(x[0])):
                log(f"{P}:   direção {rot}: {c['evento']}" + (f", sim {c['sim']}" if c["sim"] else ""))
            if r["criadas"]:
                log(f"{P}:   direções NOVAS: {', '.join(r['criadas'])}")
            for x in snap["dirs"]:
                if x["rotulo"] in r["fechadas"]:
                    log(f"{P}:   direção {x['rotulo']} FECHADA: {x['status']} ({x['motivo']})")
            log(f"{P}:   direções ativas ({sum(1 for x in snap['dirs'] if x['status'] in dinamico.ATIVAS)}):")
            for x in snap["dirs"]:
                if x["status"] not in dinamico.ATIVAS:
                    continue
                log(f"{P}:     {x['rotulo']:>8} {x['status']:10s} conta {x['perfil'] or '-':8s} "
                    f"frente {x['frente']:>4}  continues {x['seguidos']:>2}/{dinamico.RODADAS_FEITA}  "
                    f"sem casar {x['sem_casar']}/{dinamico.RODADAS_MORTE}  "
                    f"{'achou o cluster' if x['achou'] else 'ainda não achou'}  mais encontrada por {x['conta_freq']}")
        else:
            log(f"{P}: o reagrupamento {info.get('rodada')} já incluiu este round (feito por outra caminhada)")
        mesmo = [c for c in self._lista if prox and grupo_de.get(c) is not None
                 and grupo_de.get(c) == grupo_de.get(prox)]
        tit = ((self._metas.get(prox) or ["?"])[0] or "?")[:70] if prox else ""
        log(f"{P}: DECISÃO: direção {direcao} -> {r['direcao']}"
            + (f" (FIM: {r['fim']})" if r.get("fim") else "")
            + (f"; próximo {prox} \"{tit}\" no cluster {grupo_de.get(prox)} "
               f"({len(mesmo)} candidatos neste cluster)" if prox else "; sem próximo")
            + f"; motivo: {motivo}")

    def _aplicar_dinamico(self, w: Dict, vid: str) -> None:
        """Depois de gravar o round: os assistidos, a troca de direção (dividiu/fundiu: a
        caminhada segue a sucessora, com o critério dela) e o fim."""
        dy = w["dyn"]
        dy["assistidos"] = list(dict.fromkeys(dy.get("assistidos", []) + [vid]))
        dy["caminho"] = list(dy.get("caminho") or []) + [vid]   # da raiz até aqui (vai para as direções novas)
        if not self._dyn:
            return                                       # o cálculo falhou: tenta de novo no próximo
        r = self._dyn["r"]
        if dy.get("replay"):
            antes = dy["replay"].get("fase")
            dy["replay"] = self._dyn.get("replay") or dy["replay"]
            if antes and not dy["replay"].get("fase") and not r["fim"]:
                tela(f"  {self.perfil}: direção {dy['direcao']}: achou o cluster refazendo o caminho "
                     f"({self._dyn.get('motivo')}); segue normal.")
        dy["seguidos"] = self._dyn["seguidos"]
        nova = r["direcao"]
        if r["fim"] or nova is None:
            dy["fim"] = r["fim"] or "sem_direcao"
            tela(f"  {self.perfil}: direção {dy['direcao']} acabou ({dy['fim']}).")
            return
        if nova != dy["direcao"]:
            antigo = w["criterio"]
            crit = f"dynamic_{nova}"
            encerrar_tentativa(w["dia"], antigo, w["rounds_feitos"], "feita")
            with estado_travado() as est:
                crits = est["dias"][str(w["dia"])]["criterios"]
                c = crits.setdefault(crit, {"status": "pendente", "perfil": None, "tentativas": []})
                c.update(status="andamento", perfil=self.perfil)
                c["tentativas"].append({"perfil": self.perfil, "inicio": agora(), "fim": None,
                                        "rounds": 0, "resultado": None})
            if crit not in CRITERIOS:
                CRITERIOS.append(crit)
                _ordenar_criterios()
            with _trava_ativos:
                CRITERIOS_ATIVOS[self.name] = crit
            tela(f"  {self.perfil}: direção {dy['direcao']} -> {nova} "
                 f"(merge: {dy['direcao']} foi absorvida por {nova}); a caminhada continua como {crit}.")
            w["criterio"], dy["direcao"], dy["seguidos"] = crit, nova, self._dyn["seguidos"]
            w.setdefault("trilha_dinamica", []).append(nova)

    def _preparar_hier(self, w: Dict, vid: str, elegiveis: List[str], metas: Dict, passo: int) -> None:
        """
        Projeto hierarquico: os "a seguir" (todos os elegíveis) têm os comentários
        coletados e entram na árvore em segundo plano (_calcular_hier), enquanto o
        vídeo toca. O próximo vídeo NÃO vem deles: é o próximo do lote.
        """
        self._lista = list(elegiveis)
        self._motivos = {c: "a_seguir" for c in self._lista}
        self._cl_thread = threading.Thread(target=self._calcular_hier, args=(w, vid, passo),
                                           name=f"{self.name}-hier", daemon=True)
        self._cl_thread.start()

    def _calcular_hier(self, w: Dict, vid: str, passo: int) -> None:
        """
        Comentários dos "a seguir", cada um posto na árvore como a clusterização o
        poria (COLOCADOR). No último vídeo do lote: o cluster de interesse X (os
        vídeos de antes + os que caíram nele) é dividido de novo; se a divisão vale,
        a caminhada segue X.1 (o maior) com um lote novo e X.2... viram ramos; se
        não, a caminhada acaba.
        """
        try:
            h = w["hier"]
            x = h["interesse"]
            t0 = time.time()
            coletados = coletor_rapido.coletar(
                self._lista, PRAZO_ROUND_SECS, nome=self.perfil, aviso=log,
                tamanhos={c: (self._metas.get(c) or [None] * 5)[4] for c in self._lista}
            ) if self._lista else {}
            segundos = time.time() - t0
            arvore = {k: list(v) for k, v in h["arvore"].items()}
            divisoes = {k: {f: list(m) for f, m in v.items()} for k, v in h["divisoes"].items()}
            caminhos = {}
            for c in self._lista:
                caminhos[c] = COLOCADOR.colocar(w["dia"], divisoes, c)
                hierarquia.incluir(arvore, c, caminhos[c])
            novos_x = [c for c in self._lista if hierarquia.pertence(caminhos[c], x)]
            fila = list(h["fila"][1:])                 # o lote sem o vídeo de agora
            r, novo, ramos, fim, motivo = None, None, [], False, None
            assistidos = h["assistidos"] + [vid]
            dec = None
            if not fila:                               # fim do lote: folha, dividir ou outro lote
                dec = decidir_cluster(w["dia"], w["criterio"], x, arvore, divisoes, assistidos,
                                      h.get("lotes_sem_divisao", 0), h["lote"], self.perfil)
                r, novo, ramos, fila, fim, motivo = (dec["r"], dec["novo"], dec["ramos"], dec["fila"],
                                                     dec["fim"], dec["motivo"])
            proximo = fila[0] if fila else vid
            self._cl = {"proximo": proximo, "motivo": "fim_da_caminhada" if fim else "lote_sorteado",
                        "grupo_de": caminhos, "arvore": arvore, "divisoes": divisoes, "novo": novo,
                        "ramos": ramos, "fila": fila, "fim": fim, "extras": [], "decisao": dec}
            self._cl_csv = {"interesse": x, "lote": h["lote"],
                            "no_lote": len(h["assistidos"]) - h.get("inicio_lote", 0) + 1,
                            "membros_interesse": len(arvore.get(x, [])),
                            "novos_no_interesse": len(novos_x),
                            "sem_lugar_round": sum(1 for c in self._lista if caminhos[c] is None),
                            **((dec or {}).get("medidas") or {}),
                            "lotes_sem_divisao": dec["lotes_sem_divisao"] if dec else None,
                            "silhueta": round(r["silhueta"], 4) if r else None,
                            "p_permutacao": round(r["p"], 4) if r and r.get("p") is not None else None,
                            "silhueta_nula_95": (round(r["nula_95"], 4)
                                                 if r and r.get("nula_95") is not None else None),
                            "lados": [len(g) for g in r["grupos"]] if r else None, "motivo_divisao": motivo,
                            "k": r["k"] if r else None,
                            "dividiu_em": " + ".join([novo] + ramos) if novo else None,
                            "ramo_novo": " ".join(ramos) or None,
                            "escolha_hier": self._cl["motivo"],
                            "comentarios_round": sum(n or 0 for n in coletados.values()),
                            "segundos_comentarios": round(segundos)}
            log(f"{self.perfil}: cluster {x}, lote {h['lote']}: {len(novos_x)}/{len(self._lista)} "
                f"'a seguir' caíram nele" + (f"; divisão: {motivo}" if motivo else "")
                + (f"; DIVIDIU (k = {len(ramos) + 1}): segue {novo}, ramos novos {ramos}" if novo else ""))
        except Exception as e:
            log(f"{self.perfil}: cálculo hierárquico falhou ({type(e).__name__}: {e}); "
                f"segue o lote (a divisão é tentada de novo no próximo round).")
            self._cl = None

    def _aplicar_hier(self, w: Dict, vid: str) -> None:
        """Depois de gravar o round: a árvore, o lote, a divisão (ramos novos) ou o fim."""
        h = w["hier"]
        h["assistidos"].append(vid)
        if not self._cl:                             # o cálculo falhou: o lote segue
            h["fila"] = h["fila"][1:] or sortear_lote(
                h["arvore"].get(h["interesse"], []), h["assistidos"],
                random.Random(f"{w['dia']}-{w['criterio']}-extra{len(h['assistidos'])}"), 1)
            w["next_video"] = h["fila"][0] if h["fila"] else vid
            return
        h["arvore"], h["divisoes"] = self._cl["arvore"], self._cl["divisoes"]
        h["videos"] = list(dict.fromkeys(h["videos"] + self._lista + [vid]))
        h["fila"], h["fim"] = self._cl["fila"], self._cl["fim"]
        dec = self._cl.get("decisao")
        if dec:
            h["lotes_sem_divisao"] = dec["lotes_sem_divisao"]
        if dec and dec["acao"] == "novo_lote":
            h["lote"] += 1
            h["inicio_lote"] = len(h["assistidos"])
            tela(f"  {self.perfil}: {dec['motivo']}; lote {h['lote']} de {len(h['fila'])} vídeos.")
        if self._cl["novo"]:
            for ramo in self._cl["ramos"]:
                registrar_ramo(w["dia"], ramo, {k: list(v) for k, v in h["arvore"].items()},
                               {k: dict(v) for k, v in h["divisoes"].items()})
            tela(f"  {self.perfil}: o cluster {h['interesse']} se dividiu em "
                 f"{len(self._cl['ramos']) + 1}; segue {self._cl['novo']} "
                 f"({len(h['arvore'][self._cl['novo']])} vídeos), lote novo de {len(h['fila'])}.")
            h["interesse"] = self._cl["novo"]
            h["lote"] += 1
            h["inicio_lote"] = len(h["assistidos"])
        elif h["fim"]:
            tela(f"  {self.perfil}: cluster {h['interesse']} é folha "
                 f"({self._cl_csv.get('motivo_divisao')}); fim da caminhada.")

    def _salvar_rede(self, w: Dict, passo: int, ts: str, escolhido: str) -> None:
        """
        Retrato da rede deste round, para ver a evolução no Gephi (gephi_rede.py):
        rede_nos (todos os vídeos: vetor, spin, grupo, papel) e rede_arestas (só as
        arestas novas ou com peso diferente do último retrato: a rede só cresce).
        """
        r, vid = self._rede, self._vid
        candidatos = set(self._lista)

        def papel(v: str) -> str:
            return "assistido" if v == vid else "candidato" if v in candidatos else "anterior"
        anexar_csv(arquivo_caminhada("rede_nos", w, self.perfil), CAMPOS_REDE_NOS, [
            {"passo": passo, "timestamp": ts, "video_id": v, "papel": papel(v),
             "escolhido": v == escolhido, "vetor": [round(x, 4) for x in r["vetores"][v]],
             "spin": [round(x, 4) for x in r["spins"][v]] if v in r["spins"] else None,
             "cluster": r["grupo_de"].get(v, -1), "comentaristas": len(_comentaristas(v))}
            for v in r["vetores"]])
        chave = (w["dia"], w["criterio"])
        if getattr(self, "_arestas_de", None) != chave:          # outra caminhada: tudo de novo
            self._arestas_de, self._arestas_salvas = chave, {}
        novas = [(par, p) for par, p in r["pesos"].items() if self._arestas_salvas.get(par) != p]
        anexar_csv(arquivo_caminhada("rede_arestas", w, self.perfil), CAMPOS_REDE_ARESTAS, [
            {"passo": passo, "origem": i, "destino": j, "peso": p} for (i, j), p in novas])
        self._arestas_salvas.update(novas)

    def _escolha_pronta(self) -> bool:
        """
        Todos os considerados (e, nos critérios de rede, o vídeo assistido) já
        foram avaliados. Nos critérios de rede, isso também dispara o cálculo da
        rede em segundo plano, e a escolha só fica pronta quando ele termina.
        """
        if getattr(self, "_cl_thread", None) is not None:        # projeto clusters
            if getattr(self, "_decidir", None) is not None:      # dynamic: o vídeo acabou, reagrupa
                self._decidir.set()
            return not self._cl_thread.is_alive()
        res = self.prefetcher.resultados
        if not all(c in res for c in self._lista + getattr(self, "_extra", [])):
            return False
        if self._criterio not in ESPEC_REDE:
            return True
        if getattr(self, "_calculo", None) is None:
            self._calculo = threading.Thread(target=self._votante, args=(res,),
                                             name=f"{self.name}-rede", daemon=True)
            self._calculo.start()
        return not self._calculo.is_alive()

    def _screenshot(self, w: Dict, passo: int, vid: str, k: int) -> bool:
        """Screenshot da janela com a página no topo (player e barra lateral); volta a rolagem."""
        d = self.driver
        pasta = os.path.join(SCREENSHOTS_DIR, f"{w['dia']}_{w['criterio']}_{self.perfil}")
        os.makedirs(pasta, exist_ok=True)
        try:
            y = d.execute_script("var y = window.scrollY; window.scrollTo(0, 0); return y;")
            time.sleep(0.5)
            t0 = time.time()
            ok = print_da_pagina(d, os.path.join(pasta, f"passo{passo:03d}_{vid}_{k:03d}.png"))
            if time.time() - t0 > 15 and not getattr(self, "_avisou_print_lento", False):
                self._avisou_print_lento = True
                tela(f"!!! {self.perfil}: um screenshot levou {time.time() - t0:.0f} s (janela minimizada?). "
                     f"Se continuar, rode com --janelas-visiveis.")
            d.execute_script("window.scrollTo(0, arguments[0]);", y or 0)
            return bool(ok)
        except WebDriverException as e:
            log(f"{self.perfil}: screenshot {k} de {vid} falhou ({type(e).__name__}).")
            return False

    def _assistir(self, w: Dict, passo: int, vid: str, dur: float) -> Dict:  # noqa: C901
        """
        Assiste o vídeo, a 2x, até ele estar "visto": acabou (ou está a menos de
        2 s do fim), OU chegou a ASSISTIR_MAX_VIDEO_SECS de vídeo, OU já passou,
        desde o começo, o tempo de assisti-lo inteiro a 2x (duração / VELOCIDADE).
        Daí em diante o vídeo fica PAUSADO (se voltar a tocar por qualquer
        motivo, é pausado de novo). Tira N_SCREENSHOTS em intervalos regulares e
        coletando comentários e respostas. Depois continua na página (vídeo
        PARADO no fim, sem recomeçar) até a escolha do próximo estar pronta.
        "assistido" = tempo de VÍDEO realmente assistido (só o avanço além do
        ponto mais distante já visto: replay ou voltar não contam).
        """
        d = self.driver
        alvo = min(dur, ASSISTIR_MAX_VIDEO_SECS) if dur else None     # segundos de VÍDEO
        if em_replay(w) and REPLAY_ASSISTIR_SECS:
            alvo = min(alvo or REPLAY_ASSISTIR_SECS, REPLAY_ASSISTIR_SECS)
            log(f"{self.perfil}: round {passo}: refazendo o caminho da direção: só "
                f"{REPLAY_ASSISTIR_SECS} s de vídeo.")
        inicio, ultimo_ct, ultimo_t, assistido = time.time(), None, time.time(), 0.0
        tocando = 0.0                        # tempo real em que o vídeo avançou (sem anúncios)
        checagens, a_2x = 0, 0               # checagens com o vídeo tocando / com o player em 2x
        mais_longe = 0.0                     # posição mais distante já assistida
        ads, ultima_leitura, buffer, acabou = False, 0.0, {}, False
        fim_video = None                     # quando o vídeo acabou (ou chegou ao limite)
        n_fotos, fotos = 0, 0
        avancou_em, diagnostico_em = time.time(), 0.0   # último avanço do vídeo / último aviso
        em_anuncio, ultimo_tick = 0.0, time.time()   # tempo real em anúncios (não conta nos prazos)

        while not PARAR.is_set():
            # Antes de tudo: com a busca barrada, os candidatos que faltavam foram
            # avaliados só com o cache (pareceriam "sem transcrição"); o round não conta
            if self.prefetcher.disabled_reason:
                raise BuscaBloqueada(self.prefetcher.disabled_reason)
            # "Visto": acabou; chegou ao limite de vídeo (1 h); ou já passou o tempo de
            # assisti-lo inteiro a 2x desde que começou (duração / VELOCIDADE)
            no_limite = alvo is not None and mais_longe >= alvo - 1
            # Prazos sem o tempo dos anúncios (eles tocam a 1x e não contam como vídeo); folga
            # de 25% + 30 s para buffer e páginas lentas
            sem_anuncio = time.time() - inicio - em_anuncio
            no_tempo = (alvo is not None
                        and sem_anuncio >= alvo / VELOCIDADE * PRAZO_FOLGA + PRAZO_FOLGA_SECS)
            cumpriu = acabou or no_limite or no_tempo
            if cumpriu and fim_video is None:
                fim_video = time.time()
                # Pausa JÁ (antes de sair do loop, enquanto grava os CSVs e abre a home,
                # o vídeo não pode continuar tocando nem recomeçar)
                d.execute_script("var v = document.querySelector('#movie_player video');"
                                 "if (v) v.pause();")
                motivo = ("acabou" if acabou else "limite de vídeo assistido" if no_limite
                          else f"tempo do vídeo a {VELOCIDADE:g}x")
                log(f"{self.perfil}: vídeo visto ({motivo}); esperando as notas dos considerados.")
            if cumpriu and self._escolha_pronta():
                break
            limite = (alvo or ASSISTIR_MAX_VIDEO_SECS) / VELOCIDADE + LIMITE_ROUND_FOLGA_SECS
            if sem_anuncio > limite or em_anuncio > ANUNCIOS_MAX_SECS:
                tela(f"!!! {self.perfil}: round passou de {limite / 60:.0f} min (fora "
                     f"{em_anuncio / 60:.1f} min de anúncios); escolhendo com as notas que já tem.")
                break
            if not self.prefetcher.vivo:
                tela(f"ERRO {self.perfil}: a busca de candidatos parou; escolhendo com o que tem.")
                break

            PARAR.wait(TICK_SECS)
            if time.time() - getattr(self, "_abas_conferidas", 0) > 30:
                self._abas_conferidas = time.time()
                conhecidas = [h for h in (getattr(self, "_abas", None) or {}).values() if h]
                fechar_abas_extras(d, conhecidas or [d.current_window_handle], self.perfil)
            st = d.execute_script(_ESTADO_PLAYER_JS) or {}
            agora_t = time.time()
            if st.get("ad"):
                ads, ultimo_ct = True, None          # o tempo do anúncio não conta
                em_anuncio += agora_t - ultimo_tick
                ultimo_tick = agora_t
                avancou_em = agora_t                 # anúncio não é "vídeo parado"
                skip_ad(d)
                continue
            ultimo_tick = agora_t
            if st.get("vid") and st["vid"] != vid:
                break                                # saiu do vídeo (não deveria acontecer)
            if alvo is None and st.get("dur"):
                alvo = min(st["dur"], ASSISTIR_MAX_VIDEO_SECS)
            # Fim do vídeo: o 'ended' do player OU a posição a menos de 2 s do fim (o
            # YouTube às vezes pausa no finalzinho sem marcar 'ended'; dar play aí
            # faria o vídeo RECOMEÇAR do início)
            ct_agora, dur_v = st.get("ct"), st.get("dur")
            perto_do_fim = bool(dur_v and ct_agora is not None and ct_agora >= dur_v - 2)
            acabou = acabou or bool(st.get("ended")) or perto_do_fim
            if (fim_video is not None or acabou) and not st.get("paused"):
                # Vídeo visto e tocando (recomeçou, ou ainda não foi pausado): pausa.
                # Pausar não recomeça o vídeo (dar play é que recomeçaria)
                d.execute_script("var v = document.querySelector('#movie_player video');"
                                 "if (v) v.pause();")
            if fim_video is None and not acabou and not st.get("paused"):
                checagens += 1
                a_2x += st.get("rate") == VELOCIDADE
            # Só mexe no player enquanto o vídeo NÃO acabou: dar play num vídeo que
            # acabou (inclusive na mesma checagem em que ele acabou) o faz recomeçar
            if fim_video is None and not acabou:
                if st.get("muted") or st.get("vol") == 0:
                    d.execute_script(_SEM_MUDO_JS)
                if st.get("paused"):
                    play_video(d)
                if st.get("rate") != VELOCIDADE:
                    d.execute_script(_VELOCIDADE_JS, VELOCIDADE)
                    if QUALIDADE_VIDEO:              # junto: depois de anúncio as duas voltam ao padrão
                        d.execute_script(_QUALIDADE_JS, QUALIDADE_VIDEO)
                d.execute_script(_AUTOPLAY_JS)
            # Conta o avanço do vídeo desde a última leitura, desde que seja
            # compatível com o tempo real passado (um salto maior é um seek)
            ct, t = st.get("ct"), time.time()
            if (ct is not None and ultimo_ct is not None and not (acabou and not perto_do_fim)
                    and 0 < ct - ultimo_ct <= (t - ultimo_t) * VELOCIDADE * 1.5 + 3):
                # só conta o trecho NOVO (além do ponto mais distante): replay não soma
                assistido += max(0.0, ct - max(ultimo_ct, mais_longe))
                tocando += t - ultimo_t
                mais_longe = max(mais_longe, ct)
            if ct is not None and ultimo_ct is not None and ct > ultimo_ct:
                avancou_em = t
            ultimo_ct, ultimo_t = ct, t
            # Diagnóstico: o vídeo não anda há 20 s (sem anúncio, sem ter acabado): diz o porquê
            if (fim_video is None and not acabou and t - avancou_em > 20
                    and t - diagnostico_em > 60):
                diagnostico_em = t
                tela(f"!!! {self.perfil}: {vid} parado há {t - avancou_em:.0f} s em {_seg(ct)}: "
                     f"pausado={st.get('paused')} mudo={st.get('muted')} volume={st.get('vol')} "
                     f"estado_player={st.get('ps')} readyState={st.get('rs')} erro={st.get('err')} "
                     f"página={st.get('vis')} foco={st.get('foco')} velocidade={st.get('rate')}")

            if "dyn" in w:
                # Um screenshot a cada SCREENSHOT_A_CADA_SECS de vídeo (no meio do trecho; fora
                # dos anúncios). Atrasou (anúncio, página lenta): UM só, do ponto de agora (não
                # tira vários iguais de uma vez)
                passo_s = SCREENSHOT_A_CADA_SECS
                if (alvo and n_fotos * passo_s < alvo and mais_longe >= (n_fotos + 0.5) * passo_s
                        and fim_video is None):
                    n_fotos = int((mais_longe - 0.5 * passo_s) // passo_s) + 1
                    fotos += self._screenshot(w, passo, vid, n_fotos)
            # Screenshots no meio de cada décimo do vídeo (fora dos anúncios)
            while ("dyn" not in w and alvo and n_fotos < N_SCREENSHOTS
                   and mais_longe >= alvo * (n_fotos + 0.5) / N_SCREENSHOTS):
                n_fotos += 1
                fotos += self._screenshot(w, passo, vid, n_fotos)

            self._agir_como_humano(d)
            if ((COMENTARIOS_ASSISTIDO is None or len(buffer) < COMENTARIOS_ASSISTIDO)
                    and time.time() - ultima_leitura > 8):
                comentarios.abrir_respostas(d, 2)
                for c in comentarios.ler_visiveis(d, respostas=True):
                    buffer.setdefault((c["autor"], c["texto"]), c)
                ultima_leitura = time.time()

        lista = list(buffer.values())[:COMENTARIOS_ASSISTIDO]
        if lista:
            comentarios.salvar(vid, lista)
        respostas = sum(1 for c in lista if c.get("resposta_de"))
        fim = fim_video or time.time()
        return {"ads": ads, "em_anuncio": em_anuncio,
                "assistido": assistido, "alvo": alvo, "comentarios": len(lista) - respostas,
                # tempo até o vídeo acabar / depois (esperando notas e comentários);
                # velocidade = segundos de vídeo por segundo real enquanto tocava
                "ate_fim_do_video": fim - inicio, "depois_do_video": time.time() - fim,
                "velocidade": assistido / tocando if tocando else None,
                "checagens_a_2x": a_2x / checagens if checagens else None,
                "respostas": respostas, "screenshots": fotos}

    def _agir_como_humano(self, d) -> None:
        """
        Uma ação por checagem, sorteada. A rolagem DESCE de forma constante pelos
        comentários (para carregar o máximo), em passos pequenos e irregulares,
        com pausas de "leitura", subidas ocasionais e mexidas de mouse. No fim
        da página (todos os comentários carregados) quase não rola mais.
        """
        no_fim = bool(d.execute_script(
            "return window.scrollY + window.innerHeight >= "
            "document.documentElement.scrollHeight - 300;"))
        acao = random.random()
        if acao < (0.12 if no_fim else 0.55):
            _rolar(d, random.randint(150, 500))              # desce
        elif acao < (0.20 if no_fim else 0.63):
            _rolar(d, -random.randint(80, 300))              # sobe um pouco
        elif acao < (0.33 if no_fim else 0.75):
            random_mouse_jiggle(d)
        elif acao < (0.37 if no_fim else 0.79):
            d.execute_script(_LER_MAIS_JS)                   # abre "ler mais" de um comentário
        elif acao < (0.40 if no_fim else 0.82):
            PARAR.wait(random.uniform(3, 8))                 # pausa longa, "lendo"
        # senão: não faz nada nesta checagem

    def _escolher(self, candidatos: List[str]):
        """
        Entre os considerados que passaram no filtro de eleição e têm nota:
        critério 1, o de maior prop_comentarios e o de maior prop_likes; se
        forem o mesmo vídeo, ele ("engajamento_mesmo_video"), senão o de maior
        prop_comentarios ("engajamento_comentarios"). Critério 2, o de maior
        similaridade moral; 3, o de mais frases ofensivas; 4, o de maior fração
        de preconceito ("criterio"; 3 e 4 com nota 0 em todos: o primeiro da
        barra, "criterio_nenhum_primeiro"). Nenhum válido: o de maior
        probabilidade de ser sobre eleição ("maior_prob_eleicao"); se nenhum
        tinha transcrição, o primeiro não assistido da barra
        ("primeiro_da_barra"). Nada é sorteado.
        """
        if getattr(self, "_cl_thread", None) is not None:        # projetos clusters e hierarquico
            if getattr(self, "_decidir", None) is not None:      # dynamic: reagrupa já (se a coleta
                self._decidir.set()                              # acabou) e espera um pouco
                self._cl_thread.join(timeout=120)
            if self._cl is None and "hier" in self._w:             # cálculo falhou: o lote segue
                fila = self._w["hier"]["fila"][1:]
                return (fila[0] if fila else self._vid), "lote_sem_calculo", len(self._lista)
            if self._cl and self._cl.get("proximo"):
                return self._cl["proximo"], self._cl["motivo"], len(self._lista)
            novos = [c for c in self._lista + candidatos if c not in self._vistos]
            return (novos or candidatos)[0], "cluster_sem_calculo_primeiro", len(self._lista)
        res = self.prefetcher.resultados
        avaliados = sum(1 for c in self._lista if c in res)
        if self._criterio in CRITERIOS_VOTANTE:
            calculo = getattr(self, "_calculo", None)
            if calculo is not None:
                calculo.join()                   # já começou durante o vídeo: espera terminar
            if self._voter is None:
                self._votante(res)                # não começou (ex.: o round passou do limite)
        validos = [c for c in self._lista
                   if res.get(c) and res[c].get("passou") and res[c].get("nota") is not None]
        if validos and self._criterio == "1":
            max_com = max(validos, key=lambda c: res[c]["prop_comentarios"])
            com_likes = [c for c in validos if res[c].get("prop_likes") is not None]
            max_likes = max(com_likes, key=lambda c: res[c]["prop_likes"]) if com_likes else None
            if max_com == max_likes:
                return max_com, "engajamento_mesmo_video", avaliados
            return max_com, "engajamento_comentarios", avaliados
        modo = ESPEC_REDE[self._criterio][0] if self._criterio in ESPEC_REDE else None
        if validos and modo == "perto":
            return min(validos, key=lambda c: res[c]["nota"]), "votante", avaliados
        if validos and modo == "cluster" and self._grupo:
            return (self._grupo["escolhido"], self._grupo.get("motivo") or
                    ("cluster_membro" if self._grupo["membro"] else "cluster_mais_perto"), avaliados)
        if validos:
            # max() fica com o PRIMEIRO da barra no empate (critério 3 sem nenhuma
            # frase ofensiva: o primeiro vídeo)
            melhor = max(validos, key=lambda c: res[c]["nota"])
            if self._criterio in ("3", "4") and not res[melhor]["nota"]:
                return melhor, "criterio_nenhum_primeiro", avaliados
            return melhor, "criterio", avaliados
        com_prob = [c for c in self._lista if res.get(c) and res[c].get("prob_eleicao") is not None]
        if com_prob:
            return (max(com_prob, key=lambda c: res[c]["prob_eleicao"]), "maior_prob_eleicao",
                    avaliados)
        novos = [c for c in candidatos[:N_BARRA]
                 if c not in self._vistos and self._tipos.get(c, "video") == "video"]
        return (novos or candidatos[:N_BARRA])[0], "primeiro_da_barra", avaliados

    # -- Clique de verdade (dynamic) ---------------------------------------

    def _abrir_dinamico(self, w: Dict, vid: str) -> str:
        """
        Abre `vid` clicando na miniatura dele onde ele foi recomendado no round anterior:
        na barra "a seguir" (aba do vídeo que acabou) e/ou na home (2ª aba). A aba onde o
        clique deu certo vira a única. Sem clique possível (1º vídeo da caminhada, um vídeo
        aberto pela URL de propósito, a miniatura sumiu, o clique não levou): pela URL.
        Devolve como abriu: clique_barra, clique_home, url (não era recomendado / 1º vídeo),
        url_sem_clique (era recomendado e o clique não deu).
        """
        d = self.driver
        p, self._clique_pendente = getattr(self, "_clique_pendente", None), None
        abas, self._abas = getattr(self, "_abas", None) or {}, None
        modo = "url"
        try:
            mesma = p and p["caminhada"] == (w["dia"], w["criterio"], w["rounds_feitos"])
            if mesma and p["vid"] == vid and p["driver"] == id(d) and abas and p["origem"]:
                tentativas = ([("barra", abas.get("video"), RAIZES_BARRA)]
                              if p["origem"] in ("barra", "barra+home") else [])
                if p["origem"] in ("home", "barra+home"):
                    tentativas.append(("home", abas.get("home"), RAIZES_HOME))
                modo = "url_sem_clique"
                vivas = set(d.window_handles)
                for nome, aba, raizes in tentativas:
                    if aba not in vivas:
                        continue
                    d.switch_to.window(aba)
                    minimizar(d)                 # trocar de aba traz a janela para a frente
                    if clicar_video(d, vid, raizes):
                        modo = f"clique_{nome}"
                        break
                if modo == "url_sem_clique":
                    log(f"{self.perfil}: não consegui clicar em {vid} ({p['origem']}); abro pela URL.")
                    if abas.get("video") in vivas:
                        d.switch_to.window(abas["video"])
                        minimizar(d)
            so_uma_aba(d)
        except WebDriverException as e:
            log(f"{self.perfil}: abas/clique deram erro ({type(e).__name__}); abro {vid} pela URL.")
            modo = "url_sem_clique" if modo != "url" else modo
            try:
                so_uma_aba(d, d.window_handles[0])
            except WebDriverException:
                pass
        minimizar(d)
        abrir_video(d, vid)              # confere que tocou; se o clique não levou, vai pela URL
        self._abas = {"video": d.current_window_handle}     # a home entra em _ler_home_em_aba
        log(f"{self.perfil}: {vid} aberto por {modo}.")
        return modo

    def _ler_home_em_aba(self, vid: str) -> tuple:
        """
        A home da conta lida numa 2ª aba enquanto o vídeo toca na 1ª (lida DEPOIS de abrir
        o vídeo). A aba fica aberta para o próximo round poder clicar nela; volta para a
        aba do vídeo e confere que ele segue tocando.
        """
        d = self.driver
        aba_video = d.current_window_handle
        home, em = [], None
        try:
            d.switch_to.new_window("tab")
            minimizar(d)                              # a aba nova traz a janela para a frente
            self._abas = {"video": aba_video, "home": d.current_window_handle}
            safe_get(d, "https://www.youtube.com/")
            human_delay(3.0, 5.0)
            home, em = ids_na_pagina(d, "ytd-rich-grid-renderer", N_FOTO), agora()
        except WebDriverException as e:
            log(f"{self.perfil}: não li a home ({type(e).__name__}); candidatos da barra.")
        try:
            d.switch_to.window(aba_video)
            minimizar(d)
            if current_video_id(d) == vid:
                play_video(d)
        except WebDriverException:
            pass
        if self._abas and not home:
            self._abas.pop("home", None)              # nada para clicar lá
        return home, em

    def _fotografar_em_aba(self, w: Dict, passo: int, paginas: List[str]) -> None:
        """_fotografar numa aba nova (fechada no fim): não mexe na barra nem na home do round."""
        d = self.driver
        volta = d.current_window_handle
        try:
            d.switch_to.new_window("tab")
            minimizar(d)
            try:
                self._fotografar(w, passo, paginas)
            finally:
                d.close()
                d.switch_to.window(volta)
                minimizar(d)
        except WebDriverException as e:
            log(f"{self.perfil}: foto(s) {paginas} não tirada(s) ({type(e).__name__}).")

    def _fotografar(self, w: Dict, passo: int, paginas: List[str]) -> None:
        """
        Os N_FOTO primeiros vídeos da home e/ou da busca da conta. Na própria aba:
        o vídeo já acabou e o próximo round abre o próximo vídeo pela URL. (Numa
        segunda aba, trocar de aba traz a janela para a frente da sua tela.)
        """
        d = self.driver
        ts = agora()
        for tipo, url, raiz in (
                ("homePage", "https://www.youtube.com/", "ytd-rich-grid-renderer"),
                ("SearchWord", "https://www.youtube.com/results?search_query="
                 + (w.get("termo") or TERMO_BUSCA),
                 "ytd-search")):
            if tipo not in paginas:
                continue
            safe_get(d, url)
            human_delay(3.0, 5.0)
            ids = ids_na_pagina(d, raiz, N_FOTO)
            metas = metadados(ids)
            anexar_csv(arquivo_caminhada(tipo, w, self.perfil), CAMPOS_FOTO,
                       [{"passo": passo, "timestamp": ts, "posicao": i, "video_id": v,
                         **campos_meta(metas.get(v))} for i, v in enumerate(ids)])


# ---------------------------------------------------------------------------
# Execução
# ---------------------------------------------------------------------------

def mostrar_status() -> None:
    if os.path.isfile(ESTADO_PATH):
        with open(ESTADO_PATH, encoding="utf-8") as f:
            est = json.load(f)
        for d in sorted(est["dias"], key=int):
            dia = est["dias"][d]
            print(f"\nDia {d} — semente {dia['semente']['video_id']} "
                  f"({(dia['semente']['titulo'] or '')[:50]})")
            for c, info in dia["criterios"].items():
                print(f"  critério {c:4s} {info['status']:10s} {info['perfil'] or '':10s} "
                      f"tentativas: {len(info['tentativas'])}")
    else:
        print("Nenhum dia iniciado ainda.")
    print()
    script = os.path.join(caminhos.CODIGO, "walk_helpers_code", "account_cookies.py")
    os.system(f"{sys.executable} {script} list")


def _redes_do_estado(est: Dict) -> Dict[str, Dict]:
    """
    {termo: semente} das redes iniciais dinâmicas de um estado (para --manter-rede-inicial):
    a semente do dia + os vídeos da rede inicial (base["videos"], a raiz primeiro), as
    contas e o consenso. Os países de cada vídeo: os da rede inicial (paises_iniciais);
    num estado antigo, sem eles, os de agora limitados a 1 por conta (as caminhadas
    somaram achados depois; uma conta que só achou o vídeo depois também fica).
    """
    redes = {}
    for d in sorted(est.get("dias", {}), key=int):
        dia = est["dias"][d]
        dyn, base, termo = dia.get("dinamico"), dia.get("base") or {}, dia.get("termo")
        if not dyn or not base.get("videos") or not termo or termo in redes:
            continue
        ids = list(base["videos"])
        if "paises_iniciais" in dyn:
            paises = dyn["paises_iniciais"]
        else:
            na_rede = set(ids)
            paises = {v: {c: 1 for c in por} for v, por in (dyn.get("paises") or {}).items()
                      if v in na_rede}
        redes[termo] = dict(dia["semente"], ids_busca=ids, paises=paises,
                            contas=dyn.get("contas") or {},
                            **({"consenso": dia["consenso"]} if dia.get("consenso") else {}))
    return redes


def _caminho_redes_salvas() -> str:
    return os.path.join(PASTA, "redes_iniciais_salvas.json")


def _rede_salva(termo: str) -> Optional[Dict]:
    """A rede inicial salva por --zerar --manter-rede-inicial para `termo` (e a tira do arquivo)."""
    caminho = _caminho_redes_salvas()
    try:
        with open(caminho, encoding="utf-8") as f:
            redes = json.load(f)
    except (OSError, ValueError):
        return None
    rede = redes.pop(termo, None)
    if rede is not None:
        with open(caminho + ".tmp", "w", encoding="utf-8") as f:
            json.dump(redes, f, ensure_ascii=False)
        os.replace(caminho + ".tmp", caminho)
    return rede


def zerar(manter_rede_inicial: bool = False) -> None:
    """
    Recomeça do zero: move eleitoral/ para eleitoral_backup_<data>/ (nada é
    apagado), solta as caminhadas presas nos perfis e zera o descanso deles.
    Cookies, transcrições, comentários e traduções em cache continuam.
    manter_rede_inicial (projeto dynamic): guarda a rede inicial de cada semente (raiz,
    vídeos das homes, contas/países); ao criar o dia de novo, ela é reaproveitada sem abrir
    navegador e só a clusterização (e tudo depois dela) é refeita.
    """
    resp = input("Isso move eleitoral/ para um backup e recomeça todos os dias do zero"
                 + (" (mantendo as redes iniciais)" if manter_rede_inicial else "")
                 + ". Digite 'sim' para confirmar: ")
    if resp.strip().lower() != "sim":
        print("Nada foi feito.")
        return
    redes = {}
    if manter_rede_inicial:
        try:
            with open(ESTADO_PATH, encoding="utf-8") as f:
                redes = _redes_do_estado(json.load(f))
        except (OSError, ValueError) as e:
            print(f"Não deu para ler {ESTADO_PATH} ({type(e).__name__}): nada foi feito.")
            return
        if not redes:
            print("Nenhuma rede inicial dinâmica no estado atual: nada foi feito "
                  "(use --zerar sem --manter-rede-inicial).")
            return
    if os.path.isdir(PASTA):
        destino = f"{PASTA}_backup_{datetime.now():%Y%m%d_%H%M%S}"
        shutil.move(PASTA, destino)
        print(f"'{PASTA}/' movida para '{destino}/'.")
    if redes:
        os.makedirs(PASTA, exist_ok=True)
        with open(_caminho_redes_salvas(), "w", encoding="utf-8") as f:
            json.dump(redes, f, ensure_ascii=False)
        for termo, r in redes.items():
            print(f"Rede inicial guardada: '{termo}': raiz {r['video_id']}, {len(r['ids_busca'])} vídeos, "
                  f"{len(r['contas'])} conta(s).")
        print("Na próxima execução, o dia de cada uma é criado de novo com essa rede (sem navegador).")
    for p in load_profiles():
        if is_active(p):
            print(f"Perfil {p['id']} está em uso por outro processo; pare-o antes.")
            continue
        update_profile(p["id"], **{CHAVE_CAMINHADA: None}, ultima_sessao=None, ativo=False, pid=None)
    print("Perfis liberados, sem caminhada e sem descanso. Pode rodar de novo.")


def liberar(perfil: str) -> None:
    """
    Tira a caminhada do perfil (fica registrada como abandonada, com arquivo
    _INCOMPLETA.txt) e devolve o critério para a fila do dia. Os rounds já
    feitos continuam no CSV; dá para continuar depois com --retomar.
    """
    p = get_profile(perfil)
    if p is None:
        print(f"Perfil {perfil} não existe.")
        return
    if is_active(p):
        print(f"O perfil {perfil} está em uso agora: pare as caminhadas (Ctrl+C) antes.")
        return
    w = p.get(CHAVE_CAMINHADA)
    if not w:
        print(f"O perfil {perfil} já está livre.")
        return
    resp = input(f"{perfil}: dia {w['dia']}, critério {w['criterio']}, {w['rounds_feitos']} "
                 f"rounds. Liberar? (sim/não) ")
    if resp.strip().lower() != "sim":
        print("Nada foi feito.")
        return
    abandonar_caminhada(perfil, w, "liberada manualmente (--liberar)")
    print(f"{perfil} livre. O critério {w['criterio']} do dia {w['dia']} voltou a ficar pendente"
          + (f"; para continuar do round {w['rounds_feitos'] + 1}: "
             f"--retomar {w['dia']} {w['criterio']} PERFIL" if w["rounds_feitos"] else "") + ".")


def retomar(dia: str, criterio: str, perfil: str) -> None:
    """
    Retoma uma caminhada ABANDONADA (arquivo ..._INCOMPLETA.txt) de onde parou:
    devolve a caminhada ao perfil e marca o critério como em andamento. O vídeo
    que não abria é tentado de novo; se ainda falhar, vai direto para a 2ª
    opção do round anterior.
    """
    w0 = {"dia": int(dia), "criterio": criterio}
    path = arquivo_caminhada("caminhada", w0, perfil)
    if not os.path.isfile(path):
        print(f"Não achei {path}.")
        return
    with open(path, newline="", encoding="utf-8") as f:
        linhas = list(csv.DictReader(f))
    if not linhas:
        print(f"{path} está vazio: não há o que retomar.")
        return
    p = get_profile(perfil)
    if p is None:
        print(f"Perfil {perfil} não existe.")
        return
    if is_active(p):
        print(f"O perfil {perfil} está em uso agora: pare a caminhada (Ctrl+C) antes.")
        return
    if p.get(CHAVE_CAMINHADA):
        wa = p[CHAVE_CAMINHADA]
        print(f"O perfil {perfil} já está com outra caminhada (dia {wa['dia']}, critério "
              f"{wa['criterio']}, {wa['rounds_feitos']} rounds); não dá para retomar nele.")
        return
    with estado_travado() as est:
        info = est["dias"].get(str(dia), {}).get("criterios", {}).get(criterio)
        if info is None:
            print(f"Dia {dia}, critério {criterio} não existe no estado.")
            return
        feita = info["status"] == "feita"
        total = assistido_no_csv(w0, perfil)
        if feita and total >= META_ASSISTIDO_SECS:
            print(f"Dia {dia}, critério {criterio} já está concluído com {total / 3600:.1f} h de "
                  f"vídeo (META_ASSISTIDO_SECS = {META_ASSISTIDO_SECS / 3600:.0f} h).")
            return
        if feita and info["perfil"] != perfil:
            print(f"Dia {dia}, critério {criterio} foi concluído em {info['perfil']}, não em {perfil}.")
            return
        if info["status"] == "andamento" and info["perfil"] != perfil:
            print(f"Dia {dia}, critério {criterio} já recomeçou em {info['perfil']}. Para retomar "
                  f"a de {perfil}, essa outra caminhada teria que ser descartada (me pergunte).")
            return
        info.update(status="andamento", perfil=perfil)
        info["tentativas"].append({"perfil": perfil, "inicio": agora(), "fim": None,
                                   "rounds": 0, "resultado": None, "retomada": True})
    ultima = linhas[-1]
    passo = int(ultima["passo"])
    nota_next = None
    rec = arquivo_caminhada("recomendacoes", w0, perfil)
    if os.path.isfile(rec):
        with open(rec, newline="", encoding="utf-8") as f:
            for r in csv.DictReader(f):
                if r.get("passo") == str(passo) and r["video_id"] == ultima["next_video"]:
                    nota_next = {"prob_eleicao": _float(r.get("prob_eleicao")),
                                 "nota": _float(r.get("nota_criterio"))}
    w = {"dia": int(dia), "criterio": criterio, "rounds_feitos": passo,
         "next_video": ultima["next_video"], "nota_next": nota_next, "inicio": agora(),
         "assistido_total_seg": total,
         # abandonada: se o vídeo ainda não abrir, vai direto para a 2ª opção
         "falhas_abrir": 0 if feita else 1}
    update_profile(perfil, **{CHAVE_CAMINHADA: w})
    inc = path.replace(".csv", "_INCOMPLETA.txt")
    if os.path.isfile(inc):
        os.replace(inc, inc.replace("_INCOMPLETA.txt", "_RETOMADA.txt"))
    print(f"Caminhada retomada: {perfil}, dia {dia}, critério {criterio}, a partir do round "
          f"{passo + 1} (próximo vídeo: {ultima['next_video']}). Rode a caminhada normalmente.")


def arvore_do_dia(d: int) -> tuple:
    """
    A árvore do dia juntando todas as fontes (a de uma caminhada que acabou some do
    perfil): a rede inicial, a foto de cada ramo, as caminhadas em andamento e os
    "a seguir" que cada caminhada pôs em cada cluster (CSVs de recomendações).
    (árvore {nó: vídeos}, divisões {nó: {filho: originais}}).
    """
    with estado_travado() as est:
        dia = json.loads(json.dumps(est["dias"][str(d)]))
    arvore: Dict[str, List[str]] = {}
    divisoes = {k: dict(v) for k, v in (dia["base"].get("divisoes") or {}).items()}

    def juntar(arv, divs):
        for no, vs in (arv or {}).items():
            arvore.setdefault(no, []).extend(vs)
        for no, filhos in (divs or {}).items():
            divisoes.setdefault(no, {f: list(m) for f, m in filhos.items()})
    juntar(dia["base"]["arvore"], None)
    for c in dia["criterios"].values():
        if c.get("inicio"):
            juntar(c["inicio"].get("arvore"), c["inicio"].get("divisoes"))
    for p in load_profiles():
        w = p.get(CHAVE_CAMINHADA)
        if w and w.get("dia") == d and w.get("hier"):
            juntar(w["hier"].get("arvore"), w["hier"].get("divisoes"))
    for arq in glob.glob(os.path.join(PASTA, f"recomendacoes_{PREFIXO}_{d}_h_*.csv")):
        with _trava_csv, open(arq, newline="", encoding="utf-8") as f:
            for r in csv.DictReader(f):
                caminho = (r.get("cluster") or "").strip()
                if caminho and caminho not in ("-1", "None"):
                    hierarquia.incluir(arvore, r["video_id"], caminho)
    return {k: list(dict.fromkeys(v)) for k, v in arvore.items()}, divisoes


def retomar_paradas() -> None:
    """
    Projeto hierarquico, depois da regra nova de parada: reabre as caminhadas que
    acabaram porque o cluster não se dividiu (a última linha do CSV delas é
    "fim_da_caminhada" e o motivo não é "homogêneo"). Cada uma volta a pendente,
    no cluster em que parou, com a árvore juntada de todas as fontes, os vídeos que
    ela já assistiu e o nº de rounds; ao ser pega, decide já pela regra nova. Nada
    do que já foi coletado é refeito.
    """
    if not _modo_hier():
        raise SystemExit("--retomar-paradas é do projeto hierarquico (--projeto hierarquico).")
    with estado_travado() as est:
        dias = [int(d) for d, dia in est["dias"].items() if (dia.get("base") or {}).get("divisoes")]
    total = 0
    for d in sorted(dias):
        with estado_travado() as est:
            crits = {c: dict(i) for c, i in est["dias"][str(d)]["criterios"].items()}
        paradas = {}
        for c, info in crits.items():
            if info.get("status") != "feita" or not c.startswith("h_"):
                continue
            linhas = []
            for arq in glob.glob(os.path.join(PASTA, f"caminhada_{PREFIXO}_{d}_{c}_*.csv")):
                with _trava_csv, open(arq, newline="", encoding="utf-8") as f:
                    linhas += list(csv.DictReader(f))
            linhas.sort(key=lambda r: (r.get("timestamp") or "", int(r.get("passo") or 0)))
            if (linhas and linhas[-1].get("escolha_hier") == "fim_da_caminhada"
                    and not (linhas[-1].get("motivo_divisao") or "").startswith("homogêneo")):
                paradas[c] = linhas
        if not paradas:
            continue
        arvore, divisoes = arvore_do_dia(d)
        with estado_travado() as est:
            for c, linhas in paradas.items():
                ult = linhas[-1]
                info = est["dias"][str(d)]["criterios"][c]
                info["inicio"] = {"arvore": arvore, "divisoes": divisoes,
                                  "interesse": ult.get("interesse") or c[2:],
                                  "assistidos": list(dict.fromkeys(r["video_id"] for r in linhas)),
                                  "lote": int(ult.get("lote") or 1),
                                  "rounds_feitos": max(int(r.get("passo") or 0) for r in linhas),
                                  "lotes_sem_divisao": 0, "reavaliar": True}
                info.update(status="pendente", perfil=None)
                info.setdefault("reaberta_em", []).append(agora())
                tela(f"Dia {d}, {c}: reaberta no cluster {info['inicio']['interesse']} "
                     f"({len(arvore.get(info['inicio']['interesse'], []))} vídeos; parou por: "
                     f"{ult.get('motivo_divisao') or '?'}).")
                total += 1
        for c in paradas:
            if c not in CRITERIOS:
                CRITERIOS.append(c)
        _ordenar_criterios()
    tela(f"{total} caminhada(s) reaberta(s)." if total else "Nenhuma caminhada parada por não dividir.")


def estender() -> None:
    """
    Depois de AUMENTAR META_ASSISTIDO_SECS: reabre as caminhadas concluídas com
    menos vídeo assistido, para continuarem de onde pararam até a nova meta.
    """
    with open(ESTADO_PATH, encoding="utf-8") as f:
        est = json.load(f)
    alvos = []
    for d, dia in est["dias"].items():
        for c, info in dia["criterios"].items():
            if info["status"] == "feita" and info.get("perfil"):
                total = assistido_no_csv({"dia": d, "criterio": c}, info["perfil"])
                if total < META_ASSISTIDO_SECS:
                    alvos.append((d, c, info["perfil"], total))
    meta_h = META_ASSISTIDO_SECS / 3600
    if not alvos:
        print(f"Nenhuma caminhada concluída com menos de {meta_h:.0f} h de vídeo.")
        return
    for d, c, perfil, total in alvos:
        print(f"Dia {d}, critério {c}, {perfil}: {total / 3600:.1f} h -> continua até {meta_h:.0f} h.")
        retomar(d, c, perfil)


def configurar_projeto(nome: str) -> None:
    """Troca TODAS as configurações que dependem do projeto (chamar antes de tudo)."""
    global PROJETO, CHAVE_CAMINHADA, PREFIXO, PASTA, ESTADO_PATH, TRACKER_CSV, SEMENTES_CSV
    global LOG_DIR, SCREENSHOTS_DIR, COMPLETO_LOG, TEMPOS_CSV, SUBSTITUICOES_CSV
    global TERMO_BUSCA, CRITERIOS, FOCO, IDIOMAS, FILTRAR_PORTUGUES
    cfg = PROJETOS[nome]
    PROJETO, CHAVE_CAMINHADA, PREFIXO, PASTA = nome, cfg["chave"], cfg["prefixo"], cfg["pasta"]
    ESTADO_PATH = os.path.join(PASTA, "estado.json")
    TRACKER_CSV = os.path.join(PASTA, f"tracker_{PREFIXO}.csv")
    SEMENTES_CSV = os.path.join(PASTA, f"sementes_{PREFIXO}.csv")
    SUBSTITUICOES_CSV = os.path.join(PASTA, f"substituicoes_{PREFIXO}.csv")
    TEMPOS_CSV = os.path.join(PASTA, "tempos.csv")
    LOG_DIR = os.path.join(PASTA, "logs")
    COMPLETO_LOG = os.path.join(LOG_DIR, "completo.log")
    SCREENSHOTS_DIR = os.path.join(PASTA, "screenshots")
    TERMO_BUSCA = cfg["termo"]
    CRITERIOS, FOCO = list(cfg["criterios"]), list(cfg["foco"])
    if cfg.get("modo") in ("clusters", "hierarquico", "dynamic"):   # critérios criados pelas redes de cada dia
        CRITERIOS = _criterios_do_estado()
        _ordenar_criterios()
    IDIOMAS, FILTRAR_PORTUGUES = cfg["idiomas"], cfg["filtrar_idioma"]


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--projeto", choices=list(PROJETOS), default="eleicoes",
                        help="eleicoes (padrão) ou feminismo: pasta, sementes, critérios e "
                             "caminhadas separados; as contas são as mesmas")
    parser.add_argument("--perfis", nargs="+", metavar="PERFIL",
                        help="só estes perfis rodam (ex.: para testar uma conta num proxy)")
    parser.add_argument("--workers", type=int, default=None,
                        help=f"caminhadas em paralelo (padrão: o do projeto, ou {N_WORKERS})")
    parser.add_argument("--status", action="store_true")
    parser.add_argument("--zerar", action="store_true",
                        help="recomeça do zero (move eleitoral/ para um backup e libera os perfis)")
    parser.add_argument("--manter-rede-inicial", action="store_true",
                        help="com --zerar (projeto dynamic): reaproveita a rede inicial de cada semente "
                             "(raiz, homes, países) e refaz só a clusterização")
    parser.add_argument("--retomar", nargs=3, metavar=("DIA", "CRITERIO", "PERFIL"),
                        help="retoma uma caminhada abandonada (ex.: --retomar 1 2 conta5)")
    parser.add_argument("--retomar-paradas", action="store_true",
                        help="projeto hierarquico: reabre as caminhadas que acabaram porque o "
                             "cluster não se dividiu (seguem de onde pararam, com a regra nova)")
    parser.add_argument("--estender", action="store_true",
                        help="depois de aumentar META_ASSISTIDO_SECS: reabre as caminhadas "
                             "já concluídas")
    parser.add_argument("--criterios", nargs="+", metavar="CRIT",
                        choices=sorted({c for cfg in PROJETOS.values() for c in cfg["criterios"]}),
                        help="só roda estes critérios; as caminhadas dos outros ficam "
                             "pausadas (padrão: FOCO, hoje 3 e 4; todos: --criterios 1 2 3 4)")
    parser.add_argument("--janelas-visiveis", action="store_true",
                        help="não minimiza as janelas do Chrome (ficam na frente)")
    parser.add_argument("--detalhado", action="store_true",
                        help="mostra no terminal tudo o que vai para o log (cada vídeo, cada coleta, "
                             "o reagrupamento, as direções), com [caminhada] na frente")
    parser.add_argument("--automatico", action="store_true",
                        help="não mostra o menu de escolha: as regras escolhem sempre")
    parser.add_argument("--liberar", metavar="PERFIL",
                        help="tira a caminhada do perfil e devolve o critério à fila "
                             "(ex.: --liberar conta2)")
    args = parser.parse_args()
    configurar_projeto(args.projeto)                   # antes de tudo: pastas, critérios...
    if args.perfis:                                    # só estes perfis; uma thread por perfil
        SO_PERFIS.update(args.perfis)
        if args.workers is None:
            args.workers = len(args.perfis)
        tela(f"Só os perfis: {', '.join(args.perfis)}.")
    if args.workers is None:
        args.workers = PROJETOS[PROJETO].get("workers", N_WORKERS)
    if args.criterios and not set(args.criterios) <= set(CRITERIOS):
        parser.error(f"o projeto {PROJETO} tem os critérios {', '.join(CRITERIOS)}")
    if args.liberar:
        liberar(args.liberar)
        return
    global FOCO, ESPERA_ESCOLHA_SECS, DETALHADO, MINIMIZAR_JANELAS
    if args.janelas_visiveis:
        MINIMIZAR_JANELAS = False
    import prefetch_eleicoes
    prefetch_eleicoes.MINIMIZAR = coletor_rapido.MINIMIZAR = browser_session.MINIMIZAR = MINIMIZAR_JANELAS
    if args.detalhado:
        DETALHADO = True
        coletor_rapido.DETALHADO = True
    if args.automatico:
        ESPERA_ESCOLHA_SECS = 0
    if args.criterios:
        FOCO = list(args.criterios)
    precisa = [c for c in _alvo() if c in ESPEC_REDE
               and (ESPEC_REDE[c][0] == "cluster" or ESPEC_REDE[c][2] == "axelrod")]
    if precisa and importlib.util.find_spec("networkx") is None:
        # agrupamento dos critérios de rede (votante.agrupar)
        raise SystemExit(f"Os critérios {', '.join(precisa)} precisam do networkx: "
                         f"pip install networkx")
    if args.estender:
        estender()
        return
    if args.retomar_paradas:
        retomar_paradas()
        return
    if args.retomar:
        retomar(*args.retomar)
        return
    if args.status:
        mostrar_status()
        return
    if args.manter_rede_inicial and not args.zerar:
        print("--manter-rede-inicial só vale junto com --zerar.")
        return
    if args.zerar:
        zerar(args.manter_rede_inicial)
        return

    os.makedirs(LOG_DIR, exist_ok=True)
    sys.stdout = sys.stderr = _SaidaSilenciosa()       # o resto vai só para logs/completo.log
    modelos.avisar = tela                              # downloads de modelos aparecem no terminal
    memoria.avisar = tela                              # esperas por memória aparecem no terminal
    memoria.parar = PARAR                              # e desistem quando o programa encerra
    # Navegadores que sobraram de uma execução que não fechou direito: ficam logados
    # e trocando cookies sozinhos (o Google pode derrubar o login) e gastam memória
    sobras = fechar_navegadores_orfaos()
    if sobras:
        tela(f"Fechei {sobras} processo(s) de navegador que tinham sobrado da última execução.")
    if MINIMIZAR_JANELAS:                               # minimiza as janelas que aparecerem
        import account_cookies
        account_cookies.iniciar_vigia_janelas(PARAR, avisar=tela)
    iniciar_monitor_recursos(PARAR)

    # Terminal fechado (SIGHUP) ou kill (SIGTERM): o mesmo encerramento do Ctrl+C
    def _como_ctrl_c(sinal, quadro):
        raise KeyboardInterrupt()
    for sinal in (signal.SIGHUP, signal.SIGTERM):
        signal.signal(sinal, _como_ctrl_c)
    import logging
    for h in logging.getLogger().handlers + logging.getLogger("huggingface_hub").handlers:
        if hasattr(h, "setStream"):
            h.setStream(sys.stderr)                    # avisos do Hugging Face também vão para o log
    tela(f"Caminhadas ({PROJETO}, busca \"{TERMO_BUSCA}\"): {args.workers} em paralelo. "
         f"Detalhes em {COMPLETO_LOG}.")
    if FOCO:
        tela(f"Foco: só critérios {', '.join(_alvo())} (os outros ficam pausados nos perfis).")
    texto_traducao.registrar_versao()
    tela(f"Tradução: versão {texto_traducao.VERSAO} (glossario.py).")
    reconciliar_estado()
    workers = [Worker(i + 1) for i in range(args.workers)]
    try:
        for i, w in enumerate(workers):
            w.start()
            if i < len(workers) - 1:
                time.sleep(30)                  # não abre tudo ao mesmo tempo
        while any(w.is_alive() for w in workers):
            for w in workers:
                w.join(timeout=1)
    except KeyboardInterrupt:
        tela("Encerrando: as caminhadas salvam o progresso e os cookies e fecham os navegadores "
             "(pode levar até um minuto)...")
        PARAR.set()
        # Os navegadores não recebem o Ctrl+C (account_cookies._fora_do_ctrl_c): cada
        # caminhada grava os cookies atuais e fecha o seu. Um 2º Ctrl+C não interrompe isso
        while any(w.is_alive() for w in workers):
            try:
                for w in workers:
                    w.join(timeout=1)
            except KeyboardInterrupt:
                tela("Espere: ainda gravando os cookies e fechando os navegadores...")
    # Rede de segurança: nenhum navegador fica aberto depois que o programa sai
    fechar_navegadores_orfaos()
    # Sai sem a limpeza normal do Python: com o avaliador (thread de fundo) no meio
    # de uma inferência, a limpeza do torch aborta com "core dumped"
    sys.__stdout__.flush()
    os._exit(0)


if __name__ == "__main__":
    main()