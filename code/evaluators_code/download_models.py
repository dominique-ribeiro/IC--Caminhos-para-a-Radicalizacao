# -*- coding: utf-8 -*-
"""
download_models.py

Baixa (e confere) todos os modelos do Hugging Face que as análises vão usar,
pensado para internet ruim:

- baixa só o necessário de cada repositório: os pesos em PyTorch (um formato
  só, de preferência .safetensors) + config e tokenizer. Muitos repositórios
  trazem também versões TensorFlow/Flax/ONNX, que dobrariam o download;
- usa o download HTTP comum (desliga o "xet", que falhou com você) e CONTINUA
  de onde parou se a conexão cair: rode de novo quantas vezes precisar;
- tenta de novo sozinho, com espera crescente, quando a rede cai;
- arquivos já completos não são baixados de novo (ficam no cache do Hugging
  Face, ~/.cache/huggingface/hub, o mesmo que os scripts usam).

Uso:
  python3 download_models.py                    # tudo, na ordem de prioridade
  python3 download_models.py moralbert emocao   # só alguns grupos
  python3 download_models.py --list             # mostra grupos, modelos e tamanhos
  python3 download_models.py --check            # carrega cada modelo SEM internet e roda uma frase

Grupos: moralbert, mformer, emocao, zeroshot, odio, traducao, whisper (padrão); zeroshot_large e nllb (opcionais)
"""

import os, sys; sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))  # code/
import caminhos  # noqa: E402,F401  (pastas do código no import; os dados em data_pure/)
import os

# Precisa vir antes de importar huggingface_hub
os.environ.setdefault("HF_HUB_DISABLE_XET", "1")
os.environ.setdefault("HF_HUB_DOWNLOAD_TIMEOUT", "60")
os.environ.setdefault("HF_HUB_ETAG_TIMEOUT", "60")

import argparse
import sys
import time

from huggingface_hub import HfApi, hf_hub_download

MORAL_VALUES = ["care", "harm", "fairness", "cheating", "loyalty", "betrayal",
                "authority", "subversion", "purity", "degradation"]

GRUPOS = {
    # Ordem = prioridade de download
    "moralbert": ["bert-base-uncased"]
                 + [f"vjosap/moralBERT-predict-{v}-in-text" for v in MORAL_VALUES],
    "mformer": [f"joshnguyen/mformer-{f}"
                for f in ["care", "fairness", "loyalty", "authority", "sanctity"]],
    "emocao": ["j-hartmann/emotion-english-distilroberta-base"],
    "zeroshot": ["MoritzLaurer/deberta-v3-base-zeroshot-v2.0"],
    # Tradução pt -> en (caminhada eleitoral; modelos de classificação são em inglês)
    "traducao": ["Helsinki-NLP/opus-mt-ROMANCE-en"],
    # Transcrição de vídeos sem transcrição no YouTube (faster-whisper)
    "whisper": ["Systran/faster-whisper-small"],
    # Discurso de ódio (Vidgen et al., 2021; treino adversarial no Dynabench)
    "odio": ["facebook/roberta-hate-speech-dynabench-r4-target"],
    # Caminhada, critério 3 (linguagem ofensiva) e 4 (preconceito por tipo); TweetEval
    "ofensivo": ["cardiffnlp/twitter-roberta-base-offensive"],
    "preconceito": ["cardiffnlp/twitter-roberta-base-hate-multiclass-latest"],
    # Projeto temas, linguagem ofensiva por tipo (Detoxify "unbiased")
    "toxico": ["unitary/unbiased-toxic-roberta"],
    # Projeto clusters: embeddings dos títulos
    "embedding": ["sentence-transformers/all-MiniLM-L6-v2"],
    # Opcional (não entra no "tudo"): versão grande do zero-shot
    "zeroshot_large": ["MoritzLaurer/deberta-v3-large-zeroshot-v2.0"],
    # Opcional: tradutor NLLB-200 600M (para comparar_traducoes.py; ~2,5 GB)
    "nllb": ["facebook/nllb-200-distilled-600M"],
}
PADRAO = ["moralbert", "mformer", "emocao", "zeroshot", "odio", "ofensivo", "preconceito", "toxico",
          "embedding",
          "traducao", "whisper"]

# Arquivos de config/tokenizer que vale baixar (pequenos)
AUX_EXT = (".json", ".txt", ".model", ".spm")
AUX_SKIP = ("onnx/", "openvino/", "coreml/")

MAX_TENTATIVAS = 30


def escolher_arquivos(arquivos):
    """Pesos em PyTorch (safetensors, senão .bin; model.bin do faster-whisper) + auxiliares."""
    arquivos = [a for a in arquivos if not a.startswith(AUX_SKIP)]
    pesos = [a for a in arquivos if a.endswith(".safetensors")]
    if not pesos:
        pesos = [a for a in arquivos if a.startswith("pytorch_model") and a.endswith(".bin")]
    if not pesos:
        pesos = [a for a in arquivos if a == "model.bin"]
    aux = [a for a in arquivos if a.endswith(AUX_EXT) and "/" not in a]
    return aux + pesos


def com_tentativas(func, descricao):
    espera = 5
    for tentativa in range(1, MAX_TENTATIVAS + 1):
        try:
            return func()
        except KeyboardInterrupt:
            raise
        except Exception as e:
            print(f"    falhou ({type(e).__name__}: {str(e)[:120]}); "
                  f"tentativa {tentativa}/{MAX_TENTATIVAS}, esperando {espera}s...")
            time.sleep(espera)
            espera = min(espera * 2, 300)
    raise RuntimeError(f"Desisti de {descricao} depois de {MAX_TENTATIVAS} tentativas.")


def info_repo(api, repo):
    """Lista de (arquivo, tamanho) do repositório."""
    info = com_tentativas(lambda: api.model_info(repo, files_metadata=True), f"listar {repo}")
    return {s.rfilename: (s.size or 0) for s in info.siblings}


def baixar(api, repo):
    tamanhos = info_repo(api, repo)
    arquivos = escolher_arquivos(list(tamanhos))
    total = sum(tamanhos[a] for a in arquivos)
    print(f"\n== {repo}  ({total / 1e6:.0f} MB, {len(arquivos)} arquivos)")
    for a in arquivos:
        print(f"  {a} ({tamanhos[a] / 1e6:.1f} MB)")
        com_tentativas(lambda a=a: hf_hub_download(repo, a), f"baixar {repo}/{a}")
    return total


def listar(api, grupos):
    for g in grupos:
        print(f"\n[{g}]")
        for repo in GRUPOS[g]:
            try:
                tam = info_repo(api, repo)
                total = sum(tam[a] for a in escolher_arquivos(list(tam)))
                print(f"  {repo:55s} {total / 1e6:7.0f} MB")
            except Exception as e:
                print(f"  {repo:55s} erro: {e}")


# ---------------------------------------------------------------------------
# Conferência offline: carrega e roda uma frase
# ---------------------------------------------------------------------------

FRASE = ("They betrayed our nation and must be punished; we will protect our families "
         "and defend the sacred traditions of our people.")


def checar(grupos):
    os.environ["HF_HUB_OFFLINE"] = "1"           # garante que nada vem da internet
    import torch
    from transformers import AutoModelForSequenceClassification, AutoTokenizer, pipeline
    torch.set_grad_enabled(False)

    ok = True
    for g in grupos:
        print(f"\n[{g}]")
        for repo in GRUPOS[g]:
            try:
                if g == "moralbert":
                    if repo == "bert-base-uncased":
                        continue
                    import copy
                    from transformers import AutoModel
                    from moralbert_score import MyModel, predict
                    tok = AutoTokenizer.from_pretrained("bert-base-uncased")
                    base = AutoModel.from_pretrained("bert-base-uncased")
                    m = MyModel.from_pretrained(repo, bert_model=copy.deepcopy(base)).eval()
                    saida = f"p = {predict(m, tok, [FRASE])[0]:.2f}"
                elif g == "nllb":
                    from transformers import AutoModelForSeq2SeqLM
                    tok = AutoTokenizer.from_pretrained(repo, src_lang="por_Latn")
                    m = AutoModelForSeq2SeqLM.from_pretrained(repo).eval()
                    enc = tok(["Eles traíram a nação e vão pagar por isso nas eleições."],
                              return_tensors="pt")
                    saida = tok.batch_decode(m.generate(
                        **enc, forced_bos_token_id=tok.convert_tokens_to_ids("eng_Latn")),
                        skip_special_tokens=True)[0]
                elif g == "traducao":
                    import modelos
                    saida = modelos.traduzir("Eles traíram a nação e vão pagar por isso nas eleições.")
                elif g == "whisper":
                    import modelos
                    modelos.preparar(["whisper"])
                    saida = "carregado"
                elif g.startswith("zeroshot"):
                    clf = pipeline("zero-shot-classification", model=repo)
                    r = clf(FRASE, candidate_labels=["politics", "sports", "health", "economy"])
                    saida = " ".join(f"{l}={s:.2f}" for l, s in zip(r["labels"], r["scores"]))
                else:
                    tok = AutoTokenizer.from_pretrained(repo)
                    m = AutoModelForSequenceClassification.from_pretrained(repo).eval()
                    probs = torch.softmax(m(**tok(FRASE, return_tensors="pt")).logits, -1)[0]
                    rotulos = m.config.id2label
                    top = sorted(range(len(probs)), key=lambda i: -probs[i])[:3]
                    saida = " ".join(f"{rotulos[i]}={probs[i]:.2f}" for i in top)
                print(f"  OK   {repo:50s} {saida}")
            except Exception as e:
                ok = False
                print(f"  FALTA {repo:50s} {type(e).__name__}: {str(e)[:100]}")
    print("\nTudo certo." if ok else "\nAlgum modelo falhou: rode o download de novo para os grupos com FALTA.")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("grupos", nargs="*",
                        help="grupos a baixar (padrão: " + " ".join(PADRAO) + "); opções: "
                             + ", ".join(GRUPOS))
    parser.add_argument("--list", action="store_true", help="só mostra modelos e tamanhos")
    parser.add_argument("--check", action="store_true", help="confere os modelos sem internet")
    args = parser.parse_args()
    grupos = args.grupos or PADRAO
    desconhecidos = [g for g in grupos if g not in GRUPOS]
    if desconhecidos:
        parser.error(f"grupo(s) desconhecido(s): {', '.join(desconhecidos)}; "
                     f"opções: {', '.join(GRUPOS)}")

    if args.check:
        checar(grupos)
        return
    api = HfApi()
    if args.list:
        listar(api, grupos)
        return

    total, falhas = 0, []
    for g in grupos:
        for repo in GRUPOS[g]:
            try:
                total += baixar(api, repo)
            except KeyboardInterrupt:
                print("\nInterrompido. Rode de novo para continuar de onde parou.")
                sys.exit(1)
            except Exception as e:
                falhas.append(repo)
                print(f"  ERRO em {repo}: {e}")
    print(f"\nConcluído: {total / 1e9:.1f} GB conferidos/baixados.")
    if falhas:
        print("Falharam (rode de novo): " + ", ".join(falhas))
    print("Para conferir sem internet: python3 download_models.py --check " + " ".join(grupos))


if __name__ == "__main__":
    main()