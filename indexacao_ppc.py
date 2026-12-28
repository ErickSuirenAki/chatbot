"""Revisões individuais imutáveis. Este módulo não publica índices para consulta."""
from contextlib import contextmanager
import hashlib
import json
import math
import re
from pathlib import Path
import tempfile

from banco_utils import carregar_embeddings

LOTE = 64


@contextmanager
def bloquear_curso(pasta):
    # O arquivo permanece no disco. O SO libera a trava ao fechar o descritor.
    import fcntl

    with caminho_seguro(pasta, ".indexacao.lock").open("a") as arquivo:
        try:
            fcntl.flock(arquivo, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as erro:
            raise RuntimeError(f"Indexação já em andamento para {pasta.name}.") from erro
        yield


def identificar_fragmentos(docs, entradas, revisao):
    if not docs:
        raise ValueError("Nenhum documento para indexar.")
    ids = []
    for posicao, doc in enumerate(docs):
        if not doc.page_content.strip() or doc.metadata.get("curso") != entradas["curso"]:
            raise ValueError(f"Fragmento vazio ou de outro curso na posição {posicao}.")
        identificador = f"{revisao}:{posicao}"
        doc.metadata.update(
            revisao_id=revisao, pdf_sha256=entradas["pdf_sha256"],
            chunk_index=posicao, fragmento_id=identificador,
            pipeline_versao=entradas["pipeline_versao"],
        )
        doc.metadata.setdefault("tipo", "pdf")
        ids.append(identificador)
    return ids


def validar_registros(banco, docs, ids):
    gravados = banco.get(include=[])["ids"]
    if len(gravados) != len(ids) or set(gravados) != set(ids):
        raise ValueError("Quantidade ou identificadores de fragmentos inconsistentes.")

    dimensao = None
    for inicio in range(0, len(ids), LOTE):
        lote = ids[inicio:inicio + LOTE]
        dados = banco.get(ids=lote, include=["documents", "metadatas", "embeddings"])
        if set(dados["ids"]) != set(lote):
            raise ValueError("Leitura incompleta do lote de fragmentos.")
        for chave in ("ids", "documents", "metadatas", "embeddings"):
            if dados[chave] is None or len(dados[chave]) != len(lote):
                raise ValueError(f"Registros incompletos em {chave}.")
        posicoes = {chave: i for i, chave in enumerate(dados["ids"])}
        for indice, chave in enumerate(lote, inicio):
            i = posicoes[chave]
            doc = docs[indice]
            if dados["documents"][i] != doc.page_content or dados["metadatas"][i] != doc.metadata:
                raise ValueError(f"Texto ou metadados inconsistentes em {chave}.")
            vetor = dados["embeddings"][i]
            if dimensao is None:
                dimensao = len(vetor)
            if not dimensao or len(vetor) != dimensao or not math.isclose(
                math.hypot(*vetor), 1.0, rel_tol=1e-3
            ):
                raise ValueError(f"Embedding inválido em {chave}.")


def gravar_indice(pasta, docs, ids, progresso=None):
    from chromadb import PersistentClient
    from langchain_chroma import Chroma

    # Fechar as conexões antes de mover o diretório e verificar os dados persistidos.
    with PersistentClient(path=str(pasta)) as cliente:
        banco = Chroma(client=cliente, embedding_function=carregar_embeddings())
        for inicio in range(0, len(ids), LOTE):
            banco.add_documents(docs[inicio:inicio + LOTE], ids=ids[inicio:inicio + LOTE])
            mensagem = f"Vetores gravados: {min(inicio + LOTE, len(ids))}/{len(ids)}"
            print(mensagem, flush=True)
            if progresso:
                progresso(mensagem)
    with PersistentClient(path=str(pasta)) as cliente:
        banco = Chroma(client=cliente, create_collection_if_not_exists=False)
        validar_registros(banco, docs, ids)


def hashes_indice(pasta):
    """Confere uma revisão selada sem abrir o Chroma para escrita."""
    hashes = {}
    for arquivo in sorted(pasta.rglob("*")):
        if arquivo.is_symlink() or not (arquivo.is_dir() or arquivo.is_file()):
            raise ValueError("Arquivo inválido na revisão.")
        if arquivo.is_file() and arquivo != pasta / "revisao.json":
            with arquivo.open("rb") as f:
                hashes[str(arquivo.relative_to(pasta))] = hashlib.file_digest(f, "sha256").hexdigest()
    if "chroma.sqlite3" not in hashes:
        raise ValueError("Índice individual incompleto.")
    return hashes


def caminho_seguro(raiz, *partes):
    caminho = Path(raiz)
    if caminho.is_symlink() or any(p.is_symlink() for p in caminho.absolute().parents):
        raise ValueError("Raiz com link simbólico.")
    for parte in partes:
        if not isinstance(parte, str) or not re.fullmatch(r"[a-zA-Z0-9_.-]+", parte) or parte in (".", ".."):
            raise ValueError("Caminho inválido.")
        caminho /= parte
        if caminho.is_symlink():
            raise ValueError("Links simbólicos não permitidos.")
    return caminho


def validar_curso(curso_id):
    if not isinstance(curso_id, str) or not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_-]{0,199}", curso_id):
        raise ValueError("Identificador de curso inválido.")


def pasta_versoes(raiz, curso_id):
    validar_curso(curso_id)
    return caminho_seguro(raiz, "cursos", curso_id, "versoes")


def validar_extracao(entradas, qualidade):
    if entradas["pipeline_versao"] == 1:
        return
    from extracao_ppc import validar_qualidade
    if (entradas["pipeline_versao"] != 2 or entradas["extracao"]["versao"] != 2
            or not qualidade or qualidade["pdf_sha256"] != entradas["pdf_sha256"]
            or qualidade["fragmentos"] <= 0):
        raise ValueError("Metadados de extração inconsistentes.")
    validar_qualidade(qualidade)
    if "escopo" in entradas:
        from extracao_ppc import validar_escopo
        paginas = entradas["escopo"]
        validar_escopo(paginas, entradas["total_original"])
        if (qualidade["total"] != len(paginas) or qualidade["paginas"] != paginas
                or len(qualidade["brancas_ids"]) != qualidade["brancas"]
                or not set(qualidade["brancas_ids"]).issubset(paginas)
                or not re.fullmatch("[0-9a-f]{64}", entradas["relatorio_sha256"])):
            raise ValueError("Escopo incompleto ou sem relatório.")


def validar_paginas(entradas, qualidade, docs):
    if "escopo" in entradas:
        esperado = set(entradas["escopo"]) - set(qualidade["brancas_ids"])
        if {d.metadata.get("pagina_original") for d in docs if d.metadata["tipo"] == "pdf"} != esperado:
            raise ValueError("Os fragmentos divergem das páginas autorizadas.")
        outros = [d for d in docs if d.metadata["tipo"] != "pdf"]
        if "matriz_id" in entradas:
            import matrizes
            itens, _ = matrizes.validar([json.loads(d.metadata["registro"]) for d in outros],
                                        entradas["escopo"], aprovar=True)
            if matrizes.selo(itens) != entradas["tabela_sha256"]:
                raise ValueError("Identidade da matriz inconsistente.")
            modelos = matrizes.documentos(itens, entradas["curso"], entradas["nome"])
            for d, modelo in zip(outros, modelos, strict=True):
                if d.page_content != modelo.page_content or any(d.metadata.get(k) != v for k,v in modelo.metadata.items()):
                    raise ValueError("Ficha curricular inconsistente.")
        elif outros:
            raise ValueError("Fragmento sem matriz autorizada.")


def construir_revisao(raiz, curso_id, ler_entradas, preparar, progresso=None):
    versoes = pasta_versoes(raiz, curso_id)
    curso = versoes.parent
    versoes.mkdir(parents=True, exist_ok=True)
    with bloquear_curso(curso):
        entradas = ler_entradas()
        revisao = hashlib.sha256(json.dumps(entradas, sort_keys=True).encode()).hexdigest()
        destino = caminho_seguro(versoes, revisao)
        if destino.exists():
            dados = json.loads(caminho_seguro(destino, "revisao.json").read_text(encoding="utf-8"))
            if (dados.get("entradas") != entradas or dados.get("revisao_id") != revisao
                    or not dados.get("quantidade") or dados.get("arquivos") != hashes_indice(destino)):
                raise ValueError("Revisão existente inconsistente. Nenhum arquivo foi substituído.")
            validar_extracao(entradas, dados.get("qualidade"))
            print("Reutilizando revisão individual já verificada.")
            return destino

        # O temporário fica no mesmo volume. Só uma revisão validada entra em versoes/.
        with tempfile.TemporaryDirectory(dir=curso, prefix=".construcao-") as tmp:
            pasta = Path(tmp)
            docs = preparar()
            ids = identificar_fragmentos(docs, entradas, revisao)
            qualidade = json.loads(docs[0].metadata.pop("qualidade", "null"))
            validar_extracao(entradas, qualidade)
            validar_paginas(entradas, qualidade, docs)
            if progresso:
                gravar_indice(pasta, docs, ids, progresso)
                progresso("Vetores conferidos. Validando a revisão.")
            else:
                gravar_indice(pasta, docs, ids)
            manifesto = {
                "revisao_id": revisao, "entradas": entradas, "qualidade": qualidade,
                "quantidade": len(ids), "arquivos": hashes_indice(pasta),
            }
            (pasta / "revisao.json").write_text(
                json.dumps(manifesto, ensure_ascii=False, indent=2), encoding="utf-8"
            )
            if ler_entradas() != entradas:
                raise ValueError("Os dados do curso mudaram durante o processamento.")
            pasta.rename(destino)
        return destino
