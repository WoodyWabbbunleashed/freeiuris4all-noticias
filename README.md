# FreeIuris4All · Noticias

Titulares diarios de prensa jurídica, económica, tecnológica y de inteligencia artificial para
https://freeiurisesp-3fec0.web.app/noticias/

- `noticias.py` lee los RSS públicos de los medios (una petición por medio y día) y guarda en `noticias.json`
  solo **titular, enlace al original, medio, fecha y apartado**. Nunca el texto ni las imágenes de las noticias:
  para leerlas, el enlace lleva al medio.
- `.github/workflows/noticias.yml` lo ejecuta cada mañana con GitHub Actions y guarda el JSON aquí.
- Si existe el secreto `GROQ_API_KEY`, cada noticia nueva lleva una frase escrita por una IA **a partir solo del
  titular**, marcada en la web como «Resumen automático (IA)». Sin el secreto, no hay resúmenes.

Si un medio quiere que se retiren sus titulares, basta con abrir una incidencia en este repositorio.
