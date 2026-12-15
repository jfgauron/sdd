# The sdd command line, with nothing else installed: no language toolchains.
#
#   scripts/sdd <command> ...      builds this image when needed and runs it on the
#                                  current directory, as you (files are yours)
#
# Projects run their tests in their own .devcontainer image; sdd's own tests need every
# toolchain: .devcontainer/Dockerfile.
FROM python:3.12-slim

COPY pyproject.toml README.md LICENSE /tmp/sdd/
COPY src /tmp/sdd/src
RUN pip install --no-cache-dir --disable-pip-version-check --root-user-action=ignore /tmp/sdd \
    && rm -rf /tmp/sdd

# Runs as the calling user (docker run -u), who has no home directory in the image.
ENV HOME=/tmp PYTHONDONTWRITEBYTECODE=1
WORKDIR /work
ENTRYPOINT ["sdd"]
CMD ["--help"]
