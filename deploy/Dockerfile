# Demo di DriveNow sulla VM Oracle: Amburgo, Willy-Brandt-Straße dal vivo (mappa e semafori veri, ora registrata
# del 14/09/2023), simulata con SUMO e ripartita da capo ogni ora. Contesto di build = cartella principale della
# repo (deploy/compose.yml).
FROM python:3.12-slim
# librerie di sistema che il programma «sumo» del pacchetto eclipse-sumo non porta con sé
RUN apt-get update \
 && apt-get install -y --no-install-recommends libgl1 libx11-6 libxext6 libxrender1 libatomic1 libexpat1 \
 && rm -rf /var/lib/apt/lists/*
COPY deploy/requirements.txt /tmp/requirements.txt
RUN pip install --no-cache-dir -r /tmp/requirements.txt && rm /tmp/requirements.txt
WORKDIR /app
COPY drivenow ./drivenow
COPY web ./web
COPY data/hamburg/willy-brandt ./data/hamburg/willy-brandt
# file leggibili dall'utente dell'app qualunque sia il loro modo sulla VM (cancello delle chiavi, repo GateVM)
RUN chmod -R a+rX /app
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
# cartella dei dati (archivio dei semafori): un volume nuovo prende proprietario e permessi da qui; senza, nobody non scrive
RUN mkdir -p /data && chown nobody:nogroup /data
USER nobody
EXPOSE 8000
HEALTHCHECK --interval=60s --timeout=5s --start-period=60s --retries=3 \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/api/fleet', timeout=4)" || exit 1
CMD ["python", "-m", "drivenow.server", "--host", "0.0.0.0", "--port", "8000", "--hamburg", "willy-brandt", "--restart-every", "3600"]
