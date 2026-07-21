# -*- coding: utf-8 -*-
# GENERADOR DE IMPOSICIÓN DE CUADERNILLOS (PDF -> 3 PDFs listos para imprimir)
# v5: márgenes verticales editables (con valor aproximado calculado automáticamente)
#     + ortografía corregida + nombre de ventana actualizado
VERSION = "v5-MARGENES-VERTICALES"
import os
import sys
import math
import threading
import fitz  # PyMuPDF

# ---------------- CONFIGURACION BASE (valores de diseno originales) ----------------
BASE = os.path.dirname(os.path.abspath(__file__))
MM = 72.0 / 25.4

MARGEN_LATERAL_MM_DEFAULT = 12.0     # 1.2 cm (margen derecho SIEMPRE usa este valor sin calibrar)
HUECO_CENTRAL_MM_DEFAULT = 26.0      # 2.6 cm (antes de calibracion)
CUADERNILLOS_DEFAULT = [12, 16, 16]

# --- CALIBRACION AJUSTABLE ---
# Estos valores compensan la diferencia entre lo medido en el PDF (exacto) y
# lo medido con regla en la hoja YA IMPRESA (que puede variar por la
# impresora/controlador). Se RESTAN de los valores base antes de generar,
# de forma que lo que salga impreso coincida con la medida deseada.
CAL_ACTIVA_DEFAULT = True
CAL_AJUSTE_MARGEN_IZQ_MM_DEFAULT = 4.0   # margen izquierdo impreso salia 1.6cm en vez de 1.2cm -> restar 4mm
CAL_AJUSTE_HUECO_MM_DEFAULT = 1.0        # hueco impreso salia 2.7cm en vez de 2.6cm -> restar 1mm
# ------------------------------------------------


def _buscar_fuente():
    for c in (os.path.join(BASE, "render", "fuente.pdf"), os.path.join(BASE, "fuente.pdf")):
        if os.path.exists(c):
            return c
    return os.path.join(BASE, "render", "fuente.pdf")


FUENTE_DEFAULT = _buscar_fuente()
SALIDA_DEFAULT = os.path.join(BASE, "3 bloques PDF")


def es_amarillo(fill):
    """Detecta si un color de relleno es amarillo (marcador de 'primer lado real')."""
    if not fill:
        return False
    try:
        r, g, b = fill[0], fill[1], fill[2]
    except Exception:
        return False
    return r > 0.7 and g > 0.65 and b < 0.5


def quitar_marcadores_amarillos(doc):
    """Borra (redacta) cualquier rectangulo amarillo en TODO el PDF fuente.
    Esto elimina el marcador de forma permanente en el documento cargado en
    memoria, dejando ver lo que haya debajo (o blanco si no hay nada mas)."""
    total = 0
    for pg in doc:
        encontrados_en_pagina = 0
        for dr in pg.get_drawings():
            if es_amarillo(dr.get("fill")) and dr.get("rect") is not None:
                pg.add_redact_annot(fitz.Rect(dr["rect"]), fill=(1, 1, 1))
                encontrados_en_pagina += 1
        if encontrados_en_pagina:
            pg.apply_redactions(images=fitz.PDF_REDACT_IMAGE_NONE)
            total += encontrados_en_pagina
    return total


def half_clip(page, lado):
    mid = page.rect.width / 2.0
    if lado == "L":
        return fitz.Rect(0, 0, mid, page.rect.height)
    return fitz.Rect(mid, 0, page.rect.width, page.rect.height)


def content_bbox(page, lado):
    clip = half_clip(page, lado)
    u = None

    def add(r):
        nonlocal u
        try:
            rr = fitz.Rect(r) & clip
        except Exception:
            return
        if rr.is_empty or rr.width <= 1 or rr.height <= 1:
            return
        u = rr if u is None else (u | rr)

    for b in page.get_text("blocks", clip=clip):
        if len(b) >= 5 and isinstance(b[4], str) and b[4].strip():
            add(fitz.Rect(b[0], b[1], b[2], b[3]))
    for d in page.get_drawings():
        if d.get("rect") is not None:
            add(d["rect"])
    for im in page.get_image_info():
        if im.get("bbox") is not None:
            add(fitz.Rect(im["bbox"]))
    return u


def altura_referencia(doc):
    """Detecta la altura de columna de texto FIJA (la de la pagina/lado mas
    denso, con mas contenido), usada como referencia para calcular el
    margen vertical natural (centrado) antes de aplicar los margenes
    superior/inferior elegidos por el usuario."""
    alturas = []
    for i in range(len(doc)):
        for lado in ("L", "R"):
            pg = doc[i]
            clip = half_clip(pg, lado)
            u = None
            for b in pg.get_text("blocks", clip=clip):
                if len(b) >= 5 and b[4].strip():
                    r = fitz.Rect(b[:4]) & clip
                    if not r.is_empty:
                        u = r if u is None else (u | r)
            if u and u.height > 400:
                alturas.append(u.height)
    if not alturas:
        return 546.0
    alturas.sort()
    return alturas[len(alturas) // 2]


def medir_margenes_verticales_actuales(salida_dir):
    """Si ya existe un PDF generado previamente (frentes.pdf en la carpeta
    de salida), mide directamente en él los márgenes superior e inferior
    REALES que quedaron en la página con más contenido. Esto permite que la
    interfaz precargue como valores por defecto el estado ACTUAL (el mismo
    que el usuario ya imprimió), en vez de un valor teórico desde cero.
    Devuelve (superior_mm, inferior_mm) o (None, None) si no hay PDF previo."""
    try:
        ruta = os.path.join(salida_dir, "frentes.pdf")
        if not os.path.exists(ruta):
            return None, None
        doc = fitz.open(ruta)
        mejor = None
        for i in range(len(doc)):
            pg = doc[i]
            Wp = pg.rect.width
            for area in (fitz.Rect(0, 0, Wp / 2, pg.rect.height),
                         fitz.Rect(Wp / 2, 0, Wp, pg.rect.height)):
                u = None
                for b in pg.get_text("blocks", clip=area):
                    if b[4].strip():
                        r = fitz.Rect(b[:4]) & area
                        if not r.is_empty:
                            u = r if u is None else (u | r)
                if u and (mejor is None or u.height > mejor.height):
                    mejor = u
                    alto_pagina = pg.rect.height
        doc.close()
        if mejor is None:
            return None, None
        superior = round(mejor.y0 / MM, 1)
        inferior = round((alto_pagina - mejor.y1) / MM, 1)
        return superior, inferior
    except Exception:
        return None, None


def medir_margen_vertical_aproximado(fuente, margen_lateral_mm=None, hueco_mm=None):
    """Abre el PDF fuente y calcula un valor APROXIMADO (en mm) del margen
    vertical natural (superior = inferior) que resulta al centrar la página
    más densa del documento, usando los márgenes/hueco por defecto. Este
    valor se usa únicamente para precargar campos editables en la interfaz
    cuando no hay un PDF generado previamente; el usuario puede cambiarlo
    libremente. Devuelve None si no se puede calcular (ej. no existe el
    archivo)."""
    if margen_lateral_mm is None:
        margen_lateral_mm = MARGEN_LATERAL_MM_DEFAULT
    if hueco_mm is None:
        hueco_mm = HUECO_CENTRAL_MM_DEFAULT
    try:
        if not os.path.exists(fuente):
            return None
        doc = fitz.open(fuente)
        geom, _ = calcular_geometria(doc, margen_lateral_mm, margen_lateral_mm, hueco_mm)
        h_ref = altura_referencia(doc)
        natural_pt = (geom["H"] - h_ref * geom["scale"]) / 2.0
        doc.close()
        return round(natural_pt / MM, 1)
    except Exception:
        return None


def columna_referencia(doc):
    """Detecta la caja de columna de texto FIJA (x0, ancho), RELATIVA al
    borde izquierdo de su medio-lado, usando paginas densas (con mucho texto,
    que llenan toda la columna). Se calcula POR SEPARADO para el lado "L" y
    el lado "R"."""
    referencias = {}
    for lado in ("L", "R"):
        x0s, x1s = [], []
        for i in range(len(doc)):
            pg = doc[i]
            clip = half_clip(pg, lado)
            base_x = clip.x0
            u = None
            for b in pg.get_text("blocks", clip=clip):
                if len(b) >= 5 and b[4].strip():
                    r = fitz.Rect(b[:4]) & clip
                    if not r.is_empty:
                        u = r if u is None else (u | r)
            if u and u.height > 400:   # solo columnas completas (paginas densas)
                x0s.append(u.x0 - base_x)
                x1s.append(u.x1 - base_x)
        if not x0s:
            referencias[lado] = {"x0": 0.0, "ancho": 320.0}
            continue
        x0s.sort(); x1s.sort()
        x0_ref = x0s[len(x0s) // 2]
        x1_ref = x1s[len(x1s) // 2]
        referencias[lado] = {"x0": x0_ref, "ancho": x1_ref - x0_ref}
    return referencias


def encontrar_indice_amarillo(doc):
    """Recorre el documento en orden de lectura fisica (izq->der, pagina por
    pagina) y devuelve el indice (0-based) del primer lado que contenga el
    marcador amarillo. None si no se encuentra ninguno."""
    idx = 0
    for p in range(len(doc)):
        pg = doc[p]
        for lado in ("L", "R"):
            area = half_clip(pg, lado)
            for dr in pg.get_drawings():
                if es_amarillo(dr.get("fill")) and dr.get("rect") is not None:
                    rr = fitz.Rect(dr["rect"]) & area
                    if not rr.is_empty and rr.width > 10:
                        return idx
            idx += 1
    return None


def build_source_index(doc):
    """Construye la lista de (pagina, lado) en el orden de NUMERACION 1..N
    que usa la imposicion. El cuadro amarillo marca un lado que NO debe
    contarse en la secuencia 1,2,3...; el conteo empieza justo despues del
    amarillo y el amarillo mismo cae en la ULTIMA posicion. Generico: si no
    hay amarillo, se usa el orden fisico normal."""
    orig = []
    for p in range(len(doc)):
        orig.append((p, "L"))
        orig.append((p, "R"))

    amar_idx = encontrar_indice_amarillo(doc)
    if amar_idx is None:
        return orig

    rotado = orig[amar_idx + 1:] + orig[:amar_idx + 1]
    return rotado


def imposicion(cuadernillos):
    hojas = []
    offset = 0
    for nb, n in enumerate(cuadernillos, 1):
        assert n % 4 == 0, "cada cuadernillo debe ser multiplo de 4"
        for s in range(n // 4):
            hojas.append({
                "cuadernillo": nb, "hoja": s + 1,
                "frente": (offset + (n - 2 * s), offset + (1 + 2 * s)),
                "reverso": (offset + (2 + 2 * s), offset + (n - 1 - 2 * s)),
            })
        offset += n
    return hojas


def place(outpage, src, src_index, book_page, lado_salida, geom):
    if book_page < 1 or book_page > len(src_index):
        return  # posicion en blanco
    src_pageno, lado_src = src_index[book_page - 1]
    spage = src[src_pageno]
    bbox = content_bbox(spage, lado_src)
    if bbox is None:
        return  # lado intencionalmente en blanco

    scale = geom["scale"]
    col = geom["col"][lado_src]

    clip_lado = half_clip(spage, lado_src)
    col_x0_local = clip_lado.x0 + col["x0"]
    offset_izq = (bbox.x0 - col_x0_local) * scale
    offset_der = (col_x0_local + col["ancho"] - bbox.x1) * scale

    area_w = geom["area_w"]
    h = bbox.height * scale
    top = (geom["H"] - h) / 2.0

    # --- MARGENES VERTICALES (superior/inferior independientes) ---
    # top_delta_pt / bottom_delta_pt se calculan una sola vez (en
    # calcular_geometria) a partir de los margenes superior/inferior que el
    # usuario definio para la pagina de referencia (la mas densa). Se aplican
    # como un desplazamiento FIJO (en puntos) a TODAS las paginas: el
    # contenido crece hacia arriba "top_delta_pt" y hacia abajo
    # "bottom_delta_pt", preservando la escala uniforme del libro. En la
    # pagina de referencia esto da exactamente los margenes pedidos; en
    # paginas con menos contenido (mas cortas) el margen resultante es
    # proporcionalmente mayor, que es el comportamiento esperado.
    top_delta = geom.get("top_delta_pt", 0.0)
    bottom_delta = geom.get("bottom_delta_pt", 0.0)
    top = top - top_delta
    h = h + top_delta + bottom_delta

    if lado_salida == "L":
        col_right = geom["gutter_left"]
        col_left = col_right - area_w
        left = col_left + offset_izq
        right = col_right - offset_der
    else:
        col_left = geom["gutter_right"]
        col_right = col_left + area_w
        left = col_left + offset_izq
        right = col_right - offset_der

    dest = fitz.Rect(left, top, right, top + h)
    # keep_proportion=False es IMPRESCINDIBLE aqui: por defecto PyMuPDF
    # preserva la proporcion original del contenido y recalcula su propia
    # escala/posicion dentro de "dest", lo que arruina el ajuste vertical de
    # calibracion (reparte el cambio entre arriba y abajo en vez de aplicarlo
    # solo arriba). Con keep_proportion=False, el contenido se estira
    # exactamente al tamano de "dest" que ya calculamos (horizontal y
    # vertical de forma independiente), respetando la calibracion.
    outpage.show_pdf_page(dest, src, src_pageno, clip=bbox, keep_proportion=False)


def render(hojas, caras, src, src_index, geom, ruta, orden_reverso=False):
    out = fitz.open()

    def add_face(hoja, cara):
        L, R = hoja[cara]
        pg = out.new_page(width=geom["W"], height=geom["H"])
        place(pg, src, src_index, L, "L", geom)
        place(pg, src, src_index, R, "R", geom)

    if caras == "combinado":
        for h in hojas:
            add_face(h, "frente")
            add_face(h, "reverso")
    elif caras == "frente":
        for h in hojas:
            add_face(h, "frente")
    elif caras == "reverso":
        seq = list(reversed(hojas)) if orden_reverso else hojas
        for h in seq:
            add_face(h, "reverso")
    out.save(ruta)
    out.close()


def calcular_geometria(src, margen_izq_mm, margen_der_mm, hueco_mm):
    """Calcula la geometria de pagina (Carta apaisada) con margenes
    izquierdo/derecho INDEPENDIENTES y hueco central exacto.

    El hueco central se posiciona EXACTAMENTE A LA MITAD del espacio de
    contenido disponible, medido asi:
      - punto A = donde termina el margen izquierdo configurado (inicio del
        contenido del lado izquierdo) = margen_izq_mm
      - punto B = donde empieza el margen derecho configurado (fin del
        contenido del lado derecho) = W - margen_der_mm
    El hueco se centra en el punto medio de [A, B], sin importar si
    margen_izq_mm y margen_der_mm son distintos entre si (por ejemplo por la
    calibracion, que solo reduce el margen izquierdo). Esto garantiza que el
    ancho de columna de contenido (area_w) sea SIEMPRE igual en ambos lados
    (simetrico), y que el hueco quede repartido exactamente mitad y mitad al
    doblar la hoja por su linea de contenido (ej. 1.3cm + 1.3cm si el hueco
    total es 2.6cm)."""
    W = 11.0 * 72.0
    H = 8.5 * 72.0
    ml = margen_izq_mm * MM
    mr = margen_der_mm * MM
    hueco = hueco_mm * MM
    area_w = (W - ml - mr - hueco) / 2.0
    if area_w <= 0:
        raise ValueError(
            "Los parametros se contradicen: margen izquierdo (%.1fmm) + margen derecho (%.1fmm) "
            "+ hueco central (%.1fmm) = %.1fmm, que es igual o mayor al ancho total de la hoja "
            "(%.1fmm). Reduce el hueco central o los margenes para dejar espacio a los lados de "
            "contenido." % (margen_izq_mm, margen_der_mm, hueco_mm,
                             margen_izq_mm + margen_der_mm + hueco_mm, W / MM))
    col = columna_referencia(src)
    ancho_ref = (col["L"]["ancho"] + col["R"]["ancho"]) / 2.0
    return {
        "W": W, "H": H,
        "area_w": area_w,
        "scale": area_w / ancho_ref,
        "gutter_left": ml + area_w,
        "gutter_right": W - mr - area_w,
        "col": col,
    }, ancho_ref


def calcular_deltas_verticales(src, geom, margen_superior_mm, margen_inferior_mm):
    """A partir de los margenes superior/inferior deseados (en mm, medidos
    sobre la pagina/lado con MAS contenido del libro), calcula los deltas en
    puntos que hay que aplicar en place() para que esa pagina de referencia
    quede exactamente con esos margenes. Estos mismos deltas (fijos, en
    puntos) se aplican despues a TODAS las paginas del libro."""
    h_ref = altura_referencia(src)
    h_ref_scaled = h_ref * geom["scale"]
    top_pt = margen_superior_mm * MM
    bottom_pt = margen_inferior_mm * MM
    # top_delta_pt es cuanto hay que RESTAR al "top" centrado por defecto
    # para que la pagina de referencia quede con margen_superior_mm exacto.
    top_centrado_pt = (geom["H"] - h_ref_scaled) / 2.0
    top_delta_pt = top_centrado_pt - top_pt
    bottom_centrado_pt = top_centrado_pt  # por simetria del centrado original
    bottom_delta_pt = bottom_centrado_pt - bottom_pt
    return top_delta_pt, bottom_delta_pt


def generar_todo(fuente, salida, cuadernillos,
                  margen_lateral_mm=MARGEN_LATERAL_MM_DEFAULT,
                  hueco_central_mm=HUECO_CENTRAL_MM_DEFAULT,
                  margen_superior_mm=None,
                  margen_inferior_mm=None,
                  cal_activa=CAL_ACTIVA_DEFAULT,
                  cal_margen_izq_mm=CAL_AJUSTE_MARGEN_IZQ_MM_DEFAULT,
                  cal_hueco_mm=CAL_AJUSTE_HUECO_MM_DEFAULT):
    """Ejecuta todo el proceso (leer fuente, quitar amarillo, calcular
    imposicion, generar los 3 PDFs y las verificaciones). Devuelve una lista
    de lineas de texto (log) para que tanto la consola como la interfaz
    grafica puedan mostrar el mismo resultado.

    margen_superior_mm / margen_inferior_mm: margenes verticales deseados,
    medidos sobre la pagina/lado con MAS contenido del libro (la referencia).
    Si se dejan en None, se calculan automaticamente (centrado natural)."""
    log = []

    def p(*args):
        log.append(" ".join(str(a) for a in args))

    if not os.path.exists(fuente):
        p("ERROR: no se encontro el PDF fuente en", fuente)
        return log, None

    os.makedirs(salida, exist_ok=True)
    src = fitz.open(fuente)

    src_index = build_source_index(src)
    n_amarillo = quitar_marcadores_amarillos(src)
    p("Marcadores amarillos eliminados del PDF fuente:", n_amarillo)

    # Margen izquierdo se ve afectado por la calibracion; el derecho NUNCA
    # se calibra (ya sale exacto en la impresion segun lo confirmado).
    margen_izq_efectivo = margen_lateral_mm - (cal_margen_izq_mm if cal_activa else 0.0)
    margen_der_efectivo = margen_lateral_mm
    hueco_efectivo = hueco_central_mm - (cal_hueco_mm if cal_activa else 0.0)

    try:
        geom, ancho_ref = calcular_geometria(src, margen_izq_efectivo, margen_der_efectivo, hueco_efectivo)
    except ValueError as e:
        p("ERROR:", str(e))
        src.close()
        return log, None

    # Si no se especifican margenes verticales, se usa el centrado natural
    # (margen superior = margen inferior) como valor por defecto.
    if margen_superior_mm is None or margen_inferior_mm is None:
        h_ref = altura_referencia(src)
        centrado_mm = (geom["H"] - h_ref * geom["scale"]) / 2.0 / MM
        if margen_superior_mm is None:
            margen_superior_mm = round(centrado_mm, 1)
        if margen_inferior_mm is None:
            margen_inferior_mm = round(centrado_mm, 1)

    top_delta_pt, bottom_delta_pt = calcular_deltas_verticales(src, geom, margen_superior_mm, margen_inferior_mm)
    geom["top_delta_pt"] = top_delta_pt
    geom["bottom_delta_pt"] = bottom_delta_pt

    p("VERSIÓN DEL SCRIPT:", VERSION)
    p("Fuente:", fuente, "| medios-lados:", len(src_index))
    p("Cuadernillos:", cuadernillos)
    p("Calibración activa:", cal_activa)
    p("  margen izquierdo base=%.1fmm  ajuste=-%.1fmm  efectivo=%.1fmm" %
      (margen_lateral_mm, (cal_margen_izq_mm if cal_activa else 0.0), margen_izq_efectivo))
    p("  margen derecho (sin ajuste)=%.1fmm" % margen_der_efectivo)
    p("  hueco central base=%.1fmm  ajuste=-%.1fmm  efectivo=%.1fmm" %
      (hueco_central_mm, (cal_hueco_mm if cal_activa else 0.0), hueco_efectivo))
    p("  margen superior (página con más contenido)=%.1fmm" % margen_superior_mm)
    p("  margen inferior (página con más contenido)=%.1fmm" % margen_inferior_mm)
    p("columna de referencia I: %dpt | columna de referencia D: %dpt | escala uniforme: %.3f" %
      (round(geom["col"]["L"]["ancho"]), round(geom["col"]["R"]["ancho"]), geom["scale"]))

    hojas = imposicion(cuadernillos)
    p("Hojas físicas:", len(hojas))
    for h in hojas:
        p("  cuad", h["cuadernillo"], "hoja", h["hoja"], "frente", h["frente"], "reverso", h["reverso"])

    ruta_frentes = os.path.join(salida, "frentes.pdf")
    ruta_reversos = os.path.join(salida, "reversos.pdf")
    ruta_combinado = os.path.join(salida, "combinado.pdf")
    render(hojas, "frente", src, src_index, geom, ruta_frentes)
    # orden_reverso=False: al voltear el MONTON COMPLETO de frentes ya
    # impresos (como un solo bloque, sin reordenar hojas individuales), el
    # volteo fisico YA invierte por si mismo el orden de la pila (lo que
    # quedaba arriba pasa a quedar abajo). Por eso reversos.pdf debe generarse
    # en el MISMO orden que frentes.pdf (hoja por hoja, 1,2,3...); si aqui se
    # volviera a invertir el orden, se cancelaria la inversion fisica del
    # volteo y el resultado saldria al reves (que es justamente el problema
    # que se detecto al probarlo con la impresora real).
    render(hojas, "reverso", src, src_index, geom, ruta_reversos, orden_reverso=False)
    render(hojas, "combinado", src, src_index, geom, ruta_combinado)
    p("Generado en:", salida)

    # ---------------- VERIFICACIÓN: medidas reales en el PDF de salida ----------------
    p("")
    p("===== VERIFICACIÓN DE MÁRGENES (medido en el PDF generado) =====")
    chk = fitz.open(ruta_frentes)
    for i in range(min(3, len(chk))):
        pg = chk[i]
        Wp = pg.rect.width
        aL = fitz.Rect(0, 0, Wp / 2, pg.rect.height)
        aR = fitz.Rect(Wp / 2, 0, Wp, pg.rect.height)
        uL = None
        for b in pg.get_text("blocks", clip=aL):
            if b[4].strip():
                r = fitz.Rect(b[:4]) & aL
                if not r.is_empty:
                    uL = r if uL is None else (uL | r)
        uR = None
        for b in pg.get_text("blocks", clip=aR):
            if b[4].strip():
                r = fitz.Rect(b[:4]) & aR
                if not r.is_empty:
                    uR = r if uR is None else (uR | r)
        if uL and uR:
            m_izq = uL.x0 / MM
            m_hueco = (uR.x0 - uL.x1) / MM
            m_der = (Wp - uR.x1) / MM
            m_arriba = uL.y0 / MM
            m_abajo = (pg.rect.height - uL.y1) / MM
            p(f"  página{i}: margen_izq={m_izq:.1f}mm  hueco={m_hueco:.1f}mm  margen_der={m_der:.1f}mm  "
              f"arriba={m_arriba:.1f}mm  abajo={m_abajo:.1f}mm")
    chk.close()
    p("(Estos números son del PDF; si al medir la hoja YA IMPRESA con regla salen distintos,")
    p(" ajusta los valores de calibración y vuelve a generar.)")
    p("===== FIN VERIFICACIÓN =====")

    # ---------------- VERIFICACIÓN 2: número de página impreso por posición ----------------
    p("")
    p("===== VERIFICACIÓN 2: número de página impreso por posición =====")
    p("(debe leerse en orden ascendente 1,2,3,4... ; guiones = páginas sin número)")
    import re as _re
    src2 = fitz.open(fuente)

    def numero_pie(pageno, lado):
        pg = src2[pageno]
        area = half_clip(pg, lado)
        pie = fitz.Rect(area.x0, pg.rect.height * 0.9, area.x1, pg.rect.height)
        texto_pie = " ".join(pg.get_text("text", clip=pie).split())
        nums = _re.findall(r"\b(\d{1,3})\b", texto_pie)
        return nums[-1] if nums else "-"

    linea = []
    for pos, (pageno, lado) in enumerate(src_index, start=1):
        num = numero_pie(pageno, lado)
        linea.append(f"{pos}:{num}")
        if pos % 8 == 0:
            p("  " + "  ".join(linea))
            linea = []
    if linea:
        p("  " + "  ".join(linea))
    src2.close()
    p("===== FIN VERIFICACIÓN 2 =====")

    return log, {"frentes": ruta_frentes, "reversos": ruta_reversos, "combinado": ruta_combinado}


# =====================================================================
# MODO CONSOLA (compatibilidad): python3 generar_imposicion.py 12 16 16
# =====================================================================
def _run_cli():
    if len(sys.argv) > 1:
        cuadernillos = [int(x) for x in sys.argv[1:]]
    else:
        cuadernillos = CUADERNILLOS_DEFAULT
    log, rutas = generar_todo(FUENTE_DEFAULT, SALIDA_DEFAULT, cuadernillos)
    for linea in log:
        print(linea)


NOMBRE_VENTANA = "\U0001F4D6 Imposition_handcrafted project"  # 📖 + nombre


# =====================================================================
# MODO INTERFAZ GRÁFICA (ventana con Tkinter)
# =====================================================================
def _run_gui():
    import tkinter as tk
    from tkinter import ttk, filedialog, messagebox

    root = tk.Tk()
    root.title(NOMBRE_VENTANA)
    root.geometry("800x760")

    pad = {"padx": 8, "pady": 4}

    # Valores iniciales de margen vertical: si ya existe un PDF generado
    # previamente en la carpeta de salida, se usan sus márgenes REALES
    # (el estado que el usuario ya imprimió). Si no existe, se calcula un
    # valor teórico aproximado (centrado natural) a partir del PDF de origen.
    sup_actual, inf_actual = medir_margenes_verticales_actuales(SALIDA_DEFAULT)
    if sup_actual is None or inf_actual is None:
        aprox = medir_margen_vertical_aproximado(FUENTE_DEFAULT)
        if aprox is None:
            aprox = 7.9  # valor de respaldo razonable
        sup_actual, inf_actual = aprox, aprox

    # ---- variables ----
    var_fuente = tk.StringVar(value=FUENTE_DEFAULT)
    var_salida = tk.StringVar(value=SALIDA_DEFAULT)
    var_cuadernillos = tk.StringVar(value=" ".join(str(x) for x in CUADERNILLOS_DEFAULT))
    var_margen_lateral = tk.DoubleVar(value=MARGEN_LATERAL_MM_DEFAULT)
    var_hueco = tk.DoubleVar(value=HUECO_CENTRAL_MM_DEFAULT)
    var_margen_superior = tk.DoubleVar(value=sup_actual)
    var_margen_inferior = tk.DoubleVar(value=inf_actual)
    var_cal_activa = tk.BooleanVar(value=CAL_ACTIVA_DEFAULT)
    var_cal_margen_izq = tk.DoubleVar(value=CAL_AJUSTE_MARGEN_IZQ_MM_DEFAULT)
    var_cal_hueco = tk.DoubleVar(value=CAL_AJUSTE_HUECO_MM_DEFAULT)

    # ---- contenedor con scroll (por si la ventana queda pequeña) ----
    contenedor = ttk.Frame(root)
    contenedor.pack(fill="both", expand=True)
    canvas = tk.Canvas(contenedor, highlightthickness=0)
    vscroll = ttk.Scrollbar(contenedor, orient="vertical", command=canvas.yview)
    canvas.configure(yscrollcommand=vscroll.set)
    canvas.pack(side="left", fill="both", expand=True)
    vscroll.pack(side="right", fill="y")

    frm = ttk.Frame(canvas)
    frm_id = canvas.create_window((0, 0), window=frm, anchor="nw")

    def _on_frm_configure(_event):
        canvas.configure(scrollregion=canvas.bbox("all"))

    def _on_canvas_configure(event):
        canvas.itemconfig(frm_id, width=event.width)

    frm.bind("<Configure>", _on_frm_configure)
    canvas.bind("<Configure>", _on_canvas_configure)

    # ---- sección: archivos ----
    sec1 = ttk.LabelFrame(frm, text="Archivos")
    sec1.pack(fill="x", **pad)

    def fila_archivo(parent, label, var, es_carpeta=False):
        f = ttk.Frame(parent)
        f.pack(fill="x", **pad)
        ttk.Label(f, text=label, width=22).pack(side="left")
        ttk.Entry(f, textvariable=var).pack(side="left", fill="x", expand=True, padx=4)

        def elegir():
            if es_carpeta:
                r = filedialog.askdirectory(initialdir=var.get() or BASE)
            else:
                r = filedialog.askopenfilename(initialdir=os.path.dirname(var.get() or BASE),
                                                filetypes=[("PDF", "*.pdf")])
            if r:
                var.set(r)
        ttk.Button(f, text="Elegir…", command=elegir).pack(side="left")

    fila_archivo(sec1, "PDF de origen:", var_fuente, es_carpeta=False)
    fila_archivo(sec1, "Carpeta de salida:", var_salida, es_carpeta=True)

    # ---- sección: cuadernillos ----
    sec2 = ttk.LabelFrame(frm, text="Cuadernillos (número de páginas de cada cuadernillo, separados por espacio)")
    sec2.pack(fill="x", **pad)
    ttk.Entry(sec2, textvariable=var_cuadernillos).pack(fill="x", **pad)
    ttk.Label(sec2, text="Ejemplo: 12 16 16   (cada número debe ser múltiplo de 4)",
              foreground="#555").pack(anchor="w", padx=8)

    # ---- sección: valores base de diseño ----
    sec3 = ttk.LabelFrame(frm, text="Valores base de diseño (los definidos originalmente)")
    sec3.pack(fill="x", **pad)

    def fila_num(parent, label, var):
        f = ttk.Frame(parent)
        f.pack(fill="x", **pad)
        ttk.Label(f, text=label, width=42).pack(side="left")
        ttk.Entry(f, textvariable=var, width=10).pack(side="left")
        ttk.Label(f, text="mm").pack(side="left")

    fila_num(sec3, "Margen lateral (izquierdo base y derecho fijo):", var_margen_lateral)
    fila_num(sec3, "Hueco central base:", var_hueco)

    # ---- subsección: márgenes verticales (superior/inferior), con valor aproximado precargado ----
    sec3b = ttk.LabelFrame(sec3, text="Márgenes verticales (calculados de forma aproximada; editables)")
    sec3b.pack(fill="x", padx=6, pady=(6, 8))
    fila_num(sec3b, "Margen superior (página con más contenido):", var_margen_superior)
    fila_num(sec3b, "Margen inferior (página con más contenido):", var_margen_inferior)

    def recalcular_margen_vertical():
        sup, inf = medir_margenes_verticales_actuales(var_salida.get())
        if sup is None or inf is None:
            aprox = medir_margen_vertical_aproximado(
                var_fuente.get(), var_margen_lateral.get(), var_hueco.get())
            if aprox is None:
                messagebox.showerror("Error", "No se pudo calcular el margen aproximado.")
                return
            sup, inf = aprox, aprox
        var_margen_superior.set(sup)
        var_margen_inferior.set(inf)

    ttk.Button(sec3b, text="Recalcular valores a partir del PDF más reciente",
               command=recalcular_margen_vertical).pack(anchor="w", padx=8, pady=(0, 8))

    # ---- sección: calibración ajustable ----
    sec4 = ttk.LabelFrame(frm, text="Calibración ajustable (compensa diferencias vistas al imprimir)")
    sec4.pack(fill="x", **pad)
    ttk.Checkbutton(sec4, text="Aplicar valores de calibración ajustable",
                     variable=var_cal_activa).pack(anchor="w", padx=8, pady=(4, 8))

    fila_num(sec4, "Reducir margen izquierdo en:", var_cal_margen_izq)
    fila_num(sec4, "Reducir hueco central en:", var_cal_hueco)
    ttk.Label(sec4,
              text="Nota: el margen derecho nunca se calibra (ya sale exacto al imprimir).",
              foreground="#555").pack(anchor="w", padx=8, pady=(0, 6))

    # ---- registro de resultado ----
    sec5 = ttk.LabelFrame(frm, text="Resultado")
    sec5.pack(fill="both", expand=True, **pad)
    txt = tk.Text(sec5, wrap="word", height=14)
    txt.pack(fill="both", expand=True, padx=6, pady=6)
    scroll = ttk.Scrollbar(txt, command=txt.yview)
    txt.configure(yscrollcommand=scroll.set)
    scroll.pack(side="right", fill="y")

    # =====================================================================
    # ANIMACION DEL LIBRO (se reproduce mientras/despues de generar los PDFs)
    # =====================================================================
    # Se dibuja DIRECTAMENTE SOBRE LA VENTANA PRINCIPAL (un Canvas superpuesto
    # que cubre toda la ventana), sin abrir ninguna ventana adicional. La
    # tapa cerrada cae desde el borde superior de la ventana hasta su centro
    # vertical; ahi las tapas se abren, aparecen 10 paginas en abanico (18
    # grados cada una, de izquierda a derecha), y luego el libro se cierra
    # al unisono (paginas + tapas) mostrando su grosor/volumen. Al terminar
    # se muestra el mensaje de confirmacion superpuesto sobre el libro
    # cerrado.
    COLOR_TAPA = "#3b2415"       # marron oscuro
    COLOR_TAPA_BORDE = "#241509"
    COLOR_PAGINA = "#f5f1e6"
    COLOR_PAGINA_BORDE = "#c9c2ac"
    COLOR_FONDO = "#dcdcdc"

    def _ease_out(t):
        return 1 - (1 - t) ** 3

    def reproducir_animacion(al_terminar):
        """Reproduce la animacion superpuesta directamente sobre la ventana
        principal (un Canvas que cubre toda la ventana); llama a
        al_terminar(cv) cuando el libro ha vuelto a estar cerrado, para
        mostrar el mensaje final y luego quitar el overlay."""
        # IMPORTANTE: se fuerza el redibujado pendiente (update_idletasks)
        # ANTES de medir el tamano real de la ventana. Sin esto, winfo_width
        # / winfo_height pueden devolver un tamano desactualizado (de un
        # momento anterior al del layout final), lo que dejaba un Canvas mas
        # chico que la ventana real y por eso se veia un espacio en blanco
        # sin cubrir en la parte superior.
        root.update_idletasks()
        anim_w = max(root.winfo_width(), 1) or 800
        anim_h = max(root.winfo_height(), 1) or 760

        LOMO_X, LOMO_Y = anim_w // 2, anim_h // 2  # centro exacto de la ventana
        # FACTOR_TAMANO=0.5 reduce el libro (radio del abanico y grosor de
        # tapas/paginas) a la mitad de su tamano anterior, tal como se pidio.
        FACTOR_TAMANO = 0.5
        escala = (min(anim_w, anim_h) / 340.0) * FACTOR_TAMANO
        RADIO_TAPA = 150 * escala
        ACHATE = 0.34
        GROSOR_HOJA_PX = 1.3 * escala
        GROSOR_TAPA_PX = 3.0 * escala

        # No se pasan width/height explicitos al crear el Canvas: se deja
        # que place(relwidth=1, relheight=1) sea la UNICA fuente de verdad
        # sobre el tamano real del widget, para que coincida exactamente con
        # la ventana (evita el espacio sin cubrir de antes).
        cv = tk.Canvas(root, highlightthickness=0)
        cv.place(x=0, y=0, relwidth=1, relheight=1)
        # IMPORTANTE: en un widget Canvas, TANTO lift() COMO tkraise() estan
        # sobrescritos para comportarse como tag_raise() (que sube un
        # elemento DENTRO del canvas, no el widget) y exigen un argumento
        # obligatorio; llamar a cualquiera de los dos sin argumentos lanza
        # TclError ("wrong # args") y congela la ventana (asi se confirmo
        # con dos intentos reales). No existe un metodo con ese nombre que
        # funcione para "subir el widget completo" en un Canvas. No hace
        # falta: al crear este Canvas DESPUES de todos los demas widgets de
        # la ventana, Tk ya lo coloca por encima en el orden de apilamiento
        # por defecto, sin necesidad de ningun comando adicional.

        # ---- Fondo "transparente": en vez de pintar el Canvas de un color
        # solido (que tapaba la interfaz real), se toma una captura de
        # pantalla EXACTA de la ventana en este instante y se usa como
        # imagen de fondo del Canvas. Asi la animacion se ve flotando sobre
        # la interfaz real (sin imponer ningun color), en vez de sobre un
        # rectangulo de un solo color. Requiere Pillow; si no esta
        # disponible o falla la captura, se usa como respaldo el color real
        # del tema de la ventana (no un color inventado). ----
        try:
            from PIL import ImageGrab, ImageTk
            x0, y0 = root.winfo_rootx(), root.winfo_rooty()
            captura = ImageGrab.grab(bbox=(x0, y0, x0 + anim_w, y0 + anim_h))
            foto_fondo = ImageTk.PhotoImage(captura)
            cv.create_image(0, 0, anchor="nw", image=foto_fondo, tags="fondo_captura")
            cv._foto_fondo_ref = foto_fondo  # evita que el garbage collector la borre
        except Exception:
            try:
                color_tema = ttk.Style().lookup("TFrame", "background") or root.cget("bg")
            except Exception:
                color_tema = root.cget("bg")
            cv.configure(bg=color_tema)

        def _cv_valida():
            try:
                return bool(cv.winfo_exists())
            except Exception:
                return False

        def _punto_abanico(angulo_deg, radio, pivot):
            """Punto sobre el 'abanico' de 180 grados, visto desde abajo: 0
            grados es el lado izquierdo, 180 el lado derecho, 90 el centro
            (de frente). Se aplica achatamiento vertical (ACHATE) para
            simular la perspectiva inclinada hacia el espectador."""
            px, py = pivot
            rad = math.radians(angulo_deg)
            x = px - math.cos(rad) * radio
            y = py - math.sin(rad) * radio * ACHATE
            return x, y

        def _dibujar_tapa(angulo_deg, color, borde, pivot):
            """Dibuja una tapa/pagina como un triangulo delgado desde el
            punto de apoyo (pivot) hasta el borde del abanico, en el angulo
            indicado (0=izq, 180=der)."""
            px, py = pivot
            x1, y1 = _punto_abanico(angulo_deg - 3, RADIO_TAPA, pivot)
            x2, y2 = _punto_abanico(angulo_deg + 3, RADIO_TAPA, pivot)
            return cv.create_polygon(
                px, py, x1, y1, x2, y2,
                fill=color, outline=borde, width=1, smooth=False)

        # ---- FASE 1: la tapa cerrada (de perfil, vertical) cae desde el
        # borde superior de la ventana (y=0) hasta el centro vertical de la
        # ventana (y=LOMO_Y), donde queda apoyada sobre su canto. ----
        def fase1_caida(paso=0, pasos=10, duracion_ms=175):
            if not _cv_valida():
                return
            t = _ease_out(paso / pasos)
            offset = -LOMO_Y * (1 - t)  # en t=0 el pivot esta en y=0 (borde superior); en t=1, en y=LOMO_Y (centro)
            pivot = (LOMO_X, LOMO_Y + offset)
            cv.delete("tapa_cerrada")
            x1, y1 = _punto_abanico(90 - 2, RADIO_TAPA, pivot)
            x2, y2 = _punto_abanico(90 + 2, RADIO_TAPA, pivot)
            cv.create_polygon(
                pivot[0], pivot[1], x1, y1, x2, y2,
                fill=COLOR_TAPA, outline=COLOR_TAPA_BORDE, width=2,
                tags="tapa_cerrada")
            if paso < pasos:
                cv.after(max(1, int(duracion_ms / pasos)), lambda: fase1_caida(paso + 1, pasos, duracion_ms))
            else:
                cv.after(40, fase2_apertura)

        # ---- FASE 2: las tapas se abren (giran desde 90 grados hasta 0 y
        # 180 grados: tapa izquierda y tapa derecha) con el pivot fijo en el
        # centro de la ventana. ----
        def fase2_apertura(paso=0, pasos=12, duracion_ms=200):
            if not _cv_valida():
                return
            t = _ease_out(paso / pasos)
            ang_izq = 90 - t * 90   # de 90 (cerrada) a 0 (abierta, plana a la izquierda)
            ang_der = 90 + t * 90   # de 90 (cerrada) a 180 (abierta, plana a la derecha)
            pivot = (LOMO_X, LOMO_Y)
            cv.delete("tapa_cerrada")
            cv.delete("tmp_tapas")
            i1 = _dibujar_tapa(ang_izq, COLOR_TAPA, COLOR_TAPA_BORDE, pivot)
            i2 = _dibujar_tapa(ang_der, COLOR_TAPA, COLOR_TAPA_BORDE, pivot)
            cv.itemconfig(i1, tags="tmp_tapas")
            cv.itemconfig(i2, tags="tmp_tapas")
            if paso < pasos:
                cv.after(max(1, int(duracion_ms / pasos)), lambda: fase2_apertura(paso + 1, pasos, duracion_ms))
            else:
                cv.after(75, lambda: fase3_paginas(0))

        # ---- FASE 3: 10 paginas aparecen de izquierda a derecha, insertadas
        # en el lomo con 18 grados de separacion exacta entre si (10 x 18 =
        # 180), con aparicion progresiva/sutil (fade). Esta fase dura 1
        # segundo MAS que la version anterior, repartido equitativamente
        # entre las 10 paginas (350ms cada una en vez de 250ms; 10 x 100ms
        # de aumento = 1000ms = 1 segundo extra en total). ----
        N_PAGINAS = 10
        SEP_GRADOS = 180.0 / N_PAGINAS  # 18 grados

        def _angulo_pagina(idx):
            # idx 0 = la mas a la izquierda (cerca de 0 grados), idx 9 = la
            # mas a la derecha (cerca de 180 grados); centradas en su sector.
            return SEP_GRADOS * idx + SEP_GRADOS / 2.0

        # Patrones de "stipple" (punteado) de Tkinter, de mas transparente a
        # totalmente solido. Como el fondo ya no es un color plano (es la
        # captura de pantalla de la interfaz real), la aparicion sutil de
        # cada pagina ya NO puede lograrse interpolando colores hacia un
        # "color de fondo" fijo -- en su lugar se usa stipple, que deja ver
        # lo que sea que haya detras (cualquier imagen o color) a traves de
        # un patron punteado cada vez mas denso, logrando el mismo efecto de
        # aparicion progresiva sin depender del color de fondo.
        _STIPPLE_FADE = ["gray12", "gray25", "gray25", "gray50", "gray50", ""]

        def fase3_paginas(idx, sub_paso=0, sub_pasos=6, duracion_ms=350):
            if not _cv_valida():
                return
            if idx >= N_PAGINAS:
                cv.after(75, lambda: fase4_cierre(0))
                return
            ang = _angulo_pagina(idx)
            cv.delete("pagina_fade_%d" % idx)
            pivot = (LOMO_X, LOMO_Y)
            item = _dibujar_tapa(ang, COLOR_PAGINA, COLOR_PAGINA_BORDE, pivot)
            indice_stipple = min(sub_paso, len(_STIPPLE_FADE) - 1)
            cv.itemconfig(item, stipple=_STIPPLE_FADE[indice_stipple], tags="pagina_fade_%d" % idx)
            if sub_paso < sub_pasos:
                cv.after(max(1, int(duracion_ms / sub_pasos)),
                         lambda: fase3_paginas(idx, sub_paso + 1, sub_pasos, duracion_ms))
            else:
                cv.after(10, lambda: fase3_paginas(idx + 1))

        # ---- FASE 4: el libro se cierra AL UNISONO: las 10 paginas y las 2
        # tapas cierran su angulo hacia 90 grados juntas, en el mismo
        # movimiento. Mientras se cierran, el punto de apoyo (pivot) de cada
        # elemento se desplaza progresivamente para simular el apilamiento
        # (grosor) del libro cerrado: al terminar, se ve un pequeño bloque
        # con volumen (el lomo grueso) en vez de una sola linea plana. ----
        # Orden de apilamiento (de abajo hacia arriba en el "lomo"):
        # tapa trasera, 10 paginas, tapa delantera.
        elementos_cierre = (
            [("tapa", 0, COLOR_TAPA, COLOR_TAPA_BORDE, GROSOR_TAPA_PX)] +
            [("pagina", i, COLOR_PAGINA, COLOR_PAGINA_BORDE, GROSOR_HOJA_PX) for i in range(N_PAGINAS)] +
            [("tapa", 1, COLOR_TAPA, COLOR_TAPA_BORDE, GROSOR_TAPA_PX)]
        )
        grosor_total = sum(e[4] for e in elementos_cierre)

        def fase4_cierre(paso, pasos=20, duracion_ms=300):
            if not _cv_valida():
                return
            if paso == 0:
                # Limpieza CRITICA: al entrar al cierre hay que borrar las
                # formas de las fases anteriores (tapas abiertas "tmp_tapas"
                # y las 10 paginas "pagina_fade_N"). Si no se borran aqui,
                # quedan dibujadas de fondo mientras el nuevo grupo de
                # poligonos del cierre se anima encima, dando la falsa
                # impresion de "dos libros" (uno abierto estatico detras del
                # que se cierra). Se borran ANTES del primer cuadro para que
                # en todo momento exista un unico conjunto de formas.
                cv.delete("tmp_tapas")
                for i in range(N_PAGINAS):
                    cv.delete("pagina_fade_%d" % i)
            t = _ease_out(paso / pasos)
            cv.delete("cierre_todo")
            acumulado = 0.0
            for tipo, idx, color, borde, grosor in elementos_cierre:
                if tipo == "tapa" and idx == 0:
                    ang_abierto = 0.0
                elif tipo == "tapa" and idx == 1:
                    ang_abierto = 180.0
                else:
                    ang_abierto = _angulo_pagina(idx)
                ang_actual = ang_abierto + (90 - ang_abierto) * t
                # desplazamiento vertical del pivot proporcional al progreso
                # del cierre y a la posicion de apilamiento del elemento,
                # para que al final se vea el grosor/volumen del libro.
                offset_y = -(acumulado - grosor_total / 2.0) * t
                pivot = (LOMO_X, LOMO_Y + offset_y)
                item = _dibujar_tapa(ang_actual, color, borde, pivot)
                cv.itemconfig(item, tags="cierre_todo")
                acumulado += grosor
            if paso < pasos:
                cv.after(max(1, int(duracion_ms / pasos)), lambda: fase4_cierre(paso + 1, pasos, duracion_ms))
            else:
                cv.after(75, lambda: al_terminar(cv))

        fase1_caida()

    def generar():
        try:
            cuadernillos = [int(x) for x in var_cuadernillos.get().split()]
        except ValueError:
            messagebox.showerror("Error", "Los cuadernillos deben ser números enteros separados por espacio.")
            return
        txt.delete("1.0", "end")
        txt.insert("end", "Generando…\n")

        # La animacion arranca DE INMEDIATO al hacer clic (sin esperar a que
        # termine la generacion real de los PDFs), para que se sienta rapida.
        # La generacion real corre en un hilo en segundo plano; cuando ambas
        # cosas terminan (animacion Y generacion real), se muestra el
        # resultado en el log y, si todo salio bien, el mensaje final sobre
        # el libro cerrado.
        resultado = {"log": None, "rutas": None, "error": None, "listo": False}

        def trabajo_en_segundo_plano():
            try:
                log, rutas = generar_todo(
                    var_fuente.get(), var_salida.get(), cuadernillos,
                    margen_lateral_mm=var_margen_lateral.get(),
                    hueco_central_mm=var_hueco.get(),
                    margen_superior_mm=var_margen_superior.get(),
                    margen_inferior_mm=var_margen_inferior.get(),
                    cal_activa=var_cal_activa.get(),
                    cal_margen_izq_mm=var_cal_margen_izq.get(),
                    cal_hueco_mm=var_cal_hueco.get(),
                )
                resultado["log"] = log
                resultado["rutas"] = rutas
            except Exception as e:
                resultado["error"] = str(e)
            finally:
                resultado["listo"] = True

        hilo = threading.Thread(target=trabajo_en_segundo_plano, daemon=True)
        hilo.start()

        def finalizar_con_resultado(cv_anim):
            # Si la animacion termino pero la generacion real aun no, se
            # espera (sin bloquear la ventana) revisando cada 100ms.
            if not resultado["listo"]:
                cv_anim.after(100, lambda: finalizar_con_resultado(cv_anim))
                return
            cv_anim.destroy()
            if resultado["error"] is not None:
                txt.delete("1.0", "end")
                txt.insert("end", "ERROR: %s\n" % resultado["error"])
                return
            txt.delete("1.0", "end")
            txt.insert("end", "\n".join(resultado["log"]))
            if resultado["rutas"]:
                messagebox.showinfo("", "Bloques generados correctamente \u2713")

        reproducir_animacion(finalizar_con_resultado)

    botones = ttk.Frame(frm)
    botones.pack(fill="x", **pad)
    ttk.Button(botones, text="Generar PDFs", command=generar).pack(side="left")

    root.mainloop()


if __name__ == "__main__":
    # Sin argumentos -> interfaz grafica. Con numeros -> modo consola (compatibilidad).
    if len(sys.argv) > 1 and all(a.lstrip("-").isdigit() for a in sys.argv[1:]):
        _run_cli()
    else:
        _run_gui()
