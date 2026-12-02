# Demo di DriveNow (python -m drivenow.server) sulla VM Oracle: solo la libreria standard di Python,
# nessuna dipendenza da installare. Contesto di build = cartella principale della repo (deploy/compose.yml).
FROM python:3.12-alpine
WORKDIR /app
COPY drivenow ./drivenow
COPY web ./web
# file leggibili dall'utente dell'app qualunque sia il loro modo sulla VM (cancello delle chiavi, repo GateVM)
RUN chmod -R a+rX /app
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
USER nobody
EXPOSE 8000
HEALTHCHECK --interval=60s --timeout=5s --retries=3 \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/api/fleet', timeout=4)" || exit 1
CMD ["python", "-m", "drivenow.server", "--host", "0.0.0.0", "--port", "8000"]
