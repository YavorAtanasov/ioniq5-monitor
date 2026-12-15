# --- build stage: turn the requirements into wheels ---------------------------
# A compiler is only needed if some dependency has no prebuilt wheel for this
# CPU; keeping it in this stage keeps it out of the final image.
FROM python:3.12-slim AS build

RUN apt-get update \
    && apt-get install -y --no-install-recommends build-essential \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt .
# piwheels hosts prebuilt ARM wheels - without it, pip has to compile some
# dependencies from source on a Raspberry Pi, which is slow and can time out.
# Harmless on amd64: pip just won't find matches there and uses PyPI.
RUN pip wheel --no-cache-dir --wheel-dir /wheels \
    --extra-index-url https://www.piwheels.org/simple -r requirements.txt

# --- runtime stage --------------------------------------------------------------
FROM python:3.12-slim

WORKDIR /app

# Without PYTHONUNBUFFERED, print() output can sit in a buffer instead of
# reaching `docker compose logs` (stdout is never a terminal in Docker).
ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1

COPY --from=build /wheels /wheels
RUN pip install --no-cache-dir --no-index /wheels/* && rm -rf /wheels

COPY *.py ./

# Run as an unprivileged user. UID 1000 is the usual first user on a Raspberry
# Pi / Linux host, so files it writes to the bind-mounted data/ folder stay
# editable by you.
RUN useradd --uid 1000 --no-create-home --shell /usr/sbin/nologin app \
    && mkdir -p /app/data \
    && chown app /app/data
USER app

CMD ["python", "-u", "main.py"]
