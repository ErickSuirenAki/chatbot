"""Publicação de índices versionados sem apagar a base ativa."""
from functools import lru_cache
from pathlib import Path
import json
import os
import shutil
import tempfile
import uuid
from threading import BoundedSemaphore, Lock

from desempenho import etapa, inteiro

_iniciar = Lock()
_inferencias = BoundedSemaphore(inteiro("PPC_BGE_ATIVAS", 1))


class EmbeddingsControlados:
    def __init__(self, modelo):
        self.modelo = modelo

    def embed_query(self, texto):
        with etapa("fila_bge"):
            _inferencias.acquire()
        try:
            with etapa("embedding"):
                return self.modelo.embed_query(texto)
        finally:
            _inferencias.release()

    def embed_documents(self, textos):
        with _inferencias:
            return self.modelo.embed_documents(textos)


MODELO_EMBEDDINGS = "BAAI/bge-m3"


def carregar_embeddings(apenas_local=False):
    with etapa("obter_bge"), _iniciar:
        return _modelo(bool(apenas_local))


@lru_cache(maxsize=2)
def _modelo(apenas_local):
    """Compartilha o BGE-M3 entre clientes no mesmo processo e modo de execução."""
    from langchain_huggingface import HuggingFaceEmbeddings

    import torch
    torch.set_num_threads(inteiro("PPC_BGE_THREADS", 2))
    opcoes = {"device": "cpu"}
    if apenas_local:
        opcoes["local_files_only"] = True
    return EmbeddingsControlados(HuggingFaceEmbeddings(
        model_name=MODELO_EMBEDDINGS, model_kwargs=opcoes,
        encode_kwargs={"normalize_embeddings": True},
    ))


def caminho_banco(raiz="./chroma_db"):
    raiz = Path(raiz)
    from indexacao_ppc import caminho_seguro
    manifesto = caminho_seguro(raiz, "ativo.json")
    if not manifesto.exists():
        caminho_seguro(raiz, "chroma.sqlite3")
        return raiz  # Compatibilidade com bancos criados pela versão anterior.
    dados = json.loads(manifesto.read_text(encoding="utf-8"))
    versao = dados["versao"]
    if not isinstance(versao, str) or not versao or any(c not in "0123456789abcdef" for c in versao):
        raise ValueError("Versão inválida no manifesto da base.")
    pasta = caminho_seguro(raiz, "versoes", versao)
    caminho_seguro(pasta, "chroma.sqlite3")
    return pasta


def publicar_banco(construir, raiz="./chroma_db"):
    """Só publica a nova versão quando construir() retorna após sua validação."""
    raiz = Path(raiz)
    versao = uuid.uuid4().hex
    destino = raiz / "versoes" / versao
    destino.mkdir(parents=True)
    temporario = None
    try:
        construir(destino)
        fd, temporario = tempfile.mkstemp(prefix=".ativo-", dir=raiz)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump({"versao": versao}, f)
            f.flush()
            os.fsync(f.fileno())
        os.replace(temporario, raiz / "ativo.json")
        return destino
    except Exception:
        shutil.rmtree(destino, ignore_errors=True)
        raise
    finally:
        if temporario and os.path.exists(temporario):
            os.unlink(temporario)
