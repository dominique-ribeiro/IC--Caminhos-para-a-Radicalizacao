# -*- coding: utf-8 -*-
"""
test_visibility.py

Abre um vídeo e imprime a cada 2 segundos:
  - visibilityState: "visible" ou "hidden" (como o Chrome enxerga a página)
  - tempo do vídeo: se continua subindo, o vídeo está tocando de verdade

Durante o teste (~2 min), faça nesta ordem:
  1. Deixe a janela visível          -> esperado: visible, tempo subindo
  2. Cubra a janela com o terminal   -> é isso que queremos descobrir
  3. Minimize a janela               -> controle: deve virar hidden
  4. Volte a janela ao normal

Não precisa de login: a visibilidade não depende da conta.
"""

import os, sys; sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # code/
import caminhos  # noqa: E402,F401  (pastas do código no import; os dados em data_pure/)
import time

import undetected_chromedriver as uc

CHROME_VERSION_MAIN = 150
VIDEO_URL = "https://www.youtube.com/watch?v=Fsl5T3n9F8w"

JS = """
var v = document.querySelector('#movie_player video') || document.querySelector('video');
return [document.visibilityState, v ? v.currentTime : null, v ? v.paused : null];
"""

driver = uc.Chrome(version_main=CHROME_VERSION_MAIN, use_subprocess=True)
try:
    driver.get(VIDEO_URL)
    time.sleep(5)
    driver.execute_script(
        "var v = document.querySelector('#movie_player video'); if (v) { v.muted = true; v.play(); }"
    )

    for _ in range(60):
        estado, tempo, pausado = driver.execute_script(JS)
        tempo_txt = f"{tempo:7.1f}s" if tempo is not None else "sem vídeo"
        print(f"{time.strftime('%H:%M:%S')}  {estado:8}  tempo do vídeo: {tempo_txt}  pausado: {pausado}")
        time.sleep(2)
finally:
    driver.quit()