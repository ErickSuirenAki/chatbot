"""Benchmark interno de Computação em cópia de laboratório. Não mede o navegador."""
import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
import csv
import json
import math
import os
from pathlib import Path
import resource
import statistics
import sys
from threading import Barrier
from time import monotonic, process_time, sleep

PROJETO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJETO))

from busca_ppc import candidatos
from desempenho import classificar, medir
from publicacoes_ppc import catalogo, fontes, buscar_individual, limpar_replicas, LEGADOS
from rag_ppc import consultar

CURSO = "ciencia_computacao"
NIVEIS = (1, 5, 10, 20, 50)
FALHAS = {"falha_tecnica", "sobrecarga", "timeout"}
ROTAS = {"D": [1, 32, 37], "V": [7, 10], "O": [2, 3, 4], "mista": list(range(1, 40))}


def estatisticas(linhas):
    tempos = sorted(l["total"] for l in linhas if l["resultado"] not in FALHAS)
    n = len(tempos)
    r = dict(n=len(linhas), concluidas=n, estados=dict(Counter(l["resultado"] for l in linhas)),
             taxa_erros=1-n/len(linhas))
    if tempos:
        r.update(media=statistics.mean(tempos), mediana=statistics.median(tempos),
                 p95=tempos[math.ceil(n*.95)-1], p99=tempos[math.ceil(n*.99)-1])
    return r


def executar(raiz, info, caso, historico):
    d = {}
    def recuperar(q):
        return candidatos(q, indice), buscar_individual(raiz, CURSO, info, q)

    with medir() as tempos:
        try:
            base, indice = fontes(raiz, CURSO, info)
            q = caso["pergunta"]
            resposta, _ = consultar(q, historico.get(caso["anterior"], []), base, CURSO,
                                    info["revisao"], True, recuperar,
                                    os.getenv("OLLAMA_URL", "http://127.0.0.1:11434/api/generate"),
                                    os.getenv("PPC_OLLAMA_MODEL", "qwen3.5:2b"), d, info["nome"])
            historico[caso["id"]] = [dict(role="user", content=q), dict(role="assistant", content=resposta)]
            estado = d["caminho"]
        except Exception as erro:
            estado = classificar(erro)
    rota = "O" if "prompt" in d else "V" if "textual" in tempos else "D" if d else "indefinida"
    return dict(caso=caso["id"], rota=rota, resultado=estado, **tempos)


def rodada(n, tentativas, pausa, casos, consultar_caso):
    inicio = Barrier(n, timeout=60)

    def usuario(numero):
        historico = {}
        linhas = []
        inicio.wait()
        for k in range(numero, tentativas, n):
            if linhas and pausa:
                sleep(pausa)
            caso = casos[(k//n) % len(casos)]
            linhas.append(consultar_caso(caso, historico))
        return linhas

    t, cpu = monotonic(), process_time()
    with ThreadPoolExecutor(n) as pool:
        linhas = [l for lote in pool.map(usuario, range(n)) for l in lote]
    duracao = monotonic()-t
    resumo = estatisticas(linhas)
    resumo.update(segundos=duracao, cpu_nucleos=(process_time()-cpu)/duracao,
                  pico_rss_kib=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,
                  vazao_s=resumo["concluidas"]/duracao,
                  por_rota={r: estatisticas([l for l in linhas if l["rota"] == r])
                            for r in sorted({l["rota"] for l in linhas})})
    return resumo, linhas


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--copia", type=Path, required=True)
    p.add_argument("--saida", type=Path, required=True, help="Novo diretório fora do índice")
    p.add_argument("--usuarios", type=int, choices=NIVEIS, required=True)
    p.add_argument("--rota", choices=ROTAS, required=True)
    p.add_argument("--tentativas", type=int, default=100)
    p.add_argument("--rodadas", type=int, default=3)
    p.add_argument("--pausa", type=float, default=0)
    args = p.parse_args()
    raiz = args.copia.resolve(strict=True)
    pasta = args.saida.resolve()
    protegidas = [(PROJETO / "chroma_db").resolve(), Path(os.getenv("PPC_CHROMA_DIR", "chroma_db")).resolve()]
    if (any(raiz.is_relative_to(x) or pasta.is_relative_to(x) for x in protegidas)
            or pasta.is_relative_to(raiz) or not (raiz / ".laboratorio").is_file()):
        p.error("Use cópia separada com marcador .laboratorio e saída fora da base.")
    if args.tentativas < args.usuarios or args.rodadas < 1 or args.pausa < 0:
        p.error("Confira tentativas, rodadas e pausa.")
    info = catalogo(raiz)[CURSO]
    if info.get("pdf_sha256") != LEGADOS[CURSO]["pdf_conferido"] or info.get("delimitado"):
        p.error("Revisão incompatível com a referência.")
    referencia = json.loads((PROJETO/"avaliacao/referencia.json").read_text())
    casos = [c for c in referencia if c["id"] in ROTAS[args.rota]]
    pasta.mkdir(mode=0o700, parents=True)

    def chamada(caso, historico):
        return executar(raiz, info, caso, historico)

    aquecimento = [chamada(caso, {}) for caso in casos[:1]]
    if args.rota == "mista":
        aquecimento.append(chamada(casos[1], {}))
    if any(x["resultado"] in FALHAS for x in aquecimento):
        sys.exit("Falha no aquecimento: " + str([x["resultado"] for x in aquecimento]))
    for i in range(1, args.rodadas+1):
        resumo, linhas = rodada(args.usuarios, args.tentativas, args.pausa, casos, chamada)
        resumo.update(usuarios=args.usuarios, rota=args.rota, pausa=args.pausa, revisao=info["revisao"],
                      rodada=i, aquecimento=aquecimento, unidade="s")
        with (pasta/f"{i}.csv").open("x", newline="") as f:
            escritor = csv.DictWriter(f, fieldnames=sorted(set().union(*linhas)))
            escritor.writeheader()
            escritor.writerows(linhas)
        (pasta/f"{i}.json").write_text(json.dumps(resumo, indent=2, ensure_ascii=False))
        print(json.dumps(resumo, ensure_ascii=False), flush=True)
        if resumo["taxa_erros"] > .05:
            sys.exit("Interrompido por taxa de erros superior a 5%.")


if __name__ == "__main__":
    try:
        main()
    finally:
        limpar_replicas()
