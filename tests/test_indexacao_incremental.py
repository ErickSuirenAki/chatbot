"""Usa somente PDFs sintéticos, vetores simulados e bancos temporários."""
import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from langchain_core.documents import Document

import indexacao_ppc as indice
import processar_pdf as pdf


class IndexacaoTest(unittest.TestCase):
    def setUp(self):
        self.raiz = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.banco = self.raiz / "chroma_db"
        self.global_anterior = self.banco / "versoes" / "abc" / "chroma.sqlite3"
        self.global_anterior.parent.mkdir(parents=True)
        self.global_anterior.write_bytes(b"base de teste")
        self.ativo = self.banco / "ativo.json"
        self.ativo.write_text('{"versao":"abc"}')
        self.cursos = {}
        for nome in ("teste", "outro"):
            pasta = self.raiz / nome
            pasta.mkdir()
            (pasta / "ppc.pdf").write_bytes(b"%PDF-1.7 teste")
            self.cursos[nome] = {"nome": nome, "pasta": str(pasta)}
        self.arquivo = self.raiz / "teste" / "ppc.pdf"
        self.versoes = self.banco / "cursos" / "teste" / "versoes"
        self.enterContext(patch.object(pdf, "CHROMA_PATH", str(self.banco)))
        self.enterContext(patch.object(pdf, "CURSOS", self.cursos))
        self.enterContext(patch.object(pdf, "version", return_value="teste"))
        self.converter = self.enterContext(patch.object(
            pdf, "processar_pdf_do_curso", side_effect=self.documentos
        ))
        self.modelo = Mock()
        self.modelo.embed_documents.side_effect = lambda textos: [[1., 0.] for _ in textos]
        self.carregar = self.enterContext(patch.object(indice, "carregar_embeddings", return_value=self.modelo))
        self.enterContext(patch.object(pdf, "carregar_embeddings", return_value=self.modelo))

    @staticmethod
    def documentos(curso, pasta, arquivo):
        from extracao_ppc import sha_pdf
        qualidade = json.dumps(dict(total=1, nativas=1, ocr=0, brancas=0, falhas=0, omitidas=0,
                                    validos=100, fragmentos=3, pdf_sha256=sha_pdf(Path(pasta) / "ppc.pdf")))
        return [Document(page_content=f"Trecho {i}", metadata={
            "qualidade": qualidade, "curso": curso, "source": str(Path(pasta) / "ppc.pdf"), "Header 1": "Objetivos"
        }) for i in range(3)]

    def conferir_global(self):
        self.assertEqual(self.ativo.read_text(), '{"versao":"abc"}')
        self.assertEqual(self.global_anterior.read_bytes(), b"base de teste")
        self.assertEqual(list((self.banco / "versoes").iterdir()), [self.global_anterior.parent])

    def test_individual_duplicado_e_metadados(self):
        from chromadb import PersistentClient
        (self.raiz / "outro" / "ppc.pdf").write_bytes(b"invalido")
        with patch.object(indice, "LOTE", 2):
            pdf.main(["--curso", "teste"])
        destino = pdf.processar_curso("teste")
        self.assertEqual(destino.parent, self.versoes)
        self.assertEqual(list(self.versoes.iterdir()), [destino])
        self.converter.assert_called_once_with("teste", self.cursos["teste"]["pasta"], None)
        self.carregar.assert_called_once()
        self.assertEqual(self.modelo.embed_documents.call_count, 2)
        self.assertFalse((self.banco / "cursos" / "outro").exists())
        self.assertFalse((destino.parent.parent / "ativo.json").exists())
        self.conferir_global()
        with PersistentClient(path=str(destino)) as cliente:
            registros = cliente.get_collection("langchain").get()
        self.assertEqual(len(registros["ids"]), 3)
        for chave, meta in zip(registros["ids"], registros["metadatas"]):
            self.assertEqual(meta["Header 1"], "Objetivos")
            self.assertEqual(meta["source"], str(self.arquivo))
            self.assertEqual(meta["curso"], "teste")
            self.assertEqual(meta["pdf_sha256"], hashlib.sha256(self.arquivo.read_bytes()).hexdigest())
            self.assertEqual(meta["revisao_id"], destino.name)
            self.assertEqual(meta["fragmento_id"], chave)
            self.assertEqual(chave, f"{destino.name}:{meta['chunk_index']}")

    def test_erro_preserva_revisao_e_permite_nova(self):
        anterior = pdf.processar_curso("teste")
        hashes = indice.hashes_indice(anterior)
        self.arquivo.write_bytes(b"%PDF-1.7 corrigido")
        self.modelo.embed_documents.side_effect = RuntimeError("falha de embeddings")
        with self.assertRaisesRegex(RuntimeError, "falha de embeddings"):
            pdf.processar_curso("teste")
        self.assertEqual(list(self.versoes.iterdir()), [anterior])
        self.assertFalse(list(self.versoes.parent.glob(".construcao-*")))
        self.modelo.embed_documents.side_effect = lambda textos: [[0., 1.] for _ in textos]
        nova = pdf.processar_curso("teste")
        self.assertNotEqual(anterior, nova)
        self.assertEqual(indice.hashes_indice(anterior), hashes)
        self.conferir_global()

    def test_pdf_invalido(self):
        self.arquivo.write_bytes(b"invalido")
        with self.assertRaisesRegex(ValueError, "PDF"):
            pdf.processar_curso("teste")
        self.converter.assert_not_called()
        self.carregar.assert_not_called()
        self.conferir_global()

    def test_validar_individual_e_curso_inexistente(self):
        (self.raiz / "outro" / "ppc.pdf").unlink()
        pdf.main(["--validar", "--curso", "teste"])
        with self.assertRaisesRegex(ValueError, "não cadastrado"):
            pdf.processar_curso("../outro")
        self.assertFalse((self.banco / "cursos").exists())
        self.converter.assert_not_called()

    def test_concorrencia_mesmo_curso(self):
        self.versoes.mkdir(parents=True)
        with indice.bloquear_curso(self.versoes.parent):
            with self.assertRaisesRegex(RuntimeError, "em andamento"):
                pdf.processar_curso("teste")
        self.converter.assert_not_called()
        self.conferir_global()

    def test_rejeita_indice_incompleto_ou_inconsistente(self):
        banco = Mock()
        doc = Document(page_content="PPC", metadata={"curso": "teste"})
        for alteracao in ({"ids": []}, {"documents": ["outro"]}, {"metadatas": [{}]},
                          {"embeddings": [[0., 0.]]}, {"embeddings": [[float("nan")]]}):
            with self.subTest(alteracao=alteracao):
                banco.get.return_value = dict({"ids": ["a"], "documents": ["PPC"],
                    "metadatas": [doc.metadata], "embeddings": [[1., 0.]]}, **alteracao)
                with self.assertRaises(ValueError):
                    indice.validar_registros(banco, [doc], ["a"])

    def test_revisao_danificada_nao_e_sobrescrita(self):
        destino = pdf.processar_curso("teste")
        arquivo = destino / "chroma.sqlite3"
        arquivo.write_bytes(b"danificado")
        with self.assertRaisesRegex(ValueError, "inconsistente"):
            pdf.processar_curso("teste")
        self.assertEqual(arquivo.read_bytes(), b"danificado")
        self.converter.assert_called_once()
        self.conferir_global()

    def test_global_legado_em_raiz_temporaria(self):
        pdf.main(["--validar"])
        self.conferir_global()
        pdf.main([])
        self.assertEqual(self.converter.call_count, 2)
        ativa = json.loads(self.ativo.read_text())["versao"]
        self.assertNotEqual(ativa, "abc")
        self.assertTrue((self.banco / "versoes" / ativa / "chroma.sqlite3").is_file())
        self.assertTrue(self.global_anterior.exists())
        self.assertFalse((self.banco / "cursos").exists())

    def test_matriz_altera_revisao_e_preserva_tipos(self):
        tabela = self.arquivo.parent / "tabela.py"
        tabela.write_text("# primeira matriz")
        modulo = Mock(MATRIZ_CURRICULAR={1: [{"disciplina": "Algoritmos", "ch": 60}]}, ELETIVAS=[])
        with patch.object(pdf, "carregar_tabela", return_value=modulo):
            docs = pdf.preparar_documentos_curso("teste", self.cursos["teste"])
            entradas = pdf.entradas_revisao("teste", self.cursos["teste"])
            indice.identificar_fragmentos(docs, entradas, "revisao")
            self.assertEqual({d.metadata["tipo"] for d in docs},
                             {"pdf", "disciplina", "descritivo_disciplina", "tabela_periodo"})
            primeira = pdf.processar_curso("teste")
            tabela.write_text("# matriz revisada")
            segunda = pdf.processar_curso("teste")
        self.assertNotEqual(primeira, segunda)
        self.assertTrue(primeira.is_dir())
        self.conferir_global()

    def test_pdf_mudou_durante_construcao(self):
        def gravar(pasta, docs, ids):
            (pasta / "chroma.sqlite3").write_bytes(b"temporario")
            self.arquivo.write_bytes(b"%PDF-1.7 alterado")
        with patch.object(indice, "gravar_indice", gravar), self.assertRaisesRegex(ValueError, "mudaram"):
            pdf.processar_curso("teste")
        self.assertFalse(list(self.versoes.iterdir()))
        self.conferir_global()

    def test_determinismo_e_isolamento_entre_cursos(self):
        destino = pdf.processar_curso("teste")
        outro = pdf.processar_curso("outro")
        self.assertNotEqual(destino.name, outro.name)
        with patch.object(pdf, "CHROMA_PATH", self.raiz / "segunda_raiz"):
            repetido = pdf.processar_curso("teste")
        self.assertEqual(destino.name, repetido.name)
        self.conferir_global()
