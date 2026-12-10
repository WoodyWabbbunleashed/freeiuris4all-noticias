"""Noticias (08/12/2026): titulares de prensa jurídica, económica, tecnológica y de inteligencia artificial para /noticias/.

    python noticias/noticias.py [salida.json]      (por defecto C:\\Users\\danie\\FreeIuris4All-datos\\noticias.json)

Qué hace: lee los RSS de FUENTES (una petición por fuente y pasada, con pausa entre ellas) y guarda SOLO
titular, enlace al original, fuente, fecha y categoría. NUNCA el texto del artículo ni sus imágenes
(derechos de autor: arts. 32 y 129 bis TRLPI). Se une con el JSON anterior sin duplicar (por enlace): si una
fuente falla, se conservan sus noticias de antes. Máximo MAX_POR_CATEGORIA por categoría, las más recientes.

Si existe la variable de entorno GROQ_API_KEY, cada noticia NUEVA recibe "resumen_ia": una frase escrita por la IA
a partir SOLO del titular (la web la marca «Resumen automático (IA)»). Sin clave, sin resumen. La clave nunca se muestra.
Solo biblioteca estándar de Python.
"""
import email.utils
import html
import json
import os
import re
import sys
import time
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from pathlib import Path

SALIDA = Path(r"C:\Users\danie\FreeIuris4All-datos\noticias.json")
UA = "FreeIuris4All-noticias/1.0 (+https://freeiurisesp-3fec0.web.app)"
PAUSA = 1.5            # segundos entre peticiones (Noticias Jurídicas pide Crawl-delay 20: solo se le hace UNA por pasada)
MAX_POR_CATEGORIA = 40
MAX_BYTES = 5_000_000  # tope de lo que se lee de cada RSS
MAX_POR_FUENTE = 20    # para que una fuente muy activa (el BOE publica >100 al día) no tape a la otra de su categoría

# (categoría, nombre de la fuente, RSS, filtro). Para añadir o quitar una fuente, edita esta lista.
# Filtro = expresión que debe aparecer en «enlace + categoría del RSS» (None = todas):
#  - Noticias Jurídicas mezcla noticias con fichas de legislación sin fecha (/l/): solo noticias y tribunas.
#  - BOE: solo «I. Disposiciones generales» (leyes, decretos…) y la sección del Tribunal Constitucional;
#    fuera nombramientos, oposiciones, anuncios y el propio sumario.
FUENTES = [
    ("juridicas", "Noticias Jurídicas", "https://noticias.juridicas.com/feeds/rss.xml", r"/(actualidad|conocimiento)/"),
    ("juridicas", "BOE", "https://www.boe.es/rss/boe.php", r"Disposiciones generales|Tribunal Constitucional"),
    ("economicas", "Expansión", "https://e00-expansion.uecdn.es/rss/economia.xml", None),
    ("economicas", "Europa Press", "https://www.europapress.es/rss/rss.aspx?ch=00136", None),
    ("tecnologicas", "Xataka", "https://www.xataka.com/feedburner.xml", None),
    ("tecnologicas", "Europa Press", "https://www.europapress.es/rss/rss.aspx?ch=00564", None),
    ("tecnologicas", "The Verge (EN)", "https://www.theverge.com/rss/tech/index.xml", None),
    ("tecnologicas", "Ars Technica (EN)", "https://feeds.arstechnica.com/arstechnica/technology-lab", None),
    # Solo inteligencia artificial (08/12/2026): canales temáticos de IA; robots.txt de ambos lo permite (comprobado).
    ("ia", "Xataka", "https://www.xataka.com/tag/inteligencia-artificial/rss2.xml", None),
    ("ia", "Hipertextual", "https://hipertextual.com/inteligencia-artificial/feed/", None),
    ("ia", "TechCrunch (EN)", "https://techcrunch.com/category/artificial-intelligence/feed/", None),
    ("ia", "MIT Technology Review (EN)", "https://www.technologyreview.com/topic/artificial-intelligence/feed", None),
]

GROQ_URL = "https://api.groq.com/openai/v1/chat/completions"
GROQ_MODELO = "openai/gpt-oss-20b"
GROQ_PAUSA = 2.5       # el plan gratuito admite ~30 peticiones por minuto
INSTRUCCION = ("Reescribe en español, en UNA sola frase de 25 palabras como máximo, lo que dice este titular de prensa. "
               "No añadas ningún dato, cifra, nombre, causa ni valoración que no esté en el titular. "
               "Responde solo con la frase, sin comillas.")

STC = re.compile(r"\bSTC\s+(\d{1,4})\s*/\s*(\d{4})\b")
STC_BOE = re.compile(r"\bSentencia\s+(\d{1,4})/(\d{4})\b")   # títulos del BOE en la sección del TC: «Pleno. Sentencia 12/2026, de…»


def _local(tag):
    """Nombre de la etiqueta sin espacio de nombres ({http://www.w3.org/2005/Atom}entry → entry)."""
    return tag.rsplit("}", 1)[-1]


def _hijo(el, nombre):
    return next((h for h in el if _local(h.tag) == nombre), None)


def _fecha(texto):
    """Fecha RSS (RFC 822) o Atom (ISO 8601) → ISO en UTC. None si no se entiende."""
    texto = (texto or "").strip()
    if not texto:
        return None
    try:
        d = email.utils.parsedate_to_datetime(texto)
    except (TypeError, ValueError, IndexError):
        try:
            d = datetime.fromisoformat(texto.replace("Z", "+00:00"))
        except ValueError:
            return None
    if d.tzinfo is None:
        d = d.replace(tzinfo=timezone.utc)
    return d.astimezone(timezone.utc).isoformat(timespec="seconds")


def leer_rss(xml_bytes, categoria, fuente, ahora, filtro=None):
    """Saca de un RSS 2.0 o Atom solo titular, enlace y fecha de cada noticia (nada del cuerpo).
    Sin fecha en el RSS: la de la pasada en que se vio por primera vez (menos 1 s por puesto, para conservar el orden
    del RSS) y "sin_fecha": True, para que la web diga «Recogida el…»."""
    noticias = []
    base = datetime.fromisoformat(ahora)
    for item in ET.fromstring(xml_bytes).iter():
        if _local(item.tag) not in ("item", "entry"):
            continue
        t = _hijo(item, "title")
        titular = " ".join(html.unescape("".join(t.itertext()) if t is not None else "").split())
        enlace = ""
        for h in item:
            if _local(h.tag) == "link":
                # RSS: <link>url</link>; Atom: <link rel="alternate" href="url"/>
                enlace = (h.get("href") if h.get("href") and h.get("rel", "alternate") == "alternate" else (h.text or "")).strip()
                if enlace:
                    break
        if not titular or not re.match(r"https?://", enlace):   # la web solo pinta enlaces http(s)
            continue
        cat_rss = " ".join("".join(h.itertext()) for h in item if _local(h.tag) == "category")
        if filtro and not re.search(filtro, enlace + " " + cat_rss):
            continue
        f = next((_fecha(h.text) for h in item if _local(h.tag) in ("pubDate", "published", "updated", "date") and _fecha(h.text)), None)
        n = {"titular": titular, "enlace": enlace, "fuente": fuente, "fecha": f, "categoria": categoria}
        if not f:
            n["fecha"] = (base - timedelta(seconds=len(noticias))).isoformat(timespec="seconds")
            n["sin_fecha"] = True
        m = STC.search(titular) or ("Tribunal Constitucional" in cat_rss and STC_BOE.search(titular))
        if m:
            n["biblioteca"] = f"/tc/stc-{m.group(2)}-{int(m.group(1))}.html"
        noticias.append(n)
    return noticias


def bajar(url):
    pet = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/rss+xml, application/xml, text/xml, */*"})
    with urllib.request.urlopen(pet, timeout=30) as r:
        return r.read(MAX_BYTES)   # un RSS normal ocupa <1 MB; si viene cortado, el XML falla y la fuente cuenta como caída


def resumen_ia(titular, clave):
    """Una frase a partir SOLO del titular. None si falla (la noticia sale igual, sin resumen)."""
    cuerpo = json.dumps({"model": GROQ_MODELO, "temperature": 0.2, "max_completion_tokens": 400, "reasoning_effort": "low",
                         "messages": [{"role": "system", "content": INSTRUCCION}, {"role": "user", "content": titular}]}).encode()
    pet = urllib.request.Request(GROQ_URL, data=cuerpo, headers={
        "Authorization": f"Bearer {clave}", "Content-Type": "application/json",
        "User-Agent": "FreeIuris4All-noticias/1.0"})   # Groq rechaza (403) el User-Agent por defecto de urllib
    try:
        with urllib.request.urlopen(pet, timeout=60) as r:
            texto = json.load(r)["choices"][0]["message"]["content"] or ""
    except Exception as ex:  # sin la clave en el mensaje: solo el tipo de error
        print(f"  resumen IA no disponible ({type(ex).__name__})")
        return None
    palabras = " ".join(texto.strip().strip('"«»').split()).split(" ")
    return " ".join(palabras[:30]) if palabras and palabras[0] else None


def unir(anteriores, nuevas):
    """Une sin duplicar por enlace (la versión nueva manda, pero se conservan el resumen ya hecho y, si el RSS no da
    fecha, la de la primera vez que se vio); máximo MAX_POR_FUENTE por fuente y MAX_POR_CATEGORIA por categoría,
    las más recientes primero."""
    por_enlace = {n["enlace"]: n for n in anteriores}
    for n in nuevas:
        viejo = por_enlace.get(n["enlace"])
        if viejo:
            if viejo.get("resumen_ia") and not n.get("resumen_ia"):
                n["resumen_ia"] = viejo["resumen_ia"]
            if n.get("sin_fecha"):
                n["fecha"] = viejo["fecha"]
        por_enlace[n["enlace"]] = n
    # desempate por enlace: misma entrada → mismo JSON (el historial del repositorio solo cambia si cambian las noticias)
    todas = sorted(por_enlace.values(), key=lambda n: (n["fecha"], n["enlace"]), reverse=True)
    cuenta, salida = {}, []
    for n in todas:
        for k in (n["categoria"], (n["categoria"], n["fuente"])):
            cuenta[k] = cuenta.get(k, 0) + 1
        if cuenta[n["categoria"]] <= MAX_POR_CATEGORIA and cuenta[(n["categoria"], n["fuente"])] <= MAX_POR_FUENTE:
            salida.append(n)
    return salida


def autoprueba():
    ahora = "2026-12-08T09:00:00+00:00"
    rss = """<?xml version="1.0" encoding="UTF-8"?><rss version="2.0"><channel><title>X</title>
<item><title><![CDATA[El TC avala la ley en la STC 12/2025 &amp; más]]></title><link> https://ej.es/a </link>
<pubDate>Mon, 08 Dec 2026 10:30:00 +0100</pubDate><description>TEXTO DEL ARTÍCULO</description></item>
<item><title>Sin enlace válido</title><link>javascript:alert(1)</link></item>
<item><title>Sin fecha</title><link>https://ej.es/b</link></item></channel></rss>"""
    r = leer_rss(rss.encode(), "juridicas", "Ej", ahora)
    assert [n["enlace"] for n in r] == ["https://ej.es/a", "https://ej.es/b"], r
    assert r[0]["titular"] == "El TC avala la ley en la STC 12/2025 & más" and r[0]["fecha"] == "2026-12-08T09:30:00+00:00"
    assert r[0]["biblioteca"] == "/tc/stc-2025-12.html" and "biblioteca" not in r[1]
    assert r[1]["sin_fecha"] and r[1]["fecha"] == "2026-12-08T08:59:59+00:00" and "sin_fecha" not in r[0]
    assert [n["enlace"] for n in leer_rss(rss.encode(), "juridicas", "Ej", ahora, r"/b ")] == ["https://ej.es/b"]
    boe = """<rss><channel><item><title>Pleno. Sentencia 7/2026, de 1 de diciembre.</title><link>https://boe.es/x</link>
<category>T.C. Sección del Tribunal Constitucional</category></item>
<item><title>Sentencia 8/2026 de otra cosa</title><link>https://boe.es/y</link><category>III. Otras disposiciones</category></item></channel></rss>"""
    b = leer_rss(boe.encode(), "juridicas", "BOE", ahora, FUENTES[1][3])
    assert [n.get("biblioteca") for n in b] == ["/tc/stc-2026-7.html"], b
    assert "TEXTO" not in json.dumps(r), "nunca se guarda el cuerpo del artículo"
    atom = """<feed xmlns="http://www.w3.org/2005/Atom"><entry><title>Móvil nuevo</title>
<link rel="alternate" href="https://ej.es/c"/><updated>2026-12-07T08:00:00Z</updated><content>cuerpo</content></entry></feed>"""
    a = leer_rss(atom.encode(), "tecnologicas", "Ej", ahora)
    assert a == [{"titular": "Móvil nuevo", "enlace": "https://ej.es/c", "fuente": "Ej",
                  "fecha": "2026-12-07T08:00:00+00:00", "categoria": "tecnologicas"}], a
    viejo = dict(r[1], resumen_ia="frase", fecha="2026-12-01T00:00:00+00:00")
    u = unir([viejo], r + a)
    b2 = next(n for n in u if n["enlace"] == "https://ej.es/b")
    assert len(u) == 3 and u[0]["enlace"] == "https://ej.es/a" and b2["resumen_ia"] == "frase" and b2["fecha"].startswith("2026-12-01")
    muchas = [dict(r[0], enlace=f"https://ej.es/{i}", fuente=f"F{i % 3}", fecha=f"2026-01-01T00:{i // 60:02d}:{i % 60:02d}+00:00")
              for i in range(3 * MAX_POR_FUENTE)]
    assert len(unir([], muchas)) == MAX_POR_CATEGORIA
    assert len(unir([], [dict(n, fuente="F") for n in muchas])) == MAX_POR_FUENTE
    iguales = [dict(r[0], enlace=f"https://ej.es/{x}") for x in "cab"]   # misma fecha: orden fijo, no el de llegada
    assert [n["enlace"] for n in unir([], iguales)] == [n["enlace"] for n in unir([], iguales[::-1])]


def main(salida):
    autoprueba()
    ahora = datetime.now(timezone.utc).isoformat(timespec="seconds")
    anteriores = []
    if salida.exists():
        anteriores = json.loads(salida.read_text(encoding="utf-8")).get("noticias", [])
    conocidos = {n["enlace"] for n in anteriores}
    clave = os.environ.get("GROQ_API_KEY", "").strip()
    nuevas, fallos = [], []
    for i, (cat, fuente, url, filtro) in enumerate(FUENTES):
        if i:
            time.sleep(PAUSA)
        try:
            leidas = leer_rss(bajar(url), cat, fuente, ahora, filtro)
            print(f"{fuente} ({cat}): {len(leidas)} titulares")
            nuevas += leidas
        except Exception as ex:  # fuente caída: se conservan sus noticias anteriores
            print(f"{fuente} ({cat}): NO responde ({type(ex).__name__}: {ex}); se conservan las anteriores")
            fallos.append(fuente)
    noticias = unir(anteriores, nuevas)
    if clave:
        pendientes = [n for n in noticias if n["enlace"] not in conocidos and not n.get("resumen_ia")]
        print(f"Resúmenes de IA para {len(pendientes)} noticias nuevas")
        for j, n in enumerate(pendientes):
            if j:
                time.sleep(GROQ_PAUSA)
            r = resumen_ia(n["titular"], clave)
            if r:
                n["resumen_ia"] = r
    else:
        print("Sin GROQ_API_KEY: sin resúmenes de IA")
    salida.parent.mkdir(parents=True, exist_ok=True)
    tmp = salida.with_suffix(".tmp")
    tmp.write_text(json.dumps({"actualizado": ahora, "fuentes_caidas": fallos, "noticias": noticias},
                              ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(salida)   # escritura atómica: un corte no deja el JSON a medias
    print(f"Guardadas {len(noticias)} noticias en {salida}")


if __name__ == "__main__":
    main(Path(sys.argv[1]) if len(sys.argv) > 1 else SALIDA)
