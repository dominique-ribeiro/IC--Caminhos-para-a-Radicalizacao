# -*- coding: utf-8 -*-
"""
grading.py: notas das transcrições dos vídeos das caminhadas do projeto clusters
(só a pasta de agora, sem os backups).

Para cada vídeo:
  1. a transcrição: do cache (transcripts/); faltando, do painel "Mostrar
     transcrição" do YouTube, num Chrome anônimo SEM login (não mexe nas contas das
     caminhadas); com --whisper, se o YouTube não tem transcrição, baixa o áudio
     só dos 3 minutos usados (yt-dlp, sem login) e transcreve com o Whisper;
  2. três trechos: o 1º minuto, o minuto do meio e o último minuto, cada um com
     até PALAVRAS_POR_TRECHO palavras (vídeo de até 3 min: a transcrição em 3
     partes iguais);
  3. as notas de caracteristicas.py, em cada trecho e nos três juntos:
       moral (5)      MFormer: care, fairness, loyalty, authority, sanctity
       emotions (7)   anger, disgust, fear, joy, neutral, sadness, surprise
       hate (6)       sexism, racism, disability, sexual_orientation, religion, origin
       offensive (7)  toxicity, severe_toxicity, obscene, identity_attack, insult,
                      threat, sexual_explicit
       personal (4)   fração das palavras que são I / you / we / they
     (os modelos são em inglês: transcrição em outra língua fica sem nota, com o motivo).

Saída: clusters/notas_transcricoes.csv, 4 linhas por vídeo (parte = inicio, meio,
fim, total), com o vídeo, as caminhadas que o assistiram, a fonte e a língua da
transcrição, as palavras de cada parte e as 29 notas. As notas ficam guardadas em
clusters/notas_transcricoes.jsonl conforme saem: parando no meio (Ctrl+C ou o
terminal fechado), o CSV é gravado com o que já tem e rodar de novo continua.

Uso (de qualquer pasta):
    python3 grading.py                 # os vídeos ASSISTIDOS pelas caminhadas
    python3 grading.py --todos         # + todos os candidatos considerados e as redes iniciais
    python3 grading.py --whisper       # sem transcrição no YouTube: Whisper nos 3 minutos
    python3 grading.py --sem-buscar    # só o que já está no cache (sem abrir navegador)
"""

import os, sys; sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # code/
import caminhos  # noqa: E402,F401  (pastas do código no import; os dados em data_pure/)
import csv
import glob
import json
import os
import random
import re
import signal
import sys
import time
from typing import Dict, List, Optional

import caracteristicas
import transcripts

PASTA = "clusters"
SAIDA = os.path.join(PASTA, "notas_transcricoes.csv")
NOTAS = os.path.join(PASTA, "notas_transcricoes.jsonl")
PALAVRAS_POR_TRECHO = 200
TEMAS = ["moral", "emotions", "hate", "offensive", "personal"]
PARTES = ["inicio", "meio", "fim"]
# muda quando a conta muda: notas antigas com outra assinatura são refeitas
ASSINATURA = f"3min:inicio,meio,fim:{PALAVRAS_POR_TRECHO}palavras:{','.join(TEMAS)}"
REINICIAR_NAVEGADOR_A_CADA = 40


# ---------------------------------------------------------------- os vídeos
def videos_das_caminhadas(todos: bool):
    """{vídeo: {"titulo", "canal", "duracao", "caminhadas"}}: os assistidos (e, com todos, o resto)."""
    info: Dict[str, Dict] = {}

    def anotar(v, r, caminhada=None):
        d = info.setdefault(v, {"titulo": "", "canal": "", "duracao": None, "caminhadas": []})
        d["titulo"] = d["titulo"] or r.get("titulo") or ""
        d["canal"] = d["canal"] or r.get("canal") or ""
        if d["duracao"] is None and r.get("duracao") not in (None, ""):
            try:
                d["duracao"] = float(r["duracao"])
            except ValueError:
                pass
        if caminhada and caminhada not in d["caminhadas"]:
            d["caminhadas"].append(caminhada)
    for arq in sorted(glob.glob(os.path.join(PASTA, "*.csv"))):
        nome = os.path.basename(arq)
        if nome in (os.path.basename(SAIDA),):
            continue
        with open(arq, newline="", encoding="utf-8") as f:
            linhas = list(csv.DictReader(f))
        m = re.match(r"^caminhada_.+?_(\d+)_(cluster_interest_[\d.]+)(?:_\d+)*_[^_]+\.csv$", nome)
        if m:
            for r in linhas:
                if r.get("video_id"):
                    anotar(r["video_id"], r, f"dia {m.group(1)} {m.group(2)}")
        elif todos and nome.startswith("recomendacoes_"):
            for r in linhas:
                if r.get("video_id") and (r.get("considerado") or "").lower() == "true":
                    anotar(r["video_id"], r)
        elif nome.startswith(("recomendacoes_", "homePage_")):
            for r in linhas:                       # só para títulos / durações dos assistidos
                if r.get("video_id") in info:
                    anotar(r["video_id"], r)
    if todos:
        with open(os.path.join(PASTA, "estado.json"), encoding="utf-8") as f:
            for dia in json.load(f).get("dias", {}).values():
                for v in (dia.get("base") or {}).get("videos", []):
                    info.setdefault(v, {"titulo": "", "canal": "", "duracao": None, "caminhadas": []})
    return info


# ---------------------------------------------------------------- os trechos
def ingles(tr: Dict) -> bool:
    lingua = str(tr.get("language_code") or "").lower()
    return not lingua or lingua.startswith("en") or "english" in lingua or "inglês" in lingua


def janelas(dur: float) -> List[List[float]]:
    """[início, fim] do 1º minuto, do minuto do meio e do último minuto."""
    meio = max(0.0, dur / 2 - 30)
    return [[0.0, min(60.0, dur)], [meio, meio + 60], [max(0.0, dur - 60), dur]]


def trechos(tr: Dict, dur: Optional[float]) -> List[str]:
    """Os 3 trechos (até PALAVRAS_POR_TRECHO palavras cada)."""
    segs = tr.get("segments") or []
    if not segs:
        return ["", "", ""]
    fim_fala = max(s["start"] + float(s.get("duration") or 0) for s in segs)
    dur = dur or fim_fala
    if dur <= 180:                                   # vídeo curto: 3 partes iguais
        palavras = transcripts.transcript_text(tr).split()
        n = len(palavras)
        cortes = [palavras[0:n // 3], palavras[n // 3:2 * n // 3], palavras[2 * n // 3:]]
        return [" ".join(c[:PALAVRAS_POR_TRECHO]) for c in cortes]
    out = []
    for ini, fim in janelas(dur):
        texto = " ".join(s["text"] for s in segs if ini <= s["start"] < fim)
        out.append(" ".join(texto.split()[:PALAVRAS_POR_TRECHO]))
    return out


def notas(partes: List[str]) -> Dict[str, Optional[List[float]]]:
    """{"<parte>/<tema>": vetor} para cada parte e para o total (as 3 juntas)."""
    out = {}
    for nome, textos in list(zip(PARTES, [[p] for p in partes])) + [("total", partes)]:
        for tema in TEMAS:
            out[f"{nome}/{tema}"] = caracteristicas.vetor(tema, textos)
    return out


# ---------------------------------------------------------------- buscar transcrições
class Buscador:
    """Chrome anônimo sem login, reaproveitado; reinicia de tempos em tempos."""

    def __init__(self):
        self.driver, self.n = None, 0

    def transcricao(self, vid: str) -> Optional[Dict]:
        from browser_session import safe_get, shutdown_session
        from fetch_reference_transcripts import _start_browser
        if self.driver is None or self.n >= REINICIAR_NAVEGADOR_A_CADA:
            self.fechar()
            self.driver, self.n = _start_browser(), 0
        self.n += 1
        try:
            safe_get(self.driver, f"https://www.youtube.com/watch?v={vid}")
            time.sleep(random.uniform(3.0, 5.0))
            try:
                self.driver.execute_script("var v=document.querySelector('#movie_player video');"
                                           "if (v) { v.muted = true; v.pause(); }")
            except Exception:
                pass
            return transcripts.get_transcript_from_page(self.driver, vid)
        except Exception as e:
            print(f"  {vid}: não li a transcrição ({type(e).__name__}); reiniciando o navegador.")
            try:
                shutdown_session(self.driver)
            except Exception:
                pass
            self.driver = None
            return None

    def fechar(self):
        if self.driver is not None:
            from browser_session import shutdown_session
            try:
                shutdown_session(self.driver)
            except Exception:
                pass
            self.driver = None


def whisper(vid: str, dur: Optional[float]) -> Optional[Dict]:
    """Sem transcrição no YouTube: só os 3 minutos usados, baixados e transcritos com o Whisper."""
    import modelos
    pedacos = janelas(dur) if dur and dur > 180 else None
    if not transcripts.baixar_audio(vid, pedacos):
        return None
    try:
        baixados = transcripts.audios_baixados(vid)
        if pedacos and all(inicio is not None for inicio, _ in baixados):
            segs, idioma = modelos.transcrever_pedacos(baixados)
        else:
            segs, idioma = modelos.transcrever(transcripts.audio_baixado(vid), pedacos)
        dados = transcripts.salvar_whisper(vid, segs, idioma, modelos.WHISPER_REPO, pedacos)
    finally:
        transcripts.apagar_audios(vid)
    return dados if dados.get("available") else None


# ---------------------------------------------------------------- tudo
class Parar(Exception):
    pass


def _parar(sinal, quadro):
    raise Parar()


def main():
    args = sys.argv[1:]
    todos, usar_whisper, buscar = "--todos" in args, "--whisper" in args, "--sem-buscar" not in args
    info = videos_das_caminhadas(todos)
    feitos: Dict[str, Dict] = {}
    if os.path.isfile(NOTAS):
        with open(NOTAS, encoding="utf-8") as f:
            for linha in f:
                try:
                    r = json.loads(linha)
                except ValueError:
                    continue
                if r.get("assinatura") == ASSINATURA:
                    feitos[r["video_id"]] = r
    faltam = [v for v in info if v not in feitos]
    print(f"{len(info)} vídeos ({'assistidos + candidatos + redes iniciais' if todos else 'assistidos'}); "
          f"{len(feitos)} já com nota; {len(faltam)} por fazer. (Ctrl+C para parar: nada se perde)")
    if faltam:
        import modelos
        modelos.preparar(sorted({m for t in TEMAS for m in caracteristicas.MODELOS[t]}))
    for sinal in (signal.SIGTERM, getattr(signal, "SIGHUP", None)):
        if sinal is not None:
            signal.signal(sinal, _parar)
    buscador = Buscador()
    pendentes: Dict[str, Dict] = {}
    t0 = time.time()
    try:
        with open(NOTAS, "a", encoding="utf-8") as f:
            for i, v in enumerate(faltam, 1):
                d = info[v]
                tr = transcripts.load_cached(v)
                if (tr is None or not tr.get("available")) and buscar:
                    tr = buscador.transcricao(v) or tr
                if (tr is None or not tr.get("available")) and usar_whisper:
                    tr = whisper(v, d["duracao"]) or tr
                r = {"video_id": v, "assinatura": ASSINATURA, "fonte": None, "idioma": None,
                     "palavras": None, "notas": None, "motivo": None}
                if tr is None:
                    # ainda sem transcrição (não buscada, ou a leitura falhou): NÃO fica guardado,
                    # a próxima vez tenta de novo; no CSV aparece como pendente
                    pendentes[v] = dict(r, motivo="pendente: sem transcrição no cache (rode sem --sem-buscar)"
                                        if not buscar else "pendente: a transcrição não foi lida; rode de novo")
                    print(f"  {i}/{len(faltam)} {(d['titulo'] or v)[:55]}: {pendentes[v]['motivo']}", flush=True)
                    continue
                elif not tr.get("available"):
                    r["motivo"] = f"sem transcrição ({tr.get('reason') or tr.get('source')})"
                elif not ingles(tr):
                    r.update(fonte=tr.get("source"), idioma=tr.get("language_code"),
                             motivo=f"transcrição em outra língua ({tr.get('language_code')})")
                else:
                    partes = trechos(tr, d["duracao"])
                    r.update(fonte=tr.get("source"), idioma=tr.get("language_code"),
                             palavras=[len(p.split()) for p in partes])
                    if not any(partes):
                        r["motivo"] = "transcrição vazia nos 3 trechos"
                    else:
                        r["notas"] = notas(partes)
                f.write(json.dumps(r, ensure_ascii=False) + "\n")
                f.flush()
                os.fsync(f.fileno())
                feitos[v] = r
                ritmo = i / max(1e-9, time.time() - t0)
                print(f"  {i}/{len(faltam)} {(d['titulo'] or v)[:55]}: "
                      f"{'notas ok' if r['notas'] else r['motivo']} "
                      f"(faltam ~{(len(faltam) - i) / ritmo / 60:.0f} min)", flush=True)
    except (KeyboardInterrupt, Parar):
        print(f"\nParado: {len(feitos)} vídeos com o resultado guardado; rode de novo para continuar.")
    except BaseException:
        print(f"\nERRO: parou no meio; {len(feitos)} vídeos com o resultado guardado. Gravando o CSV...")
        raise                                    # o erro aparece depois do CSV gravado (finally)
    finally:
        buscador.fechar()
        escrever_csv(info, {**pendentes, **feitos})       # o CSV sai em qualquer caso


def escrever_csv(info: Dict[str, Dict], feitos: Dict[str, Dict]) -> None:
    colunas_notas = [f"{t}_{n}" for t in TEMAS for n in caracteristicas.NOMES[t]]
    cab = (["video_id", "titulo", "canal", "duracao", "caminhadas", "fonte_transcricao", "idioma",
            "parte", "palavras", "motivo_sem_nota"] + colunas_notas)
    n_ok = 0
    with open(SAIDA, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(cab)
        for v, d in info.items():
            r = feitos.get(v)
            if r is None:
                continue
            n_ok += bool(r.get("notas"))
            for k, parte in enumerate(PARTES + ["total"]):
                pal = r.get("palavras")
                palavras = (sum(pal) if parte == "total" else pal[k]) if pal else None
                valores = []
                for t in TEMAS:
                    vet = (r.get("notas") or {}).get(f"{parte}/{t}")
                    valores += [round(x, 5) for x in vet] if vet else [""] * len(caracteristicas.NOMES[t])
                w.writerow([v, d["titulo"], d["canal"], d["duracao"], " | ".join(d["caminhadas"]),
                            r.get("fonte"), r.get("idioma"), parte, palavras, r.get("motivo")] + valores)
    n_pend = sum(1 for r in feitos.values() if str(r.get("motivo") or "").startswith("pendente"))
    print(f"CSV: {SAIDA} ({len(feitos) - n_pend} de {len(info)} vídeos processados; {n_ok} com notas"
          + (f"; {n_pend} pendentes" if n_pend else "") + ")")


if __name__ == "__main__":
    main()
