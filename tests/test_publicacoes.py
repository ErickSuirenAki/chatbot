"""Publicações isoladas, com Chroma real e vetores sintéticos."""
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import tempfile
from threading import Event
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from langchain_core.documents import Document
from streamlit.testing.v1 import AppTest

import banco_utils
import indexacao_ppc
import processar_pdf
import publicacoes_ppc as p

VETOR = [1.] + [0.] * 1023
CURSO = "ciencia_computacao"


class PublicacoesTest(unittest.TestCase):
    def setUp(self):
        self.raiz = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.global_ = self.raiz / "ativo.json"
        self.global_.write_bytes(b'{"versao":"abc"}')
        self.cursos = {}
        self.enterContext(patch.object(processar_pdf, "CURSOS", self.cursos))
        self.enterContext(patch.object(processar_pdf, "CHROMA_PATH", self.raiz))
        self.modelo = self.enterContext(patch.object(indexacao_ppc, "carregar_embeddings")).return_value
        self.modelo.embed_documents.side_effect = lambda docs: [VETOR for _ in docs]
        self.modelo.embed_query.return_value = VETOR
        self.enterContext(patch.object(banco_utils, "carregar_embeddings", return_value=self.modelo))
        self.enterContext(patch.object(processar_pdf, "processar_pdf_do_curso", self.converter))
        self.enterContext(patch.object(processar_pdf, "carregar_tabela", self.tabela))
        self.manifesto = self.raiz / "publicacoes.json"

    @staticmethod
    def tabela(pasta):
        carga = int((Path(pasta) / "tabela.py").read_text())
        return SimpleNamespace(MATRIZ_CURRICULAR={1: [{"disciplina": "Algoritmos", "ch": carga}]},
                               ELETIVAS=[])

    @staticmethod
    def converter(curso, pasta, arquivo):
        from extracao_ppc import sha_pdf
        qualidade = json.dumps(dict(total=1, nativas=1, ocr=0, brancas=0, falhas=0, omitidas=0,
                                    validos=100, fragmentos=1, pdf_sha256=sha_pdf(Path(pasta) / "ppc.pdf")))
        return [Document(page_content=(Path(pasta) / "ppc.pdf").read_text(), metadata={"curso": curso, "qualidade": qualidade})]

    def criar(self, curso=CURSO, carga=60):
        pasta = self.raiz / curso
        pasta.mkdir(exist_ok=True)
        (pasta / "ppc.pdf").write_text(f"%PDF-1.7 objetivo etapa {carga}")
        (pasta / "tabela.py").write_text(str(carga))
        self.cursos[curso] = dict(pasta=str(pasta), nome=f"Curso {curso} {carga}",
                                  campus="Local", versao=str(carga))
        return processar_pdf.processar_curso(curso)

    def publicar(self, curso=CURSO, carga=60):
        pasta = self.criar(curso, carga)
        p.publicar(self.raiz, curso, pasta.name)
        return pasta

    def test_publicacao_idempotente_global_e_integridade(self):
        pasta = self.publicar()
        antes = self.manifesto.read_bytes()
        p.publicar(self.raiz, CURSO, pasta.name)
        self.assertEqual(antes, self.manifesto.read_bytes())
        self.assertEqual(p.listar(self.raiz, CURSO), [pasta.name])
        self.assertEqual(p.status(self.raiz, CURSO)["revisao"], pasta.name)
        self.assertEqual(self.global_.read_bytes(), b'{"versao":"abc"}')
        self.assertEqual(indexacao_ppc.hashes_indice(pasta), json.loads((pasta / "revisao.json").read_text())["arquivos"])

    def test_inexistente(self):
        with self.assertRaises(FileNotFoundError):
            p.publicar(self.raiz, CURSO, "0"*64)
        self.assertFalse(self.manifesto.exists())

    def test_danificada(self):
        pasta = self.criar()
        (pasta / "chroma.sqlite3").write_bytes(b"erro")
        with self.assertRaises(ValueError):
            p.publicar(self.raiz, CURSO, pasta.name)
        self.assertFalse(self.manifesto.exists())

    def test_reversao_exige_historico_e_nao_reindexa(self):
        primeira = self.publicar()
        outra = self.criar(carga=90)
        with self.assertRaises(ValueError):
            p.reverter(self.raiz, CURSO, outra.name)
        p.publicar(self.raiz, CURSO, outra.name)
        self.modelo.reset_mock()
        p.reverter(self.raiz, CURSO, primeira.name)
        self.modelo.embed_documents.assert_not_called()
        self.assertEqual(p.catalogo(self.raiz)[CURSO]["versao"], "60")
        self.assertTrue(outra.exists())
        self.assertEqual(len(p.historico(self.raiz, CURSO)), 3)

    def test_desativar_legado(self):
        p.desativar(self.raiz, CURSO)
        self.assertNotIn(CURSO, p.catalogo(self.raiz))
        self.assertEqual(p.status(self.raiz, CURSO)["estado"], "desativado")
        self.assertEqual(p.status(self.raiz, "pedagogia")["estado"], "legado")

    def test_falha_atomica(self):
        self.publicar()
        antes = self.manifesto.read_bytes()
        nova = self.criar(carga=90)
        with patch("publicacoes_ppc.os.replace", side_effect=OSError), self.assertRaises(OSError):
            p.publicar(self.raiz, CURSO, nova.name)
        self.assertEqual(antes, self.manifesto.read_bytes())

    def test_publicacoes_concorrentes(self):
        cursos = {c: self.criar(c).name for c in ("novo", "outro")}
        with ThreadPoolExecutor(2) as executor:
            resultados = [executor.submit(p.publicar, self.raiz, c, r) for c, r in cursos.items()]
            for resultado in resultados:
                resultado.result(timeout=20)
        for c, r in cursos.items():
            self.assertEqual(p.catalogo(self.raiz)[c]["revisao"], r)

    def test_replicas_invalidadas_e_integridade(self):
        primeira = self.publicar()
        self.addCleanup(p.limpar_replicas)

        def buscar():
            ref = p.catalogo(self.raiz)[CURSO]
            return p.buscar_individual(self.raiz, CURSO, ref, "objetivos")

        with patch.object(p.shutil, "copytree", wraps=p.shutil.copytree) as copiar:
            buscar()
            total = copiar.call_count
            buscar()
            self.assertEqual(total, copiar.call_count)
        caminho = next(iter(p._replicas.values()))[3]
        self.publicar(carga=90)
        self.assertFalse(caminho.exists())
        self.assertIn("90", str(buscar()))
        p.reverter(self.raiz, CURSO, primeira.name)
        self.assertFalse(p._replicas)
        self.assertIn("60", str(buscar()))
        p.desativar(self.raiz, CURSO)
        self.assertFalse(p._replicas)
        p.reverter(self.raiz, CURSO, primeira.name)
        buscar()
        (primeira / "chroma.sqlite3").write_bytes(b"corrompido")
        with self.assertRaises(ValueError):
            buscar()
        self.assertFalse(p._replicas)

    def test_expulsao_espera_leitor_e_respeita_teto(self):
        import os
        pasta = self.publicar()
        ref = p.catalogo(self.raiz)[CURSO]
        self.addCleanup(p.limpar_replicas)
        with ThreadPoolExecutor(1) as ex:
            with p._replica(pasta, CURSO, ref["selo"], True):
                limpeza = ex.submit(p.limpar_replicas)
                self.assertFalse(limpeza.done())
            limpeza.result(timeout=10)
        self.assertFalse(p._replicas)
        with patch.dict(os.environ, PPC_CHROMA_MIB="0"):
            p.buscar_individual(self.raiz, CURSO, ref, "objetivos")
            self.assertFalse(p._replicas)

    def test_catalogo_e_cache(self):
        pasta = self.criar("novo")
        self.assertNotIn("novo", p.catalogo(self.raiz))
        p.publicar(self.raiz, "novo", pasta.name)
        ref = p.catalogo(self.raiz)["novo"]
        base = p.fontes(self.raiz, "novo", ref)[0]
        self.assertIs(base, p.fontes(self.raiz, "novo", ref)[0])
        self.publicar("novo", 90)
        nova = p.catalogo(self.raiz)["novo"]
        self.assertNotEqual(nova["nome"], ref["nome"])
        self.assertIsNot(base, p.fontes(self.raiz, "novo", nova)[0])
        (pasta / "chroma.sqlite3").unlink()
        with self.assertRaises(ValueError):
            p.fontes(self.raiz, "novo", ref)

    def test_fontes_independentes_dos_originais(self):
        self.publicar()
        (self.raiz / CURSO / "ppc.pdf").write_text("alterado")
        (self.raiz / CURSO / "tabela.py").write_text("90")
        ref = p.catalogo(self.raiz)[CURSO]
        base, textual = p.fontes(self.raiz, CURSO, ref)
        self.assertEqual(base.todas_por_curso[CURSO][0]["ch"], 60)
        self.assertIn("etapa 60", textual[0][0][0])
        self.assertIn("60", str(p.buscar_individual(self.raiz, CURSO, ref, "objetivos")))

    def test_consulta_durante_publicacao(self):
        self.publicar()
        ref = p.catalogo(self.raiz)[CURSO]
        inicio, continuar = Event(), Event()

        def aguardar(pergunta):
            inicio.set()
            self.assertTrue(continuar.wait(20))
            return VETOR

        self.modelo.embed_query.side_effect = aguardar
        with ThreadPoolExecutor() as executor:
            consulta = executor.submit(p.buscar_individual, self.raiz, CURSO, ref, "objetivos")
            self.assertTrue(inicio.wait(10))
            try:
                self.publicar(carga=90)
            finally:
                continuar.set()
            resultado = str(consulta.result())
        self.assertIn("60", resultado)
        self.assertNotIn("90", resultado)

    def test_caminhos_e_links(self):
        for curso, rev in [("../curso", "a"*64), ("", "a"*64), ("a", "../x"), ("a", "/tmp")]:
            with self.assertRaises(ValueError):
                p.publicar(self.raiz, curso, rev)
        pasta = self.criar()
        (pasta / "link").symlink_to(self.global_)
        with self.assertRaises(ValueError):
            p.publicar(self.raiz, CURSO, pasta.name)
        (pasta.parent / ("a"*64)).symlink_to(pasta)
        with self.assertRaises(ValueError):
            p.publicar(self.raiz, CURSO, "a"*64)

    def app(self):
        for nome in ("catalogo", "fontes", "buscar_individual"):
            funcao = getattr(p, nome)
            self.enterContext(patch.object(p, nome, lambda raiz, *args, f=funcao: f(self.raiz, *args)))
        self.global_mock = self.enterContext(patch.object(banco_utils, "caminho_banco", return_value=self.raiz))
        self.post = self.enterContext(patch("requests.post"))
        self.post.return_value.__enter__.return_value.iter_lines.return_value = [b'{"response":"ok","done":true}']
        return AppTest.from_file("appOllamaLocal.py", default_timeout=20).run()

    def test_interface_legado_e_publicado(self):
        pronta = self.criar()
        pdf = self.raiz / "legado.pdf"
        pdf.write_text("%PDF-1.7")
        self.enterContext(patch.dict(p.LEGADOS[CURSO], arquivo_pdf=str(pdf)))
        self.enterContext(patch("busca_ppc.ler_ppc", return_value="Objetivo legado"))
        (self.raiz / "chroma.sqlite3").touch()
        banco = self.enterContext(patch("langchain_chroma.Chroma")).return_value
        banco.as_retriever.return_value.invoke.return_value = []
        app = self.app()
        app.chat_input[0].set_value("Qual o objetivo do curso?").run()
        self.global_mock.assert_called_once()
        banco.as_retriever.return_value.invoke.assert_called_once()
        p.publicar(self.raiz, CURSO, pronta.name)
        self.post.reset_mock()
        app.chat_input[0].set_value("Qual o objetivo do curso?").run()
        self.assertFalse(app.exception)
        self.global_mock.assert_called_once()
        self.modelo.embed_query.assert_called_once()
        self.assertIn("etapa 60", self.post.call_args.kwargs["json"]["prompt"])
        app.chat_input[0].set_value("Quantas horas teóricas tem Algoritmos?").run()
        self.assertTrue(any("60h" in m.value for m in app.markdown))
        p.desativar(self.raiz, CURSO)
        app.run()
        self.assertFalse(app.exception)
        self.assertNotEqual(app.session_state["curso_atual"], CURSO)

    def test_interface_falha_sem_fallback(self):
        pasta = self.publicar()
        app = self.app()
        (pasta / "chroma.sqlite3").unlink()
        with self.assertLogs(level="ERROR"):
            app.chat_input[0].set_value("Qual a carga horária total do curso?").run()
        self.assertTrue(app.error)
        self.global_mock.assert_not_called()
        self.post.assert_not_called()

    def test_erro_semantico_nao_consulta_legado(self):
        self.publicar()
        app = self.app()
        self.modelo.embed_query.side_effect = RuntimeError("indisponível")
        with self.assertLogs(level="ERROR"):
            app.chat_input[0].set_value("Qual o objetivo do curso?").run()
        self.assertTrue(app.warning)
        self.global_mock.assert_not_called()
        self.post.assert_not_called()

    def test_manifesto_inconsistente_nao_retorna_legado(self):
        p.desativar(self.raiz, CURSO)
        dados = json.loads(self.manifesto.read_text())
        dados["cursos"].clear()
        self.manifesto.write_text(json.dumps(dados))
        with self.assertRaises(ValueError):
            p.catalogo(self.raiz)

    def test_reversao_danificada_preserva_atual(self):
        antiga = self.publicar()
        atual = self.publicar(carga=90)
        (antiga / "chroma.sqlite3").unlink()
        with self.assertRaises(ValueError):
            p.reverter(self.raiz, CURSO, antiga.name)
        self.assertEqual(p.catalogo(self.raiz)[CURSO]["revisao"], atual.name)

    def test_cli(self):
        from contextlib import redirect_stdout
        from io import StringIO
        import administrar_ppcs
        pasta = self.criar()
        for comando in ("listar", "publicar", "status", "historico", "desativar", "reverter"):
            args = ["--raiz", str(self.raiz), comando, "--curso", CURSO]
            if comando in ("publicar", "reverter"):
                args.extend(["--revisao", pasta.name])
            with redirect_stdout(StringIO()) as saida:
                administrar_ppcs.main(args)
            self.assertTrue(json.loads(saida.getvalue()))
        self.assertEqual(p.catalogo(self.raiz)[CURSO]["revisao"], pasta.name)

    def test_erro_ocr_mantem_publicacao_anterior(self):
        antiga = self.publicar()
        antes = self.manifesto.read_bytes()
        with patch.object(processar_pdf, "processar_pdf_do_curso", side_effect=RuntimeError("Falha de OCR")):
            with self.assertRaisesRegex(RuntimeError, "Falha de OCR"):
                self.criar(carga=90)
        self.assertEqual(antes, self.manifesto.read_bytes())
        self.assertEqual(p.status(self.raiz, CURSO)["revisao"], antiga.name)
        self.assertEqual(p.listar(self.raiz, CURSO), [antiga.name])
