FROM python:3.12.14-slim-trixie@sha256:44ff437bba879d4941b710a369a8f19266aea34b29002807f0c487fabc9eec9b

RUN rm /etc/apt/sources.list.d/debian.sources \
    && echo 'deb [check-valid-until=no] https://snapshot.debian.org/archive/debian/20261201T000000Z/ trixie main' > /etc/apt/sources.list.d/mosaic.list \
    && apt-get -o Acquire::Retries=3 update \
    && apt-get -o Acquire::Retries=3 install -y --no-install-recommends montage=6.1+dfsg-1+b1 libwcstools1t64=3.9.7-1.1+b1 \
    && rm -rf /var/lib/apt/lists/*

COPY reproduction-requirements.txt /tmp/reproduction-requirements.txt
RUN python -m pip install --no-cache-dir --only-binary=:all: --require-hashes -r /tmp/reproduction-requirements.txt

ENV OPENBLAS_NUM_THREADS=1 PYTHONDONTWRITEBYTECODE=1
