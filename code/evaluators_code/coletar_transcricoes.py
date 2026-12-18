# -*- coding: utf-8 -*-
"""
coletar_transcricoes.py

Busca as transcrições que JÁ EXISTEM no YouTube (legenda manual ou automática)
de todos os vídeos do grafo dinâmico, lendo o painel "Show transcript" da
página (transcripts.get_transcript_from_page). Não usa o Whisper: o que ficar
sem transcrição é listado no fim, para decidir depois.

- Cada vídeo vira data_pure/transcripts/<video_id>.json (o mesmo cache do resto
  do projeto; formato em transcripts.py). O painel traz a transcrição INTEIRA
  de uma vez, com o tempo de cada trecho.
- Chrome anônimo, sem login e sem janela (headless): não mexe no histórico das
  contas nem aparece na tela. Use --janelas para ver o que ele faz.
- O que já está no cache não é aberto de novo (pode interromper e rodar de novo).
  --tentar-de-novo reabre os que a página disse não ter transcrição.
- Se o YouTube pedir verificação de robô: o navegador fecha, espera
  --pausa-robo minutos e volta; 3 vezes seguidas, aquele navegador desiste.

Ordem: os vídeos na ordem em que entraram no grafo (estado.json, todos os dias
ou só --dia), depois os que ainda esperam comentaristas.

Uso:
  python3 evaluators_code/coletar_transcricoes.py
  python3 evaluators_code/coletar_transcricoes.py --navegadores 2     # 2 em paralelo
  python3 evaluators_code/coletar_transcricoes.py --dia 1 --max 200   # teste curto
  python3 evaluators_code/coletar_transcricoes.py --resumo            # só conta o que há
"""

import os, sys; sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # code/
import caminhos  # noqa: E402,F401  (pastas do código no import; os dados em data_pure/)
import argparse
import csv
import json
import random
import threading
import time
from collections import Counter
from datetime import datetime

import transcripts as T

ap = argparse.ArgumentParser()
ap.add_argument("--pasta", default="dynamic", help="a pasta do projeto em data_pure/")
ap.add_argument("--dia", help="só os vídeos deste dia (padrão: todos)")
ap.add_argument("--navegadores", type=int, default=1, help="navegadores em paralelo (padrão 1)")
ap.add_argument("--max", type=int, default=0, help="no máximo N vídeos nesta rodada (0 = todos)")
ap.add_argument("--tentar-de-novo", action="store_true",
                help="reabre os vídeos em que a página disse não ter transcrição")
ap.add_argument("--janelas", action="store_true", help="navegador com janela (padrão: headless)")
ap.add_argument("--pausa-robo", type=float, default=20, help="minutos de espera se pedir verificação de robô")
ap.add_argument("--resumo", action="store_true", help="só mostra quantos têm / não têm transcrição")
args = ap.parse_args()

ESPERA_PAGINA = (3.0, 5.0)      # depois de abrir o vídeo, antes de procurar o painel
PAUSA_ENTRE = (2.0, 5.0)        # entre um vídeo e o próximo
REINICIAR_A_CADA = 40           # reinicia o navegador a cada ~40 vídeos (± 10)
ROBO_SEGUIDOS_MAX = 3
FALHAS_SEGUIDAS_MAX = 8
PENDENTES_WHISPER = os.path.join(T.TRANSCRIPTS_DIR, "sem_transcricao_youtube.csv")


def hora():
    return datetime.now().strftime("%H:%M:%S")


def videos_do_grafo():
    with open(os.path.join(args.pasta, "estado.json"), encoding="utf-8") as f:
        est = json.load(f)
    dias = [d for d, x in est.get("dias", {}).items() if x.get("dinamico")]
    if args.dia:
        if args.dia not in dias:
            sys.exit(f"o dia {args.dia} não tem caminhada dinâmica (dias: {', '.join(sorted(dias, key=int))})")
        dias = [args.dia]
    ids = []
    for d in sorted(dias, key=int):
        E = est["dias"][d]["dinamico"]
        ids += list(E.get("ordem", [])) + [p if isinstance(p, str) else p.get("video", "")
                                           for p in E.get("pendentes", [])]
    return [v for v in dict.fromkeys(ids) if v]


def situacao(v):
    c = T.load_cached(v)
    if c is None:
        return "falta"
    if c.get("available"):
        return "tem"
    return "sem"


def precisa(v):
    c = T.load_cached(v)
    if c is None:
        return True
    return (args.tentar_de_novo and not c.get("available")
            and c.get("source", "api") == "page")


def resumo(ids):
    cont = Counter(situacao(v) for v in ids)
    idiomas, geradas = Counter(), Counter()
    sem = []
    for v in ids:
        c = T.load_cached(v)
        if c and c.get("available"):
            idiomas[(c.get("language_code") or "?").split(" ")[0]] += 1
            geradas["automática" if c.get("is_generated") else
                    ("manual" if c.get("is_generated") is False else "?")] += 1
        elif c:
            sem.append((v, c.get("reason", "")))
    print(f"\n{len(ids):,} vídeos no grafo: {cont['tem']:,} com transcrição, "
          f"{cont['sem']:,} sem transcrição no YouTube, {cont['falta']:,} ainda não buscados")
    if idiomas:
        print("  idiomas:", ", ".join(f"{k} {n:,}" for k, n in idiomas.most_common(8)))
        print("  legenda:", ", ".join(f"{k} {n:,}" for k, n in geradas.most_common()))
    if sem:
        motivos = Counter(m for _, m in sem)
        print("  sem transcrição, por motivo:", ", ".join(f"{k or '?'} {n:,}" for k, n in motivos.most_common(6)))
        os.makedirs(T.TRANSCRIPTS_DIR, exist_ok=True)
        with open(PENDENTES_WHISPER, "w", newline="", encoding="utf-8") as f:
            w = csv.writer(f)
            w.writerow(["video_id", "motivo"])
            w.writerows(sem)
        print(f"  lista dos sem transcrição (para o Whisper depois): {os.path.abspath(PENDENTES_WHISPER)}")


class Coletor:
    def __init__(self, fila):
        self.fila = fila
        self.trava = threading.Lock()
        self.feitos = Counter()
        self.parar = threading.Event()
        self.t0 = time.time()
        self.total = len(fila)

    def proximo(self):
        with self.trava:
            while self.fila:
                v = self.fila.pop(0)
                if precisa(v):
                    return v
            return None

    def contar(self, chave):
        with self.trava:
            self.feitos[chave] += 1
            n = sum(self.feitos.values())
        if n % 25 == 0:
            gasto = time.time() - self.t0
            falta = (self.total - n) * gasto / n
            print(f"{hora()} {n:,}/{self.total:,} vídeos ({n / self.total:.0%}); "
                  f"com transcrição {self.feitos['tem']:,}, sem {self.feitos['sem']:,}, "
                  f"falhou {self.feitos['falha']:,}; {3600 * n / gasto:.0f} vídeos/h; "
                  f"falta ~{falta / 3600:.1f} h", flush=True)

    def trabalhador(self, nome):
        from fetch_reference_transcripts import _start_browser, _bot_check
        from browser_session import safe_get
        from account_cookies import _fechar_navegador
        driver, desde, limite = None, 0, REINICIAR_A_CADA
        robo, falhas = 0, 0

        def fechar():
            nonlocal driver
            if driver is not None:
                try:
                    _fechar_navegador(driver)
                except Exception:
                    pass
                driver = None

        try:
            while not self.parar.is_set():
                v = self.proximo()
                if v is None:
                    return
                try:
                    if driver is None or desde >= limite:
                        fechar()
                        driver = _start_browser(headless=not args.janelas)
                        desde, limite = 0, REINICIAR_A_CADA + random.randint(-10, 10)
                    safe_get(driver, f"https://www.youtube.com/watch?v={v}")
                    time.sleep(random.uniform(*ESPERA_PAGINA))
                    desde += 1
                    if _bot_check(driver):
                        robo += 1
                        print(f"{hora()} [{nome}] !!! verificação de robô ({robo}/{ROBO_SEGUIDOS_MAX}); "
                              f"{v} volta para a fila", flush=True)
                        with self.trava:
                            self.fila.insert(0, v)
                        fechar()
                        if robo >= ROBO_SEGUIDOS_MAX:
                            print(f"{hora()} [{nome}] desisti (robô {robo} vezes seguidas).", flush=True)
                            return
                        self.parar.wait(60 * args.pausa_robo)
                        continue
                    robo = 0
                    try:
                        driver.execute_script("var x=document.querySelector('#movie_player video');"
                                              "if(x){x.muted=true;x.pause();}")
                    except Exception:
                        pass
                    r = T.get_transcript_from_page(driver, v, retry_unavailable=True)
                    if r is not None:
                        self.contar("tem")
                    elif T.load_cached(v) is not None and not T.load_cached(v).get("available"):
                        self.contar("sem")
                    else:
                        self.contar("falha")      # nada gravado: tenta de novo numa próxima rodada
                    falhas = 0
                except Exception as e:
                    falhas += 1
                    self.contar("falha")
                    print(f"{hora()} [{nome}] {v}: falha ({type(e).__name__}: {str(e)[:120]}); "
                          f"reinicio o navegador ({falhas}/{FALHAS_SEGUIDAS_MAX})", flush=True)
                    fechar()
                    if falhas >= FALHAS_SEGUIDAS_MAX:
                        print(f"{hora()} [{nome}] desisti ({falhas} falhas seguidas).", flush=True)
                        return
                    time.sleep(10)
                    continue
                time.sleep(random.uniform(*PAUSA_ENTRE))
        finally:
            fechar()


def main():
    ids = videos_do_grafo()
    if args.resumo:
        resumo(ids)
        return
    fila = [v for v in ids if precisa(v)]
    if args.max:
        fila = fila[:args.max]
    print(f"{len(ids):,} vídeos no grafo ({args.pasta}{', dia ' + args.dia if args.dia else ''}); "
          f"{len(fila):,} para buscar com {args.navegadores} navegador(es) "
          f"{'com janela' if args.janelas else 'sem janela'}")
    if not fila:
        resumo(ids)
        return
    c = Coletor(fila)
    ths = [threading.Thread(target=c.trabalhador, args=(f"nav{i + 1}",), daemon=True)
           for i in range(max(1, args.navegadores))]
    for i, t in enumerate(ths):
        t.start()
        time.sleep(5 * (i < len(ths) - 1))          # não abre todos os Chromes no mesmo instante
    try:
        while any(t.is_alive() for t in ths):
            time.sleep(1)
    except KeyboardInterrupt:
        print("\ninterrompido: fechando os navegadores (o que já foi lido está salvo)...")
        c.parar.set()
        for t in ths:
            t.join(timeout=60)
    print(f"\n{hora()} nesta rodada: com transcrição {c.feitos['tem']:,}, sem {c.feitos['sem']:,}, "
          f"falhou {c.feitos['falha']:,} em {(time.time() - c.t0) / 60:.0f} min")
    resumo(ids)


if __name__ == "__main__":
    main()