"""Revisões individuais imutáveis. Este módulo não publica índices para consulta."""
from contextlib import contextmanager
import hashlib
import json
import math
from pathlib import Path
import tempfile

from banco_utils import carregar_embeddings

LOTE = 64


@contextmanager
def bloquear_curso(pasta):
    # O arquivo permanece no disco. O SO libera a trava ao fechar o descritor.
    import fcntl

    with (pasta / ".indexacao.lock").open("a") as arquivo:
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


def gravar_indice(pasta, docs, ids):
    from chromadb import PersistentClient
    from langchain_chroma import Chroma

    # Fechar as conexões antes de mover o diretório e verificar os dados persistidos.
    with PersistentClient(path=str(pasta)) as cliente:
        banco = Chroma(client=cliente, embedding_function=carregar_embeddings())
        for inicio in range(0, len(ids), LOTE):
            banco.add_documents(docs[inicio:inicio + LOTE], ids=ids[inicio:inicio + LOTE])
    with PersistentClient(path=str(pasta)) as cliente:
        banco = Chroma(client=cliente, create_collection_if_not_exists=False)
        validar_registros(banco, docs, ids)


def hashes_indice(pasta):
    """Confere uma revisão selada sem abrir o Chroma para escrita."""
    hashes = {}
    for arquivo in sorted(pasta.rglob("*")):
        if arquivo.is_file() and arquivo != pasta / "revisao.json":
            with arquivo.open("rb") as f:
                hashes[str(arquivo.relative_to(pasta))] = hashlib.file_digest(f, "sha256").hexdigest()
    if "chroma.sqlite3" not in hashes:
        raise ValueError("Índice individual incompleto.")
    return hashes


def construir_revisao(raiz, curso_id, ler_entradas, preparar):
    if not curso_id or curso_id in (".", "..") or Path(curso_id).name != curso_id:
        raise ValueError("Identificador de curso inválido.")
    curso = Path(raiz) / "cursos" / curso_id
    versoes = curso / "versoes"
    versoes.mkdir(parents=True, exist_ok=True)
    with bloquear_curso(curso):
        entradas = ler_entradas()
        revisao = hashlib.sha256(json.dumps(entradas, sort_keys=True).encode()).hexdigest()
        destino = versoes / revisao
        if destino.exists():
            dados = json.loads((destino / "revisao.json").read_text(encoding="utf-8"))
            if (dados.get("entradas") != entradas or dados.get("revisao_id") != revisao
                    or not dados.get("quantidade") or dados.get("arquivos") != hashes_indice(destino)):
                raise ValueError("Revisão existente inconsistente. Nenhum arquivo foi substituído.")
            print("Reutilizando revisão individual já verificada.")
            return destino

        # O temporário fica no mesmo volume. Só uma revisão validada entra em versoes/.
        with tempfile.TemporaryDirectory(dir=curso, prefix=".construcao-") as tmp:
            pasta = Path(tmp)
            docs = preparar()
            ids = identificar_fragmentos(docs, entradas, revisao)
            gravar_indice(pasta, docs, ids)
            manifesto = {
                "revisao_id": revisao, "entradas": entradas,
                "quantidade": len(ids), "arquivos": hashes_indice(pasta),
            }
            (pasta / "revisao.json").write_text(
                json.dumps(manifesto, ensure_ascii=False, indent=2), encoding="utf-8"
            )
            if ler_entradas() != entradas:
                raise ValueError("Os dados do curso mudaram durante o processamento.")
            pasta.rename(destino)
        return destino
