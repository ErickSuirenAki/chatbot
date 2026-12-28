"""Catálogo de leitura e transações administrativas sobre revisões seladas."""
from contextlib import contextmanager, ExitStack
import atexit
from collections import OrderedDict
from threading import Lock
from desempenho import etapa, inteiro
from seguranca import ler_json
from datetime import datetime, timezone
from functools import lru_cache
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import tempfile

from banco_utils import MODELO_EMBEDDINGS
from busca_ppc import preparar_trechos
from cursos_config import LEGADOS
from indexacao_ppc import caminho_seguro, hashes_indice, pasta_versoes, validar_curso, validar_registros, validar_extracao, validar_paginas
from resposta_estruturada import BaseDisciplinas

HEX = re.compile("[0-9a-f]{64}")


def listar(raiz, curso):
    pasta = pasta_versoes(raiz, curso)
    if not pasta.exists():
        return []
    return sorted(p.name for p in pasta.iterdir()
                  if HEX.fullmatch(p.name) and not p.is_symlink() and p.is_dir())


def _pasta(raiz, curso, revisao):
    if not isinstance(revisao, str) or not HEX.fullmatch(revisao):
        raise ValueError("Identificador de revisão inválido.")
    return caminho_seguro(pasta_versoes(raiz, curso), revisao)


def _ler_revisao(pasta, curso, selo=None):
    bruto = caminho_seguro(pasta, "revisao.json").read_bytes()
    digest = hashlib.sha256(bruto).hexdigest()
    dados = ler_json(bruto)
    e = dados["entradas"]
    validar_extracao(e, dados.get("qualidade"))
    if (selo is not None and digest != selo
            or dados["revisao_id"] != pasta.name
            or hashlib.sha256(json.dumps(e, sort_keys=True).encode()).hexdigest() != pasta.name
            or e["curso"] != curso or e["modelo"] != MODELO_EMBEDDINGS
            or e["normalizar"] is not True or e["pipeline_versao"] not in (1, 2)
            or not HEX.fullmatch(e["pdf_sha256"])
            or e["tabela_sha256"] is not None and not HEX.fullmatch(e["tabela_sha256"])
            or type(dados["quantidade"]) is not int or dados["quantidade"] < 1
            or hashes_indice(pasta) != dados["arquivos"]):
        raise ValueError("Revisão inconsistente.")
    return dados, digest


@contextmanager
def abrir_copia(pasta, curso, selo=None, *, caminhos=None):
    """O Chroma pode escrever até durante uma busca. Nunca abrir o original."""
    from chromadb import PersistentClient
    with etapa("integridade"):
        dados, digest = _ler_revisao(pasta, curso, selo)
    with tempfile.TemporaryDirectory() as tmp:
        copia = Path(tmp)
        if caminhos is not None:
            caminhos.append(copia)
        with etapa("copiar"):
            shutil.copytree(pasta, copia, dirs_exist_ok=True, symlinks=True)
        if hashes_indice(copia) != dados["arquivos"]:
            raise ValueError("Índice alterado durante a cópia.")
        with PersistentClient(path=tmp) as cliente:
            yield cliente.get_collection("langchain"), dados, digest


def _extrair(pasta, curso, selo=None):
    from langchain_core.documents import Document
    with abrir_copia(pasta, curso, selo) as (colecao, dados, digest):
        e = dados["entradas"]
        registros = colecao.get(include=["documents", "metadatas"])
        if len(registros["ids"]) != dados["quantidade"]:
            raise ValueError("Quantidade de registros inconsistente.")
        docs = []
        ids = []
        textos = []
        base = BaseDisciplinas()
        linhas = zip(registros["ids"], registros["documents"], registros["metadatas"], strict=True)
        for i, (chave, texto, meta) in enumerate(sorted(linhas, key=lambda r: r[2]["chunk_index"])):
            if (chave != f"{pasta.name}:{i}" or meta["fragmento_id"] != chave
                    or meta["chunk_index"] != i or meta["revisao_id"] != pasta.name
                    or meta["curso"] != curso or meta["pdf_sha256"] != e["pdf_sha256"]
                    or meta["pipeline_versao"] != e["pipeline_versao"] or not texto.strip()):
                raise ValueError("Fragmento inconsistente.")
            ids.append(chave)
            docs.append(Document(page_content=texto, metadata=meta))
            if meta["tipo"] == "pdf":
                titulos = [meta[k] for k in ("Header 1", "Header 2", "Header 3") if k in meta]
                textos.append("\n".join([*titulos, texto]))
            elif meta["tipo"] in ("disciplina", "disciplina_eletiva"):
                base._adicionar(meta)
        if not textos or bool(e["tabela_sha256"]) != bool(base.por_curso):
            raise ValueError("PDF ou matriz incompatível com os registros.")
        if e["pipeline_versao"] == 2 and len(textos) != dados["qualidade"]["fragmentos"]:
            raise ValueError("Quantidade de fragmentos de PDF inconsistente.")
        validar_paginas(e, dados.get("qualidade"), docs)
        validar_registros(colecao, docs, ids)
        vetor = colecao.get(ids=ids[:1], include=["embeddings"])["embeddings"][0]
        if len(vetor) != 1024 or not colecao.query(
            query_embeddings=[vetor.tolist()], where={"curso": curso}, n_results=1
        )["ids"][0]:
            raise ValueError("Índice vetorial incompatível com BGE-M3.")
    return _referencia(e, pasta.name, digest), base, preparar_trechos("\f".join(textos))


def _metadado(valor):
    return (isinstance(valor, str) and valor.strip() and len(valor) <= 1024
            and all(c.isprintable() and c not in "<>" for c in valor)
            and "![" not in valor)


def _referencia(e, revisao, selo):
    # Fase 1 registrava o nome completo, mas não separava campus e versão.
    anterior = LEGADOS.get(e["curso"], {})
    defaults = anterior if anterior.get("nome") == e["nome"] else {}
    info = {k: e.get(k, defaults.get(k)) for k in ("nome", "campus", "versao")}
    if not all(_metadado(v) for v in info.values()):
        raise ValueError("Metadados insuficientes para publicação.")
    if "escopo" in e:
        info["delimitado"] = len(e["escopo"]) != e["total_original"]
    return dict(info, revisao=revisao, selo=selo, pdf_sha256=e["pdf_sha256"])


@lru_cache(maxsize=inteiro("PPC_FONTES_ENTRADAS", 6, 0))
def _carregar(pasta, curso, selo, assinatura):
    return _extrair(pasta, curso, selo)


def fontes(raiz, curso, info):
    pasta = _pasta(raiz, curso, info["revisao"])
    assinatura = []
    for p in sorted(pasta.rglob("*")):
        if p.is_symlink():
            raise ValueError("Link na revisão.")
        s = p.stat()
        assinatura.append((p.relative_to(pasta), s.st_ino, s.st_size, s.st_ctime_ns))
    # Limite pelo tamanho de origem. Objetos Python podem ocupar mais RAM.
    teto = inteiro("PPC_FONTES_MIB_POR_REVISAO", 32, 0) * 1024**2
    with etapa("fontes"), _fontes_lock:
        if sum(entrada[2] for entrada in assinatura) > teto:
            ref, base, textual = _extrair(pasta, curso, info["selo"])
        else:
            ref, base, textual = _carregar(pasta, curso, info["selo"], tuple(assinatura))
    if ref != info:
        raise ValueError("Publicação divergente da revisão.")
    return base, textual


@lru_cache(maxsize=2)
def _decodificar(bruto):
    dados = ler_json(bruto)
    eventos = dados["historico"]
    if dados["formato"] != 1 or not isinstance(eventos, list) or dados["versao"] != len(eventos):
        raise ValueError("Manifesto de publicações inválido.")
    estados = {}
    for evento in eventos:
        curso = evento["curso"]
        validar_curso(curso)
        ref = evento["publicacao"]
        if evento["acao"] == "reativar_legado":
            if ref is not None or curso not in LEGADOS or estados.get(curso, False) is not None:
                raise ValueError("Reativação inválida.")
            del estados[curso]
            continue
        if evento["acao"] == "desativar":
            if ref is not None:
                raise ValueError("Desativação inválida.")
        elif evento["acao"] not in ("publicar", "reverter") or not (
            isinstance(ref, dict) and HEX.fullmatch(ref["revisao"]) and HEX.fullmatch(ref["selo"])
            and HEX.fullmatch(ref["pdf_sha256"])
            and all(_metadado(ref[k]) for k in ("nome", "campus", "versao"))
        ):
            raise ValueError("Publicação inválida.")
        estados[curso] = ref
    if estados != dados["cursos"]:
        raise ValueError("Histórico e catálogo divergentes.")
    return dados


def _ler(raiz):
    arquivo = caminho_seguro(raiz, "publicacoes.json")
    try:
        bruto = arquivo.read_bytes()
    except FileNotFoundError:
        return {"formato": 1, "versao": 0, "cursos": {}, "historico": []}
    return _decodificar(bruto)


def catalogo(raiz):
    cursos = {k: dict(v) for k, v in LEGADOS.items()}
    dados = _ler(raiz)
    _sincronizar(raiz, dados)
    for curso, ref in dados["cursos"].items():
        if ref is None:
            cursos.pop(curso, None)
        else:
            cursos[curso] = dict(ref)
    return cursos


def status(raiz, curso):
    pasta_versoes(raiz, curso)
    estados = _ler(raiz)["cursos"]
    if curso not in estados:
        return {"estado": "legado" if curso in LEGADOS else "nao_publicado"}
    ref = estados[curso]
    return {"estado": "desativado"} if ref is None else dict(ref, estado="publicado")


def historico(raiz, curso):
    pasta_versoes(raiz, curso)
    return [dict(e, publicacao=dict(e["publicacao"]) if e["publicacao"] else None)
            for e in _ler(raiz)["historico"] if e["curso"] == curso]


def _gravar(raiz, dados):
    fd, tmp = tempfile.mkstemp(dir=raiz, prefix=".publicacoes-")
    try:
        with os.fdopen(fd, "w", encoding="utf8") as f:
            json.dump(dados, f, ensure_ascii=False, indent=2)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, raiz / "publicacoes.json")
    finally:
        Path(tmp).unlink(missing_ok=True)


def _alterar(raiz, curso, acao, revisao=None):
    raiz = Path(raiz)
    pasta_versoes(raiz, curso)
    raiz.mkdir(parents=True, exist_ok=True)
    with caminho_seguro(raiz, ".publicacoes.lock").open("a") as trava:
        fcntl.flock(trava, fcntl.LOCK_EX)
        dados = _ler(raiz)
        anteriores = [e["publicacao"] for e in dados["historico"]
                      if e["curso"] == curso and e["publicacao"]]
        ref = None
        if acao == "reativar_legado":
            if anteriores or curso not in LEGADOS or dados["cursos"].get(curso, False) is not None:
                raise ValueError("Somente um legado desativado sem migração pode ser restaurado.")
        elif acao == "desativar":
            if curso not in LEGADOS and not anteriores:
                raise ValueError("Curso não publicado.")
        else:
            pasta = _pasta(raiz, curso, revisao)
            previa = next((r for r in anteriores if r["revisao"] == revisao), None)
            if acao == "reverter" and not previa:
                raise ValueError("Revisão sem publicação anterior.")
            ref, _, _ = _extrair(pasta, curso, previa["selo"] if previa else None)
            if previa and previa != ref:
                raise ValueError("Revisão alterada após publicação.")
        if acao == "reativar_legado" or curso not in dados["cursos"] or dados["cursos"][curso] != ref:
            estados = {**dados["cursos"], curso: ref}
            if acao == "reativar_legado":
                del estados[curso]
            evento = dict(curso=curso, acao=acao, publicacao=ref,
                          data=datetime.now(timezone.utc).isoformat())
            _gravar(raiz, dict(dados, versao=dados["versao"] + 1,
                               cursos=estados,
                               historico=[*dados["historico"], evento]))
        _sincronizar(raiz, _ler(raiz))
        return status(raiz, curso)


def publicar(raiz, curso, revisao):
    return _alterar(raiz, curso, "publicar", revisao)


def reverter(raiz, curso, revisao):
    return _alterar(raiz, curso, "reverter", revisao)


def reativar_legado(raiz, curso):
    return _alterar(raiz, curso, "reativar_legado")


def desativar(raiz, curso):
    return _alterar(raiz, curso, "desativar")


# Exclusão mútua cobre o uso inteiro do cliente. A expulsão nunca fecha
# um cliente em consulta. O BGE, o Ollama e as rotas diretas ficam fora.
_trava = Lock()
_fontes_lock = Lock()
_replicas = OrderedDict()
_manifesto = None


def _fechar(chave):
    pilha, _, _, _ = _replicas.pop(chave)
    with etapa("fechar_chroma"):
        pilha.close()


def limpar_replicas():
    with _trava:
        for chave in list(_replicas):
            _fechar(chave)


atexit.register(limpar_replicas)


def _sincronizar(raiz, dados):
    global _manifesto
    chave = (Path(raiz).resolve(), dados["versao"], dados["cursos"])
    if chave != _manifesto:
        with _fontes_lock:
            if chave != _manifesto:
                limpar_replicas()
                _carregar.cache_clear()
                _manifesto = chave


@contextmanager
def _replica(pasta, curso, selo, ativa):
    limite = inteiro("PPC_CHROMA_COPIAS", 2, 0)
    teto = inteiro("PPC_CHROMA_MIB", 128, 0) * 1024**2
    with etapa("fila_chroma"):
        _trava.acquire()
    try:
        chave = (pasta.resolve(), curso, selo)
        existente = _replicas.pop(chave, None)
        with (existente[0] if existente else ExitStack()) as pilha:
            if existente:
                _, recurso, _, caminho = existente
                with etapa("integridade"):
                    _ler_revisao(pasta, curso, selo)
            else:
                while _replicas and len(_replicas) >= limite:
                    _fechar(next(iter(_replicas)))
                caminhos = []
                with etapa("abrir_chroma"):
                    recurso = pilha.enter_context(abrir_copia(pasta, curso, selo, caminhos=caminhos))
                caminho = caminhos[0]
            yield recurso
            # Inclui arquivos criados pelo motor. O teto vale para retenção,
            # não para o espaço transitório de uma abertura sem cache.
            tamanho = sum(p.stat().st_size for p in caminho.rglob("*") if p.is_file())
            if ativa and limite and tamanho <= teto:
                while _replicas and sum(r[2] for r in _replicas.values()) + tamanho > teto:
                    _fechar(next(iter(_replicas)))
                _replicas[chave] = (pilha.pop_all(), recurso, tamanho, caminho)
    finally:
        _trava.release()


def buscar_individual(raiz, curso, info, pergunta):
    from banco_utils import carregar_embeddings
    pasta = _pasta(raiz, curso, info["revisao"])
    vetor = carregar_embeddings(apenas_local=True).embed_query(pergunta)
    manifesto = _ler(raiz)
    _sincronizar(raiz, manifesto)
    ativa = manifesto["cursos"].get(curso) == info
    with _replica(pasta, curso, info["selo"], ativa) as (colecao, dados, _):
        with etapa("consulta_chroma"):
            resultado = colecao.query(query_embeddings=[vetor], n_results=min(2, dados["quantidade"]),
                                      where={"curso": curso})
        trechos = []
        for texto, meta in zip(resultado["documents"][0], resultado["metadatas"][0], strict=True):
            if meta["curso"] != curso or meta["revisao_id"] != pasta.name:
                raise ValueError("Resultado de outra revisão.")
            titulos = [meta[k] for k in ("Header 1", "Header 2", "Header 3") if k in meta]
            trechos.append("\n".join([*titulos, texto]))
        if not trechos:
            raise ValueError("Busca individual sem registros.")
        return trechos
