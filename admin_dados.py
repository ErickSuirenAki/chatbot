"""Persistência privada do painel. O chatbot não acessa este banco."""
from contextlib import contextmanager
from datetime import datetime, timezone
import hashlib
import hmac
import os
from pathlib import Path
import re
import secrets
import sqlite3
import time

from indexacao_ppc import caminho_seguro


def agora():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def diretorio():
    raiz = Path(os.getenv("PPC_ADMIN_DIR", "~/.local/share/unir-ppcs")).expanduser().absolute()
    if any(p.is_symlink() for p in (raiz, *raiz.parents)):
        raise ValueError("Diretório administrativo não pode conter links.")
    raiz.mkdir(mode=0o700, parents=True, exist_ok=True)
    return raiz


def banco():
    return Path(os.getenv("PPC_CHROMA_DIR", "chroma_db"))


@contextmanager
def conexao():
    arquivo = caminho_seguro(diretorio(), "painel.sqlite3")
    # Criar com permissão restrita mesmo se a umask do host for permissiva.
    if not arquivo.exists():
        try:
            fd = os.open(arquivo, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        except FileExistsError:
            caminho_seguro(arquivo.parent, arquivo.name)
        else:
            os.close(fd)
    if not arquivo.is_file() or arquivo.stat().st_nlink != 1:
        raise ValueError("Arquivo administrativo inválido.")
    for sufixo in ("-journal", "-wal", "-shm"):
        caminho_seguro(arquivo.parent, arquivo.name + sufixo)
    db = sqlite3.connect(arquivo, timeout=30)
    db.row_factory = sqlite3.Row
    try:
        with db:
            db.execute("BEGIN IMMEDIATE")
            yield db
    finally:
        db.close()


def iniciar():
    with conexao() as db:
        db.executescript("""
        CREATE TABLE IF NOT EXISTS sessoes (
          id TEXT PRIMARY KEY, usuario TEXT, inicio REAL, acesso REAL, credencial TEXT);
        CREATE TABLE IF NOT EXISTS falhas (instante REAL);
        CREATE TABLE IF NOT EXISTS documentos (
          sha TEXT PRIMARY KEY, total INTEGER, tamanho INTEGER, criado TEXT);
        CREATE TABLE IF NOT EXISTS fichas (
          id INTEGER PRIMARY KEY, curso TEXT, dados TEXT, sha TEXT, paginas TEXT, criado TEXT,
          UNIQUE(curso,dados,sha,paginas));
        CREATE TABLE IF NOT EXISTS tarefas (
          id INTEGER PRIMARY KEY, ficha INTEGER, tipo TEXT, modo TEXT, origem INTEGER,
          usuario TEXT, estado TEXT, criada TEXT, inicio TEXT, fim TEXT, erro TEXT,
          cancelar INTEGER DEFAULT 0, resultado TEXT, selo TEXT, decisao TEXT,
          revisao TEXT, progresso TEXT, refazer TEXT);
        CREATE UNIQUE INDEX IF NOT EXISTS ativa ON tarefas(ficha)
          WHERE estado IN ('fila','executando');
        CREATE TABLE IF NOT EXISTS edicoes (
          tarefa INTEGER PRIMARY KEY, ficha INTEGER, usuario TEXT, data TEXT, pagina INTEGER,
          anterior TEXT, posterior TEXT, motivo TEXT);
        CREATE TABLE IF NOT EXISTS matrizes (
          id INTEGER PRIMARY KEY, ficha INTEGER, dados TEXT, selo TEXT, estado TEXT, usuario TEXT,
          data TEXT, avisos TEXT);
        CREATE TABLE IF NOT EXISTS vinculos (tarefa INTEGER PRIMARY KEY, matriz INTEGER);
        CREATE TABLE IF NOT EXISTS logs (tarefa INTEGER, data TEXT, mensagem TEXT);
        CREATE TABLE IF NOT EXISTS auditoria (
          id INTEGER PRIMARY KEY, data TEXT, usuario TEXT, operacao TEXT, curso TEXT,
          documento TEXT, revisao TEXT, resultado TEXT, detalhe TEXT);
        """)


def registrar(db, usuario, operacao, curso=None, documento=None, revisao=None,
              resultado="sucesso", detalhe=""):
    db.execute("INSERT INTO auditoria VALUES(NULL,?,?,?,?,?,?,?,?)",
               (agora(), usuario, operacao, curso, documento, revisao, resultado, detalhe[:500]))


def _derivar(senha, sal):
    return hashlib.scrypt(senha.encode(), salt=sal, n=2**17, r=8, p=1,
                          maxmem=192*1024**2, dklen=32)


def gerar_hash(senha):
    if not 14 <= len(senha) <= 256:
        raise ValueError("Use entre 14 e 256 caracteres.")
    sal = secrets.token_bytes(16)
    return sal.hex() + ":" + _derivar(senha, sal).hex()


def _credencial():
    usuario = os.getenv("PPC_ADMIN_USER", "")
    valor = os.getenv("PPC_ADMIN_HASH", "")
    segredo = os.getenv("PPC_ADMIN_HASH_FILE")
    if segredo:
        try:
            with Path(segredo).open(encoding="ascii") as f:
                valor = f.read(128).strip()
        except (OSError, UnicodeError):
            raise PermissionError("Configuração administrativa indisponível.") from None
    if not re.fullmatch("[A-Za-z0-9_.@-]{1,120}", usuario) or not re.fullmatch("[0-9a-f]{32}:[0-9a-f]{64}", valor):
        raise PermissionError("Acesso administrativo sem configuração válida.")
    return usuario, valor


def _digest(texto):
    return hashlib.sha256(texto.encode()).hexdigest()


def autenticar(nome, senha):
    usuario, valor = _credencial()
    sal, esperado = valor.split(":")
    with conexao() as db:
        instante = time.time()
        db.execute("DELETE FROM falhas WHERE instante <= ?", (instante-300,))
        if db.execute("SELECT count(*) FROM falhas").fetchone()[0] >= 5:
            raise PermissionError("Muitas tentativas. Aguarde cinco minutos.")
        if (isinstance(senha, str) and 14 <= len(senha) <= 256 and hmac.compare_digest(_derivar(senha, bytes.fromhex(sal)).hex(), esperado)
                and nome == usuario):
            token = secrets.token_urlsafe(32)
            db.execute("DELETE FROM sessoes WHERE inicio < ?", (instante-28800,))
            db.execute("INSERT INTO sessoes VALUES(?,?,?,?,?)",
                       (_digest(token), usuario, instante, instante, _digest(valor)))
            db.execute("DELETE FROM falhas")
            registrar(db, usuario, "login")
            return token
        db.execute("INSERT INTO falhas VALUES(?)", (instante,))
        registrar(db, "anônimo", "login", resultado="negado")
    raise PermissionError("Usuário ou senha inválidos.")


def autorizar(db, token, *, renovar=True):
    usuario, valor = _credencial()
    if not isinstance(token, str) or not re.fullmatch(r"[A-Za-z0-9_-]{43}", token):
        raise PermissionError("Sessão ausente ou expirada.")
    s = db.execute("SELECT * FROM sessoes WHERE id=?", (_digest(token or ""),)).fetchone()
    t = time.time()
    if (not s or s["usuario"] != usuario or s["credencial"] != _digest(valor)
            or t-s["inicio"] >= 28800 or t-s["acesso"] >= 1800):
        raise PermissionError("Sessão ausente ou expirada.")
    if renovar:
        db.execute("UPDATE sessoes SET acesso=? WHERE id=?", (t, s["id"]))
    return usuario


def sair(token):
    with conexao() as db:
        usuario = autorizar(db, token)
        db.execute("DELETE FROM sessoes WHERE id=?", (_digest(token),))
        registrar(db, usuario, "logout")


if __name__ == "__main__":
    from getpass import getpass
    print(gerar_hash(getpass("Nova senha administrativa: ")))
