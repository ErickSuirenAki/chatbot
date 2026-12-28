"""Diagnóstico por página e extração controlada. Não abre o banco vetorial."""
import gc
import hashlib
import json
import math
import os
import re
import resource
import tempfile
import time
import unicodedata
from collections import Counter
from qualidade_textual import alertas
from importlib.metadata import version
from pathlib import Path

import pypdfium2 as pdfium
from seguranca import ler_json


def configuracao(modo="auto", idiomas=("pt", "en")):
    if modo not in ("auto", "sempre", "nunca") or not idiomas or set(idiomas) - {"pt", "en"}:
        raise ValueError("Configuração de OCR inválida.")
    return dict(versao=2, detector=3, modo=modo, idiomas=list(idiomas), mecanismo="rapidocr",
                modelo="PP-OCRv6-small", backend="onnxruntime", cpu_threads=2,
                tabelas=True, classificar_orientacao=True, text_score=0.5,
                modo_tabelas="accurate", associar_celulas=True,
                pacotes={k: version(k) for k in ("docling", "docling-core", "docling-parse",
                                                  "rapidocr", "onnxruntime", "pypdfium2")})


def sha_pdf(caminho):
    with Path(caminho).open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def avaliar_texto(texto):
    texto = re.sub(r"<!--.*?-->|(?m:^[ |:\-]+$)", "", texto, flags=re.S)
    compacto = "".join(texto.split())
    n = max(len(compacto), 1)
    validos = sum(c.isalnum() for c in compacto)
    ruins = sum(c == "\ufffd" or unicodedata.category(c).startswith("C") for c in compacto)
    ruins += sum(len(s) for s in re.findall(r"\(cid:\d+\)|Ã[\x80-\xbf]|Â[\x80-\xbf]", compacto))
    palavras = re.findall(r"[^\W\d_]+", texto)
    suspeito = (ruins / n > .03 or validos / n < .35 or
                (len(palavras) > 25 and sum(len(p) == 1 for p in palavras) > .85 * len(palavras))
                or bool(re.search(r"(\w)\1{18,}", compacto)))
    return dict(caracteres=len(compacto), validos=validos, ilegiveis=round(ruins/n, 4),
                palavras=len(palavras), suspeito=suspeito)


def classificar(texto, area_imagem, tinta):
    q = avaliar_texto(texto)
    if not q["caracteres"]:
        tipo = "branca" if tinta < .0004 else "digitalizado"
    elif q["suspeito"] or (area_imagem > .55 and q["validos"] < 70 and tinta > .025):
        tipo = "insuficiente"
    else:
        tipo = "pesquisavel"
    return dict(q, tipo=tipo, area_imagem=round(area_imagem, 4), tinta=round(tinta, 5))


def validar_pagina(p):
    """Limites de pré-renderização. Não decodifica os bitmaps para contar pixels."""
    w, h = p.get_size()
    if not (math.isfinite(w) and math.isfinite(h) and 0 < min(w, h)
            and max(w, h) <= 4000 and w*h <= 3500000):
        raise ValueError("Dimensões fora dos limites de processamento.")
    pixels = 0
    area = 0
    for n, obj in enumerate(p.get_objects(filter=[pdfium.raw.FPDF_PAGEOBJ_IMAGE]), 1):
        largura, altura = obj.get_px_size()
        pixels += largura * altura
        if n > 2048 or min(largura, altura) < 1 or pixels > 80_000_000:
            raise ValueError("Imagens da página acima do limite de processamento.")
        x, y, x2, y2 = obj.get_bounds()
        area += abs((x2-x)*(y2-y))
    return w, h, area


def _pagina(p):
    w, h, area = validar_pagina(p)
    texto = p.get_textpage().get_text_bounded()
    tinta = 0
    if not texto.strip() or area and len(texto.strip()) < 150:
        imagem = p.render(scale=480/max(w, h), grayscale=True).to_pil()
        hist = imagem.histogram()
        tinta = sum(hist[:225]) / sum(hist)
    return dict(classificar(texto, min(1, area/(w*h)), tinta), rotacao=p.get_rotation())


def validar_escopo(paginas, total):
    if (not isinstance(paginas, list) or not paginas
            or any(type(n) is not int or not 1 <= n <= total for n in paginas)
            or paginas != sorted(set(paginas))):
        raise ValueError("Escopo de páginas inválido.")


def diagnosticar(caminho, intervalo=None, progresso=None, *, escopo=None):
    inicio = time.monotonic()
    paginas = []
    try:
        with pdfium.PdfDocument(Path(caminho)) as doc:
            total = len(doc)
            a, b = intervalo or (1, total)
            if not 1 <= a <= b <= total:
                raise ValueError(f"Intervalo inválido para {total} páginas.")
            if escopo is not None:
                if intervalo is not None:
                    raise ValueError("Amostra e escopo são incompatíveis.")
                validar_escopo(escopo, total)
            numeros = escopo if escopo is not None else range(a, b+1)
            for posicao, i in enumerate(numeros, 1):
                p = doc[i-1]
                try:
                    paginas.append(dict(_pagina(p), pagina=i))
                finally:
                    p.close()
                if progresso and (posicao == len(numeros) or posicao % 10 == 0):
                    progresso(f"Diagnóstico de {posicao}/{len(numeros)} páginas (original {i})")
    except (pdfium.PdfiumError, OSError, RuntimeError) as erro:
        return dict(classificacao="invalido", erro=str(erro), paginas=paginas)
    contagem = Counter(p["tipo"] for p in paginas)
    tipos = set(contagem) - {"branca"}
    if "insuficiente" in tipos:
        classe = "insuficiente"
    elif len(tipos) == 2:
        classe = "misto"
    else:
        classe = next(iter(tipos), "invalido")
    return dict(classificacao=classe, total=total, contagem=dict(contagem), paginas=paginas,
                segundos_diagnostico=round(time.monotonic()-inicio, 3))


def estrategia(pagina, modo):
    if pagina["tipo"] == "branca":
        return "branca"
    if modo == "sempre" or (modo == "auto" and pagina["tipo"] != "pesquisavel"):
        return "ocr"
    return "nativo"


def conversor(cfg, ocr):
    from docling.document_converter import DocumentConverter, PdfFormatOption
    from docling.datamodel.base_models import InputFormat
    from docling.datamodel.pipeline_options import AcceleratorDevice, PdfPipelineOptions, RapidOcrOptions

    op = PdfPipelineOptions(enable_remote_services=False, document_timeout=300,
                            do_ocr=ocr, do_table_structure=cfg["tabelas"],
                            ocr_batch_size=1, layout_batch_size=1, table_batch_size=1, queue_max_size=2)
    from docling.datamodel.pipeline_options import TableFormerMode
    op.table_structure_options.mode = TableFormerMode(cfg["modo_tabelas"])
    op.table_structure_options.do_cell_matching = cfg["associar_celulas"]
    op.accelerator_options.device = AcceleratorDevice.CPU
    op.accelerator_options.num_threads = cfg["cpu_threads"]
    if ocr:
        # Docling traduz pt para latin, um alias recusado pelo RapidOCR 3.9.2 no v6.
        params = {"Rec.lang_type": cfg["idiomas"][0], "EngineConfig.onnxruntime.inter_op_num_threads": 1}
        if os.getenv("PPC_OCR_MODELOS"):
            params["Global.model_root_dir"] = os.environ["PPC_OCR_MODELOS"]
        op.ocr_options = RapidOcrOptions(lang=cfg["idiomas"], backend=cfg["backend"],
                                         force_full_page_ocr=True, use_cls=cfg["classificar_orientacao"],
                                         text_score=cfg["text_score"], rapidocr_params=params)
    return DocumentConverter(allowed_formats=[InputFormat.PDF],
                             format_options={InputFormat.PDF: PdfFormatOption(pipeline_options=op)})


def converter_pagina(motor, caminho, numero):
    r = motor.convert(Path(caminho), page_range=(numero, numero))
    if r.status.value != "success" or len(r.pages) != 1:
        raise ValueError(f"Conversão incompleta na página {numero}.")
    confianca = r.confidence.ocr_score
    return (r.document.export_to_markdown(), len(r.document.tables),
            float(confianca) if math.isfinite(confianca) else None)


def chave_cache(sha, cfg, intervalo=None):
    dados = json.dumps([sha, cfg, intervalo], sort_keys=True).encode()
    return hashlib.sha256(dados).hexdigest()


def _salvar(arquivo, dados):
    dados = dict(dados)
    dados["integridade"] = hashlib.sha256(json.dumps(dados, sort_keys=True).encode()).hexdigest()
    arquivo.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=arquivo.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf8") as f:
            json.dump(dados, f, ensure_ascii=False, allow_nan=False)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, arquivo)
    finally:
        Path(tmp).unlink(missing_ok=True)


def validar_qualidade(resumo):
    contagens = ("total", "ocr", "nativas", "brancas", "falhas", "omitidas", "validos")
    if any(type(resumo.get(k)) is not int or resumo[k] < 0 for k in contagens):
        raise ValueError("Contagem de páginas inválida.")
    if (resumo["falhas"] or resumo["omitidas"] or resumo["validos"] < 60
            or resumo["nativas"] + resumo["ocr"] + resumo["brancas"] != resumo["total"]
            or resumo["nativas"] + resumo["ocr"] <= 0):
        raise ValueError("Extração incompleta ou insuficiente. Confira o relatório por página.")


def extrair(caminho, cfg, intervalo=None, cache="cache_ppcs", progresso=print, reutilizar=True, *, escopo=None, anteriores=None):
    inicio = time.monotonic()
    sha = sha_pdf(caminho)
    if anteriores is not None and (reutilizar or not escopo or not set(anteriores).issubset(escopo)):
        raise ValueError("Reprocessamento exige escopo autorizado e cache desativado.")
    if intervalo is not None and escopo is not None:
        raise ValueError("Não é permitido transformar uma amostra em escopo.")
    chave = chave_cache(sha, cfg, intervalo if escopo is None else {"escopo": escopo})
    arquivo = Path(cache) / "extracao" / (chave + ".json")
    if reutilizar and (arquivo.is_symlink() or any(p.is_symlink() for p in arquivo.absolute().parents)):
        raise ValueError("Link não permitido no cache de extração.")
    if reutilizar and arquivo.is_file():
        if arquivo.stat().st_size > 128 * 1024**2:
            raise ValueError("Cache de extração acima do limite.")
        dados = ler_json(arquivo.read_text(encoding="utf8"))
        selo = dados.pop("integridade", None)
        if (selo != hashlib.sha256(json.dumps(dados, sort_keys=True).encode()).hexdigest()
                or dados["sha256"] != sha or dados["config"] != cfg or
                dados["texto_sha256"] != hashlib.sha256(dados["markdown"].encode()).hexdigest()):
            raise ValueError("Cache de extração inconsistente.")
        diag = dados["diagnostico"]
        if type(diag["total"]) is not int or diag["total"] < 1:
            raise ValueError("Total de páginas inválido.")
        a, b = intervalo or (1, diag["total"])
        esperado = escopo if escopo is not None else range(a, b+1)
        paginas = [p["pagina"] for p in diag["paginas"]]
        if (dados.get("escopo") != escopo or len(esperado) != len(paginas)
                or any(x != y for x, y in zip(esperado, paginas))):
            raise ValueError("Cache não corresponde ao escopo solicitado.")
        validar_escopo(paginas, diag["total"])
        progresso("Cache de extração verificado.")
        return dados

    diag = diagnosticar(caminho, intervalo, progresso, escopo=escopo)
    if diag["classificacao"] == "invalido":
        raise ValueError(diag.get("erro", "PDF sem conteúdo legível."))
    paginas = diag["paginas"]
    avisos, textos = [], []
    motor = anterior = None
    inicio_texto = 0
    total = diag["total"] if escopo is None else len(escopo)
    resumo = dict(total=total, nativas=0, ocr=0, brancas=0, falhas=0, validos=0,
                  omitidas=total-len(paginas), tabelas=0)
    for posicao, p in enumerate(paginas, 1):
        numero = p["pagina"]
        progresso(f"Processando página {posicao} de {len(paginas)} — página original {numero} de {diag['total']}")
        metodo = p["metodo"] = estrategia(p, cfg["modo"])
        if metodo == "branca":
            resumo["brancas"] += 1
            continue
        desabilitado = metodo == "nativo" and p["tipo"] != "pesquisavel"
        if desabilitado:
            avisos.append(f"Página {numero} precisa de OCR, mas ele está desabilitado.")
            progresso(avisos[-1])
        if anteriores and numero in anteriores:
            texto, tabelas, confianca = anteriores[numero]
            progresso(f"Página {numero} mantida do relatório anterior.")
        else:
            try:
                if anterior != metodo:
                    if motor is not None:
                        motor = None
                        gc.collect()
                    motor = conversor(cfg, metodo == "ocr")
                    anterior = metodo
                texto, tabelas, confianca = converter_pagina(motor, caminho, numero)
            except Exception as erro:
                raise RuntimeError(f"Falha em {metodo} na página {numero}: {erro}") from erro
        if not anteriores or numero not in anteriores:
            texto = texto.replace("<!-- image -->", "").strip()
        if len(texto) > 250_000 or inicio_texto + len(texto) > 10_000_000:
            raise ValueError("Texto extraído acima do limite.")
        q = avaliar_texto(texto)
        p.update(saida=q, tabelas=tabelas, alertas_textuais=alertas(texto))
        resumo["tabelas"] += tabelas
        resumo["validos"] += q["validos"]
        resumo["ocr" if metodo == "ocr" else "nativas"] += 1
        if metodo == "ocr" and confianca is not None:
            p["confianca_ocr"] = confianca
            if confianca < .8:
                avisos.append(f"Página {numero} com confiança OCR baixa.")
        perda = metodo == "nativo" and p["validos"] > 100 and q["validos"] < .35*p["validos"]
        if (desabilitado or perda or q["suspeito"] or not q["validos"]
                or metodo == "ocr" and (q["validos"] < 8 or p.get("confianca_ocr", 1) < .5)):
            resumo["falhas"] += 1
            p["falha"] = True
            avisos.append(f"Página {numero} com saída insuficiente ou suspeita.")
        if metodo == "ocr" and not tabelas and re.search(
            r"matriz|pré-requisito|carga horária|créditos|tabela|quadro", texto, re.I
        ):
            avisos.append(f"Página {numero} pode conter dados tabulares sem estrutura reconhecida.")
        if metodo == "ocr" and tabelas:
            avisos.append(f"Página {numero} com tabela OCR. Conferir células, códigos e totais.")
        p["intervalo_markdown"] = [inicio_texto, inicio_texto + len(texto)]
        inicio_texto += len(texto) + 2
        textos.append(texto)
        progresso(f"Página {numero} concluída, {q['validos']} caracteres alfanuméricos")
    del motor
    gc.collect()
    if resumo["ocr"]:
        avisos.append("Conferir números, acentos e pré-requisitos. OCR não valida a matriz curricular.")
    if resumo["omitidas"]:
        avisos.append("Amostra parcial, proibida para indexação.")
    if sha_pdf(caminho) != sha:
        raise ValueError("O PDF mudou durante a extração.")
    md = "\n\n".join(textos)
    resumo.update(caracteres=len(md), segundos=round(time.monotonic()-inicio, 3),
                  pico_processo_kib=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss)
    dados = dict(sha256=sha, config=cfg, diagnostico=diag, resumo=resumo, avisos=avisos,
                 markdown=md, texto_sha256=hashlib.sha256(md.encode()).hexdigest())
    if escopo is not None:
        dados["escopo"] = list(escopo)
    if reutilizar and not resumo["falhas"] and resumo["validos"] >= 60:
        _salvar(arquivo, dados)
        progresso("Extração salva no cache.")
    return dados
