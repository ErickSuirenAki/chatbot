import unittest
from unittest.mock import patch

import admin_documentos as doc
from processar_pdf import fragmentar


def relatorio(*textos):
    paginas = []
    inicio = 0
    for numero, texto in enumerate(textos, 1):
        paginas.append(dict(pagina=numero, tipo="digitalizada", metodo="ocr",
                            intervalo_markdown=[inicio, inicio + len(texto)]))
        inicio += len(texto) + 2
    return dict(sha256="a"*64, markdown="\n\n".join(textos),
                diagnostico=dict(paginas=paginas), avisos=[])


class FragmentosPaginasTest(unittest.TestCase):
    def test_titulos_preservados_sem_perder_paginas_vizinhas(self):
        titulo = "# Formação docente\n## Área 2\n### Estágio"
        r = relatorio("Início", titulo, "Fim")
        docs = doc.fragmentos("curso", r)
        self.assertEqual([d.metadata["pagina_original"] for d in docs], [1, 2, 3])
        self.assertEqual(docs[1].page_content, titulo)
        self.assertEqual(docs[1].metadata["metodo"], "ocr")
        self.assertEqual(docs[1].metadata["curso"], "curso")
        self.assertEqual(docs[1].metadata["source"], r["sha256"]+".pdf")
        self.assertIn("Página 2", r["avisos"][0])

    def test_marcacoes_sem_texto_ficam_no_relatorio(self):
        for texto in ("#", "##\n###", "---\n***", "|---|---|", "\u200b", "  "):
            with self.subTest(texto=texto):
                r = relatorio(texto, "Conteúdo da página seguinte")
                for _ in range(2):
                    docs = doc.fragmentos("curso", r)
                    self.assertEqual([d.metadata["pagina_original"] for d in docs], [2])
                self.assertEqual(len(r["avisos"]), 1)
                self.assertIn("Página 1", r["avisos"][0])
                self.assertEqual(doc.texto_pagina(r, r["diagnostico"]["paginas"][0]), texto)

    def test_sem_conteudo_util_nao_gera_fragmentos(self):
        r = relatorio("##", "***", "")
        r["diagnostico"]["paginas"][2]["tipo"] = "branca"
        self.assertEqual(doc.fragmentos("curso", r), [])
        self.assertEqual(len(r["avisos"]), 2)
        with self.assertRaises(ValueError):
            fragmentar("", "curso", "teste.pdf")

    def test_erro_real_nao_e_silenciado(self):
        with patch("processar_pdf.fragmentar", side_effect=ValueError("erro interno")):
            with self.assertRaisesRegex(ValueError, "erro interno"):
                doc.fragmentos("curso", relatorio("Texto"))
