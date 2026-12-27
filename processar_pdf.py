import os
from cursos_config import CURSOS, LEGADOS, carregar_tabela
from pathlib import Path
import hashlib
import argparse
import gc
import tempfile
from importlib.metadata import version
from banco_utils import publicar_banco, carregar_embeddings, MODELO_EMBEDDINGS

CHROMA_PATH = "./chroma_db"
TAMANHO_FRAGMENTO = 1000
SOBREPOSICAO = 100


def processar_pdf_do_curso(curso_id: str, pasta: str, arquivo_pdf: str | None = None):
    caminho_pdf = arquivo_pdf or os.path.join(pasta, "ppc.pdf")
    print(f"  Convertendo PDF ({caminho_pdf})...")

    from docling.document_converter import DocumentConverter, PdfFormatOption
    from docling.datamodel.base_models import InputFormat
    from docling.datamodel.pipeline_options import PdfPipelineOptions, AcceleratorDevice
    from langchain_text_splitters import MarkdownHeaderTextSplitter, RecursiveCharacterTextSplitter

    cache_dir = Path("cache_ppcs")
    cache_dir.mkdir(exist_ok=True)
    chave = hashlib.sha256(Path(caminho_pdf).read_bytes()).hexdigest()
    chave += "-" + version("docling")
    cache = cache_dir / (chave + ".md")

    pipeline_options = PdfPipelineOptions()
    pipeline_options.accelerator_options.device = AcceleratorDevice.CPU

    if cache.exists():
        md_content = cache.read_text(encoding="utf-8")
        print("    → Reutilizando conversão já concluída.")
    else:
        converter = DocumentConverter(format_options={InputFormat.PDF: PdfFormatOption(pipeline_options=pipeline_options)})
        result = converter.convert(caminho_pdf)
        if getattr(result.status, "value", str(result.status)) != "success":
            raise ValueError(f"Conversão incompleta de {caminho_pdf}; confira as páginas antes de publicar.")
        md_content = result.document.export_to_markdown()
        if not md_content.strip():
            raise ValueError(f"Nenhum texto extraído de {caminho_pdf}.")
        fd, temporario = tempfile.mkstemp(dir=cache_dir, prefix=".conversao-")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as arquivo:
                arquivo.write(md_content)
            os.replace(temporario, cache)
        finally:
            if os.path.exists(temporario):
                os.unlink(temporario)
        del converter, result
        gc.collect()

    headers_to_split_on = [("#", "Header 1"), ("##", "Header 2"), ("###", "Header 3")]
    md_splitter = MarkdownHeaderTextSplitter(headers_to_split_on=headers_to_split_on)
    sections = md_splitter.split_text(md_content)

    text_splitter = RecursiveCharacterTextSplitter(chunk_size=TAMANHO_FRAGMENTO, chunk_overlap=SOBREPOSICAO)
    docs_pdf = text_splitter.split_documents(sections)

    # Adiciona o metadado de curso em cada chunk vindo do PDF
    # Sem isso, o retriever não conseguiria filtrar por curso depois
    for doc in docs_pdf:
        doc.metadata["curso"] = curso_id
        doc.metadata["source"] = caminho_pdf

    if not docs_pdf:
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


def preparar_documentos_curso(curso_id, info):
    print(f"\n=== Processando curso: {info['nome']} ({curso_id}) ===")
    pasta = info["pasta"]
    modulo = carregar_tabela(pasta)
    docs = processar_pdf_do_curso(curso_id, pasta, info.get("arquivo_pdf"))
    if modulo is None:
        print("    → Curso sem matriz revisada; consultas pelo texto do PPC.")
        return docs

    from tabela_utils import tabelas_para_documents, gerar_docs_descritivos

    args = curso_id, info["nome"], modulo.MATRIZ_CURRICULAR, modulo.ELETIVAS
    descritivos = gerar_docs_descritivos(*args)
    tabulares = tabelas_para_documents(*args)
    print(f"    → {len(descritivos)} textos descritivos e {len(tabulares)} documentos tabulares")
    return docs + descritivos + tabulares


def entradas_revisao(curso_id, info):
    tabela = Path(info["pasta"]) / "tabela.py"
    # Mantém o identificador da fase 1 quando os dados já estão no catálogo legado.
    legado = LEGADOS.get(curso_id, {})
    extras = {}
    if not legado or any(info.get(k) != legado[k] for k in ("nome", "campus", "versao")):
        extras = {"campus": info.get("campus"), "versao": info.get("versao")}
    return {
        **extras, "curso": curso_id, "nome": info["nome"],
        "pdf_sha256": validar_pdf(curso_id, info),
        "tabela_sha256": hashlib.sha256(tabela.read_bytes()).hexdigest() if tabela.is_file() else None,
        "docling": version("docling"), "modelo": MODELO_EMBEDDINGS,
        "normalizar": True, "chunk_size": TAMANHO_FRAGMENTO, "chunk_overlap": SOBREPOSICAO,
        "pipeline_versao": 1,
    }


def processar_curso(curso_id):
    """Constrói uma revisão isolada, sem publicar ou consultar o banco global."""
    from indexacao_ppc import construir_revisao

    if curso_id not in CURSOS:
        raise ValueError(f"Curso não cadastrado: {curso_id}")
    info = CURSOS[curso_id]
    return construir_revisao(
        CHROMA_PATH, curso_id,
        lambda: entradas_revisao(curso_id, info),
        lambda: preparar_documentos_curso(curso_id, info),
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
    parser = argparse.ArgumentParser(description="Valida ou indexa os PPCs cadastrados.")
    parser.add_argument("--validar", action="store_true", help="Confere arquivos e hashes, sem carregar modelos nem alterar o banco.")
    parser.add_argument("--curso", metavar="ID", help="Prepara um índice individual, sem ativá-lo.")
    args = parser.parse_args(argv)
    if args.curso is not None and args.curso not in CURSOS:
        parser.error(f"Curso não cadastrado: {args.curso}")
    if args.validar:
        cursos = CURSOS if args.curso is None else {args.curso: CURSOS[args.curso]}
        print(f"Validação concluída: {validar_documentos(cursos)} PPC(s).")
    elif args.curso is not None:
        try:
            destino = processar_curso(args.curso)
        except (OSError, RuntimeError, ValueError) as erro:
            parser.error(str(erro))
        print(f"Revisão individual disponível em {destino} (sem publicação).")
    else:
        processar_e_salvar()


if __name__ == "__main__":
    main()
