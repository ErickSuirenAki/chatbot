"""Avaliação local do PPC publicado de Ciência da Computação, sem gravação no índice."""
import argparse
import ast
import json
import logging
import os
from pathlib import Path
import time
import requests

from publicacoes_ppc import catalogo, fontes, buscar_individual, LEGADOS
from busca_ppc import buscar_trechos
from cargas_ppc import responder_carga_curso, responder_perfil_curso
from resposta_estruturada import resolver_continuacao, responder_estruturado

CURSO = "ciencia_computacao"
MODEL = "qwen3.5:2b"
OLLAMA_URL = os.getenv("OLLAMA_URL", "http://127.0.0.1:11434/api/generate")
logger = logging.getLogger(__name__)
monotonic = time.monotonic


def originais():
    # Carrega somente funções locais do app da versão de referência, sem iniciar Streamlit.
    arvore = ast.parse(Path(__file__).with_name("appOllamaLocal.py").read_text())
    arvore.body = [n for n in arvore.body if isinstance(n, ast.FunctionDef)
                   and n.name in ("gerar_stream", "montar_prompt_llm")]
    if len(arvore.body) != 2:
        raise ValueError("Execute --anterior no código isolado da fase 5. Consulte AVALIACAO.md.")
    exec(compile(arvore, "appOllamaLocal.py", "exec"), globals())


def anterior(q, memoria, base, indice, info, raiz):
    consulta, duvida = resolver_continuacao(q, memoria, base, CURSO)
    resposta = duvida or responder_carga_curso(consulta, CURSO) or responder_perfil_curso(consulta, CURSO) or responder_estruturado(consulta, base, CURSO)
    d = dict(caminho="direto", contexto=[], geracao=0)
    if not resposta:
        t = buscar_trechos(consulta, indice, limite=3)
        s = buscar_individual(raiz, CURSO, info, consulta)
        globals()["get_memoria"] = lambda n: memoria[-n:]
        prompt, d["contexto"] = montar_prompt_llm(consulta, info["nome"], list(dict.fromkeys(t[:2]+s+t[2:])))
        inicio_llm = monotonic()
        d["caminho"] = "geração"
        resposta = "".join(gerar_stream(prompt))
        d["geracao"] = monotonic()-inicio_llm
    return resposta, d


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("saida")
    parser.add_argument("--anterior", action="store_true")
    args = parser.parse_args()
    raiz = Path(os.environ["PPC_CHROMA_DIR"]).resolve()
    if raiz == Path("chroma_db").resolve():
        raise ValueError("Use uma cópia de laboratório da revisão.")
    if Path(args.saida).resolve().is_relative_to(raiz):
        raise ValueError("Grave os resultados fora do índice.")
    info = catalogo(raiz)[CURSO]
    if info["pdf_sha256"] != LEGADOS[CURSO]["pdf_conferido"] or info.get("delimitado"):
        raise ValueError("PDF diferente da referência.")
    base, indice = fontes(raiz, CURSO, info)
    if args.anterior:
        originais()
    else:
        from rag_ppc import consultar
        from busca_ppc import candidatos
    anteriores = {}
    with open(args.saida, "x") as arquivo:
        for caso in json.loads(Path("avaliacao/referencia.json").read_text()):
            q = caso["pergunta"]
            memoria = anteriores.get(caso["anterior"], [])
            inicio = monotonic()
            if args.anterior:
                resp, d = anterior(q, memoria, base, indice, info, raiz)
            else:
                resp, d = consultar(q, memoria, base, CURSO, info["revisao"], True,
                                    lambda p: (candidatos(p, indice), buscar_individual(raiz, CURSO, info, p)),
                                    OLLAMA_URL, MODEL, nome_curso=info["nome"])
            d.update(id=caso["id"], segundos=monotonic()-inicio, resposta=resp, revisao=info["revisao"])
            anteriores[caso["id"]] = [dict(role="user", content=q),dict(role="assistant", content=resp)]
            print(json.dumps(d, ensure_ascii=False),file=arquivo,flush=True)
            print(caso["id"], round(d["segundos"],2), resp[:65],flush=True)


if __name__ == "__main__":
    main()
