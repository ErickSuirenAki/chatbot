"""Tempos por requisição, sem parâmetros de consulta nem estado de conversa."""
from contextlib import contextmanager
from contextvars import ContextVar
from concurrent.futures import Future
from threading import BoundedSemaphore, Thread
from time import monotonic
import os

import requests
from urllib3.exceptions import ReadTimeoutError

_atual = ContextVar("tempos", default=None)


def inteiro(nome, padrao, minimo=1):
    valor = int(os.getenv(nome, padrao))
    if valor < minimo:
        raise ValueError(f"Valor inválido para {nome}")
    return valor


@contextmanager
def medir():
    tempos = {}
    token = _atual.set(tempos)
    try:
        with etapa("total"):
            yield tempos
    finally:
        _atual.reset(token)


@contextmanager
def etapa(nome):
    tempos = _atual.get()
    inicio = monotonic()
    try:
        yield
    finally:
        if tempos is not None:
            tempos[nome] = tempos.get(nome, 0) + monotonic() - inicio


class Sobrecarga(RuntimeError):
    pass


def marcar(nome):
    tempos = _atual.get()
    if tempos is not None:
        tempos[nome] = 1


def classificar(exc):
    if isinstance(exc, Sobrecarga):
        return "sobrecarga"
    if isinstance(exc, (TimeoutError, requests.Timeout)) or (
            isinstance(exc, requests.ConnectionError) and isinstance(exc.__context__, (TimeoutError, ReadTimeoutError))):
        return "timeout"
    return "falha_tecnica"


class Admissao:
    """O prazo do usuário não libera uma vaga com HTTP ainda em andamento."""
    def __init__(self, ativas, fila, espera, prazo):
        self.total = BoundedSemaphore(ativas + fila)
        self.ativas = BoundedSemaphore(ativas)
        self.espera, self.prazo = espera, prazo

    def executar(self, funcao, *args):
        fim = monotonic() + self.prazo
        with etapa("fila_ollama"):
            if not self.total.acquire(False):
                raise Sobrecarga()
            if not self.ativas.acquire(timeout=min(self.espera, self.prazo)):
                self.total.release()
                raise Sobrecarga()

        futuro = Future()

        def executar_http():
            try:
                try:
                    resultado = funcao(*args, fim=fim)
                finally:
                    self.ativas.release()
                    self.total.release()
            except BaseException as erro:
                futuro.set_exception(erro)
            else:
                futuro.set_result(resultado)

        with etapa("ollama"):
            try:
                Thread(target=executar_http, daemon=True).start()
            except BaseException:
                self.ativas.release()
                self.total.release()
                raise
            return futuro.result(timeout=max(0, fim-monotonic()))


# Vagas só para a recuperação híbrida. Perguntas estruturadas seguem independentes.
_recuperacoes = BoundedSemaphore(inteiro("PPC_RECUPERACOES_ATIVAS", 8))


@contextmanager
def admitir_recuperacao():
    if not _recuperacoes.acquire(False):
        raise Sobrecarga()
    try:
        yield
    finally:
        _recuperacoes.release()


ollama = Admissao(inteiro("PPC_OLLAMA_ATIVAS", 1), inteiro("PPC_OLLAMA_FILA", 4, 0),
                  inteiro("PPC_OLLAMA_ESPERA", 5, 0), inteiro("PPC_OLLAMA_PRAZO", 60))
