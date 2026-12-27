"""PDFium real, conversão simulada nos testes unitários e RapidOCR real isolado."""
from ctypes import c_ushort
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from PIL import Image, ImageDraw, ImageFont
import pypdfium2 as pdf

from avaliar_ocr import metricas
import extracao_ppc as e
import indexacao_ppc
import processar_pdf as pipeline
import publicacoes_ppc as pub


TEXTO = "Universidade Federal de Rondônia. Programação I. Créditos 04. Carga horária 60 horas."


def imagem():
    im = Image.new("RGB", (900, 170), "white")
    try:
        fonte = ImageFont.truetype("DejaVuSans.ttf", 42)
    except OSError:
        fonte = ImageFont.load_default(size=42)
    ImageDraw.Draw(im).text((25, 45), "Programação 2025 UNIR", fill="black", font=fonte)
    return im


def criar_pdf(destino, tipos):
    with pdf.PdfDocument.new() as doc:
        for tipo in tipos:
            pagina = doc.new_page(900, 250)
            if tipo == "digitalizado":
                obj = pdf.PdfImage.new(doc)
                bitmap = pdf.PdfBitmap.from_pil(imagem())
                obj.set_bitmap(bitmap)
                obj.set_matrix(pdf.PdfMatrix().scale(900, 170))
                pagina.insert_obj(obj)
            elif tipo == "pesquisavel":
                raw = pdf.raw
                texto = raw.FPDFPageObj_NewTextObj(doc, b"Helvetica", 15)
                frase = "Universidade Federal de Rondonia 2025"
                raw.FPDFText_SetText(texto, (c_ushort * (len(frase)+1))(*map(ord, frase)))
                raw.FPDFPageObj_Transform(texto, 1, 0, 0, 1, 40, 100)
                raw.FPDFPage_InsertObject(pagina, texto)
            pagina.gen_content()
            pagina.close()
        doc.save(destino)


class DiagnosticoTest(unittest.TestCase):
    def setUp(self):
        self.raiz = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.arquivo = self.raiz / "ppc.pdf"

    def test_pesquisavel(self):
        criar_pdf(self.arquivo, ["pesquisavel"])
        self.assertEqual(e.diagnosticar(self.arquivo)["classificacao"], "pesquisavel")

    def test_digitalizado(self):
        criar_pdf(self.arquivo, ["digitalizado"])
        self.assertEqual(e.diagnosticar(self.arquivo)["classificacao"], "digitalizado")

    def test_misto_e_branca(self):
        criar_pdf(self.arquivo, ["pesquisavel", "digitalizado", "branca"])
        d = e.diagnosticar(self.arquivo)
        self.assertEqual(d["classificacao"], "misto")
        self.assertEqual(d["contagem"]["branca"], 1)
        self.assertEqual([e.estrategia(p, "auto") for p in d["paginas"]], ["nativo", "ocr", "branca"])

    def test_invalido(self):
        self.arquivo.write_bytes(b"%PDF-1.7 quebrado")
        self.assertEqual(e.diagnosticar(self.arquivo)["classificacao"], "invalido")

    def test_texto_insuficiente(self):
        for texto in ["\ufffd"*80, "(cid:32)"*30, "X"*200, "a "*100]:
            self.assertEqual(e.classificar(texto, 0, 0)["tipo"], "insuficiente")
        self.assertEqual(e.classificar("UNIR", .05, .01)["tipo"], "pesquisavel")
        self.assertEqual(e.classificar("2", .98, .12)["tipo"], "insuficiente")

    def test_modos(self):
        self.assertEqual(e.estrategia({"tipo": "pesquisavel"}, "sempre"), "ocr")
        self.assertEqual(e.estrategia({"tipo": "digitalizado"}, "nunca"), "nativo")
        self.assertEqual(e.estrategia({"tipo": "branca"}, "sempre"), "branca")

    def test_metricas(self):
        self.assertEqual(metricas("curso 60", "curso 90"), {"CER": 1/8, "WER": .5})
        self.assertEqual(metricas("á", "a\u0301")["CER"], 0)
        self.assertEqual(metricas("curso", "")["WER"], 1)
        with self.assertRaises(ValueError):
            metricas("", "hipótese")


class ConversaoSimuladaTest(unittest.TestCase):
    def setUp(self):
        self.raiz = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.arquivo = self.raiz / "ppc.pdf"
        criar_pdf(self.arquivo, ["digitalizado"])
        self.motor = self.enterContext(patch.object(e, "conversor"))
        self.converter = self.enterContext(patch.object(e, "converter_pagina", return_value=(TEXTO, 1, .91)))

    def extrair(self, modo="auto", **opcoes):
        return e.extrair(self.arquivo, e.configuracao(modo), cache=self.raiz, progresso=lambda msg: None, **opcoes)

    def test_metadados_e_preservacao(self):
        anterior = self.arquivo.read_bytes()
        r = self.extrair()
        self.assertEqual(self.arquivo.read_bytes(), anterior)
        self.assertEqual(r["resumo"]["ocr"], 1)
        self.assertEqual(r["resumo"]["tabelas"], 1)
        self.assertEqual(r["diagnostico"]["paginas"][0]["confianca_ocr"], .91)
        self.assertTrue(any("tabela" in aviso for aviso in r["avisos"]))
        e.validar_qualidade(r["resumo"])

    def test_cache_e_configuracao(self):
        self.extrair()
        self.extrair()
        self.converter.assert_called_once()
        self.extrair("sempre")
        self.assertEqual(self.converter.call_count, 2)
        cfg = e.configuracao()
        for chave, valor in [("idiomas", ["pt"]), ("text_score", .7), ("modelo", "outro"), ("versao", 3)]:
            self.assertNotEqual(e.chave_cache("a", cfg), e.chave_cache("a", dict(cfg, **{chave: valor})))
        self.assertNotEqual(e.chave_cache("a", cfg), e.chave_cache("b", cfg))

    def test_misto_preserva_texto_nativo_e_ordem(self):
        criar_pdf(self.arquivo, ["pesquisavel", "digitalizado", "branca"])
        self.converter.side_effect = [(TEXTO, 0, None), ("Matriz " + TEXTO, 0, .78)]
        r = self.extrair()
        self.assertEqual([c.args[1] for c in self.motor.call_args_list], [False, True])
        self.assertEqual(r["markdown"], TEXTO + "\n\nMatriz " + TEXTO)
        self.assertEqual(r["resumo"]["brancas"], 1)
        self.assertTrue(any("sem estrutura" in aviso for aviso in r["avisos"]))
        self.assertTrue(any("confiança" in aviso for aviso in r["avisos"]))

    def test_cache_corrompido(self):
        self.extrair()
        arquivo = next((self.raiz / "extracao").glob("*.json"))
        dados = json.loads(arquivo.read_text())
        dados["resumo"]["validos"] = 999999
        arquivo.write_text(json.dumps(dados))
        with self.assertRaisesRegex(ValueError, "Cache"):
            self.extrair()

    def test_sem_ocr(self):
        r = self.extrair("nunca")
        self.assertFalse(self.motor.call_args.args[1])
        self.assertTrue(any("desabilitado" in aviso for aviso in r["avisos"]))
        with self.assertRaises(ValueError):
            e.validar_qualidade(r["resumo"])

    def test_amostra_bloqueada(self):
        criar_pdf(self.arquivo, ["pesquisavel", "digitalizado"])
        r = self.extrair(intervalo=(2, 2))
        with self.assertRaises(ValueError):
            e.validar_qualidade(r["resumo"])

    def test_falha_preserva_publicacao_sem_embeddings(self):
        banco = self.raiz / "db"
        banco.mkdir()
        manifesto = banco / "publicacoes.json"
        manifesto.write_text('{"formato":1,"versao":0,"cursos":{},"historico":[]}')
        anterior = manifesto.read_bytes()
        self.converter.side_effect = RuntimeError("motor falhou")
        info = dict(nome="Teste", pasta=str(self.raiz), campus="Local", versao="V1")
        with patch.object(pipeline, "CURSOS", {"teste": info}), patch.object(
            pipeline, "CHROMA_PATH", banco
        ), patch.object(indexacao_ppc, "gravar_indice") as gravar, self.assertRaisesRegex(RuntimeError, "motor falhou"):
            pipeline.processar_curso("teste")
        gravar.assert_not_called()
        self.assertEqual(anterior, manifesto.read_bytes())
        self.assertEqual(pub.listar(banco, "teste"), [])

    def test_bloqueia_extracao_vazia(self):
        self.converter.return_value = ("<!-- image -->", 0, None)
        r = self.extrair()
        self.assertNotIn("confianca_ocr", r["diagnostico"]["paginas"][0])
        with patch.object(pipeline, "extrair", return_value=r), self.assertRaises(ValueError):
            pipeline.processar_pdf_do_curso("teste", str(self.raiz))

    def test_compatibilidade_v1_e_bloqueio_v2(self):
        indexacao_ppc.validar_extracao({"pipeline_versao": 1}, None)
        entradas = dict(pipeline_versao=2, extracao=e.configuracao(), pdf_sha256="sha")
        with self.assertRaises(ValueError):
            indexacao_ppc.validar_extracao(entradas, None)
        with self.assertRaises(ValueError):
            indexacao_ppc.validar_extracao(entradas, dict(self.extrair()["resumo"], falhas=1,
                                                           fragmentos=2, pdf_sha256="sha"))

    def test_cli_sem_indexacao(self):
        saida = self.raiz / "resultado.json"
        with patch.object(pipeline, "processar_curso") as indexar:
            pipeline.main(["--extrair", "--pdf", str(self.arquivo), "--saida", str(saida), "--sem-cache"])
        indexar.assert_not_called()
        self.assertGreater(json.loads(saida.read_text())["resumo"]["fragmentos"], 0)


class RapidOCRRealTest(unittest.TestCase):
    def test_reconhecimento_cpu_real(self):
        import rapidocr
        raiz = Path(os.getenv("PPC_OCR_MODELOS", Path(rapidocr.__file__).parent / "models"))
        arquivos = ["PP-OCRv6_det_small.onnx", "PP-OCRv6_rec_small.onnx", "ch_ppocr_mobile_v2.0_cls_mobile.onnx"]
        if not all((raiz / nome).is_file() for nome in arquivos):
            self.skipTest("Modelos ONNX locais ausentes. O teste não baixa pesos.")
        params = {"Rec.lang_type": "pt", "EngineConfig.onnxruntime.intra_op_num_threads": 2,
                  "EngineConfig.onnxruntime.inter_op_num_threads": 1}
        for tipo, nome in zip(["Det", "Rec", "Cls"], arquivos):
            params[tipo + ".model_path"] = str(raiz / nome)
        resultado = rapidocr.RapidOCR(params=params)(imagem())
        self.assertIn("2025", " ".join(resultado.txts))
        self.assertIn("UNIR", " ".join(resultado.txts).upper())
