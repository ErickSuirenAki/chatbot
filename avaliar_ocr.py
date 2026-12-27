"""CER e WER por amostra alinhada, com referência humana externa."""
import argparse
import json
from pathlib import Path
from unicodedata import normalize


def distancia(a, b):
    if len(a) < len(b):
        a, b = b, a
    anterior = list(range(len(b)+1))
    for i, x in enumerate(a, 1):
        atual = [i]
        for j, y in enumerate(b, 1):
            atual.append(min(anterior[j]+1, atual[-1]+1, anterior[j-1]+(x != y)))
        anterior = atual
    return anterior[-1]


def metricas(referencia, hipotese):
    ref, hip = (normalize("NFC", t).strip() for t in (referencia, hipotese))
    if not ref:
        raise ValueError("Referência humana vazia.")
    return {"CER": distancia(ref, hip)/len(ref),
            "WER": distancia(ref.split(), hip.split())/len(ref.split())}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("referencia_manual", type=Path)
    parser.add_argument("hipoteses", type=Path, nargs="+")
    args = parser.parse_args()
    ref = args.referencia_manual.read_text(encoding="utf8")
    for arquivo in args.hipoteses:
        if arquivo.samefile(args.referencia_manual):
            parser.error("A referência manual deve ser independente.")
        texto = arquivo.read_text(encoding="utf8")
        dados = {"arquivo": str(arquivo)}
        if arquivo.suffix == ".json":
            relatorio = json.loads(texto)
            texto = relatorio["markdown"]
            dados.update(modo=relatorio["config"]["modo"], resumo=relatorio["resumo"])
        print(json.dumps({**dados, **metricas(ref, texto)}, ensure_ascii=False))


if __name__ == "__main__":
    main()
