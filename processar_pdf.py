import os
from cursos_config import CURSOS, LEGADOS, carregar_tabela
from pathlib import Path
import hashlib
import argparse
import json
from extracao_ppc import configuracao, diagnosticar, extrair, validar_qualidade
from importlib.metadata import version
from banco_utils import publicar_banco, carregar_embeddings, MODELO_EMBEDDINGS

CHROMA_PATH = "./chroma_db"
TAMANHO_FRAGMENTO = 1000
SOBREPOSICAO = 100


def processar_pdf_do_curso(curso_id, pasta, arquivo_pdf=None, modo="auto"):
    caminho = arquivo_pdf or os.path.join(pasta, "ppc.pdf")
    dados = extrair(caminho, configuracao(modo))
    for aviso in dados["avisos"]:
        print("Aviso:", aviso)
    validar_qualidade(dados["resumo"])
    docs = fragmentar(dados["markdown"], curso_id, caminho)
    docs[0].metadata["qualidade"] = json.dumps(dict(
        dados["resumo"], fragmentos=len(docs), avisos=dados["avisos"],
        texto_sha256=dados["texto_sha256"], pdf_sha256=dados["sha256"],
    ), ensure_ascii=False)
    return docs


def fragmentar(md_content, curso_id, caminho_pdf, *, por_pagina=False):
    from langchain_text_splitters import MarkdownHeaderTextSplitter, RecursiveCharacterTextSplitter

    headers_to_split_on = [("#", "Header 1"), ("##", "Header 2"), ("###", "Header 3")]
    md_splitter = MarkdownHeaderTextSplitter(headers_to_split_on=headers_to_split_on)
    sections = md_splitter.split_text(md_content)

    text_splitter = RecursiveCharacterTextSplitter(chunk_size=TAMANHO_FRAGMENTO, chunk_overlap=SOBREPOSICAO)
    docs_pdf = text_splitter.split_documents(sections)

    if por_pagina and not any(c.isalnum() for d in docs_pdf for c in d.page_content):
        # O separador Markdown move títulos para metadados e pode não criar
        # nenhuma seção. Conservar a página original com os mesmos limites.
        docs_pdf = text_splitter.create_documents([md_content])
        for doc in docs_pdf:
            doc.metadata["texto_direto"] = True

    # Adiciona o metadado de curso em cada chunk vindo do PDF
    # Sem isso, o retriever não conseguiria filtrar por curso depois
    for doc in docs_pdf:
        doc.metadata["curso"] = curso_id
        doc.metadata["source"] = caminho_pdf

    if not docs_pdf and not por_pagina:
        raise ValueError(f"Nenhum texto extraído de {caminho_pdf}; verifique o PDF.")
    print(f"    → {len(docs_pdf)} fragmentos extraídos do PDF")
    return docs_pdf


def validar_pdf(curso_id, info):
    caminho = Path(info.get("arquivo_pdf") or Path(info["pasta"]) / "ppc.pdf")
    if not caminho.is_file():
        raise ValueError(f"PDF não encontrado para {curso_id}: {caminho}")
    with caminho.open("rb") as arquivo:
        if b"%PDF-" not in arquivo.read(1024):
            raise ValueError(f"O arquivo não parece ser um PDF: {caminho}")
        arquivo.seek(0)
        digest = hashlib.sha256()
        for bloco in iter(lambda: arquivo.read(1024 * 1024), b""):
            digest.update(bloco)
        sha = digest.hexdigest()
    if info.get("pdf_sha256") and info["pdf_sha256"] != sha:
        raise ValueError(f"O PDF de {curso_id} mudou desde a identificação; revise o cadastro.")
    return sha


def validar_documentos(cursos):
    """Confere todos os arquivos antes de carregar modelos ou iniciar a indexação."""
    for curso_id, info in cursos.items():
        validar_pdf(curso_id, info)
    return len(cursos)


def preparar_documentos_curso(curso_id, info, modo="auto"):
    print(f"\n=== Processando curso: {info['nome']} ({curso_id}) ===")
    pasta = info["pasta"]
    modulo = carregar_tabela(pasta)
    args = curso_id, pasta, info.get("arquivo_pdf")
    docs = processar_pdf_do_curso(*args) if modo == "auto" else processar_pdf_do_curso(*args, modo)
    if modulo is None:
        print("    → Curso sem matriz revisada; consultas pelo texto do PPC.")
        return docs

    from tabela_utils import tabelas_para_documents, gerar_docs_descritivos

    args = curso_id, info["nome"], modulo.MATRIZ_CURRICULAR, modulo.ELETIVAS
    descritivos = gerar_docs_descritivos(*args)
    tabulares = tabelas_para_documents(*args)
    print(f"    → {len(descritivos)} textos descritivos e {len(tabulares)} documentos tabulares")
    return docs + descritivos + tabulares


def entradas_revisao(curso_id, info, modo="auto"):
    tabela = Path(info["pasta"]) / "tabela.py" if info.get("pasta") else None
    # Metadados estáveis dos cursos legados permanecem no catálogo de migração.
    legado = LEGADOS.get(curso_id, {})
    extras = {}
    if not legado or any(info.get(k) != legado[k] for k in ("nome", "campus", "versao")):
        extras = {"campus": info.get("campus"), "versao": info.get("versao")}
    return {
        **extras, "curso": curso_id, "nome": info["nome"],
        "pdf_sha256": validar_pdf(curso_id, info),
        "tabela_sha256": hashlib.sha256(tabela.read_bytes()).hexdigest() if tabela is not None and tabela.is_file() else None,
        "docling": version("docling"), "modelo": MODELO_EMBEDDINGS,
        "normalizar": True, "chunk_size": TAMANHO_FRAGMENTO, "chunk_overlap": SOBREPOSICAO,
        "pipeline_versao": 2, "extracao": configuracao(modo),
    }


def processar_curso(curso_id, modo="auto"):
    """Constrói uma revisão isolada, sem publicar ou consultar o banco global."""
    from indexacao_ppc import construir_revisao

    if curso_id not in CURSOS:
        raise ValueError(f"Curso não cadastrado: {curso_id}")
    info = CURSOS[curso_id]
    return construir_revisao(
        CHROMA_PATH, curso_id,
        lambda: entradas_revisao(curso_id, info, modo),
        lambda: preparar_documentos_curso(curso_id, info, modo),
    )


def processar_e_salvar():
    from langchain_chroma import Chroma

    validar_documentos(CURSOS)
    todos_os_docs = []
    for curso_id, info in CURSOS.items():
        todos_os_docs.extend(preparar_documentos_curso(curso_id, info))

    print(f"\nTotal de fragmentos a indexar (todos os cursos): {len(todos_os_docs)}")
    print("\nCriando banco de vetores único (chroma_db)...")
    if not todos_os_docs:
        raise ValueError("Nenhum documento extraído; a base anterior foi preservada.")

    def construir(destino):
        embeddings = carregar_embeddings()
        banco = Chroma.from_documents(todos_os_docs, embeddings, persist_directory=str(destino))
        if len(banco.get(include=[])["ids"]) != len(todos_os_docs):
            raise ValueError("A nova base não contém todos os documentos esperados.")

    destino = publicar_banco(construir, CHROMA_PATH)
    print(f"Banco publicado com sucesso em {destino}. A versão anterior foi preservada.")


def main(argv=None):
    parser = argparse.ArgumentParser(description="Valida, diagnostica, extrai ou indexa PPCs.")
    operacao = parser.add_mutually_exclusive_group()
    operacao.add_argument("--diagnosticar", action="store_true")
    operacao.add_argument("--extrair", action="store_true")
    parser.add_argument("--pdf", help="PDF avulso para diagnóstico ou extração.")
    parser.add_argument("--paginas", help="Intervalo inclusivo, por exemplo 3:5.")
    parser.add_argument("--ocr", choices=["auto", "sempre", "nunca"])
    parser.add_argument("--saida", type=Path, help="Grava o relatório JSON em um arquivo novo.")
    parser.add_argument("--sem-cache", action="store_true", help="Refaz a extração para avaliação.")
    operacao.add_argument("--validar", action="store_true", help="Confere arquivos e hashes, sem carregar modelos nem alterar o banco.")
    parser.add_argument("--curso", metavar="ID", help="Prepara um índice individual, sem ativá-lo.")
    args = parser.parse_args(argv)
    if args.curso is not None and args.curso not in CURSOS:
        parser.error(f"Curso não cadastrado: {args.curso}")
    modo = args.ocr or "auto"
    if args.diagnosticar or args.extrair:
        if bool(args.curso) == bool(args.pdf):
            parser.error("Informe --curso ou --pdf.")
        try:
            intervalo = None
            if args.paginas:
                limites = args.paginas.split(":")
                if len(limites) > 2:
                    raise ValueError("Intervalo inválido.")
                intervalo = int(limites[0]), int(limites[-1])
            info = CURSOS[args.curso] if args.curso else {"arquivo_pdf": args.pdf}
            caminho = info.get("arquivo_pdf") or str(Path(info["pasta"]) / "ppc.pdf")
            if args.diagnosticar:
                resultado = diagnosticar(caminho, intervalo)
            else:
                validar_pdf(args.curso or caminho, info)
                resultado = extrair(caminho, configuracao(modo), intervalo, reutilizar=not args.sem_cache)
                md = resultado["markdown"]
                fragmentos = fragmentar(md, args.curso or "amostra", caminho) if md.strip() else []
                resultado["resumo"]["fragmentos"] = len(fragmentos)
            relatorio = json.dumps(resultado, indent=2, ensure_ascii=False)
            if args.saida:
                with args.saida.open("x", encoding="utf8") as f:
                    f.write(relatorio)
                print(f"Relatório salvo em {args.saida}")
            else:
                print(relatorio)
            if resultado.get("classificacao") == "invalido":
                parser.error("PDF inválido ou ilegível.")
            if args.extrair and intervalo is None:
                validar_qualidade(resultado["resumo"])
        except (OSError, RuntimeError, ValueError) as erro:
            parser.error(str(erro))
        return
    if args.pdf or args.paginas or args.saida or args.sem_cache or (args.ocr and not args.curso):
        parser.error("Para indexação com --ocr informe --curso. PDF avulso exige --diagnosticar ou --extrair.")
    if args.validar:
        cursos = CURSOS if args.curso is None else {args.curso: CURSOS[args.curso]}
        print(f"Validação concluída: {validar_documentos(cursos)} PPC(s).")
    elif args.curso is not None:
        try:
            destino = processar_curso(args.curso, modo)
        except (OSError, RuntimeError, ValueError) as erro:
            parser.error(str(erro))
        print(f"Revisão individual disponível em {destino} (sem publicação).")
    else:
        processar_e_salvar()


if __name__ == "__main__":
    main()
