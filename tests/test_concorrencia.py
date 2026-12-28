"""Concorrência interna. O teste de navegador é um executável separado."""
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier, Event, Lock
import time
import unittest
from unittest.mock import patch

import requests

import banco_utils as banco
from cursos_config import CURSOS
from desempenho import Admissao, Sobrecarga, medir, etapa, classificar
import rag_ppc
from resposta_estruturada import BaseDisciplinas
from scripts.benchmark_ppc import NIVEIS, rodada, estatisticas


class ConcorrenciaTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.base = BaseDisciplinas.dos_cursos(CURSOS)

    def test_inicializacao_unica(self):
        banco._modelo.cache_clear()
        self.addCleanup(banco._modelo.cache_clear)
        with patch("langchain_huggingface.HuggingFaceEmbeddings") as modelo, patch("torch.set_num_threads"):
            barreira = Barrier(10)

            def obter(i):
                barreira.wait(5)
                return banco.carregar_embeddings(apenas_local=True)

            with ThreadPoolExecutor(10) as ex:
                recursos = list(ex.map(obter, range(10)))
            self.assertEqual(len(set(map(id, recursos))), 1)
            modelo.assert_called_once()

    def test_limite_de_inferencia(self):
        ativos = pico = 0
        trava = Lock()

        class Modelo:
            def embed_query(self, texto):
                nonlocal ativos, pico
                with trava:
                    ativos += 1
                    pico = max(pico, ativos)
                time.sleep(.01)
                with trava:
                    ativos -= 1
                return texto

        from threading import BoundedSemaphore
        with patch.object(banco, "_inferencias", BoundedSemaphore(2)), ThreadPoolExecutor(10) as ex:
            recurso = banco.EmbeddingsControlados(Modelo())
            self.assertEqual(list(ex.map(recurso.embed_query, range(10))), list(range(10)))
        self.assertEqual(pico, 2)

    def test_contextos_e_metricas_por_usuario(self):
        for n in NIVEIS:
            barreira = Barrier(n)
            def chamada(i):
                disciplina = ("Programação II", "Estrutura de Dados II")[i % 2]
                memoria = [{"role": "user", "content": "Qual a carga horária de " + disciplina + "?"},
                           {"role": "assistant", "content": disciplina}]
                with medir() as metrica:
                    with etapa("sincronizacao"):
                        barreira.wait(10)
                    _, d = rag_ppc.consultar("E a carga horária dela?", memoria, self.base,
                                             "ciencia_computacao", None, True, None, "", "")
                    self.assertEqual(d["entidade"], disciplina)
                self.assertNotIn(disciplina, str(metrica))
                return metrica
            with ThreadPoolExecutor(n) as ex:
                metricas = list(ex.map(chamada, range(n)))
            self.assertEqual(len({id(m) for m in metricas}), n)

    def test_ollama_ocupado_preserva_resposta_direta(self):
        fila = Admissao(1, 0, 1, 2)
        entrou, sair = Event(), Event()

        def ocupar(*, fim):
            entrou.set()
            sair.wait(3)

        with patch.object(rag_ppc, "ollama", fila), ThreadPoolExecutor(1) as ex:
            f = ex.submit(fila.executar, ocupar)
            try:
                self.assertTrue(entrou.wait(2))
                with self.assertRaises(Sobrecarga):
                    rag_ppc.selecionar("", "", "", 1)
                texto, d = rag_ppc.consultar("Qual é a carga horária de Programação II?", [], self.base,
                                             "ciencia_computacao", None, True, None, "", "")
                self.assertIn("100h", texto)
                self.assertEqual(d["caminho"], "direto")
            finally:
                sair.set()
            f.result()

    def test_prazo_nao_libera_vaga_ocupada(self):
        fila = Admissao(1, 0, 0, .05)
        sair = Event()
        try:
            with self.assertRaises(TimeoutError):
                fila.executar(lambda fim: sair.wait(1))
            with self.assertRaises(Sobrecarga):
                fila.executar(lambda fim: 1)
        finally:
            sair.set()

    def test_http_e_erros(self):
        with patch("rag_ppc.requests.post") as post:
            for codigo in (429, 503):
                post.return_value.__enter__.return_value.status_code = codigo
                with self.assertRaises(Sobrecarga):
                    rag_ppc.selecionar("", "", "", 1)
        self.assertEqual(classificar(requests.Timeout()), "timeout")
        self.assertEqual(classificar(ValueError()), "falha_tecnica")
        self.assertEqual(classificar(Sobrecarga()), "sobrecarga")

    def test_benchmark(self):
        def sintetico(caso, memoria):
            memoria[caso] = True
            return dict(rota="V", resultado="recusa", total=.02)
        r, linhas = rodada(5, 10, 0, [1], sintetico)
        self.assertEqual(r["taxa_erros"], 0)
        linhas.append(dict(resultado="timeout", total=70))
        self.assertEqual(estatisticas(linhas)["p99"], .02)
