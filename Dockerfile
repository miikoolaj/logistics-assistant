# syntax=docker/dockerfile:1
# Obraz aplikacji — budowa wieloetapowa.
#
# Etap 1 "builder": instaluje zależności do virtualenva (potrzebuje pip, cache itp.).
# Etap 2 "runtime": kopiuje tylko gotowy virtualenv i dane — mniejszy obraz,
#                   mniej narzędzi = mniejsza powierzchnia ataku.
#
# Budowa:      docker build -t logistics-assistant:local .
# Uruchomienie: docker compose --profile app up -d   (patrz docker-compose.yml)

FROM python:3.14-slim AS builder

ENV PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    TIKTOKEN_CACHE_DIR=/opt/tiktoken

WORKDIR /build
RUN python -m venv /opt/venv
ENV PATH="/opt/venv/bin:$PATH"

# Najpierw same pliki z zależnościami: jeśli się nie zmieniły, Docker użyje
# warstwy z cache i nie będzie instalował bibliotek przy każdej zmianie kodu.
COPY requirements.lock pyproject.toml README.md ./
COPY src ./src
# -c requirements.lock = dokładnie te wersje, które przeszły testy (powtarzalny build).
RUN pip install -c requirements.lock .

# tiktoken pobiera słownik tokenizera z internetu przy pierwszym użyciu —
# robimy to w trakcie budowy, żeby kontener działał bez dostępu do sieci.
RUN python -c "import tiktoken; tiktoken.get_encoding('o200k_base')"

# Działająca aplikacja nie potrzebuje pip — bez niego skan Trivy nie zgłasza bibliotek, które pip niesie w sobie.
RUN python -m pip uninstall -y pip


FROM python:3.14-slim AS runtime

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PATH="/opt/venv/bin:$PATH" \
    TIKTOKEN_CACHE_DIR=/opt/tiktoken \
    LOGISTICS_PROJECT_ROOT=/app \
    LOG_FORMAT=json

# Użytkownik bez uprawnień root — nawet po przejęciu procesu atakujący nie ma
# pełnej kontroli nad kontenerem.
RUN useradd --create-home --uid 10001 app \
    && /usr/local/bin/python -m pip uninstall -y --root-user-action=ignore pip

WORKDIR /app
COPY --from=builder /opt/venv /opt/venv
COPY --from=builder /opt/tiktoken /opt/tiktoken
COPY data ./data
COPY eval ./eval

USER app
EXPOSE 8000 8001

# Domyślnie API; worker i serwer MCP nadpisują komendę (docker-compose.yml).
CMD ["logistics", "api", "--host", "0.0.0.0", "--port", "8000"]
